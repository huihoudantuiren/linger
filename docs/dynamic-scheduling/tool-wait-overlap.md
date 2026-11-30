# Tool-wait overlap: a CPU protocol experiment

Date: 2026-11-30. **These are synthetic backend measurements, not real-model
Linger speedups.** No shared model, GPU, live service configuration, production
scheduler or native Session was changed. This experiment follows the
[offline headroom diagnosis](offline-headroom.md).

The result favors a simpler next hypothesis: bounded concurrent workflows
sharing a serial model-request gate can overlap independent tool waits. In
these fixtures, adding request priority did not show a consistent overall
benefit over FIFO at the same workflow concurrency. There is no evidence here
for a new scoring formula or a universal benefit from more concurrency.

## What actually ran

The [experimental harness](../../apps/node-services/scripts/tool-wait-benchmark.ts)
runs the production `ModelQueue` with asynchronous fixed-response model
stand-ins and real files in private directories. A model reply takes a declared
timer delay; a tool waits its declared delay and writes one exclusive file.
Each workflow also writes its final result. These model delays are not CPU
computation or inference measurements.

Every arm uses the same physical request gate, capped at one. The arms differ
only in how many whole workflows are admitted and how their ready model
requests are ordered:

| Arm                       | Workflow slots | Model-request ordering               |
| ------------------------- | -------------: | ------------------------------------ |
| Operation serial          |              1 | FIFO                                 |
| Overlap two               |              2 | FIFO                                 |
| Overlap all               |              3 | FIFO                                 |
| Overlap all with priority |              3 | Existing Task score and native queue |

The operation queue retains native Task reservation semantics: above one, its
configured native limit is one more than the requested ordinary Task slots.
These fixtures contain no reserved-class work. The separate model queue has
an actual limit of one, without capacity probing. Priority never interrupts an
already started model request. This is a concurrency-granularity comparison,
not a comparison against the complete native Runtime or historical Dynamic.

Five fixtures, four arms and five rounds produced **100/100 completed trials**,
**300 completed workflows**, **1,040 mock model requests** and **560 tool file
commits**, plus 300 final result files. Each fixture's response/file hashes,
request counts and effect counts match across every arm and round. The maximum
observed model concurrency is **one in all 100 trials**. Workflow concurrency
never exceeds the arm's declared bound. Arm order rotates between rounds;
there is no retry or selection of a replacement sample.

## Performance within the CPU fixtures

Times below are medians of five wall-clock runs, in milliseconds. They include
request admission, mock model waits, tool waits and file writes. Workspace
creation and subsequent hashing of outputs are outside the timed interval.
Throughput is three completed workflows divided by batch time, not sustainable
arrival capacity at an SLO.

| Fixture                 | Operation serial | Overlap two / FIFO | Overlap three / FIFO | Overlap three / priority |
| ----------------------- | ---------------: | -----------------: | -------------------: | -----------------------: |
| Model only              |            495.6 |              494.1 |                493.0 |                    493.5 |
| Tool heavy              |           1221.8 |              855.0 |                491.9 |                    491.8 |
| Mixed urgent            |            751.0 |              548.9 |                559.9 |                    561.0 |
| No overlapping arrivals |            582.8 |              582.9 |                582.9 |                    583.0 |
| Dependent workflows     |            434.5 |              429.7 |                429.7 |                    431.4 |

For tool-heavy work, the mean of within-round changes versus Operation serial
is **-30.69% batch time / +44.34% throughput** with two FIFO workflows and
**-59.76% / +148.48%** with three FIFO workflows. The three-workflow priority
arm gives **-59.70% / +148.16%**. These are paired percentage means, not ratios
of the medians displayed above.

That fixture deliberately contains substantial tool waiting: each of three
workflows has four 40 ms model calls and three 80 ms tool waits. Serial declared
work totals 1,200 ms, of which only 480 ms is model service. Three independent
chains can largely fill the gaps between one another's calls. This explains
the large result; it is not an unexplained algorithmic speedup. The P3 trace
does not have this workload or this dependency structure, so applying the
59.76% figure to its 132.734 s workflow would be invalid.

The mixed fixture also has an important tradeoff. Two FIFO workflows finish
the batch in 548.9 ms, faster than the three-workflow variants. Three FIFO
workflows nevertheless reduce urgent completion from an arrival-relative
median of 204.3 ms with two workflows to 93.9 ms. Relative to serial, the first
ordinary workflow becomes slower: 529.1 ms to 559.9 ms. Larger workflow
concurrency is therefore not automatically the best whole-batch choice.

## Counterexamples matter

With no tool waiting, three-way FIFO interleaving barely changes batch time
but delays the first workflow from **165.6 ms to 411.8 ms**. Mean workflow flow
time rises from a median **330.6 ms to 452.7 ms**. Comparing only throughput
would conceal this loss. All three workflows have the same work here; there
is no shorter-task benefit to offset spreading service across unfinished jobs.

For non-overlapping arrivals, the model has nothing else ready to advance.
For dependent workflows, each must wait for its predecessor's final result.
Observed batch differences in these controls are below about 1% in paired
means and are not claimed as improvements. Five rounds on one shared host do
not establish confidence intervals or generalization. No native process/RPC
overhead, cache effects, memory footprint or variable model output is modeled.

The [100 trial rows](tool-wait-overlap/trials.csv),
[paired readout and observed ranges](tool-wait-overlap/summary.csv), and
[fixture/source manifest](tool-wait-overlap/manifest.json) retain these outcomes.
The raw per-trial event traces and fixed file outputs remain in the ignored
local run directory. A raw-record hash in the CSV binds each exported row;
the public tables do not themselves contain the full trace.

## Protocol verification

