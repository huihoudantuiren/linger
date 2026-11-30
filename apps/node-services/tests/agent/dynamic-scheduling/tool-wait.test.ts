import { mkdtemp, readFile, readdir, rm } from "node:fs/promises";
import { writeFileSync } from "node:fs";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { ModelQueue } from "../../../src/agent/runner-gateway/model-queue.js";
import {
  runToolWaitFixture,
  toolWaitArms,
  toolWaitFixtures,
  withConfirmedRequest,
  type ToolWaitFixture,
} from "../../../scripts/tool-wait-benchmark.js";

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}
const endpoint = { computerId: "test-owned", runtimeType: "pi" as const };
const signal = new AbortController().signal;
const work = (key: string, priority = 12) => ({ key, kind: "task", priority });
const freshQueue = () => new ModelQueue(() => ({ initial: 1, max: 1 }));
const immediate = () => ({
  result: Promise.resolve("ok"),
  stopped: Promise.resolve(),
});
const settle = async () => {
  await Promise.resolve();
  await Promise.resolve();
  await Promise.resolve();
};
const roots: string[] = [];
async function root() {
  const directory = await mkdtemp(path.join(tmpdir(), "linger-tool-wait-"));
  roots.push(directory);
  return directory;
}
afterEach(async () => {
  await Promise.all(
    roots
      .splice(0)
      .map((directory) => rm(directory, { recursive: true, force: true })),
  );
});

