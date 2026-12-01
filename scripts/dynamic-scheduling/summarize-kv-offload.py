#!/usr/bin/env python3
"""Recheck owned CPU KV evidence and compare against the native RAM baseline."""

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import statistics


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def timing_boundaries(row, requests):
    total, after = row["total_ms"], row["after_warmup_ms"]
    if not math.isfinite(total) or not math.isfinite(after) or not 0 < after <= total:
        raise ValueError("invalid total/warm-up boundary")
    calls = [r for r in requests if r["path"] == "/completion"]
    labels = [r["label"] for r in calls]
    expected = (["warmup"] if row["arm"].startswith("warm-") else []) + ["first", "other", "resume"]
    if labels != expected or row["request_count"] != len(expected):
        raise ValueError("wrong inference request identities or count")
    if any(r["status"] != "completed" or not math.isfinite(r["elapsed_ms"])
           or r["elapsed_ms"] <= 0 for r in requests):
        raise ValueError("failed or invalid HTTP request in a successful trial")
    if sum(r["elapsed_ms"] for r in calls) > total:
        raise ValueError("serial inference time exceeds the complete sequence")
    return {r["label"]: r for r in requests if r["label"] != "tokenize"}


def verify_trial(row, requests, directory):
    if row["errors"] or not row["cleanup_confirmed"]:
        raise ValueError("unclean successful trial")
    indexed = timing_boundaries(row, requests)
    generations = [indexed[label]["response"]["tokens"] for label in ("first", "other", "resume")]
    if generations != row["generation"]:
        raise ValueError("generation record disagrees with backend responses")
    for label, limit in [("first", 4), ("other", 1), ("resume", 4), ("warmup", 1)]:
        if label not in indexed:
            continue
        response = indexed[label]["response"]
        if not 0 < len(response["tokens"]) <= limit or response["tokens_predicted"] != len(response["tokens"]):
            raise ValueError("generated token budget/count mismatch")
        if response["timings"]["prompt_n"] < 0 or response["timings"]["cache_n"] < 0:
            raise ValueError("negative cache/prefill counts")
    expected = {"rows": 20000, "sum": sum(i % 997 for i in range(20000))}
    effect = directory / "tool/merge.json"
    if (json.loads(effect.read_text()) != expected or row["tool"]["result"] != expected
            or digest(effect) != row["tool"]["output_sha256"]):
        raise ValueError("tool result content/hash mismatch")
    manual = "offload" in row["arm"]
    if manual:
        state = directory / "states/a.bin"
        saved, restored = indexed["save"]["response"], indexed["restore"]["response"]
        if (digest(state) != row["snapshot_sha256"] or state.stat().st_size != row["snapshot_bytes"]
                or saved["n_written"] != row["snapshot_bytes"] or restored["n_read"] != row["snapshot_bytes"]
                or saved["n_saved"] <= 0 or saved["n_saved"] != restored["n_restored"]
                or indexed["resume"]["response"]["timings"]["cache_n"] < row["first_tokens"]):
            raise ValueError("snapshot or observable restore reuse mismatch")
    elif "save" in indexed or "restore" in indexed:
        raise ValueError("unexpected manual KV operation")
    if row["arm"].startswith("warm-") and indexed["first"]["response"]["timings"]["cache_n"] < row["static_tokens"]-1:
        raise ValueError("static warm-up did not yield prefix reuse")
    calls = [r for r in requests if r["path"] == "/completion"]
    numbers = {"total_ms": row["total_ms"], "after_warmup_ms": row["after_warmup_ms"],
               "startup_ms": row["startup_ms"], "tool_ms": row["tool"]["elapsed_ms"],
               "snapshot_bytes": row.get("snapshot_bytes", 0), "server_peak_rss_kib": row["server_peak_rss_kib"],
               "inference_calls": len(calls), "generated_tokens": sum(r["response"]["tokens_predicted"] for r in calls),
               "computed_prompt_tokens": sum(r["response"]["timings"]["prompt_n"] for r in calls),
               "observed_cached_tokens": sum(r["response"]["timings"]["cache_n"] for r in calls)}
    for label in ("warmup", "first", "other", "resume", "save", "restore"):
        numbers[label+"_ms"] = indexed[label]["elapsed_ms"] if label in indexed else 0
    for label in ("first", "resume"):
        for field in ("prompt_n", "cache_n"):
            numbers[label+"_"+field] = indexed[label]["response"]["timings"][field]
    return numbers


