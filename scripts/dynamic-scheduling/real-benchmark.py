#!/usr/bin/env python3
"""Plan, run one already-configured real Runtime strategy, or summarize verified trials.

No service is restarted and no model process is changed. Run only after the
owned P0 demonstration is complete and the operator releases the inference
budget. Planning and summarization perform no network/model requests.
"""
import argparse
from collections import Counter
import datetime as dt
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import time
import urllib.parse


STRATEGIES = {
    'native': {'enabled': False, 'preemption': None},
    'dynamic': {'enabled': True, 'preemption': {
        'lambda': 0, 'threshold': 0, 'cooldownMs': 0,
        'minimumRunMs': 0, 'maximumPreemptions': 100}},
    'proposed': {'enabled': True, 'preemption': {}},
}
SCENARIOS = {
    'queued-urgent': {'a_steps': 6, 'events': {'C': 100}},
    'mixed-length': {'a_steps': 10, 'events': {'B': 100}},
    'competing-urgent': {'a_steps': 6, 'events': {'B': 95, 'C': 100}},
}


def read_rows(path):
    if not path or not path.exists():
        return []
    data = path.read_text()
    # Live appenders may be between writing a record and its terminating newline.
    complete = data if data.endswith('\n') else data.rsplit('\n', 1)[0] if '\n' in data else ''
    return [json.loads(line) for line in complete.splitlines() if line.strip()]


def timestamp(value):
    return int(dt.datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp() * 1000)


def distribution(values):
    values = [value for value in values if value is not None]
    if not values:
        return {'n': 0, 'mean': None, 'median': None, 'stdev': None, 'min': None, 'max': None}
    return {'n': len(values), 'mean': statistics.mean(values), 'median': statistics.median(values),
            'stdev': statistics.stdev(values) if len(values) > 1 else None,
            'min': min(values), 'max': max(values)}


def wire_model_id(runtime):
    """Native model selection is provider/model; the HTTP wire carries model only."""
    provider, separator, model = runtime['model'].partition('/')
    if not provider or not separator or not model:
        raise ValueError('Runtime configuration must name the native provider/model selection')
    return model


def canonical_json(path, repo):
    """Format before hashing so the repository gate cannot invalidate accepted bytes."""
    before = json.loads(path.read_text())
    subprocess.run(['node', str(repo / 'node_modules/prettier/bin/prettier.cjs'), '--write', str(path.resolve())],
                   cwd=repo, check=True, capture_output=True, text=True, timeout=30)
    if json.loads(path.read_text()) != before:
        raise ValueError('JSON formatting changed evidence data; this trial cannot be accepted')


