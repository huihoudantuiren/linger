#!/usr/bin/env python3
"""Validate complete ModelQueue matrices and summarize every paired condition."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import statistics


def require(condition, message):
    if not condition:
        raise ValueError(message)


def reject_constant(value):
    raise ValueError(f"Non-finite JSON constant: {value}")


def read_matrix(path):
    content = Path(path).read_bytes()
    rows = [
        json.loads(line, parse_constant=reject_constant)
        for line in content.splitlines()
    ]
    require(len(rows) >= 3, "Matrix is incomplete")
    require(all(isinstance(row, dict) for row in rows), "Records must be objects")
    manifest = rows[0]
    require(manifest.get("type") == "manifest", "Missing manifest")
    require(manifest.get("version") in (1, 2), "Unsupported matrix version")
    require(rows[-1].get("type") == "complete", "Matrix did not complete")
    for key in ("measured_rounds", "warmup_rounds"):
        value = manifest.get(key)
        require(type(value) is int and 0 <= value <= 1000, f"Invalid {key}")
    require(manifest["measured_rounds"] > 0, "No measured rounds")
    sizes, modes = manifest.get("sizes", []), manifest.get("modes", [])
    require(
        bool(sizes) and all(type(x) is int and x > 0 for x in sizes),
        "Invalid sizes",
    )
    require(len(set(sizes)) == len(sizes), "Duplicate sizes")
    require(
        bool(modes)
        and all(x in ("burst", "refresh", "priority-churn") for x in modes),
        "Invalid modes",
    )
    require(len(set(modes)) == len(modes), "Duplicate modes")
    for value in manifest.get("source_sha256", {}).values():
        require(
            isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value),
            "Invalid source hash",
        )
    require(
        set(manifest.get("source_sha256", {})) == {"baseline", "candidate"},
        "Missing source hashes",
    )
    phases = (
        ("warmup", manifest["warmup_rounds"]),
        ("measured", manifest["measured_rounds"]),
    )
    total = sum(count for _, count in phases) * len(sizes) * len(modes) * 2
    require(len(rows) == total + 2, "Missing or extra records")
    expected = {
        (phase, round_index, mode, size, arm)
        for phase, count in phases
        for round_index in range(count)
        for mode in modes
        for size in sizes
        for arm in ("baseline", "candidate")
    }
    samples = {}
    for row in rows[1:-1]:
        require(
            row.get("type") == "sample" and row.get("status") == "passed",
            "Non-passing sample",
        )
        key = tuple(
            row.get(name) for name in ("phase", "round", "mode", "size", "arm")
        )
        require(key in expected and key not in samples, "Unexpected or duplicate sample")
        require(
            type(row.get("operations")) is int and row["operations"] > 0,
            "Invalid operation count",
        )
        for name in ("wall_ms", "cpu_ms", "microseconds_per_operation"):
            value = row.get(name)
            require(
                type(value) in (int, float) and math.isfinite(value) and value > 0,
                f"Invalid {name}",
            )
        require(
            math.isclose(
                row["microseconds_per_operation"],
                row["wall_ms"] * 1000 / row["operations"],
                rel_tol=1e-9,
            ),
            "Timing denominator mismatch",
        )
        require(
            isinstance(row.get("dispatch_sha256"), str)
            and re.fullmatch(r"[0-9a-f]{64}", row["dispatch_sha256"]),
            "Invalid dispatch hash",
        )
        if "operations" in manifest:
            require(
                row["operations"]
                == manifest["operations"][row["mode"]][str(row["size"])],
                "Manifest operation count mismatch",
            )
        samples[key] = row
    require(set(samples) == expected, "Missing samples")
    require(
        rows[-1].get("measured_cells")
        == sum(key[0] == "measured" for key in expected),
        "Completion count mismatch",
    )
    for phase, round_index, mode, size, arm in expected:
        if arm != "baseline":
            continue
        baseline = samples[phase, round_index, mode, size, "baseline"]
        candidate = samples[phase, round_index, mode, size, "candidate"]
        require(
            baseline["operations"] == candidate["operations"],
            "Paired operation counts differ",
        )
        require(
            baseline["dispatch_sha256"] == candidate["dispatch_sha256"],
            "Paired dispatch traces differ",
        )
    if manifest.get("baseline_control"):
        require(
            manifest["source_sha256"]["baseline"]
            == manifest["source_sha256"]["candidate"],
            "Control sources differ",
        )
    return manifest, samples, hashlib.sha256(content).hexdigest()


def paired_stats(pairs):
    result = {"pairs": len(pairs)}
    for metric, name in (("wall_ms", "wall"), ("cpu_ms", "cpu")):
        ratios = [
            candidate[metric] / baseline[metric] for baseline, candidate in pairs
        ]
        result[f"paired_{name}_change_pct"] = 100 * math.expm1(
            statistics.mean(math.log(x) for x in ratios)
        )
        result[f"{name}_pair_range_pct"] = [
            100 * (min(ratios) - 1), 100 * (max(ratios) - 1)
        ]
        for index, arm in enumerate(("baseline", "candidate")):
            result[f"{arm}_{name}_us_median"] = statistics.median(
                pair[index][metric] * 1000 / pair[index]["operations"]
                for pair in pairs
            )
    return result


def summarize(paths):
    matrices = [read_matrix(path) for path in paths]
    require(bool(matrices), "At least one matrix is required")
    require(len({row[2] for row in matrices}) == len(matrices), "Duplicate matrix content")
    manifest = matrices[0][0]
    signature = (
        "version", "base_commit", "node", "typescript", "cpu", "logical_cpus",
        "platform", "measured_rounds", "warmup_rounds", "sizes", "modes",
        "source_sha256", "harness_sha256", "timing", "settle_ms",
        "baseline_control", "operations", "logging", "gc",
    )
    for other, _, _ in matrices[1:]:
        require(
            all(manifest.get(key) == other.get(key) for key in signature),
            "Cannot pool different sources, environments or timing protocols",
        )
    conditions = []
    for mode in manifest["modes"]:
        for size in manifest["sizes"]:
            all_pairs, per_run = [], []
            for path, (_, samples, _) in zip(paths, matrices):
                pairs = [
                    (
                        samples["measured", index, mode, size, "baseline"],
                        samples["measured", index, mode, size, "candidate"],
                    )
                    for index in range(manifest["measured_rounds"])
                ]
                all_pairs.extend(pairs)
                per_run.append({"file": Path(path).name, **paired_stats(pairs)})
            conditions.append({
                "mode": mode, "size": size,
                **paired_stats(all_pairs), "runs": per_run,
            })
    return {
        "base_commit": manifest["base_commit"],
        "source_sha256": manifest["source_sha256"],
        "harness_sha256": manifest["harness_sha256"],
        "timing": manifest.get("timing", "short"),
        "baseline_control": manifest.get("baseline_control", False),
        "files": [
            {"name": Path(path).name, "sha256": row[2]}
            for path, row in zip(paths, matrices)
        ],
        "conditions": conditions,
        "scope": "Paired CPU component estimates; no confidence or application-speedup claim",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "matrices", nargs="+",
        help="Complete JSONL runs of the same implementation and protocol",
    )
    parser.add_argument("--output", type=Path, help="Write a new JSON file; never overwrite")
    args = parser.parse_args()
    try:
        text = json.dumps(summarize(args.matrices), indent=2, allow_nan=False) + "\n"
        if args.output:
            with args.output.open("x", encoding="utf-8") as stream:
                stream.write(text)
        else:
            print(text, end="")
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
