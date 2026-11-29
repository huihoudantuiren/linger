import { afterEach, expect, it, vi } from "vitest";
import { RunPriority } from "../../../src/model-tasks.js";
import { createTestRunnerGateway } from "../test-support/runner-gateway.js";
import { readyContextScope } from "../test-support/ready-context-view.js";
import { runtimeDiagnostics } from "./runtime-diagnostics-fixture.js";
import {
  hello,
  RecordingPeer,
  acceptReadyConnection,
  runTarget,
  event,
  sequenceIds,
} from "./runner-gateway-fixtures.js";

afterEach(() => vi.useRealTimers());
it.each([20, 50])(
  "a promoted task waits for tools and cleanup, pricing resume cost (running score %i)",
  async (runningScore) => {
    vi.useFakeTimers({ toFake: ["Date", "performance"] });
    const scores = new Map<string, number>();
    const gateway = createTestRunnerGateway({
      createId: sequenceIds(),
      dynamicScheduling: {
        maxConcurrency: 1,
        refreshMs: 5,
        read: async (key) => ({
          basePriority: 20,
          override: { value: scores.get(key) ?? runningScore },
        }),
      },
    });
    const peer = new RecordingPeer();
    const connection = await acceptReadyConnection(gateway, peer, {
      ...hello(),
      runtime_diagnostics: runtimeDiagnostics({ link: "api" }),
    });
    try {
      const a = await gateway.startOperation({
        ...runTarget(),
        runKind: "task",
        priority: new RunPriority(12),
      });
      const start = peer.sent.find(
        (command) => command.type === "operation.start",
      )!;
      await connection.receive(
        event(start, 1, {
          type: "operation.accepted",
          command_id: start.command_id,
          runner_pid: 100,
        }),
      );
      await connection.receive(
        event(start, 2, {
          type: "operation.event",
          event: {
            type: "run.started",
            turn_id: "turn-a",
            session: { threadId: "session-a", canYield: true },
          },
        }),
      );
      await connection.receive(
        event(start, 3, {
          type: "operation.event",
          event: {
            type: "tool.called",
            call_id: "write",
            tool_name: "write",
            input: {},
          },
        }),
      );
      vi.advanceTimersByTime(6000);
      const scope = readyContextScope("urgent-task");
      const c = gateway.startOperation({
        ...runTarget(),
        ...scope,
        runKind: "task",
        priority: new RunPriority(12),
      });
      let admitted = false;
      void c.then(() => {
        admitted = true;
      });
      scores.set(scope.executionContextKey, 95);
      await new Promise((resolve) => setTimeout(resolve, 25));
      expect(
        peer.sent.filter((command) => command.type === "cancel"),
      ).toHaveLength(0);
      expect(admitted).toBe(false);
      await connection.receive(
        event(start, 4, {
          type: "operation.event",
          event: {
            type: "tool.returned",
            call_id: "write",
            tool_name: "write",
            output: "done",
            is_error: false,
          },
        }),
      );
      if (runningScore === 50) {
        expect(
          peer.sent.filter((command) => command.type === "cancel"),
        ).toHaveLength(0);
        await connection.receive(
          event(start, 5, {
            type: "operation.event",
            event: {
              type: "model.responded",
              responded_at_unix_ms: Date.now(),
              started_at_unix_ms: Date.now() - 100,
              granularity: "item",
              usage: { input: 100, output: 100, cache_read: 0, cache_write: 0 },
            },
          }),
        );
      }
      await vi.waitFor(() =>
        expect(
          peer.sent.filter((command) => command.type === "cancel"),
        ).toHaveLength(1),
      );
      expect(admitted).toBe(false);
      const yielded = expect(a.result).rejects.toMatchObject({
        session: { threadId: "session-a" },
      });
      await connection.receive(
        event(start, runningScore === 50 ? 6 : 5, {
          type: "operation.cancelled",
          reason: "scheduler_yield",
        }),
      );
      await yielded;
      const urgent = await c;
      void urgent.result.catch(() => undefined);
      expect(admitted).toBe(true);
      expect(urgent.operationId).not.toBe(a.operationId);
    } finally {
      connection.disconnect();
    }
  },
);
