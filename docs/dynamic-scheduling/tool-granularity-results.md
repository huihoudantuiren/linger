# Native tool granularity: results and limits

Measured on 2026-11-30, following the [tool literature review](tool-related-work.md).
**These are real Native Runtime/Pi and SQLite executions with scripted model
responses. They are not real-LLM or complete Linger workflow speedups.** No
production scheduler, shared model, GPU, upstream attribution or license changed.

The main finding is conditional: when model service dominates, avoiding
unnecessary model turns helped more than overlapping two workflows. The
parallel tool execution used here already exists in upstream Pi; this fork's
contribution is the controlled comparison, instrumentation and counterexamples.

## Slower-model sensitivity

The separately declared [supplement](tool-granularity-slow-model-protocol.md)
uses a fixed 2,000 ms CPU timer per fake model request. All **27 planned trials
passed**, with three paired rounds per comparison, 156 fake backend requests
and 108 actual tool invocations. All requests remained serial at the backend.

Each batch contains two workflows ready at the same time. Changes are geometric
means of within-round ratios against `serial-turns`, not ratios of the displayed
medians. Throughput is two completed workflows divided by batch duration;
mean flow time averages both workflows' completion times from their common
arrival, including admission waiting. Negative time changes mean faster.

| Workload          | Execution                | Median batch | Batch time change | Throughput change | Mean flow time change |
| ----------------- | ------------------------ | -----------: | ----------------: | ----------------: | --------------------: |
| Independent tools | Serial turns             |     16.984 s |          Baseline |          Baseline |              Baseline |
| Independent tools | Overlap two workflows    |     16.153 s |            -4.94% |            +5.19% |               +18.87% |
| Independent tools | Existing native batching |     12.708 s |           -25.23% |           +33.74% |               -25.21% |
| Dependent tools   | Serial turns             |     17.004 s |          Baseline |          Baseline |              Baseline |
| Dependent tools   | Overlap two workflows    |     16.146 s |            -5.04% |            +5.31% |               +18.70% |
| Dependent tools   | Existing native batching |     16.976 s |            -0.10% |            +0.10% |                -0.13% |
| No tools          | Serial turns             |      4.213 s |          Baseline |          Baseline |              Baseline |
| No tools          | Overlap two workflows    |      4.109 s |            -2.49% |            +2.55% |                -1.71% |
| No tools          | Existing native batching |      4.228 s |            +0.14% |            -0.14% |                +0.24% |

Independent batching reduces model requests from **eight to six per batch**,
with the same six tools and identical committed outputs. The two removed
two-second services explain most of the roughly 4.3-second reduction. The
observed paired batch reductions range from 25.18% to 25.33%; that range is
descriptive, not a confidence interval or a guarantee.

Overlapping workflows retains eight requests. In the independent case, about
593 ms of tool intervals overlap model service, but the batch is still mostly
occupied by roughly 16 seconds of serial model work. The modest throughput
gain comes with worse mean flow time: the model slot alternates between two
unfinished workflows instead of finishing one earlier. Neither workflow is
urgent, and this comparison establishes no general fairness or starvation result.

The dependent control cannot remove a model turn under the supplied plan, and
batching has essentially no effect. Dependencies are enforced by reading the
preceding committed output; the final merge requires both results.

## Primary matrix and resource stop

The [primary protocol](tool-granularity-protocol.md) prescribed 108 trials
with 0 or 80 ms fake service and six rotating rounds. **97 were attempted:
96 passed, one stopped before dispatch, and 11 were not run.** The resource
guard observed only 0.1467 GiB of free root-filesystem space on the stopped
attempt. Its raw row remains in the evidence. No failed cell was replaced
or retried, and the incomplete matrix is not reported as a full pass.

The following paired estimates describe completed observations only. Independent
tool comparisons have six pairs; the dependent and no-tool controls have five.
The [trial table](tool-granularity/primary-trials.csv) also retains the failed
and unrun cells, and the [summary](tool-granularity/primary-summary.csv) includes
the denominator for every comparison.

| Workload          | Fake service | Overlap-two batch change | Native-batch batch change | Pairs per comparison |
| ----------------- | -----------: | -----------------------: | ------------------------: | -------------------: |
| Independent tools |         0 ms |                  -49.04% |                   -27.38% |                    6 |
| Independent tools |        80 ms |                  -44.97% |                   -27.18% |                    6 |
| Dependent tools   |         0 ms |                  -50.16% |                    -2.71% |                    5 |
| Dependent tools   |        80 ms |                  -45.25% |                    -0.56% |                    5 |
| No tools          |         0 ms |                  -50.32% |                    -0.06% |                    5 |
| No tools          |        80 ms |                  -29.33% |                    +3.27% |                    5 |

