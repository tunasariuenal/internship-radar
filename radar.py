"""Internship radar: finds new chip-design student jobs at companies around Munich.

Run:  py radar.py          checks every company
      py radar.py --retry  checks only the companies that were not read today
Writes MATCHES.md, SKIPPED.md, STATUS.md, LOG.md, docs/index.html (the dashboard) and data/.
new_matches.md and alerts.md exist only when there is something to report, and
weekly_checkin.md is what the workflow sends on Mondays.

One broken career site does not stop the others. Its jobs stay as they were and it is
reported, so a failure never looks like a quiet day.
"""
import json
import re
import sys
import time
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sources import SOURCES

ROOT = Path(__file__).resolve().parent
JOBS, CHECKS, LOG = (ROOT / "data" / name for name in ("jobs.json", "checks.json", "log.json"))
LOG_RUNS = 30  # runs shown in LOG.md; data/log.json keeps all of them
EXACT, RELATED, SKIPPED = "exact", "related", "skipped"


def find(patterns, text):
    """Return the distinct pieces of text the patterns hit."""
    hits = (re.search(p, text, re.IGNORECASE) for p in patterns)
    return list(dict.fromkeys(h.group(0).strip().lower() for h in hits if h))


def is_student_job(title, config):
    return bool(find(config["student_titles"], title)) and not find(config["school_programmes"], title)


def classify(title, description, config):
    """Return (category, reason)."""
    if find(config["school_programmes"], title):
        return SKIPPED, "school programme"
    if not is_student_job(title, config):
        return SKIPPED, "thesis" if find(config["thesis"], title) else "not a student job"
    text = f"{title} . {description}"
    exact = find(config["exact_topics"], text)
    if exact:
        return EXACT, ", ".join(exact)
    related = find(config["related_topics"], text) + find(config["related_topics_title_only"], title)
    if related:
        return RELATED, ", ".join(dict.fromkeys(related))
    return SKIPPED, "no topic matched"


def check_company(company, source, state, config, today):
    """Merge one company's current jobs into state and return the jobs to notify about."""
    checked = {}
    for raw in source.list():  # collect everything first, so a failure changes nothing
        title = " ".join(raw["title"].split())
        student, description = is_student_job(title, config), ""
        if student:
            try:
                description = source.describe(raw)
            except urllib.error.HTTPError as error:
                if error.code in (404, 410):
                    continue  # still listed, but the ad itself is already gone
                raise
        # "Cadence" is a topic, but not when Cadence itself mentions its own name.
        description = re.sub(re.escape(company), " ", description, flags=re.IGNORECASE)
        category, reason = classify(title, description, config)
        checked[f"{company}:{raw['id']}"] = {
            "company": company, "title": title, "url": raw["url"], "locations": raw["locations"],
            "posted": raw["posted"], "older": raw.get("older", False),
            "student": student, "category": category, "reason": reason, "open": True}

    for job in state.values():
        if job["company"] == company:
            job["open"] = False
    new = []
    for key, fresh in checked.items():
        job = state.setdefault(key, {"first_seen": today, "notified": None})
        if job.get("posted") and (fresh["older"] or not fresh["posted"]):
            fresh.update(posted=job["posted"], older=job["older"])  # keep the better date
        job.update(fresh)
        # Also catches an older job that matches only now (edited ad or new keyword).
        if job["category"] != SKIPPED and not job["notified"]:
            job["notified"] = today
            new.append(job)
    return new


def check_all(sources, state, checks, config, now, pause=300):
    """Check every company. Returns (new jobs, {company: error} for companies that just started failing)."""
    new, errors = [], {}
    stamp = f"{now:%Y-%m-%d %H:%M}"
    for attempt in (1, 2):
        if attempt == 2 and errors:
            time.sleep(pause)  # a busy site usually answers a few minutes later
        for company in list(sources) if attempt == 1 else list(errors):
            try:
                new += check_company(company, sources[company], state, config, stamp[:10])
                errors.pop(company, None)
            except Exception as error:  # any problem with one site must not hide the others
                errors[company] = f"{type(error).__name__}: {error}"
            print(f"{company}: {errors.get(company, 'ok')}", flush=True)

    broken = {}
    for company in sources:
        check = checks.setdefault(company, {"last_ok": None, "error": None, "failing_since": None})
        if company not in errors:
            check.update(last_ok=stamp, error=None, failing_since=None)
            continue
        check["error"] = errors[company]
        if not check["failing_since"]:
            check["failing_since"] = stamp
            broken[company] = errors[company]
    return new, broken


