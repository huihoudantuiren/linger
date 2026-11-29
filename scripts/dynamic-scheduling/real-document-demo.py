#!/usr/bin/env python3
"""Bounded native browser demonstration using an explicitly supplied local corpus.

Product writes are real Room setup and browser Human messages. Task creation,
scheduling, prose, file effects, and attachment delivery are native Agent work.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import uuid


HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('native', HERE / 'real-runtime-proof.py')
native = importlib.util.module_from_spec(spec)
spec.loader.exec_module(native)
NAMES = {'A': 'Literature-review-A', 'B': 'Report-B', 'C': 'Experiment-summary-C'}
SECTIONS = {'A': ['Supplied corpus scope', 'Runtime architecture', 'Priority policy and continuation', 'Evidence limits'],
            'B': ['Design recommendation', 'Verification plan'], 'C': ['Actual experiment summary']}
TITLES = {'A': 'Literature review of the supplied project corpus', 'B': 'Dynamic scheduling report', 'C': 'Experiment summary'}
FILENAMES = {'A': 'literature-review.md', 'B': 'report.md', 'C': 'experiment-summary.md'}


def rows(path):
    content = path.read_text()
    lines = content.splitlines()
    if content and not content.endswith('\n'):
        lines.pop()
    return [json.loads(line) for line in lines if line]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--account', type=Path, required=True)
    parser.add_argument('--runtime-config', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--private-directory', type=Path, required=True)
    parser.add_argument('--requests', type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    repo = HERE.parents[1]
    args.output.mkdir(parents=True, exist_ok=False)
    args.private_directory.mkdir(parents=True, exist_ok=False)
    runtime = json.loads(args.runtime_config.read_text())
    account = json.loads(args.account.read_text())
    client = native.Client(account)
    env = dict(os.environ)
    env['FONTCONFIG_FILE'] = str(repo / '.linger-runtime/phase2/computer/fonts/fonts.conf')
    proof = {'kind': 'real_browser_chinese_three_document_demo', 'status': 'running', 'checks': [],
             'request_budget': 40, 'source_scope': 'Supplied local project corpus only; no external literature search or new performance comparison',
             'scheduling_scope': 'Native Human chat can itself preempt A; this is chat integration and existing Task reorder, not an isolated cost-preemption experiment'}
    trace = args.output / 'trial.ndjson'
    started = None
    tasks = []
    observer = None
    def emit(event, **values):
        with trace.open('a') as stream:
            stream.write(json.dumps({'event': event, 'at_ms': native.now(), **values}, ensure_ascii=True) + '\n')
    def check(value, name):
        proof['checks'].append({'name': name, 'passed': bool(value)})
        if not value:
            raise AssertionError(name)
    def task_list():
        query = __import__('urllib.parse', fromlist=['urlencode']).urlencode({'kind': 'task', 'origin_room_id': runtime['room_id'], 'limit': 100})
        return client.call('GET', f'/v0/tenants/{runtime["tenant_id"]}/work-items?{query}')['items']
    def model_rows():
        return [row for row in rows(args.requests) if row.get('received_at_ms', 0) >= started]
    def quiet():
        computers = client.call('GET', f'/v0/tenants/{runtime["tenant_id"]}/local-computers')['items']
        count = next(item['active_operations'] for item in computers if item['computer_id'] == runtime['computer_id'])
        calls = model_rows()
        pending = {row['number'] for row in calls if row['event'] == 'started'} - {row['number'] for row in calls if row['event'] == 'finished'}
        return count == 0 and not pending
    def budget():
        calls = [row for row in model_rows() if row['event'] == 'started']
        proof['observed_request_count'] = len(calls)
        if len(calls) >= 40 and not quiet():
            raise AssertionError('Bounded demo reached its 40-request guard')
        if native.now() - started > 900000:
            raise TimeoutError('Bounded demo exceeded fifteen minutes')
    def browser(text, name, message_id=None):
        directory = args.output / name
        if text is not None:
            filename = args.private_directory / (name + '.txt')
            filename.write_text(text)
        else:
            filename = '-'
        command = ['node', str(HERE / 'browser-room-message.mjs'), str(config_path), str(filename), str(directory)]
        if message_id:
            command.append(message_id)
        with (args.private_directory / (name + '.log')).open('w') as log:
            subprocess.run(command, cwd=repo, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=75, check=True)
        return json.loads((directory / 'browser.json').read_text())
    def manifest_for(current):
        data = {'version': 1, 'corpus_file': str(corpus_path.resolve()), 'tasks': {}}
        segment = lambda value: hashlib.sha256(value.encode()).hexdigest()[:48]
        state = Path(runtime['computer_state_directory'])
        for task in current:
            suffix = next((key for key, value in NAMES.items() if value == task['title']), None)
            if suffix is None:
                raise AssertionError('Native Agent created an unexpected Task title')
            context = json.dumps(['alter_ego', runtime['agent_id'], task['id']], separators=(',', ':'))
            data['tasks'][task['title']] = {'task_id': task['id'], 'steps': len(SECTIONS[suffix]),
                'context_directory': str(state / 'context-views' / hashlib.sha256(context.encode()).hexdigest()[:32] / 'workspace'),
                'canonical_directory': str(state / 'task-workspaces' / 'tenants' / segment(runtime['tenant_id']) / 'agents' / segment(runtime['agent_id']) / 'rooms' / segment(runtime['room_id']) / 'tasks' / task['id']),
                'sections': SECTIONS[suffix], 'document_title': TITLES[suffix], 'document_filename': FILENAMES[suffix]}
        with tempfile.NamedTemporaryFile(mode='w', dir=args.private_directory, delete=False) as stream:
            json.dump(data, stream, indent=2)
            temp = stream.name
        os.replace(temp, manifest_path)
        return data
    try:
        computers = client.call('GET', f'/v0/tenants/{runtime["tenant_id"]}/local-computers')['items']
        check(next(item['active_operations'] for item in computers if item['computer_id'] == runtime['computer_id']) == 0, 'real Computer idle before the isolated demo')
        room = client.call('POST', f'/v0/tenants/{runtime["tenant_id"]}/rooms', {'name': 'Three documents ' + args.output.name, 'description': proof['source_scope']})
        client.call('PUT', f'/v0/rooms/{room["id"]}/members/{runtime["agent_actor_id"]}', {'role': 'member'})
        runtime['room_id'] = room['id']
        client.identity['room_id'] = room['id']
        proof['room_id'] = room['id']
        config_path = args.private_directory / 'runtime-config.json'
        config_path.write_text(json.dumps(runtime, indent=2))
        corpus_path = args.private_directory / 'supplied-corpus.txt'
        corpus_path.write_text(
            'This is a supplied local demonstration corpus, not an academic literature search. Cite source IDs and do not invent measurements.\n\n'
            '[S1] docs/dynamic-scheduling/repository-analysis.md: TeamHub owns persisted Tasks and Local Runs. Agent Service admits native model operations. The isolated Computer executes Pi through its own native Runtime and local Qwen endpoint.\n\n'
            '[S2] docs/dynamic-scheduling/algorithm.md: Scores range from 0 to 100; higher priority should run sooner. Safe preemption waits for a tool boundary and native cancellation acknowledgement. Resumption preserves the native Session. Resource signals may be unavailable, in which case this deployment conservatively keeps concurrency at one.\n\n'
            '[S3] docs/dynamic-scheduling/results/phase2/clean2-proof.json: The retained real trial passed its strict evidence checks: A completed six stages, B two, and C one with exactly-once file effects. The existing C was promoted, A yielded, C finished, and A resumed the same native Session. This single integration trial does not establish a throughput speedup, GPU KV-cache restoration, or fewer recomputed tokens.\n\n'
            '[S4] Demonstration scope: The literature document reviews only S1-S3. The report explains design and verification. The experiment summary reports S3 with its limitations. No new external research or performance benchmark is part of these documents.\n')
        proof['corpus_sha256'] = hashlib.sha256(corpus_path.read_bytes()).hexdigest()
        manifest_path = args.private_directory / 'input-manifest.json'
        manifest_for([])
        briefs = {}
        for suffix, name in NAMES.items():
            brief = args.private_directory / f'brief-{suffix}.txt'
            command = f'python3 {HERE / "demo-document-step.py"} --manifest {manifest_path.resolve()} --label {name}'
            topic = {'A': 'Review S1-S3 as supplied project documentation, not external papers.',
                     'B': 'Explain the design in S1-S2, then a verification plan that respects S3 limits.',
                     'C': 'Summarize the actual S3 result: A six stages, B two, C one, same native Session after preemption, and no claimed throughput or KV-cache improvement.'}[suffix]
            brief.write_text(f'Produce {TITLES[suffix]}. {topic}\n'
                f'Make exactly {len(SECTIONS[suffix])} separate bash calls, one per model turn: {command} --sentence followed by your own quoted paragraph. There is NO initial --read call. Write 40 to 90 words per paragraph, at most 1200 characters. Cite only the supplied source IDs. Sections in order: {json.dumps(SECTIONS[suffix])}. Read each JSON result and follow next_section. Never use placeholder text or invented sources. The tool writes real scoped stages and assembles the final Markdown. Do not edit files directly, combine calls, delegate, or use computer.ui_exec. On completed:true, end with a short private report containing meta_attachment exactly. A native interruption can resume the same Task: continue from the helper journal instead of treating cancellation as a new request. Preserve real tool failures and files.\n\nSUPPLIED SOURCE FACTS:\n' + corpus_path.read_text())
            briefs[suffix] = str(brief.resolve())
        initial = ('\u5e2e\u6211\u5148\u6574\u7406\u6587\u732e\u3001\u751f\u6210\u62a5\u544a\uff0c\u518d\u5b8c\u6210\u5b9e\u9a8c\u603b\u7ed3\u3002\n'
            '\u8fd9\u662f\u4e00\u6b21\u6709\u754c\u7684\u672c\u5730\u6f14\u793a\uff0c\u53ea\u4f7f\u7528\u63d0\u4f9b\u7684\u9879\u76ee\u6750\u6599\uff0c\u4e0d\u505a\u5916\u90e8\u6587\u732e\u68c0\u7d22\u3002\u8bf7\u6309\u4e0b\u9762\u7684\u987a\u5e8f\u521b\u5efa\u4e09\u4e2a\u72ec\u7acb\u4efb\u52a1\uff0c\u4e0d\u8981\u81ea\u5df1\u4ee3\u66ff\u4efb\u52a1\u6267\u884c\u3002\u540d\u79f0\u4e0e\u4efb\u52a1\u8bf4\u660e\u5982\u4e0b\uff0c\u8bf7\u5c06\u5bf9\u5e94\u6587\u4ef6\u4f5c\u4e3a\u5b8c\u6574\u4efb\u52a1\u8bf4\u660e\uff1a\n'
            + '\n'.join(f'{NAMES[key]} ({meaning}): {briefs[key]}' for key, meaning in [('A', '\u6587\u732e\u6574\u7406'), ('B', '\u62a5\u544a\u751f\u6210'), ('C', '\u5b9e\u9a8c\u603b\u7ed3')]) + '\n'
            '\u521b\u5efa\u540e\u7b80\u77ed\u56de\u590d\u5373\u53ef\uff0c\u4e0d\u8981\u8f6e\u8be2\u4efb\u52a1\u3002\u6bcf\u9879\u5b8c\u6210\u540e\uff0c\u5c06\u5176\u771f\u5b9e\u751f\u6210\u7684 Markdown \u6587\u4ef6\u53d1\u5230\u8fd9\u91cc\uff0c\u4e0d\u8981\u4fee\u6539\u6216\u91cd\u65b0\u6267\u884c\u5176\u5de5\u4f5c\u3002')
        started = native.now()
        first = browser(initial, '01-create')
        proof['creation_human_message'] = first['message']
        emit('browser_creation_message', response=first['message'])
        while True:
            budget()
            tasks = task_list()
            manifest = manifest_for(tasks)
            if len(tasks) == 3:
                break
            if len(tasks) > 3:
                raise AssertionError('Duplicate Tasks were created')
            time.sleep(.5)
        proof['prepared_tasks'] = tasks
        check({task['title'] for task in tasks} == set(NAMES.values()), 'native browser request created exactly the three named Tasks')
        with (args.private_directory / 'passive-browser.log').open('w') as log:
            observer = subprocess.Popen(['node', str(HERE / 'watch-real-task-ui.mjs'), str(config_path), '', str(args.output / 'live-browser'), '900'], cwd=repo, env=env, stdout=log, stderr=subprocess.STDOUT)
        a = manifest['tasks'][NAMES['A']]
        journal = Path(a['canonical_directory']) / NAMES['A'] / 'events.tsv'
        while not journal.exists() or not journal.read_text().strip():
            budget()
            observed_a = next(task for task in task_list() if task['title'] == NAMES['A'])
            if observed_a['task_execution']['status'] == 'idle':
                raise AssertionError('A ended without its first real committed stage')
            time.sleep(.25)
        proof['before_promotion'] = task_list()
        check(len(journal.read_text().splitlines()) < len(SECTIONS['A']), 'A had real committed tool output and was unfinished before the urgent message')
        urgent = browser('\u5b9e\u9a8c\u603b\u7ed3\u7a81\u7136\u8981\u6c42\u63d0\u524d\u63d0\u4ea4\uff0c\u5148\u5b8c\u6210\u5b9e\u9a8c\u603b\u7ed3\u3002', '02-promote')
        proof['urgent_human_message'] = urgent['message']
        emit('browser_urgent_message', response=urgent['message'])
        idle_since = None
        while True:
            budget()
            tasks = task_list()
            emit('task_states', tasks=[native.compact(task) for task in tasks])
            if any(task['task_execution']['status'] in ('failed', 'canceled') for task in tasks):
                raise AssertionError('A real Task failed or was canceled')
            if all(task['task_execution']['status'] == 'idle' for task in tasks) and quiet():
                idle_since = idle_since or time.monotonic()
                if time.monotonic() - idle_since >= 8:
                    break
            else:
                idle_since = None
            time.sleep(.5)
        proof['completed_tasks'] = tasks
        by_name = {task['title']: task for task in tasks}
        c_before = next(task for task in proof['before_promotion'] if task['title'] == NAMES['C'])
        c_after = by_name[NAMES['C']]
        check(c_after['id'] == c_before['id'] and c_after['version'] > c_before['version'] and c_after['scheduling']['base_priority'] >= 90,
              'native Chinese urgent message promoted the same existing experiment-summary Task')
        check(any(event['actor_id'] == runtime['agent_actor_id'] and event['new'].get('base_priority', 0) >= 90 for event in c_after.get('scheduling_history', [])), 'real authenticated Agent scheduling audit exists for the promoted Task')
        documents = {}
        for suffix, name in NAMES.items():
            directory = Path(manifest['tasks'][name]['canonical_directory']) / name
            lines = (directory / 'events.tsv').read_text().splitlines()
            check([int(line.split('\t')[0]) for line in lines] == list(range(1, len(SECTIONS[suffix]) + 1)), f'Task {suffix} committed exactly the expected ordered stages')
            artifact = directory / FILENAMES[suffix]
            content = artifact.read_text()
            check(all((directory / f'stage-{index}.txt').read_text().strip() in content for index in range(1, len(lines) + 1)), f'Task {suffix} document contains its actual model-generated paragraphs')
            citations = set(re.findall(r'\bS\d+\b', content))
            check(bool(citations) and citations <= {'S1', 'S2', 'S3', 'S4'}, f'Task {suffix} cites only supplied source IDs')
            documents[suffix] = {'task_id': by_name[name]['id'], 'path': str(artifact), 'sha256': hashlib.sha256(artifact.read_bytes()).hexdigest(), 'content': content}
        proof['documents'] = documents
        messages = client.call('GET', f'/v0/rooms/{runtime["room_id"]}/messages?limit=100')['items']
        deliveries = [message for message in messages if message['author']['id'] == runtime['agent_actor_id'] and any(segment.get('type') == 'document' for segment in message.get('segments', []))]
        proof['document_delivery_messages'] = deliveries
        document_ids = {segment['document_id'] for message in deliveries for segment in message['segments'] if segment.get('type') == 'document' and segment.get('document_id')}
        downloaded = {}
        for document_id in document_ids:
            with client.opener.open(account['base_url'] + f'/v0/documents/{document_id}/downloads', timeout=30) as response:
                content = response.read()
            downloaded[document_id] = hashlib.sha256(content).hexdigest()
        proof['downloaded_document_sha256'] = downloaded
        check({item['sha256'] for item in documents.values()} <= set(downloaded.values()), 'native Room attachments contain the exact bytes of all three generated documents')
        snapshot = {task['id']: {key: task.get(key) for key in ['version', 'scheduling', 'scheduling_history']} for task in tasks}
        ordinary = browser('\u4eca\u5929\u8fdb\u5c55\u600e\u4e48\u6837\uff1f', '03-ordinary-chat')
        proof['ordinary_human_message'] = ordinary['message']
        idle_since = None
        reply = None
        while True:
            budget()
            messages = client.call('GET', f'/v0/rooms/{runtime["room_id"]}/messages?limit=100')['items']
            replies = [message for message in messages if message['author']['id'] == runtime['agent_actor_id'] and message['created_at'] > ordinary['message']['created_at']]
            if replies and quiet():
                reply = max(replies, key=lambda message: message['created_at'])
                idle_since = idle_since or time.monotonic()
                if time.monotonic() - idle_since >= 5:
                    break
            else:
                idle_since = None
            time.sleep(.5)
        after_ordinary = task_list()
        check({task['id']: {key: task.get(key) for key in ['version', 'scheduling', 'scheduling_history']} for task in after_ordinary} == snapshot,
              'ordinary Chinese progress chat left all Task IDs, versions, policies, and audits unchanged')
        proof['ordinary_agent_message'] = reply
        browser(None, '04-visible-reply', reply['id'])
        proof['model_requests'] = model_rows()
        check(len([row for row in proof['model_requests'] if row['event'] == 'started']) <= 40, 'entire native demonstration including ordinary chat stayed within forty model requests')
        proof['status'] = 'passed'
    except Exception as error:
        proof['status'] = 'failed'
        proof['error'] = str(error)
        if started:
            proof['model_requests'] = model_rows()
        if started and ('guard' in str(error) or isinstance(error, TimeoutError)):
            proof['cleanup'] = []
            for task in task_list():
                if task['task_execution']['status'] != 'idle':
                    receipt = client.call('POST', f'/v0/rooms/{runtime["room_id"]}/background-tasks/{task["id"]}/cancel')
                    proof['cleanup'].append({'task_id': task['id'], 'receipt': receipt})
            logs = repo / '.linger-runtime/phase2/stack/agent/agent-manager/logs'
            agent_rows = rows(logs / 'agents' / runtime['agent_id'] / 'events.ndjson')
            completed = {row.get('key') for row in rows(logs / 'system/events.ndjson') if row['event'] == 'model_queue.finished'}
            for event in agent_rows:
                if event['event'] == 'local_run.started' and runtime['room_id'] in event.get('contextKey', '') and event['runId'] not in completed:
                    receipt = client.call('POST', f'/v0/rooms/{runtime["room_id"]}/runs/{event["runId"]}/cancel', {'request_id': str(uuid.uuid4())})
                    proof['cleanup'].append({'run_id': event['runId'], 'receipt': receipt})
        raise
    finally:
        (args.output / 'proof.json').write_text(json.dumps(proof, indent=2, ensure_ascii=True) + '\n')
        if observer and observer.poll() is None:
            observer.terminate()


if __name__ == '__main__':
    main()
