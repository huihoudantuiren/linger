# Cache-sensitive Task ordering: controlled CPU measurements

Measured on 2026-11-30, using the existing policy at
`c01a20a7e81188066390238b51186130c75bd610`. This is an experiment with Linger's
production queue components, actual Qwen inference and actual SQLite tools.
Task arrivals and continuation boundaries are supplied by the harness. It is
not a complete Linger/TeamHub/Pi user workflow or a GPU result.

**A small, capacity-constrained case showed less total work and time:** across
the two completed measured pairs, enabling runtime priority reduced complete
sequence time by **24.83%** and queued-batch time by **36.49%**. Cold Tasks paid
for the changed order: their mean flow time increased **25.76%**. These are
preliminary observations, not a completed five-round result or a stable
production speedup. A tool timeout stopped the measured matrix after 13 passes,
one failure and 18 unrun cells.

## Results from completed measured pairs

The 64 MiB pressure comparison below has **two paired rounds**. Values are
medians; changes are geometric means of within-round ratios, not ratios of
those medians. The individual total-time reductions were 24.74% and 24.92%.
Ranges and every paired ratio are retained in the [numeric summary](cache-priority/measured-summary.csv).

| Metric                                             | Existing semantic order | Runtime priority | Paired change |
| -------------------------------------------------- | ----------------------: | ---------------: | ------------: |
| Complete sequence, including initial work and tool |                19.232 s |         14.457 s |       -24.83% |
| Four-Task queued batch                             |                13.345 s |          8.474 s |       -36.49% |
| Queued-batch throughput                            |           0.300 Tasks/s |    0.472 Tasks/s |       +57.46% |
| Resumed Task flow time after queue arrival         |                13.345 s |          1.249 s |       -90.64% |
| All four Tasks' mean flow time                     |                 6.958 s |          4.866 s |       -30.05% |
| Cold Tasks' mean flow time                         |                 4.828 s |          6.072 s |       +25.76% |
| Cold Tasks' maximum flow time                      |                 7.229 s |          8.474 s |       +17.23% |

The resumed request computed 306 input tokens with the baseline. Reordering
reused 277 tokens and computed 29. Across the entire sequence, evaluated prompt
tokens fell from 996 to 719 in every completed pressure comparison. The same
requests and generated tokens finished; this was not just a shorter wait for A.
The throughput figure excludes the earlier preparation requests by definition;
it must not be presented as throughput for the entire Linger workflow.

### Controls and ablations

| Comparison                        | Complete-sequence change | Queued-batch change | Cold mean-flow change | Completed pairs |
| --------------------------------- | -----------------------: | ------------------: | --------------------: | --------------: |
| 64 MiB, combined signals          |                  -24.83% |             -36.49% |               +25.76% |               2 |
| 64 MiB, tool signal only          |                  -25.29% |             -36.75% |               +25.07% |               2 |
| 64 MiB, cache history only        |                  -24.39% |             -36.20% |               +26.36% |               2 |
| 128 MiB, combined signals         |                   +3.45% |              +3.98% |               +29.30% |               1 |
| 64 MiB, runtime hints unavailable |                   -0.55% |              +0.26% |                -0.41% |               1 |

Both one-signal ablations selected the same order and saved the same 277 input
tokens. **No incremental benefit from combining the signals is established.**
With 128 MiB, both arms reused all 277 tokens; no total-time gain was observed.
The no-hints control kept the same order and evaluated 996 prompt tokens in
both arms. One pair per control is insufficient to estimate a reliable
regression bound. The second fits-cache candidate completed, but its baseline
timed out; its raw row is retained and does not enter a paired estimate.

### All attempts and the stop condition

| Phase                                 | Planned | Passed | Failed | Not run | Actual model requests |
| ------------------------------------- | ------: | -----: | -----: | ------: | --------------------: |
| Qualification v1: log-framing failure |       8 |      0 |      1 |       7 |                     3 |
| Qualification v2: root-disk guard     |       8 |      4 |      1 |       3 |                    34 |
| Qualification v3                      |       8 |      8 |      0 |       0 |                    56 |
| Measured matrix: SQLite deadline      |      32 |     13 |      1 |      18 |                    93 |

