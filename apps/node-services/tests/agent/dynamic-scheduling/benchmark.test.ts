import { describe, expect, it } from "vitest";
import {
  benchmarkScenarios,
  simulateScenario,
} from "../../../scripts/dynamic-scheduling-benchmark.js";

describe("synthetic benchmark invariants", () => {
  it("runs identical workloads and keeps native reserved priority behavior", async () => {
    const scenario = benchmarkScenarios().find((item) => item.id === "D")!;
    const fifo = await simulateScenario(scenario, "fifo");
    const native = await simulateScenario(scenario, "native");
    expect(
      native.tasks.find((task) => task.id === "routine")!.completedAtMs,
    ).toBeLessThan(
      fifo.tasks.find((task) => task.id === "routine")!.completedAtMs,
    );
    expect(native.tasks.every((task) => task.writes === 1)).toBe(true);
    expect(native.evidence).toBe(
      "deterministic_simulation_using_production_ModelQueue",
    );
    expect(native.totalTokens).toBeNull();
  });

  it("reproduces the same scheduling trace across repeated executions", async () => {
    const scenario = benchmarkScenarios().find((item) => item.id === "C")!;
    const first = await simulateScenario(scenario, "proposed", 1);
    const second = await simulateScenario(scenario, "proposed", 2);
    expect(second.trace).toEqual(first.trace);
    expect(first.urgentResponseMs).toBe(1_000);
    expect(first.preemptions).toBe(1);
    expect(first.resumeSuccessRate).toBe(1);
    expect(first.duplicateToolWrites).toBe(0);
    const cleanup = first.trace.findIndex(
      (row) => row.event === "synthetic_cleanup_confirmed",
    );
    const start = first.trace.findIndex(
      (row) => row.taskId === "coursework" && row.event === "started",
    );
    expect(cleanup).toBeGreaterThan(-1);
    expect(start).toBeGreaterThan(cleanup);
  });

  it("avoids preemption with enough native task slots", async () => {
    const scenario = benchmarkScenarios().find((item) => item.id === "A")!;
    const result = await simulateScenario(scenario, "proposed");
    expect(result.preemptions).toBe(0);
    expect(result.meanWaitingMs).toBe(0);
  });

  it("waits until the synthetic safe boundary of an uninterruptible task", async () => {
    const scenario = benchmarkScenarios().find((item) => item.id === "J")!;
    const result = await simulateScenario(scenario, "proposed");
    for (const event of result.trace.filter(
      (row) =>
        row.taskId === "literature" &&
        row.event === "synthetic_yield_requested",
    ))
      expect(event.atMs).toBeGreaterThanOrEqual(35_000);
    expect(result.urgentResponseMs).toBeGreaterThanOrEqual(27_000);
  });
});
