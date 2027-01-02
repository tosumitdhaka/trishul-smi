"""Exact reviewed pure correctness core, subset of local oracle without private paths."""
from __future__ import annotations
if not __debug__: raise RuntimeError('optimized interpreter forbidden')
import collections,hashlib,json,re,os
from pathlib import Path,PurePosixPath
import evidence as ev, oracle
HEX64=re.compile(r'[0-9a-f]{64}');MIB=re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]*')
ARCHIVE='9cd6b8b9e24fec81396c8d857350b83b4185062d053f3426cbcafedd34415f68'
CORPUS='511b1b61a75a7b485be817f888434a9ac23a628b'
MANIFEST_SHA='e1cf72bf236d437afddcc8885e692c8eeca77e6baf2843ab376115931b1c2b45'
C=M=F=N=None
def sha(p):return oracle.fh(Path(p))
def load(p):return oracle.jj(Path(p))
def bind(root):
 global C,M,F,N
 assert root.is_dir() and not root.is_symlink()
 C=root
 dirs=['.']+sorted(x.relative_to(root).as_posix() for x in root.rglob('*') if x.is_dir())
 paths=list(root.rglob('*'))
 assert all(not x.is_symlink() and (x.is_dir() or x.is_file()) for x in paths)
 rank={d:i for i,d in enumerate(dirs)}
 files=[];groups=collections.defaultdict(list)
 for p in sorted((x for x in paths if x.is_file()),key=lambda p:(rank[p.parent.relative_to(root).as_posix()],p.name)):
  assert not p.suffix and MIB.fullmatch(p.name)
  row={'path':p.relative_to(root).as_posix(),'bytes':p.stat().st_size,'sha256':sha(p)};files.append(row);groups[p.name].append(row)
 assert len(files)==4984 and len(dirs)==418 and sum(f['bytes']for f in files)==433878906
 chosen=[{'aliases':[r['path'] for r in groups[n]],'name':n,**groups[n][0]}for n in sorted(groups)]
 M={'archive_sha256':ARCHIVE,'commit':CORPUS,'directory_order':dirs,'extension_order':['','.mib','.txt','.my'],'files':files,'targets':[r for r in chosen if r['bytes']<=10*2**20],'oversize':[r for r in chosen if r['bytes']>10*2**20]}
 assert len(M['targets'])==4820 and len(M['oversize'])==2
 raw=(json.dumps(M,sort_keys=True,indent=2,ensure_ascii=False)+'\n').encode('utf8')
 assert hashlib.sha256(raw).hexdigest()==MANIFEST_SHA
 F={r['name']:r for r in M['targets']};N=sorted(F)
 oracle.DIRECTORY_ORDER=dirs
 return M
def json_equal(a,b):
 # JSON canonical hashing distinguishes types (true, 1, 1.0) and float
 # representations (-0.0, 0.0). Python equality alone conflates them.
 if type(a) is not type(b):return False
 if isinstance(a,dict):return a.keys()==b.keys() and all(json_equal(x,b[k]) for k,x in a.items())
 if isinstance(a,list):return len(a)==len(b) and all(json_equal(x,y) for x,y in zip(a,b))
 if isinstance(a,float):return repr(a)==repr(b)
 return a==b

def mapping_delta(a,b):
 return {'added':sorted(b.keys()-a.keys()),'removed':sorted(a.keys()-b.keys()),'changed':sorted(k for k in a.keys()&b.keys() if not json_equal(a[k],b[k]))}

def same_rows(old,new,root_a):
 a=oracle.groups(old['rows'],root_a); b=oracle.groups(new['rows'],str(C))
 return mapping_delta(a,b)

def trace_compare(old,new,root_a):
 a=oracle.norm(old['trace'],root_a);b=oracle.norm(new['trace'],str(C))
 out={}
 for k in set(a)|set(b):
  if exact_equal(a,b,k):continue
  if k=='resolver' and k in a and k in b:
   out[k]={j:(mapping_delta(a[k][j],b[k][j]) if isinstance(a[k].get(j),dict) and isinstance(b[k].get(j),dict) else [field_receipt(a[k],j),field_receipt(b[k],j)]) for j in set(a[k])|set(b[k]) if not exact_equal(a[k],b[k],j)}
  elif isinstance(a.get(k),dict) and isinstance(b.get(k),dict):out[k]=mapping_delta(a[k],b[k])
  else:out[k]=[field_receipt(a,k),field_receipt(b,k)]
 return out

