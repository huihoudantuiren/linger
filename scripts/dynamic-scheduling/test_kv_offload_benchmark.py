"""Fail-closed boundaries for the owned KV persistence experiment."""

import importlib.util
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("kv_benchmark", Path(__file__).with_name("kv-offload-benchmark.py"))
benchmark = importlib.util.module_from_spec(spec)
spec.loader.exec_module(benchmark)


class KVBoundaryTests(unittest.TestCase):
    def test_each_resource_stop_is_enforced(self):
        normal = {"root_free_gib": 2, "work_free_gib": 10, "mem_available_gib": 16,
                  "load_1": 1, "logical_cpus": 8}
        benchmark.check_resources(normal)
        for key, value in [("root_free_gib", .5), ("work_free_gib", 4),
                           ("mem_available_gib", 4), ("load_1", 5)]:
            with self.subTest(key=key), self.assertRaisesRegex(RuntimeError, "resource stop"):
                benchmark.check_resources(dict(normal, **{key: value}))

    def test_restored_count_and_bytes_must_match_the_actual_snapshot(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "state.bin"
            path.write_bytes(b"owned-state")
            saved = {"n_saved": 128, "n_written": 11}
            restored = {"n_restored": 128, "n_read": 11}
            benchmark.verify_snapshot(saved, restored, path)
            for bad in [dict(restored, n_restored=0), dict(restored, n_read=10)]:
                with self.assertRaisesRegex(ValueError, "count/size"):
                    benchmark.verify_snapshot(saved, bad, path)
            path.write_bytes(b"truncated")
            with self.assertRaisesRegex(ValueError, "count/size"):
                benchmark.verify_snapshot(saved, restored, path)

    def test_http_success_with_an_empty_snapshot_is_not_a_valid_restore(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "state.bin"
            path.write_bytes(b"")
            with self.assertRaisesRegex(ValueError, "count/size"):
                benchmark.verify_snapshot({"n_saved": 0, "n_written": 0},
                                          {"n_restored": 0, "n_read": 0}, path)


if __name__ == "__main__":
    unittest.main()
