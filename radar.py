"""Internship radar: finds new chip-design student jobs at Infineon Munich.

Run:  py radar.py
Writes MATCHES.md, SKIPPED.md, STATUS.md and data/jobs.json, plus
new_matches.md, which exists only when there is something new to report,
and weekly_checkin.md, which the workflow sends on Mondays.
Any problem ends in a non-zero exit code, so a failure never looks like a quiet day.
"""
import html
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STATE = ROOT / "data" / "jobs.json"
SITE = "https://jobs.infineon.com"
EXACT, RELATED, SKIPPED = "exact", "related", "skipped"


def get(path, **params):
    url = f"{SITE}/api/pcsx/{path}?" + urllib.parse.urlencode({"domain": "infineon.com", **params})
    request = urllib.request.Request(url, headers={"User-Agent": "internship-radar/1.0"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                time.sleep(0.5)  # be polite to the server
                return json.load(response)["data"]
        except (OSError, ValueError, KeyError):
            if attempt == 2:
                raise
            time.sleep(5 * (attempt + 1))


def fetch_jobs(location):
    jobs, start = {}, 0
    while True:
        data = get("search", query="", location=location, start=start)
        page = data["positions"]
        jobs.update({str(job["id"]): job for job in page})
        start += len(page)
        if not page or start >= data["count"]:
            break
    if not jobs or len(jobs) < data["count"]:
        raise RuntimeError(f"Incomplete list: got {len(jobs)} of {data['count']} jobs")
    return jobs


def fetch_description(job_id):
    raw = get("position_details", position_id=job_id, hl="en").get("jobDescription")
    if not raw:
        raise RuntimeError(f"Job {job_id} has no description")
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", raw)).split())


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
    if not find(config["student_titles"], title):
        return SKIPPED, "not an internship or working student job"
    text = f"{title} . {description}"
    exact = find(config["exact_topics"], text)
    if exact:
        return EXACT, ", ".join(exact)
    related = find(config["related_topics"], text) + find(config["related_topics_title_only"], title)
    if related:
        return RELATED, ", ".join(dict.fromkeys(related))
    return SKIPPED, "student job, but no topic matched"


def update(state, listed, config, today, describe=fetch_description):
    """Merge today's listing into state and return the jobs to notify about."""
    for job in state.values():
        job["open"] = False
    new = []
    for job_id, raw in listed.items():
        title = raw["name"].strip()
        description = describe(job_id) if is_student_job(title, config) else ""
        category, reason = classify(title, description, config)
        job = state.setdefault(job_id, {"first_seen": today, "notified": None})
        job.update(
            title=title, category=category, reason=reason, open=True,
            url=SITE + raw["positionUrl"], locations=raw["locations"],
            posted=datetime.fromtimestamp(raw["postedTs"], timezone.utc).date().isoformat(),
        )
        # Also catches an older job that matches only now (edited ad or new keyword).
        if category != SKIPPED and not job["notified"]:
            job["notified"] = today
            new.append(job)
    return new


def lines(jobs):
    out = []
    for job in sorted(jobs, key=lambda j: (j["posted"], j["title"]), reverse=True):
        closed = "" if job["open"] else " **(closed)**"
        title = job["title"].replace("[", "(").replace("]", ")")
        out.append(f"- [{title}]({job['url']}){closed} - posted {job['posted']}, "
                   f"{' / '.join(job['locations'])} - _{job['reason']}_")
    return out or ["_None._"]


def section(heading, jobs):
    jobs = list(jobs)
    return ["", f"## {heading} ({len(jobs)})", "", *lines(jobs)]


def write(name, parts):
    (ROOT / name).write_text("\n".join(parts) + "\n", encoding="utf-8")


def write_reports(state, new, now):
    def by(jobs, category):
        return [j for j in jobs if j["category"] == category]

    (ROOT / "new_matches.md").unlink(missing_ok=True)
    if new:
        write("new_matches.md", ["# New internships", *section("Exact topics", by(new, EXACT)),
                                 *section("Related topics", by(new, RELATED))])
    # Anything ever notified stays here, even after it closes.
    matched = [j for j in state.values() if j["notified"]]
    write("MATCHES.md", ["# Jobs I notified you about", *section("Open", [j for j in matched if j["open"]]),
                         *section("Closed", [j for j in matched if not j["open"]])])
    skipped = [j for j in state.values() if not j["notified"] and j["open"]]
    student = [j for j in skipped if j["reason"].startswith("student job")]
    write("SKIPPED.md", ["# Open jobs I did not notify you about",
                         *section("Student jobs with no topic match - check these first", student),
                         *section("Everything else", [j for j in skipped if j not in student])])
    open_jobs = sum(j["open"] for j in state.values())
    week_ago = (now - timedelta(days=7)).date().isoformat()
    week = [j for j in state.values() if j["first_seen"] >= week_ago]
    write("weekly_checkin.md", [
        "# Weekly check-in", "", f"The radar is running. {open_jobs} open Munich jobs checked today.",
        *section("Matches found in the last 7 days", [j for j in week if j["notified"]]),
        *section("Student jobs skipped in the last 7 days",
                 [j for j in week if not j["notified"] and j["reason"].startswith("student job")])])
    write("STATUS.md", ["# Status", "", f"- Last successful check: **{now:%Y-%m-%d %H:%M} UTC**",
                        f"- Open Munich jobs checked: {open_jobs}", f"- New matches in that check: {len(new)}"])


def main():
    config = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    now = datetime.now(timezone.utc)
    new = update(state, fetch_jobs(config["location"]), config, now.date().isoformat())
    write_reports(state, new, now)
    STATE.parent.mkdir(exist_ok=True)
    temp = STATE.with_suffix(".tmp")
    temp.write_text(json.dumps(state, indent=1, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    temp.replace(STATE)
    print(f"OK: {sum(j['open'] for j in state.values())} open jobs checked, {len(new)} new matches")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        sys.exit(f"FAILED: {type(error).__name__}: {error}")
