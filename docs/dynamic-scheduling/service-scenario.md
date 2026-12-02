# Configurable persistent personal-agent scenario

One JSON configuration combines Task arrivals, conversation lengths, output
limits, priorities, tool waits, prefix identity and native cache capacity.
It reuses the [persistent-service driver](../../scripts/dynamic-scheduling/persistent-service-benchmark.py),
production `ModelQueue` and the existing tool/cache priority policy. No
production scheduler, model engine or policy weight is changed.

This is a bounded, supplied workflow. A model and queue stay alive across all
calls within a cell, including idle periods and later arrivals. It does not
represent indefinite traffic or the complete TeamHub/Gateway/Pi user journey.
All entries are Task-class work; reserved interactive chat lanes are outside
the experiment.

## Included mixed scenario

[personal-agent-mixed.json](../../scripts/dynamic-scheduling/scenarios/personal-agent-mixed.json)
uses one CPU slot, a 64 MiB native RAM state cache and a shared 64-token prefix.
The labels below name synthetic workloads, not implemented mail/calendar
integrations. Tools perform deterministic in-memory aggregation and then wait
for their declared synthetic delay. The model does not select the workflow.

| Task           | Arrival | Base priority | Private input tokens | Model turns | Output cap per turn | Tool delays         | Prefix   |
| -------------- | ------: | ------------: | -------------------: | ----------: | ------------------: | ------------------- | -------- |
| mail-digest    |     0 s |            40 |                  192 |           4 |                   2 | 20 / 2,000 / 100 ms | Stable   |
| calendar       |     1 s |            50 |                  128 |           3 |                   2 | 1,500 / 20 ms       | Stable   |
| document-index |   2.5 s |            40 |                  256 |           3 |                   1 | 20 / 500 ms         | Rotating |
| follow-up      |     8 s |            70 |                   96 |           2 |                   2 | 100 ms              | Stable   |

Each cell has **12 model calls, eight tools and at most 21 generated tokens**.
A qualification is one baseline/runtime pair: 24 calls and at most 42 tokens.
The optional measured phase defaults to three pairs: 72 calls and at most
126 tokens. Both arms use the same arrivals, priorities, cache capacity, prompt
construction and tool delays. Only the existing runtime adjustment is toggled.
The combined scenario is a reusable stress case, not evidence that any
particular variable causes a benefit. Use separately declared controls for
causal comparisons and do not combine different configurations in one estimate.

## Plan without a model or GPU

```bash
python3 scripts/dynamic-scheduling/service-scenario.py plan \
  --config scripts/dynamic-scheduling/scenarios/personal-agent-mixed.json \
  --flash-attn off --format summary
```

This validates configuration and prints a readable task table, comparison arms,
call budget, generated-token ceiling and backend settings. It starts no model,
tool or queue process and makes no network requests. It measures no performance.
Omit `--format summary` for the original JSON output, including configuration
hashes and ordered comparison cells. Add `--output <new-file>` to save the
complete JSON plan in either display mode; existing files are never overwritten.
Summary format is limited to `plan`. Use `--phase measured` and `--rounds 1`,
`2` or `3` to plan a different bounded measured phase.
For a first walkthrough, see [Start here](../fork/start-here.md).

`--flash-attn auto` retains the engine default. `--flash-attn off` explicitly
disables Flash Attention on the owned CPU backend, identically in both arms.
The setting is recorded in plans and trials, checked by the analyzer and must
stay fixed on resume. It is not a general determinism guarantee: generated
outputs must still agree. Do not pool observations across attention settings.

`--prefill-threads 1` is the default. `--prefill-threads 2` opts into at most
two CPU compute threads for prompt processing; decoding stays on one thread,
one model request remains active and GPU use stays disabled. This setting is
also frozen in the plan and validated against every trial. Compare thread
budgets in separately declared experiments, accounting for the extra CPU
resource rather than attributing its speedup to the scheduling algorithm.

## Configuration contract

Every field is explicit. Unknown, missing or duplicate JSON fields are rejected,
as are duplicate IDs, invalid types and work exceeding the fixed resource caps.
The parser accepts at most 64 KiB. Names are short lowercase identifiers.

| Field                  | Meaning and bound                                                            |
| ---------------------- | ---------------------------------------------------------------------------- |
| `version`              | Schema version, currently integer `1`                                        |
| `name`                 | Scenario identifier used in output cell names                                |
| `cache_ram_mib`        | Native RAM state cache, 1–128 MiB, equal in both arms                        |
| `shared_prefix_tokens` | Shared static prefix, 0–128 tokens                                           |
| `tool_workers`         | Owned tool pool, 1–4 workers                                                 |
| `tasks`                | Ordered list of 1–16 Tasks; order breaks simultaneous-arrival ties           |
| Task `id`              | Unique identifier; no paths or external endpoints                            |
| Task `arrival_ms`      | Scheduled arrival relative to cell start, 0–30,000 ms                        |
| Task `base_priority`   | Existing semantic Task priority, integer 0–100                               |
| Task `private_tokens`  | Initial private context, 16–512 tokens                                       |
| Task `turns`           | Dependent model calls, 1–8                                                   |
| Task `output_tokens`   | Maximum generated tokens per call, 1–8                                       |
| Task `tool_delays_ms`  | Exactly `turns - 1` waits, each 0–30,000 ms                                  |
| Task `prefix_mode`     | `stable` appends conversation; `rotating` prepends a changing version header |

