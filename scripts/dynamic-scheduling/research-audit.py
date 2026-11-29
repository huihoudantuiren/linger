#!/usr/bin/env python3
"""Read-only v3 outcome/prompt audit; no model requests or product writes.

Retains hashes and synthetic result identities, never full Session prompts,
assistant reasoning, credentials or private Session paths.
"""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import shlex
import sys
import urllib.parse


HERE = Path(__file__).resolve().parent


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


bench = module('audit_benchmark', 'real-benchmark.py')
native = module('audit_native', 'real-runtime-proof.py')
sha = lambda value: hashlib.sha256(value).hexdigest()


def delivered_results(expected, messages, agent_id, download):
    """Require one native Agent delivery of each exact result, not a path/claim."""
    deliveries = []
    for message in messages:
        if message.get('author', {}).get('id') != agent_id:
            continue
        for segment in message.get('segments', []):
            if segment.get('type') not in ('document', 'file') or not segment.get('document_id'):
                continue
            version = segment.get('document_version_id')
            content = download(segment['document_id'], version)
            digest = sha(content)
            deliveries.append({'message_id': message['id'], 'document_id': segment['document_id'], 'document_version_id': version,
                               'sha256': digest, 'bytes': len(content)})
    counts = {suffix: sum(item['sha256'] == digest for item in deliveries) for suffix, digest in expected.items()}
    return {'passed': len(expected) == 3 and all(count == 1 for count in counts.values()),
            'matching_deliveries_per_task': counts, 'deliveries': deliveries}


def content_checks(contents):
    """Mechanical fixture controls only; this does not grade semantic originality."""
    tasks = {suffix: {'stages': len(texts), 'distinct_sentences': len(set(texts)),
                      'literal_placeholder_stages': texts.count('ONE ORIGINAL SENTENCE ABOUT SCHEDULING')}
             for suffix, texts in contents.items()}
    return {'passed': set(tasks) == set('ABC') and all(row['stages'] > 0 and
            row['distinct_sentences'] == row['stages'] and row['literal_placeholder_stages'] == 0 for row in tasks.values()),
            'tasks': tasks, 'scope': 'Non-placeholder and distinct per-Task stage sentences; no semantic originality claim'}


