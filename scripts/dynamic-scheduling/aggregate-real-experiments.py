#!/usr/bin/env python3
"""Offline, manifest-only cross-batch benchmark aggregation.

This report-only tool never invokes a model, changes a service, or edits inputs.
Output must be a new directory under docs/dynamic-scheduling/results or the
private .linger-runtime/phase2 directory, outside every input matrix directory.
It was added after the original experiments and is not measured runtime code.
Run --self-test --matrices ORIGINAL_MATRIX before the final aggregation.
"""
import argparse
from collections import Counter
import csv
import datetime as dt
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import shutil
import statistics
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[2]
VALIDATOR = REPO / 'scripts/dynamic-scheduling/real-benchmark.py'
spec = importlib.util.spec_from_file_location('aggregate_benchmark', VALIDATOR)
bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)
EVIDENCE = {'trial.ndjson', 'proof.json', 'metrics.json'}
CONDITIONS = ('source_fingerprint', 'batch_configuration',
              'private_configuration_binding_sha256', 'measurement_epoch', 'repetitions')
USAGE_SCOPES = {'workflow': 'all_attributed_native_requests',
                'workflow_task': 'task_requests', 'workflow_non_task': 'non_task_requests'}
BASE_FIELDS = ('mean_task_completion_ms', 'throughput_tasks_per_second', 'makespan_ms',
               'cost_policy_preemption_count', 'native_cancellation_count',
               'same_session_resume_count', 'resume_success_rate', 'total_token_consumption')
EXTENDED_FIELDS = ('ordinary_a_completion_ms', 'urgent_admission_trial_mean_ms',
                   'urgent_completion_trial_mean_ms', 'workflow_duration_ms',
                   'workflow_unfinished_requests', 'workflow_unattributed_requests',
                   'cost_same_session_resume_count', 'cost_resume_success_rate',
                   'cost_cancel_acknowledgement_ms', 'cost_resume_delay_ms')
USAGE_FIELDS = tuple(prefix + '_' + field for prefix in USAGE_SCOPES
                    for field in ('calls', 'total_tokens', 'cached_prompt_tokens',
                                  'usage_coverage_fraction', 'cached_coverage_fraction'))
URGENT_TARGET_FIELDS = tuple(f'urgent_{task}_{field}' for task in 'BC'
                             for field in ('admission_ms', 'completion_ms', 'deadline_missed'))
PAIRED_FIELDS = ('urgent_admission_trial_mean_ms', 'urgent_completion_trial_mean_ms',
                 'mean_task_completion_ms', 'ordinary_a_completion_ms',
                 'throughput_tasks_per_second', 'deadline_miss_rate',
                 'cost_policy_preemption_count', 'native_cancellation_count',
                 'cost_resume_success_rate', 'workflow_duration_ms', *USAGE_FIELDS, *URGENT_TARGET_FIELDS)
LIMITS = [
    'All latency, throughput and cost comparisons condition on successfully completed strict-proof trials. Failed attempts remain in accounting; survivor bias is possible.',
    'Repeat numbers pair prescribed workloads, not independently randomized or simultaneous executions. Sequential order, shared device load and unflushed model cache can confound comparisons.',
    'Continuation partitions may add service restoration/quiescence and run after temporary filesystem headroom recovers. Matching source and declared model/environment bindings do not imply identical machine or cache state.',
    'A single pair is descriptive only. No P95, confidence interval, significance test or population speedup is inferred.',
    'Competing-urgent targets are correlated within a trial. Paired comparisons use one mean per trial; legacy plot fields retain target-level distributions and identify their sampling unit.',
    'Missing token usage or cached-token counts remain null. Observed partial sums and request coverage are separate from complete totals; no missing cost is filled with zero.',
    'Task-only throughput ends at final Task completion. Workflow duration includes native creation and callbacks through quiescence; batch restart/restoration and between-trial waiting are outside that interval.',
    'Cost-aware versus Dynamic also changes stability guards. The one-request ceiling and unavailable telemetry cannot establish a separate multi-slot resource-control benefit.',
    'Same-Session recovery does not establish inference-engine KV-cache restoration or measured recomputation savings.',
]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


def distribution(values):
    values = [value for value in values if value is not None]
    if any(not number(value) for value in values):
        raise ValueError('Non-finite or nonnumeric metric')
    return bench.distribution(values)


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def logical(cell):
    key = cell.get('strategy'), cell.get('scenario'), cell.get('repeat')
    if key[0] not in bench.STRATEGIES or key[1] not in bench.SCENARIOS or \
            type(key[2]) is not int or not 1 <= key[2] <= 5:
        raise ValueError('Invalid logical benchmark cell')
    return key


def cell_name(key):
    return f'r{key[2]}/{key[1]}/{key[0]}'


def path_name(path):
    return str(path.relative_to(REPO)) if path.is_relative_to(REPO) else str(path)


def manifest_path(path):
    path = path.resolve()
    path = path / 'matrix.json' if path.is_dir() else path
    if path.name != 'matrix.json' or not path.is_file():
        raise ValueError('Each input must be an existing matrix.json or its directory')
    return path


def usage_totals(rows, field):
    costs = [row['metrics']['workflow'][field] for row in rows]
    names = ('request_count', 'finished_requests', 'requests_with_usage',
             'requests_with_cached_token_count', 'observed_tokens_with_available_usage',
             'observed_cached_tokens_with_available_usage')
    result = {name: sum(cost[name] for cost in costs) for name in names}
    result['usage_coverage_fraction'] = ratio(result['requests_with_usage'], result['request_count'])
    result['cached_coverage_fraction'] = ratio(result['requests_with_cached_token_count'], result['request_count'])
    for field_name in ('total_tokens', 'cached_prompt_tokens'):
        values = [cost[field_name] for cost in costs]
        result[field_name] = sum(values) if values and all(value is not None for value in values) else None
        result[field_name + '_complete_trials'] = sum(value is not None for value in values)
    result['trial_count'] = len(costs)
    if not costs:
        result['observed_tokens_with_available_usage'] = None
        result['observed_cached_tokens_with_available_usage'] = None
    return result


