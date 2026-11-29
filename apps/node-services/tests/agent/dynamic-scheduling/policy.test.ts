import { describe, expect, it } from "vitest";
import {
  defaultPreemptionConfig,
  defaultPriorityConfig,
  preemptionCost,
  scorePriority,
  selectPreemptionCandidate,
  type PreemptionCandidate,
} from "../../../src/agent/dynamic-scheduling/policy.js";
import {
  nativeTaskPriority,
  RunPriority,
  runPriorities,
} from "../../../src/model-tasks.js";

describe("dynamic task priority", () => {
  it("normalizes configured weights and bounds the score", () => {
    const input = { basePriority: 50, waitingMs: 1_800_000 };
    expect(scorePriority(input, 0).effectivePriority).toBe(50);
    expect(
      scorePriority({ basePriority: 100, waitingMs: 3_600_000 }, 0)
        .effectivePriority,
    ).toBe(100);
    expect(
      scorePriority(input, 0, {
        ...defaultPriorityConfig,
        weights: {
          importance: 3,
          urgency: 3,
          eventImpact: 2.5,
          aging: 1,
          dependencyImpact: 0.5,
        },
      }).effectivePriority,
    ).toBe(50);
  });

  it("recalculates deadline urgency without a model call", () => {
    const input = { basePriority: 0, deadlineMs: 86_400_000 };
    expect(scorePriority(input, 0).urgency).toBe(0);
    expect(scorePriority(input, 43_200_000).urgency).toBe(50);
    expect(scorePriority(input, 86_400_001).urgency).toBe(100);
    expect(
      scorePriority({ ...input, deadlineMs: null }, 86_400_001).urgency,
    ).toBe(0);
  });

  it("incorporates events and dependency impact", () => {
    const input = { basePriority: 0, eventImpact: 100, dependencyImpact: 100 };
    expect(scorePriority(input, 0).effectivePriority).toBe(30);
  });

  it("ages waiting work and eventually protects it from newer ordinary tasks", () => {
    expect(
      scorePriority({ basePriority: 0, waitingMs: 1_800_000 }, 0)
        .effectivePriority,
    ).toBe(5);
    expect(
      scorePriority({ basePriority: 0, waitingMs: 14_400_000 }, 0),
    ).toMatchObject({
      effectivePriority: 100,
      starvationProtected: true,
    });
  });

  it("preserves explicit promotions and demotions until their exact expiry", () => {
    for (const value of [5, 95]) {
      const input = {
        basePriority: 20,
        waitingMs: 14_400_000,
        override: { value, expiresAtMs: 100 },
      };
      expect(scorePriority(input, 99)).toMatchObject({
        effectivePriority: value,
        overridden: true,
        starvationProtected: false,
      });
      expect(scorePriority(input, 100)).toMatchObject({
        effectivePriority: 100,
        overridden: false,
      });
    }
  });

  it("preserves a non-expiring override through deadline changes", () => {
    expect(
      scorePriority(
        { basePriority: 100, deadlineMs: 0, override: { value: 3 } },
        1_000_000,
      ),
    ).toMatchObject({ effectivePriority: 3, overridden: true });
  });

  it.each([NaN, Infinity, -1, 101])(
    "rejects invalid score %s",
    (basePriority) => {
      expect(() => scorePriority({ basePriority }, 0)).toThrow(RangeError);
      expect(() => nativeTaskPriority(basePriority)).toThrow(RangeError);
    },
  );

  it("rejects invalid config, deadlines and clocks", () => {
    expect(() =>
      scorePriority({ basePriority: 1, deadlineMs: NaN }, 0),
    ).toThrow();
    expect(() => scorePriority({ basePriority: 1 }, NaN)).toThrow();
    expect(() =>
      scorePriority({ basePriority: 1, waitingMs: -1 }, 0),
    ).toThrow();
    expect(() =>
      scorePriority({ basePriority: 1 }, 0, {
        ...defaultPriorityConfig,
        agingHorizonMs: 0,
      }),
    ).toThrow();
    expect(() =>
      scorePriority({ basePriority: 1 }, 0, {
        ...defaultPriorityConfig,
        weights: {
          importance: 0,
          urgency: 0,
          eventImpact: 0,
          aging: 0,
          dependencyImpact: 0,
        },
      }),
    ).toThrow();
  });

  it("maps scores below reserved classes and supports both update directions", () => {
    const priority = new RunPriority(runPriorities.task);
    const changes: number[] = [];
    const raises: number[] = [];
    priority.onChange(() => changes.push(priority.value));
    const stop = priority.onRaise(() => raises.push(priority.value));
    priority.setTaskScore(20);
    priority.setTaskScore(90);
    priority.setTaskScore(10);
    priority.setTaskScore(10);
    expect(changes).toEqual([12.8, 12.1, 12.9]);
    expect(raises).toEqual([12.1]);
    stop();
    priority.setTaskScore(100);
    expect(priority.value).toBeGreaterThan(runPriorities.routine);
    expect(raises).toEqual([12.1]);
  });

  it("never demotes a chat joined to a task or changes another system class", () => {
    const task = new RunPriority(runPriorities.task);
    task.setTaskScore(20);
    task.raise(runPriorities.chat);
    expect(task.setTaskScore(0)).toBe(false);
    expect(task.value).toBe(runPriorities.chat);
    const approval = new RunPriority(0);
    expect(approval.setTaskScore(100)).toBe(false);
    expect(approval.value).toBe(0);
  });
});

