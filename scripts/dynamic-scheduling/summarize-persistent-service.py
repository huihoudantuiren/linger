#!/usr/bin/env python3
"""Reconcile persistent-service model, queue and tool evidence before pairing."""

import argparse
import csv
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import statistics

spec = importlib.util.spec_from_file_location(
    "service_workload", Path(__file__).with_name("service-workload.py"))
workloads = importlib.util.module_from_spec(spec)
spec.loader.exec_module(workloads)

IDS = ("amber", "birch", "coral")
METRICS = ("total_ms", "throughput_per_s", "mean_job_ms", "max_job_ms",
           "max_first_response_ms", "mean_flow_ms", "max_wait_ms",
           "computed_prompt_tokens", "continuation_computed_tokens")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validate_trial(row, directory, workload=None):
    if row["errors"] or not row["cleanup_confirmed"]:
        raise ValueError("successful trial contains errors or unconfirmed cleanup")
    expected_config = {
        "cache_ram_mib": 128 if row["scenario"] in ("resident", "changed-prefix") else 32,
        "tool_delay_s": 2.0 if row["scenario"] == "delayed" else 0.02,
        "mutate_prefix": row["scenario"] == "changed-prefix",
    }
    definitions = {id_: {"turns": 4, "output_tokens": 1, "arrival_ms": 0} for id_ in IDS}
    if workload is not None:
        workloads.validate(workload)
        if row.get("workload") != workload or row.get("workload_sha256") != workloads.digest(workload):
            raise ValueError("workload differs from the pre-run plan")
        expected_config = {"cache_ram_mib": workload["cache_ram_mib"],
                           "workload_sha256": workloads.digest(workload)}
        definitions = {t["id"]: t for t in workload["tasks"]}
    elif "workload" in row:
        raise ValueError("configured trial has no planned workload")
    if row["configuration"] != expected_config:
        raise ValueError("scenario differs from declared controls")
    raw = json.loads((directory / "requests.json").read_text())
    if any(r["status"] != "completed" or r["path"] not in ("/tokenize", "/completion") for r in raw):
        raise ValueError("failed request or unexpected cache manipulation")
    calls = [r for r in raw if r["path"] == "/completion"]
    indexed = {r["label"]: r["response"] for r in calls}
    expected = {f"{id_}-{turn}": t["output_tokens"] for id_, t in definitions.items() for turn in range(t["turns"])}
    tool_count = sum(t["turns"] - 1 for t in definitions.values())
    if len(calls) != len(expected) or set(indexed) != set(expected) or len(row["requests"]) != len(expected):
        raise ValueError("request denominator mismatch")
    if {key: r["tokens"] for key, r in indexed.items()} != row["generation"]:
        raise ValueError("generated tokens disagree with raw responses")
    if any(not 1 <= len(r["tokens"]) <= expected[key] or r["tokens_predicted"] != len(r["tokens"])
           for key, r in indexed.items()):
        raise ValueError("generated work mismatch")
    events = json.loads((directory / "queue-events.json").read_text())
    dispatches = [e for e in events if e.get("type") == "dispatch"]
    if len(dispatches) != len(expected) or events[-1].get("type") != "done":
        raise ValueError("queue completion evidence mismatch")
    seen = set()
    for task, event in zip(row["requests"], dispatches):
        if any(not math.isfinite(task[k]) or task[k] < 0 for k in (
                "input_tokens", "cache_n", "prompt_n", "prompt_ms", "admitted_ms",
                "started_ms", "ended_ms", "wait_ms", "flow_ms", "service_ms")):
            raise ValueError("invalid request measurement")
        key = f"{task['id']}-{task['turn']}"
        if key in seen or key not in expected:
            raise ValueError("duplicated or unknown request")
        seen.add(key)
        if any(task[k] != event[k] for k in ("id", "turn", "priority")):
            raise ValueError("dispatch disagrees with request")
        timing = indexed[key]["timings"]
        if (any(task[k] != timing[k] for k in ("prompt_n", "cache_n", "prompt_ms"))
                or task["prompt_n"] + task["cache_n"] != task["input_tokens"]):
            raise ValueError("cache/prefill counters disagree")
        if (abs(task["wait_ms"] + task["service_ms"] - task["flow_ms"]) > .001
                or abs(task["ended_ms"] - task["admitted_ms"] - task["flow_ms"]) > .001
                or task["ended_ms"] > row["total_ms"]):
            raise ValueError("timing boundary mismatch")
    if len(row["tools"]) != tool_count or len(row["effects"]) != tool_count:
        raise ValueError("tool denominator mismatch")
    tool_keys = set()
    for tool in row["tools"]:
        id_, turn = tool["id"], tool["turn"]
        key = f"{id_}-{turn}"
        if id_ not in definitions or not 1 <= turn < definitions[id_]["turns"] or key in tool_keys:
            raise ValueError("invalid or duplicated tool")
        tool_keys.add(key)
        value = {"count": 256, "sum": sum((i * (tuple(definitions).index(id_) + 1) + turn) % 997 for i in range(256)), "turn": turn}
        hashed = hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()
        if tool["result"] != value or tool["sha256"] != hashed or row["effects"][key] != hashed:
            raise ValueError("tool result or hash mismatch")
    if workload is not None:
        validate_arrivals(row, definitions)
    for id_, definition in definitions.items():
        first = next(r for r in row["requests"] if r["id"] == id_ and r["turn"] == 0)
        last = next(r for r in row["requests"] if r["id"] == id_ and r["turn"] == definition["turns"] - 1)
        if (row["first_response_ms"][id_] != first["ended_ms"] - definition["arrival_ms"]
                or row["job_completion_ms"][id_] != last["ended_ms"] - definition["arrival_ms"]):
            raise ValueError("Task completion boundary mismatch")
    computed = sum(r["prompt_n"] for r in row["requests"])
    cached = sum(r["cache_n"] for r in row["requests"])
    if computed != row["computed_prompt_tokens"] or cached != row["cached_tokens"]:
        raise ValueError("aggregate cache accounting mismatch")
    continuing = [r for r in row["requests"] if r["turn"] > 0]
    if not math.isfinite(row["total_ms"]) or row["total_ms"] <= 0:
        raise ValueError("invalid service makespan")
    numbers = {"total_ms": row["total_ms"], "throughput_per_s": len(expected) * 1000 / row["total_ms"],
        "mean_job_ms": statistics.mean(row["job_completion_ms"].values()),
        "max_job_ms": max(row["job_completion_ms"].values()),
        "max_first_response_ms": max(row["first_response_ms"].values()),
        "mean_flow_ms": statistics.mean(r["flow_ms"] for r in row["requests"]),
        "max_wait_ms": max(r["wait_ms"] for r in row["requests"]),
        "computed_prompt_tokens": computed, "cached_tokens": cached,
        "cache_fraction": cached / (computed + cached),
        "continuation_computed_tokens": sum(r["prompt_n"] for r in continuing),
        "continuation_cache_fraction": (sum(r["cache_n"] for r in continuing) / sum(r["input_tokens"] for r in continuing)) if continuing else None,
        "startup_ms": row["startup_ms"], "server_peak_rss_kib": row["server_peak_rss_kib"],
        "inference_calls": len(expected), "generated_tokens": sum(r["tokens_predicted"] for r in indexed.values())}
    if workload is not None:
        numbers["max_admission_lag_ms"] = max(r["admission_lag_ms"] for r in row["requests"])
        numbers["max_ready_wait_ms"] = max(r["wait_ms"] + r["admission_lag_ms"] for r in row["requests"])
    if "server_cpu_ticks" in row:
        ticks = row["server_cpu_ticks"]
        if (not isinstance(ticks, dict) or set(ticks) != {"start", "end", "ticks_per_second"}
                or any(type(ticks[k]) is not int or ticks[k] < 0 for k in ticks)
                or ticks["end"] < ticks["start"] or ticks["ticks_per_second"] == 0):
            raise ValueError("invalid model CPU accounting")
        numbers["server_cpu_seconds"] = (ticks["end"] - ticks["start"]) / ticks["ticks_per_second"]
        numbers["server_mean_cpu_cores"] = numbers["server_cpu_seconds"] * 1000 / row["total_ms"]
    if any(value is not None and (not math.isfinite(value) or value < 0) for value in numbers.values()):
        raise ValueError("invalid numeric result")
    return numbers