def output_screen(out,rootname,aliases):
 # Necessary screening only; a missing witness may be a special base, SMIv1 type ref, or upstream vendor error.
 # Scope count is each new explicit root and its own emitted closure, never the whole batch tally.
 def resolve(name):return aliases.get(name,name)
 def module(n):
  if not MIB.fullmatch(n):return None
  p=out/(n+'.json')
  if not p.is_file():return None
  v=load(p);assert v['module']==n;return v
 name=resolve(rootname);root=module(name);assert root is not None
 visited=set();todo=[name];missing={}
 while todo:
  n=todo.pop()
  if n in visited:continue
  visited.add(n);v=module(n)
  if v is None:continue
  for dep in v['imports']:
   d=resolve(dep)
   if not MIB.fullmatch(d) or not (out/(d+'.json')).is_file():missing.setdefault(n,[]).append(dep)
   elif d not in visited:todo.append(d)
 symbols={};numeric_missing=[];orphan=[]
 def avail(n,s):
  n=resolve(n)
  if n not in symbols:
   d=module(n); symbols[n]=set() if not d else set(d['objects'])|set(d['notifications'])
  return s in symbols[n]
 imports=root['imports'];local=set(root['objects'])|set(root['notifications'])
 for sec in ('objects','notifications'):
  for sym,o in root[sec].items():
   if not o.get('oid'):numeric_missing.append([sec,sym])
   for k in ('index','augments','members','enterprise'):
    raw=o.get(k)
    if not raw:continue
    for item in raw if isinstance(raw,list) else [raw]:
     srcs=[];target=None
     if isinstance(item,dict):
      target=item.get('object'); p=item.get('module')
      if isinstance(p,str):srcs=[p]
     elif isinstance(item,str):
      target=item
      if target in local:srcs=[name]
      else:srcs=[p for p,xs in imports.items() if target in xs]
     if not isinstance(target,str) or len(srcs)!=1 or not avail(srcs[0],target):
      orphan.append({'owner':sym,'section':sec,'relation':k,'reference':item,'provider_candidates':srcs})
 return {'declared':name,'objects':len(root['objects']),'notifications':len(root['notifications']),'types':len(root['types']),'warnings':root.get('warnings',[]),'missing_absolute':numeric_missing,'missing_provider_artifacts':missing,'missing_ref_witnesses':orphan,'seen_emitted_closure':sorted(visited),'screen_only':True}

def validate_names(names,rec,hs,ll):
 assert list(ll)==names
 for n,x in ll.items():
  assert x['classification'] in ('direct','alias_direct','direct_failed','coalesced_or_discarded') and not x['classification'].endswith('_hold'),(n,x['classification'])
  assert x['requested']==n and x['pinned_source']==F[n]['path'] and x['pinned_sha256']==F[n]['sha256']
  source=C/F[n]['path'];raw=source.read_bytes()
  try:txt=raw.decode('utf-8')
  except UnicodeDecodeError:txt=raw.decode('latin-1')
  f=hashlib.sha256(txt.encode()).hexdigest()
  assert {p['path'] for p in x['observed_fetches'] if 'path'in p}=={str(source)}
  assert {p['source_text_hash'] for p in x['observed_fetches'] if 'path' in p}=={f},n
  assert len(x['result'])==1 and x['direct_success']==(x['result'][0]['status'] in ('compiled','cached'))
  if x['direct_success']:assert x['artifact_sha256']==hs[x['declared']+'.json'] and x['selected_source']==str(source)

def safe_outputs(out,rows):
 declared={r['name']+'.json' for r in rows if r['status'] in ('compiled','cached')}
 assert all(MIB.fullmatch(x[:-5]) and PurePosixPath(x).name==x for x in declared)
 allowed=declared|({'manifest.json','oid_index.json'} if declared else set())
 files=list(out.iterdir());assert {p.name for p in files}==allowed
 assert all(p.is_file() and not p.is_symlink() and p.stat().st_nlink==1 and p.stat().st_size<=128*2**20 for p in files)
 assert sum(p.stat().st_size for p in files)<=1024**3

def exact_equal(a,b,k):
 return (k in a)==(k in b) and (k not in a or json_equal(a[k],b[k]))

def field_receipt(obj,k):
 return {'present':k in obj,'sha256':ev.digest(obj[k]) if k in obj else None}

