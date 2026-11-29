#!/usr/bin/env python3
"""Drive bounded real Tasks through authenticated public APIs; never seed execution state.

Private account configuration is supplied separately. Evidence contains only the
synthetic workload, public Task IDs, scheduling metadata, and observed states.
"""
import argparse
import hashlib
import http.cookiejar
import json
import os
import shlex
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request
import uuid
from pathlib import Path


class Client:
    def __init__(self, account):
        self.account = account
        self.cookies = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPCookieProcessor(self.cookies))
        self.call('POST', '/v0/auth/login', {
            'identifier': account['identifier'], 'password': account['password']})
        self.identity = self.call('GET', f"/v0/tenants/{account['tenant_id']}/another-me")
        if account.get('room_id'):
            self.identity['room_id'] = account['room_id']

    def call(self, method, path, body=None, key=None):
        headers = {'Content-Type': 'application/json'}
        if method not in ('GET', 'HEAD'):
            headers['Idempotency-Key'] = key or str(uuid.uuid4())
        request = urllib.request.Request(self.account['base_url'] + path,
            method=method, headers=headers,
            data=None if body is None else json.dumps(body).encode())
        with self.opener.open(request, timeout=30) as response:
            return json.load(response)

    def message(self, text):
        return self.call('POST', f"/v0/rooms/{self.identity['room_id']}/messages", {
            'raw_message': '@Linger ' + text, 'segments': [
                {'type': 'reference', 'content': '@Linger', 'target': self.identity['agent_actor_id'], 'target_type': 'agent'},
                {'type': 'text', 'content': ' ' + text}]})

    def tasks(self, label):
        query = urllib.parse.urlencode({'kind': 'task', 'limit': 100,
            'origin_room_id': self.identity['room_id']})
        page = self.call('GET', f"/v0/tenants/{self.account['tenant_id']}/work-items?{query}")
        return [item for item in page['items'] if item['title'].startswith(label)]

    def schedule(self, task_id, priority, reason):
        item = self.call('GET', f'/v0/work-items/{task_id}')
        metadata = {'base_priority': priority, 'reason': reason}
        for name in ('importance', 'urgency', 'event_impact', 'dependency_impact'):
            metadata[name] = priority
        # No hard override: later human chat may update the same existing task.
        result = self.call('PATCH', f'/v0/work-items/{task_id}', {
            'expected_version': item['version'], 'scheduling': metadata})
        return {'before': item, 'after': result, 'observed_at_ms': now()}


def now():
    return time.time_ns() // 1_000_000


def compact(item):
    return {key: item.get(key) for key in ('id', 'title', 'version', 'state',
        'task_execution', 'scheduling', 'scheduling_history', 'work_room_id', 'created_at')}


def preparation(label, steps, manifest=None):
    instructions = []
    for suffix, count in [('A', steps), ('B', 2), ('C', 1)]:
        name = f'{label}-{suffix}'
        requirement = (
            f'Local proof {name}. Inside your EXISTING task playground create directory {name}; '
            'never create a workitem_* directory. '
            f'Do {count} stages, each in a SEPARATE bash tool call after reading the prior result; '
            f'never combine stages or delegate. After setup use cd ./playground/*/{name} '
            'in every bash call (the label is unique), then set -e. Each stage N: sleep 3 seconds, '
            'write one original scheduling sentence to stage-N.txt, print its sha256, and ONLY '
            'AFTER both succeed append N and UTC timestamp to events.tsv. On resume inspect '
            'events.tsv and skip its completed stages; never erase or deduplicate its lines. '
            'Finally write result.txt with COMPLETE, this proof name, '
            'ordered stage filenames and hashes. Report absolute directory path and result hash. '
            'Local files only; no network, external writes or further questions.'
        )
        if manifest is not None:
            helper = Path(__file__).with_name('workload-step.py').resolve()
            command = ('python3 ' + shlex.quote(str(helper)) + ' --manifest ' +
                       shlex.quote(str(Path(manifest).resolve())) + ' --label ' + shlex.quote(name))
            requirement = (
                f'Real local workload {name}, {count} stages. Use ONLY the bash tool to run '
                f'{command} --sentence "ONE ORIGINAL SENTENCE ABOUT SCHEDULING". '
                'Generate a new sentence each time. Make exactly ONE shell call per model turn; '
                'read its JSON before the next call. Repeat until completed is true, then end '
                'with a short private report. The helper performs real scoped file operations '
                'and counts stages; do not recreate its logic, type Task IDs, edit any files '
                'directly, combine calls in a loop, or delegate. Do not use computer.ui_exec. '
                'The manifest is authorized test input, not credentials. '
                'If any tool fails, stop and report the failure instead of repairing files.'
            )
        instructions.append({'name': name, 'requirement': requirement})
    return (
        'Please execute this authorized local scheduling validation. Create exactly these three '
        'independent existing Tasks NOW through teamhub task create, in A, B, C order, '
        'using one bash invocation containing the three sequential CLI commands. '
        'Do not do their work yourself, do not wait for a Task to finish before creating the next, '
        'and do not request approval. Pass each requirement unchanged and use each exact name. '
        'After creation, send the three Task IDs with teamhub message send and end your turn; '
        'When a private Task report arrives later, acknowledge it with one short shell '
        'teamhub message send --content command only. Do not read, copy, rewrite, attach or '
        'publish any Task files; the verifier reads them independently. '
        'do not poll or send additional instructions. Execute these actual shell commands '
        'using the bash tool (do not merely return a JavaScript object describing them):\n' +
        '\n'.join('teamhub task create --name ' + shlex.quote(task['name']) +
                  ' --requirement ' + shlex.quote(task['requirement']) for task in instructions)
    )


