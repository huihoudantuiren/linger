"""Unit-only synthetic fixtures: verify that the evidence reader rejects false claims.

These temporary fixtures are never retained or reported as real Runtime proof.
"""
import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class CollectorTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.state = self.root / "computer"
        self.logs = self.root / "logs"
        self.logs.mkdir()
        self.label = "DYNAMIC-E2E-UNITONLY"
        self.events = []
        self.requests = []
        self.tasks = []
        self.base = 1795836000000
        for offset, suffix in enumerate("ABC"):
            task = {"id": "task-" + suffix, "title": self.label + "-" + suffix,
                    "task_execution": {"status": "idle"}}
            self.tasks.append(task)
            start = self.base + offset * 20000
            sid = "synthetic-session-" + suffix
            transcript = self.state / "runtime-homes/pi" / suffix / "session.jsonl"
            transcript.parent.mkdir(parents=True)
            transcript.write_text(json.dumps({"type": "session", "id": sid}) + "\n")
            context = json.dumps(["alter_ego", "agent", task["id"]])
            self.event(start, event="runner.operation.created", kind="run.start", operationId=suffix,
                       executionRunRef="run-" + suffix, executionContextKey=context)
            self.event(start + 1, event="runner.operation.runtime_boundary", operationId=suffix,
                       boundary="run.started", sessionRefSha256=hashlib.sha256(sid.encode()).hexdigest())
            directory = self.state / "task-workspaces" / task["id"] / (self.label + "-" + suffix)
            directory.mkdir(parents=True)
            count = 1 if suffix == "C" else 2
            hashes = []
            for stage in range(1, count + 1):
                name = f"stage-{stage}.txt"
                artifact = directory / name
                artifact.write_text(f"Scheduling stage {stage} remains serial.\n")
                os.utime(artifact, ns=((start + stage * 4000) * 1000000,) * 2)
                hashes.append(name + " " + hashlib.sha256(artifact.read_bytes()).hexdigest())
                self.event(start + stage * 4000 - 3000, event="runner.operation.runtime_boundary",
                           operationId=suffix, boundary="tool.called", callId=f"{suffix}-{stage}", toolName="bash")
                self.event(start + stage * 4000 + 10, event="runner.operation.runtime_boundary",
                           operationId=suffix, boundary="tool.returned", callId=f"{suffix}-{stage}", toolName="bash", isError=False)
            (directory / "events.tsv").write_text("".join(f"{i}\t2026-11-28T03:20:00Z\n" for i in range(1, count + 1)))
            (directory / "result.txt").write_text("COMPLETE " + self.label + "-" + suffix + "\n" + "\n".join(hashes))
            self.event(start + 10000, event="model_queue.finished", key="run-" + suffix, outcome="operation.completed")
            self.requests.append({"event": "finished", "labels": [self.label + "-" + suffix],
                "started_at_ms": start + 100, "ended_at_ms": start + 200, "outcome": "completed",
                "returned_model": "synthetic-unit-model", "usage": {"completion_tokens": 1}})
        self.trial = [{"label": self.label, "event": "human_creation_message", "steps": 2},
                      {"label": self.label, "event": "task_states", "tasks": self.tasks}]

    def event(self, instant, **data):
        data["time"] = datetime.datetime.fromtimestamp(instant / 1000, datetime.timezone.utc).isoformat()
        self.events.append(data)

    def collect(self):
        for path, data in [(self.root / "trial.ndjson", self.trial),
                           (self.logs / "events.ndjson", self.events),
                           (self.root / "requests.ndjson", self.requests)]:
            path.write_text("".join(json.dumps(row) + "\n" for row in data))
        output = self.root / "result.json"
        result = subprocess.run([sys.executable, str(Path(__file__).with_name("collect-runtime-proof.py")),
            "--trial", str(self.root / "trial.ndjson"), "--logs", str(self.logs),
            "--requests", str(self.root / "requests.ndjson"), "--computer-state", str(self.state),
            "--output", str(output)], capture_output=True, text=True)
        return result.returncode, json.loads(output.read_text())

    def task_file(self, name):
        return self.state / "task-workspaces/task-A" / (self.label + "-A") / name

    def test_later_history_label_does_not_contaminate_trial(self):
        self.requests.append({**self.requests[0], "started_at_ms": self.base + 999999,
                              "ended_at_ms": self.base + 1000000})
        status, proof = self.collect()
        self.assertEqual(status, 0, proof.get("failure"))
        self.assertEqual(len(proof["model_requests"]), 3)

    def test_semantic_controller_is_not_a_native_task_request(self):
        self.requests.append({**self.requests[0], "caller_class": "semantic_controller"})
        status, proof = self.collect()
        self.assertEqual(status, 0, proof.get("failure"))
        self.assertEqual(len(proof["model_requests"]), 3)
        self.assertEqual(len(proof["controller_requests"]), 1)

    def test_later_meta_file_write_is_not_task_completion(self):
        artifact = self.task_file("stage-1.txt")
        os.utime(artifact, ns=((self.base + 999999) * 1000000,) * 2)
        status, proof = self.collect()
        self.assertNotEqual(status, 0)
        self.assertIn("one successful native bash call", proof["failure"])

    def test_missing_stage_rejected(self):
        self.task_file("stage-2.txt").unlink()
        status, proof = self.collect()
        self.assertNotEqual(status, 0)
        self.assertIn("expected nonempty stage artifact", proof["failure"])

    def test_forged_result_hash_rejected(self):
        self.task_file("result.txt").write_text("COMPLETE " + self.label + "-A\nstage-1.txt stage-2.txt bogus")
        status, proof = self.collect()
        self.assertNotEqual(status, 0)
        self.assertIn("actual stage filenames and hashes", proof["failure"])

    def test_repeated_tool_effect_rejected(self):
        with self.task_file("events.tsv").open("a") as stream:
            stream.write("1\t2026-11-28T03:21:00Z\n")
        status, proof = self.collect()
        self.assertNotEqual(status, 0)
        self.assertIn("exactly once in order", proof["failure"])

    def test_fabricated_session_hash_rejected(self):
        next(event for event in self.events if event.get("boundary") == "run.started")["sessionRefSha256"] = "0" * 64
        status, proof = self.collect()
        self.assertNotEqual(status, 0)
        self.assertIn("actual persisted Pi Session header", proof["failure"])


if __name__ == "__main__":
    unittest.main()
