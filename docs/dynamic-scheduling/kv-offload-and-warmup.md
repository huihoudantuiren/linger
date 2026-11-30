# KV persistence, prefetch and static-prefix warm-up

Reviewed and measured on 2026-11-30. Experimental fork base:
`7e9b41f9d6ca23e9e0eb54fffaed0e188c4f2c23`.

**Combining manual KV persistence, tool-time prefetch and static warm-up did
not establish a stable improvement over the backend's native RAM cache.**
Complete sequence time changed by **-0.6%** across three paired repeats,
with individual changes from **-4.8% to +2.9%**. Negative means less time.
Warm-up shortened the first request after arrival, but moved approximately
4.4 seconds of work before that arrival.

These are real CPU Qwen inference and KV save/restore measurements, not GPU
offload measurements, a 30B comparison, or a full Linger speedup. Production
scheduling and upstream cache implementations were not changed.

## Existing upstream behavior

Upstream Linger implements static-prefix warm-up for **PolyStrata**, including
`prefill_only`, a RAM residence hint and an anchor. See
[Pi warm-up](../../apps/computer/local-daemon/internal/provider/native/pi_prefix_warmup.go),
[engine gating](../../apps/computer/local-daemon/internal/localmodels/prefix_warmup.go)
and [daemon coordination](../../apps/computer/local-daemon/internal/daemon/prefix_warmup.go).
This is upstream work, not this fork's contribution. The gate accepts
`polystrata`/`strata`, not ordinary llama.cpp servers.

Read-only checks of the historical shared llama.cpp service found five slots,
a 52,480-token per-slot context and no enabled metrics endpoint. No shared
slot was saved, restored, cleared or warmed. The proxy count remained 1,934 of
its existing 2,000-request budget. Native backend caching must be a baseline.

## Cache counters from the historical 30B qualification

The P3 trace used in the [time partition](offline-headroom.md) contains
`usage.prompt_tokens_details.cached_tokens`. The new read-only audit binds its
proof, metrics, strict audit, trial and proxy log to the partition's original
hashes. Every request is accounted for; no new inference was used.

| Role | Requests | With usage | Prompt tokens with usage | Reported cached tokens | Token-weighted cached fraction |
| ---- | -------: | ---------: | -----------------------: | ---------------------: | -----------------------------: |
| Task |       20 |         18 |                  173,679 |                153,333 |                          88.3% |
| Meta |       21 |         21 |                  307,979 |                295,648 |                          96.0% |
| All  |       41 |         39 |                  481,658 |                448,981 |                          93.2% |

The two requests without usage ended in client disconnects. They remain in
the request denominator and are **unknown**, not zero-cache requests or hits.
All 39 reported requests reused some tokens; the median per-request fraction
was 99.0%. [Numeric rows](kv-offload/p3-requests.csv) and
[provenance](kv-offload/p3-manifest.json) retain these boundaries.

This is one qualified, scripted three-Task workload with artificial tool
waits, not a representative sample of personal use. Reported cached tokens
do not identify a memory tier, transfer, eviction or GPU bytes freed. The
remaining 6.8% of reported prompt tokens are not a wall-time speedup ceiling:
they include new content, and compute cost is not linear in token count.
These observations weaken the hypothesis that this workflow repeatedly
recomputes its entire history after tools.

## Literature and technical direction

Precomputing a static prefix, retaining context, and bringing evicted context
back before a tool returns avoid different costs. These primary sources were
reviewed on 2026-11-30. Their gains are not Linger results.

