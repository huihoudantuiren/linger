#!/usr/bin/env python3
"""Opt-in production-queue / owned CPU-model cache-capacity experiment."""

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import threading
import time

spec = importlib.util.spec_from_file_location("owned_kv", Path(__file__).with_name("kv-offload-benchmark.py"))
kv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(kv)
QUEUE = Path(__file__).with_name("cache-priority-queue.ts")
PROTOCOL = kv.ROOT / "docs/dynamic-scheduling/cache-priority-protocol.md"
ARMS = ("baseline", "combined", "tool-only", "cache-only")
SCENARIOS = ("pressure", "fits-cache", "no-hints")


def planned_cells(phase):
    cells = []
    for round_ in range(1 if phase == "qualification" else 5):
        for scenario in SCENARIOS:
            if phase == "measured" and scenario != "pressure" and round_ >= 3:
                continue
            arms = ARMS if scenario == "pressure" else ARMS[:2]
            for offset in range(len(arms)):
                cells.append({"round": round_, "scenario": scenario,
                              "arm": arms[(offset + round_) % len(arms)]})
    return cells


def runtime_hints(scenario, arm, cache, tool_ready_at):
    if scenario == "no-hints":
        return None
    result = {"waitingForTools": False}
    if arm != "cache-only":
        result["toolReadyAtMs"] = tool_ready_at
    if arm != "tool-only":
        result["cache"] = cache
    return result


class QueueProcess:
    def __init__(self, node, directory, driver=QUEUE):
        self.node, self.directory = node, directory
        self.driver = driver
        self.process = None
        self.events = []
        self.log = None
        self.buffer = b""

    def __enter__(self):
        self.log = (self.directory / "queue.log").open("x")
        start = time.perf_counter()
        self.process = subprocess.Popen(
            [str(self.node), "--max-old-space-size=256", "--import", "tsx", str(self.driver)],
            cwd=kv.ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=self.log, bufsize=0, start_new_session=True)
        try:
            if self.read()["type"] != "ready":
                raise ValueError("queue driver is not ready")
            self.startup_ms = (time.perf_counter() - start) * 1000
            return self
        except BaseException:
            self.__exit__(*sys.exc_info())
            raise

    def read(self):
        deadline = time.monotonic() + 45
        while True:
            while b"\n" not in self.buffer:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not select.select([self.process.stdout], [], [], remaining)[0]:
                    raise TimeoutError("queue driver exceeded 45 seconds")
                chunk = os.read(self.process.stdout.fileno(), 4096)
                if not chunk or len(self.buffer) + len(chunk) > 32_768:
                    raise ValueError("missing or oversized queue event")
                self.buffer += chunk
            line, self.buffer = self.buffer.split(b"\n", 1)
            event = json.loads(line)
            self.events.append(event)
            if event.get("type") in ("ready", "dispatch", "done"):
                return event
            if not isinstance(event.get("event"), str):
                raise ValueError("unknown queue protocol record")

    def write(self, value):
        self.process.stdin.write((json.dumps(value) + "\n").encode())
        self.process.stdin.flush()

    def __exit__(self, *unused):
        if self.process is not None:
            if self.process.poll() is None:
                self.process.terminate()
                try:
                    self.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait(timeout=5)
            for stream in (self.process.stdin, self.process.stdout):
                if stream is not None:
                    stream.close()
        if self.log is not None:
            self.log.close()
        kv.json_write(self.directory / "queue-events.json", self.events)


