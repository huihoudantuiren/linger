"""Accounting and control boundaries for the cache-capacity experiment."""

import importlib.util
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

spec = importlib.util.spec_from_file_location("cache_priority", Path(__file__).with_name("cache-priority-benchmark.py"))
benchmark = importlib.util.module_from_spec(spec)
spec.loader.exec_module(benchmark)


class CachePriorityBoundaryTests(unittest.TestCase):
    def test_queue_reader_preserves_logs_and_buffered_protocol_records(self):
        read_fd, write_fd = os.pipe()
        records = [{"event": "model_queue.acquired", "level": "info"},
                   {"type": "dispatch", "id": "resume-A"}, {"type": "done"}]
        try:
            os.write(write_fd, ("\n".join(json.dumps(r) for r in records) + "\n").encode())
            with os.fdopen(read_fd, "rb", buffering=0) as stream:
                queue = benchmark.QueueProcess(None, Path("."))
                queue.process = SimpleNamespace(stdout=stream)
                self.assertEqual(queue.read(), records[1])
                self.assertEqual(queue.read(), records[2])
                self.assertEqual(queue.events, records)
        finally:
            os.close(write_fd)

    def test_every_planned_cell_is_unique_and_controls_are_counted(self):
        for phase, count in (("qualification", 8), ("measured", 32)):
            cells = benchmark.planned_cells(phase)
            self.assertEqual(len(cells), count)
            self.assertEqual(len({(c["round"], c["scenario"], c["arm"]) for c in cells}), count)
        measured = benchmark.planned_cells("measured")
        self.assertEqual(sum(c["scenario"] == "pressure" for c in measured), 20)
        self.assertEqual(sum(c["scenario"] == "fits-cache" for c in measured), 6)
        self.assertEqual(sum(c["scenario"] == "no-hints" for c in measured), 6)

    def test_ablation_does_not_refresh_observation_time_or_invent_a_hit(self):
        cache = {"observedAtMs": 123, "promptTokens": 200, "cachedTokens": 128}
        tool = benchmark.runtime_hints("pressure", "tool-only", cache, 456)
        affinity = benchmark.runtime_hints("pressure", "cache-only", cache, 456)
        self.assertEqual(tool, {"waitingForTools": False, "toolReadyAtMs": 456})
        self.assertEqual(affinity, {"waitingForTools": False, "cache": cache})
        self.assertIs(affinity["cache"], cache)
        self.assertIsNone(benchmark.runtime_hints("no-hints", "combined", cache, 456))

    def test_owned_server_rejects_disabled_or_unbounded_native_cache(self):
        for value in (0, -1, 129, True, 64.5):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as root:
                path = Path(root)
                args = SimpleNamespace(temp_parent=path, cache_ram_mib=value)
                server = benchmark.kv.OwnedServer(args, path, True)
                with self.assertRaisesRegex(ValueError, "native RAM cache"):
                    server.__enter__()
                self.assertIsNone(server.process)


if __name__ == "__main__":
    unittest.main()
