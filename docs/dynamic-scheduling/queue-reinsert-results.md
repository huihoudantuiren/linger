# Queue reprioritization: rejected candidates and repeatability limits

**No new runtime optimization was accepted.** The production ModelQueue remains
byte-for-byte identical to `b7881408655847bf662e4808cba7e634ab53384a`.
Two incremental-reordering candidates improved some small-queue conditions but
failed the declared CPU and large-queue criteria. A proposed 32-entry cutoff
was not performance-tested or adopted after same-source controls failed their
repeatability bounds. There is no new inference or application-speedup claim.

The delivered changes are four deterministic queue regression cases, explicit
same-source controls and timing presets in the benchmark, resource values in
future admission failures, and a standard-library result reader that validates
the complete declared matrix before computing paired statistics.

## What was tried

Both candidates identify a newly enqueued or reprioritized waiter, validate the
remaining live order, then reinsert that waiter. Shared priorities, reentrant
notifications or NaN that prevent proving order fall back to the original sort
without first changing the array. v1 uses two splices; v2 moves entries in place.
Neither candidate changes priority classes or concurrency policy.

Each candidate ran in two independent Node processes: two excluded warm-up
rounds and seven measured alternating pairs per condition in each process.
The primary criterion required at least 10% lower wall time **and** process CPU
for both 32- and 128-waiter churn, with regression guards across every condition.
The [working protocol](queue-reinsert-protocol.md) records scope changes,
measurement amendments and an execution-order deviation. This was an
exploratory investigation, not an externally preregistered confirmatory study.

## Every candidate condition

Values below are percent changes, pooled over all **14 within-round ratios** per
condition using their geometric mean. Negative means less time. They are not
ratios of medians. Individual runs, medians and pair ranges are retained in
[v1 summary](queue-reinsert/v1-summary.json) and
[v2 summary](queue-reinsert/v2-summary.json). No complete-run sample was removed.

| Operation      | Waiters | v1 wall |  v1 CPU | v2 wall |  v2 CPU |
| -------------- | ------: | ------: | ------: | ------: | ------: |
| burst          |       1 |  +4.38% |  +0.85% |  -6.67% | -10.41% |
| burst          |       8 |  +2.15% | +13.08% |  +0.14% |  +3.37% |
| burst          |      32 |  -0.30% |  +4.69% |  -2.24% |  +7.96% |
| burst          |     128 | -13.40% |  -7.79% | -11.31% |  -6.96% |
| refresh        |       1 |  +1.60% |  +4.89% |  -0.37% |  -3.18% |
| refresh        |       8 |  -3.98% | -16.50% |  +0.87% |  -8.34% |
| refresh        |      32 |  -4.30% |  -1.48% |  -8.30% |  -4.43% |
| refresh        |     128 |  +2.10% |  +2.66% |  +2.11% | +21.11% |
| priority-churn |       1 |  -1.90% | +19.75% |  +4.94% |  +5.61% |
| priority-churn |       8 | -15.91% | -16.58% | -15.75% | -21.88% |
| priority-churn |      32 | -22.97% | -22.45% | -25.60% | -12.79% |
| priority-churn |     128 |  +0.03% | +30.08% |  +7.54% | +31.75% |

v1 failed particularly at 128-waiter churn: +0.03% wall time and +30.08% CPU.
v2 also failed there: +7.54% wall time and +31.75% CPU, plus a +21.11% CPU
regression in the 128-waiter refresh control. Their 32-waiter improvements do
not qualify either implementation for adoption. The experiment does not
establish why process CPU regressed; counters include Node helper threads.

## Same-source controls

A shorter control stopped on resource admission; its incomplete file is
retained and excluded from complete estimates. The guard did not record the
failing resource values, so the exact cause is not established. The steady
control was launched before that exit status was inspected, contrary to the
intended stop-and-investigate sequence. It completed its own resource checks;
this execution-order mistake is recorded rather than silently omitted.

The first completed control increased work per timing cell and added previously
unmeasured queue sizes 16 and 64. It still showed **+16.39% wall and +33.09% CPU**
for one-waiter refresh between the same compiled baseline module. A final
calibration increased refresh repetitions again and added a 50 ms settling
interval after forced GC, outside measurement and identical for both arms.
The original absolute control bounds stayed at 10% wall and 15% CPU.

All final calibrated control conditions, seven pairs each:

| Operation      | Waiters | Wall change | Process CPU change |
| -------------- | ------: | ----------: | -----------------: |
| burst          |       1 |      -2.24% |             -7.36% |
| burst          |       8 |      -1.91% |             -0.64% |
| burst          |      16 |      +4.30% |             +3.50% |
| burst          |      32 |      -5.49% |             +0.11% |
| burst          |      64 |      +2.68% |             +0.65% |
| burst          |     128 |      +1.23% |             +2.51% |
| refresh        |       1 |      -0.29% |             +1.87% |
| refresh        |       8 |      +0.18% |             +1.23% |
| refresh        |      16 |      +0.67% |             -2.62% |
| refresh        |      32 |      -0.64% |             -3.24% |
| refresh        |      64 |      -0.66% |             -1.81% |
| refresh        |     128 |      -0.08% |             -3.31% |
| priority-churn |       1 |      -6.36% |             -5.13% |
| priority-churn |       8 |      +4.88% |             +8.37% |
| priority-churn |      16 |      -1.02% |             -9.54% |
| priority-churn |      32 |      -2.70% |            +15.11% |
| priority-churn |      64 |      -3.72% |            -15.47% |
| priority-churn |     128 |      +0.43% |             +4.15% |

