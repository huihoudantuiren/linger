# Persistent personal agents: cache reuse and scheduling

Primary sources reviewed on 2026-12-01. This review motivates the
[controlled experiment](persistent-service-protocol.md); papers' performance
numbers are not Linger results. No third-party implementation is copied.

## What changes when an agent stays available

A personal agent is a returning session, not a series of unrelated prompts.
Stable instructions/tool definitions can be shared, a Task's conversation can
grow by appending observations, and multiple background Tasks can interleave
with interactive work. These create three distinct reuse opportunities:
deployment-wide static prefixes, within-Task conversation prefixes, and
continuations after tools. Human think time, tool delay, session termination,
context compaction and model changes give these contexts different lifetimes.

**Potential reuse, an observed previous hit, current residency and useful saved
work are different quantities.** A cache hit can still require a costly restore;
an already resident prefix leaves no repeated prefill for a new policy to remove.
A high hit fraction can coexist with high queueing or decode latency. Conversely,
a small number of evicted long prefixes can dominate time despite a high global
hit fraction. Measure by Task and turn as well as in aggregate.

## Academic evidence and limits

| Primary source                                                                                     | Mechanism relevant to a persistent agent                                                                                  | Applicability boundary                                                                                                                                                                |
| -------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [Pensieve, 2024 revision](https://arxiv.org/abs/2312.05516v3)                                      | Maintains conversation state across requests using GPU/CPU cache tiers.                                                   | Establishes why returning conversations differ from stateless serving; historical comparisons do not replace a current native-cache baseline.                                         |
| [InferCept, ICML 2024](https://proceedings.mlr.press/v235/abhyankar24a.html)                       | Manages model interruptions around external tools and interactions.                                                       | The useful object is interrupted inference state. Task ordering without engine cooperation does not implement GPU retention or offload.                                               |
| [Preble, 2024 revision](https://arxiv.org/abs/2407.00023v2)                                        | Jointly considers prefix reuse and load when routing across serving instances.                                            | Relevant if the personal agent uses several workers; routing to a warm worker must be weighed against that worker's queue. The current experiment has one worker.                     |
| [KVFlow, 2025](https://arxiv.org/html/2507.07400v1)                                                | Workflow dependencies estimate next use; cache-node eviction and prefetch exploit that information.                       | Requires workflow visibility and backend cache control. A predictable graph is stronger information than an arbitrary future user message.                                            |
| [Continuum, September 2026 revision](https://arxiv.org/html/2511.02230v7)                          | Uses bounded retention TTL and program continuity, accounting for restore/prefill cost, queue delay and memory occupancy. | Long or failed tools must not pin memory indefinitely. Finite multi-turn jobs can benefit from earlier completion; indefinite personal sessions need additional fairness constraints. |
| [EfficientAgent, September 2026 preprint](https://arxiv.org/html/2609.33762v1)                     | Relates offload benefit to reusable working-set survival, tier size and transfer/computation balance.                     | Fast transfers alone are insufficient if state is evicted before return. A host tier can add traffic without saving computation when GPU reuse already works.                         |
| [Prefix Reuse and Latency Constraints, November 2026 revision](https://arxiv.org/abs/2502.04677v4) | Studies the conflict between prefix-oriented scheduling and request latency; proposes bounded grouping with k-LPM.        | Maximizing cache locality is not equivalent to minimizing every Task's wait. This experiment uses the existing Linger policy, not a k-LPM implementation.                             |

Our synthesis is to measure the _reuse working set_: the distinct contexts that
compete during the interval before a Task returns. A resident long-lived session
can already be cheap. Many interleaved sessions, growing histories or one-off
background contexts can turn the same service into repeated prefill. Native
cache capacity, identity stability and admission order are separate variables.
Uniformly moving every context to disk is not the first intervention to try.

## Industrial mechanisms to compare against

| Official source                                                                                                                              | Available mechanism or stated direction                                                                                                                                       | Consequence for Linger                                                                                                                                                  |
| -------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [vLLM automatic prefix caching](https://docs.vllm.ai/en/latest/features/automatic_prefix_caching/)                                           | Reuses matching prefix state across requests.                                                                                                                                 | Keep caching on in both arms and measure remaining computed inputs. Decode and application overhead remain separate.                                                    |
| [SGLang session-aware cache](https://docs.sglang.io/docs/advanced_features/session_radix_cache)                                              | Session references prefer retaining reusable state; references are soft protection, not pins. Full prompts are still required.                                                | Session identity and close/cancel lifecycle are useful backend hints; an application-level Session ID alone does not activate this feature on another engine.           |
| [SGLang eviction policies](https://docs.sglang.io/docs/advanced_features/radix_eviction_policy)                                              | LRU, frequency/protected-segment and priority policies address different access patterns.                                                                                     | Repeated personal prefixes versus one-off background traffic warrant a native protected-cache baseline before inventing a new replacement policy.                       |
| [SGLang HiCache](https://docs.sglang.io/docs/advanced_features/hicache_best_practices)                                                       | Device, per-instance host, and optional shared storage tiers, with explicit budgets and write/prefetch policies.                                                              | RAM available on the machine is not automatically the usable cache tier. Compare effective configured capacity and actual restore traffic.                              |
| [TensorRT-LLM retention and events](https://developer.nvidia.com/blog/introducing-new-kv-cache-reuse-optimizations-in-nvidia-tensorrt-llm/)  | Token-range retention priorities/durations and cache lifecycle events expose backend controls.                                                                                | Queue priority and retention priority are distinct. Event views can be stale; verify misses rather than assume residency from historical hits.                          |
| [Dynamo agentic inference, April 2026](https://developer.nvidia.com/blog/full-stack-optimizations-for-agentic-inference-with-nvidia-dynamo/) | Describes agent hints, cache-aware placement, tiered storage and lifecycle-sensitive retention. Some prefetch/distributed-retention integration is described as ongoing work. | Repeated read-heavy agent traffic is an industrial target. Confirm exact engine/version capabilities instead of treating every described API as installed or completed. |

No engine switch, new GPU service or claimed implementation of these systems is
part of this experiment. Avoid comparing a cache-aware policy only against a
cache-disabled engine or importing paper gains into this fork's README.

## What this checkout already has

Upstream Linger already separates static instruction prefixes from dynamic
tails in [the prompt recipes](../../apps/node-services/src/agent/prompt/meta-instructions.ts)
and [renders shared variants](../../apps/node-services/src/agent/prompt/static-prefixes.ts).
Its PolyStrata warm-up is upstream work. These are not new fork contributions.
Stable prefix layout is therefore an existing design to preserve, not a missing
feature inferred from the project name.

The fork's [runtime policy](tool-kv-priority.md) uses genuine tool events and
reported cache-read history. It changes queue scores with a five-second tool
hint and a thirty-second cache hint; neither pins KV. Identity checks retain
signals only for the corresponding Run/model/Session. It lacks a backend
residency/eviction feed, byte-budget control and measured restore cost. Its
default four-hour starvation threshold is not an interactive-latency target.
The present bounded experiment cannot validate day-long fairness.

The earlier [30B trace audit](kv-offload-and-warmup.md#cache-counters-from-the-historical-30b-qualification)
already reported 93.2% token-weighted reuse among responses with usage. This is
one scripted workload, with two unknown responses, not a representative personal
usage distribution. The previous 64 MiB ordering result used a finite burst
with cold contenders; it does not establish that returning, mostly warm Tasks
have the same benefit.

## Technical route selected for this experiment

1. Keep the model and production queue alive across dependent calls. Admit a
   continuation only after its actual tool completes, while other work can run.
2. Preserve exact append-only history and include a separate changing-prefix
   counterexample. Do not assume semantic similarity permits exact KV reuse.
3. Compare unchanged runtime priority with production semantic priority and
   aging, with native caching enabled in both arms, at generous and constrained
   budgets. Include longer tool delays and all first cold calls in the time
   boundary. FIFO applies only when queue scores tie.
4. Reconcile actual cache/computation counters with the exact same generated
   work and tools; expose first-response waiting and Task completion separately.
5. Use results to decide whether a subsequent change should target admission,
   cache retention, prompt identity or unrelated overhead. Do not tune weights
   on a handful of favorable samples.

A follow-up backend integration would need namespace/model/tokenizer identity,
bounded retention, observable eviction, cancellation and an interactive waiting
budget. Predictive prefetch should be considered only after measured demand
restores justify its bandwidth and false-prediction costs. These are proposed
requirements, not implemented capabilities or promised speedups.