`withConfirmedRequest` is an experimental adapter under `scripts/`, not a new
production policy. It acquires a fresh permit before each request, holds it
until a separate physical-stop acknowledgement resolves, and then releases
it. The next model turn after a tool must acquire again; it does not call the
native lease's unconditional `resume()`.

The [focused tests](../../apps/node-services/tests/agent/dynamic-scheduling/tool-wait.test.ts)
cover:

- The existing native background-resume behavior can produce two active
  Operation leases at a nominal limit of one; it is not a physical-request gate.
- Reply-before-cleanup, queued cancellation, grant/dispatch cancellation races,
  cancellation after a reply, response failure, and unconfirmed termination.
  An unconfirmed physical stop retains the permit rather than admitting more work.
- A real ephemeral HTTP stream whose client disconnects while the owned fake
  backend is still active. A second request waits for the explicit stop
  acknowledgement; observed backend concurrency stays at one.
- Fresh priority admission after tool waiting, exact file effects across arms,
  predecessor completion before dependent work, and cancellation during a
  non-interruptible tool. The tool's committed effect is retained and not retried.
- A duplicate tool output fails without overwriting the existing file or
  silently replacing the failed attempt.

The adapter contract is stronger than an ordinary HTTP response: the caller
must create both reply and stop promises before dispatch and must not throw
synchronously after starting untracked execution. Loss of the stop
acknowledgement intentionally blocks capacity. A production implementation
would still need bounded disconnect, timeout and recovery semantics. These
tests are not evidence of safe native Session interruption or crash recovery.

## Integration findings and next decision

The follow-up [real Pi integration proof](pi-request-admission.md) now covers
the pinned request hooks, native tool waiting and cancellation with owned CPU
backends. It demonstrates that hook exceptions do not prevent dispatch and
that local process exit does not establish backend completion. It adds no
real-model performance claim.

The local Pi extension already has `before_provider_headers` and
`before_provider_request` hooks in
[pi-mcp.mjs](../../apps/computer/tools/pi-mcp.mjs), currently used for prefix
warm-up metadata. That is a possible request-boundary integration point; it
is not an implemented scheduling permit. The inspected
[Pi event projection](../../apps/computer/local-daemon/internal/provider/native/pi_events.go)
reports model/tool activity but does not perform per-request admission through
this experimental adapter.

The upstream `waiting_background` path and `ModelQueue.resume()` must not be
mistaken for a strict model bound. Also, a cancelled client stream does not
prove the upstream engine stopped. A candidate integration should keep the
request gate in an owned adapter/proxy, preserve the physical limit while
waiting for completion, and bound the number of resident workflows separately.
It must preserve native tool permissions, content, result delivery and Session
ownership. No such integration was deployed in this experiment.

The next real comparison should start with **two independent workflows sharing
one model-request slot**, followed by a three-workflow arm only if the two-slot
case leaves material model-idle tool time. Keep same-capacity FIFO as the strong
baseline. Include actual I/O-heavy tools, a model-heavy control and dependency
controls; do not manufacture a headline gain by adding artificial sleeps.
Report workflow flow time and ordinary-task slowdown alongside batch time,
urgent latency, failures, complete request counts and token coverage.

This is a narrower route than another priority-weight search. It has an
observable mechanism in the constructed CPU fixtures and a clear boundary:
little overlap or model-only work can leave no throughput gain while worsening
completion latency. Natural personal-workload contention and real-model benefit
remain unmeasured. Existing shared-server authorization, budgets and thermal
stops remain in force; no request budget was reset.

## Reproduce

With the existing [CPU development environment](reproduce.md), from the repo
root, use a new private output directory:

```bash
mkdir -p .linger-runtime
pnpm --filter @linger/node-services exec vitest run tests/agent/dynamic-scheduling/tool-wait.test.ts
pnpm --filter @linger/node-services exec tsx scripts/tool-wait-benchmark.ts ../../.linger-runtime/tool-wait-run > .linger-runtime/tool-wait-run.log 2>&1
```

No backend URL is accepted by the benchmark CLI: its model responses are
fixed in-process stand-ins. It refuses an existing output directory. The run
writes `manifest.json`, `results.json`, 100 per-trial event records and private
workspace files. A content/count mismatch stops the matrix and preserves the
failed trial. The focused HTTP test binds only an ephemeral loopback port.

Recompute batch medians from a fresh run:

```bash
python3 - <<'PY'
import collections, json, pathlib, statistics
rows = json.loads(pathlib.Path('.linger-runtime/tool-wait-run/results.json').read_text())
groups = collections.defaultdict(list)
for row in rows:
    groups[(row['scenario'], row['arm'])].append(row['makespanMs'])
for key, values in groups.items():
    print(*key, len(values), statistics.median(values), min(values), max(values))
PY
```

The public `flow_mean_ms` column is the mean of the three outcome `elapsedMs`
values in its raw per-trial record. Timing will vary on another host; output
content and work counts should not. Input/source hashes and all five rounds
are retained, so changed fixtures or failed runs must not be pooled silently.

## Validation boundary

The 13 focused protocol/fixture tests pass. The complete Node Services suite
passes 3,047 tests with 52 existing skips. Node Services and Computer type/lint
checks, changed-file formatting, environment inventory and Markdown links pass.
The 100 raw-record bindings and 20 public paired summaries were also checked.

`make check BASE=66c034590726d5f34b9c34e044c99554db814159 CHECK_JOBS=1` remains
blocked at the Computer test launcher because this host lacks `tini` or
`docker-init`. Computer runtime tests and subsequent Computer Go checks did not
run through that gate. No isolation requirement or failing test was disabled;
this is not a claim that the complete repository or GitHub CI is green.
