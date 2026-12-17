"""Preview the operational impact of a verified cutover baseline restore."""

import argparse
import hashlib
from html import escape
import json
from pathlib import Path
import shutil
import sys


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def parse(raw):
    value = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_keys)
    # Reject non-finite numbers, including values that overflow during parsing.
    canonical(value)
    return value


def canonical(value):
    return json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":"))


def sha256(raw):
    return hashlib.sha256(raw).hexdigest()


def read_baseline(root):
    if not root.is_dir():
        raise ValueError(f"missing baseline directory: {root}")
    reports, hashes = {}, {}
    for path in sorted(root.rglob("*.json")):
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"expected a regular JSON report: {path}")
        name = path.relative_to(root).as_posix()
        raw = path.read_bytes()
        reports[name] = parse(raw)
        hashes[name] = sha256(raw)
    return reports, sha256(canonical(hashes).encode("utf-8"))


def report_file(reports, filename):
    matches = [name for name in reports if Path(name).name == filename]
    if len(matches) != 1:
        raise ValueError(f"expected exactly one {filename}")
    return matches[0]


def indexed_entries(items, key, source):
    if not isinstance(items, list):
        raise ValueError(f"{source} must be a list")
    indexed = {}
    for item in items:
        value = item.get(key) if isinstance(item, dict) else None
        if not isinstance(value, str) or not value.strip() or value in indexed:
            raise ValueError(f"{source} requires unique, nonempty {key} values")
        indexed[value] = item
    return indexed


def impact_inputs(reports, option):
    summary_name = report_file(reports, "summary.json")
    title = reports[summary_name]["report_title"]
    if not isinstance(title, str) or not title.strip():
        raise ValueError("summary.json requires a nonempty report_title")
    handoff = reports[report_file(reports, "handoff.json")]
    checks = indexed_entries(handoff["open_items"], "check", "handoff open_items")
    recovery = reports[report_file(reports, "recovery-options.json")]
    options = indexed_entries(recovery["options"], "id", "recovery options")
    if option not in options:
        raise ValueError(f"recovery option is missing: {option}")
    slack = options[option]["rollback_slack_seconds"]
    if type(slack) is not int:
        raise ValueError("rollback_slack_seconds must be an integer")
    return summary_name, title, checks, slack


def analyze(active_path, restore_path, option, minimum):
    verdict = parse((restore_path / "verdict.json").read_bytes())
    if verdict["status"] != "restore_ready" or verdict["mismatches"] != []:
        raise ValueError("expected a successful Restore Guard verdict")
    active, active_hash = read_baseline(active_path)
    restored, restored_hash = read_baseline(restore_path / "restored-baseline")
    if active_hash != verdict["active_baseline_sha256"]:
        raise ValueError("active baseline no longer matches the Restore Guard verdict")
    if (restored_hash != verdict["archived_baseline_sha256"]
            or len(restored) != verdict["restored_report_count"]):
        raise ValueError("restored baseline no longer matches the Restore Guard verdict")

    old_file, old_title, old_checks, old_slack = impact_inputs(active, option)
    new_file, new_title, new_checks, new_slack = impact_inputs(restored, option)
    removed = sorted(old_checks.keys() - new_checks.keys())
    added = sorted(new_checks.keys() - old_checks.keys())
    changed = sorted(name for name in active.keys() | restored.keys()
                     if name not in active or name not in restored
                     or canonical(active[name]) != canonical(restored[name]))
    label = None
    if old_title != new_title:
        label = {"file": new_file, "path": "/report_title", "before": old_title, "after": new_title}
    only_label = (old_file == new_file and changed == [new_file]
                  and canonical({**active[old_file], "report_title": new_title})
                  == canonical(restored[new_file]))
    shortfall = max(0, minimum - new_slack)
    if shortfall:
        status = "blocked"
    elif changed and not only_label:
        status = "reapproval_required"
    else:
        status = "ready_for_review"

    return {
        "status": status,
        "active_baseline_sha256": active_hash,
        "restored_baseline_sha256": restored_hash,
        "changed_reports": changed,
        "label_change": label,
        "removed_handoff_checks": removed,
        "added_handoff_checks": added,
        "rollback_slack": {"option": option, "active_seconds": old_slack,
                           "restored_seconds": new_slack, "minimum_seconds": minimum,
                           "shortfall_seconds": shortfall},
    }


def markdown(report):
    def safe(value):
        return "".join("\\" + c if c in "\\`*_{}[]~|" else c
                       for c in escape(" ".join(value.split()), quote=False))

    slack = report["rollback_slack"]
    verdict = report["status"].replace("_", " ").upper()
    lines = ["# Cutover restore impact", "", f"**{verdict}**", "",
             "## Rollback slack", "",
             f"- Recovery option: {safe(slack['option'])}",
             f"- Active: {slack['active_seconds']} seconds",
             f"- Restored: {slack['restored_seconds']} seconds",
             f"- Required: {slack['minimum_seconds']} seconds"]
    if slack["shortfall_seconds"]:
        minutes, seconds = divmod(slack["shortfall_seconds"], 60)
        lines.append(f"- Shortfall: {minutes} min {seconds} sec")
    if report["label_change"]:
        edit = report["label_change"]
        lines.extend(["", "## Report label", "",
                      f"- {safe(edit['file'])} {edit['path']}: {safe(edit['before'])} → {safe(edit['after'])}"])
    for title, key in (("Removed handoff checks", "removed_handoff_checks"),
                       ("Added handoff checks", "added_handoff_checks"),
                       ("Changed reports", "changed_reports")):
        if report[key]:
            lines.extend(["", f"## {title}", "", *(f"- {safe(item)}" for item in report[key])])
    return "\n".join(lines) + "\n"


def write_outputs(output, report):
    output.mkdir()
    try:
        (output / "impact.md").write_text(markdown(report), encoding="utf-8")
        (output / "impact.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    except OSError:
        shutil.rmtree(output)
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("active", "restore", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--recovery-option", required=True)
    parser.add_argument("--minimum-slack-seconds", type=int, required=True)
    args = parser.parse_args(argv)
    try:
        output = args.output.resolve()
        if args.minimum_slack_seconds < 0:
            raise ValueError("minimum rollback slack must be nonnegative")
        if output.exists() or any(output.is_relative_to(root.resolve()) for root in (args.active, args.restore)):
            raise ValueError("output must be new and outside both input directories")
        report = analyze(args.active, args.restore, args.recovery_option, args.minimum_slack_seconds)
        write_outputs(output, report)
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
        print(f"Invalid impact input: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    return int(report["status"] != "ready_for_review")


if __name__ == "__main__":
    sys.exit(main())
