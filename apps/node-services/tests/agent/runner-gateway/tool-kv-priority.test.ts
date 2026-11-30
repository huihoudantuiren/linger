import { afterEach, expect, it, vi } from "vitest";
import type {
  OperationStart,
  RunEvent,
} from "@linger/wire-contracts/runner-gateway/types";
import { RunPriority } from "../../../src/model-tasks.js";
import { AgentRunnerDesiredStateError } from "../../../src/agent/runner-gateway/agent-runner-desired-state.js";
import { parseSchedulingPolicy } from "../../../src/agent/dynamic-scheduling/configuration.js";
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

function operationStart(peer: RecordingPeer, id: string): OperationStart {
  const command = peer.sent.find(
    (frame) => frame.type === "operation.start" && frame.operation_id === id,
  );
  if (command?.type !== "operation.start")
    throw new Error("Expected owned Operation start");
  return command;
}

async function setup(enabled = true) {
  vi.useFakeTimers();
  vi.setSystemTime(1_000);
  const read = vi.fn().mockResolvedValue({ basePriority: 50 });
  const gateway = createTestRunnerGateway({
    createId: sequenceIds(),
    dynamicScheduling: {
      maxConcurrency: 1,
      refreshMs: 60_000,
      read,
      policy: parseSchedulingPolicy(JSON.stringify({ runtime: { enabled } })),
    },
  });
  const peer = new RecordingPeer();
  const diagnostics = runtimeDiagnostics({ link: "api" });
  diagnostics[0].models.push({
    id: "codex-alternate",
    label: "Alternate fixture model",
    allowed_reasoning_effort: [],
    link: "api",
  });
  const connection = await acceptReadyConnection(gateway, peer, {
    ...hello(),
    runtime_diagnostics: diagnostics,
  });
  const target = {
    ...runTarget(),
    runKind: "task" as const,
    priority: new RunPriority(12),
  };
  const operation = await gateway.startOperation(target);
  void operation.result.catch(() => undefined);
  const start = operationStart(peer, operation.operationId);
  let seq = 1;
  await connection.receive(
    event(start, seq, {
      type: "operation.accepted",
      command_id: start.command_id,
      runner_pid: 100,
    }),
  );
  const send = async (value: RunEvent) => {
    const frame = event(start, ++seq, {
      type: "operation.event",
      event: value,
    });
    await connection.receive(frame);
    return frame;
  };
  await send({
    type: "run.started",
    turn_id: "turn-a",
    session: { threadId: "session-a", canYield: true },
  });
  const model = (cachedTokens = 80): RunEvent => ({
    type: "model.responded",
    started_at_unix_ms: Date.now() - 100,
    responded_at_unix_ms: Date.now(),
    granularity: "item",
    usage: {
      input: 100 - cachedTokens,
      cache_read: cachedTokens,
      cache_write: 0,
      output: 5,
    },
  });
  const finish = async (other: OperationStart) => {
    await connection.receive(
      event(other, 1, {
        type: "operation.accepted",
        command_id: other.command_id,
        runner_pid: 101,
      }),
    );
    await connection.receive(
      event(other, 2, {
        type: "operation.completed",
        result: {
          type: "run",
          final_response: "done",
          session: { threadId: "fixture" },
        },
      }),
    );
  };
  const advance = async (duration: number, activeId = start.operation_id) => {
    // Cache expiry is independent of the Computer's normal heartbeat lease.
    for (let remaining = duration; remaining > 0; remaining -= 5_000) {
      await vi.advanceTimersByTimeAsync(Math.min(remaining, 5_000));
      await connection.receive({
        type: "runner.heartbeat",
        protocol_version: "2",
        runner_id: start.runner_id,
        sent_at: new Date().toISOString(),
        active_operation_ids: [activeId],
      });
    }
  };
  return {
    gateway,
    peer,
    connection,
    read,
    target,
    operation,
    start,
    send,
    model,
    finish,
    advance,
    cancel: () =>
      connection.receive(
        event(start, ++seq, {
          type: "operation.cancelled",
          reason: "scheduler_yield",
        }),
      ),
  };
}

