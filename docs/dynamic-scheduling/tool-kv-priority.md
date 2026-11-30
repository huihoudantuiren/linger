# Dynamic priority from tool boundaries and cache history

This optional policy adjusts the existing Task `RunPriority` using native
tool events and reported cache-read counters. It is **disabled by default**.
It changes existing queue ordering and safe-yield decisions; it does not
create a second queue, execute tools itself, or manipulate backend KV state.
No complete Linger workflow speedup is established by this implementation.
The subsequent [capacity experiment](cache-priority-results.md) observed lower
total time with a constrained native cache and higher cold-Task latency;
its measured matrix is incomplete and does not establish a general speedup.

The [KV experiment](kv-offload-and-warmup.md) found substantial existing cache
reuse and no stable combined-offload benefit over native RAM caching. This
policy therefore uses small, expiring hints rather than assuming that every
tool boundary should cause an eviction, prefetch or interruption. The default
weights and lifetimes are conservative experiment parameters, not tuned optima.

## Decisions

TeamHub metadata still supplies the semantic score: importance, urgency,
deadline, dependency impact and waiting age. An active explicit override is
returned unchanged, including an intentionally low override. Starvation
protection is also unchanged. Only otherwise automatic scores receive a
runtime adjustment.

With the default adjustment budget `D = 10`:

| Observed condition                                                                 |                 Adjustment | Lifetime                                                            |
| ---------------------------------------------------------------------------------- | -------------------------: | ------------------------------------------------------------------- |
| Any tracked foreground tool is active, or native background waiting continues      |                       `-D` | Until the corresponding native events clear the wait                |
| The final tracked tool returns, or a background wait resumes                       |                     `+D/2` | At most 5 seconds, cleared when model work becomes observable again |
| A recent root-agent model response reports cache reads, and no tool wait is active | `+(D/2) * cached_fraction` | At most 30 seconds from the response's reported completion time     |
| Unknown, zero, invalid, future-dated or expired cache counters                     |       `0` cache adjustment | No residency or hit is inferred                                     |

The complete adjustment lies in `[-D, +D]`. The resulting score is clamped
to `[0,100]`, then mapped to the existing native Task band `[12,13]`.
Reserved chats, routines, approvals and other system classes remain outside
that band. Equal scores retain the queue's existing arrival order.

For example, base priority 50 produces a semantic score of 45 with the
existing default weights and zero waiting age. While tools run it becomes 35. After the final tool returns, a still-fresh 80% cache-read observation
produces 54 (`45 + 5 + 4`). After five seconds it becomes 49; after the cache
observation expires it returns to 45, absent a newer metadata update. A Human
override of 20 stays 20 throughout. This illustrates ordering, not latency.

## Observation and lifecycle boundaries

`RunnerOperationState` derives hints only after its existing identity and
sequence checks accept an event. It reuses the foreground/background tool
state already used by safe-yield checks. Finishing one of several tools is
insufficient to grant the ready bonus. Failed tools can still finish a wait:
the model must then process their actual error result. An unknown tool return
does not manufacture a ready transition.

For a root `model.responded` event:

```text
prompt_tokens = usage.input + usage.cache_read + usage.cache_write
cached_fraction = usage.cache_read / prompt_tokens
```

These are the Runtime's normalized counters, not raw provider JSON fields.
Output tokens are not added to this denominator. Sub-agent responses do not
replace the root agent's observation. A new zero-hit response removes the
old affinity. Replayed events, metadata polling and same-Run requeueing do
not renew the observation timestamp. A future timestamp is ignored; clock
skew may suppress a hint rather than confer indefinite priority.

Cache reads are **historical affinity**, not proof that KV currently occupies
GPU, host RAM or disk. The policy does not infer bytes saved, restore time,
successful prefetch or an engine slot ID. Existing conservative preemption
cost estimation is retained; cache history does not make a yield free.

`watchTaskPriority` keeps semantic and runtime scores separate. Tool/cache
events re-evaluate the score immediately. Local timers remove temporary
bonuses at expiry even if no new event arrives or a metadata read fails.
This adds no backend request, TeamHub read, file walk or model request to the
user-message-to-provider-ready path. The existing metadata poll remains.
Stop/cancellation clears the new timers and ignores subsequent updates.

