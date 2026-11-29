import { describe, expect, it } from "vitest";
import { parseSchedulingPolicy } from "../../../src/agent/dynamic-scheduling/configuration.js";

describe("runtime scheduling policy configuration", () => {
  it("merges explicit values without mutating defaults", () => {
    const custom = parseSchedulingPolicy(
      '{"priority":{"weights":{"aging":0.2}},"preemption":{"lambda":0.25}}',
    );
    expect(custom.priority.weights.aging).toBe(0.2);
    expect(custom.preemption.lambda).toBe(0.25);
    expect(parseSchedulingPolicy().priority.weights.aging).toBe(0.1);
  });
  it.each([
    "[]",
    '{"typo":1}',
    '{"priority":{"weights":{"aging":"1"}}}',
    '{"preemption":{"minimumRunMs":-1}}',
    '{"priority":{"agingHorizonMs":0}}',
  ])("rejects invalid configuration %s", (value) =>
    expect(() => parseSchedulingPolicy(value)).toThrow(),
  );
});