| Source                                                                                                                                           | Relevant mechanism                                                                                                                                                       | Consequence for this fork                                                                                                                                                                               |
| ------------------------------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [InferCept, ICML 2024](https://proceedings.mlr.press/v235/abhyankar24a.html)                                                                     | Manages interrupted inference contexts around external interactions.                                                                                                     | Compare retention, offload and recomputation with their actual costs. An application queue alone cannot manage GPU KV state.                                                                            |
| [KVFlow, 2025 preprint](https://arxiv.org/html/2507.07400v1)                                                                                     | Uses workflow dependencies to prioritize contexts and prefetch them in a modified SGLang backend.                                                                        | DAG visibility and backend residency states are prerequisites, absent from a generic chat API.                                                                                                          |
| [EfficientAgent, September 2026 preprint](https://arxiv.org/html/2609.33762v1)                                                                   | Relates useful offload to the reusable working set, host capacity and transfer-versus-compute cost. Most controlled policy comparisons use dependency-preserving replay. | Context must survive in the host tier until reuse. Writing every context can waste bandwidth; results differ across hardware and cache sizes. Measure existing hits and capacity first.                 |
| [TripleKV, November 2026 preprint](https://arxiv.org/html/2611.25112v1)                                                                          | Predicts tool completion and prefetches SSD state into host DRAM, prioritizing demand reads and protecting prefetched blocks through replacement policy.                 | Avoids reserving GPU memory too early. This is modified vLLM under concurrent-agent cache pressure, not an existing generic endpoint or evidence that eager GPU prefetch helps lightly loaded services. |
| [SGLang HiCache](https://docs.sglang.io/docs/advanced_features/hicache_best_practices)                                                           | Configurable host/storage tiers, write policies and prefetch completion policies.                                                                                        | Tier budgets and miss behavior are experimental variables. Switching the inference stack changes the baseline.                                                                                          |
| [LMCache lazy offload](https://docs.lmcache.ai/mp/lazy_offload.html) and [cache management](https://docs.lmcache.ai/mp/kv_cache_management.html) | Deferred stores validate block identity; small pending stores can remain unflushed while idle. Some multiprocess management commands are documented as forthcoming.      | Bursty traffic can differ from continuous serving. Do not assume arbitrary move/pin/prefetch APIs exist in the installed version.                                                                       |
| [llama.cpp API at the inspected shared commit](https://github.com/ggml-org/llama.cpp/blob/0e4e925/tools/server/README.md)                        | Native RAM prompt caching and explicit slot save/restore when configured.                                                                                                | Native caching is the strong baseline. `--kv-offload` controls device placement, not a tool-triggered eviction policy. Logical slot state and buffer allocation are distinct.                           |

Our inference is to prioritize **existing cache reuse and bounded static
warm-up** before automatic offload. Investigate tool-time prefetch when actual
evictions or costly demand restores occur. A production policy also needs
model/tokenizer/context/KV-format identity, private cache namespaces,
cancellation, bounded bytes and demand priority. That policy is not implemented
or claimed by this experiment.

## Controlled real-model experiment

The [original protocol](kv-offload-protocol.md) predates qualification and
declares six arms, separate qualification and three measured rounds with
rotating order. A [protocol amendment](kv-offload-warmup-amendment.md) records
one failed zero-output warm-up assumption before the measured matrix.

Hardware: dual Intel Xeon Gold 5220R, 48 physical / 96 logical CPUs, approximately
503 GiB RAM, Ubuntu 24.04.2, Python 3.12.8. Each owned server used one inference
thread, one batch thread, a 1,024-token context and one execution slot. GPU
execution was disabled in the CPU-only binary. At most one bounded SQLite
subprocess ran alongside inference. The harness used low CPU/I/O priority and
a private Unix socket. There were no shared inference calls.

Artifacts remain ignored, with their original licenses:

| Artifact                                                                                                                            | Pinned identity                                                                                                                          | License                                                                                                         |
| ----------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------- |
| [Official llama.cpp CPU archive](https://github.com/ggml-org/llama.cpp/releases/download/b12774/llama-b12774-bin-ubuntu-x64.tar.gz) | b12774; actual build `1.1.0-dev`, commit `171527522`; archive SHA-256 `ab5837cca2317cfb7ecb5f85b550934e7355cd9df74cdde6e106581457034dbb` | [MIT](https://github.com/ggml-org/llama.cpp/blob/b12774/LICENSE)                                                |
| [Official Qwen3-0.6B Q8_0 GGUF](https://huggingface.co/Qwen/Qwen3-0.6B-GGUF/tree/23749fefcc72300e3a2ad315e1317431b06b590a)          | Revision `23749fefcc72300e3a2ad315e1317431b06b590a`; SHA-256 `9465e63a22add5354d9bb4b99e90117043c7124007664907259bd16d043bb031`          | [Apache-2.0](https://huggingface.co/Qwen/Qwen3-0.6B-GGUF/blob/23749fefcc72300e3a2ad315e1317431b06b590a/LICENSE) |

Every trial starts a fresh server. After startup and tokenization, the measured
sequence is optional static warm-up, request A, unrelated request B in the same
slot, the existing 20,000-row SQLite fixture, and A's continuation with its
actual result. A has a 256-token static prefix and 269 input tokens. Requests
generate four, one and four tokens. Warm arms generate one additional discarded
token, charged to warm-up. Greedy main-request token sequences and exact tool
effects matched across all successful trials.

`native-ram` enables a 128 MiB RAM cache. `recompute` disables it and loses A's
state when B runs. Manual arms disable native RAM caching, save A's slot to a
file, then restore it after the tool or while the tool runs. Warm arms first
compute only the known static prefix. B is an intentional displacement, not
evidence of natural cache pressure.

The serialized state was 31,200,212 bytes per manual trial. Restored
continuations actually reused 272 cached tokens, beyond merely succeeding at
the restore API. Cached arms computed 309 prompt tokens over their full
sequence; forced recomputation computed 581. Warm-up changed when the prefix
was computed, not total prompt work. Buffered save/restore used the OS page
cache; no cold-storage or PCIe behavior was measured.

## Measured performance

Complete sequence time includes warm-up, save, restore, all three requests and
the tool. Startup (median about 1.01 seconds) and input tokenization are outside
every arm's sequence. First-request latency is the **complete four-token
response**, not time to first token. No throughput or tail-latency estimate is
claimed from three repeats.

Times are medians. Changes are geometric means of within-round ratios against
`native-ram`, not ratios of the displayed medians.

| Arm                                 | Complete sequence (s) | Change vs native RAM | Range of paired changes | First request after arrival (s) |
| ----------------------------------- | --------------------: | -------------------: | ----------------------: | ------------------------------: |
| Native RAM cache                    |                 7.054 |             baseline |                      -- |                           5.169 |
| Forced recomputation                |                11.734 |               +68.0% |        +65.6% to +72.2% |                           5.189 |
| Manual offload, demand restore      |                 7.039 |                +0.2% |          -1.1% to +1.7% |                           5.123 |
| Manual offload, tool-time prefetch  |                 6.777 |                -2.8% |          -6.4% to +1.9% |                           4.932 |
| Static warm-up + native RAM         |                 6.764 |                -1.2% |          -5.0% to +1.1% |                           0.697 |
| Static warm-up + offload + prefetch |                 6.841 |                -0.6% |          -4.8% to +2.9% |                           0.699 |

The combined arm's first request was **85.6% shorter after warm-up**. Its
arrival-relative sequence was **64.0% shorter**, but static warm-up had already
taken a median **4.384 seconds**. Including that work leaves the -0.6% result.
Warm-up with native RAM alone achieved essentially the same response benefit.
There is no demonstrated incremental advantage from manual offload.

Against forced recomputation, the combined arm took **40.9% less total time**;
native RAM alone already took **40.5% less**. Comparing only against forced
misses would overstate the contribution.

Median save cost was about 23 ms and restore cost about 11-18 ms, against a
roughly 300 ms tool. Only a small transfer interval was available to hide. The
prefetch-only arm's first request was also 3.1% faster, even though prefetch had
not happened yet. That variability prevents attributing its full 2.8% sequence
difference to prefetch. Three repeats on a shared CPU host do not establish
significance or a reliable regression bound.

### All attempts and resources

| Phase                  | Planned | Attempted | Passed | Failed | Not run | Inference requests |
| ---------------------- | ------: | --------: | -----: | -----: | ------: | -----------------: |
| Original qualification |       6 |         5 |      4 |      1 |       1 |                 13 |
| Revised qualification  |       6 |         6 |      6 |      0 |       0 |                 20 |
| Measured matrix        |      18 |        18 |     18 |      0 |       0 |                 60 |

Original warm-up requested `n_predict=0` but b12774 returned one token. The
assertion stopped that phase; failed and unrun rows remain published. The
amendment explicitly requests one discarded token and counts its cost.
Qualification rows never enter the measured estimate. All phases combined
made 93 owned-model inference requests and generated 261 tokens, consuming
none of the shared budget.

Before measured trials, root free space stayed above 3.406 GiB, experiment
filesystem free space above 886.9 GiB and available RAM above 396.6 GiB. Load
averages were 9.7-13.7 on 96 logical CPUs. Peak owned-server RSS stayed below
830 MiB; page-cache memory is not included, so this does not prove a
system-memory reduction. Every owned server exited and its socket was removed.
No GPU benchmark or cache flush was run.

## Evidence and reproduction

[Measured rows](kv-offload/measured-trials.csv),
[paired summary](kv-offload/measured-summary.csv) and
[provenance](kv-offload/provenance.json) include hashes and denominators.
Qualification rows, manifests and the historical cache audit are in the same
directory. Numeric extracts do not replace retained raw requests, backend logs
and KV files. Raw evidence is ignored, not deleted. Weights, server paths and
private historical transcripts are not published.

Verify public extracts without inference:

```bash
(cd docs/dynamic-scheduling/kv-offload && sha256sum -c SHA256SUMS)
python3 -m unittest discover -s scripts/dynamic-scheduling -p 'test_*.py'
```

For an explicitly chosen CPU run, download the pinned artifacts from the
official links above onto a filesystem with space, verify both SHA-256 values,
and extract the engine archive with its libraries beside the executable.
Replace the paths below with owned paths. Use a short temporary parent because
Unix socket paths have a length limit. There is no external server URL option.

```bash
nice -n 10 ionice -c3 python3 scripts/dynamic-scheduling/kv-offload-benchmark.py \
  --server /path/to/llama-b12774/llama-server \
  --model /path/to/Qwen3-0.6B-Q8_0.gguf \
  --temp-parent /path/to/owned-short-directory \
  --output .linger-runtime/new-kv-qualification --rounds 1
python3 scripts/dynamic-scheduling/summarize-kv-offload.py \
  --run .linger-runtime/new-kv-qualification \
  --output .linger-runtime/new-kv-qualification-summary
```

After successful six-arm qualification, run the same command with `--rounds 3`
and fresh measured/summary directories. Preserve failure; `--allow-incomplete`
describes its denominator without replacing it with a retry. The script
verifies the model hash, records executable/source hashes and enforces resource
stops. It is opt-in, outside default CI. Short model requests are functional
fixtures, not a model-quality or long-generation evaluation.

To read a qualified trace's counters without contacting a model:

```bash
python3 scripts/dynamic-scheduling/audit-prompt-cache.py \
  --trial /path/to/qualified-trial \
  --audit /path/to/strict-audit.json \
  --partition /path/to/time-partition.json \
  --requests /path/to/proxy.jsonl \
  --output .linger-runtime/new-cache-audit
```

The audit rejects mismatched hashes, incomplete pairs, conflicting records and
impossible token counts. It exports anonymous numeric rows, preserving missing
usage. The private historical trace is intentionally not distributed.

Validation: all 120 scheduling Python tests passed, including counter coverage,
invalid restore state, resource stops and warm-up accounting. The selected
`make check BASE=7e9b41f9d6ca23e9e0eb54fffaed0e188c4f2c23 CHECK_JOBS=1`
repository, documentation and fast script checks passed (494 script tests
passed, four existing skips; no skip was added). Public checksums and measured
source hashes were checked. No GPU or full application integration suite was
run for this scripts/documentation-only change.

## What would justify a GPU follow-up

A useful follow-up needs observed prefix misses or slow restores under the
target workload, plus control over an isolated backend's memory tiers. Compare
native caching, selective retention, offload and bounded prefetch at equal
GPU/host byte budgets, context and active-agent counts. Measure TTFT, workflow
time, ordinary-task delay, transfers, evictions, useful/unused prefetched bytes
and cancellations. Charge cold warm-up and refresh separately from steady-state
reuse.

This CPU result validates state round-tripping and accounting. It does not
establish a benefit under GPU memory pressure, exclude that benefit, or justify
changing the shared service. P3's counters support a narrower target: initial
prefix cost and specific misses, rather than universal tool-boundary offloading.
