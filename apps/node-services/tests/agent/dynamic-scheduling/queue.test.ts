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

  it.each([16, 32, 33, 64])(
    "reports the current head before a later refresh can reorder %s waiters",
    async (size) => {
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
      const shared = task("shared", 30).priority;
      const work = Array.from({ length: size }, (_, index) =>
        index % 7 === 0
          ? { key: String(index), kind: "task", priority: shared }
          : task(String(index), (index * 13) % 101),
      );
      const order: string[] = [];
      const promises = work.map((item) =>
        queue.acquire(endpoint, item, signal).then((lease) => {
          order.push(item.key);
          lease.release(done);
        }),
      );
      for (let step = 0; step < 60; step++) {
        asked.mockClear();
        const changed = work[step % work.length]!.priority.setTaskScore(
          (step * 37) % 101,
        );
        if (!changed) continue;
        const firstPriority = Math.min(
          ...work.map((item) => item.priority.value),
        );
        expect(asked).toHaveBeenCalled();
        for (const args of asked.mock.calls)
          expect(args).toEqual([endpoint, firstPriority, 1]);
      }
      const expected = work
        .map((item, index) => ({ item, index }))
        .sort(
          (a, b) =>
            a.item.priority.value - b.item.priority.value || a.index - b.index,
        )
        .map(({ item }) => item.key);
      holder.release(done);
      await Promise.all(promises);
      expect(order).toEqual(expected);
      expect(queue.snapshot(endpoint)).toMatchObject({ active: 0, waiting: 0 });
    },
  );

  it("rechecks shared live priorities when a raise listener releases capacity before change listeners", async () => {
    const queue = new ModelQueue(() => ({ initial: 1, max: 1 }));
    const holder = await queue.acquire(endpoint, task("holder", 10), signal);
    const shared = task("shared", 20).priority;
    const order: string[] = [];
    shared.onRaise(() => holder.release(done));
    const work = [
      { key: "a", kind: "task", priority: shared },
      task("b", 50),
      { key: "c", kind: "task", priority: shared },
    ];
    const promises = work.map((item) =>
      queue.acquire(endpoint, item, signal).then((lease) => {
        order.push(item.key);
        lease.release(done);
      }),
    );
    shared.setTaskScore(90);
    await Promise.all(promises);
    expect(order).toEqual(["a", "c", "b"]);
    expect(queue.snapshot(endpoint)).toMatchObject({ active: 0, waiting: 0 });
  });

  it("rechecks a demotion when an earlier listener refreshes an increased resource cap", async () => {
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
    const demoted = task("demoted", 90);
    demoted.priority.onChange(() => {
      cap = 2;
      queue.refreshEndpoint(endpoint);
    });
    const order: string[] = [];
    const promises = [demoted, task("first", 50), task("tie", 50)].map((work) =>
      queue.acquire(endpoint, work, signal).then((lease) => {
        order.push(work.key);
        lease.release(done);
      }),
    );
    demoted.priority.setTaskScore(0);
    await Promise.all(promises);
    holder.release(done);
    expect(order).toEqual(["first", "tie", "demoted"]);
    expect(queue.snapshot(endpoint)).toMatchObject({ active: 0, waiting: 0 });
  });

  it("retains legacy sorting for non-finite numeric work priorities", async () => {
    const queue = new ModelQueue(() => ({ initial: 1, max: 1 }));
    const holder = await queue.acquire(endpoint, task("holder", 10), signal);
    const order: number[] = [];
    const promises = [1, 0, NaN, 2, 1, 0, NaN].map((priority, index) =>
      queue
        .acquire(
          endpoint,
          { key: String(index), kind: "task", priority },
          signal,
        )
        .then((lease) => {
          order.push(index);
          lease.release(done);
        }),
    );
    for (let index = 0; index < 3; index++) queue.refreshEndpoint(endpoint);
    holder.release(done);
    await Promise.all(promises);
    // Non-finite priorities do not define a total order; retain the baseline's
    // repeated-sort behavior instead of inferring order from adjacent pairs.
    expect(order).toEqual([1, 2, 5, 0, 4, 3, 6]);
    expect(queue.snapshot(endpoint)).toMatchObject({ active: 0, waiting: 0 });
  });

  it.each([1, 17, 2026])(
    "preserves ordering and cancellation through repeated updates and refreshes (seed %s)",
    async (seed) => {
      let state = seed;
      const random = () =>
        (state = (Math.imul(state, 1664525) + 1013904223) >>> 0);
      const queue = new ModelQueue(() => ({ initial: 1, max: 1 }));
      const holder = await queue.acquire(endpoint, task("holder", 10), signal);
      const borrowed = holder.borrow();
      const rows = Array.from({ length: 24 }, (_, index) => ({
        work:
          index % 7 === 0
            ? {
                key: String(index),
                kind: "chat",
                priority: new RunPriority(10),
              }
            : task(String(index), (index % 5) * 20),
        controller: new AbortController(),
        index,
      }));
      const order: string[] = [];
      const rejected: string[] = [];
      const promises = rows.map(({ work, controller }) =>
        queue.acquire(endpoint, work, controller.signal).then(
          (lease) => {
            order.push(work.key);
            lease.release(done);
            lease.release(done);
          },
          (error: unknown) => {
            expect(error).toEqual(new Error("cancelled"));
            rejected.push(work.key);
          },
        ),
      );
      for (let step = 0; step < 96; step++) {
        const row = rows[random() % rows.length]!;
        row.work.priority.setTaskScore(random() % 101);
        if (step % 11 === 0) row.controller.abort(new Error("cancelled"));
        queue.refreshEndpoint(endpoint);
      }
      const alive = rows.filter((row) => !row.controller.signal.aborted);
      const expected = alive
        .sort(
          (a, b) =>
            a.work.priority.value - b.work.priority.value || a.index - b.index,
        )
        .map((row) => row.work.key);
      holder.release(done);
      await vi.advanceTimersByTimeAsync(0);
      expect(order).toEqual([]);
      expect(queue.snapshot(endpoint)).toMatchObject({
        active: 1,
        waiting: alive.length,
      });
      borrowed.release(done);
      await Promise.all(promises);
      expect(order).toEqual(expected);
      expect(rejected).toHaveLength(rows.length - alive.length);
      expect(
        rows
          .filter((row) => row.work.kind === "chat")
          .every((row) => row.work.priority.value === 10),
      ).toBe(true);
      expect(queue.snapshot(endpoint)).toMatchObject({
        active: 0,
        waiting: 0,
        suspended: 0,
      });
    },
  );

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
