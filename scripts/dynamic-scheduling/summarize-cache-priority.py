#!/usr/bin/env python3
"""Validate retained CPU/queue evidence and publish numeric paired comparisons."""

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import statistics


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validate_trial(row, directory):
    if row["errors"] or not row["cleanup_confirmed"]:
        raise ValueError("successful trial has errors or unconfirmed cleanup")
    requests = json.loads((directory / "requests.json").read_text())
    if any(r["status"] != "completed" or r["path"] not in ("/tokenize", "/completion") for r in requests):
        raise ValueError("failed request or unexpected manual cache operation")
    calls = [r for r in requests if r["path"] == "/completion"]
    indexed = {r["label"]: r for r in calls}
    labels = {"initial", "history", "interruption", "cold-1", "cold-2", "cold-3", "resume-A"}
    if len(calls) != 7 or set(indexed) != labels or row["request_count"] != 7:
        raise ValueError("inference accounting mismatch")
    if {key: r["response"]["tokens"] for key, r in indexed.items()} != row["generation"]:
        raise ValueError("generation record disagrees with backend")
    tokens = sum(r["response"]["tokens_predicted"] for r in calls)
    if tokens > 13 or any(len(r["response"]["tokens"]) != r["response"]["tokens_predicted"] for r in calls):
        raise ValueError("generated token budget/count mismatch")
    for key, r in indexed.items():
        if not 0 < r["response"]["tokens_predicted"] <= (4 if key in ("initial", "resume-A") else 1):
            raise ValueError("per-request generation budget mismatch")
    computed = sum(r["response"]["timings"]["prompt_n"] for r in calls)
    cached = sum(r["response"]["timings"]["cache_n"] for r in calls)
    if (computed != row["computed_prompt_tokens"] or cached != row["observed_cached_tokens"]
            or computed < 0 or cached < 0):
        raise ValueError("prompt/cache accounting mismatch")
    effect = directory / "tool/merge.json"
    expected = {"rows": 20000, "sum": sum(i % 997 for i in range(20000))}
    if (json.loads(effect.read_text()) != expected or row["tool"]["result"] != expected
            or digest(effect) != row["tool"]["output_sha256"]):
        raise ValueError("tool output/hash mismatch")
    events = json.loads((directory / "queue-events.json").read_text())
    dispatches = [e for e in events if e.get("type") == "dispatch"]
    order = [e["id"] for e in dispatches]
    queue_input = json.loads((directory / "queue-input.json").read_text())
    history = indexed["history"]["response"]["timings"]
    cache = row["observed_cache"]
    if (cache["cachedTokens"] != history["cache_n"]
            or cache["promptTokens"] != history["cache_n"] + history["prompt_n"]):
        raise ValueError("cache hint does not match observed backend history")
    hints = queue_input["tasks"][-1].get("signals")
    if row["scenario"] == "no-hints":
        if any(task.get("signals") is not None for task in queue_input["tasks"]):
            raise ValueError("no-hints control received runtime signals")
    elif hints is None or hints.get("waitingForTools") is not False:
        raise ValueError("missing tool-ready state")
    elif (("cache" in hints) != (row["arm"] != "tool-only")
          or ("toolReadyAtMs" in hints) != (row["arm"] != "cache-only")
          or ("cache" in hints and hints["cache"] != cache)):
        raise ValueError("ablation signals differ from protocol")
    ordinary = ["cold-1", "cold-2", "cold-3", "resume-A"]
    reordered = ["resume-A", "cold-1", "cold-2", "cold-3"]
    expected_order = ordinary if row["arm"] == "baseline" or row["scenario"] == "no-hints" else reordered
    if (order != expected_order or order != row["order"] or [t["id"] for t in row["tasks"]] != order
            or [t["id"] for t in queue_input["tasks"]] != ordinary
            or queue_input["enabled"] != (row["arm"] != "baseline")
            or events[-1].get("type") != "done"):
        raise ValueError("queue admission/ordering evidence mismatch")
    if row["cache_ram_mib"] != (128 if row["scenario"] == "fits-cache" else 64):
        raise ValueError("native cache capacity differs from protocol")
    for task, dispatch in zip(row["tasks"], dispatches):
        timing = indexed[task["id"]]["response"]["timings"]
        if (task["cache_n"] != timing["cache_n"] or task["prompt_n"] != timing["prompt_n"]
                or task["priority"] != dispatch["priority"]):
            raise ValueError("task metrics disagree with queue/backend")
        if abs(task["flow_ms"] - task["wait_ms"] - task["service_ms"]) > .001:
            raise ValueError("task timing partition mismatch")
    tasks = {t["id"]: t for t in row["tasks"]}
    cold = [t["flow_ms"] for key, t in tasks.items() if key.startswith("cold-")]
    numbers = {
        "total_ms": row["total_ms"], "batch_ms": row["batch_ms"],
        "throughput_per_s": 4000 / row["batch_ms"],
        "mean_flow_ms": statistics.mean(t["flow_ms"] for t in tasks.values()),
        "resume_flow_ms": tasks["resume-A"]["flow_ms"],
        "cold_mean_flow_ms": statistics.mean(cold), "cold_max_flow_ms": max(cold),
        "resume_cache_n": tasks["resume-A"]["cache_n"],
        "resume_prompt_n": tasks["resume-A"]["prompt_n"],
        "computed_prompt_tokens": computed, "observed_cached_tokens": cached,
        "inference_calls": len(calls), "generated_tokens": tokens,
        "tool_ms": row["tool"]["elapsed_ms"], "startup_ms": row["startup_ms"],
        "queue_startup_ms": row["queue_startup_ms"],
        "server_peak_rss_kib": row["server_peak_rss_kib"],
    }
    if any(not math.isfinite(v) or v < 0 for v in numbers.values()):
        raise ValueError("invalid performance number")
    if row["total_ms"] < row["batch_ms"] or max(t["flow_ms"] for t in tasks.values()) > row["batch_ms"]:
        raise ValueError("invalid sequence/batch boundary")
    return numbers