def trial_metrics(proof, trial):
    if proof.get('status') != 'passed':
        raise ValueError('Only collector-verified real Runtime trials are measurable')
    operations = list(proof['operations'].values())
    tasks = proof['tasks']
    completed = {suffix: max(timestamp(operation['release']['time']) for operation in operations
        if operation['task'] == suffix and operation.get('release', {}).get('outcome') == 'operation.completed')
        for suffix in 'ABC'}
    created = {suffix: timestamp(task['created_at']) for suffix, task in tasks.items()}
    events = [event for event in trial if event['event'] == 'priority_event']
    by_id = {task['id']: suffix for suffix, task in tasks.items()}
    urgent = []
    for event in events:
        suffix = by_id[event['task_id']]
        event_time = event['requested_at_ms']
        acknowledgement = event.get('acknowledged_at_ms', event['committed_at_ms'])
        admissions = [op['created_at_ms'] for op in operations if op['task'] == suffix]
        admission = min(admissions)
        if admission < event_time:
            raise ValueError('Urgent Task was admitted before the controlled request started')
        outputs = [request['first_output_at_ms'] for request in proof['model_requests']
                   if request['task'] == suffix and request.get('first_output_at_ms') is not None]
        urgent.append({'task': suffix, 'event_at_ms': event_time,
            'event_requested_at_ms': event_time, 'event_acknowledged_at_ms': acknowledgement,
            'admission_latency_ms': admission - event_time,
            'completion_latency_ms': completed[suffix] - event_time,
            'admission_from_acknowledgement_ms': admission - acknowledgement,
            'completion_from_acknowledgement_ms': completed[suffix] - acknowledgement,
            'first_observed_output_latency_ms': min(outputs) - event_time if outputs else None,
            'control_api_roundtrip_ms': acknowledgement - event_time,
            **({'deadline_at_ms': event['deadline_at_ms'],
                'deadline_missed': completed[suffix] > event['deadline_at_ms'],
                'deadline_lateness_ms': max(0, completed[suffix] - event['deadline_at_ms'])}
               if event.get('deadline_at_ms') is not None else {})})
    requests = proof['model_requests']
    usage = [request['usage'] for request in requests if request.get('usage')]
    token_values = [row.get('total_tokens', row.get('prompt_tokens', 0) + row.get('completion_tokens', 0))
                    for row in usage]
    cached_values = [row.get('prompt_tokens_details', {}).get('cached_tokens') for row in usage]
    cached_values = [value for value in cached_values if value is not None]
    cancellations = [operation for operation in operations
                     if operation.get('release', {}).get('outcome') == 'operation.cancelled']
    resumed = sum(any(later['task'] == operation['task'] and
        later['created_at_ms'] > timestamp(operation['release']['time']) and
        later['session_ref_sha256'] == operation['session_ref_sha256'] for later in operations)
        for operation in cancellations)
    duration = max(completed.values()) - min(created.values())
    prescribed = [task for task in urgent if 'deadline_missed' in task]
    return {'urgent_tasks': urgent,
        'urgent_latency_origin': 'Priority-event HTTP request start; signed acknowledgement-relative values are separate. Database commit time is not observed.',
        'deadline_tasks': len(prescribed), 'deadline_misses': sum(task['deadline_missed'] for task in prescribed),
        'deadline_miss_rate': sum(task['deadline_missed'] for task in prescribed) / len(prescribed) if prescribed else None,
        'deadline_scope': 'Only promoted Tasks; fixed30s from priority-event request start, prescribed before mutation',
        'mean_task_completion_ms': statistics.mean(completed[s] - created[s] for s in 'ABC'),
        'task_completion_ms': {s: completed[s] - created[s] for s in 'ABC'},
        'throughput_tasks_per_second': 3000 / duration,
        'makespan_ms': duration, 'trial_first_task_created_ms': min(created.values()),
        'trial_last_task_completed_ms': max(completed.values()),
        'cost_policy_preemption_count': len(proof['cost_aware_preemptions']),
        'native_cancellation_count': len(cancellations), 'same_session_resume_count': resumed,
        'resume_success_rate': resumed / len(cancellations) if cancellations else None,
        'total_token_consumption': sum(token_values) if len(usage) == len(requests) else None,
        'observed_tokens_with_available_usage': sum(token_values),
        'token_usage_coverage': {'requests_with_usage': len(usage), 'requests_total': len(requests)},
        'reported_cached_prompt_tokens': sum(cached_values) if len(cached_values) == len(requests) else None,
        'observed_cached_tokens_with_available_usage': sum(cached_values),
        'cached_token_coverage': {'requests_with_cached_token_count': len(cached_values), 'requests_total': len(requests)},
        'proxy_first_output_ms': distribution([request.get('ttft_ms') for request in requests]),
        'model_request_duration_ms': distribution([request.get('duration_ms') for request in requests]),
        'proxy_wait_ms': distribution([request.get('proxy_wait_ms') for request in requests]),
        'requested_models': sorted({request['requested_model'] for request in requests}),
        'returned_models': sorted({request['returned_model'] for request in requests if request.get('returned_model')}),
        'inference_parameters': [dict(value) for value in {tuple(sorted(request['parameters'].items())) for request in requests}],
        'unavailable': {'internal_ttft': 'Proxy observes first nonempty content or tool-call delta, not internal decoded token timing',
            'kv_cache_restoration': 'Not exposed', 'recomputed_tokens': 'Not exposed',
            'scheduling_cpu_overhead': 'Not instrumented; HTTP mutation roundtrip is not scheduler CPU overhead',
            'per_task_gpu_utilization': 'Only shared-device aggregate observations are available'}}


def interference(metrics, gpu_path, slots_path):
    start, end = metrics['trial_first_task_created_ms'], metrics['trial_last_task_completed_ms']
    select = lambda path: [row for row in read_rows(path) if start <= row.get('at_ms', 0) <= end]
    gpu, slots = select(gpu_path), select(slots_path)
    devices = sorted({device['index'] for row in gpu for device in row.get('gpus', [])})
    return {'scope': 'shared device and endpoint aggregates, no workload ownership inferred',
        'gpu_sample_count': len(gpu), 'slot_sample_count': len(slots),
        'gpu_utilization_percent': {str(index): distribution([device['utilization_percent']
            for row in gpu for device in row.get('gpus', []) if device['index'] == index]) for index in devices},
        'active_slots': distribution([row.get('active_slots') for row in slots]),
        'active_nonzero_temperature_slots': distribution([row.get('active_nonzero_temperature_slots') for row in slots])}


