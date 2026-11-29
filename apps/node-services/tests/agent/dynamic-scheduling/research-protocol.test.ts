import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { parseSchedulingPolicy } from "../../../src/agent/dynamic-scheduling/configuration.js";
import { selectPreemptionCandidate } from "../../../src/agent/dynamic-scheduling/policy.js";

const script = fileURLToPath(
  new URL(
    "../../../../../scripts/dynamic-scheduling/research-protocol.py",
    import.meta.url,
  ),
);
const policies = JSON.parse(
  execFileSync(
    "python3",
    [
      "-c",
      "import runpy,json,sys; print(json.dumps(runpy.run_path(sys.argv[1])['POLICIES']))",
      script,
    ],
    { encoding: "utf8" },
  ),
) as Record<
  string,
  { enabled: boolean; preemption: Record<string, number> | null }
>;
const policy = (name: string) =>
  parseSchedulingPolicy(
    JSON.stringify({ preemption: policies[name]!.preemption }),
  ).preemption;
const candidate = {
  id: "running",
  priority: 40,
  safeToPause: true,
  startedAtMs: 0,
  preemptionCount: 0,
};

describe("research protocol uses the real native policy", () => {
  it("cost-aware pilot matches actual defaults; safe arm changes only lambda", () => {
    expect(policy("cost-aware")).toEqual(parseSchedulingPolicy().preemption);
    expect(policy("dynamic-safe")).toEqual({
      ...policy("cost-aware"),
      lambda: 0,
    });
    expect(policy("dynamic-nonpreempting")).toEqual({
      ...policy("dynamic-safe"),
      maximumPreemptions: 0,
    });
    expect(policies.native).toEqual({ enabled: false, preemption: null });
  });

  it("separates queue-only admission from bounded preemption and uncertain resume cost", () => {
    expect(
      selectPreemptionCandidate(
        100,
        [candidate],
        6000,
        policy("dynamic-nonpreempting"),
      ),
    ).toBeUndefined();
    expect(
      selectPreemptionCandidate(100, [candidate], 6000, policy("dynamic-safe"))
        ?.candidateId,
    ).toBe("running");
    expect(
      selectPreemptionCandidate(100, [candidate], 6000, policy("cost-aware")),
    ).toBeUndefined();
  });

  it.each(["dynamic-safe", "cost-aware"])(
    "%s preserves unsafe-tool, minimum-runtime, cooldown and repetition guards",
    (name) => {
      const config = policy(name);
      const low = { ...candidate, priority: 0 };
      expect(
        selectPreemptionCandidate(
          100,
          [{ ...low, safeToPause: false }],
          6000,
          config,
        ),
      ).toBeUndefined();
      expect(
        selectPreemptionCandidate(100, [low], 4000, config),
      ).toBeUndefined();
      expect(
        selectPreemptionCandidate(
          100,
          [{ ...low, lastPreemptedAtMs: 5000, preemptionCount: 1 }],
          6000,
          config,
        ),
      ).toBeUndefined();
      expect(
        selectPreemptionCandidate(
          100,
          [{ ...low, preemptionCount: 3 }],
          6000,
          config,
        ),
      ).toBeUndefined();
    },
  );
});
