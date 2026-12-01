# Mixed service: cache budget and runtime priority

**Increasing native RAM cache from 64 to 128 MiB changed complete-service time
by -27.05% with semantic scheduling and
-26.56% with the existing runtime hints.**
These are two paired CPU rounds of the same bounded mixed workload. The change
spends additional cache memory; it is a configuration improvement, not a new
scheduler or a stable end-to-end production speedup.

## Measured conditions

Both capacities use the [same four-Task workload](service-scenario.md), actual
dependent generation and tools, one CPU inference thread and the same pinned
Qwen3-0.6B Q8_0 model. All conditions explicitly disable Flash Attention.
The [protocol](service-cache-tuning-protocol.md) was fixed before measurement.
Generated tokens, tool effects and initial fixture identity match across every
arm, capacity and round. Qualification is excluded from the table below.

| Cache   | Policy                   | Median complete time | Calls/s | Computed inputs | Maximum Task first response | Model peak RSS |
| ------- | ------------------------ | -------------------: | ------: | --------------: | --------------------------: | -------------: |
| 64 MiB  | Semantic + aging         |             52.283 s |   0.230 |            2592 |                    11.443 s |      862.8 MiB |
| 64 MiB  | Runtime tool/cache hints |             48.819 s |   0.246 |            2333 |                    24.044 s |      863.8 MiB |
| 128 MiB | Semantic + aging         |             38.142 s |   0.315 |            1807 |                    11.686 s |      935.7 MiB |
| 128 MiB | Runtime tool/cache hints |             35.853 s |   0.335 |            1676 |                    17.192 s |      934.6 MiB |

Values are medians of two measured cells per condition. Throughput is twelve
completed calls divided by complete-service time, not a separate saturation
test. RSS is the model server's peak, excluding Node/Python and filesystem
cache. All first-response times are measured from each Task's scheduled arrival.

## What the extra cache buys

This comparison holds the scheduling policy and workload fixed and increases
the configured native RAM state budget by 64 MiB. It does not compare a
cache-enabled engine against a cache-disabled baseline.

| Fixed policy             | Complete time change (pair range) | Throughput | Computed inputs | Maximum first response | Change in median peak RSS |
| ------------------------ | --------------------------------: | ---------: | --------------: | ---------------------: | ------------------------: |
| Semantic + aging         |      -27.05% (-27.77% to -26.33%) |    +37.09% |         -30.29% |                 +2.12% |                 +72.9 MiB |
| Runtime tool/cache hints |      -26.56% (-27.04% to -26.08%) |    +36.16% |         -28.16% |                -28.49% |                 +70.8 MiB |

The 64 MiB logs repeatedly evict stored conversation state. The larger budget
reduces recomputation while retaining the changing-prefix Task as a difficult
case. It does not remove every miss, make changing prefixes reusable, or prove
that an automatic capacity controller has been implemented. The new
[128 MiB configuration](../../scripts/dynamic-scheduling/scenarios/personal-agent-mixed-128m.json)
differs only in scenario name and cache budget from the original configuration.

## What runtime priority adds at the same capacity

These are separate comparisons: the existing runtime tool/cache adjustment
against semantic priority and aging at equal cache capacity. Production policy
code, adjustment weights and starvation bounds are unchanged.

| Equal cache | Complete time | Throughput | Mean Task completion | Maximum first response | Maximum queue wait |
| ----------- | ------------: | ---------: | -------------------: | ---------------------: | -----------------: |
| 64 MiB      |        -6.63% |     +7.10% |              -21.22% |               +110.11% |            +13.17% |
| 128 MiB     |        -5.99% |     +6.37% |              -34.19% |                +47.13% |            -31.82% |

Queue ordering still redistributes latency between Tasks. Inspect the
[per-Task measurements](service-cache-tuning/tasks.csv), not just the average
or makespan. These are finite Task-class jobs; no reserved interactive chat
lane, day-long fairness or streaming TTFT is measured.

Percentage changes are geometric means of within-round ratios. Two pairs
provide only a small exploratory range, not a significance claim. Capacity
order and arm order alternate as declared. Shared-host timing noise remains.

## Output equality: the preceding failure remains failed

