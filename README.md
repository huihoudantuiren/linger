<p align="center">
  <img src="docs/fork/assets/scheduling-banner.svg" width="100%" alt="Linger — Experimental Scheduling Fork. Tools, context and priority for personal-agent workloads.">
</p>

<p align="center">
  <a href="#try-it-without-a-gpu">Quick start</a> ·
  <a href="#what-the-experiments-show">Results</a> ·
  <a href="docs/fork/start-here.md">Guide</a> ·
  <a href="#join-in">Contribute</a> ·
  <a href="https://github.com/huihoudantuiren/linger/discussions">Discussions</a>
</p>

Experiment with **task priority, tool waits and cache reuse** in personal agents.
A research fork of [SimplexAI's Linger](https://github.com/simplexai-labs/linger),
with configurable workloads and results you can inspect locally.

> **Experimental.** Some scenarios improve, others regress. Stable end-to-end
> overall acceleration and production readiness have not been established.

| Define a workload                                  | Compare scheduling                                           | Inspect the evidence                                 |
| -------------------------------------------------- | ------------------------------------------------------------ | ---------------------------------------------------- |
| Arrivals, tools and conversation prefixes in JSON. | Existing priority and aging, with optional tool/cache hints. | Time, throughput, CPU cost and per-task regressions. |

## Try it without a GPU

**Git + Python 3.12+.** No model, API key or running service is needed for this preview.

```bash
git clone --single-branch --branch research/scheduling https://github.com/huihoudantuiren/linger.git
cd linger
python3 scripts/dynamic-scheduling/service-scenario.py plan \
  --config scripts/dynamic-scheduling/scenarios/personal-agent-mixed.json \
  --flash-attn off --format summary
```

The supplied workload has **4 Tasks, 2 comparison cells and 24 planned model
calls**. Planning executes no inference or tools. Task names are synthetic
labels, not connected mail or calendar integrations.

[Change a workload](docs/fork/start-here.md#2-change-one-variable) ·
[Run owned CPU inference](docs/dynamic-scheduling/service-scenario.md#run-an-owned-cpu-qualification) ·
[Architecture](docs/fork/overview.md#architecture-and-code-map)

## What the experiments show

One mixed workload, four configurations: **128 MiB native cache, Qwen3-0.6B,
three measured rounds each**. Bars show medians; dots show every measured cell.

[![Complete-service time and model CPU time for all four prefill configurations. Semantic scheduling with two prefill threads has the shortest service time.](docs/fork/assets/prefill-comparison.svg)](docs/dynamic-scheduling/prefill-parallelism-results.md)

- **Fastest here:** semantic scheduling with two prefill threads. Paired
  complete-service time decreased **49.17%**, using more concurrent CPU capacity.
- **The tradeoff:** with runtime hints, the same thread increase reduced time
  **37.34%**, but increased CPU seconds **23.18%** and mail-task completion **8.30%**.
  At equal two-thread capacity, runtime hints were **17.63% slower** than semantic scheduling.

These are bounded CPU workflows, not full-application or GPU results. Percentages
are paired changes, not ratios of the displayed medians or cumulative gains.
[Full result and limits](docs/dynamic-scheduling/prefill-parallelism-results.md) ·
[All experiments](docs/dynamic-scheduling/README.md)

**Check the published numbers locally** — verifies checksums and table consistency;
no new benchmark runs:

```bash
python3 scripts/dynamic-scheduling/inspect-service-results.py --study prefill
```

[Inspect cache-budget results, export JSON or regenerate the figure](docs/dynamic-scheduling/inspect-results.md).

**Queue implementation update:** a separate CPU microbenchmark measured
**19.40% / 42.94% less refresh time** with 32 / 128 waiting Tasks, and **12.03%
less enqueue/drain time** for a 128-Task burst. Small queues can regress and
process CPU cost can rise;
these are microsecond-level queue costs, not inference or application speedups.
[All conditions, rejected candidates and reproduction](docs/dynamic-scheduling/queue-order-results.md).

## Join in

Useful contributions include a clearer instruction, a failing test, a reproducible
counterexample or a measured policy improvement. You can start without a GPU.

| Start small                                                                 | Explore an idea                                                                              | Share a problem                                                                            |
| --------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------ |
| [Scoped starter tasks](docs/fork/first-issues.md#start-with-a-small-change) | [Roadmap](ROADMAP.md) · [Discussions](https://github.com/huihoudantuiren/linger/discussions) | [Bug report](https://github.com/huihoudantuiren/linger/issues/new?template=bug_report.yml) |

Submit fork PRs to **`huihoudantuiren/linger:research/scheduling`**.
[Contribution guide](CONTRIBUTING.md) · [First-run FAQ](docs/fork/start-here.md#common-questions)

## Project status

Scheduling is opt-in. The dedicated CPU workflow retains a known migration-history
failure, and broader application limits remain open.
[Checks and limitations](docs/fork/release-checks.md) ·
[GitHub Actions](https://github.com/huihoudantuiren/linger/actions)

## Changes and measured improvements

<details>
<summary>Open the development history: changes, gains, costs and unsuccessful experiments</summary>

This history follows the fork's development commits. Each comparison uses the
baseline named in its row; the percentages are **not cumulative speedups**.
Negative time changes mean faster, while positive throughput changes mean more
completed work per second. Sample counts and failed attempts matter. Engineering
improvements without a valid performance comparison are identified explicitly.

| Revision                                                                | Change and comparison                                                                                                                       | Result, tradeoff and evidence                                                                                                                                                                                                                                                                                                                                                                                                                          |
| ----------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| [`8b4056ef`](https://github.com/huihoudantuiren/linger/commit/8b4056ef) | Add dynamic priority, aging, resource admission and cost-aware interruption; compare against **Native** in real Runtime workflows.          | Urgent completion **-50.5% to -73.3%**, but ordinary completion **+48.2% to +105.6%** and throughput **-9.3% to +21.8%**. Only 2–4 accepted pairs per scenario; no stable overall advantage over historical Dynamic. [Results and all 45 attempts](docs/dynamic-scheduling/real-benchmark.md).                                                                                                                                                         |
| [`658a4903`](https://github.com/huihoudantuiren/linger/commit/658a4903) | Prepare the attributed fork, contribution guides, CPU CI and published benchmark evidence.                                                  | Improves collaboration and reproducibility; **no new speedup measurement**. Existing repository failures remain disclosed. [Contribution boundaries](docs/fork/provenance.md) and [verification](docs/fork/release-checks.md).                                                                                                                                                                                                                         |
| [`66c03459`](https://github.com/huihoudantuiren/linger/commit/66c03459) | Diagnose a real trace and add a 448-row deterministic scheduling screen without oracle progress estimates.                                  | **No new measured speedup.** Identifies tool-wait overlap as a hypothesis; fixed serial work and interruption costs explain why priority alone need not improve throughput. [Diagnosis and controls](docs/dynamic-scheduling/offline-headroom.md).                                                                                                                                                                                                     |
| [`15ceccf8`](https://github.com/huihoudantuiren/linger/commit/15ceccf8) | Compare overlapping workflows with serial operation admission, keeping one model request active. **Timer-based model stand-ins.**           | Tool-heavy fixture with three FIFO workflows: batch time **-59.76%**, throughput **+148.48%** over five paired rounds. No-tool and dependent controls show little benefit; adding request priority has no consistent advantage over FIFO. These are **synthetic results**, not real inference gains. [100-trial matrix](docs/dynamic-scheduling/tool-wait-overlap.md).                                                                                 |
| [`76a09a90`](https://github.com/huihoudantuiren/linger/commit/76a09a90) | Verify request admission and cancellation through real Pi processes with scripted model responses.                                          | Six integration cases passed with the race detector, including waiting for confirmed backend termination. **Correctness proof, no speedup claim**; the test adapter is not a deployed admission layer. [Native integration evidence](docs/dynamic-scheduling/pi-request-admission.md).                                                                                                                                                                 |
| [`7e9b41f9`](https://github.com/huihoudantuiren/linger/commit/7e9b41f9) | Compare upstream's existing native tool batching against serial model turns using real SQLite tools and **scripted inference**.             | Independent tools with a 2 s model timer: batch time **-25.23%**, throughput **+33.74%**, model requests **8 → 6**. Three pairs in the 27-trial supplement; dependent tools show no material batching gain. The separate primary matrix is incomplete. This fork measures an upstream capability. [Results and counterexamples](docs/dynamic-scheduling/tool-granularity-results.md).                                                                  |
| [`389e2eab`](https://github.com/huihoudantuiren/linger/commit/389e2eab) | Test manual KV persistence, tool-time prefetch and prefix warm-up against **native RAM caching** with real CPU inference.                   | Combined total time **-0.6%**, ranging from **-4.8% to +2.9%** across three pairs: **no stable improvement**. Warm-up shortens the first response after arrival but moves about 4.4 s of work before arrival. [All 18 measured cells and costs](docs/dynamic-scheduling/kv-offload-and-warmup.md).                                                                                                                                                     |
| [`c01a20a7`](https://github.com/huihoudantuiren/linger/commit/c01a20a7) | Add bounded, expiring priority hints from tool waits/returns and observed model cache reads.                                                | Adds an optional runtime policy, **disabled by default**; preserves explicit Human priorities and starvation protection. No standalone speedup established by this implementation; subsequent experiments below evaluate it. It does not manage KV residency or offload. [Behavior and configuration](docs/dynamic-scheduling/tool-kv-priority.md).                                                                                                    |
| [`60d7e050`](https://github.com/huihoudantuiren/linger/commit/60d7e050) | Enable runtime hints versus semantic order at equal **64 MiB native cache** under constructed capacity pressure; real CPU inference.        | Complete sequence **-24.83%**; queued batch **-36.49%**, queued throughput **+57.46%**. Cold Tasks' mean flow time **+25.76%**. Two measured pairs; matrix incomplete: **13 passed, 1 failed, 18 not run**. No gain at 128 MiB and no established advantage from combining tool and cache signals. [Evidence](docs/dynamic-scheduling/cache-priority-results.md).                                                                                      |
| [`6e47c603`](https://github.com/huihoudantuiren/linger/commit/6e47c603) | Publish the tool/cache implementation and experiment summary in this README.                                                                | Documentation improvement only; **no additional experiment or speedup** beyond the preceding results. [Summarized experiment](docs/dynamic-scheduling/cache-priority-results.md).                                                                                                                                                                                                                                                                      |
| [`c14e61ba`](https://github.com/huihoudantuiren/linger/commit/c14e61ba) | Keep a CPU model and production queue alive across returning Tasks; compare runtime hints with semantic scheduling at equal cache capacity. | At 32 MiB, complete time **-22.45%** with short tools or **-18.42%** with 2 s tools; throughput **+28.94% / +22.59%** and computed inputs **-25.03%**. Short-tool maximum first response **+205.74%**. At 128 MiB, stable prefixes save no computed inputs; changing prefixes make total time **+10.06%**. **24/24 measured cells**, three pairs per scenario. [Results](docs/dynamic-scheduling/persistent-service-results.md).                       |
| [`34ea9bd9`](https://github.com/huihoudantuiren/linger/commit/34ea9bd9) | Combine staggered arrivals, priorities, input/output sizes, tool delays and prefix stability in a configurable persistent-service workload. | Adds reusable JSON scenarios and model-free planning. The first real qualification completed 24 calls but failed paired output equality: **zero valid performance pairs and no speedup claim**. [Scenario guide](docs/dynamic-scheduling/service-scenario.md) and [retained failure](docs/dynamic-scheduling/service-scenario-qualification.md).                                                                                                       |
| [`9d3449be`](https://github.com/huihoudantuiren/linger/commit/9d3449be) | Increase native cache **64 → 128 MiB** in the mixed CPU scenario, with the same policy and explicit attention settings.                     | Complete time **-27.05%** with semantic scheduling / **-26.56%** with runtime hints; throughput **+37.09% / +36.16%**, costing **71–73 MiB** more peak model RSS. At equal 128 MiB, runtime hints save 5.99% time but increase maximum first response 47.13%. **8/8 measured cells**, two pairs per comparison. [Configuration gains and costs](docs/dynamic-scheduling/service-cache-tuning-results.md).                                              |
| [`a73c4af6`](https://github.com/huihoudantuiren/linger/commit/a73c4af6) | Increase prefill threads **1 → 2**, keeping decode at one thread and cache at 128 MiB; add CPU-cost accounting.                             | Complete time **-49.17%** with semantic scheduling / **-37.34%** with runtime hints; throughput **+96.75% / +59.60%**. Runtime CPU seconds **+23.18%**, mail Task completion **+8.30%**. **12/12 measured cells**, three pairs per comparison. At equal two-thread capacity runtime hints are **17.63% slower**; semantic scheduling is fastest in this workload. [Results and resource cost](docs/dynamic-scheduling/prefill-parallelism-results.md). |
| [`97e646ec`](https://github.com/huihoudantuiren/linger/commit/97e646ec) | Add a revision-by-revision performance history with baselines, costs and evidence links.                                                    | Documentation improvement; no new experiment or performance gain.                                                                                                                                                                                                                                                                                                                                                                                      |
| [`08373c1a`](https://github.com/huihoudantuiren/linger/commit/08373c1a) | Add a readable model-free workload preview, newcomer walkthrough and scoped contribution tasks.                                             | Engineering improvement: inspect planned work with Python alone. No new inference experiment or performance gain.                                                                                                                                                                                                                                                                                                                                      |

Commit [`65ef8e05`](https://github.com/huihoudantuiren/linger/commit/65ef8e05)
refreshes the visual README and adds a standard-library reader
for two published service studies, with checksum and table validation, JSON
output and a regenerable results figure. **Engineering improvement only:**
it adds no inference experiment or measured scheduling speedup.

Commit [`360e5007`](https://github.com/huihoudantuiren/linger/commit/360e5007)
skips redundant queue sorts while preserving live
priority semantics. Compared with `366ef96a`, refresh time falls 19.40% / 42.94%
at 32 / 128 waiters and 128-waiter burst time falls 12.03%, across seven CPU
pairs per condition. The one-waiter burst regresses 18.19%; frequent priority
changes show no consistent wall-time gain, and 128-waiter churn process CPU
time rises 68.86%. Two rejected candidates and all cells remain
in the [component report](docs/dynamic-scheduling/queue-order-results.md).

A [follow-up investigation](docs/dynamic-scheduling/queue-reinsert-results.md)
rejected two incremental-reordering candidates: small-queue gains came with
large-queue CPU regressions, and same-source controls exceeded the declared
CPU-repeatability bound. **No new runtime speedup was accepted.** This follow-up
adds boundary regression tests, explicit benchmark controls and a result reader
that rejects incomplete or incompatible evidence; the production queue remains
unchanged. All rejected and interrupted runs are retained.

The real CPU experiments use bounded, supplied workflows with the pinned
Qwen3-0.6B model; they do not establish full-application or GPU speedups. Cache
capacity and prefill-thread changes spend additional resources. Synthetic
model timers, real inference, failed qualifications and different timing
boundaries must remain separate. See each linked report for hardware, exact
baselines, metric definitions, paired statistics and reproducible evidence.

For future changes, add the development commit, comparison baseline, measured
benefit, resource/latency regressions, sample counts and evidence link here.
Record an unmeasured, unsuccessful or reverted attempt as such. Merge commits
do not represent additional experiments.

</details>

<details>
<summary>Detailed earlier benchmark summaries, controls and caveats</summary>

### Initial real-workflow results

Small accepted paired samples relative to Native scheduling show:

| Scenario         | Pairs | Urgent completion time | Ordinary A completion time | Throughput |
| ---------------- | ----: | ---------------------: | -------------------------: | ---------: |
| Queued urgent    |     2 |                 -73.3% |                     +66.2% |     +21.8% |
| Mixed length     |     4 |                 -71.9% |                     +48.2% |      -6.8% |
| Competing urgent |     2 |                 -50.5% |                    +105.6% |      -9.3% |

These are conditional small-sample observations from 45 attempts (34 accepted,
11 failed), not a universal improvement. **There is no stable end-to-end overall
speedup or stable overall advantage over the historical Dynamic comparator.**
A later prompt optimization was interrupted at its 88 C thermal limit and
reverted; it contributes no successful performance claim.
[Definitions, hardware, data and limitations](docs/dynamic-scheduling/real-benchmark.md).

### Tool and cache priority: changes and measured results

The optional runtime policy now adjusts the existing Task queue from tool-wait,
tool-return and recent model cache-read observations. It is **disabled by
default**. Adjustments expire, explicit Human priorities and starvation
protection remain authoritative, and reordering cannot bypass tool safety or
confirmed cleanup. Cache-read history is an affinity hint; this policy does
not manage actual KV residency, offload or prefetch.
[Implementation and configuration](docs/dynamic-scheduling/tool-kv-priority.md).

A controlled CPU experiment with Qwen3-0.6B, one inference thread and a **64 MiB
native RAM cache** observed less recomputation when a resumed Task ran before
three cold Tasks. Both arms kept native caching enabled at the same capacity.
The following medians and paired changes describe **two completed measured
pairs**, with identical generated tokens and tool effects:

| Metric                                                                  | Existing semantic order | Runtime priority | Paired change |
| ----------------------------------------------------------------------- | ----------------------: | ---------------: | ------------: |
| Complete experiment sequence, including earlier inference and tool work |                19.232 s |         14.457 s |       -24.83% |
| Four-Task queued batch                                                  |                13.345 s |          8.474 s |       -36.49% |
| Queued-batch throughput                                                 |           0.300 Tasks/s |    0.472 Tasks/s |       +57.46% |
| Cold Tasks' mean flow time                                              |                 4.828 s |          6.072 s |       +25.76% |

The resumed request evaluated 29 input tokens instead of 306, reusing 277.
The 128 MiB control showed no overall gain, and the tool-only/cache-only
ablations showed no established advantage from combining the signals. The
measured matrix is **incomplete: 32 planned, 13 passed, one tool timeout and
18 not run**. These are preliminary, constructed capacity-pressure results,
not a full Linger workflow or GPU speedup. The throughput boundary excludes
the earlier inference and tool work; complete-sequence time includes it.
[Protocol, all attempts, numeric data and reproduction](docs/dynamic-scheduling/cache-priority-results.md).

A subsequent persistent-service CPU experiment completed **24/24 measured
cells**, three paired rounds in each of four scenarios. Returning Tasks saved
25.03% of computed inputs at a 32 MiB cache budget, reducing complete-service
time by 22.45% with short tools and 18.42% with 2 s tools. The constrained
short-tool case delayed the last Task's first response by 205.74%. With 128 MiB,
native continuation reuse was already 91.83% and reordering saved no computed
inputs; changing prefixes increased total time by 10.06%. These are supplied,
one-token workflows with production queue components, not full application or
GPU results. [Research, all attempts and reproduction](docs/dynamic-scheduling/persistent-service-results.md).

A [configurable persistent-service scenario](docs/dynamic-scheduling/service-scenario.md)
now combines staggered arrivals, Task priorities, input/output sizes, tool delays
and prefix stability in one JSON workload. Its planning mode needs no model;
real CPU inference remains opt-in. The included mixed scenario makes twelve
dependent calls across four Tasks and carries no new speedup claim.
Its [first qualification](docs/dynamic-scheduling/service-scenario-qualification.md)
completed all calls but failed paired output equality, leaving no valid
performance comparison.

A separate [cache-budget follow-up](docs/dynamic-scheduling/service-cache-tuning-results.md)
passed output equality with explicit CPU attention settings. Across two paired
rounds, increasing native cache from 64 to 128 MiB reduced complete-service time
by 27.05% under semantic scheduling and 26.56% with runtime hints, costing about
71–73 MiB more peak model-server RSS. At equal 128 MiB capacity, runtime hints
saved another 5.99% time but increased maximum Task first-response latency by
47.13%. These are bounded CPU configuration results, with a memory cost and
latency tradeoffs, not a new production scheduling algorithm or universal gain.

A [bounded prefill experiment](docs/dynamic-scheduling/prefill-parallelism-results.md)
kept the cache at 128 MiB and increased prompt-processing threads from one to
two, leaving decoding at one thread. Three paired CPU rounds reduced complete
time by 49.17% with semantic scheduling and 37.34% with runtime hints. This
spends more concurrent CPU capacity; with runtime hints, moving to two threads
also increased CPU seconds by 23.18%.
That runtime comparison also delayed the mail Task's completion by 8.30%.
At equal two-thread capacity, runtime hints were 17.63% slower than semantic
scheduling, so the fastest tested configuration in this workload used semantic
scheduling. All twelve measured cells passed output equality; this does not
establish a production or resource-free scheduling improvement.

Earlier real CPU KV persistence/prefetch/warm-up measurements found no stable
gain over native RAM caching (combined total time: -0.6% across three pairs).
The fork also includes offline headroom analysis, native Pi admission checks
and tool-granularity experiments; scripted-model results are labeled separately.
[Research index](docs/dynamic-scheduling/README.md).

</details>

## License and attribution

Upstream Linger is developed by **SimplexAI and its contributors**; original
copyright belongs to **SIMPLEX AI TECHNOLOGIES PTE. LTD.** This experimental
scheduling fork is maintained by [Chao Liu](https://github.com/huihoudantuiren).

The original [modified Apache License 2.0](LICENSE) and [NOTICE](NOTICE) are
preserved, including additional hosted-service and frontend attribution terms.
This is not MIT or unmodified Apache-2.0. [Contribution boundaries](docs/fork/provenance.md).

<details>
<summary>Upstream Linger — original README and credits</summary>

<!-- BEGIN PRESERVED UPSTREAM README -->

## Upstream README (preserved)

The original project description, links, benchmarks, releases and contribution
credits below describe upstream Linger. They are not new results or releases
of this scheduling fork.

---

<p align="center"><img src="assets/logo-horizontal.svg" width="360" alt="Linger"></p>

<p align="center"><b>Linger is an open-source personal agent with a Claude-class brain running locally on your PC.</b></p>

<p align="center">
  <b>Open-Source</b>&nbsp;&nbsp;·&nbsp;&nbsp;<b>Local AI</b>&nbsp;&nbsp;·&nbsp;&nbsp;<b>Consumer Macs &amp; PCs</b>
</p>

<p align="center">
  <a href="https://docs.heylinger.com/"><img height="28" alt="Documentation" src="https://img.shields.io/badge/Docs-0975ce?style=for-the-badge"></a>
  <a href="https://github.com/simplexai-labs/PolyStrata"><img height="28" alt="Powered by PolyStrata" src="https://img.shields.io/badge/Powered%20by-PolyStrata-1a1a16?logo=github&logoColor=white&amp;style=for-the-badge"></a>
  <a href="https://github.com/Niko1221/Strata"><img height="28" alt="Powered by Strata" src="https://img.shields.io/badge/Powered%20by-Strata-1a1a16?logo=github&logoColor=white&amp;style=for-the-badge"></a>
</p>

<p align="center">
  <a href="https://discord.gg/bmgnw6pdZ7"><img height="28" alt="Join our Discord" src="https://img.shields.io/badge/Discord-5865F2?logo=discord&amp;logoColor=white&amp;style=for-the-badge"></a>
  <a href="https://x.com/HeyLingerAI"><img height="28" alt="Follow on X" src="https://img.shields.io/badge/@HeyLingerAI-000000?logo=x&logoColor=white&amp;style=for-the-badge"></a>
  <a href="https://www.youtube.com/@HeyLingerAI"><img height="28" alt="YouTube" src="https://img.shields.io/badge/YouTube-FF0000?logo=youtube&logoColor=white&amp;style=for-the-badge"></a>
  <a href="https://www.reddit.com/user/HeyLinger/"><img height="28" alt="Reddit" src="https://img.shields.io/badge/Reddit-FF4500?logo=reddit&logoColor=white&amp;style=for-the-badge"></a>
</p>

<p align="center"><a href="assets/linger-story.mp4"><picture><source media="(prefers-reduced-motion: reduce)" srcset="assets/linger-story-poster.jpg"><img src="assets/linger-story.webp" width="900" alt="Linger in 28.5 seconds: a metal laptop opens, sets up a local model and connects apps. Mail, chats and meetings become shared memory. One request assembles an agent team; an agent uses the browser and waits for approval before sending an email. A timely reminder leads to a calendar booking, then the laptop closes."></picture></a></p>

- **A Claude-class brain, running locally.** A 125B model on a 12 GB GPU, on everyday Macs and PCs.
- **The Grok Bot experience on your PC.** Zero token fees for local inference.
- **A loyal AI sidekick.** It remembers what matters, proactively gets things done, and keeps your data on your device.

## Cool features

### Local models: A Claude-class brain on a 12 GB GPU

<a href="docs/local-inference.md"><img src="assets/feature-local-moe.webp" width="100%" alt="Local models: run a 125B model on a 12 GB GPU, powered by PolyStrata. Two panels compare the same model, Qwen3.8-Flash-Next (125B), whose 2-bit file is 39 GB. GPU only, the baseline: the whole model has to fit on the card; it slides onto a 12 GB GPU, only 12 GB fits and the other 27 GB has nowhere to go, so it needs 39 GB or more of VRAM, more than an RTX 5090. With PolyStrata: for each token a router picks a few experts and sends it down a wire to where they sit. The experts used most stay on the 12 GB GPU, those used sometimes wait in 64 GB of RAM and those used rarely on the SSD. An expert in RAM that keeps being picked moves up to the GPU, and one picked on the SSD is read into RAM. Result: 45.5 tokens per second on a 12 GB RTX 3060"></a>

Efficient AI model–harness co-design brings a full local agent to consumer Macs and PCs. Our MoE inference engine, PolyStrata, keeps a model's busiest experts on your GPU and the rest in RAM or on SSD, so larger models run with less GPU memory: the **125B** Qwen3.8-Flash-Next runs on a **12 GB card** with 64 GB of RAM. The model runs on your own machine instead of a remote server, so there is no cloud bill and no token fee.

<details>
<summary><b>Speed:</b> how fast seven MoE models write on 8, 12 and 32 GB GPUs</summary>

<table>
  <tr>
    <th align="center" width="2200">Writing, tokens per second</th>
    <th align="center" width="2600">Laptop RTX 4070<br>8 GB</th>
    <th align="center" width="2600">RTX 3060<br>12 GB</th>
    <th align="center" width="2600">RTX 5090<br>32 GB</th>
  </tr>
  <tr><td>Qwen3.8-Flash-Next</td><td align="center">—</td><td align="center">45.5</td><td align="center">179</td></tr>
  <tr><td>LFM2.5-24B-A2B</td><td align="center">70–73</td><td align="center">97.8</td><td align="center">480–485</td></tr>
  <tr><td>Flint 40B-A2.5B</td><td align="center">61–63</td><td align="center">65.5</td><td align="center">251–252</td></tr>
  <tr><td>Qwen3.6-35B-A3B</td><td align="center">94–100</td><td align="center">91.8</td><td align="center">394–395</td></tr>
  <tr><td>Ornith 1.5</td><td align="center">76–82</td><td align="center">80–82</td><td align="center">316–319</td></tr>
  <tr><td>Gemma 4 26B-A4B</td><td align="center">92–93</td><td align="center">78.0 (Q4 file)</td><td align="center">353–356</td></tr>
  <tr><td>Tiel Coder 35B-A3B</td><td align="center">83</td><td align="center">78.8</td><td align="center">337–345</td></tr>
</table>

Full results (**5 more models**!) can be found in [PolyStrata](https://github.com/simplexai-labs/PolyStrata#how-fast-is-it).

</details>

### Model Autopilot: The smartest model your machine can run

<a href="docs/local-inference.md#planning"><img src="assets/feature-model-autopilot.webp" width="100%" alt="Model Autopilot: the smartest model your machine can run. Top left, architecture search in our lab: 49 language models, the llama.cpp and PolyStrata engines, weights from IQ1_M to Q8_0, context from 64K to 256K with q8 or q4 KV, tested tier by tier on NVIDIA 8 to 96 GB and Mac 16 to 128 GB. It feeds the catalog. Top right, recommendation on your computer at install: 1 detect your GPU, VRAM, RAM and bandwidth; 2 fit: weights and KV stay in memory with 64K context or more, and MoE experts can wait in RAM; 3 rank the smartest first by SimplexAI score, then the fastest; 4 install, counted only after it answers a real question. Bottom, what your machine gets on the SimplexAI score scale, zoned Everyday helper 25 to 35, Capable assistant 35 to 50, Frontier class 50 to 60 and Cutting edge 60 to 80. Cloud models above the scale: Gemini 2.5 Pro 34.9, Claude Sonnet 4.6 53.6, Claude Opus 4.6 58.7, GPT-5.5 62.7. Machines below it, each with its device mark and its model publisher's mark: Mac 16 GB, Spark-X2.6-4B, 31.5; Mac 24 GB, Underdog-Saluki-27B, 48.4; RTX 8 GB, Qwen3.8-Flash-Next, 51.9; RTX 12 GB, Qwen3.8-Flash-Next, 54.8; RTX 24 GB, Qwen3.8-Flash-Next, 59.3. How the score is made, roughly: 38% coding, 19% research, 19% professional work, 14% knowledge and 10% human preference, minus the compression loss"></a>

One command detects your hardware, recommends the best model, installs it and checks it. In our lab we run an architecture search: 49 language models, two inference engines, quantizations from 1-bit to 8-bit and context windows from 64K to 256K, tested tier by tier on NVIDIA cards and Macs. On your computer, the installer reads your GPU, memory and bandwidth, keeps only what fits with at least a 64K context, picks the smartest model and then the fastest, and counts it as installed only after it answers a real question.

<details>
<summary><b>By machine:</b> what each Mac and RTX tier gets, how fast it writes and which cloud model it matches</summary>

<!-- BEGIN GENERATED: public-tiers tiers, from llm-inference-lab docs/public-tiers.json; run scripts/public_tiers_sync.py there, do not edit here -->

<table>
  <tr>
    <th align="left" width="2400">Hardware</th>
    <th align="left" width="2600">Recommended model</th>
    <th align="center" width="1500">Writing, tok/s</th>
    <th align="center" width="1200">SimplexAI</th>
    <th align="left" width="2700">Compares with</th>
  </tr>
  <tr><td>Mac 16 GB</td><td>Spark-X2.6-4B Q4_K_M</td><td align="center">41</td><td align="center">31.5</td><td>≈ Gemini 2.5 Pro</td></tr>
  <tr><td>Mac 24 GB</td><td>Inkling 2 Mini UD-IQ3_XXS</td><td align="center">29.9</td><td align="center">53.4</td><td>≈ Claude Sonnet 4.6</td></tr>
  <tr><td>Mac 32 GB</td><td>Inkling 2 Mini UD-Q4_K_M</td><td align="center">30</td><td align="center">54.2</td><td>≈ Claude Sonnet 4.6</td></tr>
  <tr><td>Linux NVIDIA 8 GB + 32 GB</td><td>Inkling 2 Mini UD-Q3_K_XL</td><td align="center">50</td><td align="center">53.9</td><td>≈ Claude Sonnet 4.6</td></tr>
  <tr><td>Linux NVIDIA 12 GB + 32 GB</td><td>Inkling 2 Mini UD-Q3_K_XL</td><td align="center">68</td><td align="center">53.9</td><td>≈ Claude Sonnet 4.6</td></tr>
  <tr><td>Linux NVIDIA 24 GB + 64 GB</td><td>Qwen3.8-Flash-Next GSQ-RCO IQ2_XS†</td><td align="center">128.5</td><td align="center">58.8</td><td>≈ Claude Opus 4.6</td></tr>
</table>

Full benchmarks, test conditions, and scoring details: [docs.heylinger.com/hardware/benchmarks](https://docs.heylinger.com/hardware/benchmarks).

<!-- END GENERATED: public-tiers tiers -->

</details>

### Wiki and memory: It remembers your business

<a href="docs/wiki-and-memory.md"><img src="assets/feature-locomo.webp" width="100%" alt="Wiki and memory: 95% on the LoCoMo memory benchmark. LoCoMo accuracy on questions about long conversations, higher is better: Linger 95%, Zep 94.7%, Mem0 92.5%, EverMemOS 92.3%, Hindsight 92%, Backboard 90%, MemOS 88.83%, Memobase 75.78%, Letta 74%, GPT-4o-mini Full Context 72.9%, OpenAI Memory 52.9%"></a>

Tell one agent, and every agent knows. Another Me reads back through your inbox, then each night files your mail, chats and meetings into wiki pages that every agent can search. It keeps the information, preferences and decisions that matter across conversations, on your device instead of in a provider's account.

<details>
<summary><b>How it works:</b> your sources become wiki pages every night, and every agent searches them</summary>

<a href="docs/wiki-and-memory.md"><img src="assets/card-memory.webp" width="100%" alt="Wiki and memory: tell one agent, every agent knows. Your sources, Gmail, Outlook, Slack, Calendar, meetings, files and agent chats, flow into a nightly update at 00:00. A model proposes edits section by section: add “Pricing: $48k, 200 seats”, rewrite the Directions with a reason, add the open item “revised quote”; every edit is checked against the page it replaces. The checked edits land in the personal wiki, a graph with one page per entity: clients Acme and Globex, contacts Dana Lee and Sam Park, the project Acme rollout, the sessions Weekly sync and Acme call. The pages move aside to make room, a new Topic page, Pricing, joins the graph and the Acme rollout page lights up. Then an agent searches for “Acme rollout pricing, 200 seats, revised quote”: the rest of the graph dims and three pages are ranked, 1 Pricing, 2 Acme rollout, 3 Acme call"></a>

</details>

### Proactive Another Me: It speaks up when it matters

<a href="docs/proactive.md"><img src="assets/card-proactive.webp" width="100%" alt="Proactive Another Me: it speaks up when it matters. On the left, Another Me decides on each event along a timeline; on the right, your chat with it. Mon 09:12, Gmail, Dana Lee asks for the quote by Friday: general rules, due later, so it follows up later and sets a check for Wed 09:00. Mon 10:40, Slack #random asks about lunch: not yours, it stays silent. Mon 21:30, the standup moved to 10:00: it changed, so it tells you now, and the chat shows “Standup moved to 10:00 tomorrow.” At 22:00 the sun turns to a moon and quiet hours begin: Mon 23:10, a newsletter is only recorded, and the chat notes that nothing is sent from 22:00 to 08:00. Wed 09:00, Monday's check comes back and it tells you “Dana's revised quote is due Friday.” Wed 11:20, Tom at Acme signed the order: your rule for client replies says tell now, so it does"></a>

It reaches out first. Another Me watches your inbox, calendar and Slack, follows up and moves work forward, and messages you only when something needs you. And it improves itself recursively: every night it reads how its own messages landed and rewrites the rules it decides by, so every "not now" makes tomorrow's judgment sharper.

#### How it learns: recursive self-improvement, every night

Every message Another Me sends on its own is also a test. Each night, Dreaming reads how those messages landed and rewrites the rules Another Me decides by; the next day it decides with the new rules, and how those land feeds the next night. No retraining: what it learned stays a short list of rules.

<details>
<summary><b>Implicit reinforcement:</b> push back on the same kind twice, and it becomes a rule</summary>

You never state the rule; Another Me reads it from how you react. Want it sooner twice, and it tells you right away; turn it down twice, and it stays quiet.

<a href="docs/proactive.md#learning-rules"><img src="assets/proactive-learn-sooner.webp" width="100%" alt="How it learns: wanted it sooner twice, now it tells you right away. Wed, Oct 28: Another Me reminds you the AWS invoice is due today, and you reply “Today? It came in last week. I'd rather have heard when it arrived.” That night, Dreaming keeps a clue: AWS invoice, vendor invoices, tell now, seen 1. Wed, Nov 4: the Figma invoice is due soon, and you reply “Again, should have pinged me when it came.” That night a second clue of the same kind arrives, and the two become one rule in Your rules: Vendor invoices → Tell now"></a>

<a href="docs/proactive.md#learning-rules"><img src="assets/proactive-learn-fewer.webp" width="100%" alt="How it learns: didn't need it twice, now it stays quiet. Mon, Nov 2: Another Me tells you your Uniqlo order is out for delivery, and you reply “No need to tell me this.” That night, Dreaming keeps one clue for deliveries, stay silent, seen 1. Thu, Nov 5: it tells you your Muji package arrives tomorrow, and you react with a yawn. That night the same clue counts it, seen 2, and becomes an area rule: Deliveries → Stay silent"></a>

</details>

<details>
<summary><b>Direct response:</b> say how you want it, and one Dreaming makes it a rule</summary>

No second time needed. Name the kind and it changes whether you are told; name the hour and it changes when.

<a href="docs/proactive.md#learning-rules"><img src="assets/proactive-learn-direct.webp" width="100%" alt="How it learns: say it directly, and one Dreaming makes it a rule. Named the kind: on Thu, Oct 29 Another Me reminds you Acme is waiting on your revised quote, and you reply “Wait, they replied Monday? When a client replies, tell me right away.” Dreaming reads the kind, client replies, and the decision, tell now; no clue is needed, and after one Dreaming Your rules has Client replies → Tell now. Named the hour: at 21:40 the same day it tells you tomorrow's standup moved, and you reply “Not at this hour. Stuff like this can wait on my list.” Dreaming reads the kind, meeting changes, the window, after 21:00, and the decision, follow up later; other hours are unchanged and it is never silent. After one Dreaming: Meeting changes, after 21:00 → Follow up later"></a>

</details>

### More features

- **[Desktop and browser](docs/desktop-and-browser.md):** Your apps, your Chrome, already signed in. Agents open the apps on your Mac, Windows PC or Linux desktop and click and type the way you do, and on a Mac or Windows PC they work in your everyday Chrome with the sign-ins you already have.
- **[Agent teams](docs/team-md.md):** One plan for every agent. When a job needs more than one agent, Another Me brings in the agents you have, creates the ones it is missing, and writes one `team.md` that they all follow.
- **[Task delegation](docs/task-delegation.md):** Long work runs in the background while the chat stays with you. An agent hands long work to background copies of itself and keeps talking with you while the work runs.
- **[Model scheduling](docs/model-scheduling.md):** One model, many agents, your work first. Every agent, approval and background job shares the local model, so work you are waiting for starts at once and background work waits until the model is quiet.
- **[Bring your own runtime](docs/local-inference.md):** Claude Code, Codex or Pi, on your GPU or your subscription. Each runs as it always does, on local models or on the plan you already pay for.
- **[Voice](docs/voice.md):** Record a meeting with a live transcript, ask what was said, and hand the follow-ups to Another Me.

## Quick start

### Option 1: the desktop app (Beta)

> [!NOTE]
> The desktop app is currently in **Beta** and under active development. You may
> run into rough edges during installation or updates (for example, Windows
> SmartScreen warnings while the Windows installer is unsigned, or a longer
> first-run setup while local runtimes and models download). If something fails,
> see [Install the desktop app](https://docs.heylinger.com/install/desktop-app),
> ask in [Discord](https://discord.gg/bmgnw6pdZ7), or
> [open an issue](https://github.com/simplexai-labs/linger/issues).

For one person on one computer. Choose your platform below. The app
opens Linger, connects this computer and runs its agents. **Quick Install** on its
setup screen sets up a Linger server on this computer too.

| Platform                                                                                       | Package                                                                                            |
| ---------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------- |
| [macOS 14.0 or later, Apple silicon](https://github.com/simplexai-labs/linger/releases/latest) | `Linger-<version>-macos-arm64.dmg`                                                                 |
| [Windows x64](https://github.com/simplexai-labs/linger/releases/latest)                        | `Linger-<version>-windows-x64-setup.exe`, or `-windows-x64-portable.zip` to run without installing |
| [Linux x64](https://github.com/simplexai-labs/linger/releases/latest)                          | `Linger-<version>-linux-x64.tar.gz` (glibc 2.35 or newer)                                          |

There is no package for Intel Macs; use Docker Compose there. Check each
download against `SHA256SUMS.txt` from the same release.

See [Install the desktop app](https://docs.heylinger.com/install/desktop-app)
for the install steps and for help when setup fails.

### Option 2: Docker Compose

For a server that several computers share, or to build from source. You need
Docker with Compose and at least 5 GiB of memory for its virtual machine.

```bash
git clone https://github.com/simplexai-labs/linger.git
cd linger
cp .env.example .env
docker compose up --build --detach --wait
```

Create the owner account. As written, it signs in as `owner@linger.local` with
the test password `test1234`; replace either one to use your own:

```bash
printf '%s\n' 'test1234' | docker compose exec -T teamhub \
  teamhub-account create-owner --email owner@linger.local --password-stdin
```

Change the test password in **Settings › Account** before other people can
reach the server.

Open <http://localhost:3000> and sign in. The app then shows the commands that
connect your computer. See
[Install with Docker Compose](https://docs.heylinger.com/install/docker-compose)
to serve other computers on your network and to turn on voice.

#### Local models

The Compose containers run only the Linger server; models and agents run on the
computer you connect. Run the guided installer on that computer:

```bash
# macOS (Apple silicon) or Linux
./scripts/install/install.sh
```

```powershell
# Windows (x64, ordinary non-elevated PowerShell)
powershell -ExecutionPolicy Bypass -File .\scripts\install\install.ps1
```

It checks your hardware, installs and verifies a local model after your
approval, and connects `linger-computer` to your Linger server. Pass `--help`
for day-2 commands (`--status`, `--up`, `--remove`), or see
[Bring your own runtime](docs/local-inference.md) for other model setups.

If Compose ports are busy, the installer offers to select free ports. It saves
LiveKit's port mappings and matching RTC startup arguments in
`.local/compose.ports.yml` and enables the override through `.env`. This requires
Docker Compose 2.24.4 or later. Rerunning the installer reuses those ports.

## Learn more

The full documentation lives at **[docs.heylinger.com](https://docs.heylinger.com/)**.

<table>
  <tr>
    <th width="180" align="left"><img src="assets/learn/set-up.svg" width="18" height="18" alt="">&nbsp;Set up</th>
    <th width="520" align="left">What it covers</th>
  </tr>
  <tr>
    <td><a href="https://docs.heylinger.com/install/desktop-app">Desktop app (Beta)</a></td>
    <td>Install the app, or build it from source.</td>
  </tr>
  <tr>
    <td><a href="https://docs.heylinger.com/models/choose-a-runtime">Choose a runtime</a></td>
    <td>Claude Code, Codex or Pi, on local models or a subscription.</td>
  </tr>
  <tr>
    <td><a href="docs/self-hosting.md">Self-hosting</a></td>
    <td>Run it with Docker Compose to serve several computers.</td>
  </tr>
  <tr>
    <td><a href="docs/self-hosting.md#troubleshooting">Troubleshooting</a></td>
    <td>Fixes for when something does not start.</td>
  </tr>
</table>

## Contributors

<p>
  <a href="https://github.com/simplexai-labs/linger/graphs/contributors">
    <img alt="Linger contributors" src="https://raw.githubusercontent.com/simplexai-labs/linger/contributors/contributors.svg" />
  </a>
</p>

New here? Read the [contribution guide](CONTRIBUTING.md) and pick a [good first issue](https://github.com/simplexai-labs/linger/issues?q=is%3Aissue%20state%3Aopen%20label%3A%22good%20first%20issue%22).

## Community & Contact

Choose the channel that best fits your question:

- [GitHub Issues](https://github.com/simplexai-labs/linger/issues): report reproducible bugs and track engineering work. Read the [contribution guide](CONTRIBUTING.md) before opening one.
- [Email](mailto:tonyzhang@simplexai.com): write to tonyzhang@simplexai.com for anything that does not fit an issue.
- [Security policy](SECURITY.md): report a vulnerability privately, never in a public issue.

Star Linger on GitHub to follow along, and choose **Watch → Custom → Releases** to hear about every new release.

<a href="https://github.com/simplexai-labs/linger"><img src="assets/github-star.webp" width="100%" alt="Starring simplexai-labs/linger on GitHub: the camera zooms in on the Star button, which shows 349; a click turns it into Starred 350"></a>

## Acknowledgements

Linger is built on these open-source projects:

- **[PolyStrata](https://github.com/simplexai-labs/PolyStrata):** Runs local models, keeping the experts a model uses most on your GPU.
- **[Strata](https://github.com/Niko1221/Strata):** The inference engine PolyStrata is built on. It runs Qwen3.8-Flash-Next.
- **[BlockNote](https://github.com/TypeCellOS/BlockNote), [Yjs](https://github.com/yjs/yjs) and [Hocuspocus](https://github.com/ueberdosis/hocuspocus):** Power the documents that people and agents edit together.
- **[Hindsight](https://github.com/vectorize-io/hindsight):** Where agent memory's fact extraction and search come from.
- **[Cua](https://github.com/trycua/cua):** Lets agents use the apps on your desktop.
- **[LiveKit](https://github.com/livekit/livekit):** Carries the audio for voice and meetings.
- **[River](https://github.com/riverqueue/river):** Runs TeamHub's background jobs.
- **[NOTICE](NOTICE):** Lists every third-party component, what we adapted from it, and the license that applies.

Thank you to the open-source community for libraries this powerful and this simple: they let us focus on the product itself, and we hope our projects will in turn give everyone an easier-to-use knowledge base.

## Feature Request

Have an idea? [Open a feature request](https://github.com/simplexai-labs/linger/issues/new?template=feature_request.yml) and describe the problem it would solve.

## Star History

<a href="https://www.star-history.com/#simplexai-labs/linger&type=date&legend=top-left">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=simplexai-labs%2Flinger&type=date&theme=dark&legend=top-left" />
    <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/svg?repos=simplexai-labs%2Flinger&type=date&legend=top-left" />
    <img alt="Star History Chart" src="https://api.star-history.com/svg?repos=simplexai-labs%2Flinger&type=date&legend=top-left" />
  </picture>
</a>

## License

This repository is licensed under the [Linger Open Source License](LICENSE),
based on Apache 2.0 with additional conditions. [NOTICE](NOTICE) lists
third-party code and the logos and images that this license does not cover.

<!-- END PRESERVED UPSTREAM README -->

</details>
