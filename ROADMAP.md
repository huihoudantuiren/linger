# Experimental scheduling roadmap

This is the roadmap for the scheduling fork of upstream Linger. Items are
research questions or engineering tasks, not promises of performance gains.
The current extension is experimental and has no stable overall speedup.

## Available to explore today

- Model-free JSON workload planning, with a readable task and resource-budget
  preview. Start with the [walkthrough](docs/fork/start-here.md).
- Optional dynamic priority, aging, deadlines and tool/cache history hints on
  the existing queue, with the original safety and ownership boundaries.
- Published CPU comparisons for cache pressure, returning Tasks, native cache
  budgets and bounded prefill threads, including failed attempts and regressions.
- A standard-library [result inspector](docs/dynamic-scheduling/inspect-results.md)
  for the cache-budget and prefill studies, plus a reproducible README figure.
- CPU tests, contribution guides and a [revision-by-revision results history](README.md#changes-and-measured-improvements).

## Next bounded contributions

| Area                 | Concrete next step                                                                 | Evidence needed to call it done                                                                 |
| -------------------- | ---------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------- |
| First-run experience | Verify the model-free commands on macOS and Windows                                | Exact OS/Python versions, outputs and failures; no claim of full application support.           |
| Input correctness    | Cover the 64 KiB workload-file boundary                                            | CPU tests for accepted/rejected boundary values without changing resource limits.               |
| Evidence coverage    | Extend result inspection to the earlier four-scenario persistent-service study     | All 24 cells and first-response costs remain visible; existing checks and evidence stay intact. |
| Fairness             | Measure the last Task's first response before favoring continuations more strongly | Equal-work comparisons with per-Task completion, unfinished work and resource cost.             |

The [starter briefs](docs/fork/first-issues.md) identify files and acceptance
criteria. Small documentation and test work can proceed independently. Policy
changes need a comparison plan; additional cache or CPU capacity must remain
visible in the resource budget. There are no promised completion dates.

## Make the research easier to reproduce

- Portable, validated configuration for a single real-workflow qualification;
  remove dependence on the historical host layout without weakening ownership.
- A public synthetic fixture for the native-trace collector, clearly marked as
  synthetic, covering rotation, cancellation and incomplete usage.
- Broader property-based or generated-sequence coverage for scheduling invariants.
- Resolve the historical migration 898 repair versus migration-history policy
  with upstream before advertising general deployment readiness.

## Improve measurement quality

- Complete a controlled, counterbalanced four-arm comparison after protocol
  qualification: native, dynamic nonpreempting, dynamic safe and cost-aware.
- Prespecify urgent success, ordinary-task delay, workflow goodput, starvation,
  failures and uncertainty. Retain failed and interrupted attempts.
- Separate Meta creation/callback overhead from Task execution with trustworthy
  phase boundaries; do not infer GPU compute savings from model call count.
- Extend fairness observation to sustained reserved-class traffic and long waits.

## Evaluate scheduling changes

- Investigate interruption frequency and ordinary-task delay under urgent bursts.
- Investigate mixed-length goodput with equal content and delivery requirements.
- Study whether an endpoint-wide reservation is feasible across Computers before
  claiming that per-Computer telemetry prevents shared-model overcommit.
- Calibrate interruption cost only against observed data; unknown progress,
  recomputation and cache retention remain unknown.
- Evaluate returning personal-agent Tasks against native cache retention, using
  measured eviction and computed-token counters rather than historical hits as
  proof of residency. Include stable-prefix and already-resident controls.
- Bound interactive first-response waiting before testing more aggressive
  continuation preference. Extend the finite
  [persistent-service experiment](docs/dynamic-scheduling/persistent-service-results.md)
  to sustained arrivals and realistic output lengths; report any lost cache
  savings alongside fairness gains.

## Product and upstream integration

- Repair ordinary-chat and three-document delivery failures independently of
  scheduler speed comparisons.
- Submit small, well-tested fixes upstream with original attribution intact.
- Establish supported configurations only after repeated clean-environment
  validation; this fork does not currently offer a production support promise.

See [initial issue drafts](docs/fork/first-issues.md) for bounded starting points
and [community operations](docs/fork/community.md) for review and collaboration.
