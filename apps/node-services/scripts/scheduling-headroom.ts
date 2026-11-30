import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { parseSchedulingPolicy } from "../src/agent/dynamic-scheduling/configuration.js";
import { isMainModule } from "../src/paths.js";
import {
  benchmarkScenarios,
  simulateScenario,
  type Scenario,
  type SensitivityControls,
} from "./dynamic-scheduling-benchmark.js";

const protocol = fileURLToPath(
  new URL(
    "../../../scripts/dynamic-scheduling/research-protocol.py",
    import.meta.url,
  ),
);

/** Reuse the declared four-arm protocol, including its unchanged guards. */
export function controlPolicies() {
  const declared = JSON.parse(
    execFileSync(
      "python3",
      [
        "-c",
        "import runpy,json,sys; print(json.dumps(runpy.run_path(sys.argv[1])['POLICIES']))",
        protocol,
      ],
      { encoding: "utf8" },
    ),
  ) as Record<string, { enabled: boolean; preemption: unknown }>;
  return Object.entries(declared).map(([name, value]) => ({
    name,
    strategy: value.enabled ? ("proposed" as const) : ("native" as const),
    preemption: parseSchedulingPolicy(
      value.enabled
        ? JSON.stringify({ preemption: value.preemption })
        : undefined,
    ).preemption,
  }));
}

export function headroomScenarios(): Scenario[] {
  return [
    {
      id: "light",
      label: "No arrival overlap; urgent work starts on a free slot",
      hardLimit: 1,
      tasks: [
        { id: "ordinary", arrivalMs: 0, durationMs: 4_000, priority: 50 },
        { id: "urgent", arrivalMs: 8_000, durationMs: 3_000, priority: 10 },
      ],
      events: [{ atMs: 8_000, taskId: "urgent", priority: 100 }],
    },
    ...benchmarkScenarios().filter((scenario) =>
      ["C", "D", "E", "J"].includes(scenario.id),
    ),
    ...[30_000, 10_000].map((durationMs) => ({
      id: durationMs === 10_000 ? "near-complete" : "moderate-gap",
      label:
        durationMs === 10_000
          ? "Urgency arrives near completion"
          : "Moderate score gap with contention",
      hardLimit: 1,
      tasks: [
        { id: "ordinary", arrivalMs: 0, durationMs, priority: 50 },
        { id: "urgent", arrivalMs: 0, durationMs: 3_000, priority: 10 },
      ],
      events: [{ atMs: 8_000, taskId: "urgent", priority: 100 }],
    })),
  ];
}

export async function screenCase(
  scenario: Scenario,
  policy: ReturnType<typeof controlPolicies>[number],
  assumptions: Omit<SensitivityControls, "preemption">,
) {
  const result = await simulateScenario(scenario, policy.strategy, 1, {
    ...assumptions,
    preemption: policy.preemption,
  });
  const urgent = new Set(
    scenario.events
      .filter((event) => event.priority >= 80)
      .map((event) => event.taskId),
  );
  const ordinary = result.tasks.filter((task) => {
    const input = scenario.tasks.find((item) => item.id === task.id)!;
    return !urgent.has(task.id) && (!input.kind || input.kind === "task");
  });
  const makespanMs = Math.max(
    ...result.tasks.map((task) => task.completedAtMs),
  );
  const productiveMs = scenario.tasks.reduce(
    (sum, task) => sum + task.durationMs,
    0,
  );
  const cleanupTotalMs = result.preemptions * assumptions.cleanupMs;
  if (
    makespanMs < productiveMs + cleanupTotalMs ||
    result.tasks.some((task) => task.writes !== 1)
  )
    throw new Error("The screen lost work or duplicated a synthetic effect");
  return {
    scenario: scenario.id,
    policy: policy.name,
    contextTokens: assumptions.resumeTokens ?? "unknown",
    cleanupMs: assumptions.cleanupMs,
    refreshEveryMs: assumptions.refreshEveryMs,
    urgentResponseMs: result.urgentResponseMs,
    urgentCompletionMs: result.urgentCompletionMs,
    firstTaskCompletionMs:
      result.tasks[0]!.completedAtMs - scenario.tasks[0]!.arrivalMs,
    nonPromotedTaskMeanCompletionMs:
      ordinary.reduce(
        (sum, task) =>
          sum +
          task.completedAtMs -
          scenario.tasks.find((input) => input.id === task.id)!.arrivalMs,
        0,
      ) / ordinary.length,
    makespanMs,
    productiveMs,
    cleanupTotalMs,
    idleMs: makespanMs - productiveMs - cleanupTotalMs,
    throughputPerSecond: result.throughputPerSecond,
    preemptions: result.preemptions,
  };
}