All phases made 186 owned-model requests and generated 345 tokens. The failed
measured cell was the second fits-cache baseline: its `left` SQLite stage
exceeded the unchanged 15-second deadline after two model requests. The process
had created a journal but not completed the table. Host I/O pressure observed
afterward was high (10-second `some` PSI was about 41% on inspection; a later
retained snapshot was 27.84%). This is consistent with storage waiting but
does not establish the specific cause of the timeout. The tool and both owned
server/queue processes exited. No failed cell was retried or replaced, and the
18 unrun cells remain part of the denominator. Qualification results are not
combined with measured samples.

During measured requests, root free space stayed above 3.403 GiB, work storage
above 881.8 GiB and available RAM above 401.8 GiB. Load was 8.5-15.2 on 96 logical
CPUs. Maximum individual owned-server RSS was 895,052 KiB; this excludes the
queue process, tools and filesystem cache and is not a system-memory reduction.

## What the experiment isolates

The [declared protocol](cache-priority-protocol.md) tests an equal-priority
resumed Task behind three unrelated cold Tasks. The resumed Task has a recent
tool result and a previously observed cache hit. Under a 64 MiB native RAM
cache budget, processing the cold Tasks first can evict the reusable history.
Serving the continuation first can finish that work before the eviction.

This is deliberately selected cache-capacity pressure. The host has ample RAM;
64 MiB is an explicit per-backend cache budget, not a claim that the host ran
out of memory. The 128 MiB control holds the same working set. Native caching
is enabled at the same capacity in both arms of each comparison. No manual
cache clear, forced cache disable, KV save/restore or prefetch is used.

The candidate uses the [existing bounded runtime policy](tool-kv-priority.md)
with unchanged defaults. All Tasks have equal semantic metadata and arrive at
the queue together. The baseline disables only runtime adjustment. This is
not a comparison against a cache-aware inference scheduler such as SGLang LPM,
an optimal schedule, or an adaptive production workload.

## Execution and measurement boundary

The harness imports the actual `ModelQueue`, `RunPriority`, `watchTaskPriority`
and policy configuration; it does not duplicate their score or sort functions.
Live watch timers continue running during model requests. It supplies the
continuation metadata directly rather than exercising Gateway safe-yield,
identity validation, or backend request admission through Pi. Those production
boundaries remain covered by the existing unit tests, not this timing result.

Each trial starts a fresh owned CPU server and performs seven greedy completion
requests with at most 13 generated tokens. A's first two requests establish a
reusable context and a real observed cache hit. A 20,000-row SQLite tool commits
and verifies its output; a short unrelated request displaces the active slot.
The measured queue then contains three 136-token cold requests and A's
306-token continuation. The tool's exact result is included in that continuation.
All cells must produce identical per-request token sequences and tool effects.
The model does not choose the tools or generate the dependency graph.

Complete-sequence time includes both initial A requests, the tool, the short
interruption and all four queued requests. Queued-batch time starts at the
four Tasks' common admission point. Its throughput is four completions divided
by that batch duration. Task flow times include queue waiting and model service
from the same point; resumed-Task flow time does not include A's earlier turns.
Cold-Task mean and maximum flow times expose the cost of letting A pass them.
Startup, tokenization, fixture generation and queue-driver loading are recorded
or performed separately and excluded equally. This is not cold-start latency.

The machine has two Intel Xeon Gold 5220R CPUs (48 physical / 96 logical CPUs),
approximately 503 GiB RAM, and Ubuntu 24.04.2. The owned server uses one inference
thread, one batch thread, one slot and a 1,024-token context. The engine is the
same pinned llama.cpp b12774 CPU binary, and the model is Qwen3-0.6B Q8_0, as in
the [KV experiment](kv-offload-and-warmup.md). Their hashes and original licenses
remain recorded; neither binary nor weights are part of this fork's source.

## Interpretation and limits

