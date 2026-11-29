/** Task scores are independent of the native queue's reserved system classes. */
export interface PriorityWeights {
  readonly importance: number;
  readonly urgency: number;
  readonly eventImpact: number;
  readonly aging: number;
  readonly dependencyImpact: number;
}

export interface PriorityConfig {
  readonly weights: PriorityWeights;
  readonly deadlineHorizonMs: number;
  readonly agingHorizonMs: number;
  /** Old work eventually ties the highest ordinary task score. Explicit
   * user overrides still win, including an intentionally low priority. */
  readonly starvationAfterMs: number;
}

export const defaultPriorityConfig: PriorityConfig = {
  weights: {
    importance: 0.3,
    urgency: 0.3,
    eventImpact: 0.25,
    aging: 0.1,
    dependencyImpact: 0.05,
  },
  deadlineHorizonMs: 24 * 60 * 60_000,
  agingHorizonMs: 60 * 60_000,
  starvationAfterMs: 4 * 60 * 60_000,
};

export interface PriorityInput {
  readonly basePriority: number;
  readonly importance?: number;
  readonly urgency?: number;
  readonly eventImpact?: number;
  readonly dependencyImpact?: number;
  readonly deadlineMs?: number | null;
  readonly waitingMs?: number;
  readonly override?: {
    readonly value: number;
    readonly expiresAtMs?: number;
  } | null;
}

export interface PriorityScore {
  readonly effectivePriority: number;
  readonly urgency: number;
  readonly aging: number;
  readonly overridden: boolean;
  readonly starvationProtected: boolean;
}

/** Pure scoring: callers own authorization, metadata and the clock. */
export function scorePriority(
  input: PriorityInput,
  now: number,
  config: PriorityConfig = defaultPriorityConfig,
): PriorityScore {
  requireFinite(now, "now");
  requireScore(input.basePriority, "basePriority");
  const { weights } = config;
  for (const value of Object.values(weights)) {
    requireFinite(value, "weight");
    if (value < 0) throw new RangeError("Weights cannot be negative");
  }
  const total = Object.values(weights).reduce((sum, value) => sum + value, 0);
  if (total <= 0) throw new RangeError("At least one weight must be positive");
  for (const horizon of [
    config.deadlineHorizonMs,
    config.agingHorizonMs,
    config.starvationAfterMs,
  ]) {
    requireFinite(horizon, "horizon");
    if (horizon <= 0) throw new RangeError("Time horizons must be positive");
  }
  const importance = input.importance ?? input.basePriority;
  const explicitUrgency = input.urgency ?? input.basePriority;
  const eventImpact = input.eventImpact ?? input.basePriority;
  const dependencyImpact = input.dependencyImpact ?? input.basePriority;
  for (const feature of [
    importance,
    explicitUrgency,
    eventImpact,
    dependencyImpact,
  ])
    requireScore(feature, "feature");
  const waiting = input.waitingMs ?? 0;
  requireFinite(waiting, "waitingMs");
  if (waiting < 0) throw new RangeError("Waiting time cannot be negative");
  let deadlineUrgency = 0;
  if (input.deadlineMs !== undefined && input.deadlineMs !== null) {
    requireFinite(input.deadlineMs, "deadlineMs");
    deadlineUrgency = bound(
      100 * (1 - (input.deadlineMs - now) / config.deadlineHorizonMs),
    );
  }
  const urgency = Math.max(explicitUrgency, deadlineUrgency);
  const aging = bound((100 * waiting) / config.agingHorizonMs);
  let effectivePriority =
    (weights.importance * importance +
      weights.urgency * urgency +
      weights.eventImpact * eventImpact +
      weights.aging * aging +
      weights.dependencyImpact * dependencyImpact) /
    total;
  const starvationProtected = waiting >= config.starvationAfterMs;
  if (starvationProtected) effectivePriority = 100;
  let overridden = false;
  if (input.override) {
    requireScore(input.override.value, "override");
    if (input.override.expiresAtMs !== undefined)
      requireFinite(input.override.expiresAtMs, "override expiry");
    if (
      input.override.expiresAtMs === undefined ||
      now < input.override.expiresAtMs
    ) {
      effectivePriority = input.override.value;
      overridden = true;
    }
  }
  return {
    effectivePriority: Math.round(bound(effectivePriority) * 100) / 100,
    urgency,
    aging,
    overridden,
    starvationProtected: starvationProtected && !overridden,
  };
}

