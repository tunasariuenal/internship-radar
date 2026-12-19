import json
import unittest

import radar

CONFIG = json.loads((radar.ROOT / "config.json").read_text(encoding="utf-8"))


def raw(title):
    return {"name": title, "positionUrl": "/careers/job/1", "locations": ["Munich"], "postedTs": 1796982539}


class Classify(unittest.TestCase):
    def check(self, title, description, expected):
        self.assertEqual(radar.classify(title, description, CONFIG)[0], expected, title)

    def test_titles(self):
        self.check("Internship RTL Design (f/m/div)", "", "exact")
        self.check("Werkstudent Digitaldesign", "", "exact")
        self.check("Pflichtpraktikum Chipdesign", "", "exact")
        self.check("Praktikant (m/w/d) Physical Design", "", "exact")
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


class Update(unittest.TestCase):
    def run_update(self, state, listed, text=""):
        return radar.update(state, listed, CONFIG, "2026-01-01", describe=lambda _: text)

    def test_notifies_once_and_keeps_closed_jobs(self):
        state = {}
        self.assertEqual(len(self.run_update(state, {"1": raw("Internship RTL")})), 1)
        self.assertEqual(self.run_update(state, {"1": raw("Internship RTL")}), [])
        self.run_update(state, {})
        self.assertFalse(state["1"]["open"])
        self.assertTrue(state["1"]["notified"])

    def test_notifies_when_skipped_job_starts_matching(self):
        state = {}
        self.assertEqual(self.run_update(state, {"1": raw("Internship")}, "marketing"), [])
        self.assertEqual(len(self.run_update(state, {"1": raw("Internship")}, "VHDL")), 1)


class Failures(unittest.TestCase):
    def test_empty_or_short_list_is_an_error(self):
        original = radar.get
        self.addCleanup(setattr, radar, "get", original)
        for count in (0, 5):
            radar.get = lambda *a, **k: {"positions": [], "count": count}
            with self.assertRaises(RuntimeError):
                radar.fetch_jobs("Munich")


if __name__ == "__main__":
    unittest.main()