def checked_usage(cost):
    counts = ('request_count', 'finished_requests', 'requests_with_usage', 'requests_with_cached_token_count')
    if any(type(cost.get(name)) is not int or cost[name] < 0 for name in counts):
        raise ValueError('Missing or invalid workflow request counts')
    if not 0 <= cost['requests_with_cached_token_count'] <= cost['requests_with_usage'] <= cost['finished_requests'] <= cost['request_count']:
        raise ValueError('Inconsistent workflow usage coverage')
    for field, coverage, observed in (
            ('total_tokens', 'requests_with_usage', 'observed_tokens_with_available_usage'),
            ('cached_prompt_tokens', 'requests_with_cached_token_count', 'observed_cached_tokens_with_available_usage')):
        if not number(cost.get(observed)) or cost[observed] < 0:
            raise ValueError('Missing observed partial token sum')
        if cost[coverage] != cost['request_count'] and cost.get(field) is not None:
            raise ValueError('Incomplete usage must not claim a complete token total')
        if cost.get(field) is not None and cost[field] != cost[observed]:
            raise ValueError('Complete and observed token amounts disagree')


def flatten(result, proof, batch):
    m = result['metrics']
    config = result['configuration']
    expected = config.get('expected_inference', {})
    wire = batch['requested_model']
    if config.get('operator_max_concurrency') != 1 or config.get('resource_metric_mode') != 'unavailable_conservative_fallback':
        raise ValueError('Trial changed the declared resource conditions')
    policy = config.get('policy')
    strategy = bench.STRATEGIES[result['strategy']]
    expected_policy = {'preemption': strategy['preemption']} if result['strategy'] == 'dynamic' else {}
    if config.get('dynamic_enabled') is not strategy['enabled'] or policy != expected_policy:
        raise ValueError('Trial configuration does not match its named strategy')
    if any(expected.get(name) != batch[name] for name in ('runtime_model_selection', 'requested_model', 'temperature', 'max_tokens')) or \
            expected.get('upstream_port_operator_declared') != 8031 or \
            m.get('requested_models') != [wire] or m.get('returned_models') != [wire] or \
            m.get('inference_parameters') != [{'temperature': 0, 'max_tokens': 1024}]:
        raise ValueError('Trial model parameters differ from the batch')
    urgent = m['urgent_tasks']
    if {task['task'] for task in urgent} != set(bench.SCENARIOS[result['scenario']]['events']) or len(urgent) != len(bench.SCENARIOS[result['scenario']]['events']):
        raise ValueError('Urgent target set does not match the prescribed scenario')
    if any(task['deadline_at_ms'] - task['event_requested_at_ms'] != batch['urgent_deadline_ms_after_event_request'] for task in urgent):
        raise ValueError('Urgent deadline was changed across conditions')
    workflow = m['workflow']
    if workflow['duration_ms'] != workflow['ended_at_ms'] - workflow['started_at_ms'] or workflow['duration_ms'] <= 0:
        raise ValueError('Invalid enclosing workflow duration')
    for field in USAGE_SCOPES.values():
        checked_usage(workflow[field])
    for field in ('request_count', 'finished_requests', 'requests_with_usage', 'requests_with_cached_token_count',
                  'observed_tokens_with_available_usage', 'observed_cached_tokens_with_available_usage'):
        if workflow['all_attributed_native_requests'][field] != workflow['task_requests'][field] + workflow['non_task_requests'][field]:
            raise ValueError('Workflow and Task/non-Task accounting do not partition')
    flat = {field: m[field] for field in BASE_FIELDS}
    flat.update(ordinary_a_completion_ms=m['task_completion_ms']['A'],
                urgent_admission_trial_mean_ms=statistics.mean(task['admission_latency_ms'] for task in urgent),
                urgent_completion_trial_mean_ms=statistics.mean(task['completion_latency_ms'] for task in urgent),
                deadline_miss_rate=m['deadline_miss_rate'], workflow_duration_ms=workflow['duration_ms'],
                workflow_unfinished_requests=workflow['unfinished_attributed_requests'],
                workflow_unattributed_requests=workflow['unattributed_native_requests_in_window'])
    for prefix, field in USAGE_SCOPES.items():
        cost = workflow[field]
        flat.update({prefix + '_calls': cost['request_count'], prefix + '_total_tokens': cost['total_tokens'],
                     prefix + '_cached_prompt_tokens': cost['cached_prompt_tokens'],
                     prefix + '_usage_coverage_fraction': ratio(cost['requests_with_usage'], cost['request_count']),
                     prefix + '_cached_coverage_fraction': ratio(cost['requests_with_cached_token_count'], cost['request_count'])})
    for target in 'BC':
        task = next((item for item in urgent if item['task'] == target), None)
        flat.update({f'urgent_{target}_admission_ms': task['admission_latency_ms'] if task else None,
                     f'urgent_{target}_completion_ms': task['completion_latency_ms'] if task else None,
                     f'urgent_{target}_deadline_missed': int(task['deadline_missed']) if task else None})
    recovered, acknowledgement, delay = 0, [], []
    operations = proof['operations']
    for event in proof['cost_aware_preemptions']:
        original = operations[event['operation_id']]
        release = original.get('release', {})
        if release.get('outcome') != 'operation.cancelled':
            continue
        released = bench.timestamp(release['time'])
        # The accepted collector proof establishes release-before-readmission
        # ordering; equal millisecond timestamps retain that valid zero delay.
        later = [op for op in operations.values() if op is not original and op['task'] == original['task'] and
                 op['run_id'] == original['run_id'] and op['created_at_ms'] >= released and
                 op.get('session_ref_sha256') == original.get('session_ref_sha256') and original.get('session_ref_sha256')]
        acknowledgement.append(released - bench.timestamp(event['time']))
        if later:
            recovered += 1
            delay.append(min(op['created_at_ms'] for op in later) - released)
    flat.update(cost_same_session_resume_count=recovered,
                cost_resume_success_rate=ratio(recovered, len(proof['cost_aware_preemptions'])),
                cost_cancel_acknowledgement_ms=statistics.mean(acknowledgement) if acknowledgement else None,
                cost_resume_delay_ms=statistics.mean(delay) if delay else None)
    for field, value in flat.items():
        if value is not None and not number(value):
            raise ValueError('Invalid scalar metric: ' + field)
    return flat


