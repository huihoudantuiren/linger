#!/usr/bin/env python3
"""Start an isolated loopback Linger core stack with an owned PostgreSQL database."""
import argparse
import base64
import json
import os
import secrets
import socket
import subprocess
import time
import urllib.request
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['start', 'status'])
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[2]
    root = repo / '.linger-runtime/live-stack'
    root.mkdir(parents=True, exist_ok=True)
    root.chmod(0o700)
    state_file = root / 'state.json'
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def health(url):
        try:
            with opener.open(url, timeout=2) as response:
                return {'status': response.status, 'body': response.read(4096).decode()}
        except Exception as error:
            return {'error': str(error)}

    if args.action == 'status':
        state = json.loads(state_file.read_text())
        print(json.dumps({name: health(url) for name, url in state['health_urls'].items()}, indent=2))
        return
    if state_file.exists():
        raise SystemExit('This checkout already has a retained stack; use status and inspect its owned processes.')
    for port in [25432, 28080, 24319, 24321]:
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', port))
    password = secrets.token_urlsafe(24)
    env = {key: os.environ[key] for key in ['PATH', 'LANG', 'SHELL'] if key in os.environ}
    env.update({
        'TMPDIR': str(repo / '.linger-runtime/tmp'),
        'TEAMHUB_DATABASE_URL': f'postgres://linger:{password}@127.0.0.1:25432/linger_dynamic?sslmode=disable',
        'TEAMHUB_HTTP_ADDRESS': '127.0.0.1:28080',
        'TEAMHUB_BASE_URL': 'http://127.0.0.1:28080',
        'TEAMHUB_NODE_SERVICES_URL': 'http://127.0.0.1:24319',
        'TEAMHUB_DOCUMENT_RUNTIME_URL': 'http://127.0.0.1:24321',
        'NODE_SERVICES_HTTP_ADDRESS': '127.0.0.1:24319',
        'DOCUMENT_RUNTIME_HTTP_ADDRESS': '127.0.0.1:24321',
        'NODE_SERVICES_ROLES': 'agent,document',
        'LINGER_SECRET_SEED': secrets.token_urlsafe(32),
        'TEAMHUB_SECRET_ENCRYPTION_KEY': base64.b64encode(secrets.token_bytes(32)).decode(),
        'AGENT_HOME': str(root / 'agent'),
        'TEAMHUB_ARTIFACT_STORAGE_ROOT': str(root / 'artifacts'),
        'WEB_PUBLIC_ORIGIN': 'http://127.0.0.1:23000',
        'NO_PROXY': '127.0.0.1,localhost',
    })
    env_file = root / 'environment.json'
    env_file.write_text(json.dumps(env, indent=2)); env_file.chmod(0o600)
    pg_env = root / 'postgres.env'
    pg_env.write_text(f'POSTGRES_USER=linger\nPOSTGRES_PASSWORD={password}\nPOSTGRES_DB=linger_dynamic\n');pg_env.chmod(0o600)
    container = 'linger-dynamic-scheduling-db'
    state = {'container': container, 'processes': {}, 'health_urls': {'teamhub': 'http://127.0.0.1:28080/healthz', 'agent': 'http://127.0.0.1:24319/healthz', 'agent_ready': 'http://127.0.0.1:24319/readyz', 'document': 'http://127.0.0.1:24321/healthz'}}
    state_file.write_text(json.dumps(state, indent=2))
    subprocess.run(['docker','run','--detach','--name',container,'--label','linger.dynamic-scheduling=owned','--publish','127.0.0.1:25432:5432','--env-file',str(pg_env),'--mount','type=volume,source=linger-dynamic-scheduling-db,target=/var/lib/postgresql/data','pgvector/pgvector:0.8.6-pg17-bookworm'],check=True,stdout=subprocess.DEVNULL)
    for attempt in range(60):
        probe = subprocess.run(['docker','exec',container,'pg_isready','-U','linger','-d','linger_dynamic'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        if probe.returncode == 0:
            break
        time.sleep(1)
    else:
        raise SystemExit('Owned PostgreSQL did not become ready')
    with (root / 'migration.log').open('w') as log:
        subprocess.run([str(root / 'migrate')],env=env,cwd=repo/'apps/teamhub',stdout=log,stderr=subprocess.STDOUT,check=True)
    for name, command, cwd in [
        ('teamhub',[str(root/'teamhub')],repo/'apps/teamhub'),
        ('node-services',['node','--import','tsx','src/main.ts'],repo/'apps/node-services'),
    ]:
        with (root / (name+'.log')).open('w') as log:
            process=subprocess.Popen(command,cwd=cwd,env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
        state['processes'][name]=process.pid
        state_file.write_text(json.dumps(state,indent=2))
    for attempt in range(90):
        checks={name:health(url) for name,url in state['health_urls'].items()}
        if all(value.get('status')==200 for value in checks.values()):
            break
        time.sleep(1)
    artifact=repo/'docs/dynamic-scheduling/results/core-stack.json'
    artifact.write_text(json.dumps({'scope':'Real PostgreSQL17, TeamHub, Agent Service, Document Runtime; no enrolled Computer or browser journey is implied.','container':container,'health':checks,'processes':state['processes']},indent=2)+'\n')
    print(json.dumps(checks,indent=2))
    if not all(value.get('status')==200 for value in checks.values()):
        raise SystemExit(1)


if __name__ == '__main__':
    main()