describe("experimental per-request admission protocol", () => {
  it("shows why native background resume alone is not a hard request bound", async () => {
    const queue = freshQueue();
    const first = await queue.acquire(endpoint, work("first"), signal);
    first.suspend();
    const second = await queue.acquire(endpoint, work("second"), signal);
    first.resume();
    expect(queue.snapshot(endpoint).active).toBe(2);
    first.release({ outcome: "completed" });
    second.release({ outcome: "completed" });
    expect(queue.snapshot(endpoint).active).toBe(0);
  });

  it("holds the slot beyond the reply until physical completion is confirmed", async () => {
    const queue = freshQueue();
    const reply = deferred<string>(),
      stopped = deferred<void>(),
      started = deferred<void>();
    const first = withConfirmedRequest(
      queue,
      endpoint,
      work("first"),
      signal,
      () => {
        started.resolve();
        return { result: reply.promise, stopped: stopped.promise };
      },
    );
    await started.promise;
    let nextStarted = false;
    const second = withConfirmedRequest(
      queue,
      endpoint,
      work("second"),
      signal,
      () => {
        nextStarted = true;
        return immediate();
      },
    );
    reply.resolve("done");
    await settle();
    expect(nextStarted).toBe(false);
    expect(queue.snapshot(endpoint)).toMatchObject({ active: 1, waiting: 1 });
    stopped.resolve();
    expect(await first).toBe("done");
    expect(await second).toBe("ok");
    expect(queue.snapshot(endpoint)).toMatchObject({ active: 0, waiting: 0 });
  });

  it("cancels queued work without sending a request or leaking a waiter", async () => {
    const queue = freshQueue();
    const holder = await queue.acquire(endpoint, work("holder"), signal);
    const controller = new AbortController();
    let sent = 0;
    const waiting = withConfirmedRequest(
      queue,
      endpoint,
      work("cancelled"),
      controller.signal,
      () => {
        sent++;
        return immediate();
      },
    );
    controller.abort(new Error("cancel queued"));
    await expect(waiting).rejects.toThrow("cancel queued");
    expect(sent).toBe(0);
    expect(queue.snapshot(endpoint).waiting).toBe(0);
    holder.release({ outcome: "completed" });
  });

  it("releases an admission cancelled between queue grant and dispatch", async () => {
    const queue = freshQueue();
    const holder = await queue.acquire(endpoint, work("holder"), signal);
    const controller = new AbortController();
    let sent = false;
    const waiting = withConfirmedRequest(
      queue,
      endpoint,
      work("racing"),
      controller.signal,
      () => {
        sent = true;
        return immediate();
      },
    );
    holder.release({ outcome: "completed" });
    controller.abort(new Error("cancel before dispatch"));
    await expect(waiting).rejects.toThrow("cancel before dispatch");
    expect(sent).toBe(false);
    expect(queue.snapshot(endpoint)).toMatchObject({ active: 0, waiting: 0 });
  });

  it("holds capacity after an actual HTTP reader disconnects while the owned fake backend continues", async () => {
    const queue = freshQueue();
    const finishFirst = deferred<void>(),
      stoppedFirst = deferred<void>(),
      stoppedSecond = deferred<void>();
    const readChunk = deferred<void>();
    let active = 0,
      peak = 0,
      received = 0;
    const server = createServer((_request, response) => {
      received++;
      active++;
      peak = Math.max(peak, active);
      if (received === 1) {
        response.writeHead(200, { "Content-Type": "text/plain" });
        response.write("first chunk");
        void finishFirst.promise.then(() => {
          active--;
          response.end("last chunk");
          stoppedFirst.resolve();
        });
      } else {
        active--;
        response.end("ok");
        stoppedSecond.resolve();
      }
    });
    await new Promise<void>((resolve) =>
      server.listen(0, "127.0.0.1", resolve),
    );
    const address = server.address();
    if (!address || typeof address === "string")
      throw new Error("Expected an owned TCP listener");
    const url = `http://127.0.0.1:${address.port}`;
    const controller = new AbortController();
    const first = withConfirmedRequest(
      queue,
      endpoint,
      work("stream"),
      controller.signal,
      () => ({
        result: (async () => {
          const response = await fetch(url, { signal: controller.signal });
          const reader = response.body!.getReader();
          await reader.read();
          readChunk.resolve();
          while (!(await reader.read()).done) {
            /* Drain the owned fixture stream. */
          }
          return "finished";
        })(),
        stopped: stoppedFirst.promise,
      }),
    );
    const rejection = expect(first).rejects.toThrow();
    let next: Promise<string> | undefined;
    try {
      await readChunk.promise;
      controller.abort();
      next = withConfirmedRequest(
        queue,
        endpoint,
        work("next"),
        signal,
        () => ({
          result: fetch(url).then((response) => response.text()),
          stopped: stoppedSecond.promise,
        }),
      );
      await settle();
      expect(received).toBe(1);
      expect(active).toBe(1);
      expect(queue.snapshot(endpoint)).toMatchObject({ active: 1, waiting: 1 });
      finishFirst.resolve();
      await rejection;
      expect(await next).toBe("ok");
      expect(peak).toBe(1);
      expect(received).toBe(2);
      expect(queue.snapshot(endpoint)).toMatchObject({ active: 0, waiting: 0 });
    } finally {
      finishFirst.resolve();
      controller.abort();
      // Finish all owned work before closing its ephemeral listener.
      await first.catch(() => {});
      await next?.catch(() => {});
      server.closeAllConnections();
      await new Promise<void>((resolve, reject) =>
        server.close((error) => (error ? reject(error) : resolve())),
      );
    }
  });

  it("retains capacity for active cancellation, including cancellation after the reply", async () => {
    const queue = freshQueue();
    const stopped = deferred<void>(),
      started = deferred<void>();
    const controller = new AbortController();
    const first = withConfirmedRequest(
      queue,
      endpoint,
      work("first"),
      controller.signal,
      () => {
        started.resolve();
        return {
          result: Promise.resolve("reply already arrived"),
          stopped: stopped.promise,
        };
      },
    );
    const rejection = expect(first).rejects.toThrow("cancel active");
    await started.promise;
    await settle();
    controller.abort(new Error("cancel active"));
    let nextStarted = false;
    const second = withConfirmedRequest(
      queue,
      endpoint,
      work("second"),
      signal,
      () => {
        nextStarted = true;
        return immediate();
      },
    );
    await settle();
    expect(nextStarted).toBe(false);
    expect(queue.snapshot(endpoint).active).toBe(1);
    stopped.resolve();
    await rejection;
    await second;
  });

  it("does not equate a failed response with stopped execution", async () => {
    const queue = freshQueue();
    const reply = deferred<string>(),
      stopped = deferred<void>(),
      started = deferred<void>();
    const first = withConfirmedRequest(
      queue,
      endpoint,
      work("first"),
      signal,
      () => {
        started.resolve();
        return { result: reply.promise, stopped: stopped.promise };
      },
    );
    const rejection = expect(first).rejects.toThrow("transport failed");
    await started.promise;
    reply.reject(new Error("transport failed"));
    await settle();
    expect(queue.snapshot(endpoint).active).toBe(1);
    stopped.resolve();
    await rejection;
    expect(queue.snapshot(endpoint).active).toBe(0);
  });

  it("fails closed when cleanup cannot be confirmed", async () => {
    const queue = freshQueue();
    const stopped = deferred<void>(),
      started = deferred<void>();
    const first = withConfirmedRequest(
      queue,
      endpoint,
      work("uncertain"),
      signal,
      () => {
        started.resolve();
        return { result: Promise.resolve("reply"), stopped: stopped.promise };
      },
    );
    const rejection = expect(first).rejects.toThrow("cleanup unconfirmed");
    await started.promise;
    stopped.reject(new Error("cleanup unconfirmed"));
    await rejection;
    expect(queue.snapshot(endpoint).active).toBe(1);
    const stopWaiting = new AbortController();
    let sent = false;
    const next = withConfirmedRequest(
      queue,
      endpoint,
      work("next"),
      stopWaiting.signal,
      () => {
        sent = true;
        return immediate();
      },
    );
    stopWaiting.abort(new Error("stop fixture waiter"));
    await expect(next).rejects.toThrow("stop fixture waiter");
    expect(sent).toBe(false);
  });

  it("reacquires through the native priority queue after tool waiting", async () => {
    const queue = freshQueue();
    const holder = await queue.acquire(endpoint, work("active"), signal);
    const order: string[] = [];
    const ordinary = withConfirmedRequest(
      queue,
      endpoint,
      work("ordinary", 12.8),
      signal,
      () => {
        order.push("ordinary");
        return immediate();
      },
    );
    const urgent = withConfirmedRequest(
      queue,
      endpoint,
      work("urgent", 12.1),
      signal,
      () => {
        order.push("urgent");
        return immediate();
      },
    );
    holder.release({ outcome: "completed" });
    await Promise.all([ordinary, urgent]);
    expect(order).toEqual(["urgent", "ordinary"]);
  });
});

