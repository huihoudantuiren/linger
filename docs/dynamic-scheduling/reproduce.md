# Reproduce scheduling checks

Start with CPU checks. No model, GPU, database or running Agent is needed for
the first two sections. Install the versions in [the fork overview](../fork/overview.md).
Keep generated files in `.linger-runtime/`; do not overwrite published evidence.

## CPU tests and deterministic simulation

From the repository root:

```bash
pnpm install --frozen-lockfile --prefer-offline
mkdir -p .linger-runtime
python3 -m unittest discover -s scripts/dynamic-scheduling -p 'test_*.py'
pnpm --filter @linger/node-services exec vitest run tests/agent/dynamic-scheduling tests/agent/runner-gateway/dynamic-task-preemption.test.ts
pnpm --filter @linger/node-services typecheck
pnpm --filter @linger/node-services lint
(cd apps/teamhub && go test ./internal/taskscheduling)
pnpm --filter @linger/node-services exec tsx scripts/dynamic-scheduling-benchmark.ts ../../.linger-runtime/scheduling-demo
```

The simulation uses the production ModelQueue with synthetic work. It covers ten
scenarios, nine policies/ablations and three deterministic repeats (270 rows).
There are no independent random samples. The output contains task traces,
policy settings, completion/waiting metrics and starvation observations. It does
not measure LLM token generation, GPU utilization, KV memory or live recovery.

For a separate four-policy sensitivity screen using production scoring horizons
and runtime-visible cost inputs, see [offline headroom](offline-headroom.md).
It also documents the read-only diagnostic for an existing qualified pilot.
Neither is a new measured speedup or a causal replay of the native workflow.

[Tool-wait overlap](tool-wait-overlap.md) adds a separate asynchronous CPU
protocol experiment with fixed mock model replies, real private file effects,
and a serial request gate. It compares one, two and three admitted workflows
and includes cancellation/cleanup tests. It never contacts a shared model.

[KV persistence and static warm-up](kv-offload-and-warmup.md) adds an opt-in
real-model CPU experiment with pinned Qwen3-0.6B and llama.cpp artifacts. It
compares native RAM caching, forced recomputation, manual save/restore,
tool-time prefetch and static warm-up, including warm-up cost. Its owned Unix
socket cannot target a shared server. The report also documents a read-only
cache-counter audit of an existing qualified trace. Neither is a GPU offload
or full-workflow speedup claim; model execution is outside default CI.

