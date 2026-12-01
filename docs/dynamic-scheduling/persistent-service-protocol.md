# Persistent personal-agent cache experiment

Declared on 2026-12-01, before qualification. Base:
`6e47c6035d953b1e58ab2ec41a50e826e3eb7ead`.

## Question and decision rule

Does the existing, default-off tool/cache priority policy reduce repeated
prefill during a continuously alive service with returning Tasks? A high
potential reuse rate alone is insufficient: native caching may already realize
it. Compare **native cache plus semantic FIFO** against **the same native
cache plus the existing runtime adjustment**, with unchanged default weights,
expiry and starvation settings. Do not disable caching in the baseline.

Report a benefit only for the measured regime. Lower complete-service time
must accompany equal completed work; distinguish fewer computed input tokens
from redistribution of waiting. Always publish each Task's first-response wait,
completion time, request flow times and maximum wait. Four turns cannot prove
starvation freedom or represent a day-long personal workload.

## Fixed workload

- One owned Qwen3-0.6B Q8_0 CPU llama.cpp process stays alive throughout a trial.
  Reuse the pinned artifacts and single-thread, single-slot, 1,024-token
  configuration of the [earlier experiment](kv-offload-and-warmup.md).
- Three equal-priority Tasks arrive together. Each makes four dependent model
  calls, with one generated token per call. Initial contexts contain 256 tokens,
  including a common 64-token personal instruction prefix and a private Task
  suffix. Every next call includes the preceding generated tokens and the
  verified result of a small in-memory aggregation tool.
- Tools do actual deterministic computation and then wait for a declared
  synthetic delay: 20 ms or 2 s. These are controlled latency distributions,
  not measurements of real search/API tools. Tools can overlap another Task's
  inference. A continuation is admitted only after its own tool completes.
- One persistent production `ModelQueue`, one `RunPriority` and live
  `watchTaskPriority` per Task are used. Cache signals are populated only from
  that Task's actual preceding response, preserving observation timestamps.
  Tool-ready timestamps are recorded at actual tool completion. The harness
  supplies the workflow; it does not exercise Pi/Gateway or let the model choose
  tools. No future service times or cache-residency oracle enter the policy.
- No server restart, manual cache clear, KV save/restore or warm-up request
  occurs between turns. A new server starts between arms to avoid carry-over.

## Matrix

| Scenario       | Native RAM cache | Tool delay | Prefix identity                            |
| -------------- | ---------------: | ---------: | ------------------------------------------ |
| resident       |          128 MiB |      20 ms | Append-only conversation                   |
| constrained    |           32 MiB |      20 ms | Append-only conversation                   |
| delayed        |           32 MiB |        2 s | Append-only conversation                   |
| changed-prefix |          128 MiB |      20 ms | A changing header before the stable prefix |

Capacity labels are hypotheses; verify pressure from actual computed/cached
tokens and backend cache logs. The host has ample memory; these are explicit
backend cache budgets. Changed-prefix is a counterexample, not a claim that
Linger currently changes its static prefix at every turn. Context contents
differ between scenarios; require equal token outputs and tool effects between
arms within a scenario, not between different scenarios.

Qualification has one pair per scenario (eight cells), excluded from estimates.
The measured phase has three paired rounds per scenario (24 cells), rotating
arm order and scenario order by round. Each cell has exactly 12 completions;
the two phases together have at most 384 model requests and generated tokens.
Do not retry failed cells, replace bad samples or omit unrun cells. Stop the
phase at its first failure; retain the complete plan and every attempt.

## Measurement

Complete-service makespan runs from simultaneous first admissions through all
three final responses. It includes tools, pauses, queueing, checks and request
handling. Startup and tokenization are excluded equally and recorded separately.
Service throughput is 12 completions / makespan, not an infinite-stream capacity
estimate. Report job completion time separately from per-request flow time;
with one generated token, response duration approximates a first-response
measurement but is not a streaming TTFT measurement.

Record all request start/end/admission times, input length, computed/cached
tokens, prompt-evaluation time, selected priority and generated tokens. Include
initial cold calls in primary totals; also report continuation counters
separately. Report paired ratios, geometric-mean changes, individual pairs and
range; three rounds are exploratory, without a population-level significance
claim. Counts and deterministic output/tool identities must match before a
pair enters the summary. No quality or GPU speedup claim follows from this test.

## Resource and provenance boundaries

No external inference endpoint, GPU, new model download or shared-service
mutation. Run with `nice -n 10`, idle I/O priority and one inference thread.
Private sockets/temp files live on `/home`; tools use memory, not a disk-backed
SQLite workload. This is a new workload, not a retry of the old SQLite timeout.
Do not delete earlier evidence. Preserve raw requests, queue events, resource
samples, source/artifact hashes and failures under ignored `.linger-runtime/`.

Reuse the existing guards: root free >= 1 GiB, work free >= 5 GiB, available
RAM >= 8 GiB and load <= half the logical CPUs. Sample CPU, I/O and memory PSI
before every inference, limit a cell to 180 seconds and a phase to 1,800 seconds,
and verify owned process cleanup. Record the current high host I/O pressure as
a timing confounder. No disk-heavy tools, cache offload or model benchmarking
on other users' services is allowed by this protocol.
