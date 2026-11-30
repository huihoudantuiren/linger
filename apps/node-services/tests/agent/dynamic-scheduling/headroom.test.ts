import { describe, expect, it } from "vitest";
import { simulateScenario } from "../../../scripts/dynamic-scheduling-benchmark.js";
import {
  controlPolicies,
  headroomScenarios,
  screenCase,
} from "../../../scripts/scheduling-headroom.js";

const policies = controlPolicies();
const policy = (name: string) => policies.find((item) => item.name === name)!;
const scenario = (id: string) =>
  headroomScenarios().find((item) => item.id === id)!;
const assumptions = { cleanupMs: 1_000, refreshEveryMs: 1_000 };

describe("controlled scheduling sensitivity", () => {
  it("cannot improve admission or throughput without overlapping arrivals", async () => {
    for (const arm of policies) {
      const row = await screenCase(scenario("light"), arm, assumptions);
      expect(row.urgentResponseMs).toBe(0);
      expect(row.urgentCompletionMs).toBe(3_000);
      expect(row.makespanMs).toBe(11_000);
      expect(row.preemptions).toBe(0);
      expect(row.idleMs).toBe(4_000);
    }
  });

  it("isolates unavailable cost inputs from the same guarded preemption policy", async () => {
    const input = scenario("moderate-gap");
    const safe = await screenCase(input, policy("dynamic-safe"), assumptions);
    const unknown = await screenCase(input, policy("cost-aware"), assumptions);
    const small = await screenCase(input, policy("cost-aware"), {
      ...assumptions,
      resumeTokens: 0,
    });
    expect(safe.preemptions).toBe(1);
    expect(small.urgentCompletionMs).toBe(safe.urgentCompletionMs);
    expect(unknown.preemptions).toBe(0);
    expect(unknown.urgentCompletionMs).toBeGreaterThan(
      safe.urgentCompletionMs!,
    );
    expect(unknown.makespanMs).toBe(33_000);
    expect(safe.makespanMs).toBe(34_000);
    expect(policy("dynamic-safe").preemption).toEqual({
      ...policy("cost-aware").preemption,
      lambda: 0,
    });
  });

  it("can hurt even urgent latency when cleanup exceeds the remaining work", async () => {
    const input = scenario("near-complete");
    const slow = { ...assumptions, cleanupMs: 5_000 };
    const safe = await screenCase(input, policy("dynamic-safe"), slow);
    const queueOnly = await screenCase(
      input,
      policy("dynamic-nonpreempting"),
      slow,
    );
    expect(safe.urgentCompletionMs).toBe(8_000);
    expect(queueOnly.urgentCompletionMs).toBe(5_000);
    expect(safe.makespanMs).toBe(18_000);
    expect(queueOnly.makespanMs).toBe(13_000);
  });

  it("separates receipt of urgency from periodic policy refresh", async () => {
    const result = await simulateScenario(
      scenario("moderate-gap"),
      "proposed",
      1,
      {
        ...assumptions,
        refreshEveryMs: 15_000,
        preemption: policy("dynamic-safe").preemption,
      },
    );
    expect(
      result.trace.find((row) => row.event === "priority_event_received")?.atMs,
    ).toBe(8_000);
    expect(
      result.trace.find((row) => row.event === "priority_event_applied")?.atMs,
    ).toBe(15_000);
    expect(result.urgentResponseMs).toBe(8_000);
    expect(result.syntheticRecomputedTokens).toBeNull();
  });

  it("retains reserved-class interruptions in the Task nonpreempting arm", async () => {
    const row = await screenCase(
      scenario("D"),
      policy("dynamic-nonpreempting"),
      assumptions,
    );
    expect(row.preemptions).toBeGreaterThan(0);
    expect(row.idleMs).toBe(0);
    expect(row.makespanMs).toBe(row.productiveMs + row.cleanupTotalMs);
  });

  it("conserves fixed work and rejects unsupported sub-tick fixtures", async () => {
    for (const input of headroomScenarios())
      for (const arm of policies) {
        const row = await screenCase(input, arm, {
          ...assumptions,
          cleanupMs: 5_000,
        });
        expect(row.makespanMs).toBe(
          row.productiveMs + row.cleanupTotalMs + row.idleMs,
        );
        expect(row.productiveMs).toBe(
          input.tasks.reduce((sum, task) => sum + task.durationMs, 0),
        );
      }
    await expect(
      screenCase(scenario("light"), policy("native"), {
        ...assumptions,
        cleanupMs: 500,
      }),
    ).rejects.toThrow("tick-aligned");
  });
});
