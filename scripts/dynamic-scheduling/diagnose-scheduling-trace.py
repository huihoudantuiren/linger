#!/usr/bin/env python3
"""Read an already qualified, serial pilot. Never contact a service or model.

Exports relative times, counters and hashes, not operational identities or
payloads. Queue wait is reported both as a sum and a union: neither is a claim
of removable wall time. An observed Operation span is not GPU busy time.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path


def require(condition, message):
    if not condition:
        raise ValueError(message)


def timestamp(value):
    delta = datetime.fromisoformat(value.replace('Z', '+00:00')) - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return delta.days * 86400000 + delta.seconds * 1000 + delta.microseconds // 1000


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def log_rows(root, start, end):
    """Deduplicate rotations; keep only bounded queue/lifecycle metadata."""
    rows, seen, sources = [], set(), []
    for path in sorted(root.rglob('*.ndjson')):
        hasher = hashlib.sha256()
        with path.open('rb') as stream:
            for line in stream:
                hasher.update(line)
                row = json.loads(line)
                if row.get('event') not in ('model_queue.acquired', 'model_queue.finished',
                                             'runner.operation.created', 'runner.operation.runtime_boundary'):
                    continue
                at = timestamp(row['time'])
                if not start <= at <= end:
                    continue
                key = json.dumps(row, sort_keys=True)
                if key not in seen:
                    seen.add(key)
                    rows.append({**row, '_ms': at})
        sources.append({'sha256': hasher.hexdigest(), 'bytes': path.stat().st_size})
    return sorted(rows, key=lambda row: row['_ms']), sources


def operations(rows, roles, start, end):
    result, used = [], set()
    for row in rows:
        if row['event'] != 'runner.operation.created':
            continue
        context = json.loads(row['executionContextKey'])
        require(isinstance(context, list), 'Expected a structured execution context')
        matches = [roles[part] for part in context if isinstance(part, str) and part in roles]
        if not matches:
            continue
        require(len(matches) == 1, 'Ambiguous context ownership')
        key = row['executionRunRef']
        acquired = [r for r in rows if r['event'] == 'model_queue.acquired' and r.get('key') == key
                    and r['_ms'] <= row['_ms']]
        finished = [r for r in rows if r['event'] == 'model_queue.finished' and r.get('key') == key
                    and r['_ms'] >= row['_ms']]
        require(acquired and finished, 'Operation lacks a bounded acquisition/release pair')
        acquire, finish = acquired[-1], finished[0]
        pair = (key, acquire['_ms'])
        require(pair not in used, 'One lease was attributed to multiple Operations')
        used.add(pair)
        ready = acquire['_ms'] - acquire['queued_ms']
        require(start <= ready <= acquire['_ms'] <= row['_ms'] <= finish['_ms'] <= end,
                'Operation causality or window mismatch')
        require(abs(finish['run_ms'] - (finish['_ms'] - acquire['_ms'])) <= 2,
                'Lease duration disagrees with log timestamps')
        require(acquire['queued_ms'] == finish['queued_ms'], 'Queue wait changed across lease')
        result.append({'id': row['operationId'], 'role': matches[0], 'ready': ready,
                       'start': acquire['_ms'], 'created': row['_ms'], 'end': finish['_ms'],
                       'queued_ms': acquire['queued_ms'], 'outcome': finish['outcome'],
                       'endpoint': (acquire['computer_id'], acquire['runtime_type'])})
    require(result, 'No exact-context Operations found')
    endpoints = {row['endpoint'] for row in result}
    require(len(endpoints) == 1, 'This diagnostic only supports one endpoint')
    acquisitions = [row for row in rows if row['event'] == 'model_queue.acquired' and
                    (row['computer_id'], row['runtime_type']) in endpoints]
    require(len(acquisitions) == len(result), 'Unattributed endpoint acquisitions in the window')
    for left, right in zip(result, result[1:]):
        require(left['end'] <= right['start'], 'This diagnostic requires serial Operation spans')
    return result


def tool_spans(rows, ops):
    """A missing return is censored at release, never treated as success."""
    by_id = {op['id']: op for op in ops}
    pending, result = {}, []
    for row in rows:
        if row['event'] != 'runner.operation.runtime_boundary' or row.get('operationId') not in by_id:
            continue
        if row.get('boundary') not in ('tool.called', 'tool.returned'):
            continue
        op = by_id[row['operationId']]
        require(op['created'] <= row['_ms'] <= op['end'], 'Tool boundary outside Operation')
        key = (row['operationId'], row['callId'])
        if row['boundary'] == 'tool.called':
            require(key not in pending, 'Duplicate tool call')
            pending[key] = row['_ms']
        else:
            require(key in pending, 'Tool returned without a matched call')
            result.append({'start': pending.pop(key), 'end': row['_ms'], 'role': op['role'],
                           'status': 'error' if row['isError'] else 'returned'})
    for (operation, _), at in pending.items():
        op = by_id[operation]
        result.append({'start': at, 'end': op['end'], 'role': op['role'], 'status': 'unreturned'})
    return result


def partition(start, end, requests, tools, ops):
    """Disjoint wall-time bins, with proxy intervals taking precedence."""
    waits = [{'start': op['ready'], 'end': op['start']} for op in ops]
    groups = (requests, tools, ops, waits)
    cuts = sorted({start, end} | {t for group in groups for item in group for t in
                                (max(start, item['start']), min(end, item['end']))})
    totals, waiting = Counter(), Counter()
    last_operation = max(op['end'] for op in ops)
    for left, right in zip(cuts, cuts[1:]):
        if right <= left:
            continue
        active = [[item for item in group if item['start'] <= left < item['end']] for group in groups]
        model, tool, operation, wait = active
        if model:
            require(len(model) == 1, 'This diagnostic requires serial proxy requests')
            category = 'proxy_task' if model[0]['role'] != 'Meta' else 'proxy_meta'
        elif tool:
            if any(item['status'] == 'unreturned' for item in tool):
                category = 'tool_unreturned'
            else:
                kinds = {'meta' if item['role'] == 'Meta' else 'task' for item in tool}
                category = 'tool_' + ('mixed' if len(kinds) > 1 else next(iter(kinds)))
        elif operation:
            category = 'operation_without_proxy_or_tool'
        elif wait:
            category = 'queue_without_observed_operation'
        elif left >= last_operation:
            category = 'post_operation_tail'
        else:
            category = 'other'
        totals[category] += right - left
        if wait:
            waiting[category] += right - left
    require(sum(totals.values()) == end - start, 'Time partition does not conserve wall time')
    return dict(totals), dict(waiting)


def diagnose(trial_dir, audit_path, requests_path, logs):
    proof_path, metrics_path = trial_dir / 'proof.json', trial_dir / 'metrics.json'
    proof = json.loads(proof_path.read_text())
    metrics = json.loads(metrics_path.read_text())
    audit = json.loads(audit_path.read_text())
    require(proof['status'] == audit['status'] == 'passed' and metrics['status'] == 'verified',
            'Input qualification failed')
    require(proof['label'] == metrics['label'] == audit['label'], 'Trial label mismatch')
    require(digest(proof_path) == audit['native_workload_proof_sha256'], 'Audit does not bind this proof')
    for name in ('proof.json', 'trial.ndjson'):
        require(metrics['evidence_sha256'][name] == digest(trial_dir / name), 'Metrics evidence hash mismatch')
    m = metrics['metrics']
    workflow = m['workflow']
    start, end = workflow['started_at_ms'], workflow['ended_at_ms']
    require(end - start == workflow['duration_ms'] and end > start, 'Invalid workflow interval')
    roles = {value['id']: suffix for suffix, value in proof['tasks'].items()}
    require(set(roles.values()) == set('ABC'), 'Expected the qualified three-Task pilot')
    roles[audit['room_id']] = 'Meta'
    rows, sources = log_rows(logs, start, end)
    ops = operations(rows, roles, start, end)
    require(set(proof['operations']) == {op['id'] for op in ops if op['role'] != 'Meta'},
            'Task Operations differ from the qualified proof')
    tools = tool_spans(rows, ops)
    identity = lambda row: (row.get('measurement_epoch'), row['number'], row['started_at_ms'])
    task_requests = {identity(row): row['task'] for row in proof['model_requests']}
    finished, begun = {}, set()
    with requests_path.open() as stream:
        for line in stream:
            row = json.loads(line)
            if row.get('event') not in ('started', 'finished') or row.get('caller_class') != 'native_runtime':
                continue
            if not start <= row['received_at_ms'] <= end:
                continue
            require(any(value == proof['label'] or value.startswith(proof['label'] + '-')
                        for value in row.get('labels', [])), 'Unattributed native request in workflow window')
            if row['event'] == 'started':
                begun.add(identity(row))
            else:
                require(row['started_at_ms'] <= row['ended_at_ms'] <= end, 'Unbounded request')
                key = identity(row)
                require(key not in finished or finished[key] == row, 'Conflicting request record')
                finished[key] = row
    require(begun == finished.keys() and task_requests.keys() <= finished.keys(), 'Incomplete request coverage')
    require(len(finished) == workflow['all_attributed_native_requests']['request_count'] and
            len(task_requests) == workflow['task_requests']['request_count'], 'Request counts disagree with metrics')
    requests = [{'start': row['started_at_ms'], 'end': row['ended_at_ms'], 'outcome': row['outcome'],
                 'role': task_requests.get(key, 'Meta')} for key, row in finished.items()]
    cancelled_proxy_tails = []
    for request in requests:
        matches = [op for op in ops if op['role'] == request['role'] and op['start'] <= request['start'] < op['end']]
        require(len(matches) == 1, 'Proxy request start lacks unique Operation coverage')
        op = matches[0]
        if request['end'] > op['end']:
            require(request['outcome'] == 'client_disconnected' and op['outcome'] == 'operation.cancelled',
                    'A non-cancelled proxy request outlived its Operation')
            cancelled_proxy_tails.append({'role': request['role'], 'duration_ms': request['end'] - op['end']})
    totals, waiting = partition(start, end, requests, tools, ops)
    role_summary = {}
    for role in ['A', 'B', 'C', 'Meta']:
        selected = [op for op in ops if op['role'] == role]
        role_summary[role] = {'operations': len(selected), 'first_queue_ms': selected[0]['queued_ms'],
                              'later_queue_ms': sum(op['queued_ms'] for op in selected[1:]),
                              'operation_span_ms': sum(op['end'] - op['start'] for op in selected)}
    return {
        'kind': 'offline_serial_pilot_time_partition', 'sample_count': 1,
        'diagnostic_source_sha256': digest(Path(__file__)),
        'input_sha256': {name: digest(path) for name, path in [('proof', proof_path), ('metrics', metrics_path),
                         ('trial', trial_dir / 'trial.ndjson'), ('audit', audit_path), ('requests', requests_path)]},
        'log_sources': sources,
        'workflow_ms': end - start, 'task_window_ms': m['makespan_ms'],
        'proxy_requests': len(requests), 'task_proxy_requests': len(task_requests),
        'operation_count': len(ops), 'tool_status_counts': dict(Counter(tool['status'] for tool in tools)),
        'cancelled_proxy_tails_after_operation': cancelled_proxy_tails,
        'wall_time_ms': totals, 'waiting_overlap_ms': waiting,
        'queue_wait_sum_ms': sum(op['queued_ms'] for op in ops), 'queue_wait_union_ms': sum(waiting.values()),
        'roles': role_summary,
        'operations': [{'role': op['role'], 'ready_ms': op['ready'] - start, 'acquired_ms': op['start'] - start,
                        'created_ms': op['created'] - start, 'finished_ms': op['end'] - start,
                        'queued_ms': op['queued_ms'], 'outcome': op['outcome']} for op in ops],
        'urgent': [{'task': row['task'], 'admission_ms': row['admission_latency_ms'],
                    'completion_ms': row['completion_latency_ms']} for row in m['urgent_tasks']],
        'observed_cost_decisions': [{'at_ms': timestamp(row['time']) - start, 'cost': row['cost'], 'gain': row['gain']}
                                   for row in proof.get('cost_aware_preemptions', [])],
        'limitations': [
            'One qualified artificial pilot, not natural arrival statistics or a policy comparison.',
            'Proxy time includes networking, backend waiting and inference; it is not GPU compute time.',
            'Acquire-through-finish spans do not establish continuous GPU or lease occupancy; suspension is not inferred.',
            'Only acquired waits are observed; cancelled-before-acquisition waits may be absent.',
            'Queue waits overlap; neither their sum nor union is removable elapsed time.',
            'Tool intervals use Agent receipt times. Unreturned calls are censored at Operation release.',
            'Waiting during tool intervals is opportunity to investigate, not proven safe overlap or speedup.',
            'Post-operation tail includes required verification; removing it changes the protocol.',
            'Non-Task requests use the original label/window attribution, checked against Meta Operation coverage.',
            'Raw logs are private; hashes and reviewed numeric summaries do not replace the full evidence.'
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--trial', type=Path, required=True)
    parser.add_argument('--audit', type=Path, required=True)
    parser.add_argument('--requests', type=Path, required=True)
    parser.add_argument('--logs', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    require(not args.output.exists(), 'Use a new output path; retained evidence must not be overwritten')
    result = diagnose(args.trial, args.audit, args.requests, args.logs)
    with args.output.open('x') as stream:
        stream.write(json.dumps(result, indent=2) + '\n')
    print(json.dumps({key: result[key] for key in ('workflow_ms', 'wall_time_ms', 'waiting_overlap_ms')}))


if __name__ == '__main__':
    main()