def module_fields(a,b):
 fields={}
 for k in sorted(set(a)|set(b)):
  if exact_equal(a,b,k):continue
  if isinstance(a.get(k),dict) and isinstance(b.get(k),dict):
   d=mapping_delta(a[k],b[k]);fd={}
   for symbol in d['changed']:
    x,y=a[k][symbol],b[k][symbol]
    if isinstance(x,dict) and isinstance(y,dict):
     fd[symbol]=sorted(q for q in x.keys()|y.keys() if not exact_equal(x,y,q))
   fields[k]={'records':d,'changed_fields':fd}
  else:fields[k]={'prior':field_receipt(a,k),'candidate':field_receipt(b,k)}
 return fields

def validate_emitted_sources(record,source_root,mode=None,cache_witnesses=None):
 # Bind each resolver result and cache witness to the very request which actually
 # parsed/read the declared module. A valid fingerprint from another provider is
 # not proof of the selected module. Any new collision/alias ambiguity is a HOLD.
 assert mode in (None,'strict','permissive')
 byname={f['name']:f for f in M['targets']+M['oversize']};tr=record['trace'];rr=tr['resolver']
 fetch_identity={};pairs=collections.defaultdict(set);counts=collections.Counter()
 suffix=':permissive' if mode=='permissive' else ''
 for n,events in tr['fetches'].items():
  selected=set()
  for entry in events:
   if 'path' not in entry:continue
   rel=Path(entry['path']).relative_to(source_root).as_posix()
   assert n in byname and rel==byname[n]['path'],('new/unclassified source binding',n,rel)
   f=byname[n];raw=(C/rel).read_bytes();assert len(raw)==f['bytes'] and hashlib.sha256(raw).hexdigest()==f['sha256']
   try:txt=raw.decode('utf-8')
   except UnicodeDecodeError:txt=raw.decode('latin-1')
   h=hashlib.sha256(txt.encode()).hexdigest();assert h==entry['source_text_hash']
   selected.add((entry['path'],h));counts['witnessed_fetches']+=1
  assert len(selected)<=1,('HOLD ambiguous fetch path/content',n,sorted(selected))
  if selected:fetch_identity[n]=next(iter(selected))
 for n in set(tr['parsed'])|set(tr['cache_hits']):
  parsed=tr['parsed'].get(n,[]);hits=tr['cache_hits'].get(n,[])
  declared={e['declared'] for e in parsed+hits if 'declared'in e}
  if not declared:continue
  assert len(declared)==1 and n in fetch_identity,('HOLD ambiguous declared or offline source identity',n,declared)
  d=next(iter(declared));p,h=fetch_identity[n]
  assert MIB.fullmatch(n) and MIB.fullmatch(d)
  for hit in hits:
   if mode is not None:assert hit['fingerprint_requested']==h+suffix,('HOLD requested cache fingerprint mismatch',n,hit)
  pairs[d].add((n,p,h))
  if cache_witnesses is not None:
   assert mode is not None
   for key in {n,d}:cache_witnesses.add((key,d,h+suffix))
 assert set(rr['source_fingerprints'])==set(rr['modules']) and len(rr['modules'])==len(set(rr['modules']))
 assert set(rr['source_fingerprints'])<=set(rr['source_paths'])
 for n in set(rr['source_paths'])-set(rr['source_fingerprints']):
  assert n in rr['errors'] and n in fetch_identity and rr['source_paths'][n]==fetch_identity[n][0],('HOLD unexplained failed resolver source',n)
 for n,d in rr['aliases'].items():
  assert n in fetch_identity and (n,*fetch_identity[n]) in pairs[d],('HOLD unproven alias',n,d)
 for n,h in rr['source_fingerprints'].items():
  p=rr['source_paths'][n]
  relevant={(req,path,fp) for req,path,fp in pairs[n] if req==n or rr['aliases'].get(req)==n}
  assert len(pairs[n])==len(relevant)==1 and (next(iter(relevant))[1:]==(p,h)),('HOLD resolver request/declared/path/fingerprint mismatch or collision',n,p,h,sorted(pairs[n]))
  counts['resolver_fingerprints']+=1
 for row in record['rows']:
  if row['status'] not in ('compiled','cached'):continue
  n=row['name'];p=row['source_path'];h=rr['source_fingerprints'].get(n)
  assert n in rr['modules'] and rr['source_paths'].get(n)==p and h is not None
  assert any(x[1:]==(p,h) for x in pairs[n]),('HOLD unbound successful output',n,p,h)
  counts['bound_successful_outputs']+=1
 return dict(counts)

