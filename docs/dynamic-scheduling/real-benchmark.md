# Real Runtime benchmark: published research summary

This is a publication summary of the original corrected-source v2 experiment.
It is not a new benchmark run. The original report and raw evidence remain
unchanged in the development archive. [Provenance](published-data/provenance.json)
binds the public CSV files to their source hashes and records LF line-ending normalization and the column
filter applied to the attempt table.

Status: **Experimental / Research Prototype**. No stable end-to-end overall
speedup, resource-efficiency improvement or production readiness is established.

## Population and measurement method

There were 45 planned cells: three policies, three scenarios and five attempts
per combination. All 45 were attempted once; 34 passed the original native file
proof and 11 failed. Native passed 10/15, Dynamic 12/15 and Proposed 12/15. Failed
cells were not replaced. This does not mean five accepted latency samples per
combination.

The table below is the equal-weight mean of within-repeat percentage changes
`100 * (Proposed / baseline - 1)`, restricted to pairs in which both original
attempts passed. It is not a ratio of unpaired group means. Competing urgent
Tasks B and C contribute one mean per trial. Small conditional samples and
failure rates limit generalization.

### Proposed versus Native

| Scenario         | Pairs | Urgent completion time | Ordinary A completion time | Throughput | Full workflow time |
| ---------------- | ----: | ---------------------: | -------------------------: | ---------: | -----------------: |
| Queued urgent    |     2 |                -73.27% |                    +66.24% |    +21.81% |            -14.14% |
| Mixed length     |     4 |                -71.93% |                    +48.17% |     -6.78% |             +6.04% |
| Competing urgent |     2 |                -50.47% |                   +105.55% |     -9.30% |            +16.19% |

### Proposed versus historical Dynamic

| Scenario         | Pairs | Urgent completion time | Ordinary A completion time | Throughput | Full workflow time |
| ---------------- | ----: | ---------------------: | -------------------------: | ---------: | -----------------: |
| Queued urgent    |     1 |                 -5.14% |                     +0.37% |     +1.24% |             -2.76% |
| Mixed length     |     3 |                -13.04% |                     +3.66% |     -3.39% |             +4.91% |
| Competing urgent |     5 |                 +1.30% |                     +7.92% |     -6.49% |            +11.36% |

There is no stable overall advantage over Dynamic. Historical Dynamic changes
several interruption guards as well as the cost coefficient; this comparison
does not isolate the cost term. In queued urgent work, one Native sample used
51 full-workflow model requests versus 26 for Proposed. Extra callback activity
is part of the measured workflow and confounds an isolated scheduler claim.

## Definitions

- Urgent admission: priority-event request to actual native lease admission.
- Urgent completion: that event to the target Task's observed native completion.
  The authenticated priority HTTP response time is also recorded by the full
  collector; it is not a measured database commit timestamp.
- Ordinary A completion: Task A creation to its completion, including waiting.
- Task makespan: first Task creation through last Task completion. Throughput is
  three completed Tasks divided by that makespan in seconds.
- Full workflow: Human creation request through final callback quiescence. This
  includes Meta creation, result inspection/delivery and the quiet-window check.
- Fairness: ordinary-task delay and deadline misses are reported. Simulation
  also reports starvation rate; the live matrix does not establish a universal
  fairness guarantee or reserved-class starvation bound.
- Total tokens: unavailable if any attributed request lacks usage. Partial sums
  and coverage are distinct. Request counts are not GPU FLOPs or monetary cost.

## Hardware and inference conditions

The recorded host ran Ubuntu 24.04.2, two Intel Xeon Gold 5220R CPUs (96 logical
CPUs), about 503 GiB RAM and eight NVIDIA RTX 3090 GPUs with 24 GiB each. GPUs
were shared with other users; eight cards were not reserved for this experiment.
Observed host/endpoint utilization does not attribute GPU work to a Task.

The actual endpoint was llama.cpp serving
`Qwen3-30B-A3B-Instruct-2507-IQ4_NL.gguf`, temperature 0, output ceiling 1024,
with one physical model request at a time through an owned measurement proxy.
The upstream endpoint exposed five slots, which were not five allocated slots
for the experiment. Its metrics endpoint returned HTTP 501; resource-aware
admission therefore used the conservative fallback. Cache state was not flushed
or controlled. Runtime session and proxy measurements are not inference-engine
TTFT, recomputed tokens or KV-cache retention measurements.

## Failures and later attempts

The 11 v2 primary failures include wrong helper labels/paths, replacement Tasks,
interrupted commands that did not complete the required stages, and one rotated
log capture failure. A later read-only replay of that capture failure does not
turn it into a primary success. A protocol audit found Human acknowledgement-only
instructions conflicting with the System's result-read-and-attach instructions.
All primary outcomes remain visible in [attempts.csv](published-data/attempts.csv).

Revised protocol P1 failed Task creation. P2 completed files but failed content
qualification because some outputs copied a placeholder. P3 passed the bounded
three-Task/nine-stage file-and-attachment checks: 132.734 seconds and 41 calls.
The P2-to-P3 18.1% duration reduction is not a valid controlled speedup because
protocols differed and P2 failed qualification.

A later prompt optimization trial reached the declared 88 C thermal stop before
all Tasks completed. It used 30 model calls, plus six separate recovery calls.
Its completed creation phase used 8 calls versus P3's 7. The prompt variant was
reverted. It contributes no successful full-workflow performance sample.

Ordinary chat and a natural-language three-document product demonstration have
unresolved failures. Bounded file-workload acceptance is not full product E2E
acceptance. No high-load GPU experiment was rerun to prepare this publication.

## Inspect and reproduce

- [attempts.csv](published-data/attempts.csv): all 45 original outcomes.
- [trials.csv](published-data/trials.csv): the 34 accepted numeric observations.
- [paired.csv](published-data/paired.csv): individual paired changes.
- [paired-readout.csv](published-data/paired-readout.csv): paired means, SD and counts.
- [summary.csv](published-data/summary.csv): accepted group distributions.
- [Reproduction guide](reproduce.md): CPU checks first; real trials require your
  own services, authorization, resource observations and explicit budgets.

The public subset supports rechecking the reported arithmetic. Private native
records and exact server configuration are omitted, so it does not independently
prove the original executions. Do not merge the 270 deterministic simulation
rows with real-model samples, or pool different source/protocol versions.
