# Preregistered KV persistence and prefix warm-up check

Date: 2026-11-30. Base: `7e9b41f9d6ca23e9e0eb54fffaed0e188c4f2c23`.
This protocol is declared before qualification or timing measurements.

## Scope

Use an owned CPU-only llama.cpp server and the official Qwen3-0.6B Q8_0
model. This is real model execution and real KV state serialization, not a
timer model. It does **not** measure GPU-to-host transfer, GPU memory freed,
PCIe contention, the shared 30B deployment, or a complete Linger workflow.
All shared services receive read-only capability queries only.

The downloaded CPU engine is official llama.cpp build b12774, distributed by
the v1.1.0 release pointer. The model revision is
`23749fefcc72300e3a2ad315e1317431b06b590a`. Record downloaded artifact hashes
and the executable's actual build ID before running. Engine code and model
weights remain outside version control with their original licenses.

Upstream Linger already implements PolyStrata-specific static-prefix warm-up
and RAM pinning. These experiments do not reimplement or claim that feature.
They use the owned backend's native API to isolate persistence and reuse costs.

## Work and controls

Each trial starts a fresh server with one execution slot, a 1,024-token context,
one inference/batch thread and two HTTP service threads. GPU offloading is
disabled. Startup and empty engine warm-up are recorded outside the request
sequence. A tokenizer call prepares a fixed **256-token static prefix**, known
before any user input. The same fixture is used in every arm.

The sequence is: A's initial request, B's unrelated request in the same slot,
an actual bounded SQLite tool, and A's continuation with the tool result.
Generate at most four tokens for A, one for B, and four for the continuation,
using greedy decoding. The tool reuses the existing 20,000-row SQLite fixture
and verifies the same exact left, right and merged effects. No artificial tool
sleep or larger workload is added after inspecting outcomes.

| Arm                   | Backend RAM prompt cache | Static prefill before A | Manual KV state                                       |
| --------------------- | -----------------------: | ----------------------- | ----------------------------------------------------- |
| native-ram            |                  128 MiB | No                      | None; existing engine behavior is the strong baseline |
| recompute             |                 Disabled | No                      | None; diagnostic forced-miss comparator               |
| offload-demand        |                 Disabled | No                      | Save after A, restore after the tool                  |
| offload-prefetch      |                 Disabled | No                      | Save after A, restore while the tool runs             |
| warm-native-ram       |                  128 MiB | Yes                     | None                                                  |
| warm-offload-prefetch |                 Disabled | Yes                     | Save after A, restore while the tool runs             |

Only the static prefix is prefilled in the warm arms, with zero generated
tokens. Future user content is not supplied to warm-up. All six arms perform
the same A/B/continuation inference and the same tool work. B introduces a
controlled cache displacement; it is not evidence of natural contention in
personal workloads. Native RAM caching may already solve this case.

Manual save/restore acts on the sole slot of the owned process. Prefetch begins
when the tool starts, after B finishes; no speculative prediction of a tool
return time is implemented. The test retains serialized files in the ignored
run directory. These are buffered filesystem operations with a warm page cache,
not cold-disk measurements. Clearing a slot's logical state does not imply that
its allocated buffer or RSS shrank.

## Validation and timing

Run one qualification round separately, then three measured rounds with
rotating arm order: **6 qualification trials and 18 measured trials**. A
complete phase makes 20 or 60 inference requests respectively, including
static warm-up. Tokenization and health/slot administration are counted
separately. No real shared-model request budget is consumed or reset.

Require matching initial and continuation token sequences across arms, exact
tool effects, nonempty KV snapshots where applicable, save/restore count and
size consistency, and observed cache reuse in restored requests. A successful
HTTP restore alone is insufficient. Preserve every failed attempt and stop
the phase on its first failure; do not replace or combine qualification rows
with measured samples. A harness correction requires a new output directory.

Report engine-evaluated prompt tokens, cached tokens, first and continuation
request times, save/restore time and bytes, tool duration, startup time, and
the complete sequence time **including static prefill, saves and restores**.
Also report the A-arrival-relative interval after static warm-up, explicitly
as a separate boundary. Excluding warm-up is not a free end-to-end speedup.

Use paired within-round changes versus `native-ram`, and show the weaker
`recompute` comparison separately. Report all observations and sample counts;
three local repeats do not justify tail-latency, significance or production
claims. No required performance improvement is specified.

## Resource limits

Keep downloaded artifacts and all temporary/state files on `/home`. Use low
CPU/I/O priority, one inference thread plus at most one tool process, no GPU,
one owned server at a time, and an owner-only Unix socket. Do not expose an
option to send slot mutations to an external server. Stop before a trial if
root has less than 1 GiB free, the experiment filesystem less than 5 GiB,
available memory less than 8 GiB, or one-minute load exceeds half the logical
CPU count. Bound each server/phase lifetime and retain partial evidence.

Do not flush OS caches, alter shared model flags, clear another server's slots,
install system packages, or publish model/KV files. These restrictions are part
of the measurement boundary, not a deployable cache management policy.
