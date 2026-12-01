import { createInterface } from "node:readline";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { RunPriority } from "../../apps/node-services/src/model-tasks.js";
import { ModelQueue } from "../../apps/node-services/src/agent/runner-gateway/model-queue.js";
import { watchTaskPriority } from "../../apps/node-services/src/agent/dynamic-scheduling/watch.js";
import { parseSchedulingPolicy } from "../../apps/node-services/src/agent/dynamic-scheduling/configuration.js";
import { setAgentLogOptions } from "../../apps/node-services/src/agent/observability/agent-log.js";
import type { RuntimePrioritySignals } from "../../apps/node-services/src/agent/dynamic-scheduling/runtime-priority.js";

export interface ServiceRequest {
  readonly id: string;
  readonly turn: number;
  readonly signals?: RuntimePrioritySignals;
}

export interface ServiceDispatch {
  readonly id: string;
  readonly turn: number;
  readonly priority: number;
  readonly atUnixMs: number;
}

export interface ServiceTaskDefinition {
  readonly id: string;
  readonly turns: number;
  readonly basePriority: number;
}

const defaultTasks: readonly ServiceTaskDefinition[] = [
  "amber",
  "birch",
  "coral",
].map((id) => ({ id, turns: 4, basePriority: 50 }));

interface PendingRequest {
  readonly turn: number;
  active: boolean;
  readonly resolve: () => void;
  readonly reject: (error: Error) => void;
}

interface ServiceTask {
  readonly priority: RunPriority;
  readonly watch: ReturnType<typeof watchTaskPriority>;
  nextTurn: number;
}

