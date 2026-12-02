# Start here: your first scheduling experiment

You can explore the workload and inspect published results with **Python 3.12+
and Git**. No GPU, API key, model download, Node installation or running service
is needed for the planning and arithmetic commands below.

This is an experimental fork of [SimplexAI's Linger](https://github.com/simplexai-labs/linger).
It studies scheduling choices in personal-agent workloads. The complete Linger
application has a separate setup and support boundary.

## 1. Preview the supplied workload

From the repository root:

```bash
python3 scripts/dynamic-scheduling/service-scenario.py plan \
  --config scripts/dynamic-scheduling/scenarios/personal-agent-mixed.json \
  --flash-attn off --format summary
```

The summary describes four synthetic Tasks: mail digest, calendar, document
indexing and follow-up. They have different arrival times, priorities, numbers
of dependent model calls, tool waits and prefix stability. These names are
workload labels; this command does not connect to mail or calendar accounts.

Expected budget:

```text
Qualification: 2 cells, 24 model calls, at most 42 generated tokens
Per cell: tasks=4, model calls=12, tools=8, generated-token cap=21
```

A **cell** is one full workload under one policy. A **pair** compares semantic
priority plus aging against the existing runtime tool/cache hints. The preview
describes the work that a later inference run would attempt. It executes none
of those calls or tools and predicts no timings, cache hits or speedup.

Omit `--format summary` for the complete JSON plan. `--output <new-file>` always
saves JSON, including when the console uses the summary; an existing file is
never overwritten. Summary format is available only for `plan`.

## 2. Change one variable

Copy the configuration to an ignored local path and edit it:

```bash
mkdir -p .linger-runtime
cp scripts/dynamic-scheduling/scenarios/personal-agent-mixed.json .linger-runtime/my-scenario.json
```

Choose one change before planning again:

| Change                                               | What it lets you explore                                                                             |
| ---------------------------------------------------- | ---------------------------------------------------------------------------------------------------- |
| Set `cache_ram_mib` from `64` to `128`               | Whether retaining more context might reduce recomputation; memory cost must be measured later.       |
| Change a Task's `arrival_ms`                         | Bursts, delayed arrivals and which other work may be ready.                                          |
| Change `tool_delays_ms`                              | Short or long gaps before a dependent model call can become ready. Keep exactly `turns - 1` entries. |
| Switch `prefix_mode` between `stable` and `rotating` | Append-only history versus a changed leading prefix; these imply different reuse opportunities.      |

```bash
python3 scripts/dynamic-scheduling/service-scenario.py plan \
  --config .linger-runtime/my-scenario.json \
  --flash-attn off --format summary
```

Keep the original fixture intact. A changed plan is a different workload, not
a new benchmark result. The [configuration contract](../dynamic-scheduling/service-scenario.md#configuration-contract)
explains accepted fields and resource caps. For multiple pairs, add
`--phase measured --rounds 3`; this still only plans.

## 3. Inspect evidence and run a small test

Inspect the two latest published comparisons without installing a model:

```bash
python3 scripts/dynamic-scheduling/inspect-service-results.py --study prefill
python3 scripts/dynamic-scheduling/inspect-service-results.py --study cache-budget
```

This verifies public checksums and table consistency, then shows medians for all
four conditions in each study. It rejects incomplete, failed or changed tables
instead of silently summarizing a subset. This is not a new experiment or
independent proof of execution. [Inspector scope and JSON output](../dynamic-scheduling/inspect-results.md).

For the earlier Runtime dataset and model-free scenario tests:

```bash
python3 scripts/dynamic-scheduling/check-published-data.py
python3 -m unittest discover -s scripts/dynamic-scheduling -p 'test_service_scenario.py'
```

The first command verifies the **original 45-attempt Runtime benchmark**:
34 accepted trials, 421 paired metric rows and 30 readouts. It checks published
hashes and arithmetic, not a new native execution and not every later experiment.
The second runs model-free configuration, planning and fixture-based analyzer
tests. It starts no inference server.

The inspected studies publish their own records and checksum manifests. Read the
[cache-budget report](../dynamic-scheduling/service-cache-tuning-results.md) or
[prefill-thread report](../dynamic-scheduling/prefill-parallelism-results.md).
Read the baseline, denominator and regressions alongside the headline number.
The [research index](../dynamic-scheduling/README.md) links every study.

## 4. Pick your next path

| Goal                                                   | Next step                                                                                                                                                                                                       |
| ------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Fix a confusing instruction or a missing boundary test | [Starter tasks](first-issues.md#start-with-a-small-change). A small docs/test PR can start immediately.                                                                                                         |
| Work on the TypeScript queue                           | Install the pinned Node/pnpm tools and use the [development setup](overview.md#install-and-try-it-without-a-gpu).                                                                                               |
| Measure real CPU inference                             | Follow the [owned CPU qualification guide](../dynamic-scheduling/service-scenario.md#run-an-owned-cpu-qualification), with your own pinned artifacts and resources. Qualification must pass before measurement. |
| Run the full application                               | Use the [upstream contribution guide](../../CONTRIBUTING.md#upstream-contribution-guide-preserved) and read the fork's [known limits](release-checks.md).                                                       |
| Ask a question or propose a larger change              | Use [Discussions](https://github.com/huihoudantuiren/linger/discussions); include the command, commit and intended metric.                                                                                      |

## Common questions

**Does the preview benchmark my machine?** No. It validates and describes a
workload. Real inference is a separate opt-in command with model, executable
and temporary-directory requirements.

**Do I need a GPU to contribute?** No. Documentation, Python planning/analyzer
tests, TypeScript queue tests and evidence review can be useful without one.
Installing the whole application is unnecessary for these small changes.

**What does a successful optimization need?** Equal generated work, a named
baseline, all attempted/failed counts and latency/resource costs. A faster
aggregate can still delay individual Tasks. See the
[performance evidence requirements](../dynamic-scheduling/reproduce.md#evidence-required-in-a-performance-pr).

**Why is the scheduling workflow red?** Its historical migration-policy
conflict is retained and explained in [release checks](release-checks.md).
Focused CPU tests passing does not mean every application check passes.

**Where should my PR go?** To this fork's `research/scheduling` branch. Verify
that the base repository is `huihoudantuiren/linger`; GitHub may initially select
the upstream repository when comparing forks.

**The command failed before planning.** Check `python3 --version`, run from the
repository root and copy the command without changing its relative paths.
Report the commit, OS, command and exact error with secrets removed. A config
validation error describes a rejected input; do not increase the hard limits
just to make an example pass.
