#!/usr/bin/env python3
"""Verify and summarize native tool experiments, retaining incomplete cells."""

import argparse
import csv
import hashlib
import itertools
import json
import math
from pathlib import Path
import statistics


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def key(row):
    return row["round"], row["workload"], row["model_ms"], row["arm"]


def partition(intervals, batch):
    """Partition elapsed time without adding overlapping tool durations."""
    if not math.isfinite(batch) or batch <= 0:
        raise ValueError("invalid batch duration")
    points = {0.0, batch}
    for interval in intervals:
        start, end = interval["start_ms"], interval["end_ms"]
        if (interval["kind"] not in ("model", "tool") or not math.isfinite(start)
                or not math.isfinite(end) or not 0 <= start <= end <= batch):
            raise ValueError("invalid or out-of-window interval")
        points.update((start, end))
    result = {"model_only_ms": 0.0, "tool_only_ms": 0.0, "model_tool_overlap_ms": 0.0, "other_ms": 0.0}
    points = sorted(points)
    for left, right in zip(points, points[1:]):
        middle = (left + right) / 2
        active = [i["kind"] for i in intervals if i["start_ms"] <= middle < i["end_ms"]]
        if active.count("model") > 1 or active.count("tool") > 2:
            raise ValueError("observed concurrency exceeds declared bounds")
        model, tool = "model" in active, "tool" in active
        field = ("model_tool_overlap_ms" if model and tool else "model_only_ms" if model
                 else "tool_only_ms" if tool else "other_ms")
        result[field] += right - left
    return result


