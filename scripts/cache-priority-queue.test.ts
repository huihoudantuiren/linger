import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { runPriorityBatch } from "./dynamic-scheduling/cache-priority-queue.js";

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(1_000);
});
afterEach(() => vi.useRealTimers());

it.each([false, true])(
  "uses the real queue with serial admission (enabled=%s)",
  async (enabled) => {
    let active = 0;
    const order: string[] = [];
    await runPriorityBatch(
      {
        enabled,
        tasks: [
          { id: "cold" },
          {
            id: "resume",
            signals: {
              waitingForTools: false,
              toolReadyAtMs: 1_000,
              cache: {
                observedAtMs: 1_000,
                promptTokens: 100,
                cachedTokens: 80,
              },
            },
          },
        ],
      },
      async ({ id }) => {
        expect(++active).toBe(1);
        order.push(id);
        await Promise.resolve();
        active--;
      },
    );
    expect(order).toEqual(enabled ? ["resume", "cold"] : ["cold", "resume"]);
    expect(vi.getTimerCount()).toBe(0);
  },
);

it("falls back to FIFO when cache history has expired and tools are not ready", async () => {
  vi.setSystemTime(31_000);
  const order: string[] = [];
  await runPriorityBatch(
    {
      enabled: true,
      tasks: [
        { id: "cold" },
        {
          id: "resume",
          signals: {
            waitingForTools: false,
            toolReadyAtMs: 1_000,
            cache: {
              observedAtMs: 1_000,
              promptTokens: 100,
              cachedTokens: 100,
            },
          },
        },
      ],
    },
    async ({ id }) => {
      order.push(id);
    },
  );
  expect(order).toEqual(["cold", "resume"]);
});

it("does not dispatch queued work after an execution failure", async () => {
  const execute = vi.fn().mockRejectedValue(new Error("owned backend failed"));
  await expect(
    runPriorityBatch(
      { enabled: true, tasks: [{ id: "one" }, { id: "two" }] },
      execute,
    ),
  ).rejects.toThrow("owned backend failed");
  expect(execute).toHaveBeenCalledTimes(1);
  expect(vi.getTimerCount()).toBe(0);
});

it("rejects duplicate identities before execution", async () => {
  const execute = vi.fn();
  await expect(
    runPriorityBatch(
      { enabled: true, tasks: [{ id: "same" }, { id: "same" }] },
      execute,
    ),
  ).rejects.toThrow("Invalid bounded queue trial");
  expect(execute).not.toHaveBeenCalled();
});
