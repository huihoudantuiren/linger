#!/usr/bin/env python3
"""Verify and summarize published CPU service results without running a model."""

import argparse
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import re
import statistics

ROOT = Path(__file__).resolve().parents[2]
STUDIES = {
    "prefill": ("prefill-parallelism", "prefill_threads", (1, 2), 3, "Prefill threads"),
    "cache-budget": ("service-cache-tuning", "capacity_mib", (64, 128), 2, "Cache MiB"),
}
MAX_FILE_BYTES = 8 * 1024 * 1024


def verified_files(directory):
    """Read a bounded, flat checksum manifest and retain the verified bytes."""
    directory = Path(directory).resolve(strict=True)
    manifest = directory / "SHA256SUMS"
    if manifest.is_symlink():
        raise ValueError("checksum manifest must not be a symbolic link")
    with manifest.open("rb") as stream:
        raw = stream.read(65_537)
    if len(raw) > 65_536:
        raise ValueError("checksum manifest exceeds 64 KiB")
    lines = raw.decode("utf-8").splitlines()
    if not 1 <= len(lines) <= 64:
        raise ValueError("checksum manifest needs 1 to 64 entries")
    files = {}
    total = 0
    for line in lines:
        match = re.fullmatch(r"([a-f0-9]{64})  ([A-Za-z0-9][A-Za-z0-9._-]*)", line)
        if not match:
            raise ValueError("manifest entries must name files in the selected directory")
        digest, name = match.groups()
        if name in files:
            raise ValueError("duplicate manifest entry: " + name)
        path = directory / name
        if path.is_symlink() or not path.is_file():
            raise ValueError("missing or symbolic evidence file: " + name)
        with path.open("rb") as stream:
            content = stream.read(MAX_FILE_BYTES + 1)
        total += len(content)
        if len(content) > MAX_FILE_BYTES or total > 16 * 1024 * 1024:
            raise ValueError("evidence exceeds the inspection byte budget")
        if hashlib.sha256(content).hexdigest() != digest:
            raise ValueError("checksum mismatch: " + name)
        files[name] = content
    return files


def number(row, field, positive=True):
    value = float(row[field])
    if not math.isfinite(value) or (value <= 0 if positive else value < 0):
        raise ValueError("invalid measured value: " + field)
    return value


def inspect(study, directory=None):
    folder, setting, levels, rounds, label = STUDIES[study]
    files = verified_files(directory or ROOT / "docs/dynamic-scheduling" / folder)
    if "measured-trials.csv" not in files:
        raise ValueError("manifest omits measured-trials.csv")
    reader = csv.DictReader(io.StringIO(files["measured-trials.csv"].decode("utf-8")))
    fields = reader.fieldnames or []
    required = {"round", "arm", "status", "phase", setting, "total_ms", "throughput_per_s",
                "max_first_response_ms", "server_peak_rss_kib", "inference_calls", "generated_tokens"}
    if study == "prefill":
        required.update({"server_cpu_seconds", "server_mean_cpu_cores", "cpu_start", "cpu_end", "cpu_ticks_per_second"})
    if len(fields) != len(set(fields)) or not required.issubset(fields):
        raise ValueError("unexpected measured table columns")
    rows = list(reader)
    expected = {(level, arm, round_) for level in levels for arm in ("baseline", "runtime") for round_ in range(rounds)}
    observed = {}
    for row in rows:
        if None in row or any(value is None for value in row.values()):
            raise ValueError("malformed measured row")
        if row["status"] != "passed" or row["phase"] != "measured":
            raise ValueError("inspection requires the complete measured matrix; failed cells are not filtered")
        key = (int(row[setting]), row["arm"], int(row["round"]))
        if key not in expected or key in observed:
            raise ValueError("unexpected or duplicate comparison cell")
        if int(row["inference_calls"]) != 12 or int(row["generated_tokens"]) != 21:
            raise ValueError("unexpected work count for this published study")
        seconds = number(row, "total_ms") / 1000
        if not math.isclose(number(row, "throughput_per_s"), 12 / seconds, rel_tol=1e-9):
            raise ValueError("throughput differs from completed calls / service time")
        first = number(row, "max_first_response_ms", positive=False) / 1000
        if first > seconds:
            raise ValueError("first response exceeds complete-service time")
        cpu = None
        if study == "prefill":
            cpu = number(row, "server_cpu_seconds")
            ticks = number(row, "cpu_end") - number(row, "cpu_start", positive=False)
            hz = number(row, "cpu_ticks_per_second")
            if not math.isclose(cpu, ticks / hz, rel_tol=1e-9):
                raise ValueError("CPU seconds differ from the recorded process counters")
            if not math.isclose(number(row, "server_mean_cpu_cores"), cpu / seconds, rel_tol=1e-9):
                raise ValueError("mean CPU cores differ from CPU time / service time")
        observed[key] = {"service_seconds": seconds, "first_response_seconds": first,
                         "throughput_per_second": number(row, "throughput_per_s"),
                         "cpu_seconds": cpu, "peak_rss_mib": number(row, "server_peak_rss_kib") / 1024}
    if set(observed) != expected:
        raise ValueError("incomplete measured matrix; no partial comparison is presented")
    groups = []
    for level in levels:
        for arm in ("baseline", "runtime"):
            samples = [observed[level, arm, r] for r in range(rounds)]
            medians = {field: statistics.median(s[field] for s in samples) if samples[0][field] is not None else None
                       for field in samples[0]}
            groups.append({"setting": level, "arm": arm, "samples": samples, "medians": medians})
    return {"study": study, "setting_label": label, "measured_cells": len(rows),
            "rounds_per_condition": rounds, "verified_files": len(files), "groups": groups,
            "scope": "Published bytes and table consistency; not a new run or independent execution proof."}


def format_summary(result):
    lines = [f"Published CPU study: {result['study']}",
             f"Verified {result['verified_files']} files; {result['measured_cells']} measured cells; "
             f"{result['rounds_per_condition']} rounds per condition.",
             "Values are medians. CPU time is model-process user + system time.", "",
             f"{result['setting_label']:<15} {'Policy':<17} {'Service s':>10} {'First resp s':>13} {'CPU s':>10} {'RSS MiB':>10}"]
    for group in result["groups"]:
        m = group["medians"]
        policy = "Semantic + aging" if group["arm"] == "baseline" else "Runtime hints"
        cpu = f"{m['cpu_seconds']:.2f}" if m["cpu_seconds"] is not None else "n/a"
        lines.append(f"{group['setting']:<15} {policy:<17} {m['service_seconds']:>10.3f} "
                     f"{m['first_response_seconds']:>13.3f} {cpu:>10} {m['peak_rss_mib']:>10.1f}")
    lines.extend(["", "First response is the maximum Task first response within each cell, then the median across rounds.",
                  "n/a means not recorded, not zero. Read the study report for per-Task regressions and paired changes.",
                  result["scope"]])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--study", choices=STUDIES, default="prefill")
    parser.add_argument("--directory", type=Path, help="read a local copy of the selected public study")
    parser.add_argument("--format", choices=("summary", "json"), default="summary")
    args = parser.parse_args()
    try:
        result = inspect(args.study, args.directory)
    except (OSError, UnicodeError, ValueError, KeyError) as error:
        parser.exit(2, f"error: {error}\n")
    print(json.dumps(result, indent=2, allow_nan=False) if args.format == "json" else format_summary(result))


if __name__ == "__main__":
    main()