it.each([false, true])(
  "uses deduplicated native tool/cache events only when enabled (%s)",
  async (enabled) => {
    const f = await setup(enabled);
    try {
      await f.send(f.model());
      expect(f.target.priority.value).toBeCloseTo(enabled ? 12.51 : 12.55);
      for (const id of ["one", "two"])
        await f.send({
          type: "tool.called",
          call_id: id,
          tool_name: "fixture",
          input: {},
        });
      expect(f.target.priority.value).toBeCloseTo(enabled ? 12.65 : 12.55);
      await f.send({
        type: "tool.returned",
        call_id: "one",
        tool_name: "fixture",
        output: "done",
        is_error: false,
      });
      expect(f.target.priority.value).toBeCloseTo(enabled ? 12.65 : 12.55);
      const returned = await f.send({
        type: "tool.returned",
        call_id: "two",
        tool_name: "fixture",
        output: "failed",
        is_error: true,
      });
      expect(f.target.priority.value).toBeCloseTo(enabled ? 12.46 : 12.55);
      await vi.advanceTimersByTimeAsync(2_500);
      await f.connection.receive(returned);
      await vi.advanceTimersByTimeAsync(2_500);
      expect(f.target.priority.value).toBeCloseTo(enabled ? 12.51 : 12.55);
      expect(f.read).toHaveBeenCalledTimes(1);
      expect(
        f.peer.sent.filter((command) => command.type === "operation.start"),
      ).toHaveLength(1);
      expect(
        f.peer.sent.filter((command) => command.type === "cancel"),
      ).toHaveLength(0);
      await f.send(f.model(0));
      expect(f.target.priority.value).toBeCloseTo(12.55);
    } finally {
      f.connection.disconnect();
    }
  },
);

it("does not grant affinity for sub-agent usage or renew it for stale model events", async () => {
  const f = await setup();
  try {
    const response = f.model(100);
    if (response.type !== "model.responded")
      throw new Error("wrong fixture event");
    await f.send({ ...response, agent: { id: "sub-agent" } });
    expect(f.target.priority.value).toBeCloseTo(12.55);
    await f.advance(31_000);
    await f.send(response);
    expect(f.target.priority.value).toBeCloseTo(12.55);
    await f.send(f.model(100));
    expect(f.target.priority.value).toBeCloseTo(12.5);
    await f.send({
      type: "tool.called",
      call_id: "one",
      tool_name: "fixture",
      input: {},
    });
    await f.send({
      type: "tool.returned",
      call_id: "one",
      tool_name: "fixture",
      output: "done",
      is_error: false,
    });
    expect(f.target.priority.value).toBeCloseTo(12.45);
    await f.send({
      type: "message.delta",
      message_id: "answer",
      delta: "part",
    });
    expect(f.target.priority.value).toBeCloseTo(12.5);
  } finally {
    f.connection.disconnect();
  }
});

it.each(["same", "new-session", "new-run", "new-model", "expired"])(
  "reuses cache history only for a confirmed continuation of the same Run/session (%s)",
  async (scope) => {
    const f = await setup();
    const coldAbort = new AbortController();
    const resumeAbort = new AbortController();
    try {
      await f.send(f.model());
      const chatPromise = f.gateway.startOperation({
        ...runTarget(),
        ...readyContextScope("chat"),
        runKind: "chat",
      });
      await vi.waitFor(() =>
        expect(
          f.peer.sent.filter((command) => command.type === "cancel"),
        ).toHaveLength(1),
      );
      expect(
        f.peer.sent.filter((command) => command.type === "operation.start"),
      ).toHaveLength(1);
      const yielded = expect(f.operation.result).rejects.toMatchObject({
        session: { threadId: "session-a" },
      });
      await f.cancel();
      await yielded;
      const chat = await chatPromise;
      void chat.result.catch(() => undefined);
      const chatStart = operationStart(f.peer, chat.operationId);
      if (scope === "expired") await f.advance(30_000, chat.operationId);
      const order: string[] = [];
      const cold = f.gateway
        .startOperation({
          ...runTarget(),
          ...readyContextScope("cold"),
          runKind: "task",
          priority: new RunPriority(12),
          signal: coldAbort.signal,
        })
        .then((op) => {
          order.push("cold");
          void op.result.catch(() => undefined);
          return op;
        });
      void cold.catch(() => undefined);
      await vi.waitFor(() => expect(f.read).toHaveBeenCalledTimes(2));
      const resumed = f.gateway
        .startOperation({
          ...f.target,
          signal: resumeAbort.signal,
          beforeYieldResume: async () => undefined,
          request: {
            ...f.target.request,
            runtime: {
              ...f.start.request.runtime,
              ...(scope === "new-model" ? { model: "codex-alternate" } : {}),
            },
            session: {
              threadId: scope === "new-session" ? "different" : "session-a",
            },
            run_context: {
              ...f.target.request.run_context,
              resume_after_yield: true,
              ...(scope === "new-run"
                ? { execution_run_ref: "different-run" }
                : {}),
            },
          },
        })
        .then((op) => {
          order.push("resumed");
          void op.result.catch(() => undefined);
          return op;
        });
      void resumed.catch(() => undefined);
      await vi.waitFor(() => expect(f.read).toHaveBeenCalledTimes(3));
      expect(f.target.priority.value).toBeCloseTo(
        scope === "same" ? 12.51 : 12.55,
      );
      expect(
        f.peer.sent.filter((command) => command.type === "operation.start"),
      ).toHaveLength(2);
      await f.finish(chatStart);
      const first = await (scope === "same" ? resumed : cold);
      const firstStart = operationStart(f.peer, first.operationId);
      await f.finish(firstStart);
      if (scope === "new-model") {
        // Losing affinity never authorizes a different Agent model placement.
        await expect(resumed).rejects.toBeInstanceOf(
          AgentRunnerDesiredStateError,
        );
        expect(order).toEqual(["cold"]);
        return;
      }
      const second = await (scope === "same" ? cold : resumed);
      const secondStart = operationStart(f.peer, second.operationId);
      await f.finish(secondStart);
      expect(order).toEqual(
        scope === "same" ? ["resumed", "cold"] : ["cold", "resumed"],
      );
    } finally {
      coldAbort.abort();
      resumeAbort.abort();
      f.connection.disconnect();
    }
  },
);

