import { createInterface } from "node:readline";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { RunPriority } from "../../apps/node-services/src/model-tasks.js";
import { ModelQueue } from "../../apps/node-services/src/agent/runner-gateway/model-queue.js";
import { watchTaskPriority } from "../../apps/node-services/src/agent/dynamic-scheduling/watch.js";
import { parseSchedulingPolicy } from "../../apps/node-services/src/agent/dynamic-scheduling/configuration.js";
import { setAgentLogOptions } from "../../apps/node-services/src/agent/observability/agent-log.js";
import type { RuntimePrioritySignals } from "../../apps/node-services/src/agent/dynamic-scheduling/runtime-priority.js";

export interface QueueTrialInput {
  readonly enabled: boolean;
  readonly tasks: readonly {
    readonly id: string;
    readonly signals?: RuntimePrioritySignals;
  }[];
}

export interface QueueDispatch {
  readonly id: string;
  readonly priority: number;
  readonly atUnixMs: number;
}

/** The benchmark supplies continuations; production owns ranking and expiry. */
export async function runPriorityBatch(
  input: QueueTrialInput,
  execute: (dispatch: QueueDispatch) => Promise<void>,
): Promise<void> {
  if (
    typeof input.enabled !== "boolean" ||
    !Array.isArray(input.tasks) ||
    input.tasks.length < 1 ||
    input.tasks.length > 8 ||
    input.tasks.some(
      (task) =>
        typeof task.id !== "string" || !/^[a-zA-Z0-9-]{1,32}$/.test(task.id),
    ) ||
    new Set(input.tasks.map((task) => task.id)).size !== input.tasks.length
  )
    throw new TypeError("Invalid bounded queue trial");

  const queue = new ModelQueue(() => ({ initial: 1, max: 1 }));
  const endpoint = {
    computerId: "owned-cpu-benchmark",
    runtimeType: "pi" as const,
  };
  const controller = new AbortController();
  const holder = await queue.acquire(
    endpoint,
    { priority: 10, kind: "chat", key: "initial-holder" },
    controller.signal,
  );
  const policy = parseSchedulingPolicy(
    JSON.stringify({ runtime: { enabled: input.enabled } }),
  );
  const rows = input.tasks.map((task) => {
    const priority = new RunPriority(12);
    const watch = watchTaskPriority({
      contextKey: task.id,
      priority,
      signal: controller.signal,
      runtime: { signals: task.signals },
      scheduling: {
        maxConcurrency: 1,
        policy,
        refreshMs: 60_000,
        read: async () => ({ basePriority: 50 }),
      },
      changed: () => queue.refreshEndpoint(endpoint),
      failed: () => {
        controller.abort(new Error("Fixture metadata unavailable"));
      },
    });
    return { task, priority, watch };
  });
  try {
    await Promise.all(rows.map(({ watch }) => watch.ready));
    const jobs = rows.map(async ({ task, priority, watch }) => {
      const lease = await queue.acquire(
        endpoint,
        { priority, kind: "task", key: task.id },
        controller.signal,
      );
      watch.setRunning(true);
      let completed = false;
      try {
        await execute({
          id: task.id,
          priority: priority.value,
          atUnixMs: Date.now(),
        });
        completed = true;
      } catch (error) {
        // Abort queued work before releasing a failed request's capacity.
        controller.abort(error);
        throw error;
      } finally {
        watch.stop();
        lease.release({ outcome: completed ? "completed" : "not_sent" });
      }
    });
    const settled = Promise.allSettled(jobs);
    holder.release({ outcome: "completed" });
    for (const result of await settled) {
      if (result.status === "rejected") throw result.reason;
    }
  } finally {
    controller.abort();
    rows.forEach(({ watch }) => watch.stop());
    holder.release({ outcome: "completed" });
  }
}

async function main(): Promise<void> {
  // Keep production queue logs observable alongside the protocol messages.
  setAgentLogOptions({ format: "json" });
  const lines = createInterface({ input: process.stdin, crlfDelay: Infinity });
  const iterator = lines[Symbol.asyncIterator]();
  const emit = (value: object) =>
    process.stdout.write(JSON.stringify(value) + "\n");
  const next = async () => {
    const line = await iterator.next();
    if (line.done || line.value.length > 16_384)
      throw new Error("Missing or oversized benchmark command");
    return JSON.parse(line.value);
  };
  emit({ type: "ready" });
  try {
    const input: QueueTrialInput = await next();
    await runPriorityBatch(input, async (dispatch) => {
      emit({ type: "dispatch", ...dispatch });
      const reply = await next();
      if (reply.type !== "complete" || reply.id !== dispatch.id)
        throw new Error("Completion does not match the active request");
    });
    emit({ type: "done" });
  } finally {
    lines.close();
  }
}

if (
  process.argv[1] &&
  resolve(process.argv[1]) === fileURLToPath(import.meta.url)
) {
  void main().catch((error: unknown) => {
    process.stderr.write(
      `${error instanceof Error ? error.message : "Queue trial failed"}\n`,
    );
    process.exitCode = 1;
  });
}
