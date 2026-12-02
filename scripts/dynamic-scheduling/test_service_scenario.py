"""Configuration bounds and configured closed-loop evidence, without a model."""

from copy import deepcopy
from contextlib import redirect_stdout, redirect_stderr
import importlib.util
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("service_scenario", Path(__file__).with_name("service-scenario.py"))
scenario = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scenario)
service = scenario.service
spec = importlib.util.spec_from_file_location("scenario_analysis", Path(__file__).with_name("summarize-persistent-service.py"))
analysis = importlib.util.module_from_spec(spec)
spec.loader.exec_module(analysis)
EXAMPLE = Path(__file__).with_name("scenarios") / "personal-agent-mixed.json"


class FakeProcess:
    pid = os.getpid()
    closed = False

    def poll(self):
        return 0 if self.closed else None

    def wait(self, timeout):
        self.closed = True
        return 0


class FakeServer:
    def __init__(self, args, directory, native_ram):
        self.process = FakeProcess()
        self.props = {"build_info": "scripted unit-test fixture"}
        self.startup_ms = 0
        self.requests = []

    def __enter__(self):
        return self

    def __exit__(self, *unused):
        self.process.closed = True

    def tokenize(self, text):
        return list(text.encode())

    def infer(self, tokens, count, label):
        time.sleep(.002)
        response = {"tokens": [42] * count, "tokens_predicted": count,
                    "timings": {"cache_n": 0, "prompt_n": len(tokens), "prompt_ms": 2}}
        self.requests.append({"label": label, "path": "/completion", "status": "completed", "response": response})
        return response


class FakeQueue:
    def __init__(self, node, directory, driver):
        self.directory = directory
        self.process = FakeProcess()
        self.startup_ms = 0
        self.pending = []
        self.active = None
        self.events = []

    def __enter__(self):
        return self

    def __exit__(self, *unused):
        self.process.closed = True
        (self.directory / "queue-events.json").write_text(json.dumps(self.events))

    def write(self, value):
        if "enabled" in value:
            self.definitions = {t["id"]: t for t in value["tasks"]}
        elif value["type"] == "enqueue":
            self.pending.extend(value["requests"])
        elif value["type"] == "complete":
            assert self.active == (value["id"], value["turn"])
            self.active = None
        elif value["type"] == "close":
            assert not self.pending and self.active is None
            self.events.append({"type": "done"})

    def poll(self):
        if self.active is not None or not self.pending:
            return None
        item = self.pending.pop(0)
        self.active = item["id"], item["turn"]
        event = {"type": "dispatch", "id": item["id"], "turn": item["turn"],
                 "priority": self.definitions[item["id"]]["basePriority"], "atUnixMs": int(time.time() * 1000)}
        self.events.append(event)
        return event

    def read(self):
        return self.events[-1]


