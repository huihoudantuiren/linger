import { afterEach, describe, expect, it, vi } from "vitest";
import { RunPriority } from "../../../src/model-tasks.js";
import { watchTaskPriority } from "../../../src/agent/dynamic-scheduling/watch.js";

afterEach(() => vi.useRealTimers());

describe("task priority watch lifecycle", () => {
  it("rechecks an unchanged hard override after minimum runtime and cooldown can expire", async () => {
    vi.useFakeTimers();
    const read = vi
      .fn()
      .mockResolvedValue({ basePriority: 20, override: { value: 90 } });
    const refreshed = vi.fn();
    const changed = vi.fn();
    const watch = watchTaskPriority({
      scheduling: { read, maxConcurrency: 1 },
      contextKey: "task",
      priority: new RunPriority(12),
      signal: new AbortController().signal,
      changed,
      refreshed,
      failed: vi.fn(),
    });
    await watch.ready;
    expect(changed).toHaveBeenCalledTimes(1);
    expect(refreshed).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(30_000);
    expect(changed).toHaveBeenCalledTimes(1);
    expect(refreshed).toHaveBeenCalledTimes(3);
    watch.stop();
    await vi.advanceTimersByTimeAsync(30_000);
    expect(refreshed).toHaveBeenCalledTimes(3);
  });

  it("accumulates only waiting time across successive operation watches for the same Run", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(0);
    const waiting = { accumulatedMs: 0 };
    const priority = new RunPriority(12);
    const options = {
      scheduling: {
        read: vi.fn().mockResolvedValue({ basePriority: 20 }),
        maxConcurrency: 1,
      },
      contextKey: "task",
      priority,
      signal: new AbortController().signal,
      changed: vi.fn(),
      failed: vi.fn(),
      waiting,
    };
    const first = watchTaskPriority(options);
    await first.ready;
    await vi.advanceTimersByTimeAsync(10_000);
    first.setRunning(true);
    expect(waiting.accumulatedMs).toBe(10_000);
    await vi.advanceTimersByTimeAsync(60_000);
    first.stop();
    expect(waiting.accumulatedMs).toBe(10_000);
    const resumed = watchTaskPriority(options);
    await resumed.ready;
    await vi.advanceTimersByTimeAsync(20_000);
    resumed.setRunning(true);
    expect(waiting.accumulatedMs).toBe(30_000);
    resumed.stop();
    resumed.stop();
    expect(waiting.accumulatedMs).toBe(30_000);
  });
});
