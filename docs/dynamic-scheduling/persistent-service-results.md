# Returning personal-agent Tasks: persistent-service CPU measurements

Measured on 2026-12-01 from base
`6e47c6035d953b1e58ab2ec41a50e826e3eb7ead`. The production scheduling policy is
unchanged. This experiment keeps one real CPU model and one production queue
alive across dependent calls; it supplies the workflow and tool arrivals.
It is not a full Linger/TeamHub/Pi workflow or a GPU benchmark.

**The benefit is capacity dependent.** With a 32 MiB native RAM cache and 20 ms tools, complete-service time changed **-22.45%** and computed inputs **-25.03%**. At the same capacity with 2 s tools, time changed **-18.42%**. With a 128 MiB cache the same append-only workload saved no computed tokens. Changing the prefix made the runtime arm slower (**+10.06%**). Continuation preference delayed the last Task's first response in every regime. These are three paired rounds per scenario, not a stable overall or production improvement.

## Measured results

| Scenario                 | Pairs | Baseline time | Runtime time |   Paired time change (range) | Throughput change |
| ------------------------ | ----: | ------------: | -----------: | ---------------------------: | ----------------: |
| 128 MiB, stable prefix   |     3 |      18.363 s |     17.932 s |    -1.12% (-2.35% to -0.22%) |            +1.14% |
| 32 MiB, stable prefix    |     3 |      46.759 s |     36.194 s | -22.45% (-22.60% to -22.34%) |           +28.94% |
| 32 MiB, 2 s tool wait    |     3 |      47.060 s |     38.489 s | -18.42% (-18.61% to -18.21%) |           +22.59% |
| 128 MiB, changing prefix |     3 |      55.651 s |     60.771 s |  +10.06% (+8.90% to +12.11%) |            -9.14% |

Values before and after are medians. Percentage changes are geometric means
of **within-round ratios**, not ratios of medians. Throughput is exactly twelve
completions divided by each trial's complete-service time; it is not an
independent saturation test. Qualification observations are excluded.
The [paired summary](persistent-service/measured-summary.csv) contains every
ratio and range; three repeats do not establish population-level significance.

| Scenario                 | Maximum first response: baseline |  Runtime | Paired change | Mean Task completion change | Maximum queue wait change |
| ------------------------ | -------------------------------: | -------: | ------------: | --------------------------: | ------------------------: |
| 128 MiB, stable prefix   |                         11.094 s | 15.557 s |       +41.09% |                     -19.90% |                   +58.87% |
| 32 MiB, stable prefix    |                         11.015 s | 33.803 s |      +205.74% |                     -26.40% |                  +132.84% |
| 32 MiB, 2 s tool wait    |                         11.124 s | 24.286 s |      +117.44% |                     -19.19% |                  +146.62% |
| 128 MiB, changing prefix |                         11.406 s | 43.482 s |      +281.24% |                     -11.45% |                  +157.41% |

Average finite-Task completion improves even in the already-resident control
(-19.90%), where no computed input tokens are saved. Finishing some four-turn
jobs earlier can reduce their average completion time while other jobs wait
longer for a first response. This is an observable scheduling tradeoff; it does
not establish an advantage for indefinite sessions or interactive arrivals.

The [per-Task table](persistent-service/measured-tasks.csv) retains each Task's
first response and final completion. [Per-request measurements](persistent-service/measured-requests.csv)
include admission, dispatch, completion, priority, queue wait, flow time and
computed/cached inputs. These are response measurements for one-token outputs,
not streaming TTFT or p99 estimates. No starvation-freedom claim follows from
three finite Tasks.

## Why the regimes differ

| Scenario                 | Computed inputs: baseline | Runtime | Continuation cache fraction: baseline | Runtime |
| ------------------------ | ------------------------: | ------: | ------------------------------------: | ------: |
| 128 MiB, stable prefix   |                       865 |     865 |                                91.83% |  91.83% |
| 32 MiB, stable prefix    |                      2601 |    1950 |                                28.79% |  52.43% |
| 32 MiB, 2 s tool wait    |                      2601 |    1950 |                                28.79% |  52.43% |
| 128 MiB, changing prefix |                      3020 |    3284 |                                14.84% |   7.74% |

The 32 MiB case is an explicit backend RAM state budget on a host with abundant
memory. Logs show both eviction of older 28.004 MiB states and rejection of
later 33.473/36.208 MiB states because an individual snapshot exceeds the limit.
Thus this condition includes **cache admission limits as histories grow**, not
only several otherwise-fitting contexts competing for space. Continuing on
the active slot can reuse state even when a RAM snapshot cannot be retained.
The result does not predict a GPU engine's block-level eviction behavior.

Changed-prefix prepends a different version header before the stable personal
instructions on each turn. This deliberately breaks prefix identity. It is a
counterexample, not a claim that upstream Linger changes its static prefix each
turn. A historical cache hit cannot prove that the next prompt matches or that
its state remains resident. This policy has no backend residency feed.

