# Changelog

## Unreleased

## [v1.0.0](https://github.com/iamsamrz/network-cutover-restore-impact-analyzer/releases/tag/v1.0.0)

- Preview the operational impact of a verified cutover baseline restore and export Markdown and JSON.
- Verify a label-only change, a missing Site B optics check, and a five-minute rollback slack shortfall with a fictional two-site plan.

```bash
python3 analyzer.py --active examples/active --restore examples/label-only/restore \
  --recovery-option parallel-validation --minimum-slack-seconds 120 --output label-impact
```