def validate_arrivals(row, definitions):
    if set(row["arrival_admitted_ms"]) != set(definitions):
        raise ValueError("arrival denominator mismatch")
    requests = {(r["id"], r["turn"]): r for r in row["requests"]}
    tools = {(t["id"], t["turn"]): t for t in row["tools"]}
    for (id_, turn), request in requests.items():
        for key in ("ready_ms", "admission_lag_ms"):
            if not math.isfinite(request[key]) or request[key] < 0:
                raise ValueError("invalid arrival measurement")
        if (request["started_ms"] < request["admitted_ms"]
                or request["admitted_ms"] < request["ready_ms"]
                or abs(request["admitted_ms"] - request["ready_ms"] - request["admission_lag_ms"]) > .001):
            raise ValueError("arrival timing partition mismatch")
        if turn == 0:
            if (abs(request["ready_ms"] - definitions[id_]["arrival_ms"]) > .001
                    or row["arrival_admitted_ms"][id_] != request["admitted_ms"]):
                raise ValueError("request precedes its scheduled arrival")
        else:
            tool = tools[id_, turn]
            times = [requests[id_, turn - 1]["ended_ms"], tool["submitted_ms"],
                     tool["started_ms"], tool["ready_ms"], request["admitted_ms"]]
            if (any(not math.isfinite(t) or t < 0 for t in times)
                    or times != sorted(times) or request["ready_ms"] != tool["ready_ms"]
                    or tool["ready_ms"] - tool["started_ms"] + .001 < definitions[id_]["tool_delays_ms"][turn - 1]):
                raise ValueError("continuation violates its tool dependency")


