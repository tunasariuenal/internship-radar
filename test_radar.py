import json
import unittest
import urllib.error
from datetime import datetime, timezone

import radar
import sources

CONFIG = json.loads((radar.ROOT / "config.json").read_text(encoding="utf-8"))
NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


class Fake:
    def __init__(self, titles=(), text="", error=None):
        self.titles, self.text, self.error = titles, text, error

    def list(self):
        return [{"id": str(i), "title": t, "url": "https://x", "locations": ["Munich"], "posted": "2026-01-01"}
                for i, t in enumerate(self.titles)]

    def describe(self, job):
        if self.error:
            raise self.error
        return self.text


class Classify(unittest.TestCase):
    def check(self, title, description, expected):
        self.assertEqual(radar.classify(title, description, CONFIG)[0], expected, title)

    def test_titles(self):
        self.check("Internship RTL Design (f/m/div)", "", "exact")
        self.check("Werkstudent Digitaldesign", "", "exact")
        self.check("Pflichtpraktikum Chipdesign", "", "exact")
        self.check("Praktikant (m/w/d) Physical Design", "", "exact")
        self.check("Analog IC Design Intern", "", "related")
        self.check("Working Student - Post-Silicon Validation", "", "related")
        self.check("Working Student Functional Verification", "", "related")
        self.check("Working Student Marketing", "create tiny chips and big careers", "skipped")
        self.check("Master Thesis RTL Design", "", "skipped")
        self.check("Gruppenpraktikum Chipdesign", "", "skipped")
        self.check("International Graduate Program RTL", "", "skipped")
        self.check("Senior Staff Engineer Digital Design", "", "skipped")

    def test_description(self):
        self.check("Internship Engineering", "experience with SystemVerilog", "exact")
        self.check("Internship Engineering", "You test FPGAs", "related")


class Check(unittest.TestCase):
    def setUp(self):
        self.state, self.checks = {}, {}

    def run_check(self, **companies):
        return radar.check_all(companies, self.state, self.checks, CONFIG, NOW, pause=0)

    def test_notifies_once_and_keeps_closed_jobs(self):
        self.assertEqual(len(self.run_check(A=Fake(["Internship RTL"]))[0]), 1)
        self.assertEqual(self.run_check(A=Fake(["Internship RTL"]))[0], [])
        self.run_check(A=Fake())
        self.assertFalse(self.state["A:0"]["open"])
        self.assertTrue(self.state["A:0"]["notified"])

    def test_notifies_when_skipped_job_starts_matching(self):
        self.assertEqual(self.run_check(A=Fake(["Internship"], "marketing"))[0], [])
        self.assertEqual(len(self.run_check(A=Fake(["Internship"], "VHDL"))[0]), 1)

    def test_broken_site_is_reported_once_and_changes_nothing_else(self):
        self.run_check(A=Fake(["Internship RTL"]), B=Fake())
        new, broken = self.run_check(A=Fake(["Internship"], error=ValueError("boom")), B=Fake(["Intern VLSI"]))
        self.assertEqual((len(new), list(broken)), (1, ["A"]))
        self.assertTrue(self.state["A:0"]["open"])
        self.assertEqual(self.run_check(A=Fake(["Internship"], error=ValueError("boom")))[1], {})
        self.run_check(A=Fake())
        self.assertIsNone(self.checks["A"]["error"])

    def test_own_company_name_is_not_a_topic(self):
        self.assertEqual(self.run_check(Cadence=Fake(["HR Intern"], "Join Cadence"))[0], [])
        self.assertEqual(len(self.run_check(Apple=Fake(["Layout Intern"], "Use Cadence tools"))[0]), 1)

    def test_busy_site_gets_a_second_try(self):
        source = Fake(["Internship RTL"])
        jobs, calls = source.list(), []

        def busy_once():
            calls.append(1)
            if len(calls) == 1:
                raise OSError("429")
            return jobs
        source.list = busy_once
        new, broken = self.run_check(A=source)
        self.assertEqual((len(new), broken), (1, {}))

    def test_ad_that_is_already_gone_is_ignored(self):
        gone = urllib.error.HTTPError("https://x", 410, "Gone", {}, None)
        self.assertEqual(self.run_check(A=Fake(["Internship RTL"], error=gone)), ([], {}))
        self.assertEqual(self.state, {})


class Sources(unittest.TestCase):
    def test_empty_or_short_list_is_an_error(self):
        for found, expected in ((0, 0), (3, 5)):
            with self.assertRaises(RuntimeError):
                sources.complete([], found, expected)

    def test_workday_dates(self):
        self.assertTrue(sources.Workday.posted("Posted 30+ Days Ago")["older"])
        self.assertFalse(sources.Workday.posted("Posted 9 Days Ago")["older"])


if __name__ == "__main__":
    unittest.main()
