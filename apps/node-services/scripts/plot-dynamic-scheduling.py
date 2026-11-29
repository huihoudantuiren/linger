"""Plot retained synthetic ModelQueue results. No inferred GPU measurements."""
import json
import pathlib
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

root = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "docs/dynamic-scheduling/results")
rows = json.loads((root / "summary.json").read_text())
strategies = ["fifo", "native", "dynamic", "proposed"]
colors = ["#64748b", "#2563eb", "#f59e0b", "#16a34a"]
x = np.arange(len(rows))
fig, axes = plt.subplots(2, 1, figsize=(11, 7), constrained_layout=True)
for index, (strategy, color) in enumerate(zip(strategies, colors)):
    selected = [next(item for item in row["policies"] if item["strategy"] == strategy) for row in rows]
    axes[0].bar(x + (index - 1.5) * 0.20, [item["medianCompletionMs"] / 1000 for item in selected], width=0.19, color=color, label=strategy)
    axes[1].bar(x + (index - 1.5) * 0.20, [np.nan if item["urgentResponseMs"] is None else item["urgentResponseMs"] / 1000 for item in selected], width=0.19, color=color)
axes[0].set_ylabel("Mean completion time (s)")
axes[1].set_ylabel("Urgent response latency (s)")
for axis in axes:
    axis.set_xticks(x, [row["scenario"] for row in rows])
    axis.grid(axis="y", alpha=0.2)
    axis.set_axisbelow(True)
axes[0].legend(ncol=4)
axes[1].set_xlabel("Synthetic scenario (missing bars: no urgent event or zero latency; see CSV)")
fig.suptitle("Production ModelQueue, synthetic cooperative Runtime workload\nThree deterministic repeats; no real LLM/GPU inference", fontsize=13)
for suffix in ("svg", "png"):
    fig.savefig(root / f"comparison.{suffix}", dpi=160, metadata={"Creator": "Matplotlib"})

# Keep generated SVG paths free of trailing whitespace for repository checks.
_svg = root / "comparison.svg"
_svg.write_text("\n".join(line.rstrip() for line in _svg.read_text().splitlines()) + "\n")