/** Persistent production queue; only the workload and tool arrivals are supplied. */
export async function createPersistentService(
  enabled: boolean,
  dispatch: (event: ServiceDispatch) => void,
  definitions: readonly ServiceTaskDefinition[] = defaultTasks,
) {
  if (typeof enabled !== "boolean") throw new TypeError("Invalid policy flag");
  if (
    !Array.isArray(definitions) ||
    definitions.length < 1 ||
    definitions.length > 16 ||
    definitions.some(
      (task) =>
        !task ||
        typeof task.id !== "string" ||
        !/^[a-z][a-z0-9-]{0,39}$/.test(task.id) ||
        !Number.isInteger(task.turns) ||
        task.turns < 1 ||
        task.turns > 8 ||
        !Number.isInteger(task.basePriority) ||
        task.basePriority < 0 ||
        task.basePriority > 100,
    ) ||
    new Set(definitions.map((task) => task.id)).size !== definitions.length ||
    definitions.reduce((sum, task) => sum + task.turns, 0) > 48
  )
    throw new TypeError("Invalid or unbounded service task definitions");
  const declared = new Map(definitions.map((task) => [task.id, { ...task }]));
  const expectedCompletions = definitions.reduce(
    (sum, task) => sum + task.turns,
    0,
  );
  const controller = new AbortController();
  const queue = new ModelQueue(() => ({ initial: 1, max: 1 }));
  const endpoint = {
    computerId: "owned-cpu-service",
    runtimeType: "pi" as const,
  };
  const policy = parseSchedulingPolicy(
    JSON.stringify({ runtime: { enabled } }),
  );
  const tasks = new Map<string, ServiceTask>();
  function startTask(definition: ServiceTaskDefinition): ServiceTask {
    const id = definition.id;
    const priority = new RunPriority(12);
    const watch = watchTaskPriority({
      contextKey: id,
      priority,
      signal: controller.signal,
      runtime: {},
      scheduling: {
        maxConcurrency: 1,
        policy,
        refreshMs: 1_000,
        read: async () => ({ basePriority: definition.basePriority }),
      },
      changed: () => queue.refreshEndpoint(endpoint),
      failed: () => controller.abort(new Error("Fixture metadata unavailable")),
    });
    const task = { priority, watch, nextTurn: 0 };
    tasks.set(id, task);
    return task;
  }
  const pending = new Map<string, PendingRequest>();
  const jobs: Promise<void>[] = [];
  let failure: unknown;
  let completed = 0;

  function stop() {
    controller.abort();
    for (const row of pending.values())
      row.reject(new Error("Service stopped"));
    for (const task of tasks.values()) task.watch.stop();
  }

  function admit(request: ServiceRequest) {
    const definition = declared.get(request.id);
    let task = tasks.get(request.id);
    if (
      controller.signal.aborted ||
      !definition ||
      pending.has(request.id) ||
      request.turn !== (task?.nextTurn ?? 0) ||
      request.turn >= definition.turns
    )
      throw new Error("Invalid or duplicate service admission");
    // A future arrival must not accrue waiting age before its first admission.
    task ??= startTask(definition);
    task.nextTurn++;
    task.watch.updateRuntime(request.signals ?? { waitingForTools: false });
    let finish!: () => void;
    let reject!: (error: Error) => void;
    const done = new Promise<void>((yes, no) => {
      finish = yes;
      reject = no;
    });
    // Cancellation may reject a queued completion before it acquires a lease.
    void done.catch(() => {});
    const row = { turn: request.turn, active: false, resolve: finish, reject };
    pending.set(request.id, row);
    const job = (async () => {
      await task.watch.ready;
      const lease = await queue.acquire(
        endpoint,
        { priority: task.priority, kind: "task", key: request.id },
        controller.signal,
      );
      let succeeded = false;
      try {
        row.active = true;
        task.watch.setRunning(true);
        dispatch({
          id: request.id,
          turn: request.turn,
          priority: task.priority.value,
          atUnixMs: Date.now(),
        });
        await done;
        completed++;
        succeeded = true;
      } finally {
        pending.delete(request.id);
        task.watch.setRunning(false);
        lease.release({ outcome: succeeded ? "completed" : "not_sent" });
      }
    })().catch((error: unknown) => {
      failure ??= error;
      stop();
    });
    jobs.push(job);
  }

  function complete(id: string, turn: number) {
    const row = pending.get(id);
    if (!row?.active || row.turn !== turn)
      throw new Error("Invalid service completion");
    row.active = false;
    tasks.get(id)!.watch.updateRuntime({ waitingForTools: true });
    row.resolve();
  }

  async function close() {
    await Promise.all(jobs);
    stop();
    if (failure) throw failure;
    if (completed !== expectedCompletions)
      throw new Error("Incomplete service workload");
  }
  return { admit, complete, close, stop };
}

async function main() {
  setAgentLogOptions({ format: "json" });
  const lines = createInterface({ input: process.stdin, crlfDelay: Infinity });
  const iterator = lines[Symbol.asyncIterator]();
  const emit = (value: object) =>
    process.stdout.write(JSON.stringify(value) + "\n");
  async function next() {
    const row = await iterator.next();
    if (row.done || row.value.length > 16_384)
      throw new Error("Invalid service command");
    return JSON.parse(row.value);
  }
  emit({ type: "ready" });
  const configuration = await next();
  const service = await createPersistentService(
    configuration.enabled,
    (event) => emit({ type: "dispatch", ...event }),
    configuration.tasks,
  );
  try {
    for (;;) {
      const command = await next();
      if (command.type === "enqueue") {
        if (!Array.isArray(command.requests) || command.requests.length > 16)
          throw new Error("Invalid service request batch");
        for (const request of command.requests) service.admit(request);
      } else if (command.type === "complete")
        service.complete(command.id, command.turn);
      else if (command.type === "close") {
        await service.close();
        break;
      } else throw new Error("Unknown service command");
    }
    emit({ type: "done" });
  } finally {
    service.stop();
    lines.close();
  }
}

if (
  process.argv[1] &&
  resolve(process.argv[1]) === fileURLToPath(import.meta.url)
) {
  void main().catch((error: unknown) => {
    process.stderr.write(
      `${error instanceof Error ? error.message : "Service failed"}\n`,
    );
    process.exitCode = 1;
  });
}
