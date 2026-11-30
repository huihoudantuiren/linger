/** Isolated CPU protocol experiment. No native Runtime or model endpoint is
 * contacted. Production queue algorithms and service configuration are unchanged. */
import { execFileSync } from "node:child_process";
import { mkdir, readFile, readdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { sleep } from "@linger/service-kit";
import { sha256Hex } from "@linger/service-kit/node";
import {
  ModelQueue,
  type ModelEndpoint,
  type ModelWork,
} from "../src/agent/runner-gateway/model-queue.js";
import { RunPriority } from "../src/model-tasks.js";
import { scorePriority } from "../src/agent/dynamic-scheduling/policy.js";
import { isMainModule } from "../src/paths.js";

export interface ConfirmedRequest<T> {
  result: Promise<T>;
  /** Must resolve only after physical execution has stopped. A rejected
   * acknowledgement leaves capacity occupied rather than inventing cleanup. */
  stopped: Promise<void>;
}

/** Experimental admission adapter, NOT wired into a native Runtime. A reply,
 * client cancellation or transport error is not a cleanup acknowledgement. */
export async function withConfirmedRequest<T>(
  queue: ModelQueue,
  endpoint: ModelEndpoint,
  work: ModelWork,
  signal: AbortSignal,
  start: () => ConfirmedRequest<T>,
): Promise<T> {
  const lease = await queue.acquire(endpoint, work, signal);
  let stopped: Promise<void> | undefined;
  let outcome = "failed";
  let value: T;
  try {
    signal.throwIfAborted();
    const request = start();
    stopped = request.stopped;
    // Observe an early cleanup failure while still awaiting the reply. The
    // original promise is awaited below and its rejection is not suppressed.
    void stopped.catch(() => {});
    value = await request.result;
    outcome = "completed";
  } finally {
    await stopped;
    lease.release({ outcome: signal.aborted ? "cancelled" : outcome });
  }
  signal.throwIfAborted();
  return value;
}

export interface ToolWaitTask {
  id: string;
  arrivalMs: number;
  priority: number;
  urgent?: boolean;
  dependsOn?: string[];
  turns: { modelMs: number; toolMs: number }[];
}
export interface ToolWaitFixture {
  id: string;
  tasks: ToolWaitTask[];
}
export interface ToolWaitArm {
  id: string;
  operationSlots: number;
  requestPriority: boolean;
}
export interface ToolWaitClock {
  now(): number;
  wait(ms: number, signal?: AbortSignal): Promise<void>;
}
export interface ToolWaitEvent {
  atMs: number;
  task: string;
  turn: number;
  event: string;
}
interface TaskOutcome {
  id: string;
  status: "completed" | "cancelled" | "failed";
  elapsedMs: number;
  completionMs: number;
}
interface FixtureOptions {
  directory: string;
  clock?: ToolWaitClock;
  cleanupMs?: number;
  signals?: ReadonlyMap<string, AbortSignal>;
  onEvent?: (event: ToolWaitEvent) => void;
}

export function toolWaitArms(taskCount: number): ToolWaitArm[] {
  return [
    { id: "operation-serial", operationSlots: 1, requestPriority: false },
    {
      id: "overlap-two-fifo",
      operationSlots: Math.min(2, taskCount),
      requestPriority: false,
    },
    {
      id: "overlap-all-fifo",
      operationSlots: taskCount,
      requestPriority: false,
    },
    {
      id: "overlap-all-priority",
      operationSlots: taskCount,
      requestPriority: true,
    },
  ];
}

export function toolWaitFixtures(): ToolWaitFixture[] {
  const task = (
    id: string,
    modelMs: number,
    toolMs: number,
    rounds = 3,
  ): ToolWaitTask => ({
    id,
    arrivalMs: 0,
    priority: 50,
    turns: Array.from({ length: rounds + 1 }, (_, index) => ({
      modelMs,
      toolMs: index < rounds ? toolMs : 0,
    })),
  });
  return [
    {
      id: "model-only",
      tasks: [task("A", 40, 0), task("B", 40, 0), task("C", 40, 0)],
    },
    {
      id: "tool-heavy",
      tasks: [task("A", 40, 80), task("B", 40, 80), task("C", 40, 80)],
    },
    {
      id: "mixed-urgent",
      tasks: [
        task("A", 40, 80, 4),
        { ...task("B", 25, 40, 2), arrivalMs: 20 },
        { ...task("C", 20, 20, 1), arrivalMs: 60, priority: 95, urgent: true },
      ],
    },
    {
      id: "no-arrival-overlap",
      tasks: [
        task("A", 20, 40, 2),
        { ...task("B", 20, 40, 2), arrivalMs: 220 },
        { ...task("C", 20, 40, 2), arrivalMs: 440 },
      ],
    },
    {
      id: "dependent-workflows",
      tasks: [
        task("A", 20, 40, 2),
        { ...task("B", 20, 40, 2), dependsOn: ["A"] },
        { ...task("C", 20, 40, 2), dependsOn: ["B"] },
      ],
    },
  ];
}

/** Each task uses an immutable sequence of fake model responses and real file
 * effects. All arms retain identical work, tool delays and physical capacity. */
export async function runToolWaitFixture(
  fixture: ToolWaitFixture,
  arm: ToolWaitArm,
  options: FixtureOptions,
) {
  const clock = options.clock ?? { now: () => performance.now(), wait: sleep };
  const cleanupMs = options.cleanupMs ?? 0;
  if (
    !fixture.tasks.length ||
    !Number.isSafeInteger(arm.operationSlots) ||
    arm.operationSlots < 1 ||
    !Number.isFinite(cleanupMs) ||
    cleanupMs < 0
  )
    throw new Error("Invalid fixture capacity or cleanup delay");
  const ids = new Set<string>();
  for (const task of fixture.tasks) {
    if (
      !/^[A-Za-z0-9_-]+$/.test(task.id) ||
      ids.has(task.id) ||
      !Number.isFinite(task.arrivalMs) ||
      task.arrivalMs < 0 ||
      !task.turns.length ||
      task.turns.at(-1)!.toolMs !== 0 ||
      task.dependsOn?.some((id) => !ids.has(id)) ||
      task.turns.some(
        (turn) =>
          !Number.isFinite(turn.modelMs) ||
          turn.modelMs <= 0 ||
          !Number.isFinite(turn.toolMs) ||
          turn.toolMs < 0,
      )
    )
      throw new Error(
        "Fixture requires unique safe IDs, earlier dependencies and bounded stages",
      );
    scorePriority({ basePriority: task.priority }, 0);
    ids.add(task.id);
  }
  // Exclusive workspace ownership makes a repeated effect fail visibly.
  await mkdir(options.directory);
  const endpoint: ModelEndpoint = {
    computerId: "cpu-tool-wait-fixture",
    runtimeType: "pi",
  };
  const physical = new ModelQueue(() => ({ initial: 1, max: 1 }), clock.now);
  // Native Task admission reserves the last slot above one. No reserved-kind
  // work is present in these fixtures; requested Task slots are exact.
  const nativeSlots = arm.operationSlots === 1 ? 1 : arm.operationSlots + 1;
  const operations = new ModelQueue(
    () => ({ initial: nativeSlots, max: nativeSlots }),
    clock.now,
  );
  const fatal = new AbortController();
  const start = clock.now();
  const trace: ToolWaitEvent[] = [];
  let activeModels = 0,
    peakModels = 0,
    activeOperations = 0,
    peakOperations = 0;
  let activeTools = 0,
    peakTools = 0,
    modelRequests = 0,
    toolCommits = 0;
  const record = (task: string, turn: number, event: string) => {
    const row = { atMs: clock.now() - start, task, turn, event };
    trace.push(row);
    options.onEvent?.(row);
  };
  const pending = new Map<string, Promise<TaskOutcome>>();
  for (const task of fixture.tasks) {
    const signal = AbortSignal.any([
      fatal.signal,
      ...(options.signals?.has(task.id) ? [options.signals.get(task.id)!] : []),
    ]);
    const priority = new RunPriority(12);
    if (arm.requestPriority)
      priority.setTaskScore(
        scorePriority({ basePriority: task.priority }, 0).effectivePriority,
      );
    const job = async (): Promise<TaskOutcome> => {
      let operation: Awaited<ReturnType<ModelQueue["acquire"]>> | undefined;
      let status: TaskOutcome["status"] = "failed";
      try {
        const untilArrival = Math.max(0, start + task.arrivalMs - clock.now());
        if (untilArrival) await clock.wait(untilArrival, signal);
        for (const dependency of task.dependsOn ?? []) {
          const preceding = await pending.get(dependency)!;
          if (preceding.status !== "completed")
            throw new Error("Dependency did not complete");
        }
        signal.throwIfAborted();
        record(task.id, -1, "operation.queued");
        operation = await operations.acquire(
          endpoint,
          { kind: "task", key: task.id, priority: 12 },
          signal,
        );
        activeOperations++;
        peakOperations = Math.max(peakOperations, activeOperations);
        record(task.id, -1, "operation.started");
        const responses: string[] = [];
        for (const [index, turn] of task.turns.entries()) {
          signal.throwIfAborted();
          record(task.id, index, "model.queued");
          const response = await withConfirmedRequest(
            physical,
            endpoint,
            {
              kind: "task",
              key: `${task.id}-${index}`,
              priority: arm.requestPriority ? priority : 12,
            },
            signal,
            () => {
              activeModels++;
              peakModels = Math.max(peakModels, activeModels);
              modelRequests++;
              record(task.id, index, "model.started");
              const result = clock.wait(turn.modelMs).then(() => {
                record(task.id, index, "model.reply");
                return `fixed-response-${task.id}-${index}`;
              });
              const stopped = result.then(async () => {
                if (cleanupMs) await clock.wait(cleanupMs);
                activeModels--;
                record(task.id, index, "model.stopped");
              });
              return { result, stopped };
            },
          );
          responses.push(response);
          if (turn.toolMs) {
            signal.throwIfAborted();
            activeTools++;
            peakTools = Math.max(peakTools, activeTools);
            record(task.id, index, "tool.started");
            try {
              // The fixture tool is non-interruptible. Cancellation waits for
              // its outcome and never retries or erases a committed effect.
              await clock.wait(turn.toolMs);
              await writeFile(
                path.join(options.directory, `${task.id}-${index}.txt`),
                response + "\n",
                { flag: "wx" },
              );
              toolCommits++;
              record(task.id, index, "tool.committed");
            } finally {
              activeTools--;
            }
          }
        }
        signal.throwIfAborted();
        await writeFile(
          path.join(options.directory, `${task.id}-result.json`),
          JSON.stringify(responses) + "\n",
          { flag: "wx" },
        );
        status = "completed";
      } catch (error) {
        status = signal.aborted ? "cancelled" : "failed";
        if (status === "failed") fatal.abort(error);
      } finally {
        if (operation) {
          activeOperations--;
          operation.release({ outcome: status });
        }
      }
      const completionMs = clock.now() - start;
      record(task.id, -1, `task.${status}`);
      return {
        id: task.id,
        status,
        completionMs,
        elapsedMs: completionMs - task.arrivalMs,
      };
    };
    pending.set(task.id, job());
  }
  const outcomes = await Promise.all(pending.values());
  const makespanMs = Math.max(
    ...outcomes.map((outcome) => outcome.completionMs),
  );
  const files = await Promise.all(
    (await readdir(options.directory)).sort().map(async (name) => ({
      name,
      sha256: sha256Hex(await readFile(path.join(options.directory, name))),
    })),
  );
  if (
    activeModels ||
    physical.snapshot(endpoint).active ||
    physical.snapshot(endpoint).waiting ||
    activeOperations ||
    operations.snapshot(endpoint).active ||
    operations.snapshot(endpoint).waiting ||
    activeTools ||
    peakModels > 1 ||
    peakOperations > arm.operationSlots
  )
    throw new Error("Fixture failed to drain or exceeded its resource bound");
  const completed = outcomes.filter((row) => row.status === "completed");
  const urgent = fixture.tasks.find((task) => task.urgent);
  return {
    scenario: fixture.id,
    arm: arm.id,
    makespanMs,
    throughputPerSecond: (completed.length * 1000) / makespanMs,
    firstTaskCompletionMs: outcomes[0]!.elapsedMs,
    urgentCompletionMs: urgent
      ? outcomes.find((row) => row.id === urgent.id)!.elapsedMs
      : null,
    completed: completed.length,
    attempted: fixture.tasks.length,
    modelRequests,
    toolCommits,
    peakModels,
    peakOperations,
    peakTools,
    modelServiceBudgetMs: fixture.tasks.reduce(
      (sum, task) => sum + task.turns.reduce((s, turn) => s + turn.modelMs, 0),
      0,
    ),
    toolWaitBudgetMs: fixture.tasks.reduce(
      (sum, task) => sum + task.turns.reduce((s, turn) => s + turn.toolMs, 0),
      0,
    ),
    artifactHash: sha256Hex(JSON.stringify(files)),
    outcomes,
    trace,
  };
}

async function main() {
  if (!process.argv[2])
    throw new Error("Provide a new private output directory");
  const output = path.resolve(process.argv[2]);
  await mkdir(output);
  await mkdir(path.join(output, "workspaces"));
  const fixtures = toolWaitFixtures();
  const results = [];
  for (const fixture of fixtures) {
    const arms = toolWaitArms(fixture.tasks.length);
    let expectedHash: string | undefined;
    for (let repeat = 0; repeat < 5; repeat++) {
      const order = [
        ...arms.slice(repeat % arms.length),
        ...arms.slice(0, repeat % arms.length),
      ];
      for (const arm of order) {
        const trial = `${fixture.id}-${repeat}-${arm.id}`;
        const result = await runToolWaitFixture(fixture, arm, {
          directory: path.join(output, "workspaces", trial),
        });
        await writeFile(
          path.join(output, trial + ".json"),
          JSON.stringify(result, null, 2) + "\n",
          { flag: "wx" },
        );
        if (
          result.completed !== fixture.tasks.length ||
          result.modelRequests !==
            fixture.tasks.reduce((sum, task) => sum + task.turns.length, 0) ||
          result.toolCommits !==
            fixture.tasks.reduce(
              (sum, task) =>
                sum + task.turns.filter((turn) => turn.toolMs > 0).length,
              0,
            ) ||
          (expectedHash !== undefined && expectedHash !== result.artifactHash)
        )
          throw new Error(
            `Retain failed trial ${trial}; work or content did not match`,
          );
        expectedHash = result.artifactHash;
        const { trace: _trace, outcomes: _outcomes, ...metrics } = result;
        results.push({ repeat, ...metrics });
      }
    }
  }
  const sources = [
    fileURLToPath(import.meta.url),
    fileURLToPath(
      new URL("../src/agent/runner-gateway/model-queue.ts", import.meta.url),
    ),
    fileURLToPath(new URL("../src/model-tasks.ts", import.meta.url)),
  ];
  const manifest = {
    evidence:
      "CPU_async_mock_backend_and_real_private_file_effects_NOT_LLM_performance",
    baseCommit: execFileSync("git", ["rev-parse", "HEAD"], {
      encoding: "utf8",
    }).trim(),
    node: process.version,
    repeats: 5,
    physicalModelSlots: 1,
    cleanupMs: 0,
    fixtures,
    arms: toolWaitArms(3),
    sourceSha256: Object.fromEntries(
      await Promise.all(
        sources.map(async (file) => [
          path.basename(file),
          sha256Hex(await readFile(file)),
        ]),
      ),
    ),
    limitations: [
      "Fixed timer-based model replies, no LLM, GPU, native Computer, Session or production service execution.",
      "All arms include the same serial physical request gate; only admitted Task count and per-request ordering vary.",
      "File effects are private and independent except for explicit fixture dependencies. Arbitrary user tools may not be safe to overlap.",
      "A start adapter must expose a true physical-stop acknowledgement, including after errors; native Pi has not been integrated with this adapter.",
      "Unknown termination retains the permit. This is not a complete production timeout, disconnect or recovery protocol.",
      "No oracle progress, batching, model-content variation, cache effects, process memory costs or controller RPC delays are modeled.",
      "Five ordered rounds on one shared host; timing summaries are descriptive, not evidence of real-workload gains or confidence intervals.",
    ],
  };
  await writeFile(
    path.join(output, "manifest.json"),
    JSON.stringify(manifest, null, 2) + "\n",
    { flag: "wx" },
  );
  await writeFile(
    path.join(output, "results.json"),
    JSON.stringify(results, null, 2) + "\n",
    { flag: "wx" },
  );
  console.log(
    JSON.stringify({
      evidence: manifest.evidence,
      attempts: results.length,
      output,
    }),
  );
}

if (isMainModule(import.meta.url)) await main();
