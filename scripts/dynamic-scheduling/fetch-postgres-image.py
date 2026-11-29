import urllib.request,json,hashlib,pathlib,tarfile,gzip,shutil,concurrent.futures
root=pathlib.Path('.linger-runtime/toolchain/postgres-image');root.mkdir(exist_ok=True)
repository='pgvector/pgvector'; digest='sha256:cf134a767f474095eeba57e0117be8e568e011a63f33fbf252f14c9b760f8e6f'; tag='pgvector/pgvector:0.8.6-pg17-bookworm'
with urllib.request.urlopen(f'https://auth.docker.io/token?service=registry.docker.io&scope=repository:{repository}:pull',timeout=30) as r: token=json.load(r)['token']
headers={'Authorization':'Bearer '+token,'Accept':'application/vnd.oci.image.index.v1+json,application/vnd.docker.distribution.manifest.list.v2+json,application/vnd.oci.image.manifest.v1+json,application/vnd.docker.distribution.manifest.v2+json'}
def get_manifest(d):
 with urllib.request.urlopen(urllib.request.Request(f'https://registry-1.docker.io/v2/{repository}/manifests/{d}',headers=headers),timeout=30) as r:raw=r.read()
 assert 'sha256:'+hashlib.sha256(raw).hexdigest()==d
 return json.loads(raw)
manifest=get_manifest(digest)
if 'manifests' in manifest: manifest=get_manifest(next(m['digest'] for m in manifest['manifests'] if m['platform']['architecture']=='amd64' and m['platform']['os']=='linux'))
def blob(item):
 d=item['digest'];p=root/d.split(':')[1]
 if not p.exists():
  with urllib.request.urlopen(urllib.request.Request(f'https://registry-1.docker.io/v2/{repository}/blobs/{d}',headers=headers),timeout=120) as r,p.open('wb') as out:shutil.copyfileobj(r,out)
 assert 'sha256:'+hashlib.sha256(p.read_bytes()).hexdigest()==d
 print('verified',d[:25],item['size'],flush=True)
 return p
config=blob(manifest['config']);layers=list(concurrent.futures.ThreadPoolExecutor(max_workers=4).map(blob,manifest['layers']))
entries=[]
with tarfile.open(root/'image.tar','w') as archive:
 archive.add(config,arcname=config.name+'.json')
 for layer in layers:
  name=layer.name+'/layer.tar';out=root/(layer.name+'.tar')
  with gzip.open(layer,'rb') as source,out.open('wb') as target:shutil.copyfileobj(source,target)
  archive.add(out,arcname=name);entries.append(name)
 data=json.dumps([{'Config':config.name+'.json','RepoTags':[tag],'Layers':entries}]);(root/'manifest.json').write_text(data);archive.add(root/'manifest.json',arcname='manifest.json')
print('READY',root/'image.tar',flush=True)
