"""Checks that incomplete evidence and concurrency errors cannot disappear."""

import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("summary", Path(__file__).with_name("summarize-tool-granularity.py"))
summary = importlib.util.module_from_spec(spec)
spec.loader.exec_module(summary)


class ToolSummaryTests(unittest.TestCase):
    def test_time_partition_preserves_overlap(self):
        result = summary.partition([
            {"kind": "model", "start_ms": 0, "end_ms": 4},
            {"kind": "tool", "start_ms": 2, "end_ms": 6},
        ], 10)
        self.assertEqual(result, {"model_only_ms": 2, "tool_only_ms": 2, "model_tool_overlap_ms": 2, "other_ms": 4})

    def test_false_single_model_bound_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "concurrency"):
            summary.partition([{"kind": "model", "start_ms": 0, "end_ms": 4}] * 2, 10)

    def test_out_of_window_time_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "interval"):
            summary.partition([{"kind": "tool", "start_ms": -1, "end_ms": 4}], 10)

    def test_incomplete_matrix_requires_explicit_handling(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root/"plan.json").write_text(json.dumps({"rounds": 1, "workloads": ["model-only"], "model_ms": [0], "arms": ["serial-turns", "overlap-two"]}))
            sample = root/"r0-model-only-m0-serial-turns"
            sample.mkdir()
            (sample/"trial.json").write_text(json.dumps({"id": sample.name, "round": 0, "workload": "model-only", "model_ms": 0,
                                                       "arm": "serial-turns", "status": "failed", "errors": ["resource stop"]}))
            with self.assertRaisesRegex(ValueError, "incomplete"):
                summary.load_run(root)
            _, rows, counts = summary.load_run(root, allow_incomplete=True)
            self.assertEqual(counts, {"planned": 2, "attempted": 1, "passed": 0, "failed": 1, "not_run": 1})
            self.assertEqual({r["status"] for r in rows.values()}, {"failed", "not-run"})

    def test_duplicate_identity_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root/"plan.json").write_text(json.dumps({"rounds": 1, "workloads": ["model-only"], "model_ms": [0], "arms": ["serial-turns"]}))
            for name in ("first", "second"):
                sample = root/name
                sample.mkdir()
                (sample/"trial.json").write_text(json.dumps({"id": name, "round": 0, "workload": "model-only", "model_ms": 0,
                                                           "arm": "serial-turns", "status": "failed"}))
            with self.assertRaisesRegex(ValueError, "duplicate"):
                summary.load_run(root, allow_incomplete=True)

    def test_geometric_changes_use_paired_ratios(self):
        self.assertAlmostEqual(summary.geometric_change([0.5, 2]), 0)

    def test_success_requires_complete_request_and_interval_counts(self):
        row = {"workload": "model-only", "arm": "serial-turns", "model_requests": 2, "tool_calls": 0,
               "peak_backend": 1, "native_reuses": 2, "errors": [], "flow_ms": [4, 8], "batch_ms": 10,
               "intervals": [{"kind": "model", "start_ms": 1, "end_ms": 3}, {"kind": "model", "start_ms": 5, "end_ms": 7}],
               "output_sha256": {}, "tool_cpu_ms": 0, "tool_max_rss_kib": 0}
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(summary.verify_passed(row, Path(directory))["model_only_ms"], 4)
            with self.assertRaisesRegex(ValueError, "intervals"):
                summary.verify_passed(dict(row, intervals=row["intervals"][:1]), Path(directory))
            with self.assertRaisesRegex(ValueError, "counts"):
                summary.verify_passed(dict(row, model_requests=1), Path(directory))

    def test_tool_hashes_are_checked_against_actual_effects(self):
        row = {"workload": "independent-sqlite", "arm": "serial-turns", "model_requests": 8, "tool_calls": 6,
               "peak_backend": 1, "native_reuses": 2, "errors": [], "flow_ms": [15, 30], "batch_ms": 30,
               "intervals": [{"kind": "model", "start_ms": i*2, "end_ms": i*2+1} for i in range(8)]
                            + [{"kind": "tool", "start_ms": i*2+1, "end_ms": i*2+2} for i in range(6)],
               "output_sha256": {f"{w}-{s}.json": "0"*64 for w in "AB" for s in ("left", "right", "merge")}}
        with tempfile.TemporaryDirectory() as directory:
            for name in row["output_sha256"]:
                (Path(directory)/name).write_text('{"rows": 0, "sum": 0}')
            with self.assertRaisesRegex(ValueError, "effect"):
                summary.verify_passed(row, Path(directory))


if __name__ == "__main__":
    unittest.main()