[Persistent-service measurements](persistent-service-results.md#reproduction)
keep the same owned CPU model and production queue alive across three Tasks'
dependent calls. Native caching remains enabled in both arms; the controls vary
cache capacity, tool delay and prefix identity. This is an opt-in supplied
workflow, not the full TeamHub/Pi path. The report includes every qualification
and measured attempt, first-response waiting and complete-service time.

The [configurable service scenario](service-scenario.md) combines these variables
in one JSON workload with staggered arrivals and heterogeneous Tasks. Its
`service-scenario.py plan --config <file>` entrypoint validates the entire
workload without a model. Live execution uses the same owned CPU backend and
versioned evidence; old fixed-scenario data remains separately reproducible.

The [cache-budget follow-up](service-cache-tuning-results.md#reproduction-and-checks)
compares 64 and 128 MiB native cache with both existing policies, using
`--flash-attn off` consistently. Its four qualification cells and eight measured
cells passed generated-work equality. Cache-memory cost and first-response
tradeoffs are reported separately from throughput.

The [prefill comparison](prefill-parallelism-results.md#evidence-and-reproduction)
keeps the 128 MiB workload fixed and compares `--prefill-threads 1` with `2`,
using `--flash-attn off` in every condition. Decoding remains single-threaded.
Each thread budget has a qualification pair followed by three measured pairs,
with separately recorded model CPU time and matching generated work. Extra
CPU capacity and existing priority-policy effects are reported separately.

## Recheck the published numbers

```bash
python3 scripts/dynamic-scheduling/check-published-data.py
```

This checks public file hashes, the 45-attempt denominator, the 34 accepted
trials, all per-pair changes and the paired mean/SD readout. It does not validate
private native transcripts. [Provenance](published-data/provenance.json) states
which original bytes were retained and which attempt columns were excluded.
Empty token fields mean unavailable, not zero. Read the
[metric definitions and caveats](real-benchmark.md) before comparing values.

## Optional real-workflow experiments

These are advanced, explicit opt-in experiments, outside CI. The current driver
retains the original research deployment's loopback port and directory layout;
it is not a one-command portable live benchmark. Private runtime configurations
and model weights are not distributed. Portability work is on the roadmap.

1. Use an isolated checkout and a database/Computer/model service you own or are
   expressly authorized to use. Review the upstream runtime trust model in
   [SECURITY.md](../../SECURITY.md). Obtain an appropriate license before offering
   Linger as a hosted service to others.
2. Set up PostgreSQL 17 with pgvector, TeamHub, the Agent/Document service, Web and
   a genuinely enrolled Computer. Use the native installer/runtime and public
   enrollment flow. Do not seed fake readiness, Session identities or output files.
   `phase2-stack.py` and `phase2-computer.py` preserve the original provisioning
   recipes; inspect `--help` and their fixed ports before use. The migration 898
   repair and its history-gate conflict are recorded in [release checks](../fork/release-checks.md).
3. Configure your actual model ID, inference settings and an owned serial
   measurement proxy. `measure-local-llm.py --help` describes its request budget.
   Never point it at an unapproved shared endpoint. Keep account, environment,
   state and proxy files mode 0600/0700 under `.linger-runtime/`.
4. Declare the source commit, workload, policies, all attempted cells, model and
   token limits, temperature, capacity, cache conditions and CPU/GPU observations
   before the first call. Begin with one bounded qualification, not a full matrix.
   Monitor available memory, GPU temperature and competing endpoint load; set an
   explicit stop policy. Stop only owned work. Preserve every interrupted attempt.
5. Use the existing native driver and collector. Task status alone is insufficient:
   check actual Operations, cleanup acknowledgement, same-Session continuation,
   committed files and visible result delivery. Never repair a failed workload or
   retry it under the same sample identity.
6. Separate workload proof from the stricter protocol/content/delivery audit.
   Never combine different source or protocol versions in one performance estimate.
   Publish redacted numeric outcomes and failure counts; inspect any proposed
   raw trace export for secrets and private content first.

These commands only create offline plans:

```bash
python3 scripts/dynamic-scheduling/real-benchmark.py plan --output .linger-runtime/v2-plan
python3 scripts/dynamic-scheduling/research-protocol.py plan --output .linger-runtime/research-plan
```

For live runs, inspect `real-benchmark.py run --help`,
`research-protocol.py pilot --help` and `research-audit.py --help` and supply your
own `--account`, `--runtime-config`, `--computer-state`, `--logs`, `--requests` and
new `--output` paths. The v3 pilot requires at least 120 requests of remaining
headroom in its unchanged proxy epoch. This is not permission to use someone
else's resources. The historical deployment's private files are not portable
inputs and are intentionally absent from this fork.

## Optional real Pi protocol checks with CPU backends

The [native request-admission proof](pi-request-admission.md#reproduce-without-a-model-or-gpu)
uses the installed Pi, existing Native Runtime, private child processes and
owned loopback fake backends. It needs no GPU or shared model. Its optional
`pi_integration` build tag is separate from ordinary Go unit tests; the
document distinguishes the focused host-process run from the full Computer
gate and its PID-namespace requirements. These cases verify protocol behavior,
not performance or the complete TeamHub workflow.

The subsequent [tool-granularity experiment](tool-granularity-results.md#evidence-and-reproduction)
uses actual bounded SQLite tools and scripted model responses to compare native
batching with workflow overlap. It has an additional `pi_tool_benchmark` tag,
requires a fresh result directory and preserves every failed or unrun cell.
It remains opt-in CPU work, outside the default CI; it does not measure a real
model or change the production scheduler.

## Evidence required in a performance PR

Include exact before/after commits and configuration; native versus simulated
scope; hardware/model/runtime versions; attempted, failed and accepted counts;
paired samples and uncertainty; urgent and ordinary latency; deadlines and
starvation/fairness observations; throughput; complete workflow calls; token
coverage; preemptions/resumes; content and delivery checks; and resource-stop
conditions. A scheduler weight change without a controlled comparison is a
hypothesis. Faster urgent completion with slower ordinary work must be reported
as a tradeoff, not an overall speedup.
