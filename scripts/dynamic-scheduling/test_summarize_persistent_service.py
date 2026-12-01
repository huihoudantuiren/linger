"""Pairing, incomplete attempts and malformed-evidence rejection."""

import importlib.util
import json
import math
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location(
    "summarize_persistent", Path(__file__).with_name("summarize-persistent-service.py"))
analysis = importlib.util.module_from_spec(spec)
spec.loader.exec_module(analysis)


class PersistentAnalysisTests(unittest.TestCase):
    def test_pairing_uses_within_round_ratios_and_excludes_failed_or_unpaired(self):
        rows = []
        for round_, arm, value in ((0, "baseline", 10), (0, "runtime", 5),
                                  (1, "baseline", 20), (1, "runtime", 30),
                                  (2, "baseline", 500)):
            rows.append(dict(round=round_, scenario="resident", arm=arm, status="passed",
                             **{key: value for key in analysis.METRICS}))
        rows.append(dict(round=2, scenario="resident", arm="runtime", status="failed"))
        summary = analysis.paired_summary(rows)
        self.assertEqual(len(summary), len(analysis.METRICS))
        for row in summary:
            self.assertEqual(row["pairs"], 2)
            self.assertAlmostEqual(row["change_percent"], 100 * (math.sqrt(.75) - 1))
            self.assertEqual(json.loads(row["paired_changes_percent"]), [-50, 50])

    def test_incomplete_phase_requires_explicit_accounting(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cells = [{"round": 0, "scenario": "resident", "arm": arm}
                     for arm in ("baseline", "runtime")]
            plan = {"phase": "qualification", "cells": cells, "planned": 2,
                    "source_sha256": {}, "model_sha256": "test", "executable_sha256": "test",
                    "scope": "unit fixture"}
            (root / "plan.json").write_text(json.dumps(plan))
            directory = root / "r0-resident-baseline"
            directory.mkdir()
            (directory / "trial.json").write_text(json.dumps(
                dict(cells[0], status="failed", errors=[{"type": "ResourceStop"}])))
            with self.assertRaisesRegex(ValueError, "incomplete phase"):
                analysis.analyze(root)
            rows, summary, manifest = analysis.analyze(root, allow_incomplete=True)
            self.assertEqual([r["status"] for r in rows], ["failed", "not_run"])
            self.assertEqual(summary, [])
            self.assertEqual((manifest["planned"], manifest["passed"], manifest["failed"], manifest["not_run"]), (2, 0, 1, 1))
            self.assertEqual(manifest["inference_calls_attempted"], 0)
            plan["cells"].append(cells[0])
            (root / "plan.json").write_text(json.dumps(plan))
            with self.assertRaisesRegex(ValueError, "denominator"):
                analysis.analyze(root, allow_incomplete=True)

    def test_incomplete_cleanup_and_changed_controls_cannot_be_successes(self):
        with self.assertRaisesRegex(ValueError, "cleanup"):
            analysis.validate_trial({"errors": [], "cleanup_confirmed": False}, Path("."))
        with self.assertRaisesRegex(ValueError, "controls"):
            analysis.validate_trial({"errors": [], "cleanup_confirmed": True,
                                     "scenario": "resident", "configuration": {}}, Path("."))

    def test_failed_model_response_is_not_a_zero_time_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "requests.json").write_text(json.dumps([
                {"path": "/completion", "status": "failed"}]))
            row = {"errors": [], "cleanup_confirmed": True, "scenario": "resident",
                   "configuration": {"cache_ram_mib": 128, "tool_delay_s": .02, "mutate_prefix": False}}
            with self.assertRaisesRegex(ValueError, "failed request"):
                analysis.validate_trial(row, root)


if __name__ == "__main__":
    unittest.main()