def paired_summary(rows):
    indexed = {(r["round"], r["scenario"], r["arm"]): r for r in rows if r["status"] == "passed"}
    result = []
    for scenario in sorted({r["scenario"] for r in rows}):
        pairs = [(r, indexed[(r["round"], scenario, "baseline")])
                 for r in indexed.values() if r["scenario"] == scenario and r["arm"] == "runtime"
                 and (r["round"], scenario, "baseline") in indexed]
        for metric in METRICS:
            if not pairs:
                continue
            ratios = [a[metric] / b[metric] if b[metric] > 0 else None for a, b in pairs]
            defined = all(r is not None for r in ratios)
            geometric = (0 if 0 in ratios else statistics.geometric_mean(ratios)) if defined else None
            result.append({"scenario": scenario, "metric": metric, "pairs": len(pairs),
                "baseline_median": statistics.median(b[metric] for _, b in pairs),
                "candidate_median": statistics.median(a[metric] for a, _ in pairs),
                "change_percent": 100 * (geometric - 1) if defined else None,
                "min_change_percent": 100 * (min(ratios) - 1) if defined else None,
                "max_change_percent": 100 * (max(ratios) - 1) if defined else None,
                "paired_changes_percent": json.dumps([100 * (ratio - 1) if ratio is not None else None for ratio in ratios])})
    return result