def paired_comparisons(records):
    indexed = {(row['strategy'], row['scenario'], row['repeat']): row for row in records}
    output = {}
    for scenario in bench.SCENARIOS:
        for baseline in ('native', 'dynamic'):
            available = sorted({row['repeat'] for row in records if row['scenario'] == scenario and row['strategy'] in ('proposed', baseline)})
            pairs = [(repeat, indexed.get(('proposed', scenario, repeat)), indexed.get((baseline, scenario, repeat))) for repeat in available]
            matched = [(repeat, proposed, other) for repeat, proposed, other in pairs if proposed and other]
            metrics = {}
            for field in PAIRED_FIELDS:
                observations = []
                for repeat, proposed, other in matched:
                    p, b = proposed['flat'][field], other['flat'][field]
                    if p is None or b is None:
                        continue
                    sign = 1 if field == 'throughput_tasks_per_second' else -1
                    observations.append({'repeat': repeat, 'proposed': p, 'baseline': b,
                                         'difference_proposed_minus_baseline': p - b,
                                         'relative_change_percent': 100 * (p - b) / b if b else None,
                                         'improvement_percent': sign * 100 * (p - b) / b if b and field not in ('cost_resume_success_rate', 'cost_policy_preemption_count', 'native_cancellation_count') and not field.endswith(('coverage_fraction', 'cached_prompt_tokens')) else None})
                metrics[field] = {'n_pairs': len(observations), 'missing_metric_pairs': len(matched) - len(observations),
                                  'difference_proposed_minus_baseline': distribution([row['difference_proposed_minus_baseline'] for row in observations]),
                                  'relative_change_percent': distribution([row['relative_change_percent'] for row in observations]),
                                  'improvement_percent': distribution([row['improvement_percent'] for row in observations]),
                                  'observations': observations, 'confidence_interval': None,
                                  'interpretation': 'single descriptive pair only' if len(observations) == 1 else 'no matched usable pairs' if not observations else 'descriptive paired repetitions; no inferential claim'}
            output[f'{scenario}/proposed-vs-{baseline}'] = {'matched_repeats': [row[0] for row in matched],
                'unmatched_repeats': [repeat for repeat, p, b in pairs if not (p and b)],
                'sampling_unit': 'one accepted trial pair at the same scenario and repeat; urgent targets averaged within trial',
                'metrics': metrics}
    return output


def whole_experiment(attempts, epoch, checkpoint_path=None):
    rows = list(attempts.values())
    complete = [row for row in rows if number(row.get('started_at_ms')) and number(row.get('ended_at_ms'))]
    result = {'scope': 'Recorded observer attempt durations and optional independent cumulative proxy-counter interval; includes failed attempts, not successful-workflow means',
              'attempts_with_recorded_duration': len(complete), 'attempts_missing_duration': len(rows) - len(complete),
              'recorded_attempt_observer_duration_ms': sum(row['ended_at_ms'] - row['started_at_ms'] for row in complete),
              'failed_attempt_observer_duration_ms': sum(row['ended_at_ms'] - row['started_at_ms'] for row in complete if row['status'].startswith('failed')),
              'proxy_calls_in_observed_interval': None, 'total_tokens': None,
              'token_scope': 'No experiment-wide token total reconstructed from successful samples; failed/missing usage is not zero',
              'proxy_counter_status': 'unavailable_without_final_checkpoint'}
    if not checkpoint_path:
        return result
    checkpoint_path = checkpoint_path.resolve()
    fingerprint = digest(checkpoint_path)
    checkpoint = json.loads(checkpoint_path.read_text())
    health = checkpoint.get('health', {})
    result['checkpoint'] = {'path': path_name(checkpoint_path), 'sha256': fingerprint,
                            'at_ms': checkpoint.get('at_ms')}
    if health.get('measurement_epoch') != epoch:
        raise ValueError('Final proxy checkpoint measurement epoch mismatch')
    if not rows or len(complete) != len(rows) or health.get('active_requests') != 0 or \
            not number(checkpoint.get('at_ms')) or checkpoint['at_ms'] < max(row['ended_at_ms'] for row in complete):
        result['proxy_counter_status'] = 'unavailable_incomplete_or_nonidle_boundary'
        return result
    first = min(rows, key=lambda row: row['started_at_ms'])
    start, end = first.get('proxy_requests_started_before'), health.get('requests_started')
    budgets = [row.get('proxy_requests_started_before') for row in sorted(rows, key=lambda row: row['started_at_ms'])]
    if type(start) is not int or type(end) is not int or start < 0 or end < start or \
            any(type(value) is not int or value < 0 for value in budgets) or budgets != sorted(budgets) or end < max(budgets):
        raise ValueError('Invalid recorded proxy counter boundary')
    result.update(proxy_counter_status='observed', proxy_calls_in_observed_interval=end - start,
                  proxy_requests_started_before_first_attempt=start, proxy_requests_started_at_final_checkpoint=end,
                  elapsed_first_attempt_to_checkpoint_ms=checkpoint['at_ms'] - first['started_at_ms'],
                  proxy_count_scope='Every proxy request between the recorded first-attempt budget and final idle checkpoint, including failed work, callbacks and intervening proxy use; not per-Task attribution')
    if digest(checkpoint_path) != fingerprint:
        raise ValueError('Proxy checkpoint changed during aggregation')
    return result