def workflow_metrics(proof, trial, requests):
    """Keep Task-only cost distinct from the surrounding native collaboration."""
    start = next(row['at_ms'] for row in trial if row['event'] == 'workflow_started')
    end = next(row['at_ms'] for row in trial if row['event'] == 'post_trial_quiescence_verified')
    label = proof['label']
    identity = lambda row: (row.get('measurement_epoch'), row['number'], row['started_at_ms'])
    task_ids = {identity(row) for row in proof['model_requests']}
    window = {identity(row): row for row in requests if row.get('event') == 'finished' and
              row.get('caller_class', 'native_runtime') == 'native_runtime' and
              start <= row['received_at_ms'] <= row['ended_at_ms'] <= end}
    attributed = {key: row for key, row in window.items() if any(
        value == label or value.startswith(label + '-') for value in row.get('labels', []))}
    started = {identity(row): row for row in requests if row.get('event') == 'started' and
               row.get('caller_class', 'native_runtime') == 'native_runtime' and start <= row['received_at_ms'] <= end and
               any(value == label or value.startswith(label + '-') for value in row.get('labels', []))}
    unfinished = started.keys() - attributed.keys()
    unfinished_tasks = {key for key in unfinished if any(
        operation['created_at_ms'] <= started[key]['started_at_ms'] <= timestamp(operation['release']['time'])
        for operation in proof.get('operations', {}).values() if operation.get('release'))}
    if not task_ids <= attributed.keys():
        raise ValueError('Workflow interval/label attribution is missing verified Task requests')

    def cost(rows, missing=0):
        rows = list(rows)
        count = len(rows) + missing
        usage = [row['usage'] for row in rows if row.get('usage')]
        amounts = [row.get('total_tokens', row.get('prompt_tokens', 0) + row.get('completion_tokens', 0)) for row in usage]
        cached = [row.get('prompt_tokens_details', {}).get('cached_tokens') for row in usage]
        cached = [value for value in cached if value is not None]
        return {'request_count': count, 'finished_requests': len(rows), 'requests_with_usage': len(usage),
                'total_tokens': sum(amounts) if len(usage) == count else None,
                'observed_tokens_with_available_usage': sum(amounts),
                'requests_with_cached_token_count': len(cached),
                'cached_prompt_tokens': sum(cached) if len(cached) == count else None,
                'observed_cached_tokens_with_available_usage': sum(cached)}

    return {'scope': 'Fresh Room workload marker and bounded creation-through-callback-quiescence interval',
            'started_at_ms': start, 'ended_at_ms': end, 'duration_ms': end - start,
            'all_attributed_native_requests': cost(attributed.values(), len(unfinished)),
            'task_requests': cost((row for key, row in attributed.items() if key in task_ids), len(unfinished_tasks)),
            'non_task_requests': cost((row for key, row in attributed.items() if key not in task_ids), len(unfinished - unfinished_tasks)),
            'unfinished_attributed_requests': len(unfinished),
            'non_task_scope': 'Label-attributed Meta creation and callbacks; no claim of exact per-kind attribution',
            'unattributed_native_requests_in_window': len(window.keys() - attributed.keys())}


def verify_strategy(repo, strategy, stack, allow_metrics=False, *, strategies=None):
    state = json.loads((stack / 'state.json').read_text())
    pid = state['processes']['node-services']
    process = Path('/proc') / str(pid)
    if process.stat().st_uid != os.getuid() or (process / 'cwd').resolve() != repo / 'apps/node-services':
        raise ValueError('Refusing an unowned or unexpected Agent process')
    environment = dict(entry.split('=', 1) for entry in (process / 'environ').read_bytes().decode().split('\0') if '=' in entry)
    enabled = environment.get('AGENT_DYNAMIC_SCHEDULING_ENABLED', '').lower() == 'true'
    policy = json.loads(environment.get('AGENT_DYNAMIC_SCHEDULING_POLICY') or '{}')
    expected = (STRATEGIES if strategies is None else strategies)[strategy]
    if enabled != expected['enabled']:
        raise ValueError('Running Agent strategy differs from requested benchmark strategy')
    if enabled and (environment.get('AGENT_DYNAMIC_SCHEDULING_MAX_CONCURRENCY') != '1' or
                    policy.get('preemption', {}) != expected['preemption'] or policy.get('priority')):
        raise ValueError('Run with the exact declared priority/preemption policy and one-slot operator ceiling')
    if environment.get('AGENT_DYNAMIC_SCHEDULING_METRICS_URL') and not allow_metrics:
        raise ValueError('This controlled benchmark declares unavailable metrics and conservative fallback one')
    boot = next(int(line.split()[1]) for line in Path('/proc/stat').read_text().splitlines() if line.startswith('btime '))
    start_ticks = int((process / 'stat').read_text().rsplit(')', 1)[1].split()[19])
    return {'agent_pid': pid, 'agent_process_started_ms': int((boot + start_ticks / os.sysconf('SC_CLK_TCK')) * 1000),
        'dynamic_enabled': enabled, 'policy': policy,
        'operator_max_concurrency': 1, 'resource_metric_mode': 'configured_endpoint' if environment.get('AGENT_DYNAMIC_SCHEDULING_METRICS_URL') else 'unavailable_conservative_fallback',
        'native_limit_validation': 'Must be confirmed from actual serialized native Operation admission/release by collector'}


