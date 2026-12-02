# ModelQueue ordering: CPU comparison protocol

Compare the existing full sort on every drain with a candidate that checks
already ordered waiters on releases and endpoint refreshes. Enqueue and priority
change notifications still sort. The live-priority check must preserve reentrant
raise listeners, shared priorities, stable ties, cancellation and lease accounting.
No policy weights, priority classes, concurrency or model behavior change.

Baseline: `366ef96a450f2771979c2e2fba33daf261eab23b`. Both arms load that queue or
the candidate queue with identical current dependencies, compiled by the same
installed TypeScript. Refuse a comparison with other changed runtime dependencies.
Record the queue and harness hashes before measurement. Logging is disabled
equally; no model, tools, network endpoint or GPU is involved.

## Fixed matrix and timing boundaries

- Queue sizes: 1, 8, 32 and 128 waiting ordinary Tasks behind one occupied slot.
  Larger sizes are stress cases, not a claim about typical personal-agent load.
- `burst`: create, enqueue and drain a complete queue 128 times per cell. Include
  promise, priority, timer, listener and lease overhead; exclude order assertions.
- `refresh`: refresh a blocked queue 4,096 times. Setup, drain and validation are
  outside timing. This isolates repeated endpoint reevaluation, not useful
  model throughput or an expected production refresh frequency.
- `priority-churn`: 256 priority update/refresh pairs on a blocked queue, as in
  the existing watch callback. Exclude setup, drain and validation. Full sorting
  remains necessary after updates; this is a control for that path.
- Two warm-up rounds, excluded, then seven measured rounds per condition.
  Alternate baseline/candidate order by round. Retain all 48 warm-up and 168
  measured cells; stop on the first failure with no sample replacement.
- Collect wall time and process user plus system CPU time. Report microseconds
  per operation, medians, geometric means of paired ratios and every pair's
  range. Seven pairs on one shared host are exploratory, not significance proof.
- Force GC before each cell; any automatic GC inside timing remains included.
  Both implementations share a process. Record RSS as a process observation,
  not per-queue memory attribution. Validate every dispatch order and empty
  final queue; paired dispatch hashes must match.

The candidate is useful if refresh time falls at least 10% at both 32 and 128
waiters, without a greater than 10% paired burst regression at those sizes or
any correctness failure. Report the small-queue and churn controls regardless of
outcome. A component result does not establish faster inference or stable
end-to-end application acceleration.

## Resource boundaries and reproduction

Use the repository's pinned Node/pnpm dependencies. No new dependency is added.
Run one low-priority Node process. Before each cell require at least 1 GiB free
on the root filesystem, 5 GiB in the work filesystem, 8 GiB available RAM and
one-minute load at most half the logical CPUs. Stop after 120 seconds between
cells; the external 150-second timeout also bounds an unexpectedly stuck cell.
Use a private temporary directory on a filesystem with sufficient free space.

```bash
AGENT_LOG_LEVEL=off timeout 150s nice -n 10 node --expose-gc --import tsx \
  scripts/dynamic-scheduling/benchmark-queue-order.mjs \
  --base 366ef96a450f2771979c2e2fba33daf261eab23b \
  --output .linger-runtime/queue-order/new-run.jsonl
```

The output must be new. This measured Linux command does not invoke the
application or inference server. Wall-clock measurements are outside CI;
deterministic queue correctness tests remain in the ordinary CPU suite.

## Compatibility amendment before the final matrix

The first finite-input matrix completed, but a separate compatibility check
rejected that candidate: numeric `NaN` priorities make the legacy comparator
non-transitive. An adjacent-pair check can therefore skip a re-sort that the
baseline would perform. Although scheduling scores are validated, ModelQueue's
numeric work API does not reject such values. Preserve that API behavior.

The second candidate falls back to the original sort when a checked priority is
non-finite. Add a regression test with the baseline dispatch order, then repeat
the unchanged matrix with new output files and hashes. Keep the first matrix
separate; it is evidence for a rejected implementation, not extra samples of the
final candidate. No workload, resource budget or success criterion changes.

## Churn control amendment before the third matrix

The second candidate passed correctness and the original refresh/burst criterion,
but its 128-waiter priority-churn time increased 22.06%. Do not adopt it on the
primary metric alone. The third candidate keeps the original inline full-sort
comparator and proves adjacent ordering using direct comparisons, which also
fall back for NaN without extra finite-number checks on each item.

Keep the matrix, work and resource bounds fixed. Before running this version,
add the requirement that paired churn time must not regress by more than 10% at
32 or 128 waiters. Retain both earlier matrices and their source hashes, but do
not pool them into the third candidate's estimates. Small-queue noise and all
pair ranges remain visible regardless of the aggregate criterion.