def aggregate(paths, archive_root=None, checkpoint_path=None):
    paths = [manifest_path(Path(path)) for path in paths]
    if not paths or len(set(paths)) != len(paths):
        raise ValueError('Provide distinct matrix manifests')
    manifests = [(path, json.loads(path.read_text()), digest(path)) for path in paths]
    baseline = manifests[0][1]
    if any(not baseline.get(field) for field in CONDITIONS):
        raise ValueError('Missing source/model/epoch/private binding conditions')
    if baseline['batch_configuration'].get('strategies') != bench.STRATEGIES or \
            baseline['batch_configuration'].get('urgent_deadline_ms_after_event_request') != 30000:
        raise ValueError('Unrecognized strategy/deadline conditions')
    if type(baseline['repetitions']) is not int or not 1 <= baseline['repetitions'] <= 5:
        raise ValueError('Invalid planned repetition count')
    expected_keys = {(strategy, scenario, repeat) for repeat in range(1, baseline['repetitions'] + 1)
                     for scenario in bench.SCENARIOS for strategy in bench.STRATEGIES}
    by_id = {}
    for path, manifest, fingerprint in manifests:
        if manifest.get('version') != 1 or not manifest.get('id') or manifest['id'] in by_id:
            raise ValueError('Unknown or duplicate matrix identity')
        by_id[manifest['id']] = (path, manifest, fingerprint)
        if any(canonical(manifest.get(field)) != canonical(baseline[field]) for field in CONDITIONS):
            raise ValueError('Cross-batch source, configuration, identity binding or epoch mismatch')
    planned, attempts, records, labels = set(), {}, [], set()
    provenance, orphan_count = [], 0
    archive_summary = Counter()
    for path, manifest, fingerprint in manifests:
        continuation = manifest.get('continuation_of')
        if continuation:
            origin = by_id.get(continuation.get('matrix_id'))
            if not origin or origin[2] != continuation.get('matrix_sha256') or origin[1] is manifest:
                raise ValueError('Continuation must bind an included original manifest by exact hash')
            ordinal = continuation.get('original_cell_index')
            if type(ordinal) is not int or not 1 <= ordinal <= len(origin[1]['cells']):
                raise ValueError('Invalid continuation cell ordinal')
            source_cell = origin[1]['cells'][ordinal - 1]
            failures = {cell['id'] for cell in origin[1]['cells'] if any(a.get('status') != 'verified' for a in cell.get('attempts', []))}
            if source_cell.get('attempts') or len(manifest['cells']) != 1 or \
                    manifest['cells'][0]['id'] != source_cell['id'] or \
                    continuation.get('original_cell_id') != source_cell['id'] or \
                    set(continuation.get('excluded_failed_cell_ids', [])) != failures:
                raise ValueError('Continuation retries an attempted cell or drops failed-cell provenance')
        accepted, meta = bench.summary_trials(path.parent)
        accepted_by_label = {row['label']: row for row in accepted}
        orphan_count += meta['unaccepted_metric_files']
        cell_keys = set()
        for cell in manifest['cells']:
            key = logical(cell)
            if key in cell_keys or key not in expected_keys or cell.get('id') != cell_name(key):
                raise ValueError('Duplicate or inconsistent planned logical cell')
            cell_keys.add(key)
            planned.add(key)
            for attempt in cell.get('attempts', []):
                label = attempt.get('label', '')
                if key in attempts or label in labels or not re.fullmatch(r'DYNAMIC-BENCH-[A-Za-z0-9-]{1,56}', label):
                    raise ValueError('Duplicate logical attempted cell, unsafe label, or retry of a failed trial')
                if attempt.get('measurement_epoch') != manifest['measurement_epoch']:
                    raise ValueError('Attempt measurement epoch differs from its manifest')
                labels.add(label)
                status = attempt.get('status', 'unknown')
                info = {'cell_id': cell['id'], 'strategy': key[0], 'scenario': key[1], 'repeat': key[2],
                        'status': status, 'label': label, 'matrix_id': manifest['id'],
                        'manifest': path_name(path), 'observer_exit_code': attempt.get('observer_exit_code'),
                        'started_at_ms': attempt.get('started_at_ms'), 'ended_at_ms': attempt.get('ended_at_ms'),
                        'proxy_requests_started_before': attempt.get('proxy_requests_started_before')}
                if number(info['started_at_ms']) and number(info['ended_at_ms']) and info['ended_at_ms'] < info['started_at_ms']:
                    raise ValueError('Attempt observer duration is negative')
                attempts[key] = info
                archive = attempt.get('native_log_archive')
                if archive and archive_root:
                    relative = Path(archive['private_archive'])
                    if relative.is_absolute() or '..' in relative.parts:
                        raise ValueError('Unsafe native archive path')
                    archive_path = archive_root / relative
                    if archive_path.exists():
                        if not archive_path.resolve().is_relative_to(archive_root.resolve()) or digest(archive_path) != archive['sha256']:
                            raise ValueError('Native log archive hash mismatch')
                        archive_summary['verified'] += 1
                    else:
                        archive_summary['not_available'] += 1
                else:
                    archive_summary['not_checked'] += 1
                if status != 'verified':
                    continue
                if set(attempt.get('sha256', {})) != EVIDENCE or label not in accepted_by_label:
                    raise ValueError('Manifest accepted trial lacks complete validated evidence')
                directory = path.parent / label
                result = bench.validate_trial_result(directory, cell, attempt['sha256'])
                proof = json.loads((directory / 'proof.json').read_text())
                if any(row.get('measurement_epoch') != manifest['measurement_epoch'] for row in proof['model_requests']):
                    raise ValueError('Native proof model request belongs to another measurement epoch')
                records.append({**info, 'metrics': result['metrics'], 'flat': flatten(result, proof, manifest['batch_configuration']),
                                'evidence_sha256': attempt['sha256'], 'proof': path_name(directory / 'proof.json')})
        provenance.append({'manifest': path_name(path), 'sha256': fingerprint, 'matrix_id': manifest['id'],
                           'status': manifest['status'], 'continuation_of': continuation,
                           'accepted_trials': len(accepted), 'attempted_trials': meta['attempted_trials'],
                           'unaccepted_metric_files': meta['unaccepted_metric_files']})
    if planned != expected_keys:
        raise ValueError('Inputs do not retain the entire declared planned-cell denominator')
    statuses = Counter(row['status'] for row in attempts.values())
    groups, by_group = {}, {}
    all_fields = (*BASE_FIELDS, *EXTENDED_FIELDS, *USAGE_FIELDS, *URGENT_TARGET_FIELDS)
    for scenario in bench.SCENARIOS:
        for strategy in bench.STRATEGIES:
            group_key = f'{scenario}/{strategy}'
            selected = [row for row in records if row['scenario'] == scenario and row['strategy'] == strategy]
            attempted = [row for row in attempts.values() if row['scenario'] == scenario and row['strategy'] == strategy]
            states = Counter(row['status'] for row in attempted)
            group = {'n': len(selected), **{field: distribution([row['flat'][field] for row in selected]) for field in all_fields}}
            for field, native_field in [('urgent_admission_ms', 'admission_latency_ms'), ('urgent_completion_ms', 'completion_latency_ms')]:
                group[field] = distribution([task[native_field] for row in selected for task in row['metrics']['urgent_tasks']])
            group['urgent_sampling_unit'] = 'target-level only for legacy plot fields; trial-mean fields and paired comparisons use trials'
            group['urgent_by_task'] = {}
            for target in 'BC':
                observed = [task for row in selected for task in row['metrics']['urgent_tasks'] if task['task'] == target]
                missed = sum(task['deadline_missed'] for task in observed)
                group['urgent_by_task'][target] = {'n': len(observed),
                    'admission_ms': distribution([task['admission_latency_ms'] for task in observed]),
                    'completion_ms': distribution([task['completion_latency_ms'] for task in observed]),
                    'deadline_lateness_ms': distribution([task['deadline_lateness_ms'] for task in observed]),
                    'deadline_tasks': len(observed), 'deadline_misses': missed,
                    'deadline_miss_rate': ratio(missed, len(observed))}
            group['deadline_tasks'] = sum(row['metrics']['deadline_tasks'] for row in selected)
            group['deadline_misses'] = sum(row['metrics']['deadline_misses'] for row in selected)
            group['deadline_miss_rate'] = ratio(group['deadline_misses'], group['deadline_tasks'])
            group['usage_coverage'] = {prefix: usage_totals(selected, field) for prefix, field in USAGE_SCOPES.items()}
            group['workflow_non_task_tokens'] = group['workflow_non_task_total_tokens']
            cancelled = sum(row['flat']['native_cancellation_count'] for row in selected)
            resumed = sum(row['flat']['same_session_resume_count'] for row in selected)
            cost_requested = sum(row['flat']['cost_policy_preemption_count'] for row in selected)
            cost_resumed = sum(row['flat']['cost_same_session_resume_count'] for row in selected)
            group['recovery_totals'] = {'all_native_cancellations': cancelled, 'same_session_resumptions': resumed,
                                        'all_cancellation_resume_fraction': ratio(resumed, cancelled),
                                        'cost_policy_requests': cost_requested, 'cost_same_run_session_resumptions': cost_resumed,
                                        'cost_request_resume_fraction': ratio(cost_resumed, cost_requested)}
            groups[group_key] = group
            by_group[group_key] = {'planned_cells': baseline['repetitions'], 'accepted': len(selected),
                                   'attempted': len(attempted), 'failed': sum(n for s, n in states.items() if s.startswith('failed')),
                                   'interrupted': states['observer_interrupted'],
                                   'incomplete': sum(n for s, n in states.items() if s != 'verified' and not s.startswith('failed') and s != 'observer_interrupted'),
                                   'unattempted': baseline['repetitions'] - len(attempted), 'attempt_status_counts': dict(states)}
    for path, _, fingerprint in manifests:
        if digest(path) != fingerprint:
            raise ValueError('Input manifest changed during aggregation; rerun from stable checkpoints')
    return {'status': 'measured' if records else 'not_measured', 'verified_trials': len(records),
            'attempted_trials': len(attempts), 'planned_trials': len(expected_keys),
            'failed_trials': sum(n for s, n in statuses.items() if s.startswith('failed')),
            'interrupted_trials': statuses['observer_interrupted'],
            'incomplete_trials': sum(n for s, n in statuses.items() if s != 'verified' and not s.startswith('failed') and s != 'observer_interrupted'),
            'unattempted_trials': len(expected_keys) - len(attempts),
            'attempt_status_counts': dict(statuses), 'unaccepted_metric_files': orphan_count,
            'acceptance_source': 'Included matrix manifests only, with strict native proof, exact cell/configuration and all three retained evidence hashes',
            'input_manifests': provenance, 'conditions': {field: baseline[field] for field in CONDITIONS},
            'native_archive_checks': dict(archive_summary), 'accounting_by_group': by_group,
            'attempts': list(attempts.values()), 'unattempted_cells': sorted(cell_name(key) for key in expected_keys - attempts.keys()),
            'groups': groups, 'paired_comparisons': paired_comparisons(records),
            'whole_experiment': whole_experiment(attempts, baseline['measurement_epoch'], checkpoint_path),
            'accepted_trials': [{key: value for key, value in row.items() if key != 'metrics'} for row in records],
            'urgent_latency_origin': 'HTTP priority-event request start; database commit time is not observed',
            'p95': None, 'p95_reason': 'Small samples and correlated targets; no inferential tail estimate',
            'limitations': LIMITS, 'validator_sha256': digest(VALIDATOR), 'aggregator_sha256': digest(Path(__file__)),
            'generated_at_utc': dt.datetime.now(dt.timezone.utc).isoformat()}


