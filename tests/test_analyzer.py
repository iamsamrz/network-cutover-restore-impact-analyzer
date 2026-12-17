import contextlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import analyzer

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class ImpactTests(unittest.TestCase):
    def setUp(self):
        root = self.enter_directory()
        self.examples = root / "examples"
        self.output = root / "output"
        shutil.copytree(EXAMPLES, self.examples, ignore=shutil.ignore_patterns("*.py"))
        self.active = self.examples / "active"

    def enter_directory(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        return Path(directory.name)

    def invoke(self, case="label-only", minimum="120", option="parallel-validation", output=None):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = analyzer.main([
                "--active", str(self.active), "--restore", str(self.examples / case / "restore"),
                "--output", str(output or self.output), "--recovery-option", option,
                "--minimum-slack-seconds", minimum,
            ])
        return code, stdout.getvalue(), stderr.getvalue()

    def test_two_site_cases(self):
        for case, code, status, text in [
            ("label-only", 0, "ready_for_review", "Two-site retry → Two-site cutover"),
            ("missing-optics", 1, "reapproval_required", "- Site B optics"),
            ("low-slack", 1, "blocked", "Shortfall: 5 min 0 sec"),
        ]:
            with self.subTest(case=case):
                output = self.output.with_name(case)
                result, stdout, stderr = self.invoke(case, output=output)
                self.assertEqual((result, stderr), (code, ""))
                report = json.loads(stdout)
                self.assertEqual(report["status"], status)
                self.assertEqual(json.loads((output / "impact.json").read_bytes()), report)
                self.assertIn(text, (output / "impact.md").read_text())
                if case == "missing-optics":
                    self.assertEqual(report["removed_handoff_checks"], ["Site B optics"])
                if case == "low-slack":
                    self.assertEqual(report["rollback_slack"]["shortfall_seconds"], 300)
        self.assertEqual(analyzer.read_baseline(self.active), analyzer.read_baseline(EXAMPLES / "active"))

    def test_fingerprints_reject_edits_to_either_input(self):
        archive = self.examples / "label-only/restore/restored-baseline/summary.json"
        active = self.active / "summary.json"
        for source, role in ((archive, "restored"), (active, "active")):
            original = source.read_bytes()
            source.write_bytes(original + b"\n")
            code, stdout, stderr = self.invoke()
            self.assertEqual((code, stdout), (2, ""))
            self.assertIn(f"{role} baseline no longer matches", stderr)
            self.assertFalse(self.output.exists())
            source.write_bytes(original)

    def test_rejects_bad_policy_or_overwrite(self):
        for kwargs, error in [
            ({"minimum": "-1"}, "nonnegative"),
            ({"option": "not-in-plan"}, "missing"),
            ({"output": self.active / "nested"}, "outside"),
        ]:
            self.assertIn(error, self.invoke(**kwargs)[2])
        self.output.mkdir()
        self.assertEqual(self.invoke()[0], 2)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_strict_json_and_report_models(self):
        for raw in (b'{"a":1,"a":2}', b'{"a":1e999}', b'{"a":NaN}'):
            with self.assertRaises(ValueError):
                analyzer.parse(raw)
        with self.assertRaisesRegex(ValueError, "unique"):
            analyzer.indexed_entries([{"check": "same"}] * 2, "check", "checks")
        with self.assertRaisesRegex(ValueError, "exactly one"):
            analyzer.report_file({"summary.json": {}, "nested/summary.json": {}}, "summary.json")

    def test_rejects_unsuccessful_restore_verdict(self):
        verdict = self.examples / "label-only/restore/verdict.json"
        content = json.loads(verdict.read_bytes())
        content["status"] = "blocked"
        verdict.write_text(json.dumps(content), encoding="utf-8")
        code, stdout, stderr = self.invoke()
        self.assertEqual((code, stdout), (2, ""))
        self.assertIn("expected a successful Restore Guard verdict", stderr)
        self.assertFalse(self.output.exists())

    def test_rejects_missing_report_directory_and_symlink(self):
        with self.assertRaisesRegex(ValueError, "missing baseline directory"):
            analyzer.read_baseline(self.active / "missing")
        (self.active / "alias.json").symlink_to(self.active / "summary.json")
        self.assertIn("expected a regular JSON report", self.invoke()[2])
        self.assertFalse(self.output.exists())

    def test_rejects_invalid_report_fields(self):
        reports, _ = analyzer.read_baseline(self.active)
        with self.assertRaisesRegex(ValueError, "must be a list"):
            analyzer.indexed_entries({}, "check", "handoff open_items")
        option = reports["recovery-options.json"]["options"][0]
        option["rollback_slack_seconds"] = True
        with self.assertRaisesRegex(ValueError, "must be an integer"):
            analyzer.impact_inputs(reports, "parallel-validation")
        reports["summary.json"]["report_title"] = " "
        with self.assertRaisesRegex(ValueError, "nonempty report_title"):
            analyzer.impact_inputs(reports, "parallel-validation")

    def test_ready_cli_exit_and_no_changes(self):
        restore = self.examples / "label-only/restore"
        restored = restore / "restored-baseline"
        shutil.copyfile(self.active / "summary.json", restored / "summary.json")
        report, fingerprint = analyzer.read_baseline(restored)
        self.assertEqual(len(report), 3)
        verdict = restore / "verdict.json"
        data = json.loads(verdict.read_bytes())
        verdict.write_text(json.dumps({**data, "archived_baseline_sha256": fingerprint}), encoding="utf-8")
        result = subprocess.run([
            sys.executable, str(EXAMPLES.parent / "analyzer.py"), "--active", str(self.active),
            "--restore", str(restore), "--output", str(self.output),
            "--minimum-slack-seconds", "120", "--recovery-option", "parallel-validation",
        ], capture_output=True, text=True, check=False)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "ready_for_review")
        self.assertEqual(report["changed_reports"], [])
        self.assertIsNone(report["label_change"])

    def test_failed_export_cleans_up(self):
        with patch.object(Path, "write_text", side_effect=OSError("simulated error")):
            self.assertIn("simulated error", self.invoke()[2])
        self.assertFalse(self.output.exists())