The [original qualification](service-scenario-qualification.md) is preserved
with its output mismatch. A new fixed-input probe reproduced the difference
without the scheduling queue: adding a preceding shared-prefix request changed
the target reply under automatic attention. Disabling weight repacking did not
resolve that probe. With Flash Attention disabled, both histories produced
`[330, 5501]` and the same reported target-token probabilities.

The [diagnostic observations](service-cache-tuning/diagnostic-observations.json)
and [synthetic token inputs](service-cache-tuning/diagnostic-inputs.json) retain
the comparison. Each cold sequence is `follow-0`, `interposed`, `follow-1`;
the shared sequence prepends `mail-0`. Each request uses the same pinned CPU
engine, a fresh server per sequence, 64 MiB native cache, two output tokens,
`temperature=0`, `seed=0`, `cache_prompt=true`, `return_tokens=true` and
`n_probs=10`. The no-flash/no-repack probes add only `--flash-attn off` or
`--no-repack` respectively. These are fixed-input diagnostics, not replayed
or substituted outputs in the measured closed-loop service.

The new measured matrix uses `--flash-attn off` in every condition and retains
the exact-output guard. This restores comparability for these tested inputs;
it is not a general deterministic-engine guarantee or a kernel-level root-cause
proof. Do not compare these times directly with the earlier automatic-attention
run or interpret disabling Flash Attention itself as a measured speedup.

## Attempts, resources and evidence

| Phase                 | Planned cells |      Passed |             Failed | Not run | Model calls |
| --------------------- | ------------: | ----------: | -----------------: | ------: | ----------: |
| Fixed-input diagnosis |             6 | 6 completed | 0 process failures |       0 |          21 |
| Qualification         |             4 |           4 |                  0 |       0 |          48 |
| Measured              |             8 |           8 |                  0 |       0 |          96 |

The diagnosis intentionally observed output differences; completed diagnostics
are not passing performance samples. Total new inference work was 165 calls
and 294 generated tokens, with 96 tools across qualification and measurement.
No retry, replacement, shared endpoint or GPU was used. Owned model/queue
processes exited after each cell. The earlier failed experiment is separate.

During the main cells, free root space stayed above 3.860 GiB,
work space above 849.9 GiB and available RAM above
427.5 GiB. One-minute load ranged from
1.66 to 15.33 on 96 logical CPUs.
Admission waited through external root-disk disturbances with models stopped;
it never paused timed work. The host, pinned artifacts and all resource ranges
are in the [manifest](service-cache-tuning/manifest.json).

- [Measured trial metrics](service-cache-tuning/measured-trials.csv)
- [Qualification metrics, excluded from comparisons](service-cache-tuning/qualification-trials.csv)
- [Every paired comparison and its two ratios](service-cache-tuning/comparisons.csv)
- [Requests](service-cache-tuning/requests.csv), [tools](service-cache-tuning/tools.csv) and [generated work](service-cache-tuning/work.json)
- [Source/raw provenance](service-cache-tuning/manifest.json) and [public file checksums](service-cache-tuning/SHA256SUMS)

Raw operational records and exact source snapshots remain in ignored local
storage. Public extracts contain synthetic numeric data and hashes, not the
full raw archive. Historical benchmark data and production source are unchanged.

## Reproduction and checks

Use the [owned CPU instructions](service-scenario.md#run-an-owned-cpu-qualification)
with the original configuration or the new 128 MiB configuration. Add
`--flash-attn off` to both `plan` and `run`. Qualify both capacities first and
require generated-work equality across them. For measurement use
`--phase measured --rounds 2` with fresh evidence directories; the ordinary
planner alternates arm order. The protocol defines capacity order for the
combined comparison. The analyzer records and verifies the attention setting.

145 Python tests and the selected repository checks passed, including 506
script tests with four existing conditional skips. Tests verify that the
attention mode reaches the owned CPU process and that mismatched settings
cannot enter a comparison. Reanalysis preserves the historical 24-cell CSVs
byte for byte and continues to exclude the original failed pair. No production
algorithm, upstream attribution or license was changed. These local checks do
not claim that the repository's previously documented broader CI issues are fixed.