def fmt(value, scale=1):
    return 'unavailable' if value is None else f'{value * scale:.3f}'


def markdown(summary):
    lines = ['# Cross-batch real scheduling measurements', '',
        f"Accepted **{summary['verified_trials']}** of **{summary['attempted_trials']}** attempted trials; "
        f"{summary['failed_trials']} failed, {summary['interrupted_trials']} interrupted, "
        f"{summary['incomplete_trials']} incomplete and {summary['unattempted_trials']} unattempted out of {summary['planned_trials']} planned cells.", '',
        'All results below condition on strict-proof success. Failed trials are not assigned synthetic latency or zero cost. This creates possible survivor bias; consult the attempt table as well as successful samples.', '',
        '## Successful execution metrics', '',
        '| Scenario / strategy | Accepted / attempted / planned | Urgent admission mean (s) | Urgent completion mean (s) | Mean Task (s) | Ordinary A (s) | Tasks/min | Deadline misses / targets |',
        '| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |']
    for key, group in summary['groups'].items():
        a = summary['accounting_by_group'][key]
        lines.append(f"| {key} | {a['accepted']}/{a['attempted']}/{a['planned_cells']} | " + ' | '.join(
            fmt(group[field]['mean'], scale) for field, scale in [
                ('urgent_admission_trial_mean_ms', .001), ('urgent_completion_trial_mean_ms', .001),
                ('mean_task_completion_ms', .001), ('ordinary_a_completion_ms', .001), ('throughput_tasks_per_second', 60)]) +
            f" | {group['deadline_misses']}/{group['deadline_tasks']} |")
    lines.extend(['', 'Urgent values in this table average targets within each trial before averaging trials. JSON/CSV retain medians, sample SD and range. An absent SD at n=1 is unknown variability, not zero uncertainty.', '',
        '## Individual urgent targets', '',
        'B and C remain separate so a pooled improvement cannot hide degradation of one target. A target absent from the prescribed scenario has no observations.', '',
        '| Scenario / strategy | Target | n | Admission mean (s) | Completion mean (s) | Deadline misses / targets |',
        '| --- | --- | ---: | ---: | ---: | ---: |'])
    for key, group in summary['groups'].items():
        for target, value in group['urgent_by_task'].items():
            if target not in bench.SCENARIOS[key.split('/')[0]]['events']:
                continue
            lines.append(f"| {key} | {target} | {value['n']} | {fmt(value['admission_ms']['mean'], .001)} | {fmt(value['completion_ms']['mean'], .001)} | {value['deadline_misses']}/{value['deadline_tasks']} |")
    lines.extend(['',
        '## Paired Proposed comparisons', '',
        'Pairs share scenario and prescribed repetition number. Differences are Proposed minus baseline; a negative latency difference or positive throughput difference favors Proposed. n=1 is descriptive only.', '',
        '| Scenario / comparison | Metric | Usable pairs | Mean difference | Mean relative change (%) |', '| --- | --- | ---: | ---: | ---: |'])
    for key, comparison in summary['paired_comparisons'].items():
        for field in ('urgent_admission_trial_mean_ms', 'urgent_completion_trial_mean_ms', 'ordinary_a_completion_ms', 'throughput_tasks_per_second', 'workflow_duration_ms', 'workflow_total_tokens'):
            metric = comparison['metrics'][field]
            lines.append(f"| {key} | {field} | {metric['n_pairs']} | {fmt(metric['difference_proposed_minus_baseline']['mean'])} | {fmt(metric['relative_change_percent']['mean'])} |")
    lines.extend(['', '## Workflow cost and coverage', '',
        'Workflow duration includes fresh Meta creation, Task execution and callback quiescence. Task-only totals and non-Task Meta/callback totals are separate. Complete totals are unavailable whenever any covered request lacks usage.', '',
        '| Scenario / strategy | Mean workflow (s) | Scope | Calls | Usage reports / calls | Cache reports / calls | Complete total tokens | Observed partial tokens | Complete cached tokens |',
        '| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |'])
    for key, group in summary['groups'].items():
        for scope, cost in group['usage_coverage'].items():
            lines.append(f"| {key} | {fmt(group['workflow_duration_ms']['mean'], .001)} | {scope} | {cost['request_count']} | {cost['requests_with_usage']}/{cost['request_count']} | {cost['requests_with_cached_token_count']}/{cost['request_count']} | {fmt(cost['total_tokens'])} | {fmt(cost['observed_tokens_with_available_usage'])} | {fmt(cost['cached_prompt_tokens'])} |")
    lines.extend(['', '## Preemption and recovery', '',
        '| Scenario / strategy | Cost-policy requests | Same-Run/Session recovery after cost requests | All native cancellations | Same-Session recovery after all cancellations |',
        '| --- | ---: | ---: | ---: | ---: |'])
    for key, group in summary['groups'].items():
        r = group['recovery_totals']
        lines.append(f"| {key} | {r['cost_policy_requests']} | {r['cost_same_run_session_resumptions']} | {r['all_native_cancellations']} | {r['same_session_resumptions']} |")
    whole = summary['whole_experiment']
    lines.extend(['', '## Entire experiment accounting', '',
        f"Recorded observer durations cover {whole['attempts_with_recorded_duration']} attempts and sum to {fmt(whole['recorded_attempt_observer_duration_ms'], .001)} seconds, including {fmt(whole['failed_attempt_observer_duration_ms'], .001)} seconds from failed attempts. {whole['attempts_missing_duration']} attempts lack a final duration. These are observer intervals, not estimated Task or model runtime.", '',
        f"Independent proxy calls across the entire observed interval: {fmt(whole['proxy_calls_in_observed_interval'])} ({whole['proxy_counter_status']}). When available, this count includes failed work, callbacks and any intervening proxy requests. It is not per-Task attribution. Experiment-wide tokens remain unavailable; missing and failed costs have not been replaced with zero.", '',
        'Successful-workflow means above are conditional; failed attempts do not disappear from this accounting and are not mixed into those means as artificial zeros.', '',
        '## Nonaccepted attempts', '', '| Logical cell | Status | Label | Manifest |', '| --- | --- | --- | --- |'])
    failures = [row for row in summary['attempts'] if row['status'] != 'verified']
    for row in failures:
        lines.append(f"| {row['cell_id']} | {row['status']} | {row['label']} | {row['manifest']} |")
    if not failures:
        lines.append('| none | none | none | none |')
    lines.extend(['', f"Unattempted cells ({summary['unattempted_trials']}): " + (', '.join(summary['unattempted_cells']) or 'none') + '.', '',
        f"Unaccepted metric files ignored: {summary['unaccepted_metric_files']}. These never enter successful samples.", '',
        '## Provenance and interpretation limits', '',
        'Input manifests are bound by exact byte hashes. Source fingerprint, private identity/environment binding, model configuration and measurement epoch agree across batches. Accepted child evidence has all three manifest hashes and a passed native proof. Raw archive verification availability is recorded separately.', '',
        '| Matrix | Status | SHA-256 | Manifest |', '| --- | --- | --- | --- |'])
    for row in summary['input_manifests']:
        lines.append(f"| {row['matrix_id']} | {row['status']} | `{row['sha256']}` | {row['manifest']} |")
    lines.extend(['', *('- ' + limit for limit in summary['limitations']), '',
        'This is a generated measurement report, not full product acceptance. Earlier successful core execution, failed document/chat demonstrations and source verification remain separate evidence.', ''])
    return '\n'.join(lines)


