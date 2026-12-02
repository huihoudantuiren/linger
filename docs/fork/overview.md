# Linger — Experimental Scheduling Fork

This research fork extends [simplexai-labs/linger](https://github.com/simplexai-labs/linger).
The upstream project is developed by SimplexAI and its contributors; its named
copyright holder is SIMPLEX AI TECHNOLOGIES PTE. LTD. Chao Liu
([huihoudantuiren](https://github.com/huihoudantuiren)) maintains this scheduling
experiment. The original product, runtime, user interface and Git history are
upstream work, not original work of this fork's maintainer.

Status: **Experimental / Research Prototype**. The scheduling extension is
opt-in and is not recommended for production deployment. It has not established
a stable end-to-end performance improvement.

## What is being explored

Personal agents share limited model capacity. A task that becomes urgent should
be able to move ahead of background work, while preserving authorization, native
sessions, tool safety and cleanup. This fork explores dynamic priority, aging,
deadlines and the costs of cooperative interruption. It does not implement an
inference engine, token-level GPU preemption, KV-cache transfer or a new executor.

| Upstream capability                                     | This fork's contribution                                                         |
| ------------------------------------------------------- | -------------------------------------------------------------------------------- |
| Rooms, messages, task delegation and Documents          | Existing-Task scheduling fields, form and authenticated CLI updates              |
| TeamHub ownership and durable execution state           | Version-checked priority/deadline updates and protected Human overrides          |
| Context Run loop, ModelQueue and Computer Runtime       | Opt-in score refresh, bounded admission and cost-aware safe-boundary yield       |
| Native session continuation and cleanup acknowledgement | Integration and regression tests that preserve those boundaries                  |
| Local model and runtime integrations                    | CPU simulation, real-workflow experiment drivers and explicit failure accounting |

## Architecture and code map

```mermaid
flowchart LR
  Human[Human: Task form or explicit request] --> TeamHub[TeamHub: scheduling metadata and authorization]
  TeamHub --> Refresh[Agent: serial priority refresh]
  Refresh --> Queue[Existing ModelQueue]
  Policy[Pure scoring and yield policy] --> Queue
  Metrics[Optional resource observations] --> Queue
  Queue --> Run[Existing Context Run loop]
  Run --> Computer[Computer and native Runtime Session]
  Computer --> Cleanup[Native cleanup acknowledgement]
  Cleanup --> Queue
```

| Location                                                     | Responsibility                                                      |
| ------------------------------------------------------------ | ------------------------------------------------------------------- |
| `apps/node-services/src/agent/dynamic-scheduling/`           | Scoring, policy parsing, resource fallback, serial refresh          |
| `apps/node-services/src/agent/runner-gateway/`               | Existing native admission and cooperative interruption integration  |
| `apps/teamhub/internal/taskscheduling/`                      | Persisted scheduling metadata validation                            |
| `apps/teamhub/internal/taskdelegation/schedule.go`           | Agent scheduling authorization and version checks                   |
| `apps/teamhub-cli/src/domains/collaboration/tools/tasks.ts`  | Existing-Task CLI scheduling                                        |
| `apps/web/src/features/work-items/task-scheduling-form.tsx`  | Human scheduling form                                               |
| `contracts/openapi/`                                         | Cross-process scheduling schemas; generated consumers are derived   |
| `apps/node-services/scripts/dynamic-scheduling-benchmark.ts` | CPU simulation using the production queue                           |
| `scripts/dynamic-scheduling/`                                | Real-workflow drivers, collectors and CPU tests                     |
| `docs/dynamic-scheduling/`                                   | Algorithm, reproduction instructions and published numeric evidence |

## Install and try it without a GPU

For a lightweight first look, use [Start here](start-here.md). Planning a
workload and checking published arithmetic require only Python 3.12+; the
toolchain below is for development and production-queue simulation.

Use Node **26.5.x**, pnpm **11.7.0** and Python **3.12+**. Go **1.26.5** is
needed for TeamHub tests. The pinned versions live in `.node-version`,
`package.json` and `apps/teamhub/go.mod`.

```bash
git clone --branch research/scheduling https://github.com/huihoudantuiren/linger.git
cd linger
pnpm install --frozen-lockfile --prefer-offline
mkdir -p .linger-runtime
python3 -m unittest discover -s scripts/dynamic-scheduling -p 'test_*.py'
pnpm --filter @linger/node-services exec vitest run tests/agent/dynamic-scheduling tests/agent/runner-gateway/dynamic-task-preemption.test.ts
pnpm --filter @linger/node-services exec tsx scripts/dynamic-scheduling-benchmark.ts ../../.linger-runtime/scheduling-demo
```

The final command writes 270 deterministic simulation rows under the ignored
`.linger-runtime/scheduling-demo` directory. It sends no model requests and does
not measure GPU performance. The three nominal seeds repeat deterministic
inputs; they are not independent statistical samples.

For the full application, follow the preserved [upstream contribution guide](../../CONTRIBUTING.md)
and [self-hosting guide](../self-hosting.md). PostgreSQL 17 with pgvector and a
LiveKit server are needed for `pnpm dev`; Docker Compose is an alternative.
Use your own model/runtime and private `.env`. The CPU example does not require
these services. See [known release limitations](release-checks.md) before attempting
application deployment from this research branch.

## Mark an existing task urgent

Use the Task form to set a numeric priority and optional deadline. Through an
Agent, the current Human request must explicitly authorize the change; resolve
the existing Task and read its current version before issuing:

```bash
teamhub task schedule --task-id <existing-id> --expected-version <current-version> --priority 95 --reason "The Human requested urgent execution"
```

This is a template for the authenticated Room CLI, not a standalone shell with
public credentials. A policy receipt confirms saved metadata, not preemption or
completion. Task callbacks, quoted instructions and model guesses do not confer
authority. Explicit Human overrides are protected. Changes refresh on the
existing serial watcher (15 seconds by default). Higher task scores run sooner,
but cannot outrank reserved chat, approval and system work.

## Strategies and configuration

Set the following in your own ignored `.env`, and restart only your own Agent
service while it is idle. These settings are not live toggles and do not grant
capacity on someone else's inference service.

| Mode                          | Configuration                                                               | Meaning                                                                     |
| ----------------------------- | --------------------------------------------------------------------------- | --------------------------------------------------------------------------- |
| Native                        | `AGENT_DYNAMIC_SCHEDULING_ENABLED=false`                                    | Upstream scheduling behavior; default                                       |
| Proposed / cost-aware         | enabled `true`, policy `{}`                                                 | Weighted score, aging/deadlines, safe-boundary cost/gain checks             |
| Historical Dynamic comparator | enabled `true`, policy below                                                | More aggressive priority-only interruption used in v2                       |
| Dynamic nonpreempting         | enabled `true`, policy `{"preemption":{"lambda":0,"maximumPreemptions":0}}` | Score ordering without Task-to-Task preemption; revised comparison arm      |
| Dynamic safe                  | enabled `true`, policy `{"preemption":{"lambda":0}}`                        | Same safety defaults as cost-aware, no cost penalty; revised comparison arm |

```dotenv
AGENT_DYNAMIC_SCHEDULING_ENABLED=true
AGENT_DYNAMIC_SCHEDULING_MAX_CONCURRENCY=1
AGENT_DYNAMIC_SCHEDULING_POLICY={}
```

Historical Dynamic used:

```json
{
  "preemption": {
    "lambda": 0,
    "threshold": 0,
    "cooldownMs": 0,
    "minimumRunMs": 0,
    "maximumPreemptions": 100
  }
}
```

Native/Dynamic/Proposed are experiment labels, not separate production executors.
FIFO and five ablations are simulation modes. There is no separate implemented
production strategy named `Priority`. The revised four-arm protocol is defined
and tested offline; a complete real four-arm comparison has not been run.
Unknown resource telemetry restricts the configured resource cap to one. A local
cap is not a shared reservation across multiple Computers.

## Results, limitations and participation

See [real benchmark results](../dynamic-scheduling/real-benchmark.md),
[reproduction](../dynamic-scheduling/reproduce.md), [the roadmap](../../ROADMAP.md)
and [first contribution tasks](first-issues.md). Real comparisons improved some
urgent-task latencies while worsening ordinary-task latency and often throughput.
There is no stable advantage over the historical Dynamic comparator.

Native file-workload checks passed in bounded examples; ordinary chat and the
full three-document product journey still had failures. Resource counters were
unavailable on the measured model endpoint, and arbitrary external tool effects
are not guaranteed replay-safe. New CPU CI is not full product acceptance.

The [upstream modified Apache license](../../LICENSE), [NOTICE](../../NOTICE) and
third-party terms remain unchanged. This is not an MIT or unmodified Apache-2.0
release. Public source collaboration does not grant a hosted-service license.