def paired_summary(rows):
    indexed = {(r["round"], r["scenario"], r["arm"]): r for r in rows if r["status"] == "passed"}
    result = []
    groups = sorted({(r["scenario"], r["arm"]) for r in rows if r["arm"] != "baseline"})
    for scenario, arm in groups:
        pairs = [(r, indexed[(r["round"], scenario, "baseline")]) for r in indexed.values()
                 if r["scenario"] == scenario and r["arm"] == arm
                 and (r["round"], scenario, "baseline") in indexed]
        for metric in ("total_ms", "batch_ms", "throughput_per_s", "mean_flow_ms", "resume_flow_ms",
                       "cold_mean_flow_ms", "cold_max_flow_ms", "computed_prompt_tokens"):
            if not pairs:
                continue
            ratios = [a[metric] / b[metric] for a, b in pairs]
            result.append({"scenario": scenario, "arm": arm, "metric": metric, "pairs": len(pairs),
                           "baseline_median": statistics.median(b[metric] for _, b in pairs),
                           "candidate_median": statistics.median(a[metric] for a, _ in pairs),
                           "change_percent": 100 * (statistics.geometric_mean(ratios) - 1),
                           "min_change_percent": 100 * (min(ratios) - 1),
                           "max_change_percent": 100 * (max(ratios) - 1),
                           "paired_changes_percent": json.dumps([100 * (r - 1) for r in ratios])})
    return result


def analyze(root, allow_incomplete=False):
    plan = json.loads((root / "plan.json").read_text())
    keys = {(c["round"], c["scenario"], c["arm"]) for c in plan["cells"]}
    if len(keys) != len(plan["cells"]) or plan["planned"] != len(keys):
        raise ValueError("duplicate or inconsistent planned trial denominator")
    rows, hashes, reference, prepared = [], {}, None, None
    for cell in plan["cells"]:
        name = f"r{cell['round']}-{cell['scenario']}-{cell['arm']}"
        directory = root / name
        row = dict(cell, id=name, status="not_run")
        if (directory / "trial.json").exists():
            raw = json.loads((directory / "trial.json").read_text())
            if any(raw[key] != cell[key] for key in ("round", "scenario", "arm")):
                raise ValueError("trial identity differs from plan")
            row["status"] = raw["status"]
            row["error_types"] = ";".join(e["type"] for e in raw["errors"])
            for path in ("trial.json", "requests.json", "queue-events.json", "queue-input.json", "server.log", "tool/merge.json"):
                if (directory / path).is_file():
                    hashes[f"{name}/{path}"] = digest(directory / path)
            if raw["status"] == "passed":
                row.update(validate_trial(raw, directory))
                if reference is not None and (raw["generation"] != reference or raw["prepared_input_sha256"] != prepared):
                    raise ValueError("output or prepared inputs differ across successful trials")
                reference, prepared = raw["generation"], raw["prepared_input_sha256"]
        rows.append(row)
    counts = {key: sum(row["status"] == key for row in rows) for key in ("passed", "failed", "not_run")}
    if not allow_incomplete and counts["passed"] != len(rows):
        raise ValueError("incomplete phase; retain denominators with --allow-incomplete")
    manifest = {"phase": plan["phase"], "planned": len(rows), **counts,
                "inference_calls_attempted": sum(len([r for r in json.loads((root / row["id"] / "requests.json").read_text())
                                                        if r["path"] == "/completion"])
                                                 for row in rows if (root / row["id"] / "requests.json").is_file()),
                "model_sha256": plan["model_sha256"], "executable_sha256": plan["executable_sha256"],
                "plan_sha256": digest(root / "plan.json"), "source_sha256": plan["source_sha256"],
                "analysis_sha256": digest(Path(__file__)), "raw_sha256": hashes,
                "scope": plan["scope"]}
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
    print(json.dumps({k: manifest[k] for k in ("phase", "planned", "passed", "failed", "not_run", "inference_calls_attempted")}))


if __name__ == "__main__":
    main()