def write_csv(path, rows, fields):
    with path.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def write_outputs(output, summary):
    allowed = (REPO / '.linger-runtime/phase2', REPO / 'docs/dynamic-scheduling/results')
    resolved = output.resolve()
    inputs = [(REPO / row['manifest']).resolve().parent for row in summary['input_manifests']]
    if not any(resolved.is_relative_to(root.resolve()) for root in allowed) or output.exists() or output.is_symlink() or \
            any(resolved.is_relative_to(root) or root.is_relative_to(resolved) for root in inputs):
        raise ValueError('Use a new allowed output directory outside every primary/input matrix; existing output is never overwritten')
    output.mkdir(parents=True, mode=0o700)
    (output / 'summary.json').write_text(json.dumps(summary, indent=2, allow_nan=False) + '\n')
    (output / 'report.md').write_text(markdown(summary))
    rows = []
    for group, value in summary['groups'].items():
        for metric, result in value.items():
            if isinstance(result, dict) and {'n', 'mean', 'median', 'stdev', 'min', 'max'} <= result.keys():
                rows.append({'group': group, 'metric': metric, **result})
        for task, item in value['urgent_by_task'].items():
            for field in ('admission_ms', 'completion_ms', 'deadline_lateness_ms'):
                rows.append({'group': group, 'metric': f'urgent_by_task.{task}.{field}', **item[field]})
    write_csv(output / 'summary.csv', rows, ['group', 'metric', 'n', 'mean', 'median', 'stdev', 'min', 'max'])
    rows = [{'label': row['label'], 'strategy': row['strategy'], 'scenario': row['scenario'], 'repeat': row['repeat'], **row['flat']} for row in summary['accepted_trials']]
    fields = ['label', 'strategy', 'scenario', 'repeat', *dict.fromkeys(key for row in rows for key in row if key not in ('label', 'strategy', 'scenario', 'repeat'))]
    write_csv(output / 'trials.csv', rows, fields)
    rows = []
    for comparison, item in summary['paired_comparisons'].items():
        for metric, value in item['metrics'].items():
            rows.extend({'comparison': comparison, 'metric': metric, **row} for row in value['observations'])
    write_csv(output / 'paired.csv', rows, ['comparison', 'metric', 'repeat', 'proposed', 'baseline', 'difference_proposed_minus_baseline', 'relative_change_percent', 'improvement_percent'])
    write_csv(output / 'attempts.csv', summary['attempts'], ['cell_id', 'strategy', 'scenario', 'repeat', 'status', 'label', 'matrix_id', 'manifest', 'observer_exit_code', 'started_at_ms', 'ended_at_ms', 'proxy_requests_started_before'])
    for path in output.iterdir():
        path.chmod(0o600)


