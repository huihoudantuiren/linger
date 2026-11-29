#!/usr/bin/env python3
"""Assert real task preemption from native state, deduplicated events and actual files.

This is an evidence reader, never an execution-state writer. Missing evidence
fails the proof; Runtime Session continuity is not an inference KV-cache claim.
"""
import argparse
import datetime
import hashlib
import json
import os
import re
from pathlib import Path


def rows(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def milliseconds(event):
    return int(datetime.datetime.fromisoformat(event['time'].replace('Z', '+00:00')).timestamp() * 1000)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--trial', type=Path, required=True)
    parser.add_argument('--logs', type=Path, required=True)
    parser.add_argument('--requests', type=Path, required=True)
    parser.add_argument('--computer-state', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--require-preemption', action='store_true')
    parser.add_argument('--private-session-map', type=Path,
                        help='Optional owner-only mapping of native Session IDs to public hashes')
    args = parser.parse_args()
    trial = rows(args.trial)
    label = trial[0]['label']
    states = [r for r in trial if r['event'] in ('task_states', 'prepared') and r.get('tasks')]
    if not states:
        raise AssertionError('No genuine Task state evidence')
    tasks = {t['title'][-1]: t for t in states[-1]['tasks']}
    proof = {'kind': 'real_linger_pi_local_llm', 'label': label, 'status': 'running',
             'checks': [], 'tasks': tasks, 'unavailable': ['kv_cache_restoration', 'recomputed_tokens'],
             'session_identifier_representation': 'sha256 of native Runtime session identifier'}
    def check(value, name):
        proof['checks'].append({'name': name, 'passed': bool(value)})
        if not value:
            raise AssertionError(name)
    try:
        check(len(states[-1]['tasks']) == 3 and set(tasks) == set('ABC') and
              {t['title'] for t in tasks.values()} == {f'{label}-{s}' for s in 'ABC'} and
              len({t['id'] for t in tasks.values()}) == 3,
              'three distinct existing native Tasks')
        check(all(t['task_execution']['status'] == 'idle' for t in tasks.values()),
              'all Tasks reached genuine idle state')
        logs = []
        for path in args.logs.rglob('*.ndjson'):
            logs.extend(rows(path))
        logs.sort(key=lambda row: row['time'])
        # Rotation can preserve the same line in a retained export; deduplicate
        # source events by the complete metadata row, never tool effects.
        logs = list({json.dumps(r, sort_keys=True): r for r in logs}.values())
        ids = {t['id']: suffix for suffix, t in tasks.items()}
        operations = {}
        for event in logs:
            if event.get('event') != 'runner.operation.created' or event.get('kind') != 'run.start':
                continue
            context = json.loads(event.get('executionContextKey', '[]'))
            if len(context) == 3 and context[0] == 'alter_ego' and context[2] in ids:
                operations[event['operationId']] = {'task': ids[context[2]],
                    'run_id': event['executionRunRef'], 'created_at_ms': milliseconds(event),
                    'context_key': context, 'boundaries': []}
        for event in logs:
            if event.get('event') == 'runner.operation.runtime_boundary' and event.get('operationId') in operations:
                operations[event['operationId']]['boundaries'].append(event)
        for operation in operations.values():
            finishes = [e for e in logs if e.get('event') == 'model_queue.finished' and
                e.get('key') == operation['run_id'] and milliseconds(e) >= operation['created_at_ms']]
            if finishes:
                operation['release'] = finishes[0]
            starts = [e for e in operation['boundaries'] if e['boundary'] == 'run.started']
            operation['session_ref_sha256'] = starts[0].get('sessionRefSha256') if starts else None
        proof['operations'] = operations
        check(bool(operations), 'native Task Operations were actually admitted')
        ordered_operations = sorted(operations.values(), key=lambda o: o['created_at_ms'])
        for previous, following in zip(ordered_operations, ordered_operations[1:]):
            check('release' in previous and milliseconds(previous['release']) <= following['created_at_ms'],
                  'native permit released before the next Task Operation was admitted')
        proof['serialization_scope'] = 'native Computer Operation leases and proxy HTTP requests; upstream GPU slot cancellation is not observed'
        sessions = {}
        for path in (args.computer_state / 'runtime-homes/pi').rglob('*.jsonl'):
            with path.open() as stream:
                header = json.loads(stream.readline())
            if header.get('type') == 'session' and isinstance(header.get('id'), str):
                digest = hashlib.sha256(header['id'].encode()).hexdigest()
                sessions.setdefault(digest, []).append({'native_session_id': header['id'],
                    'transcript_path': str(path.resolve()), 'created_at': header.get('timestamp')})
        used_sessions = {o['session_ref_sha256'] for o in operations.values()}
        check(None not in used_sessions and all(len(sessions.get(digest, [])) == 1 for digest in used_sessions),
              'every native Session hash matches one actual persisted Pi Session header')
        proof['persisted_session_hashes'] = sorted(used_sessions)
        if args.private_session_map:
            args.private_session_map.parent.mkdir(parents=True, exist_ok=True)
            descriptor = os.open(args.private_session_map, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            os.fchmod(descriptor, 0o600)
            with os.fdopen(descriptor, 'w') as stream:
                json.dump({digest: sessions[digest][0] for digest in used_sessions}, stream, indent=2)
        for suffix in 'ABC':
            check(any(o['task'] == suffix and any(b['boundary'] == 'tool.returned' and not b.get('isError')
                for b in o['boundaries']) for o in operations.values()), f'Task {suffix} returned a real successful tool')
        bash_calls = []
        for operation_id, operation in operations.items():
            called = {}
            for event in operation['boundaries']:
                if event['boundary'] == 'tool.called':
                    called[event['callId']] = event
                if event['boundary'] == 'tool.returned':
                    before = called.get(event['callId'])
                    check(before is not None and milliseconds(before) <= milliseconds(event),
                          'every observed tool return follows its native tool call')
                    if event.get('toolName') == 'bash' and not event.get('isError'):
                        bash_calls.append({'operation_id': operation_id, 'task': operation['task'],
                            'call_id': event['callId'], 'called_at_ms': milliseconds(before),
                            'returned_at_ms': milliseconds(event)})
        proof['successful_bash_calls'] = bash_calls
        events = [e for e in logs if e.get('event') == 'task_scheduling.preempt_requested' and
                  e.get('operation_id') in operations]
        proof['cost_aware_preemptions'] = events
        if args.require_preemption:
            selected = [e for e in events if operations[e['operation_id']]['task'] == 'A']
            check(bool(selected), 'cost policy selected running Task A')
            event = selected[0]
            original = operations[event['operation_id']]
            release = original.get('release', {})
            check(release.get('outcome') == 'operation.cancelled', 'native Computer acknowledged A cancellation before release')
            c_ops = [o for o in operations.values() if o['task'] == 'C']
            check(bool(c_ops), 'existing C actually entered native Runtime')
            c = c_ops[0]
            check(milliseconds(event) <= milliseconds(release) <= c['created_at_ms'],
                  'preemption request precedes confirmed release and C admission')
            resumptions = [o for o in operations.values() if o['task'] == 'A' and
                           o['created_at_ms'] > c['created_at_ms']]
            check(bool(resumptions), 'Task A automatically resumed after C admission')
            resumed = resumptions[0]
            check(original['session_ref_sha256'] and original['session_ref_sha256'] == resumed['session_ref_sha256'],
                  'A resumed the same native Runtime Session')
            check('release' in c and milliseconds(c['release']) <= resumed['created_at_ms'],
                  'C finished before A resumed')
            proof['timeline'] = {'preempt_requested_ms': milliseconds(event),
                'a_release_ms': milliseconds(release), 'c_admitted_ms': c['created_at_ms'],
                'c_released_ms': milliseconds(c['release']), 'a_resumed_ms': resumed['created_at_ms']}
        files = {}
        counts = {'A': next((r['steps'] for r in trial if r['event'] == 'human_creation_message'), None), 'B': 2, 'C': 1}
        for suffix in 'ABC':
            candidates = list((args.computer_state / 'task-workspaces').rglob(f'{label}-{suffix}/events.tsv'))
            # Only authoritative real task directories, never projected aliases.
            candidates = [p for p in candidates if tasks[suffix]['id'] in p.parts]
            check(len(candidates) == 1, f'one authoritative Task {suffix} effects log')
            root = candidates[0].parent
            check(not candidates[0].is_symlink(), f'Task {suffix} effects log is an owned regular file')
            lines = candidates[0].read_text().splitlines()
            indices = [int(re.match(r'\s*(\d+)', line).group(1)) for line in lines]
            check(indices == list(range(1, counts[suffix] + 1)), f'Task {suffix} stages ran exactly once in order')
            check((root / 'result.txt').is_file() and not (root / 'result.txt').is_symlink(),
                  f'Task {suffix} produced actual final artifact')
            expected_names = [f'stage-{index}.txt' for index in indices]
            actual_names = sorted((p.name for p in root.glob('stage-*.txt')), key=lambda name: int(name[6:-4]))
            check(actual_names == expected_names and all(not (root / name).is_symlink() and
                  (root / name).stat().st_size > 0 for name in expected_names),
                  f'Task {suffix} produced every expected nonempty stage artifact exactly once')
            stage_calls = []
            for name in expected_names:
                written_at_ms = (root / name).stat().st_mtime_ns // 1_000_000
                # Tool boundaries are observed by Agent Service after a local
                # transport hop. The workload sleeps before writing. Allow one
                # second after the return for timestamp observation, but never
                # attribute a prior stage to a later tool call's start.
                matches = [call for call in bash_calls if call['task'] == suffix and
                           call['called_at_ms'] <= written_at_ms <= call['returned_at_ms'] + 1000]
                check(len(matches) == 1, f'Task {suffix} {name} was written during one successful native bash call')
                stage_calls.append((matches[0]['operation_id'], matches[0]['call_id']))
            check(len(set(stage_calls)) == len(expected_names), f'Task {suffix} stages used separate native bash calls')
            result = (root / 'result.txt').read_text()
            check('COMPLETE' in result and f'{label}-{suffix}' in result,
                  f'Task {suffix} final artifact identifies the completed workload')
            check(all(name in result and hashlib.sha256((root / name).read_bytes()).hexdigest() in result
                      for name in expected_names), f'Task {suffix} final artifact contains actual stage filenames and hashes')
            check([result.index(name) for name in expected_names] == sorted(result.index(name) for name in expected_names),
                  f'Task {suffix} final artifact lists stages in execution order')
            files[suffix] = [{'name': p.name, 'bytes': p.stat().st_size,
                'sha256': hashlib.sha256(p.read_bytes()).hexdigest()} for p in sorted(root.iterdir()) if p.is_file() and not p.is_symlink()]
        proof['files'] = files
        requests = []
        controller_requests = []
        trial_start = min(row['at_ms'] for row in trial if 'at_ms' in row) if any('at_ms' in row for row in trial) else ordered_operations[0]['created_at_ms']
        trial_end = max(milliseconds(operation['release']) for operation in operations.values() if 'release' in operation)
        for request in rows(args.requests):
            if request.get('event') != 'finished' or not any(marker.startswith(label + '-') for marker in request.get('labels', [])):
                continue
            if request.get('caller_class') == 'semantic_controller':
                if trial_start <= request['started_at_ms'] <= trial_end:
                    controller_requests.append(request)
                continue
            # Meta history retains old labels across trials. A label alone cannot
            # attribute a later inference to this Task. Use actual Operation
            # admission/release intervals to exclude Meta and unrelated work.
            candidates = [(oid, operation) for oid, operation in operations.items() if 'release' in operation and
                operation['created_at_ms'] <= request['started_at_ms'] <= milliseconds(operation['release'])]
            if candidates:
                check(len(candidates) == 1, 'each measured Task model request belongs to one native Operation')
                oid, operation = candidates[0]
                requests.append({**request, 'operation_id': oid, 'task': operation['task'], 'run_id': operation['run_id']})
        check(bool(requests), 'real local model requests match workload identities and native Operation intervals')
        for suffix in 'ABC':
            check(any(r['task'] == suffix and r['outcome'] == 'completed' and r.get('returned_model') and
                      (r.get('usage') or {}).get('completion_tokens', 0) > 0 for r in requests),
                  f'Task {suffix} received measured real model output')
        proof['model_requests'] = requests
        proof['controller_requests'] = controller_requests
        proof['status'] = 'passed'
    except Exception as error:
        proof['status'] = 'failed'
        proof['failure'] = str(error)
        raise
    finally:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(proof, indent=2, ensure_ascii=False) + '\n')
        print(json.dumps({'status': proof['status'], 'checks': len(proof['checks']), 'output': str(args.output)}))


if __name__ == '__main__':
    main()