The longer-tool control changes only the declared delay from 20 ms to 2 s at
the same 32 MiB capacity. Tools actually compute a small deterministic aggregate
and then sleep. This tests a controlled return interval, not real external API
latency. There are no tool/cache single-signal ablations in this matrix; it
cannot establish that their combination is superior to either hint alone.

## Workload and measurement boundary

The [protocol](persistent-service-protocol.md) and
[resource amendment](persistent-service-amendment.md) were recorded before
the corresponding phases. The protocol's shorthand “semantic FIFO” means the
actual production semantic-priority and aging policy with runtime adjustment
disabled. FIFO applies only to tied scores; live aging can change order.

Three equal-priority Tasks arrive together. Each makes four dependent calls
starting with a 256-token context: a shared 64-token instruction prefix and a
192-token private suffix. Subsequent inputs append the actual generated token
and verified tool result. All twelve completions generate one token each, so
this is deliberately prefill dominated. A continuation enters the queue only
after its own tool completes, while another Task can use the model.

Both arms enable the same native cache at the same capacity. The candidate
enables the existing default-off runtime tool/cache adjustment with unchanged
weights, expiry and starvation settings. There is no manual cache clear,
warm-up, save/restore, offload or prefetch. A server stays alive within a cell;
fresh processes separate cells to avoid carry-over. This is not a comparison
against an engine-level cache-aware scheduler or an optimal schedule.

The driver imports `ModelQueue`, `RunPriority`, `watchTaskPriority` and policy
configuration. Watches stay live. It supplies observed previous-response
cache counters and actual tool-ready timestamps without a future-cost oracle.
It releases the model lease after each completion. Full production Run/Task
lease lifetimes, Gateway identity validation, safe yield, Pi tools, TeamHub
callbacks and user-visible delivery are outside this timing boundary.
All entries use the Task class; reserved chat, approval and system lanes are
not exercised. The first-response results concern these Tasks, not measured
latency for Linger's reserved interactive chat lane.

Complete-service time starts at simultaneous initial admissions and ends after
all final responses. It includes initial cold work, actual tools and waits,
queueing, guards and request handling. Model/queue startup and tokenization are
excluded equally; startup is recorded separately. Per-Task completion time
runs from the initial common admission through that Task's final response.
This finite three-job service is not an hours-long session or steady-state
arrival process. Longer generated replies, interactive arrivals, cancellations,
multiple model slots and different cache engines need separate experiments.

## Attempts, provenance and resources

| Phase            | Planned | Passed | Failed | Not run | Model requests |
| ---------------- | ------: | -----: | -----: | ------: | -------------: |
| qualification-v1 |       8 |      5 |      1 |       2 |             64 |
| qualification-v2 |       8 |      8 |      0 |       0 |             96 |
| measured         |      24 |     24 |      0 |       0 |            288 |

Across both qualifications and measurement: **448 model calls and 448 generated tokens**, below the amended 480-call ceiling. The [trial table](persistent-service/measured-trials.csv) and all phase manifests retain the complete denominator.

Qualification one stopped with root free space at 0.632 GiB during the delayed
runtime cell. With our model processes stopped, read-only observations captured
a separate service's recurring root-disk exhaustion and recovery. The original
failed attempt and its exact source are retained; it was not replaced. A second
qualification used the same workload and added immutable between-cell
checkpoint/resume support before measured inference.

The measured launch controller admitted new cells only with at least 3 GiB
root free space and within 390 seconds of an observed external disk-recovery
event. Waiting occurred **between cells**, outside the declared per-trial time
boundary. It never paused a cell, reset hint ages or retried failed work. The
per-request root/work/RAM/load guards remained unchanged. Host-specific launch
logs are retained and hashed; resource admission is not a production policy.

During measured requests, root free space stayed at or above 3.992 GiB, work storage above 856.2 GiB and available RAM above 439.7 GiB. One-minute load ranged from 6.6 to 16.4 on 96 logical CPUs. Peak individual model-server RSS was 949,252 KiB; this excludes other processes and filesystem cache. Host I/O `some avg10` PSI ranged from 31.84% to 55.98%. The shared host's I/O pressure and recurring disk disturbance remain timing limitations even with between-cell admission.

The host has two Intel Xeon Gold 5220R CPUs, 96 logical CPUs and about 503 GiB
RAM. The owned backend is pinned llama.cpp b12774 (171527522), Qwen3-0.6B Q8_0,
one inference thread, one batch thread, one slot and a 1,024-token context.
Runs use `nice -n 10`, idle I/O priority and private sockets/temp files on
`/home`. No shared-model request, GPU inference, service mutation or new model
download was used. Model weights and the engine are not distributed here;
their licenses and hashes are in [provenance](persistent-service/provenance.json).

