#!/usr/bin/env python3
"""Read cache counters from a hash-bound qualified trace; never contact a service."""

import argparse
import csv
import hashlib
import json
from pathlib import Path
import statistics


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def identity(row):
    return row.get("measurement_epoch"), row["number"], row["started_at_ms"]


def counters(usage):
    if usage is None:
        return {"usage_present": False}
    prompt, completion = usage["prompt_tokens"], usage["completion_tokens"]
    cached = usage["prompt_tokens_details"]["cached_tokens"]
    require(all(type(value) is int and value >= 0 for value in (prompt, completion, cached)),
            "invalid token counter")
    require(prompt > 0 and cached <= prompt, "invalid cached-token fraction")
    require(usage["total_tokens"] == prompt + completion, "inconsistent token total")
    return {"usage_present": True, "prompt_tokens": prompt, "completion_tokens": completion,
            "cached_tokens": cached, "uncached_tokens": prompt-cached,
            "cached_fraction": cached/prompt}


def select_requests(stream, proof, workflow):
    start, end = workflow["started_at_ms"], workflow["ended_at_ms"]
    require(end > start and end-start == workflow["duration_ms"], "invalid workflow interval")
    task_requests = {identity(row): row["task"] for row in proof["model_requests"]}
    require(len(task_requests) == len(proof["model_requests"]), "duplicate Task request")
    require(set(task_requests.values()) == set("ABC"), "expected qualified three-Task trace")
    begun, finished = {}, {}
    for line in stream:
        row = json.loads(line)
        if row.get("event") not in ("started", "finished") or row.get("caller_class") != "native_runtime":
            continue
        if not start <= row["received_at_ms"] <= end:
            continue
        require(any(label == proof["label"] or label.startswith(proof["label"]+"-")
                    for label in row.get("labels", [])), "unattributed request in workflow window")
        target = begun if row["event"] == "started" else finished
        key = identity(row)
        require(key not in target or target[key] == row, "conflicting request record")
        target[key] = row
    require(begun.keys() == finished.keys() and task_requests.keys() <= finished.keys(),
            "incomplete request coverage")
    require(len(finished) == workflow["all_attributed_native_requests"]["request_count"]
            and len(task_requests) == workflow["task_requests"]["request_count"],
            "request denominator differs from qualified metrics")
    rows = []
    for ordinal, (key, row) in enumerate(sorted(finished.items(), key=lambda item: item[1]["started_at_ms"]), 1):
        require(start <= row["started_at_ms"] <= row["ended_at_ms"] <= end, "unbounded request")
        rows.append({"ordinal": ordinal, "role": task_requests.get(key, "Meta"),
                     "outcome": row["outcome"], "duration_ms": row["ended_at_ms"]-row["started_at_ms"],
                     **counters(row.get("usage"))})
    return rows


def summarize(rows):
    result = {}
    for name in ("all", "Task", "Meta"):
        group = [row for row in rows if name == "all" or (row["role"] == "Meta") == (name == "Meta")]
        known = [row for row in group if row["usage_present"]]
        total = sum(row["prompt_tokens"] for row in known)
        cached = sum(row["cached_tokens"] for row in known)
        result[name] = {"requests": len(group), "with_usage": len(known), "without_usage": len(group)-len(known),
                        "prompt_tokens_with_usage": total, "cached_tokens_with_usage": cached,
                        "uncached_tokens_with_usage": total-cached,
                        "token_weighted_cached_fraction": cached/total if total else None,
                        "median_request_cached_fraction": statistics.median(row["cached_fraction"] for row in known) if known else None,
                        "requests_with_zero_cached_tokens": sum(row["cached_tokens"] == 0 for row in known)}
    return result


def audit(trial, audit_path, partition_path, requests_path):
    partition = json.loads(partition_path.read_text())
    paths = {"proof": trial/"proof.json", "metrics": trial/"metrics.json", "trial": trial/"trial.ndjson",
             "audit": audit_path, "requests": requests_path}
    hashes = {name: digest(path) for name, path in paths.items()}
    require(hashes == partition["input_sha256"], "inputs differ from qualified time partition")
    proof, metrics, strict = [json.loads(paths[name].read_text()) for name in ("proof", "metrics", "audit")]
    require(proof["status"] == strict["status"] == "passed" and metrics["status"] == "verified",
            "trace qualification failed")
    require(proof["label"] == metrics["label"] == strict["label"], "qualification labels differ")
    require(strict["native_workload_proof_sha256"] == hashes["proof"], "strict audit proof mismatch")
    require(all(metrics["evidence_sha256"][name+suffix] == hashes[name]
                for name, suffix in (("proof", ".json"), ("trial", ".ndjson"))), "metric evidence mismatch")
    with requests_path.open() as stream:
        rows = select_requests(stream, proof, metrics["metrics"]["workflow"])
    require(len(rows) == partition["proxy_requests"] and sum(row["role"] != "Meta" for row in rows)
            == partition["task_proxy_requests"], "partition request denominator mismatch")
    manifest = {"input_sha256": hashes, "partition_sha256": digest(partition_path),
                "audit_source_sha256": digest(Path(__file__)), "summary": summarize(rows),
                "scope": "Reported cached prompt tokens in one historical qualification; not KV location, transfer savings or an A/B result",
                "missing_usage": "Retained as unknown, excluded only from token-fraction denominator"}
    return rows, manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trial", type=Path, required=True)
    parser.add_argument("--audit", type=Path, required=True)
    parser.add_argument("--partition", type=Path, required=True)
    parser.add_argument("--requests", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    rows, manifest = audit(args.trial, args.audit, args.partition, args.requests)
    args.output.mkdir()
    with (args.output/"requests.csv").open("x", newline="") as output:
        writer = csv.DictWriter(output, list(dict.fromkeys(key for row in rows for key in row)), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    (args.output/"manifest.json").write_text(json.dumps(manifest, indent=2)+"\n")
    print(json.dumps(manifest["summary"]))


if __name__ == "__main__":
    main()
