"""Strict, bounded configuration for synthetic personal-agent workloads."""

import hashlib
import json
from pathlib import Path
import re

FIELDS = {"version", "name", "cache_ram_mib", "shared_prefix_tokens", "tool_workers", "tasks"}
TASK_FIELDS = {"id", "arrival_ms", "base_priority", "private_tokens", "turns",
               "output_tokens", "tool_delays_ms", "prefix_mode"}
NAME = re.compile(r"[a-z][a-z0-9-]{0,39}\Z")


def bounded(value, low, high, field):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{field} must be an integer from {low} to {high}")
    return value


def keys(value, expected, field):
    if not isinstance(value, dict) or set(value) != expected:
        raise ValueError(f"{field} must contain exactly: {', '.join(sorted(expected))}")


def validate(value):
    keys(value, FIELDS, "scenario")
    bounded(value["version"], 1, 1, "version")
    if not isinstance(value["name"], str) or not NAME.fullmatch(value["name"]):
        raise ValueError("name must be a short lowercase identifier")
    bounded(value["cache_ram_mib"], 1, 128, "cache_ram_mib")
    bounded(value["shared_prefix_tokens"], 0, 128, "shared_prefix_tokens")
    bounded(value["tool_workers"], 1, 4, "tool_workers")
    tasks = value["tasks"]
    if not isinstance(tasks, list) or not 1 <= len(tasks) <= 16:
        raise ValueError("tasks must contain 1 to 16 definitions")
    ids = set()
    for index, task in enumerate(tasks):
        label = f"tasks[{index}]"
        keys(task, TASK_FIELDS, label)
        id_ = task["id"]
        if not isinstance(id_, str) or not NAME.fullmatch(id_) or id_ in ids:
            raise ValueError(f"{label}.id must be a unique lowercase identifier")
        ids.add(id_)
        bounded(task["arrival_ms"], 0, 30_000, label + ".arrival_ms")
        bounded(task["base_priority"], 0, 100, label + ".base_priority")
        bounded(task["private_tokens"], 16, 512, label + ".private_tokens")
        bounded(task["turns"], 1, 8, label + ".turns")
        bounded(task["output_tokens"], 1, 8, label + ".output_tokens")
        if task["prefix_mode"] not in ("stable", "rotating"):
            raise ValueError(f"{label}.prefix_mode must be stable or rotating")
        delays = task["tool_delays_ms"]
        if not isinstance(delays, list) or len(delays) != task["turns"] - 1:
            raise ValueError(f"{label}.tool_delays_ms needs one delay between consecutive turns")
        for delay in delays:
            bounded(delay, 0, 30_000, label + ".tool_delays_ms")
        if task["arrival_ms"] + sum(delays) >= 180_000:
            raise ValueError(f"{label} cannot fit the 180-second trial deadline even without inference")
    limits = budget(value)
    if limits["requests_per_cell"] > 48 or limits["generated_token_cap_per_cell"] > 128:
        raise ValueError("scenario exceeds 48 calls or 128 generated tokens per cell")
    return value


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON field: {key}")
        result[key] = value
    return result


def read(path):
    with Path(path).open("rb") as stream:
        raw = stream.read(65_537)
    if len(raw) > 65_536:
        raise ValueError("scenario exceeds 64 KiB")
    return validate(json.loads(raw, object_pairs_hook=unique_object))


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


def budget(value):
    return {"tasks_per_cell": len(value["tasks"]),
            "requests_per_cell": sum(t["turns"] for t in value["tasks"]),
            "tools_per_cell": sum(t["turns"] - 1 for t in value["tasks"]),
            "generated_token_cap_per_cell": sum(t["turns"] * t["output_tokens"] for t in value["tasks"]),
            "last_scheduled_arrival_ms": max(t["arrival_ms"] for t in value["tasks"])}


def cells(value, phase, rounds=3):
    if phase not in ("qualification", "measured"):
        raise ValueError("phase must be qualification or measured")
    bounded(rounds, 1, 3, "rounds")
    return [{"round": round_, "scenario": value["name"],
             "arm": ("baseline", "runtime")[(index + round_) % 2]}
            for round_ in range(1 if phase == "qualification" else rounds) for index in range(2)]
