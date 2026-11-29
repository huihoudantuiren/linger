import { isRecord } from "@linger/service-kit";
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
}

/** Explicit numeric settings; unknown keys fail rather than silently mistype. */
export function parseSchedulingPolicy(
  value?: string,
): SchedulingPolicyConfiguration {
  const parsed: unknown = value?.trim() ? JSON.parse(value) : {};
  if (
    !isRecord(parsed) ||
    Object.keys(parsed).some(
      (key) => key !== "priority" && key !== "preemption",
    )
  )
    throw new TypeError("Invalid scheduling policy object");
  const priority = {
    ...defaultPriorityConfig,
    weights: { ...defaultPriorityConfig.weights },
  };
  const preemption = { ...defaultPreemptionConfig };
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
  scorePriority({ basePriority: 0 }, 0, priority);
  selectPreemptionCandidate(0, [], 0, preemption);
  return { priority, preemption };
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
