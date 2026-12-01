import { describe, expect, it } from "vitest";
import { scorePriority } from "../../../src/agent/dynamic-scheduling/policy.js";
import { parseSchedulingPolicy } from "../../../src/agent/dynamic-scheduling/configuration.js";
import {
  adjustRuntimePriority,
  defaultRuntimePriorityConfig,
  type RuntimePrioritySignals,
} from "../../../src/agent/dynamic-scheduling/runtime-priority.js";

const config = { ...defaultRuntimePriorityConfig, enabled: true };
const base = scorePriority({ basePriority: 50 }, 1_000);
const ready: RuntimePrioritySignals = {
  waitingForTools: false,
  toolReadyAtMs: 1_000,
  cache: { observedAtMs: 1_000, promptTokens: 100, cachedTokens: 80 },
};

describe("bounded tool and cache-history priority", () => {
  it("keeps the existing policy when disabled or observations are unavailable", () => {
    expect(adjustRuntimePriority(base, ready, 1_000).effectivePriority).toBe(
      45,
    );
    expect(
      adjustRuntimePriority(base, undefined, 1_000, config).effectivePriority,
    ).toBe(45);
    expect(parseSchedulingPolicy().runtime?.enabled).toBe(false);
  });

  it("releases the waiting penalty on tool return and expires each bonus at its boundary", () => {
    expect(
      adjustRuntimePriority(
        base,
        { ...ready, waitingForTools: true },
        1_000,
        config,
      ),
    ).toMatchObject({
      effectivePriority: 35,
      toolAdjustment: -10,
      cacheAdjustment: 0,
    });
    expect(adjustRuntimePriority(base, ready, 1_000, config)).toMatchObject({
      effectivePriority: 54,
      toolAdjustment: 5,
      cacheAdjustment: 4,
      expiresAtMs: 6_000,
    });
    expect(adjustRuntimePriority(base, ready, 6_000, config)).toMatchObject({
      effectivePriority: 49,
      toolAdjustment: 0,
      expiresAtMs: 31_000,
    });
    expect(adjustRuntimePriority(base, ready, 31_000, config)).toMatchObject({
      effectivePriority: 45,
      cacheAdjustment: 0,
    });
  });

  it.each([0, 20, 100])("preserves an explicit override of %i", (value) => {
    const overridden = scorePriority(
      { basePriority: 50, override: { value } },
      1_000,
    );
    for (const waitingForTools of [false, true]) {
      expect(
        adjustRuntimePriority(
          overridden,
          { ...ready, waitingForTools },
          1_000,
          config,
        ),
      ).toMatchObject({
        effectivePriority: value,
        toolAdjustment: 0,
        cacheAdjustment: 0,
      });
    }
  });

  it("preserves starvation protection and clamps hints to the ordinary score band", () => {
    const old = scorePriority(
      { basePriority: 0, waitingMs: 4 * 60 * 60_000 },
      1_000,
    );
    expect(
      adjustRuntimePriority(old, { waitingForTools: true }, 1_000, config)
        .effectivePriority,
    ).toBe(100);
    expect(
      adjustRuntimePriority(
        { ...base, effectivePriority: 99 },
        ready,
        1_000,
        config,
      ).effectivePriority,
    ).toBe(100);
    expect(
      adjustRuntimePriority(
        { ...base, effectivePriority: 1 },
        { waitingForTools: true },
        1_000,
        config,
      ).effectivePriority,
    ).toBe(0);
  });

  it.each([
    { observedAtMs: 1_001, promptTokens: 100, cachedTokens: 100 },
    { observedAtMs: NaN, promptTokens: 100, cachedTokens: 100 },
    { observedAtMs: 1_000, promptTokens: 0, cachedTokens: 0 },
    { observedAtMs: 1_000, promptTokens: 10, cachedTokens: 11 },
    { observedAtMs: 1_000, promptTokens: 10, cachedTokens: -1 },
    { observedAtMs: 1_000, promptTokens: 10, cachedTokens: 0 },
    { observedAtMs: 1_000, promptTokens: Infinity, cachedTokens: 1 },
    { observedAtMs: 1_000, promptTokens: 10, cachedTokens: 0.5 },
  ])(
    "does not manufacture cache affinity from invalid or zero counters: %j",
    (cache) => {
      expect(
        adjustRuntimePriority(
          base,
          { waitingForTools: false, cache },
          1_000,
          config,
        ),
      ).toMatchObject({ effectivePriority: 45, cacheAdjustment: 0 });
    },
  );

  it.each([
    '{"runtime":{"enabled":1}}',
    '{"runtime":{"unknown":1}}',
    '{"runtime":{"maxAdjustment":21}}',
    '{"runtime":{"maxAdjustment":-1}}',
    '{"runtime":{"cacheTtlMs":0}}',
    '{"runtime":{"cacheTtlMs":300001}}',
    '{"runtime":{"toolReadyTtlMs":1.5}}',
  ])("rejects unsafe or mistyped configuration: %s", (value) => {
    expect(() => parseSchedulingPolicy(value)).toThrow();
  });
});
