#!/usr/bin/env python3
"""Run real services on an explicitly filtered schema fixture, NOT a deployment proof.

Requires the owned database created by live-stack.py, whose native migration
failed at upstream migration 898 after applying 852..897. This copies that owned
snapshot and adds 899 without changing migration history or marking 898 applied.
"""
import json
import os
import subprocess
import time
import urllib.request
from pathlib import Path

repo=Path(__file__).resolve().parents[2]
root=repo/'.linger-runtime/live-stack'
state=json.loads((root/'state.json').read_text())
container=state['container']
label=subprocess.check_output(['docker','inspect','--format','{{index .Config.Labels "linger.dynamic-scheduling"}}',container],text=True).strip()
assert label=='owned', 'Refusing to touch unowned database'
subprocess.run(['docker','exec',container,'psql','-U','linger','-d','postgres','-v','ON_ERROR_STOP=1','-c','CREATE DATABASE linger_dynamic_fixture TEMPLATE linger_dynamic;'],check=True,stdout=subprocess.DEVNULL)
migration=repo/'apps/teamhub/migrations/00899_task_scheduling.sql'
sql=migration.read_text().split('-- +goose Down')[0]
subprocess.run(['docker','exec','-i',container,'psql','-U','linger','-d','linger_dynamic_fixture','-v','ON_ERROR_STOP=1'],input=sql,text=True,check=True,stdout=subprocess.DEVNULL)
env=json.loads((root/'environment.json').read_text())
env['TEAMHUB_DATABASE_URL']=env['TEAMHUB_DATABASE_URL'].replace('/linger_dynamic?', '/linger_dynamic_fixture?')
env['PATH']=os.environ['PATH']
(root/'fixture-environment.json').write_text(json.dumps(env,indent=2));(root/'fixture-environment.json').chmod(0o600)
for name,command,cwd in [('teamhub',[str(root/'teamhub')],repo/'apps/teamhub'),('node-services',['node','--import','tsx','src/main.ts'],repo/'apps/node-services')]:
 with (root/(name+'.log')).open('w') as log:
  process=subprocess.Popen(command,cwd=cwd,env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
 state['processes'][name]=process.pid
 state['scope']='Filtered migration fixture: 852..897 plus899; upstream898 omitted due invalid public.tenants foreign key. NOT native deployment success.'
 (root/'state.json').write_text(json.dumps(state,indent=2))
opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
def health(url):
 try:
  with opener.open(url,timeout=2) as response:return {'status':response.status,'body':response.read(4096).decode()}
 except Exception as error:return {'error':str(error)}
for attempt in range(90):
 checks={name:health(url) for name,url in state['health_urls'].items()}
 if all(value.get('status')==200 for value in checks.values()):break
 time.sleep(1)
artifact={'scope':state['scope'],'container':container,'health':checks,'processes':state['processes']}
(repo/'docs/dynamic-scheduling/results/core-stack-filtered-fixture.json').write_text(json.dumps(artifact,indent=2)+'\n')
print(json.dumps(artifact,indent=2))
raise SystemExit(0 if all(value.get('status')==200 for value in checks.values()) else 1)
