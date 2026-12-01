"""Bounded workload, real-tool identity and nonblocking protocol checks."""

import importlib.util
import json
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import tempfile

spec = importlib.util.spec_from_file_location(
    "persistent_service", Path(__file__).with_name("persistent-service-benchmark.py"))
benchmark = importlib.util.module_from_spec(spec)
spec.loader.exec_module(benchmark)


class PersistentServiceTests(unittest.TestCase):
    def test_checkpoint_continues_unattempted_cells_without_replacing_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            artifact = root / "artifact"
            artifact.touch()
            args = SimpleNamespace(server=artifact, model=artifact, node=artifact,
                temp_parent=root, output=root / "evidence", phase="qualification",
                resume=False, max_cells=1)
            calls = []
            def trial(arguments, cell, expected):
                calls.append(cell)
                directory = arguments.output / f"r{cell['round']}-{cell['scenario']}-{cell['arm']}"
                directory.mkdir()
                evidence = {"generation": {"example": [42]}, "effects": {"tool": "test"},
                            "fixture_sha256": "test"}
                (directory / "trial.json").write_text(json.dumps(
                    dict(cell, **evidence, status="passed", cleanup_confirmed=True)))
                return evidence
            with patch.object(benchmark.argparse.ArgumentParser, "parse_args", return_value=args), \
                    patch.object(benchmark.kv, "digest", return_value=benchmark.kv.MODEL_SHA256), \
                    patch.object(benchmark, "run_trial", side_effect=trial):
                benchmark.main()
                first = args.output / "r0-resident-baseline/trial.json"
                before = first.read_bytes()
                args.resume = True
                benchmark.main()
                self.assertEqual([c["arm"] for c in calls], ["baseline", "runtime"])
                self.assertEqual(first.read_bytes(), before)
                self.assertEqual(len(list(args.output.glob('*/trial.json'))), 2)
                plan = args.output / "plan.json"
                value = json.loads(plan.read_text())
                value["source_sha256"]["extra"] = "modified"
                plan.write_text(json.dumps(value))
                with self.assertRaisesRegex(ValueError, "identity changed"):
                    benchmark.main()
                self.assertEqual(len(calls), 2)

    def test_resume_keeps_resource_failures_and_rejects_other_failures(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            artifact = root / "artifact"
            artifact.touch()
            args = SimpleNamespace(server=artifact, model=artifact, node=artifact,
                temp_parent=root, output=root / "evidence", phase="qualification",
                resume=False, max_cells=1)
            def failed_trial(arguments, cell, expected):
                directory = arguments.output / f"r{cell['round']}-{cell['scenario']}-{cell['arm']}"
                directory.mkdir()
                (directory / "trial.json").write_text(json.dumps(dict(cell,
                    status="failed", cleanup_confirmed=True, resource_stopped=True)))
                raise RuntimeError("fixture resource stop")
            with patch.object(benchmark.argparse.ArgumentParser, "parse_args", return_value=args), \
                    patch.object(benchmark.kv, "digest", return_value=benchmark.kv.MODEL_SHA256), \
                    patch.object(benchmark, "run_trial", side_effect=failed_trial) as run:
                with self.assertRaises(RuntimeError): benchmark.main()
                args.resume = True
                first = args.output / "r0-resident-baseline/trial.json"
                before = first.read_bytes()
                with self.assertRaises(RuntimeError): benchmark.main()
                self.assertEqual(run.call_args.args[1]["arm"], "runtime")
                self.assertEqual(first.read_bytes(), before)
                value = json.loads(first.read_text()); value["resource_stopped"] = False
                first.write_text(json.dumps(value))
                with self.assertRaisesRegex(ValueError, "non-resource failure"):
                    benchmark.main()
                self.assertEqual(run.call_count, 2)

    def test_pairing_and_budget_include_every_attempt(self):
        count = 0
        for phase, expected in (("qualification", 8), ("measured", 24)):
            cells = benchmark.planned_cells(phase)
            self.assertEqual(len(cells), expected)
            self.assertEqual(len({tuple(c.values()) for c in cells}), expected)
            for scenario in benchmark.SCENARIOS:
                arms = [c["arm"] for c in cells if c["scenario"] == scenario]
                self.assertEqual(arms.count("baseline"), arms.count("runtime"))
            count += len(cells) * 12
        self.assertEqual(count, 384)
        cells = benchmark.planned_cells("measured")
        self.assertNotEqual(cells[0]["arm"], cells[8]["arm"])

    def test_tools_produce_deterministic_task_specific_results(self):
        first = benchmark.run_memory_tool("amber", 1, 0)
        again = benchmark.run_memory_tool("amber", 1, 0)
        other = benchmark.run_memory_tool("coral", 1, 0)
        self.assertEqual(first["result"], {"count": 256, "sum": 32896, "turn": 1})
        self.assertEqual(first["sha256"], again["sha256"])
        self.assertNotEqual(first["sha256"], other["sha256"])
        self.assertLessEqual(first["ready_at_ms"], again["ready_at_ms"])

    def test_nonblocking_reader_handles_logs_and_split_records(self):
        read_fd, write_fd = os.pipe()
        try:
            with os.fdopen(read_fd, "rb", buffering=0) as stream:
                queue = benchmark.ServiceQueue(None, Path("."))
                queue.process = SimpleNamespace(stdout=stream)
                self.assertIsNone(queue.poll())
                os.write(write_fd, b'{"event":"queue.acquired"}\n{"type":"dis')
                self.assertIsNone(queue.poll())
                self.assertIsNone(queue.poll())
                os.write(write_fd, b'patch","id":"amber","turn":0}\n')
                self.assertEqual(queue.poll(), {"type": "dispatch", "id": "amber", "turn": 0})
                self.assertEqual(len(queue.events), 2)
                self.assertIsNone(queue.poll())
        finally:
            os.close(write_fd)

    def test_controls_keep_native_cache_and_change_one_declared_factor(self):
        resident = benchmark.settings("resident")
        pressure = benchmark.settings("constrained")
        delayed = benchmark.settings("delayed")
        changed = benchmark.settings("changed-prefix")
        self.assertEqual(pressure | {"cache_ram_mib": 128}, resident)
        self.assertEqual(delayed | {"tool_delay_s": 0.02}, pressure)
        self.assertEqual(changed | {"mutate_prefix": False}, resident)
        with self.assertRaises(ValueError):
            benchmark.settings("unknown")


if __name__ == "__main__":
    unittest.main()