describe("CPU workflow overlap fixture", () => {
  it("retains identical responses, file effects and model count across all arms", async () => {
    const directory = await root();
    const source = toolWaitFixtures().find((item) => item.id === "tool-heavy")!;
    const fixture = {
      ...source,
      tasks: source.tasks.map((task) => ({
        ...task,
        turns: task.turns.map((turn) => ({
          modelMs: 2,
          toolMs: turn.toolMs ? 3 : 0,
        })),
      })),
    };
    const hashes = new Set<string>();
    for (const arm of toolWaitArms(3)) {
      const result = await runToolWaitFixture(fixture, arm, {
        directory: path.join(directory, arm.id),
        cleanupMs: 2,
      });
      expect(result.completed).toBe(3);
      expect(result.modelRequests).toBe(12);
      expect(result.toolCommits).toBe(9);
      expect(result.peakModels).toBe(1);
      expect(result.peakOperations).toBeLessThanOrEqual(arm.operationSlots);
      expect(
        result.trace.filter((row) => row.event === "model.stopped"),
      ).toHaveLength(12);
      hashes.add(result.artifactHash);
    }
    expect(hashes.size).toBe(1);
  });

  it("waits for an active tool's effect on cancellation and never repeats it", async () => {
    const directory = path.join(await root(), "cancel-tool");
    const controller = new AbortController();
    const fixture: ToolWaitFixture = {
      id: "cancel-tool",
      tasks: [
        {
          id: "A",
          arrivalMs: 0,
          priority: 50,
          turns: [
            { modelMs: 2, toolMs: 3 },
            { modelMs: 2, toolMs: 0 },
          ],
        },
      ],
    };
    const result = await runToolWaitFixture(fixture, toolWaitArms(1)[0]!, {
      directory,
      signals: new Map([["A", controller.signal]]),
      onEvent: (event) => {
        if (event.event === "tool.started")
          controller.abort(new Error("stop during tool"));
      },
    });
    expect(result.outcomes[0]!.status).toBe("cancelled");
    expect(result.modelRequests).toBe(1);
    expect(result.toolCommits).toBe(1);
    expect(await readdir(directory)).toEqual(["A-0.txt"]);
    expect(await readFile(path.join(directory, "A-0.txt"), "utf8")).toBe(
      "fixed-response-A-0\n",
    );
  });

  it("does not release dependent work before its predecessor's final result", async () => {
    const source = toolWaitFixtures().find(
      (item) => item.id === "dependent-workflows",
    )!;
    const fixture = {
      ...source,
      tasks: source.tasks.map((task) => ({
        ...task,
        turns: [{ modelMs: 2, toolMs: 0 }],
      })),
    };
    const result = await runToolWaitFixture(fixture, toolWaitArms(3)[3]!, {
      directory: path.join(await root(), "dependencies"),
    });
    expect(result.completed).toBe(3);
    expect(result.peakOperations).toBe(1);
    for (const [before, after] of [
      ["A", "B"],
      ["B", "C"],
    ])
      expect(
        result.trace.findIndex(
          (event) =>
            event.task === after && event.event === "operation.started",
        ),
      ).toBeGreaterThan(
        result.trace.findIndex(
          (event) => event.task === before && event.event === "task.completed",
        ),
      );
  });

  it("fails a duplicate tool effect without overwriting or retrying it", async () => {
    const directory = path.join(await root(), "duplicate-effect");
    const fixture: ToolWaitFixture = {
      id: "duplicate",
      tasks: [
        {
          id: "A",
          arrivalMs: 0,
          priority: 50,
          turns: [
            { modelMs: 2, toolMs: 3 },
            { modelMs: 2, toolMs: 0 },
          ],
        },
      ],
    };
    const result = await runToolWaitFixture(fixture, toolWaitArms(1)[0]!, {
      directory,
      onEvent: (event) => {
        if (event.event === "tool.started")
          writeFileSync(path.join(directory, "A-0.txt"), "existing effect\n");
      },
    });
    expect(result.outcomes[0]!.status).toBe("failed");
    expect(result.toolCommits).toBe(0);
    expect(result.modelRequests).toBe(1);
    expect(await readFile(path.join(directory, "A-0.txt"), "utf8")).toBe(
      "existing effect\n",
    );
  });
});
