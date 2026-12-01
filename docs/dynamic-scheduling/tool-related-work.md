# Tool execution literature and implications for Linger

Reviewed on 2026-11-30. This review extends the
[serving-systems survey](offline-headroom/reviewed-sources.json) and motivates
the [new experiment protocol](tool-granularity-protocol.md). It uses primary
papers, author reports and official engineering material. No external code or
datasets were imported. Reported improvements below belong to their authors;
none are Linger measurements.

## Mechanisms and applicability

| Source                                                                                                                                  | Mechanism and evidence                                                                                                              | Implication for this fork                                                                                                                                           |
| --------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [LLMCompiler, ICML 2024](https://proceedings.mlr.press/v235/kim24y.html)                                                                | Plans function dependencies, dispatches ready calls and executes independent functions concurrently.                                | Compare against existing same-turn parallel tools. A change in model-call count is a separate benefit from reordering requests.                                     |
| [ReWOO, 2023 preprint](https://arxiv.org/abs/2305.18323)                                                                                | Separates planning from tool observations to reduce repeated reasoning and context.                                                 | Some latency is removable work, not queue waiting. A supplied plan cannot demonstrate that a real model can safely avoid intermediate observations.                 |
| [AsyncLM, 2024 preprint](https://arxiv.org/abs/2412.07017)                                                                              | Overlaps generation and functions using an interrupt protocol, model adaptation and inference-process support.                      | This requires more control than Linger's external Operation scheduler currently has. It is not reproduced by simply cancelling Pi.                                  |
| [AsyncFC, 2026 preprint](https://arxiv.org/html/2605.15077v1)                                                                           | Uses symbolic futures and dependency annotations in an execution layer; separates decode/tool overlap from inter-tool parallelism.  | A promising execution model, but future handling and state correctness need real-model qualification. Keep native parallel function calling as a strong comparator. |
| [InferCept, ICML 2024](https://proceedings.mlr.press/v235/abhyankar24a.html)                                                            | Manages intercepted inference and reusable context to reduce wasted GPU resources during external calls.                            | Its KV-cache and engine mechanisms are unavailable to the current external queue. Our CPU timer backend measures none of these benefits.                            |
| [TAO, October 2026 preprint](https://arxiv.org/html/2610.37230v1)                                                                       | Combines tool-return readiness, cache locality and capacity-constrained session placement across GPU replicas.                      | A single serial endpoint with two workflows is a different problem. Transferring its optimization formula without its placement and cache controls is unjustified.  |
| [ToolSched, November 2026 preprint](https://arxiv.org/html/2611.05269v1)                                                                | Schedules shell commands on shared hosts using resource hints, measured correction and container recovery.                          | Useful motivation for bounded tool admission and monitoring. Do not reproduce overload or terminate other users' processes.                                         |
| [AsyncTool, May 2026 preprint](https://arxiv.org/html/2605.27995v1)                                                                     | Evaluates multitask coordination with delayed tool feedback, including dependency and state errors.                                 | Timing alone is insufficient. Validate committed effects and dependencies; scripted plans do not establish model-level task accuracy.                               |
| [Harvard/FreeInference production characterization, November 2026](https://systems.seas.harvard.edu/blog/agentic-traces-freeinference/) | Studies roughly 12,000 human-driven sessions and 1.2 million requests across 13 harnesses; separates tool time from user idle time. | Tool bottlenecks exist outside synthetic benchmarks, but their frequency and concurrency must still be measured in Linger's own workload.                           |
| [Anthropic: code execution with MCP, 2025](https://www.anthropic.com/research/code-execution-with-mcp)                                  | Moves filtering, loops and intermediate-data handling into executable tools to reduce model context and round trips.                | Benchmark fewer model turns separately from scheduling. The existing bash/code path already provides part of this capability.                                       |
| [Anthropic: building effective agents, 2024](https://www.anthropic.com/research/building-effective-agents)                              | Distinguishes fixed workflows, parallelizable subtasks and dynamic agent orchestration.                                             | Use an explicit dependency control and a simple baseline before adding planner or scheduler complexity.                                                             |

## Important qualifications in the evidence

AsyncFC's BFCL v3 experiment adds five-second function delays. Its real-backend
BFCL v4 comparison combines tasks to expose concurrency and reports matched
non-overflow subsets: 31 cases for sequential FC and 29 for parallel FC.
Reported speedups are 1.26x and 1.12x respectively; the parallel-FC comparison
does not show a statistically significant latency reduction. This is a useful
warning against using slow synthetic tools and a weak serial baseline to
predict a large general benefit. These are the paper's reported comparisons,
not independent replications.

ToolSched uses a memory-constrained 4 GB testbed and retains 75 of 89 Terminal
Bench tasks after model qualification. Its unscheduled comparator fails on
11 tasks. The reported command-throughput improvement therefore includes
completing more work: reported runtime is 3,254 versus 3,392 seconds, not a
29.4% reduction in total time. Its repeated-run statistics were still deferred
in the inspected preprint. Our host has hundreds of GiB available, so that
memory-contention regime is not established here. The recent root-filesystem
exhaustion is a concrete capacity issue, addressed first by using a private
temporary directory on a larger filesystem.

The production characterization reports average session shares of 21.7% for
tools and 50.3% for user idle time. Its tool-acceleration estimate is a what-if
simulation, and its comparison of batched tools with a projected serial path
is not a randomized controlled experiment. These observations justify measuring
tools, but do not establish Linger's natural overlap opportunity or a transferable
speedup percentage.

## Route selected for the experiment

The inspected pinned Pi 1.5.2 agent-core executes same-turn tool calls in
parallel unless sequential execution is selected globally or by a tool. The
fork must preserve attribution for this existing runtime feature. The new
experiment uses the existing Native Runtime and managed extension, and changes
only deterministic test plans and workflow admission in a test harness.

We separate three possible savings:

1. Overlap independent tool execution already emitted in one model turn.
2. Reduce unnecessary model/tool round trips when dependencies permit.
3. Overlap native workflow processing while retaining a single model slot.

Neither resource-aware GPU placement nor in-flight asynchronous model reasoning
is implemented. A dependency control and a model-only control test whether an
observed difference actually needs tool parallelism. Tool CPU time, native
tool intervals, preparation time and model-service intervals distinguish
execution from dispatch overhead. Exact output checks prevent incorrect early
completion from being counted as a gain.

The [primary protocol](tool-granularity-protocol.md) was fixed before the
matrix. Qualification exposed a large gain even in the model-only control,
so a separately declared [slow-model sensitivity](tool-granularity-slow-model-protocol.md)
tests whether small fake-model times magnify native overhead. Its samples are
reported separately; they do not replace unfavorable primary observations.
