# Cache-priority capacity experiment protocol

Declared on 2026-11-30 before qualification. Base:
`c01a20a7e81188066390238b51186130c75bd610`.

## Question and boundary

Can the existing bounded tool/cache priority avoid recomputation when a
resumable Task competes with cold Tasks for a finite native prompt cache?
Previous two-context experiments fit in the native cache and showed no stable
combined-offload gain. This experiment changes the working-set/capacity ratio,
not the model implementation. It is a deliberately constructed capacity stress
case, not evidence that the shared personal-agent workload has this pressure.

Use the production `ModelQueue`, `RunPriority` and `watchTaskPriority` with
real CPU Qwen inference. The harness supplies Task metadata and the continuation
boundary directly; it does not run TeamHub, the Gateway transport, native Pi,
model planning or a complete Linger user workflow. Gateway identity and safe
yield semantics are covered by the existing correctness tests. This harness
does not establish live integration of backend cache residency.

The motivation agrees with [SGLang's documented prefix-aware scheduling](https://docs.sglang.io/docs/advanced_features/hyperparameter_tuning)
and the [Fairway preprint](https://arxiv.org/html/2611.02082v1): queue order can
change reuse under capacity pressure, while favoring hits can delay misses.
Neither source's gains are Linger results. No external implementation is copied.

## Fixed workload and strong baseline

Reuse the pinned engine/model and resource safeguards in the
[KV experiment](kv-offload-and-warmup.md). One CPU inference thread, one batch
thread, one slot, 1,024-token context, greedy generation and no GPU. Keep native
RAM caching **enabled in every arm**. No manual eviction, save/restore, cache
flush, artificial transfer delay or artificial tool delay is allowed.

Every fresh-server trial performs the same sequence:

1. Tokenize synthetic contexts and prepare the existing 20,000-row SQLite
   fixture outside sequence timing. Start the queue-driver process outside it.
2. A processes a 256-token reference prefix plus a short question (four output
   tokens), then a short follow-up (one token). The second response supplies
   an actual observed cache-read fraction and its original completion time.
3. Run the actual SQLite tool and one short unrelated model request. This
   represents work before the resumed Task is admitted, and displaces the
   active slot naturally. Both steps and all previous inference are charged
   to complete-sequence time in every arm.
4. Three independent cold Tasks, each with 128 prefix tokens plus a short
   question, and A's tool-result continuation become eligible together. Their
   insertion order is cold-1, cold-2, cold-3, resume-A. All semantic priorities
   are equal. Each cold Task generates one token; resume-A generates four.
5. The real queue dispatches one request at a time. Its watch timers continue
   to run while inference executes. Complete-sequence time ends when all four
   requests finish. Record common-arrival completion time for every Task.

The queue changes only order. All prompts, generated token sequences, tool
effects and request counts must match across arms. Pre-queue work is not free
warm-up, and must remain in the total-time denominator. Start-up, tokenization,
input generation and queue-driver loading are separate, identical exclusions.

| Scenario   | Native RAM cache | Runtime observations                                     |
| ---------- | ---------------: | -------------------------------------------------------- |
| pressure   |           64 MiB | Actual recent tool return and cache-read history         |
| fits-cache |          128 MiB | Same observations and workload                           |
| no-hints   |           64 MiB | Observations unavailable; same actual inference/workload |

The baseline is existing semantic scheduling with runtime adjustment disabled,
which preserves insertion order at equal scores. The candidate enables the
already implemented policy with its unchanged defaults: budget 10, tool TTL
5 seconds, cache TTL 30 seconds. Pressure-only ablations use tool observations
alone or cache history alone. Do not tune the weights after looking at times.

## Qualification, measurements and accounting

Qualification runs all eight cells once: four pressure arms (baseline,
combined, tool-only, cache-only), two fits-cache arms and two no-hints arms.
Proceed only if output/effect equality, serial admission, process cleanup and
native cache counters are valid. Check whether the capacity hypothesis actually
holds; if it does not, retain that result instead of calling it a speedup.

The measured matrix runs five paired rounds of all four pressure arms, and
three paired rounds of the two arms in each control: 32 trials, seven model
requests per trial, at most 13 generated tokens per trial. Rotate arm order
within each round, and retain every planned/failed/unrun cell. Qualification
is excluded from estimates. Stop a phase at the first failure, before a resource
limit breach, or after 1,200 seconds. No automatic retry replaces a failure.

Report complete-sequence time, queued-batch time, batch throughput (four Tasks
per queued batch), mean flow time, resume-A flow time, mean and maximum cold
Task flow time, evaluated/cached prompt tokens, tool and model service times,
queue decisions, peak owned-server RSS, output hashes and source hashes.
Use geometric means of within-round ratios with all individual ratios and
sample counts. These small samples do not establish p99, statistical significance,
or improvement on the shared GPU deployment. A shorter resumed Task is not by
itself a throughput gain. Identical ablation order is evidence against claiming
an incremental benefit from combining the signals.

All raw evidence and dependencies stay in ignored owned directories on `/home`.
Use low CPU/I/O priority and private Unix sockets. No shared-model inference,
service restart, GPU experiment, system package install or request-budget reset.