def log_entry(companies, before, state, checks, now):
    """What one run read. before is {job key: open} from just before the run."""
    sites = {}
    for company in companies:
        if checks[company]["error"]:
            sites[company] = {"read": False, "error": checks[company]["error"]}
            continue
        keys = sorted(k for k, j in state.items() if j["company"] == company)
        is_open = [k for k in keys if state[k]["open"]]
        sites[company] = {
            "read": True,
            "new": [k for k in is_open if k not in before],
            "reopened": [k for k in is_open if before.get(k) is False],
            "still_open": sum(before.get(k) is True for k in is_open),
            "closed": [k for k in keys if before.get(k) and not state[k]["open"]]}
    return {"time": f"{now:%Y-%m-%d %H:%M}", "sites": sites}


def newest_first(jobs):
    return sorted(jobs, key=lambda j: (j["posted"] or j["first_seen"], j["title"]), reverse=True)


def posted(job):
    return f"before {job['posted']}" if job["older"] else job["posted"] or "not given"


def cell(text):
    return re.sub(r"([|\[\]<>*_`])", r"\\\1", text)


def table(jobs, reason_heading):
    if not jobs:
        return ["_None._"]
    return [f"| Job | Company | Posted | {reason_heading} |", "|---|---|---|---|",
            *(f"| [{cell(j['title'])}]({j['url']}) | {cell(j['company'])} | {posted(j)} | {cell(j['reason'])} |"
              for j in newest_first(jobs))]


def topic_tables(jobs):
    return ["### Exact topics", "", *table([j for j in jobs if j["category"] == EXACT], "Matched on"), "",
            "### Related topics", "", *table([j for j in jobs if j["category"] != EXACT], "Matched on")]


def folded(summary, content):
    return ["", "<details>", f"<summary>{summary}</summary>", "", *content, "", "</details>"]


def failing(checks):
    return [f"- **{cell(c)}** has not been readable since {v['failing_since']} UTC. {cell(v['error'])}"
            for c, v in checks.items() if v["error"]]


def write(path, parts):
    path = ROOT / path
    path.parent.mkdir(exist_ok=True)
    path.write_text("\n".join(parts) + "\n", encoding="utf-8", newline="\n")


def write_log(log, state):
    recent = log[-LOG_RUNS:][::-1]
    lines = ["# Log", "", f"What each run read, newest first (last {LOG_RUNS} runs, times in UTC). "
             "The full history is in [data/log.json](data/log.json).", "",
             "## Sites", "", "| Company | Runs read | Last read | Last problem |", "|---|---|---|---|"]
    for company in SOURCES:
        runs = [(run["time"], run["sites"][company]) for run in recent if company in run["sites"]]
        good = [time for time, site in runs if site["read"]]
        bad = [f"{time}: {cell(site['error'])}" for time, site in runs if not site["read"]]
        lines.append(f"| {cell(company)} | {len(good)} of {len(runs)} | {good[0] if good else '-'} | "
                     f"{bad[0] if bad else '-'} |")
    for run in recent:
        sites = dict(sorted(run["sites"].items()))
        lines += ["", f"## {run['time']}: {sum(s['read'] for s in sites.values())} of {len(sites)} sites read", "",
                  "| Company | Read | New | Reopened | Still open | Closed |", "|---|---|---|---|---|---|"]
        for company, site in sites.items():
            if site["read"]:
                counts = [len(site["new"]), len(site["reopened"]), site["still_open"], len(site["closed"])]
                lines.append(f"| {cell(company)} | yes | " + " | ".join(map(str, counts)) + " |")
            else:
                lines.append(f"| {cell(company)} | **NO**: {cell(site['error'])} | - | - | - | - |")
        for kind in ("new", "reopened", "closed"):
            jobs = [state[k] for s in sites.values() for k in s.get(kind, []) if k in state]
            if jobs:
                lines += folded(f"{kind.capitalize()} jobs ({len(jobs)})",
                                [f"- {cell(j['company'])}: [{cell(j['title'])}]({j['url']})" for j in jobs])
    write("LOG.md", lines)


