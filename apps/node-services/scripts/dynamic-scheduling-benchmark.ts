import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { ModelQueue } from "../src/agent/runner-gateway/model-queue.js";
import {
  RunPriority,
  runPriorities,
  type ModelLease,
  type RunKind,
} from "../src/model-tasks.js";
import {
  defaultPreemptionConfig,
  defaultPriorityConfig,
  scorePriority,
  selectPreemptionCandidate,
  type PreemptionConfig,
} from "../src/agent/dynamic-scheduling/policy.js";
import { isMainModule } from "../src/paths.js";

export interface SyntheticTask {
  id: string;
  arrivalMs: number;
  durationMs: number;
  priority: number;
  deadlineMs?: number;
  deadlineActivatedAtMs?: number;
  kind?: RunKind;
  unsafeUntilMs?: number;
}
export interface SyntheticEvent {
  atMs: number;
  taskId: string;
  priority: number;
}
export interface Scenario {
  id: string;
  label: string;
  hardLimit: number;
  tasks: SyntheticTask[];
  events: SyntheticEvent[];
  overloadUntilMs?: number;
}
export type Strategy =
  | "fifo"
  | "native"
  | "dynamic"
  | "proposed"
  | "no_aging"
  | "no_cost"
  | "no_resource"
  | "explicit_only"
  | "no_cooldown";
/** A sensitivity screen, not a replay of the native Runtime. Supplying this
 * removes oracle progress/remaining-time inputs and uses production scoring
 * horizons. The original benchmark remains unchanged when it is omitted. */
export interface SensitivityControls {
  preemption: PreemptionConfig;
  cleanupMs: number;
  refreshEveryMs: number;
  resumeTokens?: number;
}
interface SimulationTask {
  input: SyntheticTask;
  priority: RunPriority;
  score: number;
  remainingMs: number;
  waitingMs: number;
  status: "new" | "queued" | "running" | "preempting" | "completed";
  lease?: ModelLease;
  startedAtMs: number;
  completedAtMs?: number;
  preemptions: number;
  lastPreemptedAtMs?: number;
  cleanupAtMs?: number;
  writes: number;
  appliedEventAtMs?: number;
}
interface TraceRow {
  atMs: number;
  taskId: string;
  event: string;
  score: number;
  nativePriority: number;
}
interface UrgentObservation {
  taskId: string;
  eventAtMs: number;
  resourceAtMs?: number;
  completedAtMs?: number;
}
export interface BenchmarkResult {
  scenario: string;
  strategy: Strategy;
  seed: number;
  evidence: string;
  meanCompletionMs: number;
  p95CompletionMs: number;
  meanWaitingMs: number;
  urgentResponseMs: number | null;
  urgentCompletionMs: number | null;
  deadlineMissRate: number | null;
  throughputPerSecond: number;
  preemptions: number;
  resumeSuccessRate: number | null;
  starvationRate: number;
  recomputedTokens: null;
  totalTokens: null;
  syntheticRecomputedTokens: number | null;
  duplicateToolWrites: number;
  gpuUtilization: null;
  kvCacheUsage: null;
  ttftMs: null;
  schedulingHarnessWallMs: number;
  tasks: {
    id: string;
    completedAtMs: number;
    waitingMs: number;
    writes: number;
    preemptions: number;
  }[];
  urgentObservations: UrgentObservation[];
  trace: TraceRow[];
}

const endpoint = {
  computerId: "synthetic-computer",
  runtimeType: "pi" as const,
};
const signal = new AbortController().signal;
const tickMs = 1_000;
const starvationMs = 120_000;

/** Runs the production admission queue with synthetic cooperative lease holders.
 * No Runtime session, model inference, GPU measurement or external write occurs. */