def active_tenant_tasks(client):
    """Check the whole isolated Tenant, including prior trial Rooms."""
    query = {'kind': 'task', 'scope': 'tenant', 'limit': 100}
    active, seen = [], set()
    for _ in range(20):
        page = client.call('GET', f"/v0/tenants/{client.account['tenant_id']}/work-items?" + urllib.parse.urlencode(query))
        active.extend(task['id'] for task in page['items'] if
            (task.get('task_execution') or {}).get('status') in ('running', 'waiting_for_approval') or
            (task.get('task_execution') or {}).get('pending_control'))
        if not page['page'].get('has_more'):
            return active
        cursor = page['page'].get('next_cursor')
        if not cursor or cursor in seen:
            raise ValueError('Invalid Task pagination while checking quiescence')
        seen.add(cursor)
        query['cursor'] = cursor
    raise ValueError('Isolated Tenant exceeds bounded benchmark Task inventory')


def queue_activity(logs, computer_id, process_started_ms):
    events = [row for row in logs if row.get('computer_id') == computer_id and
        row.get('runtime_type') == 'pi' and row.get('event') in ('model_queue.acquired', 'model_queue.finished')]
    events = sorted({json.dumps(row, sort_keys=True): row for row in events}.values(), key=lambda row: row['time'])
    outstanding = {}
    for row in events:
        if timestamp(row['time']) < process_started_ms:
            continue
        key = (row['kind'], row['key'])
        outstanding[key] = max(0, outstanding.get(key, 0) + (1 if row['event'] == 'model_queue.acquired' else -1))
    latest = events[-1] if events else None
    return {'outstanding_leases': sum(outstanding.values()),
        'last_event': latest['event'] if latest else None,
        'last_event_at_ms': timestamp(latest['time']) if latest else None}


def verify_idle(repo, client, computer, logs_path, configuration, timeout=180, quiet_seconds=10):
    """Require ten continuous seconds with no Tasks, Operations or native leases."""
    config = computer / 'installation/config.json'
    env = json.loads((computer / 'environment.json').read_text())
    deadline, quiet_since, previous_queue_time, samples = time.monotonic() + timeout, None, None, 0
    while time.monotonic() < deadline:
        active = active_tenant_tasks(client)
        result = subprocess.run([str(repo / 'apps/computer/dist/bundle/cli/linger-computer'), 'daemon', 'status',
            '--json', '--config', str(config)], cwd=repo, env=env, capture_output=True, text=True, check=True, timeout=30)
        daemon = json.loads(result.stdout)['daemon']
        logs = [row for path in logs_path.rglob('*.ndjson') for row in read_rows(path)]
        queue = queue_activity(logs, daemon.get('computer_id'), configuration['agent_process_started_ms'])
        quiet = not active and daemon.get('state') == 'running' and daemon.get('active_operations') == 0 and \
            daemon.get('reconciled') and queue['outstanding_leases'] == 0 and queue['last_event'] == 'model_queue.finished'
        current = time.monotonic()
        if not quiet or queue['last_event_at_ms'] != previous_queue_time:
            quiet_since, samples = (current if quiet else None), 0
        elif quiet_since is None:
            quiet_since = current
        previous_queue_time = queue['last_event_at_ms']
        samples += 1
        if quiet_since is not None and current - quiet_since >= quiet_seconds:
            return {'continuous_quiet_seconds': current - quiet_since, 'samples': samples,
                'computer_id': daemon['computer_id'], 'active_operations': 0, 'active_tenant_tasks': 0, **queue}
        time.sleep(2)
    raise TimeoutError('No ten-second quiescence window: Tasks, callbacks or native model leases remain active')


def create_trial_room(client, label, runtime):
    """Create a real Human-owned Room and enroll the same existing Agent."""
    room = client.call('POST', f"/v0/tenants/{client.account['tenant_id']}/rooms",
                       {'name': label, 'description': 'Isolated real Runtime scheduling benchmark'})
    client.call('PUT', f"/v0/rooms/{room['id']}/members/{client.identity['agent_actor_id']}", {'role': 'member'})
    client.identity = {**client.identity, 'room_id': room['id']}
    return {**runtime, 'room_id': room['id']}