export interface PreemptionConfig {
  readonly threshold: number;
  readonly lambda: number;
  readonly cooldownMs: number;
  readonly minimumRunMs: number;
  readonly maximumPreemptions: number;
  readonly contextTokenBudget: number;
  readonly shortTaskMs: number;
}

export const defaultPreemptionConfig: PreemptionConfig = {
  threshold: 10,
  lambda: 0.5,
  cooldownMs: 30_000,
  minimumRunMs: 5_000,
  maximumPreemptions: 3,
  contextTokenBudget: 32_768,
  shortTaskMs: 30_000,
};

export interface PreemptionCandidate {
  readonly id: string;
  readonly priority: number;
  /** True only when the existing Runtime's safe-yield checks pass. */
  readonly safeToPause: boolean;
  readonly startedAtMs: number;
  readonly preemptionCount: number;
  readonly lastPreemptedAtMs?: number;
  readonly progress?: number;
  readonly estimatedRemainingMs?: number;
  readonly resumeTokens?: number;
}

export interface PreemptionDecision {
  readonly candidateId: string;
  readonly gain: number;
  readonly cost: number;
}

/** Unknown cost components are pessimistic, never advertised as zero cost. */
export function preemptionCost(
  candidate: PreemptionCandidate,
  config: PreemptionConfig = defaultPreemptionConfig,
): number {
  const tokenCost =
    candidate.resumeTokens === undefined
      ? 100
      : bound((100 * candidate.resumeTokens) / config.contextTokenBudget);
  const progressCost =
    candidate.progress === undefined ? 100 : bound(100 * candidate.progress);
  const remainingCost =
    candidate.estimatedRemainingMs === undefined
      ? 100
      : bound(100 * (1 - candidate.estimatedRemainingMs / config.shortTaskMs));
  return 0.5 * tokenCost + 0.25 * progressCost + 0.25 * remainingCost;
}

/** A decision is only a request to the native yield path. The caller must
 * retain the lease until the Computer confirms cleanup. */
export function selectPreemptionCandidate(
  waitingPriority: number,
  candidates: readonly PreemptionCandidate[],
  now: number,
  config: PreemptionConfig = defaultPreemptionConfig,
): PreemptionDecision | undefined {
  requireScore(waitingPriority, "waiting priority");
  requireFinite(now, "now");
  for (const value of Object.values(config)) {
    requireFinite(value, "preemption setting");
    if (value < 0)
      throw new RangeError("Preemption settings cannot be negative");
  }
  if (config.contextTokenBudget <= 0 || config.shortTaskMs <= 0)
    throw new RangeError("Cost normalizers must be positive");
  if (!Number.isSafeInteger(config.maximumPreemptions))
    throw new RangeError("Maximum preemptions must be an integer");
  let best: PreemptionDecision | undefined;
  for (const candidate of candidates) {
    if (
      !candidate.safeToPause ||
      !Number.isFinite(candidate.priority) ||
      candidate.priority < 0 ||
      candidate.priority > 100 ||
      !Number.isFinite(candidate.startedAtMs) ||
      !Number.isSafeInteger(candidate.preemptionCount) ||
      candidate.preemptionCount < 0 ||
      candidate.preemptionCount >= config.maximumPreemptions ||
      now - candidate.startedAtMs < config.minimumRunMs ||
      (candidate.lastPreemptedAtMs !== undefined &&
        (!Number.isFinite(candidate.lastPreemptedAtMs) ||
          now - candidate.lastPreemptedAtMs < config.cooldownMs)) ||
      [
        candidate.progress,
        candidate.estimatedRemainingMs,
        candidate.resumeTokens,
      ].some(
        (value) =>
          value !== undefined && (!Number.isFinite(value) || value < 0),
      ) ||
      (candidate.progress !== undefined && candidate.progress > 1)
    )
      continue;
    const cost = preemptionCost(candidate, config);
    const gain = waitingPriority - candidate.priority - config.lambda * cost;
    if (gain <= config.threshold || (best && gain <= best.gain)) continue;
    best = { candidateId: candidate.id, gain, cost };
  }
  return best;
}

function bound(value: number): number {
  return Math.max(0, Math.min(100, value));
}

function requireFinite(value: number, name: string): void {
  if (!Number.isFinite(value)) throw new RangeError(`${name} must be finite`);
}

function requireScore(value: number, name: string): void {
  requireFinite(value, name);
  if (value < 0 || value > 100)
    throw new RangeError(`${name} must be between 0 and 100`);
}