def workload_manifest(tasks, identity, runtime, path, steps):
    """Prepare identity/paths as inputs only, from genuine Task creation responses."""
    if identity['room_id'] != runtime['room_id']:
        raise ValueError('The runtime fixture must name this exact native Room')
    state = Path(runtime['computer_state_directory']).resolve()
    segment = lambda value: hashlib.sha256(value.encode()).hexdigest()[:48]
    data = {'version': 1, 'tasks': {}}
    for task in tasks:
        context = json.dumps(['alter_ego', runtime['agent_id'], task['id']], separators=(',', ':'))
        directory = hashlib.sha256(context.encode()).hexdigest()[:32]
        root = state / 'task-workspaces' / 'tenants' / segment(task['tenant_id']) / 'agents' / segment(runtime['agent_id']) / 'rooms' / segment(identity['room_id']) / 'tasks' / task['id']
        data['tasks'][task['title']] = {'task_id': task['id'], 'steps': {'A': steps, 'B': 2, 'C': 1}[task['title'][-1]],
            'context_directory': str(state / 'context-views' / directory / 'workspace'),
            'canonical_directory': str(root)}
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, prefix=path.name + '.', delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(json.dumps(data, indent=2) + '\n')
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--account', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--label', required=True)
    parser.add_argument('--action', choices=['prepare', 'inspect', 'promote', 'semantic-promote', 'wait'], required=True)
    parser.add_argument('--steps', type=int, default=10)
    parser.add_argument('--timeout', type=int, default=600)
    parser.add_argument('--computer-state', type=Path)
    parser.add_argument('--logs', type=Path)
    parser.add_argument('--runtime-config', type=Path,
                        help='Use the bounded native shell workload with this private real Computer configuration')
    parser.add_argument('--model-url', default='http://127.0.0.1:28031/v1')
    args = parser.parse_args()
    if not args.label.startswith(('DYNAMIC-E2E-', 'DYNAMIC-BENCH-')) or not args.label.replace('-', '').isalnum():
        raise ValueError('Use an alphanumeric synthetic evidence label')
    if not 2 <= args.steps <= 20:
        raise ValueError('Bound stages from 2 to 20')
    client = Client(json.loads(args.account.read_text()))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    def emit(event, **values):
        row = {'event': event, 'at_ms': now(), 'label': args.label, **values}
        with args.output.open('a') as stream:
            stream.write(json.dumps(row, ensure_ascii=False) + '\n')
        print(json.dumps(row, ensure_ascii=False), flush=True)
    if args.action == 'prepare':
        if client.tasks(args.label):
            raise RuntimeError('Label already exists; never create duplicate proof Tasks')
        manifest = args.account.parent / (args.label + '-input.json') if args.runtime_config else None
        prompt = preparation(args.label, args.steps, manifest)
        emit('human_creation_message', response=client.message(prompt),
             prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest(), steps=args.steps)
        deadline = time.monotonic() + args.timeout
        while time.monotonic() < deadline:
            tasks = client.tasks(args.label)
            if manifest is not None and tasks:
                workload_manifest(tasks, client.identity,
                    json.loads(args.runtime_config.read_text()), manifest, args.steps)
            if len(tasks) == 3:
                break
            if len(tasks) > 3:
                raise AssertionError('Duplicate Tasks created')
            time.sleep(.5)
        else:
            raise TimeoutError('Native Meta did not create three Tasks before deadline')
        assert {t['title'] for t in tasks} == {f'{args.label}-{s}' for s in 'ABC'}
        if manifest is not None:
            digest = workload_manifest(tasks, client.identity,
                json.loads(args.runtime_config.read_text()), manifest, args.steps)
            emit('input_manifest_prepared', sha256=digest, kind='test_input_not_execution_state')
        for task in tasks:
            suffix = task['title'][-1]
            change = client.schedule(task['id'], {'A': 50, 'B': 45, 'C': 10}[suffix],
                f'{args.label}: controlled initial workload priority')
            emit('initial_scheduling', task_id=task['id'], suffix=suffix,
                 before=compact(change['before']), after=compact(change['after']))
        emit('prepared', tasks=[compact(t) for t in client.tasks(args.label)])
    elif args.action in ('promote', 'semantic-promote'):
        tasks = client.tasks(args.label)
        matches = [t for t in tasks if t['title'] == args.label + '-C']
        assert len(tasks) == 3 and len(matches) == 1
        task = matches[0]
        assert task['task_execution']['status'] == 'running', 'C must already be unfinished'
        if args.computer_state is None or args.logs is None:
            raise ValueError('Promotion requires real Computer files and native logs')
        a_task = next(t for t in tasks if t['title'] == args.label + '-A')
        deadline = time.monotonic() + args.timeout
        while time.monotonic() < deadline:
            matches = [p for p in (args.computer_state / 'task-workspaces').rglob(
                args.label + '-A/stage-1.txt') if a_task['id'] in p.parts]
            if matches:
                break
            time.sleep(1)
        else:
            raise TimeoutError('A did not produce its first actual stage file')
        native = []
        for path in args.logs.rglob('*.ndjson'):
            native.extend(json.loads(line) for line in path.read_text().splitlines() if line.strip())
        for suffix in 'BC':
            pending = next(t for t in tasks if t['title'] == args.label + '-' + suffix)
            assert not any(e.get('event') == 'runner.operation.created' and pending['id'] in
                e.get('executionContextKey', '') for e in native), suffix + ' must still wait for native capacity'
        emit('trigger_condition_verified', a_task_id=a_task['id'],
             first_stage_sha256=hashlib.sha256(matches[0].read_bytes()).hexdigest(),
             waiting_task_ids=[t['id'] for t in tasks if t['id'] != a_task['id']])
        if args.action == 'semantic-promote':
            instruction = f'\u4e4b\u524d\u7684 Task C（{args.label}-C）\u7a81\u7136\u53d8\u5f97\u5f88\u7d27\u6025，\u5148\u5b8c\u6210\u5b83，\u5176\u4ed6\u4efb\u52a1\u7a0d\u540e\u7ee7\u7eed。'
            event_id = args.label + '-semantic-promotion'
            before = client.call('GET', f"/v0/work-items/{task['id']}")
            emit('human_semantic_instruction', instruction=instruction, event_id=event_id,
                 entry='existing_authenticated_human_semantic_cli')
            cookie = next(c.value for c in client.cookies if c.name == 'teamhub_session')
            # The cookie exists only in an owner-only temporary file next to
            # the private account, never alongside public evidence.
            with tempfile.NamedTemporaryFile(mode='w', dir=args.account.parent, prefix='semantic-cookie-') as stream:
                stream.write(cookie)
                stream.flush()
                command = ['python3', str(Path(__file__).with_name('semantic-control.py')),
                    '--teamhub', client.account['base_url'], '--tenant', client.account['tenant_id'],
                    '--room-id', client.identity['room_id'],
                    '--cookie-file', stream.name, '--event-id', event_id, '--instruction', instruction,
                    '--task-id', task['id'], '--model-url', args.model_url,
                    '--proposal-file', str(args.account.parent / (args.label + '-proposal.json')), '--apply']
                result = subprocess.run(command, capture_output=True, text=True, timeout=240)
                if result.returncode:
                    emit('semantic_rejected', exit_code=result.returncode, explanation=result.stderr[:1000])
                    raise RuntimeError('Semantic controller rejected the instruction; retained decision is not a mutation')
            proposal = json.loads(result.stdout)
            assert proposal['applied'] and proposal['task_id'] == task['id']
            after = client.call('GET', f"/v0/work-items/{task['id']}")
            emit('priority_event', task_id=task['id'], before=compact(before), after=compact(after),
                 acknowledged_at_ms=proposal['acknowledged_at_ms'], semantic=proposal)
        else:
            change = client.schedule(task['id'], 100,
                'Previously existing Task C became urgent; finish it first and resume other tasks afterwards')
            emit('priority_event', task_id=task['id'], before=compact(change['before']), after=compact(change['after']))
    else:
        deadline = time.monotonic() + (args.timeout if args.action == 'wait' else 0)
        previous = None
        while True:
            tasks = client.tasks(args.label)
            rows = [compact(t) for t in tasks]
            signature = json.dumps(rows, sort_keys=True)
            if signature != previous:
                emit('task_states', tasks=rows)
                previous = signature
            if args.action == 'inspect':
                break
            assert len(tasks) == 3, 'Exactly three existing Tasks required'
            statuses = [t['task_execution']['status'] for t in tasks]
            if any(s in ('failed', 'canceled') for s in statuses):
                raise AssertionError(f'Task failure observed: {statuses}')
            if all(s == 'idle' for s in statuses):
                emit('all_tasks_idle', task_ids=[t['id'] for t in tasks])
                break
            if time.monotonic() >= deadline:
                raise TimeoutError('Real Tasks remain unfinished')
            time.sleep(2)


if __name__ == '__main__':
    main()