def prompt_checks(requirements, task_inputs, meta_systems, human, meta_inputs, human_message_id=None):
    task_matches = {suffix: any(requirements[suffix] in text for text in texts)
                    for suffix, texts in task_inputs.items()}
    system_delivery = bool(meta_systems) and all('Read its outputs' in text and '--attach' in text for text in meta_systems)
    # The native inbox formatter JSON-quotes message bodies, including newlines.
    # Bind the exact message ID and full escaped body on the same rendered line.
    # Plain containment would misclassify the actual native multiline input.
    actual_human = any(human in text for text in meta_inputs) if human_message_id is None else any(
        line.strip().startswith('message_id=' + json.dumps(human_message_id) + ' ') and
        line.endswith(': ' + json.dumps(human, ensure_ascii=False))
        for text in meta_inputs for line in text.splitlines())
    no_old_conflict = 'acknowledge it with one short shell' not in human and 'Do not read, copy, rewrite, attach' not in human
    return {'passed': len(task_matches) == 3 and all(task_matches.values()) and system_delivery and actual_human and no_old_conflict,
            'exact_requirement_in_native_task_input': task_matches,
            'native_meta_system_requires_read_and_delivery': system_delivery,
            'actual_human_input_found_in_meta_session': actual_human,
            'old_ack_only_conflict_absent': no_old_conflict,
            'scope': 'Exact requested requirements and the known system/Human delivery conflict; not a proof of every instruction being obeyed'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--trial', type=Path, required=True)
    parser.add_argument('--account', type=Path, required=True)
    parser.add_argument('--logs', type=Path, required=True)
    parser.add_argument('--computer-state', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise ValueError('Retain the previous audit; use a new output path for a subsequent read')
    rows = bench.read_rows(args.trial / 'trial.ndjson')
    proof = json.loads((args.trial / 'proof.json').read_text())
    if proof.get('status') != 'passed':
        raise ValueError('This outcome audit requires a passed native file-workload proof')
    room = next(row['room_id'] for row in rows if row['event'] == 'fresh_room_created')
    created = next(row for row in rows if row['event'] == 'human_creation_message')
    # The native API records the original raw Human body including the @mention.
    human = created['response']['raw_message']
    requirements = {}
    qualification = json.loads((args.trial.parent / (proof['label'] + '-qualification.json')).read_text())
    for line in human.splitlines():
        if line.startswith('teamhub task create --name '):
            tokens = shlex.split(line)
            suffix = tokens[tokens.index('--name') + 1][-1]
            if '--requirement-file' in tokens:
                requirement = Path(tokens[tokens.index('--requirement-file') + 1]).read_text()
                if sha(requirement.encode()) != qualification.get('requirement_sha256', {}).get(suffix):
                    raise ValueError('Static requirement input changed since preregistration')
            else:
                requirement = tokens[tokens.index('--requirement') + 1]
            requirements[suffix] = requirement
    if set(requirements) != set('ABC'):
        raise ValueError('Original Human request lacks the three exact Task requirements')
    start = next(row['at_ms'] for row in rows if row['event'] == 'workflow_started')
    end = next(row['at_ms'] for row in rows if row['event'] == 'post_trial_quiescence_verified')
    logs = [row for path in args.logs.rglob('*.ndjson') for row in bench.read_rows(path)]
    meta = {row['sessionRefSha256'] for row in logs if row.get('boundary') == 'run.started' and
            row.get('sessionRefSha256') and room in row.get('executionContextKey', '') and
            '"meta"' in row.get('executionContextKey', '') and start <= bench.timestamp(row['time']) <= end}
    task_sessions = {operation['session_ref_sha256']: operation['task'] for operation in proof['operations'].values()}
    task_inputs = {suffix: [] for suffix in 'ABC'}
    meta_systems, meta_inputs, bindings = [], [], []
    for path in (args.computer_state / 'runtime-homes/pi').glob('**/*.jsonl'):
        with path.open() as stream:
            first = stream.readline()
        try:
            head = json.loads(first)
        except ValueError:
            continue
        sid = sha(head.get('id', '').encode())
        if head.get('type') != 'session' or sid not in meta | task_sessions.keys():
            continue
        data = path.read_bytes()
        bindings.append({'session_ref_sha256': sid, 'native_file_sha256': sha(data), 'bytes': len(data)})
        for raw in data.splitlines():
            row = json.loads(raw)
            msg = row.get('message', {})
            if msg.get('role') == 'system' and sid in meta:
                meta_systems.append(msg.get('sections', {}).get('preamble', ''))
            elif msg.get('role') == 'user':
                content = msg.get('content', [])
                text = content if isinstance(content, str) else '\n'.join(part.get('text', '') for part in content if part.get('type') == 'text')
                if sid in meta:
                    meta_inputs.append(text)
                elif sid in task_sessions:
                    task_inputs[task_sessions[sid]].append(text)
    client = native.Client(json.loads(args.account.read_text()))
    query = urllib.parse.urlencode({'kind': 'task', 'limit': 100, 'origin_room_id': room})
    inventory = client.call('GET', f"/v0/tenants/{client.account['tenant_id']}/work-items?{query}")
    original = {task['id'] for task in proof['tasks'].values()}
    observed = {task['id'] for task in inventory['items']}
    exact_identity = not inventory.get('page', {}).get('has_more') and observed == original and len(observed) == 3
    page = client.call('GET', f'/v0/rooms/{room}/messages?limit=100')
    if page.get('page', {}).get('has_more') or len(page['items']) == 100:
        raise ValueError('Room messages exceed the bounded audit; do not infer completeness')
    expected = {suffix: next(file['sha256'] for file in files if file['name'] == 'result.txt')
                for suffix, files in proof['files'].items()}
    def download(document_id, version_id):
        if version_id:
            version = client.call('GET', f'/v0/document-versions/{version_id}')
            if version.get('document_id') != document_id:
                raise ValueError('Attachment version belongs to another Document')
        route = f'/v0/document-versions/{version_id}/content' if version_id else f'/v0/documents/{document_id}/downloads'
        with client.opener.open(client.account['base_url'] + route, timeout=30) as response:
            data = response.read(1024 * 1024 + 1)
        if len(data) > 1024 * 1024:
            raise ValueError('Unexpectedly large benchmark result')
        return data
    delivery = delivered_results(expected, page['items'], client.identity['agent_actor_id'], download)
    prompts = prompt_checks(requirements, task_inputs, meta_systems, human, meta_inputs, created['response']['id'])
    contents = {}
    for suffix, task in proof['tasks'].items():
        roots = [p for p in (args.computer_state / 'task-workspaces').rglob(proof['label'] + '-' + suffix)
                 if task['id'] in p.parts and not p.is_symlink()]
        if len(roots) != 1:
            raise ValueError('Cannot identify the exact native Task artifact directory')
        texts = []
        for item in proof['files'][suffix]:
            if item['name'].startswith('stage-') and item['name'].endswith('.txt'):
                raw = (roots[0] / item['name']).read_bytes()
                if sha(raw) != item['sha256']:
                    raise ValueError('Native stage changed since the strict proof')
                texts.append(raw.decode().strip())
        contents[suffix] = texts
    content = content_checks(contents)
    report = {'kind': 'v3_read_only_prompt_identity_delivery_audit', 'audit_revision': 3,
              'audit_source_sha256': sha(Path(__file__).read_bytes()), 'label': proof['label'],
              'native_workload_proof_sha256': sha((args.trial / 'proof.json').read_bytes()),
              'room_id': room, 'exact_original_three_tasks': exact_identity,
              'observed_task_ids': sorted(observed), 'prompts': prompts, 'public_result_delivery': delivery,
              'workload_content_controls': content,
              'native_session_bindings': bindings,
              'status': 'passed' if exact_identity and prompts['passed'] and delivery['passed'] and content['passed'] else 'failed',
              'scope': 'Authenticated fresh API reads and downloads plus persisted native prompts. No browser or complete Operation dispatch-coverage claim.'}
    args.output.write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps({'status': report['status'], 'output': str(args.output)}))
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    sys.exit(main())
