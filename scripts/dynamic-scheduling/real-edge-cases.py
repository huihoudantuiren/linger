#!/usr/bin/env python3
"""Exercise scheduling edges through public APIs and verify native evidence.

Plan and verify never send model requests. Run requires an already idle, owned
stack with the default cost policy and a one-slot operator ceiling. It never
changes service configuration, writes execution state, or repairs Task files.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


native = module('edge_native_proof', 'real-runtime-proof.py')
benchmark = module('edge_native_benchmark', 'real-benchmark.py')


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n')


def verify_configuration(stack, metrics_url=None, cooldown_ms=30_000):
    if cooldown_ms not in (30_000, 90_000):
        raise ValueError('Only the default30s and explicitly configured90s cooldown experiments are declared')
    if metrics_url is None and cooldown_ms == 30_000:
        return {**benchmark.verify_strategy(REPO, 'proposed', stack), 'cooldown_ms': cooldown_ms}
    if metrics_url not in (None, 'http://127.0.0.1:8031/metrics'):
        raise ValueError('This failure experiment declares only the existing local 8031 metrics endpoint')
    pid = json.loads((stack / 'state.json').read_text())['processes']['node-services']
    process = Path('/proc') / str(pid)
    if process.stat().st_uid != os.getuid() or (process / 'cwd').resolve() != REPO / 'apps/node-services':
        raise ValueError('Refusing an unowned or unexpected Agent process')
    environment = dict(entry.split('=', 1) for entry in (process / 'environ').read_bytes().decode().split('\0') if '=' in entry)
    policy = json.loads(environment.get('AGENT_DYNAMIC_SCHEDULING_POLICY') or '{}')
    expected_preemption = {} if cooldown_ms == 30_000 else {'cooldownMs': cooldown_ms}
    if environment.get('AGENT_DYNAMIC_SCHEDULING_ENABLED', '').lower() != 'true' or \
            environment.get('AGENT_DYNAMIC_SCHEDULING_MAX_CONCURRENCY') != '1' or \
            policy.get('preemption', {}) != expected_preemption or policy.get('priority') or \
            environment.get('AGENT_DYNAMIC_SCHEDULING_METRICS_URL') != metrics_url:
        raise ValueError('Edge run needs the exact declared cooldown, other default policies, cap one and declared metrics endpoint')
    boot = next(int(line.split()[1]) for line in Path('/proc/stat').read_text().splitlines() if line.startswith('btime '))
    ticks = int((process / 'stat').read_text().rsplit(')', 1)[1].split()[19])
    return {'agent_pid': pid, 'agent_process_started_ms': int((boot + ticks / os.sysconf('SC_CLK_TCK')) * 1000),
            'dynamic_enabled': True, 'policy': policy, 'operator_max_concurrency': 1,
            'cooldown_ms': cooldown_ms,
            'resource_metric_mode': 'declared_http_501_failure' if metrics_url else 'unavailable_conservative_fallback',
            'metrics_url': metrics_url}


def resource_failure(proof, records):
    start = min(operation['created_at_ms'] for operation in proof['operations'].values())
    end = max(stamp(operation['release']) for operation in proof['operations'].values())
    failures = [row for row in records if row.get('event') == 'task_scheduling.resources_sampled' and
                start <= stamp(row) <= end and row.get('status') == 'unavailable' and
                row.get('http_status') == 501 and row.get('failure_category') == 'http_error' and row.get('fallback_cap') == 1]
    if not failures:
        raise AssertionError('No native HTTP501 collection failure and fallback-one observation during actual Task execution')
    return {'status': 'passed', 'native_samples': failures,
            'scope': 'Actual Agent collection failed with HTTP501 while real Tasks completed and native permits remained serial',
            'limitation': 'Operator cap is also one; no counterfactual multi-slot capacity claim or inference-failure recovery is made'}


def tool_safety(proof, records):
    for request in proof['cost_aware_preemptions']:
        operation = proof['operations'][request['operation_id']]
        if operation['task'] != 'A':
            continue
        for changed in records:
            if changed.get('event') != 'task_scheduling.priority_changed' or \
                    json.loads(changed.get('context_key', '[]'))[2:] != [proof['tasks']['C']['id']] or \
                    changed['next'] >= changed['previous']:
                continue
            a_priorities = [row for row in records if row.get('event') == 'task_scheduling.priority_changed' and
                            json.loads(row.get('context_key', '[]'))[2:] == [proof['tasks']['A']['id']] and
                            stamp(row) <= stamp(changed)]
            if not a_priorities or changed['next'] >= max(a_priorities, key=stamp)['next']:
                continue
            for call in proof['successful_bash_calls']:
                if call['operation_id'] != request['operation_id'] or not \
                        call['called_at_ms'] <= stamp(changed) < call['returned_at_ms'] <= stamp(request) or \
                        stamp(request) - call['returned_at_ms'] > 1000 or request.get('gain', 0) <= 10:
                    continue
                release = operation['release']
                c = min((value for value in proof['operations'].values() if value['task'] == 'C'), key=lambda value: value['created_at_ms'])
                if release['outcome'] != 'operation.cancelled' or not stamp(request) <= stamp(release) <= c['created_at_ms']:
                    continue
                if any(row['operation_id'] == request['operation_id'] and stamp(row) < call['returned_at_ms']
                       for row in proof['cost_aware_preemptions']):
                    raise AssertionError('Native cost preemption occurred before the protected tool returned')
                return {'status': 'passed', 'waiting_priority_consumed': changed, 'protected_bash_call': call,
                        'preemption_requested': request, 'native_release': release, 'c_admitted_ms': c['created_at_ms'],
                        'scope': 'One actual shell/file tool completed before cost-policy preemption; strict collector proves its effects exactly once',
                        'limitation': 'Does not claim coverage of arbitrary irreversible external side effects'}
    return {'status': 'inconclusive', 'reason': 'No observed queued-C promotion inside an actual A tool interval'}


class Events:
    """Read complete native log records, including rotation, without polling full files."""

    def __init__(self, root):
        self.root, self.positions, self.records, self.seen = root, {}, [], set()

    def refresh(self):
        for path in sorted(self.root.rglob('*.ndjson')):
            stat = path.stat()
            inode, offset, pending = self.positions.get(path, (stat.st_ino, 0, b''))
            if inode != stat.st_ino or stat.st_size < offset:
                offset, pending = 0, b''
            with path.open('rb') as stream:
                stream.seek(offset)
                data = pending + stream.read()
                offset = stream.tell()
            parts = data.split(b'\n')
            self.positions[path] = (stat.st_ino, offset, parts[-1])
            for line in parts[:-1]:
                if not line.strip():
                    continue
                row = json.loads(line)
                if not row.get('event', '').startswith(('runner.operation.', 'model_queue.', 'task_scheduling.')):
                    continue
                key = json.dumps(row, sort_keys=True)
                if key not in self.seen:
                    self.seen.add(key)
                    self.records.append(row)
        self.records.sort(key=lambda row: row['time'])
        return self.records

    def operations(self, task_id):
        result = []
        for row in self.refresh():
            if row.get('event') != 'runner.operation.created' or row.get('kind') != 'run.start':
                continue
            context = json.loads(row.get('executionContextKey', '[]'))
            if len(context) == 3 and context[0] == 'alter_ego' and context[2] == task_id:
                result.append(row)
        return result

    def released(self, operation):
        return next((row for row in self.refresh() if row.get('event') == 'model_queue.finished' and
                     row.get('key') == operation['executionRunRef'] and
                     row['time'] >= operation['time']), None)

    def tools(self, operation, since=0):
        return [row for row in self.refresh() if row.get('event') == 'runner.operation.runtime_boundary' and
                row.get('operationId') == operation['operationId'] and row.get('boundary') == 'tool.returned' and
                row.get('toolName') == 'bash' and not row.get('isError') and stamp(row) >= since]

    def changed(self, task_id, since, base):
        records = self.refresh()
        for row in reversed(records):
            if row.get('event') != 'task_scheduling.priority_changed' or stamp(row) < since:
                continue
            if matches_priority(row, task_id, base, records):
                return row
        return None


def stamp(row):
    return benchmark.timestamp(row['time'])


def matches_priority(row, task_id, base, records):
    context = json.loads(row.get('context_key', '[]'))
    if row.get('event') != 'task_scheduling.priority_changed' or len(context) != 3 or \
            context[0] != 'alter_ego' or context[2] != task_id:
        return False
    first = min(stamp(value) for value in records if value.get('event') == 'task_scheduling.priority_changed' and
                json.loads(value.get('context_key', '[]')) == context)
    # Default aging is <=10 score points per hour, i.e. 0.1 queue priority.
    # Total elapsed overbounds actual waiting; include the initial read's 5s
    # timeout and 0.005-score rounding. A stale A10 cannot count as A0.
    aging_bound = min(0.1, max(0, stamp(row) - first + 5_000) / 36_000_000)
    rounding = 0.000051
    expected = 13 - 0.9 * base / 100
    return expected - aging_bound - rounding <= row['next'] <= expected + rounding


def validate_transitions(trial, records, ids, cooldown_ms=30_000):
    """Check transition claims against original native records, not report status."""
    known = {json.dumps(row, sort_keys=True) for row in records}

    def authentic(row):
        if json.dumps(row, sort_keys=True) not in known:
            raise AssertionError('Claimed boundary is absent from original native logs')
        return stamp(row)

    def priority(row, suffix, base):
        authentic(row)
        if not matches_priority(row, ids[suffix], base, records):
            raise AssertionError('Observed priority does not match this Task and controlled score')

    def no_other_admission(before, suffixes):
        for row in records:
            if row.get('event') != 'runner.operation.created' or row.get('kind') != 'run.start':
                continue
            context = json.loads(row.get('executionContextKey', '[]'))
            if len(context) == 3 and context[2] in {ids[suffix] for suffix in suffixes} and stamp(row) <= before:
                raise AssertionError('A supposedly queued Task was already admitted at the observed boundary')

    protected = next(row for row in trial if row['event'] == 'running_boost_protected')
    original = next((row for row in records if row.get('event') == 'runner.operation.created' and
                     row.get('operationId') == protected['operation_id'] and row.get('kind') == 'run.start'), None)
    if original is None or json.loads(original.get('executionContextKey', '[]'))[2:] != [ids['A']]:
        raise AssertionError('Protected Operation must be the actual native A admission')
    for row, suffix, base in zip(protected['priority_events'], 'ABC', (100, 70, 90), strict=True):
        priority(row, suffix, base)
    boundary = protected['tool_boundary']
    boundary_time = authentic(boundary)
    if boundary.get('boundary') != 'tool.returned' or boundary.get('toolName') != 'bash' or \
            boundary.get('isError') or boundary.get('operationId') != protected['operation_id'] or \
            boundary_time < max(stamp(row) for row in protected['priority_events']):
        raise AssertionError('Protected running Task needs a successful actual tool after all score changes')
    no_other_admission(boundary_time, 'BC')
    demoted = next(row for row in trial if row['event'] == 'demotion_preempted')
    for row, suffix, base in zip(demoted['priority_events'], 'BA', (0, 10), strict=True):
        priority(row, suffix, base)
    requested, released, admitted = (authentic(demoted[name]) for name in ('preemption', 'release', 'admitted'))
    if not boundary_time <= requested <= released <= admitted or \
            max(stamp(row) for row in demoted['priority_events']) > requested or \
            demoted['preemption'].get('event') != 'task_scheduling.preempt_requested' or \
            demoted['preemption'].get('operation_id') != protected['operation_id'] or \
            demoted['release'].get('event') != 'model_queue.finished' or \
            demoted['release'].get('key') != original['executionRunRef'] or \
            demoted['release'].get('outcome') != 'operation.cancelled' or \
            demoted['admitted'].get('event') != 'runner.operation.created' or \
            demoted['admitted'].get('kind') != 'run.start' or \
            json.loads(demoted['admitted'].get('executionContextKey', '[]'))[2:] != [ids['C']]:
        raise AssertionError('Demotion/preemption/release/admission order is not proven')
    cooldown = next(row for row in trial if row['event'] == 'cooldown_observation')
    if cooldown['status'] != 'passed':
        return
    selected = [row['operation'] for row in trial if row['event'] == 'cooldown_run_selected']
    resumed = selected[-1] if selected else next(row['operation'] for row in trial if row['event'] == 'a_resumed')
    resumed_at = authentic(resumed)
    if resumed.get('event') != 'runner.operation.created' or resumed.get('kind') != 'run.start' or \
            json.loads(resumed.get('executionContextKey', '[]'))[2:] != [ids['A']] or \
            resumed_at <= admitted:
        raise AssertionError('Cooldown requires an actual A resumption after C admission')
    if cooldown_ms not in (30_000, 90_000) or cooldown['cooldown_end_ms'] != requested + cooldown_ms:
        raise AssertionError('Cooldown must use the actual native preemption time and declared duration')
    for row, suffix, base in zip(cooldown['priority_events'], 'AB', (0, 100), strict=True):
        priority(row, suffix, base)
    boundaries = cooldown['tool_boundaries']
    if len(boundaries) != 2 or len({row.get('callId') for row in boundaries}) != 2:
        raise AssertionError('Cooldown witness requires two distinct native tool returns')
    since = max(resumed_at + 5_000, *(stamp(row) for row in cooldown['priority_events']))
    for row in boundaries:
        observed = authentic(row)
        if row.get('operationId') != resumed['operationId'] or row.get('boundary') != 'tool.returned' or \
                row.get('toolName') != 'bash' or row.get('isError') or not since <= observed < requested + cooldown_ms:
            raise AssertionError('Cooldown witness is outside the eligible native safe-boundary window')
    last = max(stamp(row) for row in boundaries)
    no_other_admission(last, 'B')
    a_resumptions = {row['operationId'] for row in records if row.get('event') == 'runner.operation.created' and
                     json.loads(row.get('executionContextKey', '[]'))[2:] == [ids['A']] and stamp(row) > requested}
    if any(row.get('event') == 'task_scheduling.preempt_requested' and
           row.get('operation_id') in a_resumptions and stamp(row) < requested + cooldown_ms for row in records):
        raise AssertionError('Actual native log contradicts the cooldown protection claim')


def snapshot_files(state, task, label):
    candidates = [path for path in (state / 'task-workspaces').rglob(label + '/events.tsv')
                  if task['id'] in path.parts]
    if len(candidates) != 1:
        raise AssertionError('Expected one actual authoritative Task artifact directory')
    directory = candidates[0].parent
    result = {}
    for path in sorted(directory.iterdir()):
        if path.is_symlink() or not path.is_file():
            raise AssertionError('Workload artifacts must be owned regular files')
        result[path.name] = {'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                             'bytes': path.stat().st_size, 'mtime_ns': path.stat().st_mtime_ns}
    if not {'events.tsv', 'result.txt'} <= result.keys():
        raise AssertionError('Completed real workload artifacts are missing')
    return result


def only_tasks(client, label):
    tasks = client.tasks(label)
    if len(tasks) != 3 or {task['title'] for task in tasks} != {f'{label}-{suffix}' for suffix in 'ABC'}:
        raise AssertionError('Expected exactly three existing native Tasks with this label')
    if any(task['task_execution']['status'] in ('failed', 'canceled') for task in tasks):
        raise AssertionError('Real Task failed; retain the failure without repairing state or files')
    return {task['title'][-1]: task for task in tasks}


def completed(tasks):
    return all(task['task_execution']['status'] == 'idle' and not task['task_execution'].get('pending_control')
               for task in tasks.values())


def wait_for(predicate, deadline, description, interval=0.5):
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    raise TimeoutError(description + '; no Task is canceled or automatically retried')


def collector(args, trial, output, preemption):
    command = [sys.executable, str(HERE / 'collect-runtime-proof.py'), '--trial', str(trial),
               '--logs', str(args.logs), '--requests', str(args.requests),
               '--computer-state', str(args.computer_state), '--output', str(output)]
    if preemption:
        command.append('--require-preemption')
    subprocess.run(command, check=True)
    proof = json.loads(output.read_text())
    if proof['status'] != 'passed':
        raise AssertionError('Native collector did not verify this workload')
    return proof


def duplicate(args, client, events, emit, result):
    # Re-run the strict evidence reader against actual native events, Sessions
    # and files. An unverified final JSON or an idle API row is insufficient.
    proof = collector(args, args.source_trial, args.output / 'source-proof.json', False)
    label = proof['label']
    tasks = only_tasks(client, label)
    if not completed(tasks) or {suffix: task['id'] for suffix, task in tasks.items()} != {
            suffix: task['id'] for suffix, task in proof['tasks'].items()}:
        raise AssertionError('Source proof must match the completed native Tasks in this exact Room')
    task = tasks['C']
    before = client.call('GET', f"/v0/work-items/{task['id']}")
    files = snapshot_files(args.computer_state, task, task['title'])
    operations = [row['operationId'] for row in events.operations(task['id'])]
    key = str(uuid.uuid4())
    reason = f'{label}: duplicate scheduling delivery {key}'
    metadata = dict(before.get('scheduling') or {})
    priority = 11 if metadata.get('base_priority') != 11 else 12
    metadata.update(base_priority=priority, reason=reason)
    for field in ('importance', 'urgency', 'event_impact', 'dependency_impact'):
        metadata[field] = priority
    payload = {'expected_version': before['version'], 'scheduling': metadata}
    first = client.call('PATCH', f"/v0/work-items/{task['id']}", payload, key=key)
    second = client.call('PATCH', f"/v0/work-items/{task['id']}", payload, key=key)
    emit('duplicate_policy_delivered', task_id=task['id'], idempotency_key=key,
         payload=payload, first=native.compact(first), replay=native.compact(second))
    if first != second or first['version'] != before['version'] + 1:
        raise AssertionError('Exact duplicate delivery must replay the original single-version mutation')
    until = time.monotonic() + args.observation_seconds
    samples = 0
    while time.monotonic() < until:
        after = client.call('GET', f"/v0/work-items/{task['id']}")
        if after['version'] != first['version'] or after['task_execution']['status'] != 'idle':
            raise AssertionError('Duplicate policy delivery changed execution or incremented the version twice')
        if [row['operationId'] for row in events.operations(task['id'])] != operations:
            raise AssertionError('Duplicate policy delivery admitted a new Task Operation')
        if snapshot_files(args.computer_state, task, task['title']) != files:
            raise AssertionError('Completed Task effects changed after duplicate scheduling delivery')
        samples += 1
        time.sleep(1)
    history = after.get('scheduling_history', [])
    if sum(row.get('new', {}).get('reason') == reason for row in history) != 1:
        raise AssertionError('Expected exactly one new authenticated scheduling audit event')
    current = only_tasks(client, label)
    if not completed(current) or {suffix: item['id'] for suffix, item in current.items()} != {
            suffix: item['id'] for suffix, item in tasks.items()}:
        raise AssertionError('Duplicate policy delivery created or restarted a workload Task')
    emit('duplicate_policy_verified', task=native.compact(after), observed_samples=samples,
         observation_seconds=args.observation_seconds, artifact_snapshot=files, operation_ids=operations,
         workload_task_ids={suffix: item['id'] for suffix, item in current.items()})
    result.update(label=label, status='passed', scenarios={'6': {'status': 'passed',
        'scope': 'Exact public PATCH replay on an already completed real Task; no second Task execution',
        'samples': samples, 'observation_seconds': args.observation_seconds}},
        task_ids={suffix: task['id'] for suffix, task in tasks.items()})


def priority_transitions(args, client, runtime, events, emit, result, deadline):
    label = args.label
    if client.tasks(label):
        raise AssertionError('Label already exists; rerunning must never create duplicate Tasks')
    runtime = benchmark.create_trial_room(client, label, runtime)
    emit('fresh_room_created', room_id=client.identity['room_id'])
    result['room_id'] = client.identity['room_id']
    manifest = args.account.resolve().parent / (label + '-input.json')
    if manifest.exists():
        raise AssertionError('Input manifest already exists for this fresh label')
    prompt = native.preparation(label, args.steps, manifest)
    emit('human_creation_message', response=client.message(prompt), steps=args.steps,
         prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest())

    def created():
        tasks = client.tasks(label)
        if len(tasks) > 3 or any(task['title'] not in {f'{label}-{s}' for s in 'ABC'} for task in tasks):
            raise AssertionError('Meta created an unexpected Task identity')
        if tasks:
            # Each observed Task can start immediately. Publish only actual
            # creation IDs as input, atomically, without inventing execution.
            pending = manifest.with_suffix('.pending.json')
            native.workload_manifest(tasks, client.identity, runtime, pending, args.steps)
            os.replace(pending, manifest)
        return only_tasks(client, label) if len(tasks) == 3 else None

    tasks = wait_for(created, deadline, 'Meta did not create the exact workload')
    emit('input_manifest_prepared', sha256=hashlib.sha256(manifest.read_bytes()).hexdigest(),
         kind='test_input_not_execution_state')
    ids = {suffix: task['id'] for suffix, task in tasks.items()}
    result['task_ids'] = ids

    def change(suffix, priority, phase):
        requested = native.now()
        response = client.schedule(ids[suffix], priority, f'{label}: {phase}')
        emit('priority_event', phase=phase, suffix=suffix, task_id=ids[suffix], priority=priority,
             requested_at_ms=requested, committed_at_ms=native.now(),
             before=native.compact(response['before']), after=native.compact(response['after']))
        return requested

    for suffix, priority in {'A': 50, 'B': 45, 'C': 10}.items():
        change(suffix, priority, 'initial')
    emit('prepared', tasks=[native.compact(task) for task in only_tasks(client, label).values()])
    a_directory = Path(json.loads(manifest.read_text())['tasks'][f'{label}-A']['canonical_directory']) / f'{label}-A'
    wait_for(lambda: (a_directory / 'stage-1.txt').is_file() and events.operations(ids['A']),
             deadline, 'A did not produce its first real stage')
    original = events.operations(ids['A'])[0]
    if events.released(original) or events.operations(ids['B']) or events.operations(ids['C']):
        raise AssertionError('Initial trigger requires A executing while B and C remain queued')
    emit('trigger_condition_verified', operation_id=original['operationId'],
         first_stage_sha256=hashlib.sha256((a_directory / 'stage-1.txt').read_bytes()).hexdigest())
    boosted = change('A', 100, 'running_A_boost')
    boosted_event = wait_for(lambda: events.changed(ids['A'], boosted, 100), deadline, 'A boost was not consumed')
    b_boost = change('B', 70, 'queued_B_boost')
    c_boost = change('C', 90, 'queued_C_boost')
    b_event = wait_for(lambda: events.changed(ids['B'], b_boost, 70), deadline, 'B boost was not consumed')
    c_event = wait_for(lambda: events.changed(ids['C'], c_boost, 90), deadline, 'C boost was not consumed')
    witnessed_at = max(stamp(row) for row in (boosted_event, b_event, c_event))

    def protected():
        if events.released(original) or events.operations(ids['B']) or events.operations(ids['C']):
            raise AssertionError('A must remain active while its effective score exceeds both queued Tasks')
        return events.tools(original, witnessed_at)

    tools = wait_for(protected, deadline, 'No actual successful A tool after all priority updates')
    emit('running_boost_protected', operation_id=original['operationId'],
         priority_events=[boosted_event, b_event, c_event], tool_boundary=tools[0])
    result['scenarios']['2'] = {'status': 'passed',
        'scope': 'Running A boost preserves execution across a real successful tool; queued B/C boosts are consumed'}
    b_lower = change('B', 0, 'queued_B_demotion')
    b_lower_event = wait_for(lambda: events.changed(ids['B'], b_lower, 0), deadline, 'B demotion was not consumed')
    a_lower = change('A', 10, 'running_A_demotion')
    a_lower_event = wait_for(lambda: events.changed(ids['A'], a_lower, 10), deadline, 'A demotion was not consumed')

    def preemption():
        return next((row for row in events.refresh() if row.get('event') == 'task_scheduling.preempt_requested' and
                     row.get('operation_id') == original['operationId'] and stamp(row) >= a_lower), None)

    preempt = wait_for(preemption, deadline, 'Demoted A did not reach an eligible safe-point preemption')
    c_operation = wait_for(lambda: events.operations(ids['C']), deadline, 'C was not admitted after preemption')[0]
    release = events.released(original)
    if not release or release.get('outcome') != 'operation.cancelled' or stamp(release) > stamp(c_operation):
        raise AssertionError('Native A cancellation release must precede C admission')
    emit('demotion_preempted', priority_events=[b_lower_event, a_lower_event],
         preemption=preempt, release=release, admitted=c_operation)
    # Prefer the same A Session next. The 9-point A/C score difference stays
    # below the default threshold and cannot cause a cost-policy C preemption.
    change('A', 100, 'resume_A_after_C')
    resumed = wait_for(lambda: [row for row in events.operations(ids['A']) if row['operationId'] != original['operationId']],
                       deadline, 'A did not resume after C')[0]
    emit('a_resumed', operation=resumed)
    cooldown_ms = result['configuration'].get('cooldown_ms', 30_000)
    cooldown_end = stamp(preempt) + cooldown_ms
    if cooldown_ms == 90_000:
        # The native completion callback may briefly interrupt the first A
        # resumption. Leave A high/B low until a real resumed A has continued
        # beyond minimum-run and returned a tool. Never suppress the callback.
        while native.now() < cooldown_end - 8_000 and time.monotonic() < deadline:
            candidates = [row for row in events.operations(ids['A']) if row['operationId'] != original['operationId'] and
                          not events.released(row)]
            if candidates:
                resumed = candidates[-1]
                if native.now() - stamp(resumed) >= 5_000 and events.tools(resumed):
                    emit('cooldown_run_selected', operation=resumed, stable_for_ms=native.now() - stamp(resumed))
                    break
            if events.operations(ids['B']):
                break
            time.sleep(0.25)
    result['scenarios']['3'] = {'status': 'pending_strict_collector',
        'scope': 'Queued B demotion is consumed; running A demotion yields to C after native lease release'}
    remaining = cooldown_end - native.now()
    cooldown = {'status': 'inconclusive', 'remaining_at_resume_ms': remaining,
                'cooldown_ms': cooldown_ms,
                'reason': 'Not enough observed safe boundaries inside the declared cooldown'}
    if remaining >= 8_000 and not events.released(resumed) and not events.operations(ids['B']):
        a_again = change('A', 0, 'cooldown_A_demotion')
        b_again = change('B', 100, 'cooldown_B_boost')
        observe_after = max(a_again, b_again, stamp(resumed) + 5_000)
        witnessed = []
        while native.now() < cooldown_end and time.monotonic() < deadline:
            active = events.refresh()
            if any(row.get('event') == 'task_scheduling.preempt_requested' and
                   row.get('operation_id') == resumed['operationId'] and stamp(row) < cooldown_end for row in active):
                raise AssertionError('A was cost-policy preempted before its cooldown expired')
            a_seen, b_seen = events.changed(ids['A'], a_again, 0), events.changed(ids['B'], b_again, 100)
            if a_seen and b_seen:
                observe_after = max(observe_after, stamp(a_seen), stamp(b_seen))
                witnessed = [row for row in events.tools(resumed, observe_after) if stamp(row) < cooldown_end]
            if len(witnessed) >= 2:
                if events.released(resumed) or events.operations(ids['B']):
                    break
                cooldown = {'status': 'passed', 'remaining_at_resume_ms': remaining,
                    'cooldown_ms': cooldown_ms, 'operation_id': resumed['operationId'],
                    'scope': 'Both new priorities consumed, resumed minimum-run elapsed, two actual A bash returns with B still queued',
                    'cooldown_end_ms': cooldown_end, 'tool_boundaries': witnessed[:2],
                    'priority_events': [a_seen, b_seen]}
                break
            if events.released(resumed):
                break
            time.sleep(0.25)
        # Restore the controlled completion order through the same public API;
        # no cancel/restart, synthetic resume, or manual artifact repair.
        change('A', 100, 'finish_A_after_cooldown_observation')
        change('B', 20, 'finish_B_after_A')
    emit('cooldown_observation', **cooldown)
    result['scenarios']['7'] = cooldown

    def finished():
        current = only_tasks(client, label)
        emit('task_states', tasks=[native.compact(task) for task in current.values()])
        return current if completed(current) else None

    wait_for(finished, deadline, 'Tasks exceeded the bounded edge-case run', interval=5)
    emit('post_trial_quiescence_verified', **benchmark.verify_idle(
        REPO, client, args.computer.resolve(), args.logs, result['configuration']))
    proof = collector(args, args.output / 'trial.ndjson', args.output / 'proof.json', True)
    if proof['tasks']['A']['id'] != ids['A']:
        raise AssertionError('Strict proof refers to a different Task identity')
    validate_transitions(benchmark.read_rows(args.output / 'trial.ndjson'), events.refresh(), ids, cooldown_ms)
    if cooldown['status'] == 'passed' and proof['operations'][resumed['operationId']]['session_ref_sha256'] != \
            proof['operations'][original['operationId']]['session_ref_sha256']:
        raise AssertionError('Cooldown observation must remain in the original actual A Runtime Session')
    result['scenarios']['3']['status'] = 'passed'
    result['scenarios']['5'] = tool_safety(proof, events.refresh())
    if args.metrics_url:
        result['scenarios']['8'] = resource_failure(proof, events.refresh())
    result['status'] = 'passed' if cooldown['status'] == 'passed' else 'partial'
    result['native_proof'] = 'proof.json'


def verify(args):
    result = json.loads((args.output / 'result.json').read_text())
    trial = args.output / 'trial.ndjson'
    rows = benchmark.read_rows(trial)
    if result['scenario'] == 'priority-transitions':
        proof = collector(args, trial, args.output / 'reverified-proof.json', True)
        if {key: value['id'] for key, value in proof['tasks'].items()} != result['task_ids']:
            raise AssertionError('Evidence Task identities differ')
        if not any(row['event'] == 'running_boost_protected' for row in rows) or not any(
                row['event'] == 'demotion_preempted' for row in rows):
            raise AssertionError('Required observed transitions are missing')
        validate_transitions(rows, Events(args.logs).refresh(), result['task_ids'],
                             result['configuration'].get('cooldown_ms', 30_000))
        if result['configuration'].get('resource_metric_mode') == 'declared_http_501_failure':
            resource_failure(proof, Events(args.logs).refresh())
    else:
        proof = collector(args, args.source_trial, args.output / 'reverified-source-proof.json', False)
        delivery = next(row for row in rows if row['event'] == 'duplicate_policy_delivered')
        observation = next(row for row in rows if row['event'] == 'duplicate_policy_verified')
        if delivery['first'] != delivery['replay'] or delivery['first']['version'] != delivery['payload']['expected_version'] + 1:
            raise AssertionError('Duplicate receipt evidence is inconsistent')
        task = proof['tasks']['C']
        if task['id'] != delivery['task_id'] or snapshot_files(args.computer_state, task, task['title']) != observation['artifact_snapshot']:
            raise AssertionError('Actual completed Task files differ from the no-rerun observation')
        admissions = [row['operationId'] for row in Events(args.logs).operations(task['id'])]
        if admissions != observation['operation_ids']:
            raise AssertionError('Task has a new native Operation since the duplicate-delivery observation')
    print(json.dumps({'status': 'reverified', 'scenario_status': result['status'], 'output': str(args.output)}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['plan', 'run', 'verify', 'tool-safety'])
    parser.add_argument('--scenario', choices=['duplicate', 'priority-transitions'])
    parser.add_argument('--output', type=Path, required=True)
    for name in ('account', 'runtime-config', 'stack', 'computer', 'computer-state', 'logs', 'requests', 'source-trial'):
        parser.add_argument('--' + name, type=Path)
    parser.add_argument('--label')
    parser.add_argument('--metrics-url', help='Explicit owned-Agent experiment using the real local HTTP501 metrics endpoint')
    parser.add_argument('--cooldown-ms', type=int, choices=[30_000, 90_000], default=30_000,
                        help='Must match the actual owned Agent policy;90s is a separate configured-behavior proof')
    parser.add_argument('--steps', type=int, default=16)
    parser.add_argument('--timeout', type=int, default=1800)
    parser.add_argument('--observation-seconds', type=int, default=15)
    args = parser.parse_args()
    if args.action == 'plan':
        write_json(args.output, {'status': 'planned_not_executed', 'max_parallel_model_requests': 1,
            'scenarios': {'2': 'Raise running A and queued B/C; verify consumed scores and continued native tool execution',
                          '3': 'Lower queued B and running A; verify actual preemption, lease release, C admission, same-Session A resume',
                          '6': 'Replay one exact public policy request on a collector-proven completed Task; verify one audit/version and no new effects',
                          '7': 'Attempt two safe-boundary witnesses after resumed minimum-run and within the actual cooldown; otherwise inconclusive'},
            'not_covered': {'4': 'Ample multi-slot capacity is incompatible with the authorized one-request ceiling',
                            '8': 'Metrics endpoint failure/fallback needs a separate declared service configuration',
                            '9': 'Feature-off behavior belongs to the independent native benchmark strategy'},
            'execution': 'Run only after the owned P0 and explicit inference-budget handoff; no restarts or automatic retries'})
        print(json.dumps({'status': 'planned_not_executed', 'output': str(args.output)}))
        return
    for name in ('logs', 'requests', 'computer_state'):
        if getattr(args, name) is None:
            parser.error('--' + name.replace('_', '-') + ' is required')
    if args.action == 'tool-safety':
        if not args.source_trial:
            parser.error('--source-trial is required')
        args.output.mkdir(parents=True, exist_ok=False)
        proof = collector(args, args.source_trial, args.output / 'source-proof.json', True)
        observation = tool_safety(proof, Events(args.logs).refresh())
        write_json(args.output / 'tool-safety.json', observation)
        print(json.dumps({'scenario': '5', 'status': observation['status'], 'output': str(args.output)}))
        return
    if args.action == 'verify':
        if json.loads((args.output / 'result.json').read_text())['scenario'] == 'duplicate' and not args.source_trial:
            parser.error('--source-trial is required to reverify duplicate delivery')
        verify(args)
        return
    for name in ('scenario', 'account', 'runtime_config', 'stack', 'computer'):
        if getattr(args, name) is None:
            parser.error('--' + name.replace('_', '-') + ' is required for a live run')
    if not 6 <= args.steps <= 20 or not 60 <= args.timeout <= 3600 or not 10 <= args.observation_seconds <= 60:
        parser.error('Use 6..20 A stages, timeout 60..3600s, observation 10..60s')
    if args.scenario == 'duplicate' and not args.source_trial:
        parser.error('--source-trial is required for collector-proven completed Tasks')
    if args.scenario == 'priority-transitions' and (not args.label or not args.label.startswith('DYNAMIC-E2E-') or
                                                   not args.label.replace('-', '').isalnum()):
        parser.error('--label must be a fresh DYNAMIC-E2E- alphanumeric label')
    configuration = verify_configuration(args.stack.resolve(), args.metrics_url, args.cooldown_ms)
    client = native.Client(json.loads(args.account.read_text()))
    runtime = json.loads(args.runtime_config.read_text())
    if Path(runtime['computer_state_directory']).resolve() != args.computer_state.resolve() or \
            runtime['agent_actor_id'] != client.identity['agent_actor_id']:
        raise ValueError('Use this owned Computer state and the actual authenticated Agent')
    idle = benchmark.verify_idle(REPO, client, args.computer.resolve(), args.logs, configuration)
    args.output.mkdir(parents=True, exist_ok=False)
    trial = args.output / 'trial.ndjson'

    def emit(event, **values):
        row = {'event': event, 'at_ms': native.now(), 'label': args.label, **values}
        with trial.open('a') as stream:
            stream.write(json.dumps(row, ensure_ascii=False) + '\n')
        print(json.dumps({'event': event, 'scenario': args.scenario}), flush=True)

    result = {'status': 'running', 'scenario': args.scenario, 'label': args.label,
              'configuration': configuration, 'scenarios': {}}
    emit('quiescence_verified', **idle)
    emit('edge_configuration', configuration=configuration)
    try:
        events = Events(args.logs)
        if args.scenario == 'duplicate':
            duplicate(args, client, events, emit, result)
        else:
            priority_transitions(args, client, runtime, events, emit, result, time.monotonic() + args.timeout)
    except Exception as error:
        result.update(status='failed', failure=f'{type(error).__name__}: {error}')
        raise
    finally:
        write_json(args.output / 'result.json', result)
        print(json.dumps({'status': result['status'], 'scenario': args.scenario, 'output': str(args.output)}))


if __name__ == '__main__':
    main()