A confirmed scheduler yield may carry unexpired observations into queue
admission for the same Run. Reuse requires matching Computer, runtime instance,
Context, execution Run, runtime/model settings and native Session, plus the
explicit `resume_after_yield` flag. Completion, ordinary cancellation, a new
Session, a different model or a different Run does not inherit that hint.
The new Operation resets its live observations after admission. This is
process-local metadata in weak maps, not a persisted execution authority.

Native lease accounting occurs before runtime re-ranking. Lowering a score
does **not** release its lease. Foreground tools remain protected from
Task-to-Task interruption. Existing cleanup confirmation, cooldown, minimum
runtime and preemption-count limits still apply. The upstream background
`resume()` behavior is unchanged: this feature does not turn Operation
admission into a strict physical model-request gate. See the
[request admission proof](pi-request-admission.md) for that separate boundary.

## Configuration

Enable both the existing scheduling extension and this additional policy in
an owned development deployment's environment:

```dotenv
AGENT_DYNAMIC_SCHEDULING_ENABLED=true
AGENT_DYNAMIC_SCHEDULING_POLICY={"runtime":{"enabled":true,"maxAdjustment":10,"toolReadyTtlMs":5000,"cacheTtlMs":30000}}
```

Merge `runtime` into any existing `priority` and `preemption` configuration;
do not discard those settings. `maxAdjustment` accepts finite values from
0 through 20. Both lifetimes must be integer milliseconds from 1 through
300,000. Unknown keys and invalid types fail configuration loading. Omitting
`runtime`, setting `enabled:false`, or using `maxAdjustment:0` removes the
runtime adjustment. Existing scheduling configuration remains valid. No shared
service was restarted or reconfigured during implementation.

Changed-score logs include `semantic_priority`, `tool_adjustment` and
`cache_history_adjustment` alongside the existing previous/next native queue
values. Clamping can make the final delta smaller than the proposed
components. Tool arguments, outputs, prompts, credentials and native Session
contents are not added to these logs.

## Verification and performance limits

Focused CPU checks exercise the production policy, watch, `ModelQueue` and
Runner Gateway with structured fixture events:

```bash
pnpm --filter @linger/node-services exec vitest run --maxWorkers=2 \
  tests/agent/dynamic-scheduling \
  tests/agent/runner-gateway/dynamic-task-preemption.test.ts \
  tests/agent/runner-gateway/tool-kv-priority.test.ts
```

Coverage includes disabled behavior, manual overrides, starvation protection,
reserved classes, bounded configuration, multiple active tools, background
waits, missing/invalid/stale counters, sub-agent isolation, replay, cancellation,
expiry without extra reads, and semantic fallback after failed reads. Gateway
tests verify that confirmed same-Session continuations can reorder ahead of
equally scored cold work, while changed Session/Run identity and expiry restore
the ordinary order. A different model loses the affinity and still must pass
the existing Agent model-placement checks; the policy cannot authorize a model
switch. An urgent Task still waits for tools and confirmed cleanup; priority
changes alone cannot dispatch it.

Local verification on 2026-11-30, against base
`389e2eabda222fda9a62c0ec114e377506256762`:

| Check                                                                  | Result                                                                                          |
| ---------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------- |
| Focused CPU tests above                                                | 124 passed across 14 files                                                                      |
| Node Services typecheck and lint                                       | Passed                                                                                          |
| Complete Node Services unit suite                                      | 3,084 passed; 52 skipped by the suite's existing conditions                                     |
| Changed-file formatting, environment inventory and documentation links | Passed                                                                                          |
| Computer typecheck and lint                                            | Passed                                                                                          |
| Computer process tests                                                 | Not run: the isolation wrapper requires `tini` or `docker-init`, neither available on this host |

`make check BASE=389e2eabda222fda9a62c0ec114e377506256762 CHECK_JOBS=1`
therefore exited with status 2 at the Computer test prerequisite. A separate
namespace probe also failed with `Operation not permitted` when writing
`/proc/self/uid_map`. Isolation was not disabled, and this change adds no test
skips. The full application gate remains incomplete until those tests run in
an environment that supports the required isolation.

These are correctness and lifecycle tests. They do not measure live provider
latency, GPU transfers, tail latency or throughput. Favoring recently active
work can delay cold Tasks; foreground tool waiting still occupies its native
Operation lease. An opt-in performance comparison must report cold/ordinary
Task delay as well as urgent delay, cache coverage and complete workflow time,
against the unchanged policy at the same resource budget. Keep the native
cache enabled and include no-contention and no-cache-history controls.