The sum is limited to 48 calls and 128 generated tokens per cell. A Task's
arrival plus declared waits must fit within the 180-second cell limit even
before inference. Tokenization checks the maximum growing context before the
first inference; inputs must stay below 1,000 tokens in the fixed 1,024-token
backend context. A valid configuration is not a guarantee of finishing within
the time limit on an arbitrary machine.

For example, copy the JSON and change `cache_ram_mib` to compare another
capacity, alter `arrival_ms` to create a burst, or change a Task's delay array
and `prefix_mode` to combine returns with broken prefix identity. Give changed
workloads separate evidence directories. The ordered JSON task list is part
of the workload identity. No external prompt file, shell tool or shared model
endpoint can be supplied through this configuration.

## Run an owned CPU qualification

Install repository dependencies and use the pinned CPU engine/model artifacts
from [KV reproduction](kv-offload-and-warmup.md#evidence-and-reproduction).
The default server uses one compute thread and GPU use is disabled. Replace the example
paths with artifacts and a short, private temporary directory you own.

```bash
pnpm install --frozen-lockfile --prefer-offline
mkdir -p .linger-runtime
mkdir -m 700 /owned/service-tmp
export TMPDIR=/owned/service-tmp
nice -n 10 ionice -c 3 python3 scripts/dynamic-scheduling/service-scenario.py run \
  --config scripts/dynamic-scheduling/scenarios/personal-agent-mixed.json \
  --server /owned/llama-server --model /owned/Qwen3-0.6B-Q8_0.gguf \
  --node /owned/node --temp-parent /owned/service-tmp \
  --phase qualification --output .linger-runtime/service-qualification

python3 scripts/dynamic-scheduling/summarize-persistent-service.py \
  .linger-runtime/service-qualification .linger-runtime/service-analysis
```

After qualification, `--phase measured --rounds 3` uses a fresh output directory
and alternates arm order across rounds. Keep every failed or unrun cell. Use
`--allow-incomplete` for analysis of an incomplete phase. No automatic retry or
sample replacement occurs. The harness stops at the first failure. Optional
`--max-cells 1` and a later `--resume --max-cells 1` permit admission decisions
between cells; configuration bytes, normalized workload, source and artifact
hashes must remain identical. Resource-failed cells remain failed. Non-resource
failures or incomplete records prevent resumption.

Per-request guards require at least 1 GiB free on root, 5 GiB free in the work
directory, 8 GiB available RAM and load at most half the logical CPUs. Cell time
is limited to 180 seconds and an invocation to 1,800 seconds. Wait for a suitable
resource window between cells rather than pausing inside timed work. Raw requests,
queue events, tool results, resource samples and failed attempts stay in ignored
runtime storage.

## Metrics and integrity

- Complete-service makespan includes scheduled idle gaps, all first cold calls,
  tools, queueing, guards and final completions. Startup and tokenization are
  excluded equally. Throughput is completed calls divided by this makespan,
  not steady-state capacity.
- Task first-response and completion latency start at that Task's **scheduled
  arrival**, including any delay before the driver admits it. A future Task
  starts its priority watcher only on actual admission and cannot age early.
- Request flow and queue wait start at actual admission. `ready_ms` and
  `admission_lag_ms` additionally expose driver delay after scheduled arrival
  or actual tool completion. Tool submission, execution and ready times expose
  waiting for the bounded tool pool. A continuation cannot precede its tool.
- Computed/cached inputs come from the real backend. Prior cache hits are
  historical hints, not residency claims. Output caps can differ by Task;
  actual generated tokens and tool effects must match across paired arms and
  rounds. A generation mismatch fails qualification instead of becoming an
  apparent speedup.
- New trials retain model-process user plus system CPU tick counters at the
  service boundary. CPU seconds exclude startup and fixture tokenization;
  CPU seconds divided by makespan seconds measures mean core usage. This
  excludes the driver, queue, tools and other services. Historical records
  without CPU counters remain valid, with no invented CPU measurement.
- Single-turn Tasks are supported. If there are no continuations, the
  continuation hit fraction is absent; a percentage ratio with a zero baseline
  is undefined and exported as empty/null, never a fabricated zero-percent gain.

The analyzer checks the frozen workload against every row, all calls and tools,
generated tokens, cache counters, queue dispatches, arrivals and causal timing.
Failed and unrun cells remain in the denominator. A one-pair qualification is
functional evidence; it is not a new stable performance claim.

## Verification and historical reproduction

```bash
python3 -m unittest discover -s scripts/dynamic-scheduling -p 'test_*.py'
pnpm vitest run --no-file-parallelism scripts/persistent-service-queue.test.ts
make check BASE=<your-diff-base> CHECK_JOBS=1
```

The Python fixtures use scripted local objects; the queue tests use actual
production scheduling components and fake clocks. They require no model or
GPU. Real inference is opt-in and outside CI. Installer safety tests require
a temporary parent with trusted ancestors; a private directory under a private
home is suitable when workspace ancestors are group writable.

The original four-scenario CLI remains available without a config file. For
byte-identical reproduction of the published December 1 measurements, use
commit `c14e61ba27778b6070e0c6878cafc43bca49d0c8` and its documented source
restoration patch. Historical numeric evidence is unchanged. This configurable
harness has a new versioned workload and fresh source hashes; its observations
must not be pooled with those historical results.
