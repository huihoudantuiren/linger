# Configurable service: first CPU qualification

The [mixed persistent-service configuration](service-scenario.md) is implemented
and its CPU tests pass. Its first real qualification on 2026-12-01 completed all
24 planned model calls, but **the runtime cell failed generated-output equality**.
There are **zero valid performance pairs**. This run does not establish a speedup
or a slowdown, and it did not qualify the original automatic-attention setting
for measured comparison. A [separate follow-up](service-cache-tuning-results.md)
uses explicit CPU attention settings; the failed run here remains excluded.

The workload combines four synthetic personal-agent Tasks with staggered arrivals,
different semantic priorities, two to four dependent calls, one- or two-token
output caps, different tool waits, and stable or rotating prefixes. Each arm uses
the same 64 MiB native RAM state cache. Only the existing runtime tool/cache
priority adjustment is toggled; production scheduling code and weights are
unchanged. This is a supplied workflow with production queue components, not
the full Linger application or indefinite service traffic.

## What ran

| Arm      | Model calls | Generated tokens | Tools | Qualification outcome         |
| -------- | ----------: | ---------------: | ----: | ----------------------------- |
| Baseline |          12 |               21 |     8 | Passed individual checks      |
| Runtime  |          12 |               21 |     8 | Failed paired output equality |

No failed cell was retried, replaced or omitted. Both owned model and queue
processes exited. The optional three-pair measured phase was not started.
The planner's 24-call and 42-token ceilings were respected.

## Observed mismatch

Eleven corresponding responses had identical generated token IDs. The remaining
response, `follow-up-1`, produced `[5212, 1830]` in the baseline and `[220, 16]`
in the runtime arm. Both reported identical prompt text and generation settings
(`temperature=0`, `seed=0`). The preceding response had identical tokens
`[5239, 5785]`, and all deterministic tool results matched.

The earlier `follow-up-0` call reported 64 cached input tokens in the baseline
and zero in the runtime arm. Both `follow-up-1` calls reported 161 cached and
26 computed input tokens. These different preceding cache histories are an
observation, **not an isolated explanation**. The root cause remains unresolved;
this record does not attribute the difference to a scheduler or engine bug.
The [diagnostic](service-scenario/output-mismatch.json) preserves token IDs,
prompt identity and cache counts without publishing private operational logs.

Exact output equality is a declared condition of this experiment: different
generated histories can change subsequent work. The comparison failed that
condition even though call and output-token counts matched. Do not remove the
guard, substitute outputs, or select another configuration merely to obtain a
passing performance sample. A useful next investigation is a separate minimal
reproduction holding the prompt, model and sampling settings fixed while
isolating the preceding cache history. Any changed experiment needs a fresh
plan and retained attempts.

## Evidence and reproduction

- [Trial status and eligible individual measurements](service-scenario/qualification-trials.csv)
- [Every completed model call, including the failed arm](service-scenario/qualification-requests.csv)
- [Per-Task first-response and completion latency](service-scenario/qualification-tasks.csv)
- [Tool timing and deterministic result hashes](service-scenario/qualification-tools.csv)
- [Actual generated tokens and tool hashes from both arms](service-scenario/qualification-work.json)
- [Frozen workload, source hashes and raw-file manifest](service-scenario/qualification-manifest.json)
- [Artifacts, resource observations and validation provenance](service-scenario/provenance.json)
- [Public file checksums](service-scenario/SHA256SUMS)

Rows from the failed arm remain marked `failed`, even where numeric diagnostics
are available. No paired percentage-change table is published. Raw requests,
pre-run plan, source snapshot, queue/server logs and admission records remain
in ignored local storage. The public extracts and hashes are not access to the
complete raw archive. Frozen driver/configuration hashes match publication
commit `34ea9bd9b222d7aa84067d0e95b0af514a6fdfcd`;
the new regression test was added after qualification and did not change those
measured sources. Historical persistent-service results remain unchanged.

Use the [scenario guide](service-scenario.md#run-an-owned-cpu-qualification) to
run a fresh qualification with the pinned artifacts. To inspect an incomplete
or failed phase without dropping its denominator:

```bash
python3 scripts/dynamic-scheduling/summarize-persistent-service.py \
  .linger-runtime/service-qualification .linger-runtime/service-analysis \
  --allow-incomplete
```

The default analyzer rejects this failed phase. With `--allow-incomplete`, it
reports one passed cell, one failed cell, no unrun cells, 24 attempted model
calls and no paired performance result. A non-resource failure cannot be resumed
as a passing sample.

## Environment and validation

The host has two Intel Xeon Gold 5220R CPUs, 96 logical CPUs and about 503 GiB
RAM. The owned backend is llama.cpp b12774, Qwen3-0.6B Q8_0, one inference
thread, one slot and a 1,024-token context. Runs used low CPU/I/O priority,
private Unix sockets and existing local artifacts. No GPU, shared model
endpoint, download or other service mutation was used.

Per-request samples observed at least 3.939 GiB free on root, 855.95 GiB free
in the work directory and 439.78 GiB available RAM. One-minute load ranged
from 1.15 to 1.38. All resource guards passed. Between-cell admission waited
for a stable free-space window following the host's external disk disturbance;
it did not pause timed work or reset hint ages. Shared-host timings and the
single attempted pair remain limitations regardless of the output mismatch.

Validation passed 144 Python tests, including a regression that preserves
generation-mismatch failures and produces no paired speedup. The selected
`make check BASE=ba3d88dde7c43573f220a298ccde6e0ea1b3905d CHECK_JOBS=1`
checks passed: repository formatting/lint, doc links and 506 script tests with
four existing conditional skips. The 12 focused queue tests are included in
that script count. Reanalysis of the historical 24-cell experiment produced
byte-identical trial and summary CSVs.

An additional strict TypeScript import-graph check still reports the same
baseline error in `local-backend.ts:153`: its JSON callback parameter is narrower
than `unknown`. That production file was not changed. GitHub Actions have not
run for this new local branch; local checks are not a claim of remote CI success.
