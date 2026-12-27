# Internship radar

Every morning this checks the open jobs of ten companies around Munich and opens an issue
when a new internship or working student job matches chip design topics.

Companies: Infineon, Apple, NXP, Intel, Renesas, Rohde & Schwarz, Synopsys, Cadence,
Texas Instruments, Qualcomm.

- **[Dashboard](https://tunasariuenal.github.io/internship-radar/)** with filters, updated every morning
- [MATCHES.md](MATCHES.md): jobs already notified, open and closed
- [SKIPPED.md](SKIPPED.md): open jobs not notified, with the reason
- [STATUS.md](STATUS.md): last successful check for each company
- [LOG.md](LOG.md): what every run read or could not read, with new, still open and closed jobs
- [config.json](config.json): keywords (regular expressions)

Sites that could not be read in the morning are tried again in the afternoon.

## Messages

| Message | Meaning |
|---|---|
| New internships | New matching jobs |
| Radar PROBLEM | One or more career sites stopped being readable; the others still work |
| Radar FAILED | The whole check broke |
| Weekly check-in | Sent every Monday; if it is missing, look at the Actions tab |
| Nothing | All sites were checked and there was nothing new |

## Development

`py radar.py` runs a check (`--retry`: only sites not read today) and `py -m unittest` runs the tests. Each company has a connector in `sources.py`.
