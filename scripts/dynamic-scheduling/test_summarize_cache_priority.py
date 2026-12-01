"""Paired comparisons and incomplete-run denominators must remain explicit."""

import importlib.util
import json
import math
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("cache_summary", Path(__file__).with_name("summarize-cache-priority.py"))
summary = importlib.util.module_from_spec(spec)
spec.loader.exec_module(summary)


class CacheSummaryTests(unittest.TestCase):
    def test_ratios_are_paired_and_incomplete_pairs_do_not_enter_the_estimate(self):
        rows = []
        metrics = ("total_ms", "batch_ms", "throughput_per_s", "mean_flow_ms", "resume_flow_ms",
                   "cold_mean_flow_ms", "cold_max_flow_ms", "computed_prompt_tokens")
        for round_, baseline, candidate in [(0, 10, 5), (1, 100, 90)]:
            for arm, value in [("baseline", baseline), ("combined", candidate)]:
                rows.append(dict.fromkeys(metrics, value) | {
                    "round": round_, "scenario": "pressure", "arm": arm, "status": "passed"})
        rows.append({"round": 2, "scenario": "pressure", "arm": "combined", "status": "failed"})
        result = summary.paired_summary(rows)[0]
        self.assertEqual(result["pairs"], 2)
        self.assertAlmostEqual(result["change_percent"], 100 * (math.sqrt(.5 * .9) - 1))
        self.assertAlmostEqual(result["min_change_percent"], -50)
        self.assertAlmostEqual(result["max_change_percent"], -10)

    def test_missing_trials_are_retained_and_cannot_be_reported_as_a_complete_run(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan = {"phase": "qualification", "planned": 1, "cells": [{"round": 0, "scenario": "pressure", "arm": "baseline"}],
                    "model_sha256": "model", "executable_sha256": "engine", "source_sha256": {}, "scope": "fixture"}
            (root / "plan.json").write_text(json.dumps(plan))
            with self.assertRaisesRegex(ValueError, "incomplete phase"):
                summary.analyze(root)
            rows, comparisons, manifest = summary.analyze(root, allow_incomplete=True)
            self.assertEqual(rows[0]["status"], "not_run")
            self.assertEqual(comparisons, [])
            self.assertEqual(manifest["planned"], 1)
            self.assertEqual(manifest["not_run"], 1)
            self.assertEqual(manifest["inference_calls_attempted"], 0)
            plan["cells"].append(plan["cells"][0])
            plan["planned"] = 2
            (root / "plan.json").write_text(json.dumps(plan))
            with self.assertRaisesRegex(ValueError, "duplicate or inconsistent"):
                summary.analyze(root, allow_incomplete=True)


if __name__ == "__main__":
    unittest.main()
