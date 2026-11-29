#!/usr/bin/env python3
"""Run Linger's native Pi adapter with a hard, serial local-inference request budget."""
import argparse
import datetime
import http.server
import json
import os
import subprocess
import tempfile
import threading
import urllib.request
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-url', default='http://127.0.0.1:8030/v1')
    parser.add_argument('--binary', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--resume-private', type=Path)
    parser.add_argument('--resume-session')
    parser.add_argument('--max-requests', type=int, choices=[1, 2, 3], default=3)
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[2]
    private = args.resume_private.resolve() if args.resume_private else Path(tempfile.mkdtemp(prefix='native-pi-', dir=repo / '.linger-runtime'))
    private.chmod(0o700)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(args.base_url.rstrip('/') + '/models', timeout=10) as response:
        model = json.load(response)['data'][0]['id']
    requests = []

    class Proxy(http.server.BaseHTTPRequestHandler):
        def log_message(self, *unused):
            pass

        def do_POST(self):
            if self.path != '/v1/chat/completions' or len(requests) >= args.max_requests:
                self.send_error(429, 'Bounded proof request budget exhausted')
                return
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            body['max_tokens'] = 256
            body.pop('max_completion_tokens', None)
            body['temperature'] = 0
            entry = {'request_number': len(requests) + 1, 'requested_model': body.get('model'), 'max_tokens': 256}
            requests.append(entry)
            request = urllib.request.Request(args.base_url.rstrip('/') + '/chat/completions', data=json.dumps(body).encode(), headers={'Content-Type': 'application/json'})
            try:
                with opener.open(request, timeout=240) as response:
                    entry['http_status'] = response.status
                    self.send_response(response.status)
                    self.send_header('Content-Type', response.headers.get('Content-Type', 'application/json'))
                    self.end_headers()
                    data = bytearray()
                    while chunk := response.read1(4096):
                        data.extend(chunk)
                        self.wfile.write(chunk)
                        self.wfile.flush()
                    models = set()
                    for line in bytes(data).splitlines():
                        if line.startswith(b'data: ') and line != b'data: [DONE]':
                            event = json.loads(line[6:])
                            if event.get('model'):
                                models.add(event['model'])
                            if event.get('usage'):
                                entry['usage'] = event['usage']
                    entry['returned_models'] = sorted(models)
            except Exception as error:
                entry['error'] = type(error).__name__ + ': ' + str(error)
                self.close_connection = True

    server = http.server.HTTPServer(('127.0.0.1', 0), Proxy)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    agent = private / 'pi'
    agent.mkdir(mode=0o700, exist_ok=True)
    config = {'providers': {'local-proof': {'baseUrl': f'http://127.0.0.1:{server.server_port}/v1', 'api': 'openai-completions', 'apiKey': 'local-no-auth', 'models': [{'id': model, 'name': 'Existing local Qwen', 'reasoning': False, 'input': ['text'], 'contextWindow': 32768, 'maxTokens': 256, 'cost': {'input': 0, 'output': 0, 'cacheRead': 0, 'cacheWrite': 0}}]}}}
    (agent / 'models.json').write_text(json.dumps(config))
    (agent / 'settings.json').write_text(json.dumps({'defaultProvider': 'local-proof', 'defaultModel': model, 'defaultThinkingLevel': 'off', 'compaction': {'enabled': False}, 'retry': {'enabled': False}, 'cacheWarming': 'off'}))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    env = {key: os.environ[key] for key in ['PATH', 'TMPDIR', 'LANG', 'SHELL'] if key in os.environ}
    try:
        result = subprocess.run([str(args.binary.resolve()), str(repo / 'apps/computer/node_modules/.bin/pi'), str(private), 'pi-default', str(args.output.resolve())] + ([args.resume_session] if args.resume_session else []), env=env, timeout=300)
    finally:
        server.shutdown()
        server.server_close()
        (args.output.parent / 'native-pi-requests.json').write_text(json.dumps({'experiment_type': 'real_local_llm_native_pi_transport', 'timestamp_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'base_url': args.base_url, 'serial_request_limit': args.max_requests, 'requests': requests}, indent=2) + '\n')
        print('Private transcripts:', private)
    return result.returncode


if __name__ == '__main__':
    raise SystemExit(main())