The roughly 50% improvement even **without tools** is a counterexample to
attributing these large percentages to tool-wait overlap. Two Pi processes
were prepared before every trial, but their first provider request still had
native/client/transport overhead. Preparation is not steady-state provider
warmup. The slower-model supplement was declared after qualification exposed
this issue, before running that supplement; it does not replace the primary
matrix or remove its resource failure.

## Execution and measurement boundary

- The existing Go `Open("pi", ...)` / `Start(...)` path, pinned Pi 1.5.2 and
  managed extension execute the tools. Each workflow has a private home,
  workspace and SQLite files. No alternate production Runtime was introduced.
- Each tool workload parses a fixed 20,000-row JSONL input, inserts two
  independent 10,000-row SQLite tables, commits and queries them, then merges
  exact JSON effects. Tools contain no sleeps or artificial I/O delays. Inputs
  are generated before timing and already cached; this is not cold-storage I/O.
- Model responses and dependency graphs are supplied by the fixture. The
  experiment does not measure model planning, token generation, accuracy,
  context length, inference batching or KV-cache behavior.
- The batch clock ends after both native Outcomes. All arms prepare two Pi
  processes outside that clock; preparation medians in the slower supplement
  are about 1.12-1.17 seconds. Resident cleanup and exact output validation
  occur afterward. This is neither cold-start nor user-visible delivery latency.
- Model intervals are observed inside the fake backend. Tool intervals run
  from native tool-call to tool-result events, including dispatch overhead.
  `other_ms` is the remaining interval, not an isolated scheduler cost. The
  analyzer partitions overlaps instead of adding concurrent durations.
- Tool CPU measurements cover the Python tool body after interpreter/import
  startup. Maximum RSS is the largest individual tool-process high-water mark,
  not total host or Runtime memory. Exact output bytes and hashes are checked.
- The test-only request gate reuses the prior [admission proof](pi-request-admission.md).
  Its explicit backend stop trailer is not a standard inference API contract;
  these tests cannot be redirected to an ordinary live endpoint as a deployable
  admission layer.

The host was Ubuntu 24.04.2 LTS, kernel 6.8.0-136-generic, with two Intel Xeon
Gold 5220R CPUs, 48 physical cores and 96 logical CPUs. Versions were Node
26.5.0, Go 1.26.0, Python 3.12.8 and Pi 1.5.2. Runs used low CPU/I/O priority,
`GOMAXPROCS=2`, build parallelism two, at most two workflows/tools and one fake
model request. Before each trial the harness checked free disk, available
memory and load. Temporary files were on `/home`. No shared model requests or
GPU experiments ran. The root filesystem recovered before the supplement;
three stable free-space observations were retained before it started.

## Evidence and reproduction

The [provenance manifest](tool-granularity/provenance.json) binds source files,
dependency lockfiles, input bytes, raw-run logs and published numeric files.
Reviewed [primary](tool-granularity/primary-trials.csv) and
[supplement](tool-granularity/slow-trials.csv) rows are public, as are the
[supplement summary](tool-granularity/slow-summary.csv) and both count manifests.
Raw `trial.json` records, copied effects and logs remain in the ignored
`.linger-runtime/tool-granularity-review/` directory. A log hash is a local
provenance check, not independent access to a full execution archive.

The first qualification attempt failed because the harness incorrectly checked
`Outcome.Parked` on a regular resident completion. That field denotes preparation.
Validation was corrected to check process reuse, exit flags and confirmed
resident cleanup. No production code changed. A fresh qualification then passed
all **18 cases with Go's race detector**; neither qualification contributes
performance samples. All attempts remain in the manifest.

To rerun, install this checkout's pinned dependencies and use Linux, Python
with SQLite, and the declared Node/Go toolchains. Choose a short, task-owned
temporary path on a filesystem with sufficient space. From the repository root:

