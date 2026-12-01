import type { PriorityScore } from "./policy.js";

/** Bounded scheduling hints, never inference-engine residency or permission. */
export interface RuntimePrioritySignals {
  readonly waitingForTools: boolean;
  readonly toolReadyAtMs?: number;
  readonly cache?: {
    readonly observedAtMs: number;
    readonly promptTokens: number;
    readonly cachedTokens: number;
  };
}

/** A same-Run continuation may retain observations until their original expiry. */
export interface RuntimePriorityState {
  signals?: RuntimePrioritySignals;
}

export interface RuntimePriorityConfig {
  readonly enabled: boolean;
  readonly maxAdjustment: number;
  readonly toolReadyTtlMs: number;
  readonly cacheTtlMs: number;
}

export const defaultRuntimePriorityConfig: RuntimePriorityConfig = {
  enabled: false,
  maxAdjustment: 10,
  toolReadyTtlMs: 5_000,
  cacheTtlMs: 30_000,
};

export interface RuntimePriorityAdjustment {
  readonly effectivePriority: number;
  readonly semanticPriority: number;
  readonly toolAdjustment: number;
  readonly cacheAdjustment: number;
  readonly expiresAtMs?: number;
}

export function validateRuntimePriorityConfig(
  config: RuntimePriorityConfig,
): void {
  if (
    typeof config.enabled !== "boolean" ||
    !Number.isFinite(config.maxAdjustment) ||
    config.maxAdjustment < 0 ||
    config.maxAdjustment > 20 ||
    [config.toolReadyTtlMs, config.cacheTtlMs].some(
      (value) => !Number.isSafeInteger(value) || value < 1 || value > 300_000,
    )
  )
    throw new RangeError("Invalid runtime priority bounds or expiry");
}

/** Cache-read history is a short-lived affinity hint, not a current KV hit. */
export function adjustRuntimePriority(
  base: PriorityScore,
  signals: RuntimePrioritySignals | undefined,
  now: number,
  config: RuntimePriorityConfig = defaultRuntimePriorityConfig,
): RuntimePriorityAdjustment {
  validateRuntimePriorityConfig(config);
  const unchanged = {
    effectivePriority: base.effectivePriority,
    semanticPriority: base.effectivePriority,
    toolAdjustment: 0,
    cacheAdjustment: 0,
  };
  if (
    !config.enabled ||
    !signals ||
    !Number.isFinite(now) ||
    base.overridden ||
    base.starvationProtected ||
    config.maxAdjustment === 0
  )
    return unchanged;

  const expiries: number[] = [];
  const fresh = (observed: number | undefined, ttl: number): boolean =>
    observed !== undefined &&
    Number.isFinite(observed) &&
    observed <= now &&
    now < observed + ttl;
  let toolAdjustment = 0;
  let cacheAdjustment = 0;
  if (signals.waitingForTools) {
    toolAdjustment = -config.maxAdjustment;
  } else {
    if (fresh(signals.toolReadyAtMs, config.toolReadyTtlMs)) {
      toolAdjustment = config.maxAdjustment / 2;
      expiries.push(signals.toolReadyAtMs! + config.toolReadyTtlMs);
    }
    const cache = signals.cache;
    if (
      cache &&
      fresh(cache.observedAtMs, config.cacheTtlMs) &&
      Number.isSafeInteger(cache.promptTokens) &&
      cache.promptTokens > 0 &&
      Number.isSafeInteger(cache.cachedTokens) &&
      cache.cachedTokens > 0 &&
      cache.cachedTokens <= cache.promptTokens
    ) {
      cacheAdjustment =
        ((config.maxAdjustment / 2) * cache.cachedTokens) / cache.promptTokens;
      expiries.push(cache.observedAtMs + config.cacheTtlMs);
    }
  }
  return {
    semanticPriority: base.effectivePriority,
    effectivePriority:
      Math.round(
        Math.max(
          0,
          Math.min(
            100,
            base.effectivePriority + toolAdjustment + cacheAdjustment,
          ),
        ) * 100,
      ) / 100,
    toolAdjustment,
    cacheAdjustment,
    ...(expiries.length ? { expiresAtMs: Math.min(...expiries) } : {}),
  };
}