it("keeps a background wait penalized until the native resume event", async () => {
  const f = await setup();
  try {
    await f.send(f.model());
    await f.send({
      type: "run.background_waiting",
      observed_at_unix_ms: Date.now(),
      tools: [
        {
          call_id: "background",
          tool_name: "fixture",
          started_at_unix_ms: Date.now(),
        },
      ],
    });
    expect(f.target.priority.value).toBeCloseTo(12.65);
    await f.send({
      type: "tool.returned",
      call_id: "background",
      tool_name: "fixture",
      output: "done",
      is_error: false,
    });
    expect(f.target.priority.value).toBeCloseTo(12.65);
    await f.send({
      type: "run.background_resumed",
      observed_at_unix_ms: Date.now(),
      trigger: "background_continuation",
    });
    expect(f.target.priority.value).toBeCloseTo(12.46);
  } finally {
    f.connection.disconnect();
  }
});

it("does not interrupt tools or release capacity before confirmed cleanup", async () => {
  const f = await setup();
  const abort = new AbortController();
  try {
    await f.send(f.model());
    for (const id of ["one", "two"])
      await f.send({
        type: "tool.called",
        call_id: id,
        tool_name: "fixture",
        input: {},
      });
    await f.advance(6_000);
    const scope = readyContextScope("urgent");
    f.read.mockImplementation(async (key: string) =>
      key === scope.executionContextKey
        ? { basePriority: 50, override: { value: 95 } }
        : { basePriority: 50 },
    );
    const pending = f.gateway.startOperation({
      ...runTarget(),
      ...scope,
      runKind: "task",
      priority: new RunPriority(12),
      signal: abort.signal,
    });
    void pending.catch(() => undefined);
    await vi.waitFor(() => expect(f.read).toHaveBeenCalledTimes(2));
    expect(
      f.peer.sent.filter((command) => command.type === "cancel"),
    ).toHaveLength(0);
    await f.send({
      type: "tool.returned",
      call_id: "one",
      tool_name: "fixture",
      output: "done",
      is_error: false,
    });
    expect(
      f.peer.sent.filter((command) => command.type === "cancel"),
    ).toHaveLength(0);
    await f.send({
      type: "tool.returned",
      call_id: "two",
      tool_name: "fixture",
      output: "done",
      is_error: false,
    });
    expect(
      f.peer.sent.filter((command) => command.type === "cancel"),
    ).toHaveLength(1);
    expect(
      f.peer.sent.filter((command) => command.type === "operation.start"),
    ).toHaveLength(1);
    await f.cancel();
    const urgent = await pending;
    void urgent.result.catch(() => undefined);
    const start = operationStart(f.peer, urgent.operationId);
    await f.finish(start);
  } finally {
    abort.abort();
    f.connection.disconnect();
  }
});
