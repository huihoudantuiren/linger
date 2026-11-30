# Scheduling headroom: trace diagnosis and CPU sensitivity

Review date: 2026-11-30. **No new measured speedup.** This work reads retained
evidence and runs a deterministic CPU screen. It changes no production
scheduler, uses no model service and runs no GPU experiment. The original
[real results and failures](real-benchmark.md) remain the performance record.

The evidence supports three different conclusions:

1. Contention exists in the constructed experiments. It has not been measured
   in a representative stream of personal workloads, so its natural frequency
   and importance remain unknown.
2. Current priority and interruption policies can redistribute waiting. Under
   fixed serial work, ordering alone does not shorten the service requirement;
   interruptions can add work. Improving urgent latency and improving whole
   workflow throughput are different objectives.
3. Tool waits with other work queued deserve investigation before another
   scoring-weight search. The trace contains this condition, but it does not
   prove that the waiting work can safely use those intervals.

## One qualified real trace

P3 is one artificial, three-Task, nine-stage qualification with 41 attributed
model requests, not an A/B comparison. Its original proof, metrics, trial and
strict content/delivery audit are hash-bound by the
[read-only diagnostic](../../scripts/dynamic-scheduling/diagnose-scheduling-trace.py).
All ten acquired Operations and their releases match exact Task/Room contexts.
All 20 Task requests and 21 surrounding Meta requests are accounted for. The
export contains relative numeric times and hashes, without account, Room,
Session, request payload or server-path identities.

The disjoint partition below gives proxy requests precedence over tool
intervals. Times are observed at the proxy or Agent; they are not GPU timings.

| Interval category                                         |     Seconds |
| --------------------------------------------------------- | ----------: |
| Task proxy requests                                       |      40.395 |
| Meta creation/callback proxy requests                     |      31.072 |
| Returned Task tools outside proxy requests                |      27.997 |
| Returned Meta tools outside proxy requests                |       6.520 |
| Tool call without a return, censored at Operation release |       0.090 |
| Operation spans without a proxy request or observed tool  |       9.663 |
| After the last Operation, including verification          |      16.263 |
| Queue waiting without an observed Operation               |       0.007 |
| Other startup/inter-Operation intervals                   |       0.727 |
| **Full workflow**                                         | **132.734** |

Task B first queued for **62.584 s**, then waited another **7.228 s** after an
interruption. Task A waited **5.927 s** initially and **17.429 s** across later
admissions. Summing all Operation waits gives **117.378 s**, but their union is
only **78.869 s**. Concurrent waiting cannot be added to obtain removable
workflow time. Only **7 ms** of that union has no observed Operation span;
this is a millisecond-resolution log observation, not a scheduler CPU profile.

Within the waiting union, **25.209 s** overlaps returned tools and no proxy
request: **21.698 s** of Task tools and **3.511 s** of Meta tools. This is about
19.0% of the recorded workflow, **not a prediction of a 19.0% speedup**. Model
readiness, dependencies, side effects, wake-up costs and cancellation safety
are not established by that intersection. The workload deliberately includes
nine three-second tool sleeps; removing those sleeps changes the work.

Urgent C's **16.195 s** first queue wait starts before promotion. Its measured
post-promotion admission is **2.348 s** and completion is **14.211 s**; these
metrics must not be confused. A recorded cost-policy request has cost
64.674377 and gain 12.682811, exceeding the default threshold of 10. Thus this
policy did preempt in P3. One disconnected proxy request finishes 205 ms after
its cancelled Operation; that interval remains counted, not clipped away.

The **16.263 s** post-Operation tail includes a required quiet-window check.
The **9.663 s** unclassified time within Operations is not automatically
avoidable overhead. Acquired waits do not include work cancelled before it
ever acquired a lease. Acquire-to-release spans also do not prove continuous
GPU use or exclude temporary suspension.

The [numeric partition](offline-headroom/p3-time-partition.json) and original
source hashes are public. Private operational logs remain in the development
archive; these reviewed numbers are not an independently executable copy of
the original native trial.

## Controlled CPU screen

The old simulation supplies oracle progress and remaining duration, a fixed
1,000-token cost input, and accelerated aging horizons. Those inputs are not
all available to the live candidate constructor. Its default behavior remains
unchanged: all **270 legacy rows**, including traces and outcomes, matched the
pre-change run after excluding measured harness wall time.