The useful condition is a reusable continuation that loses its cache if it
waits behind cold work. Prioritization can then remove actual prefill work,
beyond redistributing waiting time. Where native caching already retains that
history, reordering can still shorten the continuation's wait while delaying
other Tasks, without reducing total work. Historical cache hits do not prove
current residency, so this condition cannot be detected reliably from the
current policy's history hint alone.

The pressure-only tool-only and cache-only ablations distinguish the value of
the signals from their combination. If both choose the same order and preserve
the same tokens, their similar benefit is not evidence that the combined score
is superior. These default weights have not been optimized.

The historical shared-model qualification reported 93.2% cached prompt tokens
among responses with usage. This constructed eviction case does not show that
the shared deployment frequently has the same problem. Long outputs, unequal
semantic priorities, stale observations, sustained arrivals, starvation and
multi-slot inference may change the result. In particular, a finite batch is
not a starvation or tail-latency test. Production deployment remains experimental.

No shared-model request, GPU benchmark, shared slot mutation or service restart
is part of this experiment. Root-disk, work-disk, memory and load guards run
before every owned inference request, in addition to trial-start checks. Runs
use low CPU/I/O priority, private Unix sockets and temporary files on `/home`.
The [qualification amendment](cache-priority-amendment.md) retains the initial
log-framing failure and the subsequent root-disk resource stop. Neither enters
the measured estimates, and neither was hidden by lowering a guard.

## Reproduction

Install this checkout's pinned Node dependencies and the existing CPU artifacts
described in the [KV reproduction instructions](kv-offload-and-warmup.md#evidence-and-reproduction).
Use Python with SQLite and an owned temporary parent on a filesystem with space.
The harness has no option to connect to an external model service.

```bash
pnpm install --frozen-lockfile --prefer-offline
pnpm vitest run --maxWorkers=2 scripts/cache-priority-queue.test.ts
python3 -m unittest discover -s scripts/dynamic-scheduling -p 'test_*.py'

# Replace paths with the owned, hash-verified artifacts and a short private directory.
mkdir -p .linger-runtime
mkdir -m 700 /owned/cp-tmp
export TMPDIR=/owned/cp-tmp
nice -n 10 ionice -c 3 python3 scripts/dynamic-scheduling/cache-priority-benchmark.py \
  --server /owned/llama-server --model /owned/Qwen3-0.6B-Q8_0.gguf \
  --node /owned/node --temp-parent /owned/cp-tmp \
  --phase qualification --output .linger-runtime/cache-qualification

# Run only after qualification and resource checks pass; keep a new output directory.
nice -n 10 ionice -c 3 python3 scripts/dynamic-scheduling/cache-priority-benchmark.py \
  --server /owned/llama-server --model /owned/Qwen3-0.6B-Q8_0.gguf \
  --node /owned/node --temp-parent /owned/cp-tmp \
  --phase measured --output .linger-runtime/cache-measured

python3 scripts/dynamic-scheduling/summarize-cache-priority.py \
  .linger-runtime/cache-measured .linger-runtime/cache-analysis
```

Failed phases require `--allow-incomplete` for analysis; missing cells remain
explicitly marked. Raw logs, requests and exact tool effects remain ignored and
retained. Public numeric extracts and hashes are not independent access to the
complete raw archive.

The [trial table](cache-priority/measured-trials.csv),
[count/source manifest](cache-priority/measured-manifest.json) and
[provenance](cache-priority/provenance.json) bind those boundaries to retained
evidence. Verify the published extracts without running inference:

```bash
(cd docs/dynamic-scheduling/cache-priority && sha256sum -c SHA256SUMS)
```

Local verification: the affected repository/docs/script fast checks passed
with `make check BASE=c01a20a7e81188066390238b51186130c75bd610 CHECK_JOBS=1`.
The script suites passed 499 tests and retained four existing conditional skips;
the scheduling benchmark/analyzer Python suites passed 126 tests. CSV rows
were also compared before and after line-ending normalization. These checks
validate the harness and exports; they do not make the incomplete measured
matrix complete or replace a full Linger workflow benchmark.