export async function simulateScenario(
  scenario: Scenario,
  strategy: Strategy,
  seed = 1,
  controls?: SensitivityControls,
): Promise<BenchmarkResult> {
  if (controls) {
    if (
      scenario.hardLimit !== 1 ||
      scenario.overloadUntilMs !== undefined ||
      !["native", "proposed"].includes(strategy) ||
      !scenario.tasks.length ||
      [controls.cleanupMs, controls.refreshEveryMs].some(
        (value) => !Number.isInteger(value / tickMs) || value < tickMs,
      ) ||
      scenario.tasks.some(
        (task) =>
          !Number.isInteger(task.arrivalMs / tickMs) ||
          task.arrivalMs < 0 ||
          !Number.isInteger(task.durationMs / tickMs) ||
          task.durationMs <= 0,
      ) ||
      new Set(scenario.tasks.map((task) => task.id)).size !==
        scenario.tasks.length ||
      scenario.events.some(
        (event, index) =>
          !Number.isInteger(event.atMs / tickMs) ||
          event.atMs < 0 ||
          event.atMs < (scenario.events[index - 1]?.atMs ?? 0) ||
          !scenario.tasks.some(
            (task) => task.id === event.taskId && task.arrivalMs <= event.atMs,
          ),
      )
    )
      throw new Error("Sensitivity fixtures require serial, tick-aligned work");
  }
  const wallStart = performance.now();
  let now = 0;
  let callbackPriority: number | undefined;
  let resumes = 0;
  const dynamic = strategy !== "fifo" && strategy !== "native";
  const costAware = dynamic && strategy !== "dynamic";
  const resourceAware =
    dynamic && strategy !== "dynamic" && strategy !== "no_resource";
  const trace: TraceRow[] = [];
  const urgentObservations: UrgentObservation[] = [];
  const tasks: SimulationTask[] = scenario.tasks.map((input) => ({
    input,
    priority: new RunPriority(
      strategy === "fifo" ? 12 : runPriorities[input.kind ?? "task"],
    ),
    score: input.priority,
    remainingMs: input.durationMs,
    waitingMs: 0,
    status: "new",
    startedAtMs: 0,
    preemptions: 0,
    writes: 0,
  }));
  const resources = () =>
    now < (scenario.overloadUntilMs ?? 0) ? 1 : scenario.hardLimit;
  const queue = new ModelQueue(
    () => ({ initial: scenario.hardLimit, max: scenario.hardLimit }),
    () => now,
    (_endpoint, priority) => {
      callbackPriority = priority;
    },
    undefined,
    undefined,
    {
      taskPreemption: dynamic,
      ...(resourceAware ? { resourceCap: resources } : {}),
    },
  );
  const record = (task: SimulationTask, event: string) =>
    trace.push({
      atMs: now,
      taskId: task.input.id,
      event,
      score: task.score,
      nativePriority: task.priority.value,
    });
  function enqueue(task: SimulationTask): void {
    task.status = "queued";
    record(task, task.preemptions ? "resume_queued" : "queued");
    void queue
      .acquire(
        endpoint,
        {
          priority: task.priority,
          kind: task.input.kind ?? "task",
          key: task.input.id,
        },
        signal,
      )
      .then((lease) => {
        task.lease = lease;
        task.status = "running";
        task.startedAtMs = now;
        if (task.preemptions) resumes++;
        record(
          task,
          task.preemptions ? "resumed_same_synthetic_task" : "started",
        );
        for (const observation of urgentObservations)
          if (
            observation.taskId === task.input.id &&
            observation.resourceAtMs === undefined
          )
            observation.resourceAtMs = now;
      });
  }
  const settle = async () => {
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
  };
  for (; now <= 3_600_000; now += tickMs) {
    callbackPriority = undefined;
    for (const task of tasks) {
      if (task.status === "preempting" && task.cleanupAtMs! <= now) {
        record(task, "synthetic_cleanup_confirmed");
        task.lease!.release({ outcome: "yielded" });
        task.lease = undefined;
        enqueue(task);
      }
      if (task.status === "running" && task.remainingMs <= 0) {
        task.status = "completed";
        task.completedAtMs = now;
        task.writes++;
        record(task, "synthetic_tool_write_and_completed");
        for (const observation of urgentObservations)
          if (observation.taskId === task.input.id)
            observation.completedAtMs = now;
        task.lease!.release({ outcome: "completed" });
        task.lease = undefined;
      }
    }
    const appliedEvents: SimulationTask[] = [];
    for (const task of tasks) {
      if (
        dynamic &&
        (!task.input.kind || task.input.kind === "task") &&
        (!controls ||
          task.status === "new" ||
          now % controls.refreshEveryMs === 0)
      ) {
        const latest = scenario.events
          .filter(
            (event) => event.taskId === task.input.id && event.atMs <= now,
          )
          .at(-1);
        task.score = scorePriority(
          {
            basePriority: controls
              ? (latest?.priority ?? task.input.priority)
              : task.input.priority,
            waitingMs: strategy === "no_aging" ? 0 : task.waitingMs,
            deadlineMs:
              now >= (task.input.deadlineActivatedAtMs ?? 0)
                ? task.input.deadlineMs
                : undefined,
          },
          now,
          controls
            ? defaultPriorityConfig
            : {
                ...defaultPriorityConfig,
                agingHorizonMs: 30_000,
                starvationAfterMs: starvationMs,
              },
        ).effectivePriority;
        if (latest && !controls) task.score = latest.priority;
        if (controls && latest && latest.atMs !== task.appliedEventAtMs) {
          task.appliedEventAtMs = latest.atMs;
          appliedEvents.push(task);
        }
        task.priority.setTaskScore(task.score);
      }
      if (task.status === "new" && task.input.arrivalMs <= now) enqueue(task);
    }
    for (const event of scenario.events.filter((item) => item.atMs === now)) {
      const task = tasks.find((item) => item.input.id === event.taskId)!;
      record(
        task,
        dynamic
          ? controls
            ? "priority_event_received"
            : "priority_event_applied"
          : "priority_event_unsupported_by_baseline",
      );
      if (event.priority >= 80)
        urgentObservations.push({
          taskId: task.input.id,
          eventAtMs: now,
          ...(task.status === "running" ? { resourceAtMs: now } : {}),
        });
    }
    for (const task of appliedEvents) record(task, "priority_event_applied");
    await settle();
    queue.refreshEndpoint(endpoint);
    await settle();
    if (
      callbackPriority !== undefined &&
      !tasks.some((task) => task.status === "preempting")
    ) {
      const waitingNative = callbackPriority;
      const candidates = tasks.filter(
        (task) =>
          task.status === "running" &&
          task.priority.value > waitingNative &&
          now >= (task.input.unsafeUntilMs ?? 0),
      );
      let victim: SimulationTask | undefined;
      if (waitingNative <= 11 || !costAware) {
        victim = candidates
          .sort((a, b) => b.priority.value - a.priority.value)
          .find((task) => now - task.startedAtMs >= 5_000);
      } else {
        const decision = selectPreemptionCandidate(
          (13 - waitingNative) * 100,
          candidates.map((task) => ({
            id: task.input.id,
            priority: task.score,
            safeToPause: true,
            startedAtMs: task.startedAtMs,
            preemptionCount: task.preemptions,
            lastPreemptedAtMs: task.lastPreemptedAtMs,
            ...(controls
              ? { resumeTokens: controls.resumeTokens }
              : {
                  progress: 1 - task.remainingMs / task.input.durationMs,
                  estimatedRemainingMs: task.remainingMs,
                  resumeTokens: 1_000,
                }),
          })),
          now,
          controls?.preemption ?? {
            ...defaultPreemptionConfig,
            lambda: strategy === "no_cost" ? 0 : defaultPreemptionConfig.lambda,
            cooldownMs:
              strategy === "no_cooldown"
                ? 0
                : defaultPreemptionConfig.cooldownMs,
          },
        );
        victim = candidates.find(
          (task) => task.input.id === decision?.candidateId,
        );
      }
      if (victim) {
        victim.status = "preempting";
        victim.preemptions++;
        victim.lastPreemptedAtMs = now;
        victim.cleanupAtMs = now + (controls?.cleanupMs ?? tickMs);
        record(victim, "synthetic_yield_requested");
      }
    }
    if (tasks.every((task) => task.status === "completed")) break;
    const running = tasks.filter((task) => task.status === "running");
    const effectiveSlots =
      now < (scenario.overloadUntilMs ?? 0)
        ? 1
        : Math.max(1, scenario.hardLimit - 1);
    const speed = Math.min(1, effectiveSlots / Math.max(1, running.length));
    for (const task of tasks) {
      if (task.status === "running") task.remainingMs -= tickMs * speed;
      if (task.status === "queued" || task.status === "preempting")
        task.waitingMs += tickMs;
    }
  }
  if (tasks.some((task) => task.status !== "completed"))
    throw new Error(`Scenario ${scenario.id}/${strategy} failed to terminate`);
  const completions = tasks.map(
    (task) => task.completedAtMs! - task.input.arrivalMs,
  );
  const deadlines = tasks.filter((task) => task.input.deadlineMs !== undefined);
  const preemptions = tasks.reduce((sum, task) => sum + task.preemptions, 0);
  return {
    scenario: scenario.id,
    strategy,
    seed,
    evidence: "deterministic_simulation_using_production_ModelQueue",
    meanCompletionMs: mean(completions),
    p95CompletionMs: quantile(completions, 0.95),
    meanWaitingMs: mean(tasks.map((task) => task.waitingMs)),
    urgentResponseMs: urgentObservations.length
      ? mean(urgentObservations.map((row) => row.resourceAtMs! - row.eventAtMs))
      : null,
    urgentCompletionMs: urgentObservations.length
      ? mean(
          urgentObservations.map((row) => row.completedAtMs! - row.eventAtMs),
        )
      : null,
    deadlineMissRate: deadlines.length
      ? deadlines.filter((task) => task.completedAtMs! > task.input.deadlineMs!)
          .length / deadlines.length
      : null,
    throughputPerSecond: tasks.length / (now / 1_000),
    preemptions,
    resumeSuccessRate: preemptions ? resumes / preemptions : null,
    starvationRate:
      tasks.filter(
        (task) =>
          task.waitingMs >=
          (controls ? defaultPriorityConfig.starvationAfterMs : starvationMs),
      ).length / tasks.length,
    recomputedTokens: null,
    totalTokens: null,
    syntheticRecomputedTokens: controls ? null : preemptions * 1_000,
    duplicateToolWrites: tasks.reduce(
      (sum, task) => sum + Math.max(0, task.writes - 1),
      0,
    ),
    gpuUtilization: null,
    kvCacheUsage: null,
    ttftMs: null,
    schedulingHarnessWallMs: performance.now() - wallStart,
    tasks: tasks.map((task) => ({
      id: task.input.id,
      completedAtMs: task.completedAtMs!,
      waitingMs: task.waitingMs,
      writes: task.writes,
      preemptions: task.preemptions,
    })),
    urgentObservations,
    trace,
  };
}

