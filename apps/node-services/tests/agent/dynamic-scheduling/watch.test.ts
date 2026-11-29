import { afterEach, describe, expect, it, vi } from "vitest";
import { RunPriority } from "../../../src/model-tasks.js";
import { watchTaskPriority } from "../../../src/agent/dynamic-scheduling/watch.js";

afterEach(() => vi.useRealTimers());
describe("authoritative task priority refresh", () => {
  it.each([undefined, new Error("unavailable")])(
    "defaults unknown metadata to the lowest task score and recovers (%s)",
    async (initial) => {
      vi.useFakeTimers();
      const read = vi
        .fn()
        .mockImplementationOnce(async () => {
          if (initial instanceof Error) throw initial;
          return initial;
        })
        .mockResolvedValue({ basePriority: 20, override: { value: 95 } });
      const priority = new RunPriority(12);
      const watch = watchTaskPriority({
        scheduling: { read, maxConcurrency: 1 },
        contextKey: "task",
        priority,
        signal: new AbortController().signal,
        changed: vi.fn(),
        failed: vi.fn(),
      });
      await watch.ready;
      expect(priority.value).toBe(13);
      await vi.advanceTimersByTimeAsync(15_000);
      expect(priority.value).toBeCloseTo(12.05);
      watch.stop();
    },
  );

  it("retains an authorized score of 100 when the resumed watch first read fails", async () => {
    const priority = new RunPriority(12);
    const read = vi
      .fn()
      .mockResolvedValueOnce({ basePriority: 20, override: { value: 100 } })
      .mockRejectedValue(new Error("unavailable"));
    const options = {
      scheduling: { read, maxConcurrency: 1 },
      contextKey: "task",
      priority,
      signal: new AbortController().signal,
      changed: vi.fn(),
      failed: vi.fn(),
    };
    const first = watchTaskPriority(options);
    await first.ready;
    first.stop();
    const resumed = watchTaskPriority(options);
    await resumed.ready;
    expect(priority.value).toBe(12);
    resumed.stop();
  });

  it("promotes, demotes, retains last good data on failure and stops after abort", async () => {
    vi.useFakeTimers();
    const controller = new AbortController();
    const read = vi
      .fn()
      .mockResolvedValueOnce({ basePriority: 20, override: { value: 90 } })
      .mockResolvedValueOnce({ basePriority: 20, override: { value: 10 } })
      .mockRejectedValue(new Error("unavailable"));
    const priority = new RunPriority(12);
    const failed = vi.fn();
    const watch = watchTaskPriority({
      scheduling: { read, maxConcurrency: 1 },
      contextKey: "task",
      priority,
      signal: controller.signal,
      changed: vi.fn(),
      failed,
    });
    await watch.ready;
    expect(priority.value).toBeCloseTo(12.1);
    await vi.advanceTimersByTimeAsync(15_000);
    expect(priority.value).toBeCloseTo(12.9);
    await vi.advanceTimersByTimeAsync(15_000);
    expect(priority.value).toBeCloseTo(12.9);
    expect(failed).toHaveBeenCalledTimes(1);
    controller.abort();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(read).toHaveBeenCalledTimes(3);
  });

  it("ignores a late response after cancellation and never overlaps reads", async () => {
    vi.useFakeTimers();
    let finish!: (value: { basePriority: number }) => void;
    const read = vi.fn(
      () =>
        new Promise<{ basePriority: number }>((resolve) => {
          finish = resolve;
        }),
    );
    const priority = new RunPriority(12);
    const controller = new AbortController();
    const watch = watchTaskPriority({
      scheduling: { read, maxConcurrency: 1 },
      contextKey: "task",
      priority,
      signal: controller.signal,
      changed: vi.fn(),
      failed: vi.fn(),
    });
    await vi.advanceTimersByTimeAsync(30_000);
    expect(read).toHaveBeenCalledTimes(1);
    watch.stop();
    finish({ basePriority: 90 });
    await watch.ready;
    expect(priority.value).toBe(12);
  });
});