def write_reports(state, checks, new, broken, now):
    jobs = list(state.values())
    matched = [j for j in jobs if j["notified"]]
    missed = [j for j in jobs if not j["notified"] and j["open"]]
    students = [j for j in missed if j["student"]]
    others = [j for j in missed if not j["student"]]

    for name in ("new_matches.md", "alerts.md"):
        (ROOT / name).unlink(missing_ok=True)
    if new:
        write("new_matches.md", topic_tables(new))
    if broken:
        write("alerts.md", ["These career sites could not be read, so new jobs there may be missing. The radar "
                            "keeps trying every day, and the Monday check-in lists sites that are still failing.",
                            "", *failing({c: checks[c] for c in broken})])

    write("MATCHES.md", ["# Matching jobs", "", "Everything you were notified about.", "", "## Open", "",
                         *topic_tables([j for j in matched if j["open"]]), "", "## Closed",
                         *folded("Show closed jobs", table([j for j in matched if not j["open"]], "Matched on"))])

    by_company = []
    for company in SOURCES:
        group = [j for j in others if j["company"] == company]
        if group:
            by_company += folded(cell(company), table(group, "Why skipped"))
    write("SKIPPED.md", ["# Skipped jobs", "", "Open jobs you were not notified about.", "",
                         "## Student jobs without a topic match", "", "Check these for anything that slipped through.",
                         "", *table(students, "Why skipped"), "", "## Everything else",
                         "", "Full-time roles, theses and school programmes.", *by_company])

    write("STATUS.md", ["# Status", "", f"Last run: {now:%Y-%m-%d %H:%M} UTC", "",
                        "| Company | Last successful check (UTC) | State |", "|---|---|---|",
                        *(f"| {cell(c)} | {v['last_ok'] or 'never'} | "
                          f"{'FAILING: ' + cell(v['error']) if v['error'] else 'ok'} |" for c, v in checks.items())])

    week = (now - timedelta(days=7)).date().isoformat()
    write("weekly_checkin.md", [
        "The radar is running.", "", "## Sites with problems", "", *(failing(checks) or ["_None._"]), "",
        "## Matches from the last 7 days", "", *table([j for j in matched if j["notified"] >= week], "Matched on"), "",
        "## Student jobs skipped in the last 7 days", "",
        *table([j for j in students if j["first_seen"] >= week], "Why skipped")])

    data = json.dumps({"updated": now.isoformat(), "companies": list(SOURCES), "jobs": newest_first(jobs),
                       "failing": {c: v["failing_since"] for c, v in checks.items() if v["error"]}},
                      ensure_ascii=False).replace("<", "\\u003c")
    template = (ROOT / "dashboard_template.html").read_text(encoding="utf-8")
    write("docs/index.html", [template.replace("/*DATA*/null", data)])


def load(path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def save(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, indent=1, ensure_ascii=False, sort_keys=True), encoding="utf-8", newline="\n")
    temp.replace(path)


def not_read_today(checks, today):
    return [c for c in SOURCES if c not in checks or checks[c]["error"] or (checks[c]["last_ok"] or "")[:10] != today]


def main(retry=False):
    config = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    state, checks, log = load(JOBS, {}), load(CHECKS, {}), load(LOG, [])
    checks = {company: checks[company] for company in SOURCES if company in checks}
    now = datetime.now(timezone.utc)
    companies = not_read_today(checks, now.date().isoformat()) if retry else list(SOURCES)
    if not companies:
        print("Every site was already read today")
        return
    before = {key: job["open"] for key, job in state.items()}
    new, broken = check_all({c: SOURCES[c] for c in companies}, state, checks, config, now)
    log.append(log_entry(companies, before, state, checks, now))
    write_reports(state, checks, new, broken, now)
    write_log(log, state)
    JOBS.parent.mkdir(exist_ok=True)
    save(JOBS, state)
    save(CHECKS, checks)
    save(LOG, log)
    print(f"{len(new)} new matches, {sum(bool(v['error']) for v in checks.values())} sites failing")


if __name__ == "__main__":
    try:
        main(retry="--retry" in sys.argv[1:])
    except Exception as error:
        sys.exit(f"FAILED: {type(error).__name__}: {error}")