```bash
pnpm install --frozen-lockfile --prefer-offline
mkdir -p .linger-runtime
tool_run=$(mktemp -d "$PWD/.linger-runtime/tool-rerun.XXXXXX")
# Choose an owned parent on a sufficiently large filesystem; keep the path short.
tool_tmp=$(mktemp -d "$HOME/tg-XXXXXX")
export TMPDIR="$tool_tmp" GOTMPDIR="$tool_tmp" GOMAXPROCS=2 GOFLAGS=-p=2
cd apps/computer/local-daemon
nice -n 10 ionice -c 3 bash ../run-test.sh \
  go test -race -tags pi_integration,pi_tool_benchmark ./internal/provider/native \
  -run '^TestPiToolGranularity$' -count=1 -timeout=8m -v \
  -tool-granularity-rounds=1 -tool-granularity-output="$tool_run/qualification"
nice -n 10 ionice -c 3 bash ../run-test.sh \
  go test -tags pi_integration,pi_tool_benchmark ./internal/provider/native \
  -run '^TestPiToolGranularity$' -count=1 -timeout=20m -v \
  -tool-granularity-rounds=6 -tool-granularity-output="$tool_run/measured"
nice -n 10 ionice -c 3 bash ../run-test.sh \
  go test -tags pi_integration,pi_tool_benchmark ./internal/provider/native \
  -run '^TestPiToolGranularitySlowModel$' -count=1 -timeout=12m -v \
  -tool-granularity-rounds=3 -tool-granularity-output="$tool_run/slow-model"
```

Run phases separately and inspect each outcome and resource snapshot before
continuing. Every output directory must be fresh. The normal Computer launcher
requires `unshare` and `tini`; the development host lacked `tini`, so these focused,
owned-process experiments ran the exact Go selections directly on the host.
They do not claim namespace isolation. The full gate must retain its normal
launcher. Do not disable it to make broader checks pass.

From the repository root, analyze a completed run:

```bash
python3 scripts/dynamic-scheduling/summarize-tool-granularity.py \
  --run "$tool_run/slow-model" --output "$tool_run/slow-summary"
python3 -m unittest discover -s scripts/dynamic-scheduling -p 'test_*.py'
```

The analyzer rejects incomplete matrices by default. For an interrupted run,
`--allow-incomplete` explicitly retains failed/unrun cells and labels summaries
as completed observations; it does not repair or fill them. Keep temporary
directories until all owned processes finish, and preserve evidence separately
before removing only the temporary directory you created.

## Verification record

- The final qualification passed 18 cases with `-race`; tagged `go vet` passed.
  All 107 scheduling Python tests passed, including eight analyzer tests for
  incomplete evidence, interval bounds, concurrency and output verification.
- `make check BASE=76a09a905092838f0c4e1633d2c69ed5beeaf929` passed environment
  inventory, changed-file formatting, English-only and document-link checks.
  Desktop passed 803 tests with six existing skips, 33 packaging Python tests,
  and its daemon builds. Repository scripts passed 494 tests with four existing
  skips. Node Services passed typecheck, lint and 3,047 tests with 52 existing
  skips. No test was disabled for this experiment.
- Computer typecheck and lint passed. Its normal process-test launcher then
  refused to start because `tini` was unavailable. **The complete `make check`
  did not pass.** Subsequent Computer Go/gateway checks were not reached, and
  no GitHub CI run is claimed. The focused native experiment and tagged vet do
  not substitute for that missing gate.
- Public file/source/log hashes, exact effects and numeric recomputation were
  checked locally. The staged diff passed whitespace and targeted secret/path/
  large-file checks. The largest new file is under 40 KiB. Original private
  benchmark records, production scheduling files, LICENSE and NOTICE remain
  unchanged.

## What to investigate next

This fixture establishes a bottleneck mismatch, not that tools are unimportant
in real use. It contains short local data tools, two workflows and one serial
model slot. It does not establish the frequency of long build, network or
retrieval tools, natural contention, urgent arrivals, or deadlines in Linger.

The next useful real-model comparison is a fixed task with independently
checkable results: existing native parallel tool calling versus an explicitly
batched plan, measuring successful completion, actual model turns, tokens and
both task latencies. First determine how often the baseline already batches
correctly; if it does, the gain demonstrated here may already be available.
Only add workflow overlap where measured tool/model intervals leave meaningful
unused capacity, and retain the mean-flow-time tradeoff in acceptance criteria.
Any live run needs a qualified owned backend and a declared remaining request
budget; these CPU results do not authorize bypassing those constraints.

No new production optimization has been delivered by this experiment. The
historical urgent-task tradeoffs and lack of stable end-to-end overall gains
in [the real benchmark](real-benchmark.md) remain unchanged.