async function main() {
  if (!process.argv[2]) throw new Error("Provide a new output directory");
  const output = path.resolve(process.argv[2]);
  const scenarios = headroomScenarios();
  const policies = controlPolicies();
  const grid = {
    contextTokens: [null, 9_617, 16_384, 32_768],
    cleanupMs: [1_000, 5_000],
    refreshEveryMs: [1_000, 15_000],
  };
  const rows = [];
  for (const scenario of scenarios)
    for (const resumeTokens of grid.contextTokens)
      for (const cleanupMs of grid.cleanupMs)
        for (const refreshEveryMs of grid.refreshEveryMs)
          for (const policy of policies)
            rows.push(
              await screenCase(scenario, policy, {
                resumeTokens: resumeTokens ?? undefined,
                cleanupMs,
                refreshEveryMs,
              }),
            );
  const sources = [
    fileURLToPath(import.meta.url),
    fileURLToPath(
      new URL("./dynamic-scheduling-benchmark.ts", import.meta.url),
    ),
    fileURLToPath(
      new URL("../src/agent/dynamic-scheduling/policy.ts", import.meta.url),
    ),
    fileURLToPath(
      new URL("../src/agent/runner-gateway/model-queue.ts", import.meta.url),
    ),
    protocol,
  ];
  const hashes = Object.fromEntries(
    await Promise.all(
      sources.map(async (file) => [
        path.basename(file),
        createHash("sha256")
          .update(await readFile(file))
          .digest("hex"),
      ]),
    ),
  );
  await mkdir(output, { recursive: true });
  const manifest = {
    evidence: "deterministic_CPU_sensitivity_screen_not_measured_speedup",
    baseCommit: execFileSync("git", ["rev-parse", "HEAD"], {
      encoding: "utf8",
    }).trim(),
    node: process.version,
    sourceSha256: hashes,
    policies,
    scenarios,
    grid,
    rows: rows.length,
    assumptions: [
      "Production ModelQueue and policy functions; synthetic cooperative holders; no Runtime, model or GPU execution.",
      "One slot, fixed task durations, identical arrivals and work per policy; one deterministic evaluation per grid cell.",
      "Progress and remaining duration are unavailable to the policy. Context counts and cleanup delays are hypothetical sensitivity inputs.",
      "9617 context tokens reproduce the cost proxy inferred from the qualified P3 decision (cost 64.67437744140625); this is not a measured recomputation cost or a trace replay.",
      "Scores use production defaults; event metadata sets all semantic features to the supplied priority, as in the real benchmark.",
      "Refresh grid is periodic polling on a fixed phase, not measured event propagation latency. New admissions are scored immediately.",
      "One-second ticks, synthetic safe boundaries, fixed cleanup delay, no repeated model work or KV/cache effects. Real resume overhead may be greater.",
      "Native reserved-class yielding is the legacy harness approximation; Task-to-Task nonpreemption does not disable reserved interruptions.",
      "No randomness or independent samples; repeated baseline values across the grid are not replications or confidence intervals.",
      "This screen cannot estimate safe overlap of tools and model calls or predict whole-workflow throughput.",
    ],
  };
  const keys = Object.keys(rows[0]!) as (keyof (typeof rows)[number])[];
  await writeFile(
    path.join(output, "manifest.json"),
    JSON.stringify(manifest, null, 2) + "\n",
    { flag: "wx" },
  );
  await writeFile(
    path.join(output, "results.csv"),
    keys.join(",") +
      "\n" +
      rows
        .map((row) => keys.map((key) => row[key] ?? "unavailable").join(","))
        .join("\n") +
      "\n",
    { flag: "wx" },
  );
  console.log(
    JSON.stringify({ evidence: manifest.evidence, rows: rows.length, output }),
  );
}

if (isMainModule(import.meta.url)) await main();