def validate_cache(cache,namespace,epoch,witnesses):
 known={('compiled-python',4),('compiled-python-v6',6)}
 assert (namespace,epoch) in known,'unreviewed expected cache namespace/epoch'
 expected=cache/namespace;assert expected.is_dir() and not expected.is_symlink()
 for sub in [expected,*expected.parents]:
  if sub==cache:break
  assert not sub.is_symlink()
 wanted=collections.defaultdict(set)
 for key,name,fp in witnesses:
  assert MIB.fullmatch(key) and MIB.fullmatch(name) and re.fullmatch(r'[0-9a-f]{64}(:permissive)?',fp)
  wanted[key+'.json'].add((name,fp))
 assert wanted and all(len(v)==1 for v in wanted.values()),('HOLD cache witness alias/collision ambiguity', {k:sorted(v) for k,v in wanted.items() if len(v)!=1})
 entries={}
 for p in sorted(expected.iterdir()):
  assert p.parent==expected and p.is_file() and not p.is_symlink() and p.suffix=='.json' and MIB.fullmatch(p.stem),p.name
  assert p.stat().st_nlink==1 and p.stat().st_size<=128*2**20
  raw=p.read_bytes();v=oracle.js(raw);n=v['name'];fp=v['source_fingerprint']
  assert {(n,fp)}==wanted.get(p.name) and v['cache_schema_version']==epoch,(p.stem,n,fp)
  norm=ev.digest({k:x for k,x in v.items() if k!='cache_schema_version'})
  # Historical cache proof has bytes and raw SHA only. With orjson producer's
  # leading schema key, exact byte substitution can prove equality modulo epoch.
  # If not equal, do not claim semantic payload change without old raw bodies.
  front=re.match(rb'\{"cache_schema_version":([0-9]+),',raw)
  assert front and int(front[1])==epoch,('HOLD unreviewed cache serialization',p.name)
  as_v4=raw[:front.start(1)]+b'4'+raw[front.end(1):]
  assert json_equal(oracle.js(as_v4),{**v,'cache_schema_version':4})
  entries[p.name]={'declared':n,'fingerprint':fp,'schema':epoch,'sha256':hashlib.sha256(raw).hexdigest(),'bytes':len(raw),'normalized_payload_sha256':norm,'raw_with_schema4_sha256':hashlib.sha256(as_v4).hexdigest()}
 assert set(entries)==set(wanted),('HOLD incomplete cache inventory',sorted(wanted.keys()-entries.keys()),sorted(entries.keys()-wanted.keys()))
 expected_dirs={expected,*[p for p in expected.parents if p!=cache and p.is_relative_to(cache)]}
 actual=list(cache.rglob('*'))
 assert all(not p.is_symlink() and ((p.is_dir() and p in expected_dirs) or (p.is_file() and p.parent==expected and p.name in entries)) for p in actual),'foreign or wrong-epoch paths in fresh compiler cache root'
 return entries

def cache_delta(old,new):
 common=old.keys()&new.keys();changes={};counts=collections.Counter()
 for k in sorted(common):
  a,b=old[k],new[k]
  if 'normalized_payload_sha256' in a:relation='equal_normalized_payload' if a['normalized_payload_sha256']==b['normalized_payload_sha256'] else 'changed_normalized_payload'
  elif a['schema']==4:relation='same_raw_bytes_modulo_epoch' if a['sha256']==b['raw_with_schema4_sha256'] else 'raw_difference_beyond_epoch_payload_unknown'
  else:relation='normalized_payload_unavailable'
  counts[relation]+=1
  if a['declared']!=b['declared'] or a['fingerprint']!=b['fingerprint'] or relation not in ('equal_normalized_payload','same_raw_bytes_modulo_epoch'):
   changes[k]={'prior':a,'candidate':b,'payload_relation':relation}
 return {'added':{k:new[k] for k in sorted(new.keys()-old.keys())},'lost':{k:old[k] for k in sorted(old.keys()-new.keys())},'changed_common':changes,'common_payload_relation_counts':dict(counts),'prior_count':len(old),'candidate_count':len(new),'schema_epoch_change':sorted({x['schema'] for x in old.values()})!=sorted({x['schema'] for x in new.values()})}
