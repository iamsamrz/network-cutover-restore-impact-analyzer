# Network Cutover Restore Impact Analyzer

[![Tests](https://github.com/iamsamrz/network-cutover-restore-impact-analyzer/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/iamsamrz/network-cutover-restore-impact-analyzer/actions/workflows/tests.yml)
[![Latest release](https://img.shields.io/github/v/release/iamsamrz/network-cutover-restore-impact-analyzer)](https://github.com/iamsamrz/network-cutover-restore-impact-analyzer/releases/latest)
[![MIT license](https://img.shields.io/badge/license-MIT-blue)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue)](#quick-start)

Preview what a verified baseline restore would change. The [Baseline Restore Guard](https://github.com/iamsamrz/network-cutover-baseline-restore-guard) exports the archived reports, and this CLI compares them with the active baseline. The [Upgrade Gate](https://github.com/iamsamrz/network-cutover-upgrade-gate) covers the earlier review of proposed upgrades.

## Quick start

With Python 3.9 or later, run this from the repo root:

```bash
python3 analyzer.py --active examples/active --restore examples/label-only/restore \
  --recovery-option parallel-validation --minimum-slack-seconds 120 --output label-impact
```

| Restore fixture | Verdict | What the report shows |
| --- | --- | --- |
| `examples/label-only/restore` | READY FOR REVIEW | `summary.json` changes from “Two-site retry” to “Two-site cutover” |
| `examples/missing-optics/restore` | REAPPROVAL REQUIRED | The Site B optics handoff check disappears |
| `examples/low-slack/restore` | BLOCKED | Restored slack is −180 seconds against a 120-second minimum, a five-minute shortfall |

Choose a new output directory for each run. All three verdicts write an operator brief to `impact.md` and a machine-readable report to `impact.json`. Exit 0 means ready for review. Exit 1 means reapproval required or blocked. Invalid inputs or export errors exit 2.

## Inputs and decisions

- Supply the current active reports and the whole output folder from a trusted Restore Guard run. The analyzer checks both report fingerprints against `verdict.json`. Keep the verdict in a trusted location. It is unsigned.
- Each baseline needs one `summary.json` with a `report_title`, one `handoff.json` with `open_items` keyed by unique `check` strings, and one `recovery-options.json` with `options` keyed by unique `id` strings. These files can be nested.
- Select the planned recovery option and minimum slack explicitly. Slack below the minimum takes priority. Any semantic change beyond a report title requires reapproval. The preview runs offline and leaves both baselines untouched.

Run local tests with `python3 -m unittest discover -s tests -v`. The Actions demo regenerates the promotion and restore with pinned releases of the upstream tools.

CI enforces 95% combined line and branch coverage for the analyzer. To run the gate locally with Python 3.14:

```bash
python -m pip install coverage==7.15.4
python -m coverage run --branch --source=analyzer -m unittest discover -s tests -v
python -m coverage json -o coverage.json
python -c 'import json; raise SystemExit(json.load(open("coverage.json"))["totals"]["percent_covered"] < 95)'
```

[Changelog](CHANGELOG.md)
