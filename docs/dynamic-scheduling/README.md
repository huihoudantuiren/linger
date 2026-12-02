# Experimental dynamic scheduling

This extension is maintained in the [experimental Linger fork](../fork/overview.md).
It preserves the upstream TeamHub, Context Run loop, ModelQueue and native
Computer Session boundaries. Scheduling is disabled by default.

- [Algorithm and safety boundaries](algorithm.md)
- [Real benchmark results and limitations](real-benchmark.md)
- [Offline headroom diagnosis and controlled CPU sensitivity](offline-headroom.md)
- [Tool-wait overlap: CPU protocol, stronger baselines and counterexamples](tool-wait-overlap.md)
- [Request admission through real Pi processes: CPU integration proof](pi-request-admission.md)
- [Tool execution literature: dependency graphs, asynchronous calls and resource limits](tool-related-work.md)
- [Real SQLite tools with scripted inference: batching, overlap and counterexamples](tool-granularity-results.md)
- [KV persistence and warm-up: real CPU inference, native-cache baseline and historical cache counters](kv-offload-and-warmup.md)
- [Optional dynamic priority from tool boundaries and cache-read history](tool-kv-priority.md)
- [Cache-sensitive ordering: real CPU gains under constrained capacity, tradeoffs and incomplete measurements](cache-priority-results.md)
- [Persistent personal agents: literature, native cache mechanisms and the selected experiment](persistent-service-research.md)
- [Persistent-service measurements: returning Tasks, cache capacity and first-response tradeoffs](persistent-service-results.md)
- [Configurable persistent service: mixed arrivals, priorities, tools and cache reuse in one workload](service-scenario.md)
- [Mixed-scenario qualification: complete calls, output mismatch and no valid performance pair](service-scenario-qualification.md)
- [Mixed-service cache tuning: paired CPU results, memory cost and priority tradeoffs](service-cache-tuning-results.md)
- [Bounded prefill parallelism: same-cache CPU gains, compute cost and a scheduling counterexample](prefill-parallelism-results.md)
- [Inspect published service results and regenerate the README figure without inference](inspect-results.md)
- [ModelQueue ordering: CPU overhead improvements, small-queue regressions and rejected candidates](queue-order-results.md)
- [Queue reprioritization follow-up: rejected candidates, repeatability controls and result inspection](queue-reinsert-results.md)
- [CPU and optional real-workflow reproduction](reproduce.md)
- [Published numeric data provenance](published-data/provenance.json)
- [Fork attribution and contribution boundaries](../fork/provenance.md)
- [Roadmap](../../ROADMAP.md)

Raw operational logs, screenshots, server configuration and original native
Session archives are retained privately in the original development checkout.
They are not included in this publication. Published tables are a reviewed
subset, not a replacement for those records or an independently auditable full
native execution archive.
