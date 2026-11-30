import type { SchedulingPolicyConfiguration } from "./configuration.js";
import type { RunPriority } from "../../model-tasks.js";
import {
  scorePriority,
  type PriorityInput,
  type PriorityScore,
} from "./policy.js";
import {
  adjustRuntimePriority,
  type RuntimePriorityAdjustment,
  type RuntimePrioritySignals,
  type RuntimePriorityState,
} from "./runtime-priority.js";

// Transient runtime hints must not become the fallback semantic priority.
const acceptedScores = new WeakMap<RunPriority, PriorityScore>();

/** TeamHub remains authoritative; polling never writes task state. */
export interface DynamicSchedulingOptions {
  readonly read: (
    contextKey: string,
    signal: AbortSignal,
  ) => Promise<PriorityInput | undefined>;
  readonly maxConcurrency: number;
  readonly policy?: SchedulingPolicyConfiguration;
  readonly resourceCap?: (localActive: number) => number | undefined;
  readonly refreshMs?: number;
}

export interface PriorityWatch {
  readonly ready: Promise<void>;
  stop(): void;
  setRunning(running: boolean): void;
  updateRuntime(signals: RuntimePrioritySignals): void;
}

/** Serial refreshes avoid stale responses overwriting newer priorities. */
export function watchTaskPriority(options: {
  readonly scheduling: DynamicSchedulingOptions;
  readonly contextKey: string;
  readonly priority: RunPriority;
  readonly signal: AbortSignal;
  readonly changed: (
    previous: number,
    next: number,
    adjustment?: RuntimePriorityAdjustment,
  ) => void;
  readonly failed: () => void;
  readonly now?: () => number;
  readonly waiting?: { accumulatedMs: number };
  readonly refreshed?: () => void;
  readonly runtime?: RuntimePriorityState;
}): PriorityWatch {
  const now = options.now ?? Date.now;
  const controller = new AbortController();
  const signal = AbortSignal.any([controller.signal, options.signal]);
  let timer: ReturnType<typeof setTimeout> | undefined;
  let runtimeTimer: ReturnType<typeof setTimeout> | undefined;
  let semanticScore = acceptedScores.get(options.priority);
  let waitingSince = now();
  const waiting = options.waiting ?? { accumulatedMs: 0 };
  let running = false;
  const stop = () => {
    if (!signal.aborted && !running) {
      waiting.accumulatedMs += now() - waitingSince;
      waitingSince = now();
    }
    controller.abort();
    clearTimeout(timer);
    clearTimeout(runtimeTimer);
    options.signal.removeEventListener("abort", stop);
  };
  options.signal.addEventListener("abort", stop, { once: true });
  const applyScore = (
    score: number,
    adjustment?: RuntimePriorityAdjustment,
  ) => {
    const previous = options.priority.value;
    options.priority.setTaskScore(score);
    if (previous !== options.priority.value)
      options.changed(previous, options.priority.value, adjustment);
  };
  const applyCurrent = () => {
    clearTimeout(runtimeTimer);
    if (signal.aborted) return;
    if (!semanticScore) {
      applyScore(0);
      return;
    }
    const adjustment = adjustRuntimePriority(
      semanticScore,
      options.runtime?.signals,
      now(),
      options.scheduling.policy?.runtime,
    );
    // Install expiry before notifying queue listeners, which may stop this watch.
    if (adjustment.expiresAtMs !== undefined) {
      runtimeTimer = setTimeout(
        applyCurrent,
        Math.max(1, adjustment.expiresAtMs - now()),
      );
      runtimeTimer.unref?.();
    }
    applyScore(adjustment.effectivePriority, adjustment);
  };
  const retainOrDefault = () => {
    applyCurrent();
  };
  const refresh = async () => {
    if (signal.aborted) return;
    try {
      const metadata = await options.scheduling.read(
        options.contextKey,
        AbortSignal.any([signal, AbortSignal.timeout(5000)]),
      );
      if (signal.aborted) return;
      if (metadata) {
        const score = scorePriority(
          {
            ...metadata,
            waitingMs:
              waiting.accumulatedMs + (running ? 0 : now() - waitingSince),
          },
          now(),
          options.scheduling.policy?.priority,
        );
        semanticScore = score;
        acceptedScores.set(options.priority, score);
        applyCurrent();
      } else retainOrDefault();
    } catch {
      if (!signal.aborted) {
        retainOrDefault();
        options.failed();
      }
    } finally {
      if (!signal.aborted) {
        options.refreshed?.();
        timer = setTimeout(() => {
          void refresh();
        }, options.scheduling.refreshMs ?? 15_000);
        timer.unref?.();
      }
    }
  };
  return {
    ready: refresh(),
    stop,
    setRunning(value) {
      if (value === running) return;
      if (value) waiting.accumulatedMs += now() - waitingSince;
      else waitingSince = now();
      running = value;
    },
    updateRuntime(signals) {
      if (signal.aborted || !options.runtime) return;
      options.runtime.signals = signals;
      applyCurrent();
    },
  };
}
