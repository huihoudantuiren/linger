# Mixed service: attention diagnosis and cache-budget experiment

This protocol follows the failed [first qualification](service-scenario-qualification.md).
Old attempts remain failed. It changes no production scheduler, weights or
model. All inference is opt-in, single-threaded CPU work on owned processes.

## Diagnosis before measurement

The pinned [llama.cpp server documentation](https://github.com/ggml-org/llama.cpp/blob/b12774/tools/server/README.md)
states that prefix reuse can change numerical results across batch shapes.
[Thinking Machines' analysis](https://thinkingmachines.ai/blog/defeating-nondeterminism-in-llm-inference/)
explains why greedy sampling alone does not guarantee identical outputs.
[An open CPU implementation proposal](https://github.com/ggml-org/llama.cpp/pull/31504)
also distinguishes kernel batch invariance from a fixed seed; it is not an
installed fix or proof of the cause on this backend.

A fixed-input probe replayed the original synthetic `follow-up` inputs with
and without a preceding shared-prefix request. The same calendar continuation
was interposed before the target continuation. Three declared settings were
tested: defaults, Flash Attention disabled, and weight repacking disabled.
The probe used 21 calls and 42 generated tokens. Default and no-repack modes
reproduced the output difference; disabling Flash Attention yielded identical
target outputs in this limited probe. The requests were fixed diagnostic
inputs, not an end-to-end performance workload or substituted benchmark output.
This isolates a cache-history sensitivity under the tested attention mode,
not the exact faulty kernel or a universal determinism guarantee.

## Selected optimization and controls

The four Tasks can retain more state than the original 64 MiB native cache.
Its logs repeatedly evict conversation state, while substantial host memory is
available. Test **64 versus 128 MiB of native RAM cache**, with every workload
variable held fixed. This trades cache memory for less recomputation; any gain
is resource tuning, not a new scheduling-algorithm gain or free acceleration.

At each capacity compare the existing semantic priority/aging policy with the
existing runtime tool/cache adjustments. Both keep native caching enabled.
All four conditions explicitly disable Flash Attention. Production priorities,
tool waits, staggered arrivals, generated-output limits and changing-prefix
Task remain unchanged. The included 128 MiB configuration differs only in
its scenario name and cache budget. Do not select another workload on failure.

1. Run one qualification pair at each capacity: four cells, 48 calls.
2. Require exact generated tokens, tool effects and fixture identity across
   both arms and capacities before measurement. Stop on any failure.
3. Run two declared measured rounds at each capacity: eight cells, 96 calls.
   Alternate arm order within each capacity and capacity order across rounds.
   The 128 MiB capacity runs first in measured round zero, 64 MiB in round one.
4. Keep every failed or unrun cell. No retry, replacement or pooling of
   qualification/diagnostic observations into measured results.

Maximum including completed diagnosis: **165 calls and 294 generated tokens**.
The main experiment has 144 calls and 252 generated-token ceiling. A measured
round has 12 calls per condition and 21 generated tokens at most per condition.
Two pairs provide an exploratory range, not statistical significance.

## Measurements and resource boundaries

Use complete-service makespan, completed-call throughput, computed input tokens,
continuation cache fraction, per-Task first response and completion, maximum
queue wait, driver admission lag and server peak RSS. Task latency starts at
scheduled arrival. Cold calls, tool waits, queueing and scheduled idle time are
included; startup and fixture tokenization are separately recorded. Compare
within-round ratios, and show actual cache-memory cost alongside improvements.

Changing capacity can alter queue timing and aging even under identical policy.
Cache-budget and runtime-policy effects are separate comparisons. The native
changing-prefix Task is retained as a difficult case. There is no full
TeamHub/Pi workflow, GPU, indefinitely arriving traffic, long decoding,
streaming TTFT, or application-level correctness claim here.

The existing per-request guards remain root free at least 1 GiB, work free at
least 5 GiB, available RAM at least 8 GiB and load at most half the logical
CPUs. A cell has a 180-second limit. New cells require at least 3 GiB free on
root and a suitable window after observed external disk recovery; waits occur
only between cells. The launch controller is bounded to 1,800 seconds and
never changes other services. No GPU or shared model service is used.

Freeze workload, driver, protocol, attention setting, model and executable
hashes before launch. Raw logs stay in ignored runtime storage; publish
numeric extracts, all denominators and source/raw hashes. The original
64 MiB/automatic-attention failure remains a distinct historical experiment.