def run_trial(args, repo, *, preparation=None, strategies=None):
    spec = importlib.util.spec_from_file_location('native_proof', Path(__file__).with_name('real-runtime-proof.py'))
    native = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(native)
    config = verify_strategy(repo, args.strategy, args.stack.resolve(), strategies=strategies)
    client = native.Client(json.loads(args.account.read_text()))
    runtime = json.loads(args.runtime_config.read_text())
    if Path(runtime['computer_state_directory']).resolve() != args.computer_state.resolve() or \
            runtime['agent_actor_id'] != client.identity['agent_actor_id']:
        raise ValueError('Benchmark must use the configured real Computer state and the same actual Agent')
    idle = verify_idle(repo, client, args.computer.resolve(), args.logs, config)
    scenario = SCENARIOS[args.scenario]
    label = args.label or ('DYNAMIC-BENCH-' + dt.datetime.now(dt.timezone.utc).strftime('%Y%m%d%H%M%S%f') + '-' + args.strategy.upper() + '-R' + str(args.repeat))
    directory = args.output / label
    directory.mkdir(parents=True, exist_ok=False)
    trial = directory / 'trial.ndjson'
    def emit(event, **data):
        row = {'event': event, 'at_ms': native.now(), 'label': label, **data}
        with trial.open('a') as stream:
            stream.write(json.dumps(row, ensure_ascii=False) + '\n')
        print(json.dumps({'event': event, 'label': label}), flush=True)
    emit('quiescence_verified', **idle)
    runtime = create_trial_room(client, label, runtime)
    emit('fresh_room_created', room_id=client.identity['room_id'], agent_actor_id=client.identity['agent_actor_id'],
         origin='authenticated Human Room creation and public membership API')
    config['trial_room_id'] = client.identity['room_id']
    config['expected_inference'] = {'runtime_model_selection': runtime['model'], 'requested_model': wire_model_id(runtime), 'temperature': 0, 'max_tokens': 1024,
                                    'upstream_port_operator_declared': 8031}
    emit('benchmark_configuration', strategy=args.strategy, scenario=args.scenario, repeat=args.repeat, configuration=config,
         steps=scenario['a_steps'], cache_control='Fresh Room Meta context and new Task sessions each trial; no flush of shared model cache')
    manifest = args.account.resolve().parent / (label + '-input.json')
    if manifest.exists():
        raise ValueError('Fresh trial input manifest already exists')
    prompt = (preparation or native.preparation)(label, scenario['a_steps'], manifest)
    emit('workflow_started')
    emit('human_creation_message', response=client.message(prompt), steps=scenario['a_steps'], prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest())
    deadline = time.monotonic() + args.timeout
    known_task_ids = set()
    while time.monotonic() < deadline:
        tasks = client.tasks(label)
        if len(tasks) > 3 or any(task['title'] not in {f'{label}-{s}' for s in 'ABC'} for task in tasks):
            raise AssertionError('Unexpected or duplicate native Tasks created')
        if tasks and {task['id'] for task in tasks} != known_task_ids:
            # Task A may start immediately after the Meta releases its lease.
            # Publish actual creation identities as inputs while creation proceeds.
            pending = manifest.with_suffix('.pending.json')
            digest = native.workload_manifest(tasks, client.identity, runtime, pending, scenario['a_steps'])
            os.replace(pending, manifest)
            known_task_ids = {task['id'] for task in tasks}
        if len(tasks) == 3:
            break
        time.sleep(0.5)
    else:
        raise TimeoutError('Native Meta did not create the full workload')
    assert {task['title'] for task in tasks} == {f'{label}-{s}' for s in 'ABC'}
    emit('input_manifest_prepared', sha256=digest, kind='test_input_not_execution_state')
    for task in tasks:
        suffix = task['title'][-1]
        change = client.schedule(task['id'], {'A': 50, 'B': 45, 'C': 10}[suffix], f'{label}: controlled initial priority')
        emit('initial_scheduling', task_id=task['id'], suffix=suffix, before=native.compact(change['before']), after=native.compact(change['after']))
    emit('prepared', tasks=[native.compact(task) for task in client.tasks(label)])
    a_task = next(task for task in tasks if task['title'].endswith('-A'))
    while time.monotonic() < deadline:
        stages = [path for path in (args.computer_state / 'task-workspaces').rglob(label + '-A/stage-1.txt') if a_task['id'] in path.parts]
        if stages:
            break
        time.sleep(1)
    else:
        raise TimeoutError('Task A did not reach the fixed real-file trigger')
    logs = [row for path in args.logs.rglob('*.ndjson') for row in read_rows(path)]
    for suffix in 'BC':
        task = next(task for task in tasks if task['title'].endswith('-' + suffix))
        if any(row.get('event') == 'runner.operation.created' and task['id'] in row.get('executionContextKey', '') for row in logs):
            raise AssertionError('B and C must both remain queued at the event trigger')
    emit('trigger_condition_verified', first_stage_sha256=hashlib.sha256(stages[0].read_bytes()).hexdigest())
    for suffix, priority in scenario['events'].items():
        task = next(task for task in tasks if task['title'].endswith('-' + suffix))
        started = native.now()
        deadline_at_ms = started + 30_000
        deadline_text = dt.datetime.fromtimestamp(deadline_at_ms / 1000, dt.timezone.utc).isoformat()
        before = client.call('GET', f"/v0/work-items/{task['id']}")
        scheduling = {'base_priority': priority, 'deadline': deadline_text,
                      'reason': f'{label}: existing Task {suffix} became urgent with prescribed30s deadline'}
        scheduling.update({name: priority for name in ('importance', 'urgency', 'event_impact', 'dependency_impact')})
        after = client.call('PATCH', f"/v0/work-items/{task['id']}", {'expected_version': before['version'], 'scheduling': scheduling})
        acknowledged = native.now()
        emit('priority_event', task_id=task['id'], requested_at_ms=started, committed_at_ms=acknowledged,
             acknowledged_at_ms=acknowledged, committed_at_ms_semantics='Legacy field naming: HTTP response acknowledgement, not observed database commit',
             deadline_at_ms=deadline_at_ms, deadline=deadline_text,
             before=native.compact(before), after=native.compact(after))
    while time.monotonic() < deadline:
        tasks = client.tasks(label)
        emit('task_states', tasks=[native.compact(task) for task in tasks])
        statuses = [task['task_execution']['status'] for task in tasks]
        if any(status in ('failed', 'canceled') for status in statuses):
            raise AssertionError('Real Runtime Task failed; retained trial must not count as a success')
        if len(tasks) == 3 and all(status == 'idle' for status in statuses):
            break
        time.sleep(5)
    else:
        raise TimeoutError('Real Tasks exceeded the trial budget; no automatic cancellation or restart is performed')
    emit('post_trial_quiescence_verified', **verify_idle(repo, client, args.computer.resolve(), args.logs, config))
    proof_path = directory / 'proof.json'
    subprocess.run([sys.executable, str(Path(__file__).with_name('collect-runtime-proof.py')),
        '--trial', str(trial), '--logs', str(args.logs), '--requests', str(args.requests),
        '--computer-state', str(args.computer_state), '--output', str(proof_path)], check=True)
    canonical_json(proof_path, repo)
    proof, rows = json.loads(proof_path.read_text()), read_rows(trial)
    metrics = trial_metrics(proof, rows)
    metrics['token_consumption_scope'] = 'Native Task requests only; enclosing Meta/callback costs are reported under workflow'
    metrics['workflow'] = workflow_metrics(proof, rows, read_rows(args.requests))
    workflow_tasks = metrics['workflow']['task_requests']
    if workflow_tasks['request_count'] > metrics['token_usage_coverage']['requests_total']:
        metrics['total_token_consumption'] = None
        metrics['reported_cached_prompt_tokens'] = None
        metrics['token_usage_coverage']['requests_total'] = workflow_tasks['request_count']
        metrics['cached_token_coverage']['requests_total'] = workflow_tasks['request_count']
    if metrics['requested_models'] != [wire_model_id(runtime)] or metrics['returned_models'] != [wire_model_id(runtime)] or metrics['inference_parameters'] != [{'temperature': 0, 'max_tokens': 1024}]:
        raise ValueError('Observed model or inference parameters differ from the controlled benchmark configuration')
    metrics['interference'] = interference(metrics, args.gpu_observations, args.slot_observations)
    result = {'status': 'verified', 'label': label, 'strategy': args.strategy, 'scenario': args.scenario,
              'repeat': args.repeat, 'configuration': config, 'metrics': metrics,
              'evidence_sha256': {name: hashlib.sha256((directory / name).read_bytes()).hexdigest() for name in ('trial.ndjson', 'proof.json')}}
    (directory / 'metrics.json').write_text(json.dumps(result, indent=2) + '\n')
    canonical_json(directory / 'metrics.json', repo)
    print(json.dumps({'status': 'verified', 'label': label, 'output': str(directory)}))
    return directory


