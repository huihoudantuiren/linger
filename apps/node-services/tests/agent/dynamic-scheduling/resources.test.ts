import { describe, expect, it, vi } from "vitest";
import {
  parseResourceMetrics,
  ResourceMonitor,
  type ResourceSampleObservation,
} from "../../../src/agent/dynamic-scheduling/resources.js";

describe("resource capability detection", () => {
  it("detects metric versions and sums external load while not inventing GPU or TTFT", () => {
    expect(
      parseResourceMetrics(
        'vllm:num_requests_running{model="a"} 2\nvllm:num_requests_running{model="b"} 1\nvllm:num_requests_waiting 0\nvllm:gpu_cache_usage_perc .8',
        10,
      ),
    ).toMatchObject({
      status: "available",
      runningRequests: 3,
      waitingRequests: 0,
      kvCacheUsage: 0.8,
      gpuUtilization: null,
      ttft: null,
    });
    expect(parseResourceMetrics("unknown 4", 10).status).toBe("unavailable");
  });
  it("limits stale/unavailable metrics to one and subtracts external requests", async () => {
    let now = 100_000;
    const request = async () =>
      new Response(
        "vllm:num_requests_running 3\nvllm:num_requests_waiting 0\nvllm:kv_cache_usage_perc .5",
      );
    const monitor = new ResourceMonitor(
      "http://localhost/metrics",
      4,
      request,
      () => now,
    );
    expect(monitor.cap(1)).toBe(1);
    await monitor.refresh();
    expect(monitor.cap(1)).toBe(2);
    now += 46_000;
    expect(monitor.cap(1)).toBe(1);
  });
  it("falls back on unsupported endpoints", async () => {
    const observed = vi.fn();
    const monitor = new ResourceMonitor(
      "http://localhost/metrics",
      8,
      async () => new Response("", { status: 501 }),
      () => 100_000,
      observed,
    );
    await monitor.refresh();
    expect(monitor.snapshot.status).toBe("unavailable");
    expect(monitor.cap(0)).toBe(1);
    expect(observed).toHaveBeenCalledExactlyOnceWith({
      snapshot: monitor.snapshot,
      httpStatus: 501,
      failure: "http_error",
      fallbackCap: 1,
    });
    expect(JSON.stringify(observed.mock.calls)).not.toContain("http://");
  });
  it("emits only actual samples, retaining single-flight and the polling interval", async () => {
    let now = 100_000;
    const request = vi.fn(async () => new Response("private response body"));
    const observed = vi.fn();
    const monitor = new ResourceMonitor(
      "http://private-host/secret-metrics",
      4,
      request,
      () => now,
      observed,
    );
    await Promise.all([
      monitor.refresh(),
      monitor.refresh(),
      monitor.refresh(),
    ]);
    await monitor.refresh();
    expect(request).toHaveBeenCalledTimes(1);
    expect(observed).toHaveBeenCalledTimes(1);
    expect(observed.mock.calls[0]![0]).toMatchObject({
      httpStatus: 200,
      failure: "metrics_unrecognized",
      fallbackCap: 1,
    });
    expect(JSON.stringify(observed.mock.calls)).not.toContain("private");
    now += 15_000;
    await monitor.refresh();
    expect(request).toHaveBeenCalledTimes(2);
    expect(observed).toHaveBeenCalledTimes(2);
  });
  it("construction and an absent endpoint create no probes or sample events", async () => {
    const request = vi.fn();
    const observed = vi.fn();
    const monitor = new ResourceMonitor(
      undefined,
      4,
      request,
      Date.now,
      observed,
    );
    await monitor.refresh();
    new ResourceMonitor(
      "http://private-host/metrics",
      4,
      request,
      Date.now,
      observed,
    );
    expect(request).not.toHaveBeenCalled();
    expect(observed).not.toHaveBeenCalled();
  });
  it("does not disclose transport errors or let an observer break fallback", async () => {
    const observed = vi.fn<(sample: ResourceSampleObservation) => void>(() => {
      throw new Error("Broken diagnostic sink");
    });
    const monitor = new ResourceMonitor(
      "http://private-host/metrics",
      4,
      async () => {
        throw new Error("private authorization material");
      },
      () => 100_000,
      observed,
    );
    await expect(monitor.refresh()).resolves.toBeUndefined();
    expect(observed.mock.calls[0]![0]).toMatchObject({
      httpStatus: null,
      failure: "transport_error",
      fallbackCap: 1,
    });
    expect(JSON.stringify(observed.mock.calls)).not.toContain("private");
    expect(monitor.cap(0)).toBe(1);
  });
});
