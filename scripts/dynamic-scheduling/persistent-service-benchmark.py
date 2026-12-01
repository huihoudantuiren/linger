#!/usr/bin/env python3
"""Bounded closed-loop personal-agent workload on an owned CPU model only."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import select
import subprocess
import time


spec = importlib.util.spec_from_file_location(
    "cache_priority", Path(__file__).with_name("cache-priority-benchmark.py"))
cache = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cache)
kv = cache.kv
DRIVER = Path(__file__).with_name("persistent-service-queue.ts")
PROTOCOL = kv.ROOT / "docs/dynamic-scheduling/persistent-service-protocol.md"
AMENDMENT = kv.ROOT / "docs/dynamic-scheduling/persistent-service-amendment.md"
IDS = ("amber", "birch", "coral")
SCENARIOS = ("resident", "constrained", "delayed", "changed-prefix")
ARMS = ("baseline", "runtime")


def planned_cells(phase):
    cells = []
    for round_ in range(1 if phase == "qualification" else 3):
        for offset in range(len(SCENARIOS)):
            scenario = SCENARIOS[(offset + round_) % len(SCENARIOS)]
            for index in range(2):
                cells.append({"round": round_, "scenario": scenario,
                              "arm": ARMS[(index + round_) % 2]})
    return cells


def settings(scenario):
    if scenario not in SCENARIOS:
        raise ValueError("unknown persistent-service scenario")
    return {"cache_ram_mib": 128 if scenario in ("resident", "changed-prefix") else 32,
            "tool_delay_s": 2.0 if scenario == "delayed" else 0.02,
            "mutate_prefix": scenario == "changed-prefix"}


def resource_snapshot(directory):
    result = kv.resource_snapshot(directory)
    result["at_unix_ms"] = int(time.time() * 1000)
    for kind in ("cpu", "io", "memory"):
        result[kind + "_psi"] = Path("/proc/pressure/" + kind).read_text().strip()
    return result


def run_memory_tool(id_, turn, delay):
    began = time.perf_counter()
    values = [(i * (IDS.index(id_) + 1) + turn) % 997 for i in range(256)]
    result = {"count": len(values), "sum": sum(values), "turn": turn}
    # Controlled service delay is explicit; it is not a measured real-world API.
    time.sleep(delay)
    return {"result": result, "ready_at_ms": int(time.time() * 1000),
            "elapsed_ms": (time.perf_counter() - began) * 1000,
            "sha256": hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()}


class ServiceQueue(cache.QueueProcess):
    def poll(self):
        if b"\n" not in self.buffer:
            if not select.select([self.process.stdout], [], [], 0)[0]:
                return None
            chunk = os.read(self.process.stdout.fileno(), 4096)
            if not chunk or len(self.buffer) + len(chunk) > 32768:
                raise ValueError("missing or oversized service event")
            self.buffer += chunk
        if b"\n" not in self.buffer:
            return None
        line, self.buffer = self.buffer.split(b"\n", 1)
        event = json.loads(line)
        self.events.append(event)
        if event.get("type") in ("dispatch", "done"):
            return event
        if not isinstance(event.get("event"), str):
            raise ValueError("unknown service event")
        return None


def run_trial(args, cell, expected):
    directory = args.output / f"r{cell['round']}-{cell['scenario']}-{cell['arm']}"
    directory.mkdir(mode=0o700)
    row = dict(cell, id=directory.name, status="failed", errors=[], requests=[],
               tools=[], resource_checks=[], resource_stopped=False,
               configuration=settings(cell["scenario"]))
    server = queue = None
    generation = {}
    effects = {}
    try:
        def check():
            snapshot = resource_snapshot(args.output)
            row["resource_checks"].append(snapshot)
            try:
                kv.check_resources(snapshot)
            except RuntimeError:
                row["resource_stopped"] = True
                raise

        check()
        args.cache_ram_mib = row["configuration"]["cache_ram_mib"]
        with kv.OwnedServer(args, directory, True) as server, ServiceQueue(
                args.node, directory, DRIVER) as queue:
            row.update(startup_ms=server.startup_ms, queue_startup_ms=queue.startup_ms,
                       build_info=server.props["build_info"])
            shared = server.tokenize("Personal assistant stable instructions.\n" +
                "Use verified tool results and keep task histories separate.\n" * 20)[:64]
            prompts = {}
            headers = {turn: server.tokenize(f"Version {turn}.\n") for turn in range(4)}
            suffixes = {}
            for id_ in IDS:
                private = server.tokenize(id_ + " task notes.\n" + "".join(
                    f"{id_} reference {i}: value {i % 31}.\n" for i in range(100)))[:192]
                prompts[id_] = shared + private
                for turn in range(1, 4):
                    values = [(i * (IDS.index(id_) + 1) + turn) % 997 for i in range(256)]
                    tool = {"count": 256, "sum": sum(values), "turn": turn}
                    suffixes[id_, turn] = server.tokenize(
                        "\nTool: " + json.dumps(tool, separators=(",", ":")) + "\nNext:")
            row["fixture_sha256"] = hashlib.sha256(json.dumps(
                [prompts, headers, sorted((f"{i}-{t}", s) for (i, t), s in suffixes.items())],
                sort_keys=True).encode()).hexdigest()
            queue.write({"enabled": cell["arm"] == "runtime"})
            active = None
            tool_futures = {}
            observed = {}
            admissions = {}
            finished = {}
            first_response = {}
            sequence_start = time.perf_counter()
            for id_ in IDS:
                admissions[id_, 0] = sequence_start
            queue.write({"type": "enqueue", "requests": [{"id": id_, "turn": 0} for id_ in IDS]})

            def infer(tokens, label):
                response = server.infer(tokens, 1, label)
                return response, time.perf_counter(), int(time.time() * 1000)

            with ThreadPoolExecutor(max_workers=1) as model_pool, ThreadPoolExecutor(max_workers=3) as tool_pool:
                while len(row["requests"]) < 12:
                    if time.perf_counter() - sequence_start > 180:
                        raise TimeoutError("persistent service exceeded 180 seconds")
                    if queue.process.poll() is not None:
                        raise RuntimeError("service queue exited before completion")
                    if active is not None and active[0].done():
                        future, event, began, tokens = active
                        response, ended, observed_at = future.result()
                        id_, turn = event["id"], event["turn"]
                        key = f"{id_}-{turn}"
                        timing = response["timings"]
                        if timing["cache_n"] + timing["prompt_n"] != len(tokens):
                            raise ValueError("input token accounting mismatch")
                        generation[key] = response["tokens"]
                        prompts[id_] += response["tokens"]
                        observed[id_] = {"observedAtMs": observed_at,
                            "promptTokens": len(tokens), "cachedTokens": timing["cache_n"]}
                        row["requests"].append({"id": id_, "turn": turn,
                            "priority": event["priority"], "input_tokens": len(tokens),
                            "cache_n": timing["cache_n"], "prompt_n": timing["prompt_n"],
                            "prompt_ms": timing["prompt_ms"],
                            "admitted_ms": (admissions[id_, turn] - sequence_start) * 1000,
                            "started_ms": (began - sequence_start) * 1000,
                            "ended_ms": (ended - sequence_start) * 1000,
                            "wait_ms": (began - admissions[id_, turn]) * 1000,
                            "flow_ms": (ended - admissions[id_, turn]) * 1000,
                            "service_ms": (ended - began) * 1000})
                        first_response.setdefault(id_, (ended - sequence_start) * 1000)
                        queue.write({"type": "complete", "id": id_, "turn": turn})
                        if turn < 3:
                            tool_futures[id_, turn + 1] = tool_pool.submit(
                                run_memory_tool, id_, turn + 1, row["configuration"]["tool_delay_s"])
                        else:
                            finished[id_] = (ended - sequence_start) * 1000
                        active = None
                    for (id_, turn), future in list(tool_futures.items()):
                        if not future.done():
                            continue
                        tool = future.result()
                        effects[f"{id_}-{turn}"] = tool["sha256"]
                        row["tools"].append(dict(tool, id=id_, turn=turn))
                        prompts[id_] += suffixes[id_, turn]
                        admissions[id_, turn] = time.perf_counter()
                        queue.write({"type": "enqueue", "requests": [{"id": id_, "turn": turn,
                            "signals": {"waitingForTools": False, "toolReadyAtMs": tool["ready_at_ms"],
                                        "cache": observed[id_]}}]})
                        del tool_futures[id_, turn]
                    event = queue.poll()
                    if event is not None:
                        if event.get("type") != "dispatch" or active is not None:
                            raise ValueError("unexpected or overlapping service dispatch")
                        id_, turn = event["id"], event["turn"]
                        if (id_, turn) not in admissions or f"{id_}-{turn}" in generation:
                            raise ValueError("unadmitted or duplicated model request")
                        tokens = prompts[id_].copy()
                        if row["configuration"]["mutate_prefix"]:
                            tokens = headers[turn] + tokens
                        if len(tokens) >= 1000:
                            raise ValueError("context budget exceeded")
                        check()
                        began = time.perf_counter()
                        active = (model_pool.submit(infer, tokens, f"{id_}-{turn}"), event, began, tokens)
                    time.sleep(0.002)
            ended = time.perf_counter()
            queue.write({"type": "close"})
            if queue.read()["type"] != "done" or queue.process.wait(timeout=5) != 0:
                raise ValueError("persistent queue cleanup failed")
            if len(generation) != 12 or len(effects) != 9 or len(finished) != 3:
                raise ValueError("incomplete workload")
            evidence = {"generation": generation, "effects": effects,
                        "fixture_sha256": row["fixture_sha256"]}
            if expected is not None and evidence != expected:
                raise ValueError("work or output differs across paired cells")
            status = Path(f"/proc/{server.process.pid}/status").read_text().splitlines()
            row.update(status="passed", total_ms=(ended - sequence_start) * 1000,
                generation=generation, effects=effects, job_completion_ms=finished,
                first_response_ms=first_response,
                computed_prompt_tokens=sum(r["prompt_n"] for r in row["requests"]),
                cached_tokens=sum(r["cache_n"] for r in row["requests"]),
                server_peak_rss_kib=int(next(s for s in status if s.startswith("VmHWM:")).split()[1]))
            calls = [r for r in server.requests if r["path"] == "/completion"]
            if len(calls) != 12 or sum(r["response"]["tokens_predicted"] for r in calls) != 12:
                raise ValueError("model budget or generated work mismatch")
        print(json.dumps({key: row[key] for key in
            ("id", "status", "total_ms", "computed_prompt_tokens", "cached_tokens", "first_response_ms")}), flush=True)
        return evidence
    except BaseException as error:
        row["errors"].append({"type": type(error).__name__, "message": str(error)})
        row["status"] = "failed"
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
    parser.add_argument("--resume", action="store_true",
                        help="continue unattempted cells without replacing failed cells")
    parser.add_argument("--max-cells", type=int, default=32,
                        help="stop cleanly between cells for resource admission checks")
    args = parser.parse_args()
    for key in ("server", "model", "node", "temp_parent"):
        setattr(args, key, getattr(args, key).resolve(strict=True))
    if kv.digest(args.model) != kv.MODEL_SHA256:
        raise ValueError("unexpected model artifact")
    if not 1 <= args.max_cells <= 32:
        raise ValueError("max-cells must be between 1 and 32")
    args.output = args.output.resolve()
    cells = planned_cells(args.phase)
    sources = [Path(__file__), DRIVER, PROTOCOL, AMENDMENT, Path(cache.__file__), Path(kv.__file__),
        kv.ROOT / "apps/node-services/src/model-tasks.ts",
        *sorted((kv.ROOT / "apps/node-services/src/agent/dynamic-scheduling").glob("*.ts")),
        kv.ROOT / "apps/node-services/src/agent/runner-gateway/model-queue.ts"]
    plan = {"phase": args.phase, "cells": cells,
        "planned": len(cells), "model_sha256": kv.MODEL_SHA256,
        "executable_sha256": kv.digest(args.server),
        "source_sha256": {str(p.relative_to(kv.ROOT)): kv.digest(p) for p in sources},
        "scope": "persistent production queue, real CPU inference, supplied closed-loop workflow"}
    if args.resume:
        if json.loads((args.output / "plan.json").read_text()) != plan:
            raise ValueError("resume source, artifact or plan identity changed")
    else:
        args.output.mkdir(mode=0o700)
        kv.json_write(args.output / "plan.json", plan)
    expected = {}
    start = time.monotonic()
    launched = 0
    for cell in cells:
        directory = args.output / f"r{cell['round']}-{cell['scenario']}-{cell['arm']}"
        if args.resume and directory.exists():
            prior = json.loads((directory / "trial.json").read_text())
            if (any(prior[key] != cell[key] for key in ("round", "scenario", "arm"))
                    or not prior["cleanup_confirmed"]):
                raise ValueError("unconfirmed or inconsistent previous attempt")
            if prior["status"] == "passed":
                evidence = {key: prior[key] for key in ("generation", "effects", "fixture_sha256")}
                if expected.setdefault(cell["scenario"], evidence) != evidence:
                    raise ValueError("previous generated work is inconsistent")
            elif prior["status"] != "failed" or not prior.get("resource_stopped"):
                raise ValueError("cannot resume after a non-resource failure")
            continue
        if launched >= args.max_cells:
            break
        if time.monotonic() - start > 1800:
            raise TimeoutError("persistent-service phase exceeded 1800 seconds")
        expected[cell["scenario"]] = run_trial(args, cell, expected.get(cell["scenario"]))
        launched += 1


if __name__ == "__main__":
    main()