The analyzer reconciles all twelve raw completions with queue dispatches,
cache counters, timing partitions, nine actual tool results and deterministic
generated tokens. Generated work and fixture identities must agree between
arms and rounds within a scenario. Public extracts preserve numeric values,
generated token IDs, tool hashes and raw/source hashes; private operational
logs are not published. These extracts are not independent access to the full
raw archive. Exact measured source is archived and checked against the pre-run
hashes. After measurement, one fixture call was made type-safe by explicitly
supplying neutral signals on an admission without observations; both forms
produce no runtime adjustment for the measured initial Tasks. No production
source changed. The small [restoration patch](persistent-service/measured-source.patch)
recovers the exact measured driver bytes in a disposable checkout of publication
commit `c14e61ba27778b6070e0c6878cafc43bca49d0c8`; provenance records both driver
hashes. Use that commit for byte-identical historical reproduction. Newer
configurable harness versions can read these records, but their source hashes
differ; the published measurements and raw evidence remain unchanged.

## Reproduction

Install this checkout's Node dependencies and obtain the pinned CPU artifacts
in the [KV reproduction instructions](kv-offload-and-warmup.md#evidence-and-reproduction).
Use an owned, short temporary directory; the Unix socket path must fit within
100 bytes. Replace the example paths with your own paths.

```bash
pnpm install --frozen-lockfile --prefer-offline
pnpm vitest run --no-file-parallelism scripts/persistent-service-queue.test.ts
python3 -m unittest discover -s scripts/dynamic-scheduling -p 'test_*.py'

mkdir -p .linger-runtime
mkdir -m 700 /owned/ps-tmp
export TMPDIR=/owned/ps-tmp
nice -n 10 ionice -c 3 python3 scripts/dynamic-scheduling/persistent-service-benchmark.py \
  --server /owned/llama-server --model /owned/Qwen3-0.6B-Q8_0.gguf \
  --node /owned/node --temp-parent /owned/ps-tmp \
  --phase qualification --output .linger-runtime/persistent-qualification

# Only after qualification and resource checks pass, use a fresh output directory.
nice -n 10 ionice -c 3 python3 scripts/dynamic-scheduling/persistent-service-benchmark.py \
  --server /owned/llama-server --model /owned/Qwen3-0.6B-Q8_0.gguf \
  --node /owned/node --temp-parent /owned/ps-tmp \
  --phase measured --output .linger-runtime/persistent-measured

python3 scripts/dynamic-scheduling/summarize-persistent-service.py \
  .linger-runtime/persistent-measured .linger-runtime/persistent-analysis
(cd docs/dynamic-scheduling/persistent-service && sha256sum -c SHA256SUMS)
```

The harness cannot connect to an external inference endpoint. For bounded
between-cell admission use `--max-cells 1`, followed by `--resume --max-cells 1`
with the same arguments after resources qualify. Resume requires the same
source, executable, model and plan; it preserves completed and resource-failed
cells. Incomplete records and non-resource failures block resume. Analyze an
incomplete phase only with `--allow-incomplete`; all failed and unrun cells
stay in the denominator. Never overwrite an evidence directory.

## Consequences for the next experiment

The [literature review](persistent-service-research.md) distinguishes prefix
identity, working-set retention and admission order. These results support
measuring residual cache misses before changing a personal-agent scheduler.
When native caching already serves returning Tasks, there is little repeated
prefill left for this ordering rule to remove.

A next policy experiment should constrain interactive first-response waiting
and use observed misses/retention costs before preferring continuations. It
should compare a stronger engine-native cache policy, sustain new arrivals,
and include realistic output lengths. Increasing priority weights or offloading
every context is not justified by this matrix. These are proposed follow-ups;
no backend integration or new production scheduler was implemented here.

## Local verification

`make check BASE=6e47c6035d953b1e58ab2ec41a50e826e3eb7ead CHECK_JOBS=1`
passed the selected repository, documentation and script gates. The script
suites passed 503 tests with four existing conditional skips. The Python
benchmark/analyzer suites passed 136 tests; the two focused queue suites passed
nine tests, also included in the script count. No GPU benchmark is part of CI.

The first gate run failed an installer cache-ancestry safety test because the
chosen temporary directory was below group-writable workspace ancestors.
Moving test temporary files to an owned private home directory made the
focused test and complete gate pass. No ancestor permissions, installer code,
assertions or safety checks were changed; the initial failure log is retained.

An additional strict import-graph typecheck still reports an error at
`apps/node-services/src/agent/executor/local-backend.ts:153`: a typed JSON
callback is incompatible with `unknown`. The unchanged pre-existing queue
fixture produces the identical diagnostic under the same compiler options.
The new fixture's optional-signal call error was fixed after measurement as
documented above. This record does not claim that every broader repository
check or full application suite passes.

Public rows were checked against raw evidence, all paired summaries recomputed,
and formatting verified to preserve numeric values. The measured-source
restoration patch reproduces every recorded source hash. Original upstream
README bytes, production sources, LICENSE and NOTICE are unchanged. A scan of
changed publication files found no credential patterns or files over one MiB;
model weights and operational logs remain excluded.