function mean(values: number[]): number {
  return values.reduce((sum, value) => sum + value, 0) / values.length;
}
function quantile(values: number[], q: number): number {
  return [...values].sort((a, b) => a - b)[Math.ceil(q * values.length) - 1]!;
}

export function benchmarkScenarios(): Scenario[] {
  const base = (): SyntheticTask[] => [
    { id: "literature", arrivalMs: 0, durationMs: 45_000, priority: 40 },
    { id: "report", arrivalMs: 0, durationMs: 20_000, priority: 50 },
    {
      id: "coursework",
      arrivalMs: 0,
      durationMs: 12_000,
      priority: 20,
      deadlineMs: 90_000,
      deadlineActivatedAtMs: 8_000,
    },
  ];
  const urgent: SyntheticEvent[] = [
    { atMs: 8_000, taskId: "coursework", priority: 95 },
  ];
  return [
    {
      id: "A",
      label: "Ordinary concurrent tasks",
      hardLimit: 4,
      tasks: base(),
      events: [],
    },
    {
      id: "B",
      label: "Running task becomes urgent",
      hardLimit: 4,
      tasks: base(),
      events: [{ atMs: 4_000, taskId: "literature", priority: 95 }],
    },
    {
      id: "C",
      label: "Queued task promoted",
      hardLimit: 1,
      tasks: base(),
      events: urgent,
    },
    {
      id: "D",
      label: "Urgent tasks and reserved routine compete",
      hardLimit: 1,
      tasks: [
        ...base(),
        {
          id: "routine",
          arrivalMs: 5_000,
          durationMs: 8_000,
          priority: 50,
          kind: "routine",
        },
      ],
      events: [...urgent, { atMs: 8_000, taskId: "report", priority: 90 }],
    },
    {
      id: "E",
      label: "Mixed long and short tasks",
      hardLimit: 1,
      tasks: [
        { id: "long", arrivalMs: 0, durationMs: 90_000, priority: 10 },
        ...Array.from({ length: 6 }, (_, i) => ({
          id: `short-${i}`,
          arrivalMs: 5_000,
          durationMs: 5_000,
          priority: 80,
        })),
      ],
      events: [{ atMs: 5_000, taskId: "short-0", priority: 90 }],
    },
    {
      id: "F",
      label: "Continuous arrivals and aging",
      hardLimit: 1,
      tasks: [
        { id: "old-low", arrivalMs: 1_000, durationMs: 10_000, priority: 1 },
        ...Array.from({ length: 24 }, (_, i) => ({
          id: `arrival-${i}`,
          arrivalMs: i * 5_000,
          durationMs: 8_000,
          priority: 90,
        })),
      ],
      events: [],
    },
    {
      id: "G",
      label: "Shared model overloaded",
      hardLimit: 3,
      tasks: base(),
      events: urgent,
      overloadUntilMs: 35_000,
    },
    {
      id: "H",
      label: "Cooperative resume and duplicate synthetic effect detection",
      hardLimit: 1,
      tasks: base(),
      events: urgent,
    },
    {
      id: "I",
      label: "Priority lowered",
      hardLimit: 1,
      tasks: base(),
      events: [{ atMs: 8_000, taskId: "report", priority: 0 }],
    },
    {
      id: "J",
      label: "Unsafe running task waits for safe boundary",
      hardLimit: 1,
      tasks: base().map((task) => ({
        ...task,
        unsafeUntilMs: task.id === "literature" ? 35_000 : 0,
      })),
      events: urgent,
    },
  ];
}

