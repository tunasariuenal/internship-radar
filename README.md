# Internship radar

Checks Infineon's open jobs in Munich every morning and opens an issue when a new
internship or working student job matches chip design topics.

- [MATCHES.md](MATCHES.md): jobs already notified, open and closed
- [SKIPPED.md](SKIPPED.md): open jobs not notified, with the reason
- [STATUS.md](STATUS.md): last successful check
- [config.json](config.json): location and keywords (regular expressions)

No message means nothing new. A failed check opens a "Radar FAILED" issue, and a
check-in arrives every Monday. If Monday is silent, look at the Actions tab.

Run it locally with `py radar.py`, and the tests with `py -m unittest`.