def analyze(root, allow_incomplete=False):
    plan = json.loads((root / "plan.json").read_text())
    workload = plan.get("workload")
    if workload is not None:
        workloads.validate(workload)
        rounds = len(plan["cells"]) // 2
        if (plan.get("workload_sha256") != workloads.digest(workload)
                or plan["cells"] != workloads.cells(workload, plan["phase"], rounds)):
            raise ValueError("inconsistent scenario identity or planned comparisons")
    backend_settings = plan.get("backend_settings")
    if backend_settings is not None:
        if (not isinstance(backend_settings, dict)
                or set(backend_settings) not in ({"flash_attn"}, {"flash_attn", "prefill_threads"})
                or backend_settings["flash_attn"] not in ("auto", "off")):
            raise ValueError("invalid planned backend settings")
        if "prefill_threads" in backend_settings:
            workloads.bounded(backend_settings["prefill_threads"], 1, 2, "prefill_threads")
    keys = {(c["round"], c["scenario"], c["arm"]) for c in plan["cells"]}
    if len(keys) != len(plan["cells"]) or plan["planned"] != len(keys):
        raise ValueError("inconsistent planned denominator")
    rows, hashes, references = [], {}, {}
    attempted = 0
    for cell in plan["cells"]:
        name = f"r{cell['round']}-{cell['scenario']}-{cell['arm']}"
        directory = root / name
        row = dict(cell, id=name, status="not_run")
        if (directory / "trial.json").exists():
            raw = json.loads((directory / "trial.json").read_text())
            if any(raw[key] != cell[key] for key in ("round", "scenario", "arm")):
                raise ValueError("trial identity differs from plan")
            if raw["status"] not in ("passed", "failed"):
                raise ValueError("invalid attempt status")
            if backend_settings is not None and raw.get("backend_settings") != backend_settings:
                raise ValueError("backend settings differ from the frozen plan")
            row.update(status=raw["status"], error_types=";".join(e["type"] for e in raw["errors"]))
            for filename in ("trial.json", "requests.json", "queue-events.json", "server.log", "queue.log"):
                if (directory / filename).is_file():
                    hashes[f"{name}/{filename}"] = digest(directory / filename)
            calls = json.loads((directory / "requests.json").read_text()) if (directory / "requests.json").exists() else []
            attempted += sum(r["path"] == "/completion" for r in calls)
            if raw["status"] == "passed":
                if backend_settings is not None and "prefill_threads" in backend_settings and "server_cpu_ticks" not in raw:
                    raise ValueError("missing model CPU accounting")
                row.update(validate_trial(raw, directory, workload))
                evidence = {key: raw[key] for key in ("generation", "effects", "fixture_sha256")}
                reference = references.setdefault(cell["scenario"], evidence)
                if evidence != reference:
                    raise ValueError("work differs between arms or repeats")
        rows.append(row)
    counts = {key: sum(r["status"] == key for r in rows) for key in ("passed", "failed", "not_run")}
    if not allow_incomplete and counts["passed"] != len(rows):
        raise ValueError("incomplete phase; use --allow-incomplete to retain every denominator")
    manifest = {"phase": plan["phase"], "planned": len(rows), **counts,
        "inference_calls_attempted": attempted, "plan_sha256": digest(root / "plan.json"),
        "source_sha256": plan["source_sha256"], "model_sha256": plan["model_sha256"],
        "executable_sha256": plan["executable_sha256"], "raw_sha256": hashes,
        "analysis_sha256": digest(Path(__file__)), "scope": plan["scope"]}
    if workload is not None:
        manifest.update(workload=workload, workload_sha256=workloads.digest(workload),
                        config_file_sha256=plan["config_file_sha256"], **workloads.budget(workload))
    if backend_settings is not None:
        manifest["backend_settings"] = backend_settings
    return rows, paired_summary(rows), manifest


def write_csv(path, rows):
    fields = list(dict.fromkeys(key for row in rows for key in row))
    with path.open("x", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--allow-incomplete", action="store_true")
    args = parser.parse_args()
    rows, summary, manifest = analyze(args.root, args.allow_incomplete)
    args.output.mkdir()
    write_csv(args.output / "trials.csv", rows)
    write_csv(args.output / "summary.csv", summary)
    (args.output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps({key: manifest[key] for key in
        ("phase", "planned", "passed", "failed", "not_run", "inference_calls_attempted")}))


if __name__ == "__main__":
    main()