const candidate: PreemptionCandidate = {
  id: "task-a",
  priority: 20,
  safeToPause: true,
  startedAtMs: 0,
  preemptionCount: 0,
  progress: 0,
  estimatedRemainingMs: 60_000,
  resumeTokens: 0,
};

describe("preemption cost", () => {
  it("chooses highest net gain instead of the lowest raw priority", () => {
    const costly = {
      ...candidate,
      id: "costly",
      priority: 0,
      progress: 1,
      resumeTokens: 32_768,
      estimatedRemainingMs: 0,
    };
    expect(
      selectPreemptionCandidate(90, [costly, candidate], 50_000)?.candidateId,
    ).toBe("task-a");
    expect(preemptionCost(costly)).toBe(100);
  });

  it("uses conservative unknown costs", () => {
    const {
      progress: _progress,
      estimatedRemainingMs: _remaining,
      resumeTokens: _tokens,
      ...unknown
    } = candidate;
    expect(preemptionCost(unknown)).toBe(100);
    expect(selectPreemptionCandidate(80, [unknown], 50_000)).toBeUndefined();
  });

  it("requires a strict gain threshold", () => {
    expect(selectPreemptionCandidate(30, [candidate], 50_000)).toBeUndefined();
    expect(selectPreemptionCandidate(31, [candidate], 50_000)?.gain).toBe(11);
  });

  it.each([
    { safeToPause: false },
    { startedAtMs: 49_999 },
    { lastPreemptedAtMs: 30_000 },
    { preemptionCount: 3 },
    { progress: NaN },
    { progress: 1.1 },
    { resumeTokens: -1 },
    { estimatedRemainingMs: Infinity },
  ])("rejects an unsafe or ineligible candidate %j", (patch) => {
    expect(
      selectPreemptionCandidate(100, [{ ...candidate, ...patch }], 50_000),
    ).toBeUndefined();
  });

  it("allows a safe candidate at the cooldown and minimum runtime boundaries", () => {
    expect(
      selectPreemptionCandidate(
        100,
        [{ ...candidate, startedAtMs: 45_000, lastPreemptedAtMs: 20_000 }],
        50_000,
      ),
    ).toBeDefined();
  });

  it("rejects invalid cost settings", () => {
    expect(() =>
      selectPreemptionCandidate(100, [candidate], 50_000, {
        ...defaultPreemptionConfig,
        contextTokenBudget: 0,
      }),
    ).toThrow();
    expect(() =>
      selectPreemptionCandidate(100, [candidate], 50_000, {
        ...defaultPreemptionConfig,
        lambda: NaN,
      }),
    ).toThrow();
  });
});
