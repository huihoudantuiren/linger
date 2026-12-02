# ModelQueue: avoid redundant sorting during refresh and release

The final candidate reduced **queue-refresh time by 19.40% at 32 waiters and
42.94% at 128 waiters**, compared with commit
`366ef96a450f2771979c2e2fba33daf261eab23b`. A complete 128-waiter enqueue/drain
burst took 12.03% less time. These are paired **CPU component measurements**,
not model throughput or full-application latency improvements. Small queues and
frequent priority changes do not show a consistent benefit.

A [follow-up investigation](queue-reinsert-results.md) retained this implementation
but accepted no further queue optimization. Its same-source controls exceeded
declared process-CPU repeatability bounds. Those observations do not establish
which earlier measurements were affected; the CPU percentages below should not
be treated as stable resource savings without further validation.

## Implementation and correctness

ModelQueue sorts when work arrives or a priority-change notification runs.
Releases and endpoint-capacity refreshes now check whether the live queue is
already ordered before sorting it again. The check is linear, reads each checked
priority once, allocates no ranking array and retains the original comparator
when sorting is needed. The queue remains an array; no second scheduler or
priority-policy change is introduced.

Checking live values matters: a raise listener can release capacity before the
queue receives its change notification, and several waiters can share one
priority object. NaN cannot prove an ordered adjacent pair and falls back to
the original sort. Stable arrival ties, reserved classes, cancellation,
borrowed/suspended leases, resource caps and adaptive probing remain governed
by the existing mechanisms. This adds no network request or filesystem walk to
the user-message path.

Six added CPU test cases cover reentrant promotion and demotion, shared
priorities, the legacy NaN ordering, and three deterministic update/cancellation
sequences. The focused queue suites pass 46 tests. Existing model calls and
scheduling policy parameters are unchanged.

## All final conditions

Each row contains seven paired rounds. Times are medians in **microseconds per
operation**. A burst operation is an entire enqueue/drain cycle with the stated
number of waiting Tasks, plus its initial holder; a refresh is one endpoint
reevaluation; a churn operation is one priority update followed by a refresh.
The [protocol](queue-order-protocol.md) specifies repetitions and exclusions.

| Operation      | Waiters | Baseline us | Candidate us | Paired time change | Individual pair range |
| -------------- | ------: | ----------: | -----------: | -----------------: | --------------------- |
| Burst          |       1 |      37.391 |       38.709 |            +18.19% | -1.63% to +190.46%    |
| Burst          |       8 |     133.793 |      134.024 |             -0.67% | -5.68% to +3.32%      |
| Burst          |      32 |     477.677 |      463.286 |             -6.09% | -17.88% to +1.13%     |
| Burst          |     128 |    1952.607 |     1709.049 |            -12.03% | -13.60% to -8.94%     |
| Refresh        |       1 |       1.557 |        1.504 |             -2.38% | -6.38% to +3.49%      |
| Refresh        |       8 |       2.191 |        1.912 |             -9.88% | -17.85% to +21.72%    |
| Refresh        |      32 |       3.362 |        2.775 |            -19.40% | -26.63% to -16.20%    |
| Refresh        |     128 |       7.571 |        4.618 |            -42.94% | -56.97% to -37.41%    |
| Priority churn |       1 |       4.014 |        3.766 |             -5.90% | -10.02% to -0.87%     |
| Priority churn |       8 |       8.231 |        7.732 |             +0.25% | -8.09% to +42.11%     |
| Priority churn |      32 |      13.651 |       13.464 |             -0.92% | -6.54% to +9.44%      |
| Priority churn |     128 |      18.582 |       19.529 |             +0.86% | -11.19% to +15.81%    |

Percentage changes are geometric means of within-round candidate/baseline
ratios, not ratios of the displayed medians. No samples were removed. In
particular, the one-waiter burst retains a large slow pair and an aggregate
18.19% regression; its cause has not been established. Do not describe this as
an improvement at every queue size. The 128-waiter churn control is effectively
flat in the paired estimate and has regressions in individual pairs.

The final candidate meets the declared refresh/burst criterion and the added
churn guard at 32 and 128 waiters. These sizes exercise queue contention; they
are not established typical personal-agent workloads. Savings of a few
microseconds per refresh do not imply comparable inference gains. Seven pairs
on one shared host do not establish statistical significance, tail-latency
guarantees or production readiness.