def run_trial(args, cell, expected):
    name = f"r{cell['round']}-{cell['scenario']}-{cell['arm']}"
    directory = args.output / name
    directory.mkdir(mode=0o700)
    row = dict(cell, id=name, status="failed", errors=[], tasks=[], resource_checks=[])
    server = queue = None
    try:
        def check():
            snapshot = kv.resource_snapshot(args.output)
            row["resource_checks"].append(snapshot)
            kv.check_resources(snapshot)

        check()
        args.cache_ram_mib = 128 if cell["scenario"] == "fits-cache" else 64
        row["cache_ram_mib"] = args.cache_ram_mib
        kv.prepare_tool(directory / "tool")
        with kv.OwnedServer(args, directory, True) as server, QueueProcess(args.node, directory) as queue:
            row.update(startup_ms=server.startup_ms, queue_startup_ms=queue.startup_ms,
                       build_info=server.props["build_info"])
            first = server.tokenize("Amber reference context.\n" + "".join(
                f"Reference entry {i}: value {i % 31}.\n" for i in range(160)))[:256]
            first += server.tokenize("\nComplete the sequence one, two, three,")
            next_suffix = server.tokenize("\nContinue with one more number:")
            expected_tool = {"rows": 20000, "sum": sum(i % 997 for i in range(20000))}
            resume_suffix = server.tokenize("\nTool result: " + json.dumps(expected_tool, separators=(",", ":"))
                                            + "\nContinue the numbered list:")
            chat = server.tokenize("Independent short interaction: red, green,")
            cold = {}
            for i, word in enumerate(("Birch", "Coral", "Delta"), 1):
                tokens = server.tokenize(word + " reference context.\n" + "".join(
                    f"{word} item {j}: value {(j+i) % 29}.\n" for j in range(100)))[:128]
                cold[f"cold-{i}"] = tokens + server.tokenize("\nComplete the sequence four, five,")
            row["prepared_input_sha256"] = hashlib.sha256(
                json.dumps([first, next_suffix, resume_suffix, chat, cold]).encode()).hexdigest()
            generation = {}

            def infer(tokens, predict, label):
                check()
                response = server.infer(tokens, predict, label)
                generation[label] = response["tokens"]
                return response

            sequence_start = time.perf_counter()
            initial = infer(first, 4, "initial")
            second_prompt = first + initial["tokens"] + next_suffix
            second = infer(second_prompt, 1, "history")
            timing = second["timings"]
            cache = {"observedAtMs": int(time.time() * 1000),
                     "promptTokens": timing["prompt_n"] + timing["cache_n"],
                     "cachedTokens": timing["cache_n"]}
            if cache["cachedTokens"] < len(first) - 1:
                raise ValueError("history response did not demonstrate native prefix reuse")
            row["observed_cache"] = cache
            row["tool"] = kv.run_tool(directory / "tool", threading.Event())
            tool_ready_at = int(time.time() * 1000)
            infer(chat, 1, "interruption")
            prompts = dict(cold, **{"resume-A": second_prompt + second["tokens"] + resume_suffix})
            row["prompt_tokens"] = {key: len(value) for key, value in prompts.items()}
            hints = runtime_hints(cell["scenario"], cell["arm"], cache, tool_ready_at)
            queue_input = {"enabled": cell["arm"] != "baseline", "tasks": [
                {"id": key, **({"signals": hints} if key == "resume-A" and hints is not None else {})}
                for key in prompts]}
            kv.json_write(directory / "queue-input.json", queue_input)
            batch_start = time.perf_counter()
            queue.write(queue_input)
            dispatched = []
            for _ in range(len(prompts)):
                dispatch = queue.read()
                key = dispatch.get("id")
                if dispatch.get("type") != "dispatch" or key not in prompts or key in dispatched:
                    raise ValueError("invalid or duplicated queue dispatch")
                dispatched.append(key)
                started = time.perf_counter()
                response = infer(prompts[key], 4 if key == "resume-A" else 1, key)
                ended = time.perf_counter()
                row["tasks"].append({"id": key, "priority": dispatch["priority"],
                                     "wait_ms": (started-batch_start)*1000,
                                     "service_ms": (ended-started)*1000,
                                     "flow_ms": (ended-batch_start)*1000,
                                     "cache_n": response["timings"]["cache_n"],
                                     "prompt_n": response["timings"]["prompt_n"]})
                queue.write({"type": "complete", "id": key})
            ended = time.perf_counter()
            if queue.read()["type"] != "done" or queue.process.wait(timeout=5) != 0:
                raise ValueError("queue did not complete cleanly")
            baseline_order = list(prompts)
            expected_order = (baseline_order if cell["arm"] == "baseline" or cell["scenario"] == "no-hints"
                              else ["resume-A", *cold])
            if dispatched != expected_order:
                raise ValueError("queue ordering differs from the declared policy")
            if expected is not None and generation != expected:
                raise ValueError("generated token sequences differ across cells")
            calls = [r for r in server.requests if r["path"] == "/completion"]
            if len(calls) != 7 or sum(r["response"]["tokens_predicted"] for r in calls) > 13:
                raise ValueError("inference request/token budget exceeded")
            process_status = {line.split(":", 1)[0]: line.split(":", 1)[1].strip()
                              for line in Path(f"/proc/{server.process.pid}/status").read_text().splitlines()}
            row.update(total_ms=(ended-sequence_start)*1000, batch_ms=(ended-batch_start)*1000,
                       order=dispatched, generation=generation, request_count=len(calls),
                       computed_prompt_tokens=sum(r["response"]["timings"]["prompt_n"] for r in calls),
                       observed_cached_tokens=sum(r["response"]["timings"]["cache_n"] for r in calls),
                       server_peak_rss_kib=int(process_status["VmHWM"].split()[0]), status="passed")
        print(json.dumps({"id": name, "status": row["status"], "total_ms": row["total_ms"],
                          "batch_ms": row["batch_ms"], "order": row["order"],
                          "resume_cache_n": next(t["cache_n"] for t in row["tasks"] if t["id"] == "resume-A")}), flush=True)
        return generation
    except Exception as error:
        row["status"] = "failed"
        row["errors"].append({"type": type(error).__name__, "message": str(error)})
        raise
    finally:
        if server is not None:
            kv.json_write(directory / "requests.json", server.requests)
        row["cleanup_confirmed"] = all(x is None or x.process is None or x.process.poll() is not None
                                       for x in (server, queue))
        kv.json_write(directory / "trial.json", row)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("server", "model", "node", "temp-parent", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--phase", choices=("qualification", "measured"), required=True)
    args = parser.parse_args()
    for key in ("server", "model", "node", "temp_parent"):
        setattr(args, key, getattr(args, key).resolve(strict=True))
    if kv.digest(args.model) != kv.MODEL_SHA256:
        raise ValueError("unexpected model artifact")
    args.output = args.output.resolve()
    args.output.mkdir(mode=0o700)
    cells = planned_cells(args.phase)
    sources = [Path(__file__), Path(kv.__file__), QUEUE, kv.TOOL, PROTOCOL,
               kv.ROOT / "apps/node-services/src/model-tasks.ts",
               *sorted((kv.ROOT / "apps/node-services/src/agent/dynamic-scheduling").glob("*.ts")),
               kv.ROOT / "apps/node-services/src/agent/runner-gateway/model-queue.ts"]
    kv.json_write(args.output / "plan.json", {
        "phase": args.phase, "cells": cells, "planned": len(cells),
        "source_sha256": {str(path.relative_to(kv.ROOT)): kv.digest(path) for path in sources},
        "model_sha256": kv.MODEL_SHA256, "executable_sha256": kv.digest(args.server),
        "scope": "production queue + real CPU inference; supplied workflow, no live Gateway or GPU"})
    started = time.monotonic()
    expected = None
    for cell in cells:
        if time.monotonic() - started > 1200:
            raise TimeoutError("phase lifetime exceeded 1200 seconds")
        expected = run_trial(args, cell, expected)


if __name__ == "__main__":
    main()
