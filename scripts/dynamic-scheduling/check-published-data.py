#!/usr/bin/env python3
"""Check public numeric evidence without models, services or private transcripts."""
import csv
import hashlib
import json
import math
from pathlib import Path
import statistics

DEFAULT = Path(__file__).resolve().parents[2] / 'docs/dynamic-scheduling/published-data'


def rows(directory, name):
    with (directory / name).open(newline='') as stream:
        return list(csv.DictReader(stream))


def close(actual, expected):
    if not math.isfinite(float(actual)) or not math.isclose(float(actual), expected, rel_tol=1e-9, abs_tol=1e-8):
        raise ValueError('Published arithmetic differs from the underlying observations')


def verify(directory=DEFAULT):
    manifest = json.loads((directory / 'provenance.json').read_text())
    expected_files = {'attempts.csv', 'trials.csv', 'paired.csv', 'paired-readout.csv', 'summary.csv'}
    if set(manifest['files']) != expected_files:
        raise ValueError('Unexpected public evidence inventory')
    for name, metadata in manifest['files'].items():
        if hashlib.sha256((directory / name).read_bytes()).hexdigest() != metadata['published_sha256']:
            raise ValueError('Published evidence hash mismatch: ' + name)
    attempts, trials = rows(directory, 'attempts.csv'), rows(directory, 'trials.csv')
    if len(attempts) != 45 or len({r['cell_id'] for r in attempts}) != 45 or len(trials) != 34:
        raise ValueError('Attempt and accepted-trial denominators differ')
    if {r['label'] for r in attempts if r['status'] == 'verified'} != {r['label'] for r in trials}:
        raise ValueError('Accepted samples do not match original attempt outcomes')
    for strategy, accepted in [('native', 10), ('dynamic', 12), ('proposed', 12)]:
        if sum(r['strategy'] == strategy for r in attempts) != 15 or sum(r['strategy'] == strategy for r in trials) != accepted:
            raise ValueError('Strategy denominator differs')
    lookup = {(r['scenario'], r['strategy'], r['repeat']): r for r in trials}
    pairs = rows(directory, 'paired.csv')
    for row in pairs:
        scenario, comparison = row['comparison'].split('/')
        baseline = comparison.split('-vs-')[1]
        a = float(lookup[scenario, 'proposed', row['repeat']][row['metric']])
        b = float(lookup[scenario, baseline, row['repeat']][row['metric']])
        close(row['proposed'], a)
        close(row['baseline'], b)
        close(row['difference_proposed_minus_baseline'], a - b)
        if b == 0:
            if row['relative_change_percent'] or row['improvement_percent']:
                raise ValueError('Zero baseline cannot have a relative improvement')
        else:
            close(row['relative_change_percent'], 100 * (a / b - 1))
            no_direction = row['metric'] in ('cost_resume_success_rate', 'cost_policy_preemption_count', 'native_cancellation_count') or row['metric'].endswith(('coverage_fraction', 'cached_prompt_tokens'))
            if no_direction:
                if row['improvement_percent']:
                    raise ValueError('An undirected diagnostic cannot claim improvement')
            else:
                sign = 1 if row['metric'] == 'throughput_tasks_per_second' else -1
                close(row['improvement_percent'], sign * 100 * (a / b - 1))
    readout = rows(directory, 'paired-readout.csv')
    for row in readout:
        selected = [p for p in pairs if p['comparison'] == row['comparison'] and p['metric'] == row['metric'] and p['relative_change_percent']]
        values = [float(p['relative_change_percent']) for p in selected]
        if len(values) != int(row['n_pairs']) or ','.join(p['repeat'] for p in selected) != row['repeats']:
            raise ValueError('Paired count or repeated-cell identities differ')
        close(row['mean_per_pair_relative_change_percent'], statistics.mean(values))
        if len(values) > 1:
            close(row['sample_sd_per_pair_relative_change_percent'], statistics.stdev(values))
        elif row['sample_sd_per_pair_relative_change_percent']:
            raise ValueError('A single pair has no sample standard deviation')
    return {'attempts': len(attempts), 'accepted': len(trials), 'pairs_checked': len(pairs), 'readouts_checked': len(readout), 'scope': 'Public arithmetic and integrity, not native-execution acceptance'}


if __name__ == '__main__':
    print(json.dumps(verify(), indent=2))