def load_run(root, allow_incomplete=False):
    plan = json.loads((root / "plan.json").read_text())
    planned = {(r, a) for r in range(plan["rounds"]) for a in plan["arms"]}
    rows, reference = {}, None
    for path in sorted(root.glob("*/trial.json")):
        row = json.loads(path.read_text())
        key = row["round"], row["arm"]
        if key not in planned or key in rows or path.parent.name != row["id"]:
            raise ValueError("duplicate or unexpected trial")
        if row["status"] not in ("passed", "failed"):
            raise ValueError("unknown status")
        item = {k: row[k] for k in ("id", "round", "arm", "status")}
        item.update(raw_sha256=digest(path), error_count=len(row["errors"]))
        requests_path = path.parent / "requests.json"
        requests = json.loads(requests_path.read_text()) if requests_path.exists() else []
        item["attempted_inference_calls"] = sum(r["path"] == "/completion" for r in requests)
        if row["status"] == "passed":
            item.update(verify_trial(row, requests, path.parent))
            signature = row["input_sha256"], row["generation"]
            if reference is not None and signature != reference:
                raise ValueError("input or generated sequences differ across trials")
            reference = signature
            item.update(row["resources"])
        rows[key] = item
    missing = planned - rows.keys()
    failed = sum(r["status"] == "failed" for r in rows.values())
    if (failed or missing) and not allow_incomplete:
        raise ValueError("incomplete or failed phase; explicit --allow-incomplete required")
    for round_, arm in missing:
        rows[round_, arm] = {"id": f"r{round_}-{arm}", "round": round_, "arm": arm, "status": "not-run",
                            "raw_sha256": "", "attempted_inference_calls": 0}
    counts = {"planned": len(planned), "attempted": len(planned)-len(missing),
              "passed": len(planned)-len(missing)-failed, "failed": failed, "not_run": len(missing),
              "attempted_inference_calls": sum(r["attempted_inference_calls"] for r in rows.values())}
    return plan, rows, counts


def change(ratios):
    return 100 * (math.exp(statistics.mean(math.log(r) for r in ratios)) - 1)


def summarize(rows):
    result = []
    for arm in sorted({a for _, a in rows}):
        group = [r for (_, a), r in rows.items() if a == arm]
        good = [r for r in group if r["status"] == "passed"]
        item = {"arm": arm, "planned": len(group), "passed": len(good)}
        for field in ("total_ms", "after_warmup_ms", "first_ms", "resume_ms", "warmup_ms", "save_ms", "restore_ms", "tool_ms",
                      "computed_prompt_tokens", "observed_cached_tokens", "server_peak_rss_kib"):
            item["median_"+field] = statistics.median(r[field] for r in good) if good else ""
        for baseline in ("native-ram", "recompute"):
            pairs = [(r, rows[r["round"], baseline]) for r in good if rows[r["round"], baseline]["status"] == "passed"]
            prefix = "vs_" + baseline.replace("-", "_")
            item[prefix+"_pairs"] = len(pairs)
            for field in ("total_ms", "after_warmup_ms", "first_ms", "resume_ms"):
                item[prefix+"_"+field+"_change_pct"] = change([r[field]/b[field] for r, b in pairs]) if pairs else ""
            item[prefix+"_total_min_pct"] = min(100*(r["total_ms"]/b["total_ms"]-1) for r,b in pairs) if pairs else ""
            item[prefix+"_total_max_pct"] = max(100*(r["total_ms"]/b["total_ms"]-1) for r,b in pairs) if pairs else ""
        result.append(item)
    return result


def write_csv(path, rows):
    with path.open("x", newline="") as output:
        fields = list(dict.fromkeys(k for row in rows for k in row))
        writer = csv.DictWriter(output, fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--allow-incomplete", action="store_true")
    args = parser.parse_args()
    plan, rows, counts = load_run(args.run, args.allow_incomplete)
    args.output.mkdir()
    write_csv(args.output / "trials.csv", [rows[k] for k in sorted(rows)])
    write_csv(args.output / "summary.csv", summarize(rows))
    manifest = {"counts": counts, "plan": plan, "incomplete": bool(counts["failed"] or counts["not_run"]),
                "statistics": "Medians and geometric means of paired ratios; ranges are descriptive, not confidence intervals",
                "scope": "CPU inference and buffered KV persistence; no GPU transfer or full Linger speedup claim"}
    (args.output / "manifest.json").write_text(json.dumps(manifest, indent=2)+"\n")
    print(json.dumps(counts))


if __name__ == "__main__":
    main()