The new optional controls reuse the production `ModelQueue`, score and
preemption functions. They use production scoring horizons, omit progress and
remaining duration, and reuse all four policies from `research-protocol.py`:
Native, Dynamic nonpreempting, Dynamic safe, and Cost-aware. The last two differ
only in lambda; minimum run, cooldown and maximum interruption guards match.
Native reserved-class interruptions remain possible in the nonpreempting arm.

There are seven fixtures, four context assumptions (unknown, 9,617, 16,384,
32,768), two cleanup delays (1 s, 5 s), two periodic refresh intervals (1 s,
15 s), and four policies: **448 deterministic rows**. The 9,617-token input
reproduces the cost proxy inferred from P3's observed decision. It is not
measured recomputation work, nor does it make the synthetic fixture a replay
of P3. The refresh grid changes polling phase/delay; it does not measure live
event propagation latency.

For example, with unknown context, 1 s cleanup and 1 s refresh, fixture C has
45 s, 20 s and 12 s Tasks, with the third promoted at 8 s:

| Policy                | Urgent completion after promotion | First ordinary Task completion | Batch finish |
| --------------------- | --------------------------------: | -----------------------------: | -----------: |
| Native                |                              69 s |                           45 s |         77 s |
| Dynamic nonpreempting |                              49 s |                           45 s |         77 s |
| Dynamic safe          |                              13 s |                           78 s |         78 s |
| Cost-aware            |                              49 s |                           45 s |         77 s |

This example isolates the tradeoff: immediate relief can delay ordinary work
and add cleanup time. Unknown costs can prevent that relief. In another
fixture, an ordinary Task has only 2 s left when urgency arrives: assuming
5 s cleanup makes urgent completion **8 s with safe preemption versus 5 s
without it**. A policy needs information that distinguishes these situations.
Changing weights alone does not provide that information.

The live missing-progress/missing-duration cost simplifies to
`50 + 0.5 * normalizedContext`. With the default lambda and threshold, the
priority gap must exceed `35 + 0.25 * normalizedContext`: between 35 and 60
points. It is mainly a context-dependent interruption gate, not a calibrated
estimate of saved milliseconds. P3's context signal allows its recorded
interruption; other contexts may reject the same priority gap.

The no-overlap fixture is identical under all four policies. No screen cell
makes Cost-aware finish earlier than Dynamic nonpreempting. That is consistent
with the model's fixed serial work and cleanup assumptions; it is **not an
empirical theorem about real LLM throughput**. Engine batching, cache reuse,
tool overlap, dynamic arrivals and changes in model-generated work are absent.
Repeated equal baselines are not independent samples or confidence intervals.

[All rows](offline-headroom/results.csv) and the
[fixture/configuration/source manifest](offline-headroom/manifest.json) are
retained. `firstTaskCompletionMs` follows the first fixture Task;
`nonPromotedTaskMeanCompletionMs` averages non-promoted ordinary Task kinds,
excluding reserved routines. In fixture E, that mean includes other initially
high-priority short Tasks and must not hide slowdown of the first long Task.

## Research and implementation direction

The [survey register](offline-headroom/reviewed-sources.json) contains 16 primary
papers and official engineering sources reviewed on 2026-11-29, with the most
relevant sources rechecked on 2026-11-30. Their reported gains are not Linger
results. The useful distinctions are:

