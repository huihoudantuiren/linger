#!/usr/bin/env python3
"""Reconcile persistent-service model, queue and tool evidence before pairing."""

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import statistics

IDS = ("amber", "birch", "coral")
METRICS = ("total_ms", "throughput_per_s", "mean_job_ms", "max_job_ms",
           "max_first_response_ms", "mean_flow_ms", "max_wait_ms",
           "computed_prompt_tokens", "continuation_computed_tokens")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validate_trial(row, directory):
    if row["errors"] or not row["cleanup_confirmed"]:
        raise ValueError("successful trial contains errors or unconfirmed cleanup")
    expected_config = {
        "cache_ram_mib": 128 if row["scenario"] in ("resident", "changed-prefix") else 32,
        "tool_delay_s": 2.0 if row["scenario"] == "delayed" else 0.02,
        "mutate_prefix": row["scenario"] == "changed-prefix",
    }
    if row["configuration"] != expected_config:
        raise ValueError("scenario differs from declared controls")
    raw = json.loads((directory / "requests.json").read_text())
    if any(r["status"] != "completed" or r["path"] not in ("/tokenize", "/completion") for r in raw):
        raise ValueError("failed request or unexpected cache manipulation")
    calls = [r for r in raw if r["path"] == "/completion"]
    indexed = {r["label"]: r["response"] for r in calls}
    expected = {f"{id_}-{turn}" for id_ in IDS for turn in range(4)}
    if len(calls) != 12 or set(indexed) != expected or len(row["requests"]) != 12:
        raise ValueError("request denominator mismatch")
    if {key: r["tokens"] for key, r in indexed.items()} != row["generation"]:
        raise ValueError("generated tokens disagree with raw responses")
    if any(r["tokens_predicted"] != 1 or len(r["tokens"]) != 1 for r in indexed.values()):
        raise ValueError("generated work mismatch")
    events = json.loads((directory / "queue-events.json").read_text())
    dispatches = [e for e in events if e.get("type") == "dispatch"]
    if len(dispatches) != 12 or events[-1].get("type") != "done":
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
    if len(row["tools"]) != 9 or len(row["effects"]) != 9:
        raise ValueError("tool denominator mismatch")
    tool_keys = set()
    for tool in row["tools"]:
        id_, turn = tool["id"], tool["turn"]
        key = f"{id_}-{turn}"
        if id_ not in IDS or turn not in (1, 2, 3) or key in tool_keys:
            raise ValueError("invalid or duplicated tool")
        tool_keys.add(key)
        value = {"count": 256, "sum": sum((i * (IDS.index(id_) + 1) + turn) % 997 for i in range(256)), "turn": turn}
        hashed = hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()
        if tool["result"] != value or tool["sha256"] != hashed or row["effects"][key] != hashed:
            raise ValueError("tool result or hash mismatch")
    for id_ in IDS:
        first = next(r for r in row["requests"] if r["id"] == id_ and r["turn"] == 0)
        last = next(r for r in row["requests"] if r["id"] == id_ and r["turn"] == 3)
        if row["first_response_ms"][id_] != first["ended_ms"] or row["job_completion_ms"][id_] != last["ended_ms"]:
            raise ValueError("Task completion boundary mismatch")
    computed = sum(r["prompt_n"] for r in row["requests"])
    cached = sum(r["cache_n"] for r in row["requests"])
    if computed != row["computed_prompt_tokens"] or cached != row["cached_tokens"]:
        raise ValueError("aggregate cache accounting mismatch")
    continuing = [r for r in row["requests"] if r["turn"] > 0]
    numbers = {"total_ms": row["total_ms"], "throughput_per_s": 12000 / row["total_ms"],
        "mean_job_ms": statistics.mean(row["job_completion_ms"].values()),
        "max_job_ms": max(row["job_completion_ms"].values()),
        "max_first_response_ms": max(row["first_response_ms"].values()),
        "mean_flow_ms": statistics.mean(r["flow_ms"] for r in row["requests"]),
        "max_wait_ms": max(r["wait_ms"] for r in row["requests"]),
        "computed_prompt_tokens": computed, "cached_tokens": cached,
        "cache_fraction": cached / (computed + cached),
        "continuation_computed_tokens": sum(r["prompt_n"] for r in continuing),
        "continuation_cache_fraction": sum(r["cache_n"] for r in continuing) / sum(r["input_tokens"] for r in continuing),
        "startup_ms": row["startup_ms"], "server_peak_rss_kib": row["server_peak_rss_kib"],
        "inference_calls": 12, "generated_tokens": 12}
    if any(not math.isfinite(value) or value < 0 for value in numbers.values()):
        raise ValueError("invalid numeric result")
    return numbers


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
            ratios = [a[metric] / b[metric] for a, b in pairs]
            result.append({"scenario": scenario, "metric": metric, "pairs": len(pairs),
                "baseline_median": statistics.median(b[metric] for _, b in pairs),
                "candidate_median": statistics.median(a[metric] for a, _ in pairs),
                "change_percent": 100 * (statistics.geometric_mean(ratios) - 1),
                "min_change_percent": 100 * (min(ratios) - 1),
                "max_change_percent": 100 * (max(ratios) - 1),
                "paired_changes_percent": json.dumps([100 * (ratio - 1) for ratio in ratios])})
    return result


def analyze(root, allow_incomplete=False):
    plan = json.loads((root / "plan.json").read_text())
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
            row.update(status=raw["status"], error_types=";".join(e["type"] for e in raw["errors"]))
            for filename in ("trial.json", "requests.json", "queue-events.json", "server.log", "queue.log"):
                if (directory / filename).is_file():
                    hashes[f"{name}/{filename}"] = digest(directory / filename)
            calls = json.loads((directory / "requests.json").read_text()) if (directory / "requests.json").exists() else []
            attempted += sum(r["path"] == "/completion" for r in calls)
            if raw["status"] == "passed":
                row.update(validate_trial(raw, directory))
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
