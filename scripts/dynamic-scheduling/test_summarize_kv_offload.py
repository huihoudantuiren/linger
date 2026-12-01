"""Keep warm-up costs and failed attempts visible in KV comparisons."""

import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("kv_summary", Path(__file__).with_name("summarize-kv-offload.py"))
summary = importlib.util.module_from_spec(spec)
spec.loader.exec_module(summary)


class KVSummaryTests(unittest.TestCase):
    def test_warmup_cannot_disappear_from_total(self):
        row = {"arm": "warm-native-ram", "request_count": 4, "total_ms": 12, "after_warmup_ms": 4}
        requests = [{"label": label, "path": "/completion", "status": "completed", "elapsed_ms": elapsed}
                    for label, elapsed in [("warmup", 8), ("first", 1), ("other", 1), ("resume", 1)]]
        summary.timing_boundaries(row, requests)
        with self.assertRaisesRegex(ValueError, "boundary"):
            summary.timing_boundaries(dict(row, total_ms=3), requests)
        with self.assertRaisesRegex(ValueError, "serial inference"):
            summary.timing_boundaries(dict(row, total_ms=5), requests)

    def test_missing_warmup_and_failed_calls_are_rejected(self):
        row = {"arm": "warm-native-ram", "request_count": 4, "total_ms": 20, "after_warmup_ms": 10}
        with self.assertRaisesRegex(ValueError, "identities"):
            summary.timing_boundaries(row, [])
        calls = [{"label": label, "path": "/completion", "status": "completed", "elapsed_ms": 1}
                 for label in ["warmup", "first", "other", "resume"]]
        calls[0]["status"] = "failed"
        with self.assertRaisesRegex(ValueError, "failed"):
            summary.timing_boundaries(row, calls)

    def test_incomplete_phase_retains_failed_and_unrun_cells(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root/"plan.json").write_text(json.dumps({"rounds": 1, "arms": ["native-ram", "recompute"]}))
            sample = root/"r0-native-ram"
            sample.mkdir()
            (sample/"trial.json").write_text(json.dumps({"id": sample.name, "round": 0, "arm": "native-ram",
                                                       "status": "failed", "errors": ["resource stop"]}))
            with self.assertRaisesRegex(ValueError, "incomplete"):
                summary.load_run(root)
            _, rows, counts = summary.load_run(root, True)
            self.assertEqual((counts["passed"], counts["failed"], counts["not_run"]), (0, 1, 1))
            self.assertEqual({r["status"] for r in rows.values()}, {"failed", "not-run"})

    def test_pair_changes_use_geometric_ratios(self):
        self.assertAlmostEqual(summary.change([.5, 2]), 0)


if __name__ == "__main__":
    unittest.main()