- [Agentix (NSDI 2026)](https://www.usenix.org/conference/nsdi26/presentation/luo)
  schedules model calls using program context and attained service;
  [Parrot (OSDI 2024)](https://www.usenix.org/conference/osdi24/presentation/lin-chaofan)
  exposes cross-call dependencies. Both motivate measuring complete workflow
  progress rather than only a Task's urgency score.
- [Decoupling Readiness from Release (September 2026 preprint)](https://arxiv.org/html/2609.10964v1)
  studies release of ready turns under congestion using matched-work replay.
  It reports little benefit under light load. Its external admission approach
  motivates an experiment without assuming access to an inference engine's
  internals; its reported gains cannot be transferred to Linger.
- [vLLM's preemption guidance](https://docs.vllm.ai/en/stable/configuration/optimization/#preemption)
  explains recomputation overhead under memory pressure. That mechanism is
  distinct from cancelling a native Agent Operation for user urgency.
  Cache, batching and disaggregated-serving techniques in the wider survey
  require capabilities the current shared black-box endpoint does not expose.

Metric definitions also matter. Agentix reports program throughput at matched
latency, whereas the current Linger trial divides three completed Tasks by a
finite batch's makespan. The latter is not a measurement of sustainable arrival
rate under a latency SLO. A single physical request limit and a tiny closed
batch cannot reproduce the serving-capacity claims of those papers.

The next bounded hypothesis is: **can native tool waiting let another ready
workflow advance while keeping physical model concurrency at one?** Upstream
already has `waiting_background` and lease `suspend`/`resume` paths in
`runner-operations.ts` and `model-queue.ts`. Audit and reuse those boundaries;
do not implement a competing scheduler or release a lease on every
`tool.called`. A foreground tool may still be producing effects, and a
resumed Runtime must not race another model request.

There is a concrete gap to resolve: the existing `ModelQueue.resume()` restores
the active counter immediately; it does not queue a fresh admission before
execution continues. The existing public Operation test explicitly resumes
one Operation while another is active. These upstream paths therefore do not
by themselves establish a hard one-request model bound. Simply emitting more
background-wait events would be an incomplete implementation of this proposal.

Before a live comparison, a CPU protocol test should prove safe suspension,
bounded in-flight requests, reacquisition before the next model call, correct
completion/cancellation, and no duplicate effects. A matched workload must
retain identical tools, sleeps, content and delivery obligations. Compare
against Dynamic nonpreempting and Dynamic safe, then report complete workflow
latency/throughput alongside urgent latency, ordinary slowdown, failures,
model calls and token coverage. Ordinary-delay and resource budgets must be
declared before data collection, not chosen after observing a favorable case.

Natural demand needs a separate, consented observation of overlapping ready
work and deadline misses. If such overlap is rare, specialized urgent-task
latency control may be the appropriate scope; broad throughput claims would
remain unsupported. No new live experiment or service reconfiguration was
performed for this diagnosis.

## Reproduce without GPU work

Use the existing environment in the [reproduction guide](reproduce.md). From
the repository root, choose a fresh output directory:

```bash
pnpm --filter @linger/node-services exec tsx scripts/scheduling-headroom.ts ../../.linger-runtime/headroom-review > .linger-runtime/headroom-review.log 2>&1
python3 -m unittest discover -s scripts/dynamic-scheduling -p 'test_*.py'
pnpm --filter @linger/node-services exec vitest run tests/agent/dynamic-scheduling tests/agent/runner-gateway/dynamic-task-preemption.test.ts
```

The screen uses no network or GPU. Compare its CSV with the published rows;
source hashes bind the implementation, while `baseCommit` records the checkout
used when generated. A different source commit can legitimately change that
metadata without changing deterministic results. Output files use exclusive
creation to preserve earlier observations.

To diagnose a retained qualified serial pilot, supply your own existing files:

```bash
python3 scripts/dynamic-scheduling/diagnose-scheduling-trace.py \
  --trial /path/to/qualified/trial-directory \
  --audit /path/to/existing-strict-audit.json \
  --requests /path/to/existing-proxy.jsonl \
  --logs /path/to/existing-agent-logs \
  --output .linger-runtime/new-time-partition.json
```

This command only reads files. It fails on inconsistent proof hashes, missing
acquisitions, unpaired request starts/finishes, ambiguous identities or
unsupported overlapping Operation/request spans. It records censored tools
and cancelled proxy tails explicitly. It does not rerun the live audit,
reconstruct missing events, or claim that fixed observed release times would
stay valid under another policy.

## Validation boundary

Local validation on 2026-11-30: 99 Python harness tests passed; the complete
Node Services suite passed 3,034 tests with 52 existing skips; repository script
checks passed 494 tests with four existing skips. Node Services and Computer
type/lint checks, changed-file formatting, document links and published v2
arithmetic passed. No skip was introduced by this change.

`make check BASE=658a49035fe42588283418b0d4a9687268f109ba CHECK_JOBS=1` is
**not fully passing**: the Computer test launcher requires `unshare` and
`tini`/`docker-init`, and this host lacks the latter. Computer runtime tests
and the subsequent Computer Go checks did not run through that gate. The
isolation requirement was not disabled. This is separate from the historical
fork release limitations in [release checks](../fork/release-checks.md).
