# Inspect the published service results

Read and check the public CPU measurements with Python 3.12+ and its standard
library. These commands start no model, tool or service and need no API key:

```bash
python3 scripts/dynamic-scheduling/inspect-service-results.py --study prefill
python3 scripts/dynamic-scheduling/inspect-service-results.py --study cache-budget
```

The reader verifies the selected directory's `SHA256SUMS`, then validates and
summarizes its measured CSV. It displays all four conditions, including the
counterexamples to runtime-priority gains.

| Study          | Comparison                                         | Measured cells | Rounds per condition |
| -------------- | -------------------------------------------------- | -------------: | -------------------: |
| `prefill`      | 1 or 2 prefill threads, semantic or runtime policy |             12 |                    3 |
| `cache-budget` | 64 or 128 MiB cache, semantic or runtime policy    |              8 |                    2 |

Values in the summary are **medians**, not paired percentage changes. Service
time covers the complete supplied workflow. First response is the maximum Task
first response within each cell, then the median across rounds. Model CPU time
is process user plus system time; it excludes the queue and tools. `n/a` means
not recorded, never zero. CPU time was not recorded in the cache-budget study.
Peak RSS is the model process's peak resident memory.

Read the [prefill report](prefill-parallelism-results.md) and
[cache-budget report](service-cache-tuning-results.md) for paired comparisons,
hardware, per-Task regressions, work-equality checks and limits. Increasing
threads or cache spends additional resources. These are bounded CPU workflows,
not full-application or GPU results.

## JSON and local copies

```bash
python3 scripts/dynamic-scheduling/inspect-service-results.py --study prefill --format json
python3 scripts/dynamic-scheduling/inspect-service-results.py \
  --study prefill --directory /path/to/copied/prefill-parallelism
```

JSON includes the individual measured samples and medians. The directory must
contain the complete manifest and its listed files for the selected study.
The reader rejects missing or changed bytes, duplicate entries, symbolic links
and paths outside the directory. Only flat filenames are accepted, with at most
64 entries, 8 MiB per file and 16 MiB in total.

The measured table must contain the complete declared comparison matrix with
passed measured cells, finite measurements and the expected generated work.
Throughput and, where recorded, CPU accounting must be internally consistent.
An incomplete or failed matrix exits with an error instead of a partial summary.

**Scope:** checksums detect changed bytes relative to the supplied manifest;
they do not authenticate a manifest that someone has also rewritten. Table
consistency is not independent proof of execution, output equality or tool
effects. This reader supports these two published studies. Analyze new raw runs
with the [scenario analyzer](service-scenario.md), retaining failed attempts.

## Regenerate the README figure

The checked-in figure uses the same verified prefill samples. Matplotlib is
optional and required only to render it; the inspector remains standard-library
only. The committed SVG was generated with Matplotlib 3.6.3:

```bash
python3 scripts/dynamic-scheduling/plot-service-results.py \
  --output docs/fork/assets/prefill-comparison.svg
```

Use a Python environment where Matplotlib is installed. This command explicitly
replaces the requested output SVG; it does not modify published evidence.
Bars show medians, dots show all three measured rounds per condition and both
axes start at zero. Different Matplotlib versions may produce different SVG
bytes without changing the plotted measurements.