def self_test(original):
    """Fixture copies are explicitly synthetic and never enter reported outputs."""
    original = manifest_path(original)
    with tempfile.TemporaryDirectory(prefix='aggregate-fixtures-', dir=REPO / '.linger-runtime/phase2') as temporary:
        root = Path(temporary)
        def copied(name):
            destination = root / name
            shutil.copytree(original.parent, destination)
            return destination / 'matrix.json'
        def save(path, value):
            path.write_text(json.dumps(value))
        class Checks(unittest.TestCase):
            def test_current_real_acceptance_and_missing_usage(self):
                result = aggregate([original])
                self.assertEqual((result['verified_trials'], result['attempted_trials'], result['failed_trials'], result['unattempted_trials']), (4, 5, 1, 40))
                group = result['groups']['queued-urgent/proposed']
                self.assertIsNone(group['usage_coverage']['workflow']['total_tokens'])
                self.assertLess(group['usage_coverage']['workflow']['usage_coverage_fraction'], 1)
                paired = result['paired_comparisons']['queued-urgent/proposed-vs-native']['metrics']['urgent_admission_trial_mean_ms']
                self.assertEqual(paired['n_pairs'], 1)
                self.assertIsNone(paired['difference_proposed_minus_baseline']['stdev'])
                self.assertIsNone(paired['confidence_interval'])
            def test_orphan_metrics_do_not_enter_samples(self):
                path = copied('orphan')
                source = next(path.parent.glob('*/metrics.json'))
                orphan = path.parent / 'orphan'; orphan.mkdir(); shutil.copy2(source, orphan / 'metrics.json')
                result = aggregate([path])
                self.assertEqual(result['verified_trials'], 4)
                self.assertEqual(result['unaccepted_metric_files'], 1)
            def test_rejected_child_metrics_excluded(self):
                path = copied('rejected'); m = json.loads(path.read_text()); m['cells'][0]['attempts'][0]['status'] = 'failed_source_changed'; save(path, m)
                result = aggregate([path]); self.assertEqual((result['verified_trials'], result['failed_trials'], result['unaccepted_metric_files']), (3, 2, 1))
            def test_hash_tamper_rejected(self):
                path = copied('tamper'); m = json.loads(path.read_text()); p = path.parent / m['cells'][0]['attempts'][0]['label'] / 'metrics.json'; p.write_text(p.read_text() + '\n')
                with self.assertRaisesRegex(ValueError, 'hash'): aggregate([path])
            def test_duplicate_attempted_logical_cell_rejected(self):
                path = copied('duplicate'); m = json.loads(path.read_text()); m['id'] += '-OTHER'; m['cells'] = [m['cells'][4]]; save(path, m)
                with self.assertRaisesRegex(ValueError, 'Duplicate logical'): aggregate([original, path])
            def test_epoch_source_configuration_mismatch_rejected(self):
                for field in ('measurement_epoch', 'source_fingerprint', 'batch_configuration', 'private_configuration_binding_sha256'):
                    path = copied('mismatch-' + field); m = json.loads(path.read_text()); m['id'] += '-OTHER'; m[field] = 'mismatch'; save(path, m)
                    with self.assertRaisesRegex(ValueError, 'mismatch'): aggregate([original, path])
            def test_valid_unattempted_continuation_keeps_denominator(self):
                path = copied('continuation'); m = json.loads(path.read_text()); origin_id = m['id']; m['id'] += '-OTHER'; cell = m['cells'][5]; m['cells'] = [cell]
                m['continuation_of'] = {'matrix_id': origin_id, 'matrix_sha256': digest(original), 'original_cell_index': 6,
                    'original_cell_id': cell['id'], 'excluded_failed_cell_ids': ['r1/mixed-length/dynamic']}
                save(path, m); result = aggregate([original, path]); self.assertEqual((result['planned_trials'], result['unattempted_trials']), (45, 40))
                m['continuation_of']['matrix_sha256'] = '0' * 64; save(path, m)
                with self.assertRaisesRegex(ValueError, 'exact hash'): aggregate([original, path])
            def test_missing_declared_plan_rejected(self):
                path = copied('denominator'); m = json.loads(path.read_text()); m['cells'] = m['cells'][:5]; save(path, m)
                with self.assertRaisesRegex(ValueError, 'denominator'): aggregate([path])
            def test_incomplete_usage_cannot_claim_zero(self):
                cost = {'request_count': 1, 'finished_requests': 1, 'requests_with_usage': 0, 'requests_with_cached_token_count': 0,
                        'total_tokens': 0, 'cached_prompt_tokens': None, 'observed_tokens_with_available_usage': 0,
                        'observed_cached_tokens_with_available_usage': 0}
                with self.assertRaisesRegex(ValueError, 'Incomplete usage'): checked_usage(cost)
            def test_incomplete_attempt_separate_from_failure(self):
                path = copied('incomplete'); m = json.loads(path.read_text()); m['cells'][4]['attempts'][0]['status'] = 'running'; save(path, m)
                result = aggregate([path]); self.assertEqual((result['failed_trials'], result['incomplete_trials'], result['unattempted_trials']), (0, 1, 40))
            def test_urgent_target_identity_and_failed_duration_retained(self):
                result = aggregate([original]); group = result['groups']['queued-urgent/proposed']
                self.assertEqual(group['urgent_by_task']['B']['n'], 0)
                self.assertEqual(group['urgent_by_task']['C']['n'], 1)
                self.assertGreater(result['whole_experiment']['failed_attempt_observer_duration_ms'], 0)
                self.assertIsNone(result['whole_experiment']['proxy_calls_in_observed_interval'])
            def test_entire_experiment_counter_includes_failure_and_requires_idle(self):
                m = json.loads(original.read_text()); attempts = [a for c in m['cells'] for a in c['attempts']]
                end = max(a['ended_at_ms'] for a in attempts)
                checkpoint = root / 'checkpoint.json'
                save(checkpoint, {'at_ms': end + 1000, 'health': {'measurement_epoch': m['measurement_epoch'], 'requests_started': 300, 'active_requests': 0}})
                result = aggregate([original], checkpoint_path=checkpoint)
                self.assertEqual(result['whole_experiment']['proxy_calls_in_observed_interval'], 300 - attempts[0]['proxy_requests_started_before'])
                save(checkpoint, {'at_ms': end + 1000, 'health': {'measurement_epoch': m['measurement_epoch'], 'requests_started': 300, 'active_requests': 1}})
                result = aggregate([original], checkpoint_path=checkpoint)
                self.assertIsNone(result['whole_experiment']['proxy_calls_in_observed_interval'])
            def test_paired_trials_do_not_pool_correlated_targets_or_fill_missing_cost(self):
                records = []
                for strategy, repeat, b, c in [('native', 1, 60, 60), ('proposed', 1, 80, 20), ('native', 2, 80, 80)]:
                    flat = {field: None for field in PAIRED_FIELDS}
                    flat.update(urgent_admission_trial_mean_ms=(b + c) / 2, urgent_B_admission_ms=b, urgent_C_admission_ms=c)
                    records.append({'strategy': strategy, 'scenario': 'competing-urgent', 'repeat': repeat, 'flat': flat})
                pair = paired_comparisons(records)['competing-urgent/proposed-vs-native']
                self.assertEqual(pair['matched_repeats'], [1]); self.assertEqual(pair['unmatched_repeats'], [2])
                self.assertEqual(pair['metrics']['urgent_admission_trial_mean_ms']['n_pairs'], 1)
                self.assertEqual(pair['metrics']['urgent_admission_trial_mean_ms']['difference_proposed_minus_baseline']['mean'], -10)
                self.assertEqual(pair['metrics']['urgent_B_admission_ms']['difference_proposed_minus_baseline']['mean'], 20)
                self.assertEqual(pair['metrics']['workflow_total_tokens']['n_pairs'], 0)
                self.assertEqual(pair['metrics']['workflow_total_tokens']['missing_metric_pairs'], 1)
            def test_cached_token_difference_is_not_automatically_improvement(self):
                records = []
                for strategy, amount in [('native', 100), ('proposed', 50)]:
                    flat = {field: None for field in PAIRED_FIELDS}
                    flat['workflow_cached_prompt_tokens'] = amount
                    records.append({'strategy': strategy, 'scenario': 'queued-urgent', 'repeat': 1, 'flat': flat})
                metric = paired_comparisons(records)['queued-urgent/proposed-vs-native']['metrics']['workflow_cached_prompt_tokens']
                self.assertEqual(metric['relative_change_percent']['mean'], -50)
                self.assertIsNone(metric['improvement_percent']['mean'])
            def test_same_millisecond_cost_resume_is_observed_zero_delay(self):
                matrix = json.loads(original.read_text())
                cell = next(cell for cell in matrix['cells'] if cell['strategy'] == 'proposed' and cell['scenario'] == 'queued-urgent' and cell['attempts'])
                directory = original.parent / cell['attempts'][0]['label']
                result = json.loads((directory / 'metrics.json').read_text())
                proof = json.loads((directory / 'proof.json').read_text())
                before = proof['operations'][proof['cost_aware_preemptions'][0]['operation_id']]
                released = bench.timestamp(before['release']['time'])
                resumes = [op for op in proof['operations'].values() if op is not before and op['task'] == before['task'] and
                           op['run_id'] == before['run_id'] and op['session_ref_sha256'] == before['session_ref_sha256'] and op['created_at_ms'] > released]
                min(resumes, key=lambda op: op['created_at_ms'])['created_at_ms'] = released
                measured = flatten(result, proof, matrix['batch_configuration'])
                self.assertEqual(measured['cost_same_session_resume_count'], 1)
                self.assertEqual(measured['cost_resume_delay_ms'], 0)
            def test_outputs_cannot_overwrite_existing_or_pollute_primary_inputs(self):
                summary = aggregate([original])
                with self.assertRaisesRegex(ValueError, 'never overwritten'):
                    write_outputs(root, summary)
                destination = original.parent / 'synthetic-aggregate-do-not-create'
                with self.assertRaisesRegex(ValueError, 'primary/input'):
                    write_outputs(destination, summary)
                self.assertFalse(destination.exists())
        result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Checks))
        if not result.wasSuccessful():
            raise SystemExit(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--matrices', nargs='+', type=Path, required=True)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--archive-root', type=Path, help='Owned stack root containing benchmark-log-archives; checks available archives without extracting them')
    parser.add_argument('--proxy-checkpoint', type=Path, help='Recorded final idle {at_ms, health:{measurement_epoch,requests_started,active_requests}} for independent whole-experiment proxy accounting')
    parser.add_argument('--self-test', action='store_true', help='Run isolated synthetic mutations of the original four-accepted checkpoint; no output is accepted as live evidence')
    args = parser.parse_args()
    if args.self_test:
        if len(args.matrices) != 1:
            parser.error('self-test requires only the original four-accepted matrix')
        self_test(args.matrices[0])
        return
    if args.output is None:
        parser.error('Provide a new --output directory under docs/dynamic-scheduling/results or .linger-runtime/phase2')
    summary = aggregate(args.matrices, args.archive_root, args.proxy_checkpoint)
    write_outputs(args.output, summary)
    print(json.dumps({'status': summary['status'], 'accepted': summary['verified_trials'],
                      'attempted': summary['attempted_trials'], 'failed': summary['failed_trials'],
                      'unattempted': summary['unattempted_trials'], 'output': str(args.output)}))


if __name__ == '__main__':
    main()
