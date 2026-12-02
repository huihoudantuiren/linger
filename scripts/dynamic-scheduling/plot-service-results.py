#!/usr/bin/env python3
"""Render the published CPU prefill comparison with Matplotlib; no inference."""

import argparse
import importlib.util
import io
from pathlib import Path

spec = importlib.util.spec_from_file_location("service_results", Path(__file__).with_name("inspect-service-results.py"))
results = importlib.util.module_from_spec(spec)
spec.loader.exec_module(results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="generated SVG destination")
    args = parser.parse_args()
    report = results.inspect("prefill")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams.update({"font.family": "sans-serif", "font.sans-serif": ["DejaVu Sans", "Arial", "sans-serif"],
                         "font.size": 10, "svg.fonttype": "none",
                         "svg.hashsalt": "linger-prefill-comparison-v1"})
    fig, axes = plt.subplots(1, 2, figsize=(11.6, 4.7), sharey=True)
    fig.patch.set_facecolor("#f6f8fa")
    fig.subplots_adjust(left=.20, right=.97, top=.73, bottom=.23, wspace=.16)
    fig.text(.045, .91, "Less waiting. An explicit CPU budget.", fontsize=20, weight="bold", color="#172b3b")
    fig.text(.045, .85, "Mixed personal-agent workload  /  128 MiB native cache  /  CPU inference", fontsize=11, color="#536471")
    labels = [f"{'Semantic' if g['arm'] == 'baseline' else 'Runtime hints'}\n{g['setting']} prefill thread{'s' if g['setting'] != 1 else ''}"
              for g in report["groups"]]
    colors = ["#5e81ac", "#c88943", "#268774", "#8b78b3"]
    for ax, metric, title in zip(axes, ("service_seconds", "cpu_seconds"), ("Complete service (seconds)", "Model CPU time (seconds)")):
        ax.set_facecolor("#f6f8fa")
        for y, (group, color) in enumerate(zip(report["groups"], colors)):
            value = group["medians"][metric]
            ax.barh(y, value, height=.55, color=color, alpha=.9, zorder=2)
            for offset, sample in zip((-.12, 0, .12), group["samples"]):
                ax.scatter(sample[metric], y + offset, s=17, facecolors="#ffffff", edgecolors="#233947", linewidths=.7, zorder=3)
            ax.text(value + 1.1, y, f"{value:.1f}", va="center", fontsize=10, color="#24394a", weight="bold")
        ax.set_title(title, loc="left", fontsize=11, color="#24394a", pad=14)
        ax.set_xlim(0, 52)
        ax.set_xticks([0, 10, 20, 30, 40, 50])
        ax.grid(axis="x", color="#dce3e8", linewidth=.7, zorder=0)
        ax.spines[["top", "right", "left", "bottom"]].set_visible(False)
        ax.tick_params(axis="both", length=0, labelcolor="#526373", pad=8)
    axes[0].set_yticks(range(len(labels)), labels, fontsize=10)
    axes[0].invert_yaxis()
    fig.text(.045, .12, "Bars = medians   ·   Dots = all 3 measured rounds per configuration   ·   Lower is better on both axes", fontsize=9, color="#526373")
    fig.text(.045, .065, "Qwen3-0.6B · 12 calls/cell · decode stays at 1 thread · model CPU excludes the queue and tools · not a full-app benchmark", fontsize=8.5, color="#526373")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    svg = io.StringIO()
    fig.savefig(svg, format="svg", metadata={"Date": None, "Title": "Linger: published prefill time and CPU cost", "Description": "All 12 measured cells from the checksum-verified prefill-parallelism evidence; bars are medians and dots are individual rounds."})
    # Keep text selectable, avoid embedded font data, and normalize generated whitespace for Git.
    args.output.write_text("\n".join(line.rstrip() for line in svg.getvalue().splitlines()) + "\n", encoding="utf-8")
    plt.close(fig)


if __name__ == "__main__":
    main()