The calibrated control still failed: 32-waiter churn CPU was **+15.1088575%** and
64-waiter churn CPU was **-15.4711917%**. Both exceed the absolute 15% bound;
rounding is not an exception. Per the protocol, no further calibration or v3
comparison was run. A v3 proposal caps incremental placement at 32 entries, but
it remains an unmeasured patch, not a successful optimization.

These A/A observations measure repeatability within one process with one
compiled baseline module. They do not isolate JIT interference between different
implementations, prove a cause for previous results, or invalidate every prior
measurement. They do show that component CPU percentages from this host need
stronger attribution before being treated as stable resource savings.

## Retained evidence

- Complete candidate matrices: [v1 A](queue-reinsert/v1-run-a.jsonl), [v1 B](queue-reinsert/v1-run-b.jsonl), [v2 A](queue-reinsert/v2-run-a.jsonl), [v2 B](queue-reinsert/v2-run-b.jsonl).
- Controls: [incomplete short run](queue-reinsert/control-short.jsonl), [steady run](queue-reinsert/control-steady.jsonl), [calibrated run](queue-reinsert/control-calibrated.jsonl).
- Summaries: [steady control](queue-reinsert/steady-control-summary.json), [calibrated control](queue-reinsert/calibrated-control-summary.json).
- [Manifest](queue-reinsert/manifest.json) and [SHA-256 checksums](queue-reinsert/SHA256SUMS).
- Candidate reconstruction against `b7881408`: [v1](queue-reinsert/candidate-v1.patch), [v2](queue-reinsert/candidate-v2.patch), [unmeasured v3](queue-reinsert/candidate-v3.patch).
- Exact measured harnesses: v1/v2 use the harness at `b7881408`; apply the [steady](queue-reinsert/measured-steady-harness.patch) or [calibrated](queue-reinsert/measured-calibrated-harness.patch) patch to the delivered harness for the corresponding control. Patches are for isolated checkouts, not recommended production changes.

All reconstruction patches have zero context and require `git apply --unidiff-zero`.

All **1,586 sample cells** remain present: 1,176 measured and 336 warm-up cells
from six complete matrices, plus 26 measured and 48 warm-up cells before the
short control stopped. The incomplete matrix is not pooled or reported as a
complete control. Source hashes cover trimmed queue inputs; harness hashes
cover exact bytes. No GPU, model endpoint or shared service restart was used.

On the shared host (two Intel Xeon Gold 5220R CPUs, 96 logical CPUs, Node 26.5.0,
TypeScript 6.0.3), each matrix used one `nice 10` Node process, which can use
helper threads. Sampled load was 1.17–4.08, available RAM at least
440.4 GiB, root free space at least 1.008 GiB in successful samples,
and work-disk free space at least 841.8 GiB. Sampled process RSS was
187.1–247.5 MiB. These samples are not continuous peak measurements and
omit the unrecorded resource state at the failed admission. CPU time is not an
energy measurement; RSS is shared by both arms.

## Inspect without running a benchmark

Python 3's standard library is sufficient:

```bash
python3 scripts/dynamic-scheduling/summarize-queue-order.py \
  docs/dynamic-scheduling/queue-reinsert/v2-run-a.jsonl \
  docs/dynamic-scheduling/queue-reinsert/v2-run-b.jsonl

python3 scripts/dynamic-scheduling/summarize-queue-order.py \
  docs/dynamic-scheduling/queue-reinsert/control-calibrated.jsonl
```

The reader rejects unfinished matrices, duplicate content or cells, missing
pairs, divergent dispatch traces, invalid timing denominators, and attempts to
pool different implementations or timing protocols. It reports every declared
condition, individual-run estimates and the pooled estimate. Its output is
internally validated arithmetic, not an independent attestation of the workload
or a statistical-significance test. `--output <new.json>` refuses to overwrite.

For an optional new baseline control, use the pinned Node/pnpm environment and
a private scratch directory on a disk with sufficient free space:

```bash
AGENT_LOG_LEVEL=off timeout 150s nice -n 10 node --expose-gc --import tsx \
  scripts/dynamic-scheduling/benchmark-queue-order.mjs \
  --base b7881408655847bf662e4808cba7e634ab53384a \
  --baseline-control --timing calibrated \
  --output .linger-runtime/queue-control-new.jsonl
```

The delivered harness adds resource values to future guard failures after the
measurements above; its timing logic is unchanged from the final calibration.
`short`, `steady` and `calibrated` are distinct presets and must not be pooled.
An invocation stops on its first failure and never overwrites an output. A new
run is new evidence, not a replacement for a failed observation. Wall-clock
benchmarks remain optional and outside CI.

## Correctness and remaining validation limits

Four added deterministic cases check synchronous preemption-head reporting with
shared priorities at 16, 32, 33 and 64 waiters, before a later refresh can repair
an ordering error. The existing NaN, cancellation, reentrancy and lease cases
remain. The final production queue is the unchanged baseline; rejected patches
are not enabled by these tests.

The new reader has nine standard-library tests covering paired arithmetic,
warm-up exclusion, pooling, incomplete records, mismatched/duplicate pairs,
invalid metrics, mixed provenance, output preservation and all published
checksums and summary values. Ordinary repository
checks still apply. The fork's [existing release limitations](../fork/release-checks.md),
including Computer process-isolation constraints and the historical migration
CI failure, remain visible. No gate was disabled to make this study pass.
