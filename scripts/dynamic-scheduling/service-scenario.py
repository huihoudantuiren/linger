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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("plan", "run"))
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--phase", choices=("qualification", "measured"), default="qualification")
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--max-cells", type=int, default=6)
    parser.add_argument("--flash-attn", choices=("auto", "off"), default="auto",
                        help="same owned CPU attention setting in both arms; recorded in the plan")
    parser.add_argument("--prefill-threads", type=int, choices=(1, 2), default=1,
                        help="owned CPU prompt-processing threads; decoding remains single-threaded")
    for name in ("server", "model", "node", "temp-parent"):
        parser.add_argument("--" + name, type=Path)
    args = parser.parse_args()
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
        print(json.dumps(plan, indent=2))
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