def validate_trial_result(directory, expected=None, hashes=None):
    """Accept only a matching completed native proof and recorded trial configuration."""
    result = json.loads((directory / 'metrics.json').read_text())
    proof = json.loads((directory / 'proof.json').read_text())
    rows = read_rows(directory / 'trial.ndjson')
    configurations = [row for row in rows if row.get('event') == 'benchmark_configuration']
    if result.get('status') != 'verified' or proof.get('status') != 'passed' or \
            proof.get('kind') != 'real_linger_pi_local_llm' or not proof.get('checks') or \
            not all(check.get('passed') is True for check in proof['checks']):
        raise ValueError('Result lacks a passed strict native collector proof')
    if result.get('label') != directory.name or proof.get('label') != directory.name or \
            not rows or any(row.get('label') != directory.name for row in rows) or len(configurations) != 1:
        raise ValueError('Proof, metrics and original trial labels do not agree')
    configuration = configurations[0]
    if any(result.get(key) != configuration.get(key) or
           (expected is not None and result.get(key) != expected.get(key))
           for key in ('strategy', 'scenario', 'repeat')) or result.get('configuration') != configuration.get('configuration'):
        raise ValueError('Metrics do not match the original controlled trial configuration')
    if result.get('strategy') not in STRATEGIES or result.get('scenario') not in SCENARIOS or \
            type(result.get('repeat')) is not int or not 1 <= result['repeat'] <= 5:
        raise ValueError('Unknown strategy, scenario or repetition in result')
    for table in (result.get('evidence_sha256', {}), hashes or {}):
        for name, value in table.items():
            if name not in ('trial.ndjson', 'proof.json', 'metrics.json') or \
                    hashlib.sha256((directory / name).read_bytes()).hexdigest() != value:
                raise ValueError('Retained trial evidence hash does not match')
    return result


