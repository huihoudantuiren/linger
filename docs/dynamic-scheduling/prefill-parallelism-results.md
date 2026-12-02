# Mixed service: bounded CPU prefill parallelism

**With runtime priority and the same 128 MiB native cache, increasing prefill
threads from one to two changed complete-service time by
-37.34% and completed-call throughput by
+59.60%.**
This is a measured CPU resource configuration result. Decode stays on one
thread and production scheduling algorithms and defaults are unchanged.

The [protocol](prefill-parallelism-protocol.md) fixed the workload, controls,
three measured rounds, work-equality requirement and success criterion before
the first inference. The result meets that
declared criterion. It does not establish a resource-free algorithmic gain or
stable full-application acceleration.

## Four conditions at equal native cache

All conditions use the unchanged mixed four-Task scenario, the same pinned
Qwen3-0.6B Q8_0 model and llama.cpp b12774, Flash Attention disabled, one active
request and batch/microbatch 128. Tasks actually generate tokens, append the
results of their dependent tools and return at declared wall-clock times.

| Prefill threads | Policy                   | Median complete time | Calls/s | Maximum Task first response | Model CPU time | Mean CPU cores | Model peak RSS |
| --------------- | ------------------------ | -------------------: | ------: | --------------------------: | -------------: | -------------: | -------------: |
| 1               | Semantic + aging         |             38.496 s |   0.312 |                    11.653 s |        38.36 s |           1.00 |      935.8 MiB |
| 1               | Runtime tool/cache hints |             36.835 s |   0.326 |                    17.906 s |        36.22 s |           0.98 |      935.2 MiB |
| 2               | Semantic + aging         |             19.564 s |   0.613 |                     5.069 s |        37.54 s |           1.92 |      935.5 MiB |
| 2               | Runtime tool/cache hints |             23.063 s |   0.520 |                     5.614 s |        44.56 s |           1.93 |      942.1 MiB |

Each entry is the median of three measured cells. Throughput is twelve
completed calls divided by service time, not a saturation test. Model CPU
time is user plus system CPU time over the service interval, excluding
startup and fixture tokenization. Mean CPU cores are CPU seconds divided by
wall seconds. Node, Python, tools and unrelated processes are outside that CPU
measurement; it is not an energy measurement. HTTP/helper threads still exist.

## One versus two prefill threads

| Fixed policy             | Complete time | Throughput | Maximum first response | Model CPU time | Computed inputs |
| ------------------------ | ------------: | ---------: | ---------------------: | -------------: | --------------: |
| Semantic + aging         |       -49.17% |    +96.75% |                -56.62% |         -2.16% |          -7.14% |
| Runtime tool/cache hints |       -37.34% |    +59.60% |                -68.56% |        +23.18% |         +20.88% |

For runtime scheduling, individual paired complete-time changes range from
-37.51% to -37.14%.
Percentages throughout are geometric means of within-round ratios. They are
not ratios of displayed medians. Three pairs are exploratory, not a confidence
interval or a claim of statistical significance.

The extra concurrent compute capacity is explicit. Native cache capacity and
model weights stay fixed. Faster inference also changes which continuation or
new arrival is ready at each queue release. Resulting cache-hit differences
are part of service behavior; the measurements do not isolate kernel scaling
from queue-order effects. Compare per-request computed inputs and dispatch
times in the [request records](prefill-parallelism/requests.csv).

For runtime priority, per-Task first response is measured from scheduled arrival:

| Task           | One thread first response | Two threads first response | First-response change | Completion change |
| -------------- | ------------------------: | -------------------------: | --------------------: | ----------------: |
| calendar       |                   6.709 s |                    3.149 s |               -53.38% |            -7.83% |
| document-index |                  17.906 s |                    5.614 s |               -68.56% |           -41.67% |
| follow-up      |                   2.613 s |                    1.265 s |               -51.83% |           -15.20% |
| mail-digest    |                   5.128 s |                    2.717 s |               -47.09% |            +8.30% |

## What dynamic priority adds at each thread budget

This separate comparison holds both thread count and cache capacity fixed.
It measures existing runtime tool/cache hints against semantic priority and
aging, not the benefit of adding a CPU thread.

| Prefill threads | Complete time | Throughput | Maximum first response | Mean Task completion |
| --------------- | ------------: | ---------: | ---------------------: | -------------------: |
| 1               |        -4.59% |     +4.81% |                +52.49% |              -32.42% |
| 2               |       +17.63% |    -14.98% |                +10.52% |              +22.35% |

Use [all paired metrics](prefill-parallelism/comparisons.csv) and
[per-Task comparisons](prefill-parallelism/task-comparisons.csv) to assess
regressions. An aggregate speedup does not make cache-biased queue ordering
universally preferable. All three two-thread measured runtime cells
recomputed 2,026 input tokens versus 1,678 under semantic scheduling.
The fastest measured configuration in this workload therefore used semantic
scheduling with two prefill threads. Stable prefix potential does not guarantee a
hit after a different interleaving of returning Tasks.

## Attempts and resource boundaries

All four qualification cells and all twelve measured cells passed. Exact
generated tokens, tool effects and fixture identity match across all sixteen
cells: 192 real model calls,
336 generated tokens and 128
tools. No retry, replacement, shared endpoint or GPU was used. Qualifications
and older experiments are excluded from performance estimates.

During model execution, root free space remained at least
3.195 GiB, work free at least
850.5 GiB and available RAM at least
441.3 GiB. One-minute load ranged from
2.76 to 3.97 on 96 logical
CPUs. The controller waited with models stopped through an external root-disk
disturbance; no timed cell was paused. All owned model/queue processes exited.

These are short-output, supplied Task-class jobs. There is no GPU measurement,
streaming TTFT, reserved interactive chat lane, indefinite traffic or complete
TeamHub/Gateway/Pi journey. Shared-host timing noise remains. The original
automatic-attention output mismatch and earlier cache-budget results are
preserved as separate evidence.

## Evidence and reproduction

- [Measured cells](prefill-parallelism/measured-trials.csv) and [qualification cells](prefill-parallelism/qualification-trials.csv)
- [Requests](prefill-parallelism/requests.csv), [Tasks](prefill-parallelism/tasks.csv), [tools](prefill-parallelism/tools.csv) and [generated work](prefill-parallelism/work.json)
- [Versions, source/raw hashes and resource ranges](prefill-parallelism/manifest.json) and [public checksums](prefill-parallelism/SHA256SUMS)

Follow the [owned CPU instructions](service-scenario.md#run-an-owned-cpu-qualification)
with `scripts/dynamic-scheduling/scenarios/personal-agent-mixed-128m.json`,
`--flash-attn off` and `--prefill-threads 1` or `2`. Qualify both settings and compare actual generated work
before measuring. Use separate evidence directories and
`--phase measured --rounds 3`. `--max-cells 1` and `--resume` permit the exact
cross-thread order in the protocol; the ordinary planner alternates policy
order. A changed thread setting cannot resume or enter an existing comparison.

Run `summarize-persistent-service.py` separately on each phase/thread directory
as documented in the scenario guide, then compare matching round and policy
rows. The public comparison CSV records all three within-round changes.
Raw operational logs and exact source snapshots remain in ignored local
storage; published numeric extracts are not the complete raw archive.

148 Python tests and the selected local fast checks passed, including 506
script tests with four existing conditional skips. Tests cover the thread cap,
unchanged decode/GPU limits, frozen settings and CPU accounting. Historical
24-cell CSVs remain byte-identical under reanalysis and all twelve preceding
cache-budget cells still validate. Broader repository failures documented in
[release checks](../fork/release-checks.md) remain outside this change.