async function main(): Promise<void> {
  const output = path.resolve(
    process.argv[2] ?? "../../docs/dynamic-scheduling/results",
  );
  await mkdir(output, { recursive: true });
  const scenarios = benchmarkScenarios();
  const strategies: Strategy[] = [
    "fifo",
    "native",
    "dynamic",
    "proposed",
    "no_aging",
    "no_cost",
    "no_resource",
    "explicit_only",
    "no_cooldown",
  ];
  const results: BenchmarkResult[] = [];
  for (const scenario of scenarios)
    for (const strategy of strategies)
      for (const seed of [1, 2, 3])
        results.push(await simulateScenario(scenario, strategy, seed));
  const manifest = {
    evidence: "deterministic_simulation",
    baselineCommit: execFileSync("git", ["rev-parse", "HEAD"], {
      encoding: "utf8",
    }).trim(),
    baseline:
      "Production ModelQueue with all opt-in policy fields omitted; original reserved classes and soft limits retained. FIFO flattens classes only for that separate baseline.",
    model: null,
    hardwareMeasurements: null,
    node: process.version,
    tickMs,
    seeds: [1, 2, 3],
    seedUse:
      "No randomness; repeated deterministic workload, with seed retained for traceability. Host wall-time overhead is separately measured and non-deterministic.",
    costInputs:
      "Synthetic 1000-token resume cost, durations in fixtures, 1-second confirmed cleanup, linear processor sharing during overload. No model or GPU token measurements.",
    aging:
      "30-second aging horizon and 120-second starvation boundary for short synthetic experiments; production defaults are 1 hour and 4 hours.",
    explicitOnly:
      "Identical to proposed because this workload supplies validated explicit priority events. This is not a measured LLM-semantic ablation.",
    scenarios,
    results,
  };
  await writeFile(
    path.join(output, "raw.json"),
    JSON.stringify(manifest, null, 2) + "\n",
  );
  const columns: (keyof BenchmarkResult)[] = [
    "scenario",
    "strategy",
    "seed",
    "meanCompletionMs",
    "p95CompletionMs",
    "meanWaitingMs",
    "urgentResponseMs",
    "urgentCompletionMs",
    "deadlineMissRate",
    "throughputPerSecond",
    "preemptions",
    "resumeSuccessRate",
    "starvationRate",
    "syntheticRecomputedTokens",
    "duplicateToolWrites",
    "schedulingHarnessWallMs",
    "gpuUtilization",
    "kvCacheUsage",
    "ttftMs",
    "totalTokens",
    "recomputedTokens",
  ];
  await writeFile(
    path.join(output, "metrics.csv"),
    columns.join(",") +
      "\n" +
      results
        .map((result) =>
          columns
            .map((key) => {
              const value = result[key];
              return typeof value === "number" || typeof value === "string"
                ? String(value)
                : "unavailable";
            })
            .join(","),
        )
        .join("\n") +
      "\n",
  );
  const summary = scenarios.map((scenario) => ({
    scenario: scenario.id,
    policies: strategies.map((strategy) => {
      const rows = results.filter(
        (result) =>
          result.scenario === scenario.id && result.strategy === strategy,
      );
      return {
        strategy,
        medianCompletionMs: quantile(
          rows.map((row) => row.meanCompletionMs),
          0.5,
        ),
        p95CompletionMs: quantile(
          rows.map((row) => row.p95CompletionMs),
          0.95,
        ),
        urgentResponseMs: rows[0]!.urgentResponseMs,
        urgentCompletionMs: rows[0]!.urgentCompletionMs,
        preemptions: rows[0]!.preemptions,
      };
    }),
  }));
  await writeFile(
    path.join(output, "summary.json"),
    JSON.stringify(summary, null, 2) + "\n",
  );
  console.log(
    JSON.stringify({
      evidence: "simulation_only",
      output,
      runs: results.length,
      scenarios: scenarios.length,
      policies: strategies.length,
    }),
  );
}
if (isMainModule(import.meta.url)) await main();
