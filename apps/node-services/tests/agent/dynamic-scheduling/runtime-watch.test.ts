import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { RunPriority } from "../../../src/model-tasks.js";
import { ModelQueue } from "../../../src/agent/runner-gateway/model-queue.js";
import { watchTaskPriority } from "../../../src/agent/dynamic-scheduling/watch.js";
import { parseSchedulingPolicy } from "../../../src/agent/dynamic-scheduling/configuration.js";
import type { RuntimePriorityState } from "../../../src/agent/dynamic-scheduling/runtime-priority.js";

const policy = parseSchedulingPolicy('{"runtime":{"enabled":true}}');

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(1_000);
});
afterEach(() => vi.useRealTimers());

function fixture(
  priority = new RunPriority(12),
  state: RuntimePriorityState = {},
) {
  const read = vi.fn().mockResolvedValue({ basePriority: 50 });
  const changed = vi.fn();
  const controller = new AbortController();
  const options = {
    scheduling: { read, maxConcurrency: 1, policy, refreshMs: 60_000 },
    priority,
    runtime: state,
    contextKey: "task",
    signal: controller.signal,
    changed,
    failed: vi.fn(),
  };
  return { options, read, priority, changed, controller };
}

describe("runtime priority lifecycle", () => {
  it("clears a live expiry timer when its Run is cancelled", async () => {
    const f = fixture();
    const watch = watchTaskPriority(f.options);
    await watch.ready;
    watch.updateRuntime({ waitingForTools: false, toolReadyAtMs: Date.now() });
    expect(f.priority.value).toBeCloseTo(12.5);
    f.controller.abort();
    f.changed.mockClear();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(f.changed).not.toHaveBeenCalled();
    expect(f.read).toHaveBeenCalledTimes(1);
  });

  it("updates and expires without another metadata or backend request", async () => {
    const f = fixture();
    const watch = watchTaskPriority(f.options);
    await watch.ready;
    watch.setRunning(true);
    watch.updateRuntime({ waitingForTools: true });
    expect(f.priority.value).toBeCloseTo(12.65);
    watch.updateRuntime({
      waitingForTools: false,
      toolReadyAtMs: Date.now(),
      cache: { observedAtMs: Date.now(), promptTokens: 100, cachedTokens: 80 },
    });
    expect(f.priority.value).toBeCloseTo(12.46);
    await vi.advanceTimersByTimeAsync(5_000);
    expect(f.priority.value).toBeCloseTo(12.51);
    await vi.advanceTimersByTimeAsync(25_000);
    expect(f.priority.value).toBeCloseTo(12.55);
    expect(f.read).toHaveBeenCalledTimes(1);
    watch.stop();
  });

  it("retains the semantic score rather than a transient boost after a failed refresh or a new watch", async () => {
    const f = fixture();
    const first = watchTaskPriority(f.options);
    await first.ready;
    first.updateRuntime({ waitingForTools: false, toolReadyAtMs: Date.now() });
    expect(f.priority.value).toBeCloseTo(12.5);
    first.stop();
    f.read.mockRejectedValue(new Error("unavailable"));
    const resumed = watchTaskPriority({ ...f.options, runtime: {} });
    await resumed.ready;
    expect(f.priority.value).toBeCloseTo(12.55);
    resumed.updateRuntime({
      waitingForTools: false,
      toolReadyAtMs: Date.now(),
    });
    await vi.advanceTimersByTimeAsync(5_000);
    expect(f.priority.value).toBeCloseTo(12.55);
    expect(f.read).toHaveBeenCalledTimes(2);
    resumed.stop();
  });

  it("never promotes unknown metadata, demotes reserved classes or acts after cancellation", async () => {
    const f = fixture();
    f.read.mockResolvedValue(undefined);
    const watch = watchTaskPriority(f.options);
    await watch.ready;
    watch.updateRuntime({ waitingForTools: false, toolReadyAtMs: Date.now() });
    expect(f.priority.value).toBe(13);
    f.priority.raise(10);
    watch.updateRuntime({ waitingForTools: true });
    expect(f.priority.value).toBe(10);
    f.controller.abort();
    f.changed.mockClear();
    await vi.advanceTimersByTimeAsync(60_000);
    watch.updateRuntime({ waitingForTools: false });
    expect(f.changed).not.toHaveBeenCalled();
    expect(f.read).toHaveBeenCalledTimes(1);
  });

  it.each([false, true])(
    "reorders real queue waiters, with expired affinity restoring FIFO (expired=%s)",
    async (expire) => {
      const queue = new ModelQueue(() => ({ initial: 1, max: 1 }));
      const endpoint = { computerId: "owned", runtimeType: "pi" as const };
      const signal = new AbortController().signal;
      const holder = await queue.acquire(
        endpoint,
        { priority: 10, kind: "chat", key: "holder" },
        signal,
      );
      const cold = fixture();
      const warm = fixture();
      const watches = [cold, warm].map((f) => watchTaskPriority(f.options));
      await Promise.all(watches.map((w) => w.ready));
      const order: string[] = [];
      const pending = [cold, warm].map((f, index) =>
        queue
          .acquire(
            endpoint,
            { priority: f.priority, kind: "task", key: String(index) },
            signal,
          )
          .then((lease) => {
            order.push(index === 0 ? "cold" : "warm");
            lease.release({ outcome: "completed" });
          }),
      );
      watches[1]!.updateRuntime({
        waitingForTools: false,
        cache: {
          observedAtMs: Date.now(),
          promptTokens: 100,
          cachedTokens: 100,
        },
      });
      if (expire) await vi.advanceTimersByTimeAsync(30_000);
      expect(queue.snapshot(endpoint)).toMatchObject({ active: 1, waiting: 2 });
      holder.release({ outcome: "completed" });
      await Promise.all(pending);
      expect(order).toEqual(expire ? ["cold", "warm"] : ["warm", "cold"]);
      expect(queue.snapshot(endpoint)).toMatchObject({ active: 0, waiting: 0 });
      watches.forEach((watch) => watch.stop());
    },
  );
});
