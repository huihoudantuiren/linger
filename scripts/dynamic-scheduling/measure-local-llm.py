#!/usr/bin/env python3
"""Owned loopback measurement proxy: serial real inference, bounded calls, no prompt logging."""
import argparse
import datetime as dt
import hashlib
import http.server
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--upstream', required=True, help='Existing local OpenAI-compatible /v1 base URL')
    parser.add_argument('--port', type=int, default=28031)
    parser.add_argument('--max-requests', type=int, default=500)
    parser.add_argument('--max-tokens', type=int, default=1024)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if not 1 <= args.max_requests <= 5000 or not 1 <= args.max_tokens <= 2048:
        raise ValueError('Invalid bounded experiment budget')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    upstream = args.upstream.rstrip('/')
    parsed = urllib.parse.urlsplit(upstream)
    if (parsed.scheme not in ('http', 'https') or
            parsed.hostname not in ('127.0.0.1', 'localhost', '::1') or
            parsed.username or parsed.password or parsed.query or parsed.fragment or
            parsed.path != '/v1'):
        raise ValueError('The measurement upstream must be a credential-free local /v1 endpoint')
    epoch = str(uuid.uuid4())
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    admission = threading.Lock()
    counter = 0
    active = 0
    output_lock = threading.Lock()

    def record(value):
        with output_lock, args.output.open('a') as stream:
            stream.write(json.dumps({'measurement_epoch': epoch, **value}, separators=(',', ':')) + '\n')

    class Proxy(http.server.BaseHTTPRequestHandler):
        def log_message(self, *unused):
            pass

        def do_GET(self):
            if self.path == '/healthz':
                payload = json.dumps({'status': 'ok', 'requests_started': counter,
                    'active_requests': active, 'maximum': args.max_requests,
                    'measurement_epoch': epoch}).encode()
                self.send_response(200); self.send_header('Content-Type', 'application/json'); self.end_headers(); self.wfile.write(payload)
                return
            if self.path != '/v1/models':
                self.send_error(404); return
            try:
                with opener.open(upstream + '/models', timeout=10) as response:
                    self.send_response(response.status); self.send_header('Content-Type', 'application/json'); self.end_headers(); self.wfile.write(response.read())
            except urllib.error.URLError:
                self.send_error(502, 'Local model catalog unavailable')

        def do_POST(self):
            nonlocal counter, active
            received = time.time_ns() // 1_000_000
            if self.path != '/v1/chat/completions':
                self.send_error(404); return
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 4_000_000:
                self.send_error(413); return
            try:
                body = json.loads(self.rfile.read(length))
            except (ValueError, TypeError):
                self.send_error(400); return
            body['max_tokens'] = args.max_tokens
            body.pop('max_completion_tokens', None)
            body['temperature'] = 0
            if body.get('stream'):
                body['stream_options'] = {**body.get('stream_options', {}), 'include_usage': True}
            encoded = json.dumps(body).encode()
            labels = sorted(set(re.findall(r'DYNAMIC-(?:E2E|BENCH)-[A-Z0-9_-]{1,80}', json.dumps(body.get('messages', [])))))
            with admission:
                if counter >= args.max_requests:
                    self.send_error(429, 'Experiment request budget exhausted'); return
                counter += 1
                active = 1
                started = time.time_ns() // 1_000_000
                entry = {'kind': 'real_local_llm_request', 'number': counter, 'received_at_ms': received,
                         'caller_class': 'semantic_controller' if self.headers.get('X-Linger-Request-Kind') == 'semantic_controller' else 'native_runtime',
                         'stream': bool(body.get('stream')),
                         'started_at_ms': started, 'proxy_wait_ms': started - received, 'request_sha256': hashlib.sha256(encoded).hexdigest(),
                         'labels': labels, 'requested_model': body.get('model'), 'parameters': {'temperature': 0, 'max_tokens': args.max_tokens},
                         'ttft_observation': 'first nonempty content or tool-call stream delta; not internal first decoded token',
                         'first_output_at_ms': None, 'usage': None, 'returned_model': None, 'outcome': 'unknown'}
                record({**entry, 'event': 'started'})
                buffer = b''
                sent_headers = False
                try:
                    req = urllib.request.Request(upstream + '/chat/completions', data=encoded, headers={'Content-Type': 'application/json'})
                    with opener.open(req, timeout=240) as response:
                        self.send_response(response.status)
                        self.send_header('Content-Type', response.headers.get('Content-Type', 'application/json'))
                        self.end_headers(); sent_headers = True
                        while chunk := response.read1(4096):
                            buffer += chunk
                            if body.get('stream'):
                                lines = buffer.split(b'\n'); buffer = lines.pop()
                                for line in lines:
                                    if not line.startswith(b'data:') or line[5:].strip() == b'[DONE]':
                                        continue
                                    try:
                                        event = json.loads(line[5:])
                                    except ValueError:
                                        continue
                                    if event.get('usage'):
                                        entry['usage'] = event['usage']
                                    if event.get('model'):
                                        entry['returned_model'] = event['model']
                                    if entry['first_output_at_ms'] is None and any(
                                        choice.get('delta', {}).get('content') or choice.get('delta', {}).get('tool_calls')
                                        for choice in event.get('choices', [])):
                                        entry['first_output_at_ms'] = time.time_ns() // 1_000_000
                            self.wfile.write(chunk); self.wfile.flush()
                        if not body.get('stream'):
                            event = json.loads(buffer)
                            entry['usage'] = event.get('usage'); entry['returned_model'] = event.get('model')
                        entry['outcome'] = 'completed'
                except (BrokenPipeError, ConnectionResetError):
                    entry['outcome'] = 'client_disconnected'
                except Exception as error:
                    entry['outcome'] = 'failed'; entry['error_type'] = type(error).__name__
                    if not sent_headers:
                        self.send_error(502, 'Local inference failed')
                finally:
                    entry['ended_at_ms'] = time.time_ns() // 1_000_000
                    entry['ttft_ms'] = None if entry['first_output_at_ms'] is None else entry['first_output_at_ms'] - started
                    entry['duration_ms'] = entry['ended_at_ms'] - started
                    record({**entry, 'event': 'finished'})
                    active = 0

    server = http.server.ThreadingHTTPServer(('127.0.0.1', args.port), Proxy)
    server.daemon_threads = True
    record({'event': 'proxy_started', 'time': dt.datetime.now(dt.timezone.utc).isoformat(), 'maximum_requests': args.max_requests,
            'max_tokens': args.max_tokens, 'concurrency': 1, 'upstream': upstream,
            'unavailable': ['kv_cache_usage', 'recomputed_tokens']})
    server.serve_forever()


if __name__ == '__main__':
    main()