def verify_passed(row, directory):
    model_only = row["workload"] == "model-only"
    batched = row["workload"] == "independent-sqlite" and row["arm"] == "native-batch"
    requests = 2 if model_only else 6 if batched else 8
    if (row["model_requests"] != requests or row["tool_calls"] != (0 if model_only else 6)
            or row["peak_backend"] != 1 or row["native_reuses"] != 2 or row["errors"]):
        raise ValueError("incorrect successful-trial counts or outcome")
    if len(row["flow_ms"]) != 2 or any(not 0 < flow <= row["batch_ms"] for flow in row["flow_ms"]):
        raise ValueError("invalid arrival-relative flow time")
    intervals = row["intervals"]
    if (sum(i["kind"] == "model" for i in intervals) != requests
            or sum(i["kind"] == "tool" for i in intervals) != row["tool_calls"]):
        raise ValueError("missing observed intervals")
    times = partition(intervals, row["batch_ms"])
    expected_names = set() if model_only else {f"{w}-{s}.json" for w in "AB" for s in ("left", "right", "merge")}
    if set(row["output_sha256"]) != expected_names:
        raise ValueError("missing or unexpected committed outputs")
    total = lambda n: (n // 997) * 997 * 996 // 2 + (n % 997) * (n % 997 - 1) // 2
    expected = {"left": (10000, total(10000)), "right": (10000, total(20000)-total(10000)), "merge": (20000, total(20000))}
    cpu, rss = 0.0, 0
    for name in expected_names:
        path = directory / name
        stage = name.split("-", 1)[1].removesuffix(".json")
        count, value = expected[stage]
        if digest(path) != row["output_sha256"][name] or json.loads(path.read_text()) != {"rows": count, "sum": value}:
            raise ValueError("committed effect does not match proof or expected content")
        metrics = json.loads((directory / name.replace(".json", "-metrics.json")).read_text())
        if not math.isfinite(metrics["cpu_ms"]) or metrics["cpu_ms"] < 0 or metrics["max_rss_kib"] <= 0:
            raise ValueError("invalid tool process metrics")
        cpu += metrics["cpu_ms"]
        rss = max(rss, metrics["max_rss_kib"])
    if not math.isclose(cpu, row["tool_cpu_ms"], abs_tol=1e-6) or rss != row["tool_max_rss_kib"]:
        raise ValueError("tool metrics disagree with raw process records")
    return times


def load_run(root, allow_incomplete=False):
    plan = json.loads((root / "plan.json").read_text())
    planned = set(itertools.product(range(plan["rounds"]), plan["workloads"], plan["model_ms"], plan["arms"]))
    rows = {}
    for path in sorted(root.glob("*/trial.json")):
        row = json.loads(path.read_text())
        identity = key(row)
        if identity not in planned or identity in rows or row["id"] != path.parent.name:
            raise ValueError("duplicate, unexpected or misidentified trial")
        if row["status"] not in ("passed", "failed"):
            raise ValueError("unknown trial status")
        row = dict(row, raw_sha256=digest(path))
        if row["status"] == "passed":
            row.update(verify_passed(row, path.parent))
        rows[identity] = row
    failed = sum(r["status"] == "failed" for r in rows.values())
    missing = planned - rows.keys()
    if (failed or missing) and not allow_incomplete:
        raise ValueError("incomplete/failed matrix; use --allow-incomplete to expose all statuses")
    for r, w, m, a in missing:
        rows[r, w, m, a] = {"id": f"r{r}-{w}-m{m}-{a}", "round": r, "workload": w, "model_ms": m,
                            "arm": a, "status": "not-run", "raw_sha256": ""}
    counts = {"planned": len(planned), "attempted": len(planned)-len(missing),
              "passed": len(planned)-len(missing)-failed, "failed": failed, "not_run": len(missing)}
    return plan, rows, counts


def geometric_change(ratios):
    return 100 * (math.exp(statistics.mean(math.log(r) for r in ratios)) - 1)


def summarize(rows):
    summary = []
    groups = sorted({(r["workload"], r["model_ms"], r["arm"]) for r in rows.values()})
    for workload, model, arm in groups:
        group = [r for r in rows.values() if (r["workload"], r["model_ms"], r["arm"]) == (workload, model, arm)]
        good = [r for r in group if r["status"] == "passed"]
        item = {"workload": workload, "model_ms": model, "arm": arm, "planned": len(group),
                "passed": len(good), "failed": sum(r["status"] == "failed" for r in group),
                "not_run": sum(r["status"] == "not-run" for r in group)}
        pairs = [(r, rows[r["round"], workload, model, "serial-turns"]) for r in good
                 if rows[r["round"], workload, model, "serial-turns"]["status"] == "passed"]
        item["pairs"] = len(pairs)
        for field in ("batch_ms", "preparation_ms", "model_only_ms", "tool_only_ms", "model_tool_overlap_ms", "other_ms", "tool_cpu_ms"):
            item["median_"+field] = statistics.median(r[field] for r in good) if good else ""
        for index, name in [(0, "a"), (1, "b")]:
            item[f"median_{name}_flow_ms"] = statistics.median(r["flow_ms"][index] for r in good) if good else ""
        item["median_mean_flow_ms"] = statistics.median(statistics.mean(r["flow_ms"]) for r in good) if good else ""
        item["paired_batch_change_pct"] = geometric_change([r["batch_ms"]/b["batch_ms"] for r, b in pairs]) if pairs else ""
        item["paired_throughput_change_pct"] = geometric_change([b["batch_ms"]/r["batch_ms"] for r, b in pairs]) if pairs else ""
        item["paired_mean_flow_change_pct"] = geometric_change([sum(r["flow_ms"])/sum(b["flow_ms"]) for r, b in pairs]) if pairs else ""
        item["paired_batch_min_pct"] = min(100*(r["batch_ms"]/b["batch_ms"]-1) for r,b in pairs) if pairs else ""
        item["paired_batch_max_pct"] = max(100*(r["batch_ms"]/b["batch_ms"]-1) for r,b in pairs) if pairs else ""
        summary.append(item)
    return summary


def write_csv(path, rows):
    fields = list(dict.fromkeys(k for r in rows for k in r))
    with path.open("x", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=fields, lineterminator="\n")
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
    exported = []
    for row in sorted(rows.values(), key=key):
        fields = {k: row[k] for k in ("id", "round", "workload", "model_ms", "arm", "status", "raw_sha256")}
        if row["status"] == "passed":
            for field in ("preparation_ms", "batch_ms", "model_requests", "tool_calls", "peak_backend", "peak_tools", "native_reuses",
                          "tool_cpu_ms", "tool_max_rss_kib", "model_only_ms", "tool_only_ms", "model_tool_overlap_ms", "other_ms"):
                fields[field] = row[field]
            fields.update(a_flow_ms=row["flow_ms"][0], b_flow_ms=row["flow_ms"][1],
                          mean_flow_ms=statistics.mean(row["flow_ms"]), throughput_per_s=2000/row["batch_ms"])
        if row["status"] != "not-run":
            fields.update(row["resources"])
            fields["error_count"] = len(row["errors"])
        exported.append(fields)
    write_csv(args.output / "trials.csv", exported)
    write_csv(args.output / "summary.csv", summarize(rows))
    record = {"scope": "Warm native Runtime with real tools and scripted model responses; no real-model speedup claim",
              "counts": counts, "plan": plan, "raw_plan_sha256": digest(args.run/"plan.json"),
              "incomplete": bool(counts["failed"] or counts["not_run"]),
              "statistics": "Medians and geometric means of paired ratios versus serial-turns; ranges are descriptive, not confidence intervals",
              "summary_scope": "Completed observations only; failed and not-run cells are retained in counts and trials.csv"}
    with (args.output/"manifest.json").open("x") as output:
        json.dump(record, output, indent=2, allow_nan=False)
        output.write("\n")
    print(json.dumps(counts))


if __name__ == "__main__":
    main()