def summary_trials(output):
    """Matrix acceptance is authoritative even when a rejected child left metrics."""
    matrix_path = output / 'matrix.json'
    files = list(output.rglob('metrics.json')) if output.exists() else []
    accepted, accepted_paths, statuses = [], set(), Counter()
    if matrix_path.exists():
        matrix = json.loads(matrix_path.read_text())
        if matrix.get('version') != 1:
            raise ValueError('Unknown matrix manifest version')
        labels = set()
        for cell in matrix['cells']:
            passed = [attempt for attempt in cell['attempts'] if attempt.get('status') == 'verified']
            if len(passed) > 1:
                raise ValueError('Matrix cell has multiple accepted attempts')
            for attempt in cell['attempts']:
                statuses[attempt.get('status', 'unknown')] += 1
                label = attempt['label']
                if label in labels or Path(label).name != label:
                    raise ValueError('Duplicate or unsafe matrix trial label')
                labels.add(label)
                if attempt.get('status') != 'verified':
                    continue
                if set(attempt.get('sha256', {})) != {'trial.ndjson', 'proof.json', 'metrics.json'}:
                    raise ValueError('Accepted matrix trial is missing its evidence hashes')
                directory = output / label
                accepted.append(validate_trial_result(directory, cell, attempt['sha256']))
                accepted_paths.add((directory / 'metrics.json').resolve())
        metadata = {'acceptance_source': 'matrix manifest accepted attempts and matching public evidence hashes',
                    'matrix_status': matrix['status'], 'attempted_trials': sum(statuses.values()),
                    'attempt_status_counts': dict(statuses),
                    'failed_trials': sum(count for status, count in statuses.items() if status.startswith('failed')),
                    'interrupted_trials': statuses['observer_interrupted'],
                    'incomplete_trials': sum(count for status, count in statuses.items() if status != 'verified' and not status.startswith('failed') and status != 'observer_interrupted')}
    else:
        for path in files:
            if json.loads(path.read_text()).get('status') == 'verified':
                accepted.append(validate_trial_result(path.parent))
                accepted_paths.add(path.resolve())
        attempted = len(list(output.rglob('trial.ndjson'))) if output.exists() else 0
        metadata = {'acceptance_source': 'standalone matching strict proof, trial configuration and hashes when recorded',
                    'attempted_trials': attempted, 'attempt_status_counts': {},
                    'failed_trials': None, 'interrupted_trials': None,
                    'incomplete_trials': attempted - len(accepted)}
    metadata['incomplete_or_failed_trials'] = metadata['attempted_trials'] - len(accepted)
    metadata['unaccepted_metric_files'] = sum(path.resolve() not in accepted_paths for path in files)
    return accepted, metadata


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['plan', 'run', 'summarize'])
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--strategy', choices=STRATEGIES)
    parser.add_argument('--scenario', choices=SCENARIOS)
    parser.add_argument('--repeat', type=int, default=1)
    parser.add_argument('--label', help='Optional unique label assigned by the serial matrix controller')
    parser.add_argument('--repetitions', type=int, default=5)
    parser.add_argument('--timeout', type=int, default=1800)
    parser.add_argument('--account', type=Path)
    parser.add_argument('--runtime-config', type=Path,
                        help='Private real Computer identity and state paths for scoped shell workload inputs')
    parser.add_argument('--stack', type=Path, default=Path('.linger-runtime/phase2/stack'))
    parser.add_argument('--computer', type=Path, default=Path('.linger-runtime/phase2/computer'))
    parser.add_argument('--computer-state', type=Path)
    parser.add_argument('--logs', type=Path)
    parser.add_argument('--requests', type=Path)
    parser.add_argument('--gpu-observations', type=Path)
    parser.add_argument('--slot-observations', type=Path)
    args = parser.parse_args()
    if args.label and (not args.label.startswith('DYNAMIC-BENCH-') or not args.label.replace('-', '').isalnum() or len(args.label) > 70):
        parser.error('Use a unique DYNAMIC-BENCH- alphanumeric label of at most70 characters')
    if not 1 <= args.repeat <= 5 or not 1 <= args.repetitions <= 5 or not 60 <= args.timeout <= 3600:
        parser.error('Use repetitions 1..5 and a bounded timeout 60..3600 seconds')
    repo = Path(__file__).resolve().parents[2]
    if args.action == 'plan':
        result = {'status': 'planned_not_executed', 'strategies': STRATEGIES, 'scenarios': SCENARIOS,
            'repetitions': args.repetitions, 'trial_count': 9 * args.repetitions,
            'inference': {'temperature': 0, 'max_tokens': 1024, 'physical_proxy_requests': 1,
                          'upstream_port': 8031, 'new_human_room_and_meta_context_each_trial': True},
            'strategy_order': ['native', 'dynamic', 'proposed'],
            'limits': ['No shared cache flush', 'No claim of equal cache state', 'Sequential order and shared load can confound comparisons',
                       'No isolated resource-awareness benefit without metrics', 'Dynamic/proposed comparison also changes cooldown and minimum run duration']}
    elif args.action == 'summarize':
        verified, acceptance = summary_trials(args.output)
        groups = {}
        for scenario in SCENARIOS:
            for strategy in STRATEGIES:
                selected = [trial['metrics'] for trial in verified if trial['scenario'] == scenario and trial['strategy'] == strategy]
                groups[f'{scenario}/{strategy}'] = {'n': len(selected), **{field: distribution([row[field] for row in selected]) for field in
                    ('mean_task_completion_ms', 'throughput_tasks_per_second', 'makespan_ms', 'cost_policy_preemption_count', 'total_token_consumption')},
                    'urgent_admission_ms': distribution([task['admission_latency_ms'] for row in selected for task in row['urgent_tasks']]),
                    'urgent_completion_ms': distribution([task['completion_latency_ms'] for row in selected for task in row['urgent_tasks']]),
                    'deadline_tasks': sum(row.get('deadline_tasks', 0) for row in selected),
                    'deadline_misses': sum(row.get('deadline_misses', 0) for row in selected)}
                group = groups[f'{scenario}/{strategy}']
                group['deadline_miss_rate'] = group['deadline_misses'] / group['deadline_tasks'] if group['deadline_tasks'] else None
                for name, field in [('workflow_total_tokens', 'all_attributed_native_requests'), ('workflow_non_task_tokens', 'non_task_requests')]:
                    group[name] = distribution([row.get('workflow', {}).get(field, {}).get('total_tokens') for row in selected])
        result = {'status': 'measured' if verified else 'not_measured', 'verified_trials': len(verified),
            **acceptance,
            'urgent_latency_origin': 'HTTP priority-event request start; database commit is not observed',
            'groups': groups, 'p95': None, 'p95_reason': 'Small samples; mean/median/sample standard deviation/range reported instead'}
    else:
        if any(getattr(args, name) is None for name in ('account', 'runtime_config', 'strategy', 'scenario', 'computer_state', 'logs', 'requests')):
            parser.error('run requires account, runtime-config, strategy, scenario, computer-state, logs and requests')
        return run_trial(args, repo)
    args.output.mkdir(parents=True, exist_ok=True)
    path = args.output / ('plan.json' if args.action == 'plan' else 'summary.json')
    path.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({'status': result['status'], 'output': str(path)}))


if __name__ == '__main__':
    main()