Lower wall time also does not guarantee lower process CPU cost. The paired
process-CPU change is **+9.14%** for 32-waiter refresh and **+68.86%** for
128-waiter priority churn, versus **-21.97%** for 128-waiter refresh and
**-6.84%** for 128-waiter bursts. These counters include Node helper threads in
the shared process; this experiment cannot isolate their contribution or
establish why a control regressed. All CPU ratios are retained in the linked
data. The acceptance criterion concerns component wall time, not universal
CPU-resource efficiency.

## Rejected candidates remain visible

| Candidate | Measured cells | Excluded warm-up cells | Decision                                                                                          |
| --------- | -------------: | ---------------------: | ------------------------------------------------------------------------------------------------- |
| v1        |            168 |                     48 | Rejected after a separate NaN compatibility counterexample, despite finite-workload timing gains. |
| v2        |            168 |                     48 | Correctness fixed, but 128-waiter churn regressed 22.06%; not adopted.                            |
| v3        |            168 |                     48 | Final implementation; results above, including small-queue regressions.                           |

All three matrices completed their finite-input dispatch checks. The v1
compatibility failure is a separate retained diagnostic, not a passing
correctness result. The versions are distinct implementations; their timings
are not pooled. The protocol records both amendments before the corresponding
new matrix, including the stricter churn acceptance criterion.

## Resources and provenance

Measured on the existing shared Linux host: two Intel Xeon Gold 5220R CPUs,
96 logical CPUs, Node 26.5.0 and TypeScript 6.0.3. Each matrix used one Node
process at `nice` level 10, no model or network server, and zero GPU/inference
calls. Node can use helper threads; this is not a pinned single-core benchmark.

During the final matrix, sampled load was 1.54–1.91, available RAM at least
440.6 GiB, root free space at least 3.465 GiB and work-disk free space at least
844.3 GiB. Sampled process RSS was 197.2–249.0 MiB. Both implementations share
one process, so RSS cannot be attributed to one queue variant. Process CPU
measurements include helper-thread activity during the measured intervals;
they are not energy measurements. Forced GC occurs before each cell, and any
automatic GC inside timing stays included.

- [Final raw cells](queue-order/comparison-v3.jsonl), [summary](queue-order/summary.csv) and [all paired ratios](queue-order/pairs.csv)
- [Rejected v1 cells](queue-order/comparison-v1.jsonl), [compatibility diagnostic](queue-order/v1-correctness-diagnostic.json) and [rejected v2 cells](queue-order/comparison-v2.jsonl)
- [Manifest and source hashes](queue-order/manifest.json), [checksums](queue-order/SHA256SUMS)
- Source reconstruction from v3: [v1 patch](queue-order/v1-from-v3.patch) and [v2 patch](queue-order/v2-from-v3.patch); these zero-context patches require `git apply --unidiff-zero` in an isolated checkout. They restore rejected candidates, not recommended fixes.

Queue source hashes describe the compiled inputs with outer whitespace trimmed;
the harness hash covers its exact bytes. The baseline Git commit and unchanged
dependencies identify the other code. Original inference evidence, licenses
and upstream attribution are preserved.

## Reproduce

Run the [bounded command](queue-order-protocol.md#resource-boundaries-and-reproduction)
with a new output file. It validates every dispatch trace, preserves all warm-up
and measured cells, and refuses unrelated runtime-dependency changes. For each
condition, divide candidate wall time by baseline wall time within the same
round, then compute `100 * (geometric_mean(ratios) - 1)`. Medians use each arm's
recorded `microseconds_per_operation`; the [summary CSV](queue-order/summary.csv)
also retains the analogous process-CPU comparison. Do not select only the
fastest rounds or mix versions.

Wall-clock performance runs are optional and outside CI. Deterministic
correctness tests and ordinary repository checks remain required; the fork's
known historical migration CI conflict is unchanged.

## Validation and remaining gaps

The local `make check BASE=fork/research/scheduling CHECK_JOBS=1` passed the
repository checks, Node Services typecheck and lint, and **3,090 Node Services
tests** (52 existing skips). Its script suites passed **506 tests** with four
existing skips. The 46 focused queue tests include the six new cases above;
they are part of the Node Services total, not additional independent coverage.

Computer typecheck and lint also passed, but the full command exited with an
error at the Computer process-test preflight: an init executable was missing,
and a separate user-namespace probe was denied by the host. Process isolation
was not disabled. The Computer runtime checks after that preflight were not
executed, and GitHub's ordinary CI does not replace that local process suite.
This is a remaining validation gap, already documented among the fork's
[release limitations](../fork/release-checks.md), not a passing full gate.

No GPU benchmark, inference request, service restart, shared-container change
or historical migration edit was performed for this change.
