#!/usr/bin/env python3
"""Serial, bounded local model capability probes; never download or start a model."""
import argparse
import datetime
import json
import time
import urllib.error
import urllib.request
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-url', default='http://127.0.0.1:8030/v1')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--max-tokens', type=int, default=128)
    args = parser.parse_args()
    if not 1 <= args.max_tokens <= 256:
        parser.error('--max-tokens must be between 1 and 256')
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    base = args.base_url.rstrip('/')
    with opener.open(base + '/models', timeout=10) as response:
        models = json.load(response)
    model = models['data'][0]['id']
    result = {
        'experiment_type': 'real_local_llm_capability_probe',
        'timestamp_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
        'base_url': base,
        'model': model,
        'serial_requests': True,
        'max_tokens': args.max_tokens,
        'temperature': 0,
        'probes': [],
    }
    probes = [
        ('basic', {'messages': [{'role': 'user', 'content': 'Reply with exactly the word READY.'}]}),
        ('streaming', {'messages': [{'role': 'user', 'content': 'Reply with exactly the word READY.'}], 'stream': True}),
        ('json_schema', {
            'messages': [{'role': 'user', 'content': 'Return a JSON object with status set to ready.'}],
            'response_format': {'type': 'json_schema', 'json_schema': {
                'name': 'status', 'strict': True, 'schema': {
                    'type': 'object', 'properties': {'status': {'type': 'string', 'enum': ['ready']}},
                    'required': ['status'], 'additionalProperties': False,
                },
            }},
        }),
        ('tool_call', {
            'messages': [{'role': 'user', 'content': 'Use the read-only get_status tool once.'}],
            'tools': [{'type': 'function', 'function': {
                'name': 'get_status', 'description': 'Read a synthetic test status without side effects.',
                'parameters': {'type': 'object', 'properties': {}, 'additionalProperties': False},
            }}],
            'tool_choice': {'type': 'function', 'function': {'name': 'get_status'}},
        }),
    ]
    for name, body in probes:
        started = time.monotonic()
        record = {'name': name, 'passed': False}
        payload = {'model': model, 'temperature': 0, 'max_tokens': args.max_tokens, **body}
        request = urllib.request.Request(base + '/chat/completions', data=json.dumps(payload).encode(), headers={'Content-Type': 'application/json'})
        try:
            with opener.open(request, timeout=90) as response:
                record['http_status'] = response.status
                if name == 'streaming':
                    chunks = []
                    done = False
                    first_token = None
                    for line in response:
                        if not line.startswith(b'data: '):
                            continue
                        data = line[len(b'data: '):].strip()
                        if data == b'[DONE]':
                            done = True
                            break
                        event = json.loads(data)
                        content = event.get('choices', [{}])[0].get('delta', {}).get('content')
                        if content:
                            if first_token is None:
                                first_token = time.monotonic() - started
                            chunks.append(content)
                    record.update(content=''.join(chunks), content_chunks=len(chunks), done_marker=done, ttft_seconds=first_token)
                    record['passed'] = done and ''.join(chunks).strip() == 'READY'
                else:
                    completion = json.load(response)
                    message = completion['choices'][0]['message']
                    record['message'] = message
                    record['usage'] = completion.get('usage')
                    record['finish_reason'] = completion['choices'][0].get('finish_reason')
                    if name == 'basic':
                        record['passed'] = (message.get('content') or '').strip() == 'READY'
                    elif name == 'json_schema':
                        record['passed'] = json.loads(message['content']) == {'status': 'ready'}
                    else:
                        calls = message.get('tool_calls', [])
                        record['passed'] = len(calls) == 1 and calls[0]['function']['name'] == 'get_status' and json.loads(calls[0]['function']['arguments']) == {}
        except (urllib.error.URLError, TimeoutError, ValueError, KeyError) as error:
            record['error'] = type(error).__name__ + ': ' + str(error)
            if isinstance(error, urllib.error.HTTPError):
                record['response'] = error.read(2048).decode(errors='replace')
        record['elapsed_seconds'] = time.monotonic() - started
        result['probes'].append(record)
        print(json.dumps({'name': name, 'passed': record['passed'], 'elapsed_seconds': record['elapsed_seconds']}), flush=True)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2) + '\n')
    result['all_passed'] = all(probe['passed'] for probe in result['probes'])
    args.output.write_text(json.dumps(result, indent=2) + '\n')
    return 0 if result['all_passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
