import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  createPersistentService,
  type ServiceDispatch,
} from "./dynamic-scheduling/persistent-service-queue.js";

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(1_000);
});
afterEach(() => vi.useRealTimers());

async function settle() {
  for (let step = 0; step < 12; step++) await Promise.resolve();
}

it.each([false, true])(
  "completes every dependent turn once with one slot (%s)",
  async (enabled) => {
    const events: ServiceDispatch[] = [];
    const service = await createPersistentService(enabled, (event) =>
      events.push(event),
    );
    for (const id of ["amber", "birch", "coral"])
      service.admit({ id, turn: 0 });
    const order: string[] = [];
    try {
      for (let count = 0; count < 12; count++) {
        await settle();
        expect(events).toHaveLength(1);
        const current = events.shift()!;
        order.push(`${current.id}-${current.turn}`);
        service.complete(current.id, current.turn);
        await settle();
        if (current.turn < 3)
          service.admit({
            id: current.id,
            turn: current.turn + 1,
            signals: {
              waitingForTools: false,
              toolReadyAtMs: Date.now(),
              cache: {
                observedAtMs: Date.now(),
                promptTokens: 300,
                cachedTokens: 280,
              },
            },
          });
      }
      await service.close();
      expect(new Set(order).size).toBe(12);
      expect(order.slice(0, 3)).toEqual(
        enabled
          ? ["amber-0", "birch-0", "amber-1"]
          : ["amber-0", "birch-0", "coral-0"],
      );
      expect(events).toHaveLength(0);
      expect(vi.getTimerCount()).toBe(0);
    } finally {
      service.stop();
    }
  },
);

it("expires old history while a request is waiting", async () => {
  const events: ServiceDispatch[] = [];
  const service = await createPersistentService(true, (event) =>
    events.push(event),
  );
  try {
    service.admit({ id: "amber", turn: 0 });
    service.admit({ id: "birch", turn: 0 });
    service.admit({
      id: "coral",
      turn: 0,
      signals: {
        waitingForTools: false,
        toolReadyAtMs: 1_000,
        cache: { observedAtMs: 1_000, promptTokens: 100, cachedTokens: 90 },
      },
    });
    await settle();
    expect(events.map((e) => e.id)).toEqual(["amber"]);
    await vi.advanceTimersByTimeAsync(31_000);
    service.complete("amber", 0);
    await settle();
    expect(events.map((e) => e.id)).toEqual(["amber", "birch"]);
  } finally {
    service.stop();
  }
  await expect(service.close()).rejects.toThrow();
  expect(vi.getTimerCount()).toBe(0);
});

it("rejects duplicate work and mismatched completions, then cancels queued work", async () => {
  const events: ServiceDispatch[] = [];
  const service = await createPersistentService(true, (event) =>
    events.push(event),
  );
  service.admit({ id: "amber", turn: 0 });
  service.admit({ id: "birch", turn: 0 });
  expect(() => service.admit({ id: "amber", turn: 0 })).toThrow();
  expect(() => service.admit({ id: "coral", turn: 2 })).toThrow();
  expect(() => service.complete("birch", 0)).toThrow();
  await settle();
  expect(() => service.complete("amber", 1)).toThrow();
  service.stop();
  await expect(service.close()).rejects.toThrow();
  expect(events.map((e) => e.id)).toEqual(["amber"]);
  expect(vi.getTimerCount()).toBe(0);
});
