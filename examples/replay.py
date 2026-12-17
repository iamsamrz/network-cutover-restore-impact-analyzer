"""Recreate the two-site fixtures with pinned upstream tools and verify impact."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
CASES = {
    "label-only": (0, "ready_for_review", [], 0),
    "missing-optics": (1, "reapproval_required", ["Site B optics"], 0),
    "low-slack": (1, "blocked", [], 300),
}


def run(script, *args, expected=0):
    result = subprocess.run([sys.executable, str(script), *map(str, args)],
                            capture_output=True, text=True, check=False)
    if result.returncode != expected:
        raise RuntimeError(f"{script.name}: expected exit {expected}, got {result.returncode}\n"
                           f"{result.stdout}\n{result.stderr}")
    return result.stdout


def replay(tools, output):
    promoter, comparator, guard = tools
    output.mkdir()
    active = ROOT / "examples" / "active"
    for case, (code, status, removed, shortfall) in CASES.items():
        target = output / case
        target.mkdir()
        fixture = ROOT / "examples" / case
        before = fixture / "restore" / "restored-baseline"
        options = ["--baseline", before, "--candidate", active, "--comparator", comparator]
        approval = json.loads(run(promoter, "draft", *options))
        approval["reviewer"] = "Fictional change reviewer"
        approval_path = target / "approval.json"
        approval_path.write_text(json.dumps(approval), encoding="utf-8")
        promoted = target / "promoted"
        run(promoter, "promote", *options, "--approval", approval_path, "--output", promoted)
        restored = target / "restore"
        run(guard, "--archive", before, "--active", promoted / "baseline", "--promotion-receipt",
            promoted / "receipt.md", "--output", restored)
        expected_verdict = fixture / "restore" / "verdict.json"
        if expected_verdict.exists():
            assert expected_verdict.read_bytes() == (restored / "verdict.json").read_bytes(), case

        stdout = run(ROOT / "analyzer.py", "--active", promoted / "baseline", "--restore", restored,
                     "--recovery-option", "parallel-validation", "--minimum-slack-seconds", 120,
                     "--output", target / "impact", expected=code)
        report = json.loads(stdout)
        assert report == json.loads((target / "impact" / "impact.json").read_bytes()), case
        assert report["status"] == status, case
        assert report["removed_handoff_checks"] == removed, case
        assert report["rollback_slack"]["shortfall_seconds"] == shortfall, case
        brief = (target / "impact" / "impact.md").read_text(encoding="utf-8")
        if case == "label-only":
            assert report["label_change"]["after"] == "Two-site cutover", case
            assert "Two-site retry → Two-site cutover" in brief, case
        elif case == "missing-optics":
            assert "- Site B optics" in brief, case
        else:
            assert "- Shortfall: 5 min 0 sec" in brief, case
        print(f"{case}: {status} (exit {code})")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("promoter", "comparator", "guard", "output"):
        parser.add_argument(f"--{name}", required=True, type=Path)
    args = parser.parse_args()
    replay((args.promoter, args.comparator, args.guard), args.output)
