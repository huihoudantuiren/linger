# Preregistered native tool-granularity experiment

Date: 2026-11-30. Base commit: `76a09a905092838f0c4e1633d2c69ed5beeaf929`.
This protocol was written before the measured matrix. It follows the
[real Pi admission proof](pi-request-admission.md). All inference responses
are scripted CPU fixtures. No shared model or GPU is used.

## Question and baselines

Can existing tool batching or overlapping independent workflows improve
completion time once actual native Runtime overhead and real tool execution
replace artificial tool waits? The pinned Pi already supports parallel
same-turn tool calls; that upstream capability is a required strong baseline,
not a new contribution of this fork.

| Arm          | Concurrent workflows | Tool calls per model turn                              |
| ------------ | -------------------: | ------------------------------------------------------ |
| serial-turns |                    1 | One                                                    |
| overlap-two  |                    2 | One per workflow                                       |
| native-batch |                    1 | Up to two independent calls using existing Pi behavior |

All arms share a physical fake-model gate of one. At most two tool processes
run concurrently. No preemption, priority weights, future placeholders or
production scheduling configuration change. The combined two-workflow plus
batched-tools arm is outside scope because it would need a separate tool
resource bound. No claim of strict FIFO fairness is made for the test gate.

## Fixed workloads

Each trial has two independent workflows, A and B, ready at time zero, in
separate private workspaces. Neither workflow is urgent.

- **independent-sqlite:** two independent Python tools parse a fixed 20,000-row
  JSONL input and create separate SQLite databases containing 10,000 rows
  each. They commit, query count and sum, then write exclusive JSON effects.
  A third tool merges their results. Batching may issue the first two tools
  together; the merge must wait for both.
- **dependent-sqlite:** identical data operations, but the right-hand tool
  requires the committed left-hand result. All arms preserve this dependency;
  native-batch cannot combine these stages.
- **model-only:** one scripted response per workflow, no tools. This controls
  for native dispatch overhead and spreading model service across workflows.

Tools do actual local data processing, with no sleeps, barriers, external
services or artificial response delays. Input creation occurs before timing;
the fresh files are already in the filesystem cache. This is not a cold-storage
benchmark. The selected dataset is bounded and is not enlarged after looking
at the results to create a desired speedup.

Fake model service is **0 or 80 ms per request**, explicitly synthetic and not
calibrated to the shared Qwen deployment. Every response is deterministic and
all tool plans are provided by the fixture. This does not evaluate a model's
ability to discover parallelism or maintain accuracy with asynchronous tools.

Two Pi processes are prepared using the existing Native Runtime before every
timed trial. All arms pay this preparation; report it separately. Assert that
timed Operations reuse their prepared processes. The main interval starts
before dispatching A and B and ends when both native Outcomes are available.
Both flow times are relative to this common arrival time, including B's
admission wait in the serial arms. Process cleanup and output verification
follow timing. This is a warm Runtime comparison, not a cold-start speedup.

## Matrix, validation and reporting

Run one qualification round separately, with Go's race detector. Then run
six measured rounds without the race detector: 3 workloads x 2 fake-model
durations x 3 arms x 6 rounds = **108 trials / 216 workflows**. Rotate arm
order by round, with each arm first twice. Do not retry a failed cell under the
same identity or substitute qualification samples into measured statistics.

Expected complete-matrix counts are 624 fake backend requests and 432 real
tool calls. Each workflow uses four model requests in a per-tool SQLite
trajectory, three for independent native batching, four for dependent native
batching, and one in the model-only control.

Validate exact request counts, native outcomes, process reuse, tool success,
exclusive output effects, output hashes and dependency order. Preserve every
attempt and stop the matrix on the first failure. Report failed/incomplete
cells explicitly rather than computing a successful-only headline result.

For each cell report batch time, both arrival-relative flow times, mean flow
time, two completed workflows per batch time, fake model service time, tool
dispatch-to-result intervals, tool-process CPU time and peak backend/tool
concurrency. Distinguish time saved by fewer model turns from overlap at equal
request counts. Publish paired changes, observed ranges and the sample size.
Six local repeats do not establish generalization or a production SLO.

## Resource and evidence limits

Use an owned temporary directory on `/home`, `nice`, at most two active
workflows/tools, `GOMAXPROCS=2` and Go build parallelism two. Run checks
sequentially. Before each trial, record available root/workspace disk space,
available host memory and load. Stop before new work if the workspace has less
than 5 GiB free, root has less than 256 MiB free, available memory is below
2 GiB, or one-minute load exceeds 80% of logical CPUs. These are experiment
stop conditions, not a production resource scheduler.

Retain raw rows and copied canonical effects in a fresh ignored output
directory. Publish only reviewed numeric rows, source hashes, input/output
hashes, dependency versions and statistical summaries. Do not publish host
credentials, original private traces or third-party paper/code copies.
