# Bounded prefill parallelism in the mixed service

Protocol declared on 2026-12-02, before any new inference. The base is
`560cde02e8d494d7108fa89dc32bc042c410f02a`. This is an owned CPU experiment;
production algorithms, policy weights and production defaults stay unchanged.

## Evidence and selected change

The prior [128 MiB measurements](service-cache-tuning-results.md) spend
94.86% to 96.50% of complete-service time in backend-reported prompt processing.
Queue ordering already trades the delayed document Task against the urgent
follow-up. Removing all non-prefill time cannot remove this compute cost.

[Prefix reuse with latency constraints](https://arxiv.org/abs/2502.04677v4)
motivates reporting latency alongside reuse; it does not provide a result for
this fork. The pinned [llama.cpp documentation](https://github.com/ggml-org/llama.cpp/blob/b12774/tools/server/README.md)
separates generation threads from prompt/batch threads. We test that existing
backend control, not a new cache scheduler or an implementation of k-LPM.

Change prompt-processing threads from **one to two** while keeping decode
threads at one, one active request and native RAM cache at 128 MiB. The server
may use one additional CPU compute thread during prefill. A wall-time gain
must be reported with CPU seconds, mean CPU core usage and peak model RSS;
extra parallel capacity is not a free algorithmic improvement.

## Fixed workload and matrix

Use [personal-agent-mixed-128m.json](../../scripts/dynamic-scheduling/scenarios/personal-agent-mixed-128m.json)
unchanged: four staggered Tasks, twelve dependent calls, eight real in-memory
tools with declared waits, stable and rotating prefixes, and at most 21
generated tokens per cell. Use the same pinned Qwen3-0.6B Q8_0 artifact and
llama.cpp b12774 executable as the preceding experiment.

At each thread budget compare existing semantic priority plus aging with
existing runtime tool/cache adjustments. All four conditions use native
caching, `--flash-attn off`, batch and microbatch 128, context 1,024, unchanged
arrivals, priorities, tool waits and generated-output caps. Arrival times
remain wall-clock times; a faster backend can legitimately change dispatch
order and subsequent cache hits. Report that interaction rather than calling
every difference pure kernel scaling.

1. Qualify one baseline/runtime pair at each thread budget, one thread first:
   four cells and at most 48 calls / 84 generated tokens.
2. Require matching actual generated tokens, tool effects and initial fixture
   identity across every condition. Stop on any failed cell or work mismatch.
3. Measure three paired rounds at each thread budget: twelve cells and at
   most 144 calls / 252 generated tokens. Thread order is 2/1, 1/2, 2/1;
   policy order alternates with the existing planner in each thread group.
4. Keep all failed and unrun cells. No retry, replacement, workload selection,
   parameter search, pooling of qualifications or pooling of older results.

The total cap is **192 real model calls and 336 generated tokens**. Three
pairs give an exploratory range, not statistical significance. The primary
comparison holds runtime scheduling fixed and changes only the prefill thread
budget. Report the same comparison for semantic scheduling and each policy
comparison at equal threads. A useful primary outcome requires at least 10%
lower paired geometric-mean makespan without an increase in paired geometric-
mean maximum Task first-response time. Report each Task even if that aggregate
criterion passes; it cannot establish that every Task improves.

## Metrics, limits and retention

Measure complete-service time, completed calls per second, per-Task first
response and completion, maximum queue wait, computed and cached input tokens,
model peak RSS and process CPU cost. Include cold calls, scheduled idle periods,
tool waits and dispatch overhead in makespan. Exclude startup and fixture
tokenization equally. Read model-process CPU counters immediately around this
same boundary; user plus system ticks cover all its threads, excluding Python,
Node, tools and unrelated work. Publish the counter difference and clock rate.

Use the existing exact-output guard. Changing thread count is not assumed to
preserve floating-point results. No rewritten prompts, replayed generated
outputs, shared endpoint, GPU, model download or changes to other services.

Admission requires root free at least 3 GiB, work free at least 5 GiB,
available RAM at least 8 GiB and load no more than half the logical CPUs.
Respect the existing observed external root-disk recovery window; waiting
occurs only between cells with model and queue stopped. Keep the existing
per-request stop guards and 180-second cell limit. Limit the whole controller
to 2,400 seconds. Run at nice 10 and idle I/O priority. CPU concurrency is
bounded to one owned model, with at most two prefill compute threads.

Freeze source, protocol, scenario, model, executable and ordered matrix hashes
before launch. Retain raw logs and exact source snapshots in ignored local
storage; publish synthetic numeric evidence, every denominator and checksums.
Earlier experiments and their failures remain unchanged. This small, finite
CPU workload does not establish production readiness, indefinite-service
fairness, long-decoding behavior, GPU performance or full-application speedup.
