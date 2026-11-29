/** Missing telemetry is represented explicitly; utilization is never capacity. */
export interface ResourceSnapshot {
  readonly status: "available" | "unavailable";
  readonly sampledAtMs: number;
  readonly runningRequests: number | null;
  readonly waitingRequests: number | null;
  readonly kvCacheUsage: number | null;
  readonly gpuUtilization: null;
  readonly ttft: null;
}

/** Bounded collection outcome; endpoint addresses and response bodies stay private. */
export interface ResourceSampleObservation {
  readonly snapshot: ResourceSnapshot;
  readonly httpStatus: number | null;
  readonly failure:
    | "http_error"
    | "transport_error"
    | "body_too_large"
    | "metrics_unrecognized"
    | null;
  readonly fallbackCap: 1 | null;
}

export function parseResourceMetrics(
  text: string,
  now: number,
): ResourceSnapshot {
  const values = new Map<string, number[]>();
  for (const line of text.split("\n")) {
    const match =
      /^([a-zA-Z_:][a-zA-Z0-9_:]*)(?:\{[^}]*\})?\s+([\d.eE+-]+)(?:\s+\d+)?$/.exec(
        line.trim(),
      );
    if (!match) continue;
    const value = Number(match[2]);
    if (Number.isFinite(value) && value >= 0)
      values.set(match[1]!, [...(values.get(match[1]!) ?? []), value]);
  }
  const metric = (names: string[], aggregate: "sum" | "max") => {
    for (const name of names) {
      const samples = values.get(name);
      if (samples?.length)
        return aggregate === "sum"
          ? samples.reduce((a, b) => a + b, 0)
          : Math.max(...samples);
    }
    return null;
  };
  const runningRequests = metric(
    [
      "vllm:num_requests_running",
      "sglang:num_running_reqs",
      "llamacpp:requests_processing",
    ],
    "sum",
  );
  const waitingRequests = metric(
    [
      "vllm:num_requests_waiting",
      "sglang:num_queue_reqs",
      "llamacpp:requests_deferred",
    ],
    "sum",
  );
  const kv = metric(
    [
      "vllm:kv_cache_usage_perc",
      "vllm:gpu_cache_usage_perc",
      "sglang:token_usage",
    ],
    "max",
  );
  return {
    status:
      runningRequests !== null && waitingRequests !== null
        ? "available"
        : "unavailable",
    sampledAtMs: now,
    runningRequests,
    waitingRequests,
    kvCacheUsage: kv !== null && kv <= 1 ? kv : null,
    gpuUtilization: null,
    ttft: null,
  };
}

/** One monitor per physical endpoint; only shrinks an operator-verified budget. */
export class ResourceMonitor {
  #snapshot: ResourceSnapshot = parseResourceMetrics("", 0);
  #pending: Promise<void> | undefined;
  constructor(
    private readonly url: string | undefined,
    private readonly maximum: number,
    private readonly request: typeof fetch = fetch,
    private readonly now: () => number = Date.now,
    private readonly observed?: (sample: ResourceSampleObservation) => void,
  ) {}

  get snapshot(): ResourceSnapshot {
    return this.#snapshot;
  }

  cap(localActive: number): number {
    const value = this.#snapshot;
    if (value.status !== "available" || this.now() - value.sampledAtMs > 45_000)
      return 1;
    if ((value.waitingRequests ?? 0) > 0 || (value.kvCacheUsage ?? 1) >= 0.9)
      return 1;
    const externalRequests = Math.max(
      0,
      (value.runningRequests ?? 0) - localActive,
    );
    return Math.max(1, this.maximum - externalRequests);
  }

  refresh(): Promise<void> {
    if (!this.url || this.now() - this.#snapshot.sampledAtMs < 15_000)
      return Promise.resolve();
    if (this.#pending) return this.#pending;
    this.#pending = this.#sample().finally(() => {
      this.#pending = undefined;
    });
    return this.#pending;
  }

  async #sample(): Promise<void> {
    let httpStatus: number | null = null;
    let failure: ResourceSampleObservation["failure"] = null;
    try {
      const response = await this.request(this.url!, {
        signal: AbortSignal.timeout(2_000),
        redirect: "error",
      });
      httpStatus = response.status;
      if (!response.ok) {
        failure = "http_error";
        throw new Error("Metrics unavailable");
      }
      const text = await response.text();
      if (text.length > 2_000_000) {
        failure = "body_too_large";
        throw new Error("Metrics too large");
      }
      this.#snapshot = parseResourceMetrics(text, this.now());
      if (this.#snapshot.status === "unavailable")
        failure = "metrics_unrecognized";
    } catch {
      failure ??= "transport_error";
      this.#snapshot = parseResourceMetrics("", this.now());
    }
    try {
      this.observed?.({
        snapshot: this.#snapshot,
        httpStatus,
        failure,
        fallbackCap: this.#snapshot.status === "unavailable" ? 1 : null,
      });
    } catch {
      // Telemetry must not change the accepted resource snapshot or admission.
    }
  }
}
