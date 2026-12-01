# Dynamic task priority and admission policy

The extension acts on Linger's existing `RunPriority` and `ModelQueue`.
It creates neither a second Run queue nor an execution store. Persisted task
metadata remains TeamHub's responsibility. Authorization is performed before
metadata enters the policy; model suggestions do not confer authority.

## Scores and reserved priorities

`apps/node-services/src/agent/dynamic-scheduling/policy.ts` exports the pure
`scorePriority(input, now, config)` function. Each feature is between 0 and 100. Defaults are importance 0.30, urgency 0.30, event impact 0.25, aging 0.10,
and dependency impact 0.05. Custom nonnegative weights are normalized by their
sum. Missing semantic features use the task's base priority, and missing
waiting time is zero. Consequently a new task with all features defaulted
scores 90% of its base priority until aging contributes; base and effective
priority are deliberately distinct.

Deadline urgency rises linearly during the configured 24-hour horizon and
reaches 100 at or after the deadline. Effective urgency is the greater of the
explicit urgency and deadline urgency. Aging rises over one hour of cumulative
waiting. After four hours of waiting, an ordinary task scores 100 so FIFO ties
allow it ahead of newer ordinary tasks. This does not guarantee progress when
reserved system work continuously occupies all capacity. An active explicit
override, including a deliberately low value, always takes precedence over
aging and automatic updates. Overrides expire exactly at their supplied
timestamp; omitting expiry retains the override until explicitly cleared.

Native priorities sort in the opposite direction. The mapping is
`12 + (100 - score) / 100`, placing all task scores in `[12, 13]`. No task
score can cross chats (10), routines (11), recordings (5), approvals (0), or
other higher-priority system classes. `RunPriority.setTaskScore` supports
promotion and demotion and wakes existing waiters through `onChange`. A Run
already raised into a reserved class cannot be demoted by this method.
`onRaise` retains its original promotion-only semantics.

The optional [tool and cache-history policy](tool-kv-priority.md) adds a bounded,
expiring adjustment after semantic scoring. It preserves explicit overrides,
starvation protection and reserved classes. Native tool and model-response
events trigger local re-ranking without another metadata or backend request.
Cache-read history is not a claim of current KV residency. The extension is
disabled unless `runtime.enabled` is set in the existing policy configuration.

## Admission and resource budget

`ModelQueue` accepts an optional sixth `ModelQueuePolicy` argument. With no
policy, task admission and native adaptive concurrency remain unchanged.
`taskPreemption` allows blocked task waiters to request the existing yield
path. The request itself never releases a lease. Only the existing Computer
cleanup confirmation path releases it.

`resourceCap(endpoint)` supplies a conservative upper bound. It can lower but
never raise the limit selected by native adaptive concurrency, and it does
not remove the native interactive reserve. Missing, invalid, or throwing
telemetry falls back to one slot when the callback is configured. Omitting
the callback keeps native behavior. This is admission capacity, not a claim
about physical GPU or KV-cache capacity. Multiple Computers sharing a model
need a shared endpoint budget before they can safely use this per-Computer
budget independently.

## Cost-aware safe yield

`selectPreemptionCandidate` receives only candidates whose Runtime safety
checks the caller can assess. Unsafe candidates, recently started work,
recently preempted work, and tasks at their preemption limit are excluded.
Default minimum runtime is 5 seconds, cooldown 30 seconds, and maximum
preemptions 3. The cost is on a 0–100 scale:

```
cost = 0.50 * normalized resume tokens
     + 0.25 * completed progress
     + 0.25 * short remaining-time penalty
gain = waiting score - running score - 0.50 * cost
```

Unknown cost components are 100, not zero. The Runtime integration can use
observed model input, cache-read, cache-write and output tokens as a context
size estimate for resume cost. This estimates context reconstruction pressure;
it does not measure actual recomputed tokens or guarantee cache retention.
A decision needs gain strictly
greater than 10 and chooses the largest gain among eligible candidates.
Normalization defaults are 32,768 context tokens and a 30-second remaining
duration horizon. These are configurable initial parameters, not tuned
performance claims. Progress is an input in `[0,1]`; the scheduler never
guesses it from elapsed time. The caller must also require insufficient
capacity before asking for a preemption decision.

The decision is advisory to the native Run/Session yield mechanism. It is
not token-level pause, does not preserve inference-engine KV cache, and does
not establish that arbitrary external tool effects can be replayed safely.
Native pending-approval, resumable-session, cleanup, cancellation, and
completion-race checks remain authoritative. Restoration uses the same Run
and native session. Unknown recomputation and usage metrics stay unavailable.

## Tests

`tests/agent/dynamic-scheduling/policy.test.ts` covers normalization, deadlines,
aging, override expiry, lowering, reserved classes, selection, costs, cooldown,
and invalid inputs. `queue.test.ts` exercises the real in-process `ModelQueue`
for reordering, opt-in behavior, spare capacity, resource fallback, confirmed
lease release, and cancellation while a tool borrows the lease. These are
deterministic unit/integration tests of admission, not live model results.
