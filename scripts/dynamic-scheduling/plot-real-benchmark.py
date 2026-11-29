#!/usr/bin/env python3
"""Plot verified real Runtime summaries, keeping simulated data separate."""
import argparse
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--summary', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    summary = json.loads(args.summary.read_text())
    if summary.get('status') != 'measured' or summary.get('verified_trials', 0) == 0:
        raise ValueError('A measured summary of collector-verified real trials is required')

    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    scenarios = [('queued-urgent', 'Existing Task becomes urgent'),
                 ('mixed-length', 'Long and short Tasks'),
                 ('competing-urgent', 'Competing urgent Tasks')]
    strategies = [('native', 'Native', '#64748b'),
                  ('dynamic', 'Dynamic', '#d97706'),
                  ('proposed', 'Cost-aware', '#2563eb')]
    trial_urgent_means = all('urgent_admission_trial_mean_ms' in group and
                            'urgent_completion_trial_mean_ms' in group for group in summary['groups'].values())
    metrics = [('urgent_admission_trial_mean_ms' if trial_urgent_means else 'urgent_admission_ms', 'Urgent admission delay (seconds)', 0.001),
               ('urgent_completion_trial_mean_ms' if trial_urgent_means else 'urgent_completion_ms', 'Urgent completion delay (seconds)', 0.001),
               ('mean_task_completion_ms', 'Mean Task completion (seconds)', 0.001),
               ('throughput_tasks_per_second', 'Throughput (Tasks / minute)', 60)]
    fig, axes = plt.subplots(2, 2, figsize=(13, 9), layout='constrained')
    for ax, (metric, title, scale) in zip(axes.flat, metrics):
        for index, (strategy, label, color) in enumerate(strategies):
            for scenario_index, (scenario, _) in enumerate(scenarios):
                group = summary['groups'][scenario + '/' + strategy]
                value = group[metric]
                x = scenario_index + (index - 1) * 0.24
                if value['mean'] is None:
                    ax.text(x, 0, 'unavailable', rotation=90, fontsize=7, ha='center', va='bottom')
                    continue
                mean = value['mean'] * scale
                ax.bar(x, mean, width=0.22, color=color,
                       label=label if scenario_index == 0 else None)
                deviation = value.get('stdev')
                if deviation is not None:
                    ax.errorbar(x, mean, yerr=deviation * scale, color='#1e293b',
                                capsize=3, linewidth=1, fmt='none')
                ax.annotate(f"n={group['n']}", (x, mean), xytext=(0, 5),
                            textcoords='offset points', ha='center', fontsize=7)
        ax.set_title(title, fontsize=12)
        ax.set_xticks(range(len(scenarios)), [title for _, title in scenarios], fontsize=8)
        ax.set_xlim(-0.5, len(scenarios) - 0.5)
        ax.set_ylim(bottom=0)
        ax.grid(axis='y', alpha=0.18)
        ax.set_axisbelow(True)
        ax.spines[['top', 'right']].set_visible(False)
    axes[0, 0].legend(frameon=False, fontsize=9)
    fig.suptitle('Real Linger / Pi / local Qwen3 scheduling trials', fontsize=16)
    urgent_note = ('Urgent targets are averaged within each trial before estimating means and SD.' if trial_urgent_means else
                   'Legacy summary pools urgent targets: its urgent error bars show target-level SD, not trial-level SD.')
    fig.supxlabel(
        f"{summary['verified_trials']} verified trials; n labels count trials. Bars are means; error bars are sample SD.\n"
        + urgent_note + ' Shared cache and device load are uncontrolled.\n'
        'Cost-aware includes stability guards; unavailable resource metrics do not establish a separate resource-control gain.\n'
        'No P95 or confidence interval is inferred; a missing error bar at n=1 does not mean zero uncertainty.',
        fontsize=9)
    args.output.mkdir(parents=True, exist_ok=True)
    for extension in ('png', 'svg'):
        fig.savefig(args.output / ('real-comparison.' + extension), dpi=180)
    plt.close(fig)


if __name__ == '__main__':
    main()
