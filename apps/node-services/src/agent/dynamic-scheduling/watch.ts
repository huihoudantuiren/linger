import type { SchedulingPolicyConfiguration } from "./configuration.js";
import type { RunPriority } from "../../model-tasks.js";
import { scorePriority, type PriorityInput } from "./policy.js";

// A Run retains its last accepted score across successive Operation watches.
// The native task value (12) otherwise looks like the highest dynamic score.
const initializedPriorities = new WeakSet<RunPriority>();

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
}

/** Serial refreshes avoid stale responses overwriting newer priorities. */
export function watchTaskPriority(options: {
  readonly scheduling: DynamicSchedulingOptions;
  readonly contextKey: string;
  readonly priority: RunPriority;
  readonly signal: AbortSignal;
  readonly changed: (previous: number, next: number) => void;
  readonly failed: () => void;
  readonly now?: () => number;
  readonly waiting?: { accumulatedMs: number };
  readonly refreshed?: () => void;
}): PriorityWatch {
  const now = options.now ?? Date.now;
  const controller = new AbortController();
  const signal = AbortSignal.any([controller.signal, options.signal]);
  let timer: ReturnType<typeof setTimeout> | undefined;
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
    options.signal.removeEventListener("abort", stop);
  };
  options.signal.addEventListener("abort", stop, { once: true });
  const applyScore = (score: number) => {
    const previous = options.priority.value;
    options.priority.setTaskScore(score);
    if (previous !== options.priority.value)
      options.changed(previous, options.priority.value);
  };
  const retainOrDefault = () => {
    if (!initializedPriorities.has(options.priority)) applyScore(0);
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
        applyScore(score.effectivePriority);
        initializedPriorities.add(options.priority);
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
  };
}
