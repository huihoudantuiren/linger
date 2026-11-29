import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ModelQueue } from "../../../src/agent/runner-gateway/model-queue.js";
import { RunPriority } from "../../../src/model-tasks.js";

const endpoint = { computerId: "local", runtimeType: "pi" as const };
const signal = new AbortController().signal;
const done = { outcome: "completed" };

function task(key: string, score: number) {
  const priority = new RunPriority(12);
  priority.setTaskScore(score);
  return { key, priority, kind: "task" };
}

describe("dynamic native ModelQueue admission", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("promotes and demotes existing waiters while preserving identity and stable ties", async () => {
    const queue = new ModelQueue(() => ({ initial: 1, max: 1 }));
    const holder = await queue.acquire(endpoint, task("holder", 10), signal);
    const a = task("a", 40);
    const b = task("b", 20);
    const c = task("c", 40);
    const order: string[] = [];
    const promises = [a, b, c].map((work) =>
      queue.acquire(endpoint, work, signal).then((lease) => {
        order.push(work.key);
        lease.release(done);
      }),
    );
    b.priority.setTaskScore(90);
    a.priority.setTaskScore(5);
    holder.release(done);
    await Promise.all(promises);
    expect(order).toEqual(["b", "c", "a"]);
    expect(queue.snapshot(endpoint)).toMatchObject({ active: 0, waiting: 0 });
  });

  it("asks for task preemption only when opted in and capacity is occupied", async () => {
    const asked = vi.fn();
    const queue = new ModelQueue(
      () => ({ initial: 1, max: 1 }),
      Date.now,
      asked,
      undefined,
      undefined,
      { taskPreemption: true },
    );
    const holder = await queue.acquire(endpoint, task("holder", 10), signal);
    expect(asked).not.toHaveBeenCalled();
    let admitted = false;
    const waiting = queue
      .acquire(endpoint, task("urgent", 90), signal)
      .then((lease) => {
        admitted = true;
        return lease;
      });
    await vi.advanceTimersByTimeAsync(0);
    expect(asked).toHaveBeenCalledWith(endpoint, 12.1, 1);
    expect(admitted).toBe(false);
    // A yield request alone cannot free a place. Only the native cleanup path releases it.
    holder.release({ outcome: "yielded" });
    const urgent = await waiting;
    expect(admitted).toBe(true);
    urgent.release(done);
  });

  it("retains native task non-preemption when disabled", async () => {
    const asked = vi.fn();
    const queue = new ModelQueue(
      () => ({ initial: 1, max: 1 }),
      Date.now,
      asked,
    );
    const holder = await queue.acquire(endpoint, task("holder", 10), signal);
    const waiting = queue.acquire(endpoint, task("urgent", 100), signal);
    await vi.advanceTimersByTimeAsync(0);
    expect(asked).not.toHaveBeenCalled();
    holder.release(done);
    (await waiting).release(done);
  });

  it("does not request preemption when a normal task slot is free", async () => {
    const asked = vi.fn();
    const queue = new ModelQueue(
      () => ({ initial: 3, max: 3 }),
      Date.now,
      asked,
      undefined,
      undefined,
      { taskPreemption: true },
    );
    const first = await queue.acquire(endpoint, task("first", 10), signal);
    const second = await queue.acquire(endpoint, task("second", 90), signal);
    expect(asked).not.toHaveBeenCalled();
    first.release(done);
    second.release(done);
  });

  it.each([undefined, 0, NaN, Infinity, -1, 1.2])(
    "falls back to one admission slot for invalid metrics %s",
    async (cap) => {
      const queue = new ModelQueue(
        () => ({ initial: 4, max: 4 }),
        Date.now,
        undefined,
        undefined,
        undefined,
        { resourceCap: () => cap },
      );
      const holder = await queue.acquire(endpoint, task("holder", 10), signal);
      const waiting = queue.acquire(endpoint, task("second", 90), signal);
      expect(queue.snapshot(endpoint)).toMatchObject({
        active: 1,
        waiting: 1,
        resourceLimit: 1,
      });
      holder.release(done);
      (await waiting).release(done);
    },
  );

  it("caps resource admission without increasing the adaptive limit", async () => {
    let cap = 1;
    const queue = new ModelQueue(
      () => ({ initial: 3, max: 3 }),
      Date.now,
      undefined,
      undefined,
      undefined,
      { resourceCap: () => cap },
    );
    const holder = await queue.acquire(endpoint, task("holder", 10), signal);
    const waiting = queue.acquire(endpoint, task("second", 90), signal);
    cap = 99;
    queue.refreshEndpoint(endpoint);
    const second = await waiting;
    expect(queue.snapshot(endpoint)).toMatchObject({
      active: 2,
      resourceLimit: 3,
      adaptiveLimit: 3,
    });
    holder.release(done);
    second.release(done);
  });

  it("fails conservative when the metrics reader throws", async () => {
    const queue = new ModelQueue(
      () => ({ initial: 3, max: 3 }),
      Date.now,
      undefined,
      undefined,
      undefined,
      {
        resourceCap: () => {
          throw new Error("metrics unavailable");
        },
      },
    );
    const holder = await queue.acquire(endpoint, task("holder", 10), signal);
    expect(queue.snapshot(endpoint).resourceLimit).toBe(1);
    holder.release(done);
  });

  it("retains a borrowed lease through simultaneous reprioritization and cancellation", async () => {
    const queue = new ModelQueue(() => ({ initial: 1, max: 1 }));
    const holder = await queue.acquire(endpoint, task("holder", 10), signal);
    const tool = holder.borrow();
    const stop = new AbortController();
    const cancelled = task("cancelled", 80);
    const waiting = queue.acquire(endpoint, cancelled, stop.signal);
    const rejected = expect(waiting).rejects.toThrow("cancelled");
    cancelled.priority.setTaskScore(100);
    stop.abort(new Error("cancelled"));
    holder.release(done);
    await rejected;
    expect(queue.snapshot(endpoint)).toMatchObject({ active: 1, waiting: 0 });
    tool.release(done);
    expect(queue.snapshot(endpoint)).toMatchObject({ active: 0, waiting: 0 });
  });
});
