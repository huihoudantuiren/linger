import { isRecord } from "@linger/service-kit";
import {
  defaultRuntimePriorityConfig,
  validateRuntimePriorityConfig,
  type RuntimePriorityConfig,
} from "./runtime-priority.js";
import {
  defaultPriorityConfig,
  defaultPreemptionConfig,
  scorePriority,
  selectPreemptionCandidate,
  type PriorityConfig,
  type PreemptionConfig,
} from "./policy.js";

export interface SchedulingPolicyConfiguration {
  readonly priority: PriorityConfig;
  readonly preemption: PreemptionConfig;
  readonly runtime?: RuntimePriorityConfig;
}

/** Explicit policy settings; unknown keys fail rather than silently mistype. */
export function parseSchedulingPolicy(
  value?: string,
): SchedulingPolicyConfiguration {
  const parsed: unknown = value?.trim() ? JSON.parse(value) : {};
  if (
    !isRecord(parsed) ||
    Object.keys(parsed).some(
      (key) => key !== "priority" && key !== "preemption" && key !== "runtime",
    )
  )
    throw new TypeError("Invalid scheduling policy object");
  const priority = {
    ...defaultPriorityConfig,
    weights: { ...defaultPriorityConfig.weights },
  };
  const preemption = { ...defaultPreemptionConfig };
  const runtime = { ...defaultRuntimePriorityConfig };
  if (parsed.priority !== undefined) {
    if (!isRecord(parsed.priority))
      throw new TypeError("Invalid priority configuration");
    const { weights, ...rest } = parsed.priority;
    numericFields(priority, rest, [
      "deadlineHorizonMs",
      "agingHorizonMs",
      "starvationAfterMs",
    ]);
    if (weights !== undefined)
      numericFields(priority.weights, weights, Object.keys(priority.weights));
  }
  if (parsed.preemption !== undefined)
    numericFields(preemption, parsed.preemption, Object.keys(preemption));
  if (parsed.runtime !== undefined) {
    if (!isRecord(parsed.runtime))
      throw new TypeError("Invalid runtime priority configuration");
    const { enabled, ...rest } = parsed.runtime;
    if (enabled !== undefined) {
      if (typeof enabled !== "boolean")
        throw new TypeError("Runtime priority enabled must be boolean");
      runtime.enabled = enabled;
    }
    numericFields(runtime, rest, [
      "maxAdjustment",
      "toolReadyTtlMs",
      "cacheTtlMs",
    ]);
  }
  scorePriority({ basePriority: 0 }, 0, priority);
  selectPreemptionCandidate(0, [], 0, preemption);
  validateRuntimePriorityConfig(runtime);
  return { priority, preemption, runtime };
}

function numericFields(
  target: object,
  values: unknown,
  allowed: string[],
): void {
  if (!isRecord(values))
    throw new TypeError("Expected numeric configuration object");
  for (const [key, value] of Object.entries(values)) {
    if (
      !allowed.includes(key) ||
      typeof value !== "number" ||
      !Number.isFinite(value)
    )
      throw new TypeError("Invalid numeric scheduling setting");
    Object.assign(target, { [key]: value });
  }
}
