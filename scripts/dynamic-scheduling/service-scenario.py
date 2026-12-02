#!/usr/bin/env python3
"""Plan or run a bounded configurable service on an owned CPU model."""

import argparse
import importlib.util
import json
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "persistent_service", Path(__file__).with_name("persistent-service-benchmark.py"))
service = importlib.util.module_from_spec(spec)
spec.loader.exec_module(service)


def format_summary(plan):
    workload = plan["workload"]
    backend = plan["backend_settings"]
    lines = [
        f"Scenario: {workload['name']}",
        "Plan only: no model, queue, tool or network request is started.",
        "Compare semantic priority + aging with runtime tool/cache hints.",
        "",
        f"{plan['phase'].capitalize()}: {plan['planned']} cells, "
        f"{plan['request_cap']} model calls, at most {plan['generated_token_cap']} generated tokens",
        f"Per cell: tasks={plan['tasks_per_cell']}, model calls={plan['requests_per_cell']}, "
        f"tools={plan['tools_per_cell']}, generated-token cap={plan['generated_token_cap_per_cell']}",
        f"CPU plan: {workload['cache_ram_mib']} MiB native cache, "
        f"{backend['prefill_threads']} prefill thread(s), 1 decode thread, "
        f"Flash Attention {backend['flash_attn']}",
        "",
        "Task | Arrival (s) | Priority | Turns | Output cap/turn | Tool delays (ms) | Prefix",
    ]
    for task in workload["tasks"]:
        delays = ", ".join(str(delay) for delay in task["tool_delays_ms"]) or "none"
        lines.append(f"{task['id']} | {task['arrival_ms'] / 1000:g} | "
                     f"{task['base_priority']} | {task['turns']} | {task['output_tokens']} | "
                     f"{delays} | {task['prefix_mode']}")
    lines.extend(["", "Task names describe synthetic workloads, not connected apps.",
                  "This plan does not measure performance. Use --format json for the full plan."])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("plan", "run"))
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--phase", choices=("qualification", "measured"), default="qualification")
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--format", choices=("json", "summary"), default="json",
                        help="plan console format; --output always saves the complete JSON plan")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--max-cells", type=int, default=6)
    parser.add_argument("--flash-attn", choices=("auto", "off"), default="auto",
                        help="same owned CPU attention setting in both arms; recorded in the plan")
    parser.add_argument("--prefill-threads", type=int, choices=(1, 2), default=1,
                        help="owned CPU prompt-processing threads; decoding remains single-threaded")
    for name in ("server", "model", "node", "temp-parent"):
        parser.add_argument("--" + name, type=Path)
    args = parser.parse_args()
    if args.command != "plan" and args.format != "json":
        parser.error("--format summary is only available for plan")
    workload = service.workloads.read(args.config)
    cells = service.workloads.cells(workload, args.phase, args.rounds)
    plan = {"version": 1, "phase": args.phase, "workload": workload,
            "backend_settings": {"flash_attn": args.flash_attn, "prefill_threads": args.prefill_threads},
            "workload_sha256": service.workloads.digest(workload),
            "config_file_sha256": service.kv.digest(args.config),
            "cells": cells, "planned": len(cells), **service.workloads.budget(workload)}
    plan["request_cap"] = len(cells) * plan["requests_per_cell"]
    plan["generated_token_cap"] = len(cells) * plan["generated_token_cap_per_cell"]
    if args.command == "plan":
        if args.resume or any(getattr(args, k) is not None for k in ("server", "model", "node", "temp_parent")):
            parser.error("plan needs no runtime artifacts or resume flag")
        if args.output:
            service.kv.json_write(args.output, plan)
        print(format_summary(plan) if args.format == "summary" else json.dumps(plan, indent=2))
        return
    for key in ("server", "model", "node", "temp_parent", "output"):
        if getattr(args, key) is None:
            parser.error("run requires --" + key.replace("_", "-"))
    for key in ("server", "model", "node", "temp_parent"):
        setattr(args, key, getattr(args, key).resolve(strict=True))
    args.output = args.output.resolve()
    service.workloads.bounded(args.max_cells, 1, 6, "max-cells")
    if service.kv.digest(args.model) != service.kv.MODEL_SHA256:
        raise ValueError("unexpected model artifact")
    sources = [Path(__file__), *service.source_paths(),
               service.kv.ROOT / "docs/dynamic-scheduling/service-scenario.md"]
    plan.update(model_sha256=service.kv.MODEL_SHA256, executable_sha256=service.kv.digest(args.server),
        source_sha256={str(p.relative_to(service.kv.ROOT)): service.kv.digest(p) for p in sources},
        scope="configurable supplied workflow, persistent production queue, real owned CPU inference")
    service.execute_plan(args, plan, lambda arguments, cell, expected:
                         service.run_trial(arguments, cell, expected, workload))


if __name__ == "__main__":
    main()