class ServiceScenarioTests(unittest.TestCase):
    def test_example_combines_variables_with_explicit_work_budget(self):
        value = service.workloads.read(EXAMPLE)
        self.assertEqual(service.workloads.budget(value), {"tasks_per_cell": 4, "requests_per_cell": 12,
            "tools_per_cell": 8, "generated_token_cap_per_cell": 21, "last_scheduled_arrival_ms": 8000})
        self.assertEqual(len(service.workloads.cells(value, "qualification")), 2)
        self.assertEqual(len(service.workloads.cells(value, "measured")), 6)
        self.assertEqual(service.workloads.cells(value, "measured")[2]["arm"], "runtime")

    def test_invalid_or_ambiguous_configuration_fails_closed(self):
        original = service.workloads.read(EXAMPLE)
        bad = []
        for key, value in [("version", True), ("name", "../escape"), ("cache_ram_mib", 129),
                           ("tool_workers", 100), ("shared_prefix_tokens", float("nan"))]:
            case = deepcopy(original); case[key] = value; bad.append(case)
        for key, value in [("arrival_ms", -1), ("tool_delays_ms", [1]), ("output_tokens", 9),
                           ("turns", False), ("prefix_mode", "guessed-cache-hit")]:
            case = deepcopy(original); case["tasks"][0][key] = value; bad.append(case)
        case = deepcopy(original); case["endpoint"] = "http://example.invalid"; bad.append(case)
        case = deepcopy(original); case["tasks"][1]["id"] = case["tasks"][0]["id"]; bad.append(case)
        for case in bad:
            with self.subTest(case=case), self.assertRaises(ValueError):
                service.workloads.validate(case)

    def test_aggregate_budget_and_duplicate_json_fields_are_rejected(self):
        value = service.workloads.read(EXAMPLE)
        task = value["tasks"][0]
        value["tasks"] = [dict(task, id=f"task-{n}", turns=8, tool_delays_ms=[0] * 7) for n in range(7)]
        with self.assertRaisesRegex(ValueError, "48 calls"):
            service.workloads.validate(value)
        value["tasks"] = [dict(task, id=f"task-{n}", turns=2, output_tokens=8, tool_delays_ms=[0]) for n in range(9)]
        with self.assertRaisesRegex(ValueError, "128 generated tokens"):
            service.workloads.validate(value)
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "config.json"
            p.write_text('{"version":1,"version":2}')
            with self.assertRaisesRegex(ValueError, "duplicate JSON"):
                service.workloads.read(p)

    def test_plan_needs_no_model_and_does_not_overwrite_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "plan.json"
            argv = ["service-scenario.py", "plan", "--config", str(EXAMPLE), "--output", str(output)]
            with patch("sys.argv", argv), patch("builtins.print"), patch.object(service.kv, "OwnedServer") as server:
                scenario.main()
                value = json.loads(output.read_text())
                self.assertEqual((value["request_cap"], value["generated_token_cap"]), (24, 42))
                server.assert_not_called()
                with self.assertRaises(FileExistsError):
                    scenario.main()

    def test_summary_preserves_full_json_plan_without_starting_work(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "plan.json"
            argv = ["service-scenario.py", "plan", "--config", str(EXAMPLE), "--flash-attn", "off"]
            machine_output = io.StringIO()
            with patch("sys.argv", argv), redirect_stdout(machine_output):
                scenario.main()
            human_output = io.StringIO()
            with patch("sys.argv", argv + ["--format", "summary", "--output", str(output)]), \
                    redirect_stdout(human_output), patch.object(service, "execute_plan") as execute, \
                    patch.object(service.kv, "OwnedServer") as server:
                scenario.main()
                execute.assert_not_called()
                server.assert_not_called()
            self.assertEqual(json.loads(output.read_text()), json.loads(machine_output.getvalue()))
            text = human_output.getvalue()
            self.assertIn("Qualification: 2 cells, 24 model calls, at most 42 generated tokens", text)
            self.assertIn("tasks=4, model calls=12, tools=8", text)
            self.assertIn("Flash Attention off", text)
            self.assertIn("follow-up | 8 | 70 | 2 | 2 | 100 | stable", text)
            self.assertIn("This plan does not measure performance", text)

    def test_summary_uses_custom_workload_and_measured_round_budget(self):
        value = service.workloads.read(EXAMPLE)
        value["name"] = "one-arrival"
        value["tasks"] = [dict(value["tasks"][0], id="one-task", turns=1, output_tokens=1,
                               arrival_ms=1250, tool_delays_ms=[])]
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "scenario.json"
            config.write_text(json.dumps(value))
            text = io.StringIO()
            with patch("sys.argv", ["service-scenario.py", "plan", "--config", str(config),
                                    "--format", "summary", "--phase", "measured", "--rounds", "2"]), \
                    redirect_stdout(text):
                scenario.main()
            self.assertIn("Scenario: one-arrival", text.getvalue())
            self.assertIn("Measured: 4 cells, 4 model calls, at most 4 generated tokens", text.getvalue())
            self.assertIn("tasks=1, model calls=1, tools=0", text.getvalue())
            self.assertIn("one-task | 1.25 | 40 | 1 | 1 | none | stable", text.getvalue())
            self.assertNotIn("follow-up", text.getvalue())

    def test_summary_cannot_launch_inference(self):
        errors = io.StringIO()
        with patch("sys.argv", ["service-scenario.py", "run", "--config", str(EXAMPLE),
                                "--format", "summary"]), redirect_stderr(errors), \
                patch.object(service, "execute_plan") as execute:
            with self.assertRaises(SystemExit) as raised:
                scenario.main()
            self.assertEqual(raised.exception.code, 2)
            execute.assert_not_called()
        self.assertIn("--format summary is only available for plan", errors.getvalue())

    def test_attention_mode_is_explicit_and_rejected_when_unbounded(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            args = SimpleNamespace(server=path / "unused", model=path / "unused",
                                   temp_parent=path, flash_attn="off")
            server = service.kv.OwnedServer(args, path, True)
            with patch.object(service.kv.subprocess, "Popen", side_effect=RuntimeError("capture launch")) as launch:
                with self.assertRaisesRegex(RuntimeError, "capture launch"):
                    server.__enter__()
                argv = launch.call_args.args[0]
                self.assertEqual(argv[argv.index("--flash-attn") + 1], "off")
                self.assertEqual(argv[argv.index("--n-gpu-layers") + 1], "0")
                self.assertEqual(argv[argv.index("--threads") + 1], "1")
            args.flash_attn = "invalid"
            with patch.object(service.kv.subprocess, "Popen") as launch:
                with self.assertRaisesRegex(ValueError, "flash attention"):
                    service.kv.OwnedServer(args, path, True).__enter__()
                launch.assert_not_called()
            output = path / "plan.json"
            with patch("sys.argv", ["service-scenario.py", "plan", "--config", str(EXAMPLE),
                                    "--flash-attn", "off", "--output", str(output)]), patch("builtins.print"):
                scenario.main()
            self.assertEqual(json.loads(output.read_text())["backend_settings"],
                             {"flash_attn": "off", "prefill_threads": 1})

    def test_prefill_parallelism_is_bounded_and_leaves_decode_and_gpu_limits_intact(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            args = SimpleNamespace(server=path / "unused", model=path / "unused",
                                   temp_parent=path, flash_attn="off", prefill_threads=2)
            with patch.object(service.kv.subprocess, "Popen", side_effect=RuntimeError("capture launch")) as launch:
                with self.assertRaisesRegex(RuntimeError, "capture launch"):
                    service.kv.OwnedServer(args, path, True).__enter__()
                argv = launch.call_args.args[0]
                for flag, expected in [("--threads-batch", "2"), ("--threads", "1"),
                                       ("--n-gpu-layers", "0"), ("--parallel", "1")]:
                    self.assertEqual(argv[argv.index(flag) + 1], expected)
            for invalid in (0, 3, True, 1.5, "2"):
                args.prefill_threads = invalid
                with self.subTest(invalid=invalid), patch.object(service.kv.subprocess, "Popen") as launch:
                    with self.assertRaisesRegex(ValueError, "prefill threads"):
                        service.kv.OwnedServer(args, path, True).__enter__()
                    launch.assert_not_called()
            output = path / "plan.json"
            with patch("sys.argv", ["service-scenario.py", "plan", "--config", str(EXAMPLE),
                                    "--prefill-threads", "2", "--output", str(output)]), patch("builtins.print"):
                scenario.main()
            self.assertEqual(json.loads(output.read_text())["backend_settings"],
                             {"flash_attn": "auto", "prefill_threads": 2})

    def test_cpu_accounting_handles_process_names_with_parentheses(self):
        fields = ["S"] + ["0"] * 10 + ["123", "45"] + ["0"] * 10
        with patch.object(service.Path, "read_text", return_value="321 (worker (owned)) " + " ".join(fields)):
            self.assertEqual(service.process_cpu_ticks(321), 168)

    def run_fixture(self, root, one_shot=False):
        workload = service.workloads.read(EXAMPLE)
        workload["tasks"] = workload["tasks"][:2]
        for n, task in enumerate(workload["tasks"]):
            task.update(arrival_ms=n * 25, private_tokens=16, turns=1 if one_shot else n + 1,
                        output_tokens=n + 1, tool_delays_ms=[] if one_shot or n == 0 else [5])
        cell = service.workloads.cells(workload, "qualification")[0]
        args = SimpleNamespace(output=root, node=None)
        snapshot = {"root_free_gib": 10, "work_free_gib": 10, "mem_available_gib": 10, "load_1": 0, "logical_cpus": 4}
        with patch.object(service.kv, "OwnedServer", FakeServer), patch.object(service, "ServiceQueue", FakeQueue), \
                patch.object(service, "resource_snapshot", return_value=snapshot), patch("builtins.print"):
            service.run_trial(args, cell, None, workload)
        directory = root / f"r0-{workload['name']}-baseline"
        row = json.loads((directory / "trial.json").read_text())
        return workload, row, directory

    def test_configured_execution_preserves_arrivals_dependencies_and_token_caps(self):
        with tempfile.TemporaryDirectory() as tmp:
            workload, row, directory = self.run_fixture(Path(tmp))
            numbers = analysis.validate_trial(row, directory, workload)
            self.assertEqual((numbers["inference_calls"], numbers["generated_tokens"]), (3, 5))
            self.assertGreaterEqual(row["arrival_admitted_ms"]["calendar"], 25)
            self.assertTrue(row["cleanup_confirmed"])
            changed = deepcopy(row); changed["first_response_ms"]["calendar"] += 25
            with self.assertRaisesRegex(ValueError, "completion boundary"):
                analysis.validate_trial(changed, directory, workload)
            changed = deepcopy(row); changed["tools"][0]["ready_ms"] = 0
            with self.assertRaisesRegex(ValueError, "tool dependency"):
                analysis.validate_trial(changed, directory, workload)
            changed = deepcopy(workload); changed["cache_ram_mib"] = 128
            with self.assertRaisesRegex(ValueError, "pre-run plan"):
                analysis.validate_trial(row, directory, changed)

    def test_one_shot_scenario_has_no_invented_continuation_hit_rate(self):
        with tempfile.TemporaryDirectory() as tmp:
            workload, row, directory = self.run_fixture(Path(tmp), one_shot=True)
            numbers = analysis.validate_trial(row, directory, workload)
            self.assertEqual(numbers["continuation_computed_tokens"], 0)
            self.assertIsNone(numbers["continuation_cache_fraction"])
            rows = [dict(numbers, round=0, scenario=workload["name"], status="passed", arm=arm)
                    for arm in ("baseline", "runtime")]
            summary = analysis.paired_summary(rows)
            entry = next(r for r in summary if r["metric"] == "continuation_computed_tokens")
            self.assertIsNone(entry["change_percent"])

    def test_thread_settings_and_cpu_cost_are_verified_before_comparison(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workload, row, directory = self.run_fixture(root)
            row["server_cpu_ticks"] = {"start": 100, "end": 150, "ticks_per_second": 100}
            (directory / "trial.json").write_text(json.dumps(row))
            cells = service.workloads.cells(workload, "qualification")
            plan = {"phase": "qualification", "workload": workload,
                    "workload_sha256": service.workloads.digest(workload),
                    "config_file_sha256": "unit test", "cells": cells, "planned": 2,
                    "source_sha256": {}, "model_sha256": "unit test",
                    "executable_sha256": "unit test", "scope": "unit test",
                    "backend_settings": row["backend_settings"]}
            (root / "plan.json").write_text(json.dumps(plan))
            rows, _, _ = analysis.analyze(root, allow_incomplete=True)
            self.assertEqual(rows[0]["server_cpu_seconds"], .5)
            self.assertAlmostEqual(rows[0]["server_mean_cpu_cores"], 500 / row["total_ms"])
            for invalid in ({"start": 100, "end": 99, "ticks_per_second": 100},
                            {"start": 0, "end": 2, "ticks_per_second": 0}):
                changed = deepcopy(row); changed["server_cpu_ticks"] = invalid
                with self.assertRaisesRegex(ValueError, "CPU accounting"):
                    analysis.validate_trial(changed, directory, workload)
            changed = deepcopy(row); del changed["server_cpu_ticks"]
            (directory / "trial.json").write_text(json.dumps(changed))
            with self.assertRaisesRegex(ValueError, "missing model CPU accounting"):
                analysis.analyze(root, allow_incomplete=True)
            (directory / "trial.json").write_text(json.dumps(row))
            plan["backend_settings"] = {"flash_attn": "auto", "prefill_threads": 2}
            (root / "plan.json").write_text(json.dumps(plan))
            with self.assertRaisesRegex(ValueError, "backend settings differ"):
                analysis.analyze(root, allow_incomplete=True)

    def test_unexpected_tool_output_stops_before_the_next_inference(self):
        original = service.run_memory_tool
        def altered(*args):
            value = original(*args)
            value["result"]["sum"] += 1
            value["sha256"] = hashlib.sha256(json.dumps(value["result"], sort_keys=True).encode()).hexdigest()
            return value
        with tempfile.TemporaryDirectory() as tmp, patch.object(service, "run_memory_tool", side_effect=altered):
            with self.assertRaisesRegex(ValueError, "planned continuation input"):
                self.run_fixture(Path(tmp))
            directory = Path(tmp) / "r0-personal-agent-mixed-baseline"
            row = json.loads((directory / "trial.json").read_text())
            self.assertEqual(row["status"], "failed")
            self.assertTrue(row["cleanup_confirmed"])
            self.assertEqual(len(row["requests"]), 2)

    def test_generated_output_mismatch_retains_failed_attempt_without_a_speedup(self):
        class ChangedOutput(FakeServer):
            def infer(self, tokens, count, label):
                response = super().infer(tokens, count, label)
                if label == "calendar-1":
                    response["tokens"] = [43] * count
                return response

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workload, baseline, _ = self.run_fixture(root)
            expected = {k: baseline[k] for k in ("generation", "effects", "fixture_sha256")}
            cells = service.workloads.cells(workload, "qualification")
            args = SimpleNamespace(output=root, node=None)
            with patch.object(service.kv, "OwnedServer", ChangedOutput), \
                    patch.object(service, "ServiceQueue", FakeQueue), \
                    patch.object(service, "resource_snapshot", return_value={}), \
                    patch.object(service.kv, "check_resources"), patch("builtins.print"):
                with self.assertRaisesRegex(ValueError, "work or output differs"):
                    service.run_trial(args, cells[1], expected, workload)
            failed = json.loads((root / f"r0-{workload['name']}-runtime/trial.json").read_text())
            self.assertEqual(failed["status"], "failed")
            self.assertTrue(failed["cleanup_confirmed"])
            self.assertEqual(len(failed["requests"]), 3)
            plan = {"phase": "qualification", "workload": workload,
                    "workload_sha256": service.workloads.digest(workload),
                    "config_file_sha256": "scripted unit-test fixture", "cells": cells, "planned": 2,
                    "source_sha256": {}, "model_sha256": "scripted unit-test fixture",
                    "executable_sha256": "scripted unit-test fixture", "scope": "unit test"}
            (root / "plan.json").write_text(json.dumps(plan))
            with self.assertRaisesRegex(ValueError, "incomplete phase"):
                analysis.analyze(root)
            _, summary, manifest = analysis.analyze(root, allow_incomplete=True)
            self.assertEqual(summary, [])
            self.assertEqual((manifest["passed"], manifest["failed"], manifest["inference_calls_attempted"]), (1, 1, 6))
            plan["backend_settings"] = {"flash_attn": "off"}
            (root / "plan.json").write_text(json.dumps(plan))
            with self.assertRaisesRegex(ValueError, "backend settings differ"):
                analysis.analyze(root, allow_incomplete=True)


if __name__ == "__main__":
    unittest.main()
