"""Correctness-only canonical commitments and an independent raw owner oracle."""
from __future__ import annotations
if not __debug__:raise RuntimeError('optimized interpreter forbidden')
import collections,hashlib,json,re
from pathlib import Path,PurePosixPath
import oracle, evidence as ev
ID=re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,511}')
HEX=re.compile(r'[0-9a-f]{64}')
OID=re.compile(r'[0-9]+(?:[.][0-9]+)*')
TOKENS={'OCTET STRING','OBJECT IDENTIFIER','SEQUENCE OF','BIT STRING'}
OTYPES={'OBJECT-TYPE','OBJECT IDENTIFIER','OBJECT-GROUP','NOTIFICATION-TYPE','OBJECT-IDENTITY','MODULE-COMPLIANCE','TRAP-TYPE','MODULE-IDENTITY','NOTIFICATION-GROUP','AGENT-CAPABILITIES','VALUE ASSIGNMENT','OBJECT-CLASS'}
def canonical(value):return json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode('utf8')
def commit(label,value):return hashlib.sha256(b'TSMI-CORRECTNESS-V1\0'+label.encode('ascii')+b'\0'+canonical(value)).hexdigest()
def digest(raw):return hashlib.sha256(raw).hexdigest()
def exact_hash_map(label,records):return commit(label,records)

def raw_assets(items, version="0.6.3"):
 assert version in ("0.6.3","0.6.4")
 """Independent raw JSON parse + owner grouping, not ev.bundle's index loop."""
 raw063={}
 owners=[]; refs=[];types=[]; object_constraints=[]; rawhash={}; canonhash={}; modules={}; index_obj=None;manifest=None
 for name,raw in items:
  assert name not in rawhash and PurePosixPath(name).name==name and name.endswith('.json')
  obj=oracle.js(raw);rawhash[name]=digest(raw)
  assert obj['producer_version']==version and obj['generated_by']=='trishul-smi' and obj['schema_version']=='1.1' and obj['generated_at']=='1970-01-01T00:00:00Z'
  head=b'\n  "producer_version": "'+version.encode('ascii')+b'",\n'
  assert raw.count(head)==1
  if version=='0.6.3':raw063[name]=rawhash[name]
  else:
   masked=raw.replace(head,b'\n  "producer_version": "0.6.3",\n',1)
   # Guard against whitespace tricks where the replaced key is not the
   # top-level producer. No nested or user-data version substitutions.
   assert oracle.js(masked).get('producer_version')=='0.6.3'
   raw063[name]=digest(masked)
  canonhash[name]=ev.digest({k:v for k,v in obj.items() if k!='producer_version'})
  if name=='oid_index.json':index_obj=obj;continue
  if name=='manifest.json':manifest=obj;continue
  assert name==obj['module']+'.json';mod=obj['module'];modules[mod]=obj
  for sec in ('objects','notifications'):
   for symbol,e in obj[sec].items():
    present='oid'in e
    if present:assert isinstance(e['oid_path'],list) and all(type(x)is int for x in e['oid_path']) and e['oid']=='.'.join(map(str,e['oid_path']))
    owners.append([mod,sec,symbol,present,e.get('oid'),e.get('oid_path'),e['class'],e['object_type'],'nodetype'in e,e.get('nodetype')])
    for k in ('index','augments','members','enterprise'):
     if k in e and e[k] not in (None,[]):refs.append([mod,sec,symbol,k,e[k]])
    fields={k:e[k] for k in ('syntax','constraints','enums','index','augments','members','enterprise','trap_number') if k in e}
    object_constraints.append([mod,sec,symbol,fields])
  for symbol,e in obj['types'].items():
   types.append([mod,symbol,{k:e[k]for k in ('class','base_type','constraints','enums','status')if k in e}])
 for rows in (owners,refs,types,object_constraints):rows.sort(key=canonical)
 grouped=collections.defaultdict(list)
 for r in owners:
  mod,sec,sym,has,oid,path,cls,objtype,nth,nt=r
  if has:
   ref={'module':mod,'object':sym,'class':cls,'object_type':objtype}
   if objtype=='OBJECT-TYPE':ref['nodetype']=nt if nth else 'scalar'
   grouped[oid].append(ref)
 rebuilt={oid:rows[0]for oid,rows in grouped.items()if len(rows)==1}
 if modules:
  assert index_obj is not None and manifest is not None and canonical(index_obj['oids'])==canonical(rebuilt)
  assert manifest['sidecars']=={'oid_index':'oid_index.json'}
  assert {x['module'] for x in manifest['modules']}==set(modules) and len(manifest['modules'])==len(modules)
 else:assert not rawhash and index_obj is None and manifest is None
 return {'rawhash':rawhash,'raw_with_version063':raw063,'canonhash':canonhash,'modules':modules,'owners':owners,'refs':refs,'types':types,'object_constraints':object_constraints,'unique_index':rebuilt,'all_owners':dict(grouped),'manifest':manifest,'index_object':index_obj}

def batch_commitments(rec,ledger,hs,assets,corpus_root,targets):
 assert set(targets)==set(ledger) and len(targets)==len(ledger) and hs==assets['canonhash']
 return {'requested_targets':commit('requested_targets',list(ledger)),'exact_target_order':commit('exact_target_order',targets),'full_ordered_result_rows':commit('full_ordered_result_rows',oracle.norm(rec['rows'],corpus_root)),'normalized_result_groups':commit('normalized_result_groups',oracle.groups(rec['rows'],corpus_root)),'normalized_trace':commit('normalized_trace',oracle.norm(rec['trace'],corpus_root)),'normalized_target_ledger':commit('normalized_target_ledger',oracle.norm(ledger,corpus_root)),'raw_output_hash_map':commit('raw_output_hash_map',assets['rawhash']),'canonical_asset_hash_map':commit('canonical_asset_hash_map',hs),'all_owner_rows':commit('all_owner_rows',assets['owners']),'absolute_unique_oid_index':commit('absolute_unique_oid_index',assets['unique_index']),'ordered_reference_rows':commit('ordered_reference_rows',assets['refs']),'typed_constraint_rows':commit('typed_constraint_rows',assets['types']),'object_constraint_rows':commit('object_constraint_rows',assets['object_constraints'])}

def cache_commit(entries,full):
 fields=('declared','fingerprint','schema','bytes','sha256') if not full else ('declared','fingerprint','schema','bytes','sha256','normalized_payload_sha256','raw_with_schema4_sha256')
 rows=[[k,{f:entries[k][f]for f in fields}]for k in sorted(entries)]
 return commit('exact_native_cache_rows' if full else 'historical_native_cache_rows',rows)

class Sanitizer:
 """Structural, no free-form messages/text. Unknown values hashed and counted."""
 def __init__(self):self.unknown=collections.Counter();self.witnessed={}
 def identifier(self,value):
  if isinstance(value,str) and ID.fullmatch(value):return value
  self.unknown['identifier']+=1;return {'opaque_sha256':commit('opaque_identifier',value)}
 def structural(self,value):
  # Only called on predeclared refs/constraints/type fields; never on
  # descriptions, display hints, error or arbitrary output records.
  if value is None or type(value) is bool:return value
  if type(value)is int:
   if -(2**63)<=value<=2**64-1:return value
   self.unknown['integer_bound']+=1;return {'opaque_sha256':commit('opaque_integer',value)}
  if type(value)is str:
   if ID.fullmatch(value) or value in OTYPES or value in TOKENS:return value
   self.unknown['structural_string']+=1;return {'opaque_sha256':commit('opaque_value',value)}
  if type(value)is list:return [self.structural(x)for x in value]
  if type(value)is dict:
   if all(isinstance(k,str) and ID.fullmatch(k)for k in value):
    return {k:self.structural(x)for k,x in value.items()}
   self.unknown['structural_mapping_key']+=1
   return {'opaque_sha256':commit('opaque_mapping',value)}
  self.unknown['structural_value']+=1;return {'opaque_sha256':commit('opaque_other',value)}
 def owner(self,r):
  mod,sec,sym,present,oid,path,cls,objtype,nth,nt=r
  assert sec in ('objects','notifications') and type(present)is bool and type(nth)is bool
  if present and not (isinstance(oid,str) and OID.fullmatch(oid)):self.unknown['numeric_oid']+=1
  # Never include arbitrary raw strings in oid path.
  if not isinstance(path,list) or not all(type(i)is int and 0<=i<=2**32-1 for i in path):
   self.unknown['opaque_oid_path']+=1;safe_path={'opaque_sha256':commit('opaque_oid_path',path)}
  else:safe_path=path
  return [self.identifier(mod),sec,self.identifier(sym),present,oid if isinstance(oid,str) and OID.fullmatch(oid) else (None if oid is None else {'opaque_sha256':commit('opaque_oid',oid)}),safe_path,self.identifier(cls),objtype if objtype in OTYPES else self.identifier(objtype),nth,self.structural(nt)]
 def source(self,path,root,manifest):
  if path is None:return None
  try: rel=Path(path).relative_to(root).as_posix()
  except (ValueError,TypeError):
   self.unknown['source_path']+=1;return {'opaque_sha256':commit('opaque_source',path)}
  if rel not in manifest or not all(ID.fullmatch(x)for x in PurePosixPath(rel).parts):
   self.unknown['source_identity']+=1;return {'opaque_sha256':commit('opaque_source_rel',rel)}
  return rel
 def status(self,row):
  st=row.get('status')
  if st not in ('compiled','cached','failed','missing','skipped'):
   self.unknown['status']+=1;return {'opaque_sha256':commit('opaque_status',st)}
  return st
 def diagnostic(self,obj,root):
  # Whole typed normalized diagnostic hashed; only known positional ints
  # and explicitly bounded type identifier output. No raw diagnostic string.
  if obj is None:return None
  if not isinstance(obj,dict):return {'sha256':commit('diagnostic',oracle.norm(obj,root))}
  d={'sha256':commit('diagnostic',oracle.norm(obj,root))}
  for k in ('line','column'):
   if k in obj and (obj[k] is None or type(obj[k])is int and 0<=obj[k]<=2**31-1):d[k]=obj[k]
  if 'error_type'in obj:d['error_type']=self.identifier(obj['error_type'])
  return d
 def provider(self,mod,reference,assets,aliases):
  modules=assets['modules'];local=modules[mod]
  if isinstance(reference,dict):
   sym=reference.get('object');provider=reference.get('module');choices=[provider] if isinstance(provider,str) else []
  elif isinstance(reference,str):
   sym=reference
   if sym in local['objects'] or sym in local['notifications']:choices=[mod]
   else:choices=[name for name,syms in local['imports'].items() if sym in syms]
  else:sym=None;choices=[]
  resolved=[]
  for p in choices:
   selected=aliases.get(p,p);module=modules.get(selected)
   if isinstance(sym,str) and module:
    for sec in ('objects','notifications'):
     if sym in module[sec]:
      e=module[sec][sym];oid=e.get('oid')
      resolved.append([self.identifier(selected),sec,self.identifier(sym),oid if isinstance(oid,str)and OID.fullmatch(oid) else None])
  return {'provider_candidates':[self.identifier(x)for x in choices],'resolved':resolved}
 def reference(self,r,assets,aliases):
  mod,sec,sym,field,value=r
  items=value if isinstance(value,list) else [value]
  return [self.identifier(mod),sec,self.identifier(sym),field,self.structural(value),[self.provider(mod,x,assets,aliases)for x in items]]
 def typed(self,r):
  # Closed-context recovery of a typed SEQUENCE OF value. The compiler
  # bundle must contain the name locally, or the exact imported type.
  if len(r)==4 and r[1] in ('objects','notifications') and type(r[3]) is dict:
   import focused_policy as policy
   fields=dict(r[3]);val=fields.get('syntax');w=self.witnessed.get(r[0],set())
   tok=policy.token_syntax(val,w)
   if tok is not None:
    tok['provider']=w[tok['entry']];fields['syntax']=tok
   return [self.identifier(r[0]),r[1],self.identifier(r[2]),self.structural(fields)]
  return [self.identifier(r[0]),*[self.structural(x)for x in r[1:]]]
 def bind_typed(self,assets,aliases):
  mods=assets['modules']; self.witnessed={}
  for name,m in mods.items():
   # Exactly one local type or one source-selected imported type. Do not
   # infer an owner to avoid an opaque scalar in the public proof.
   local=set(m['types']); choices=collections.defaultdict(set)
   for typ in local:choices[typ].add(name)
   for provider,syms in m['imports'].items():
    selected=aliases.get(provider,provider)
    for typ in syms:choices[typ].add(selected)
   self.witnessed[name]={}
   for typ,providers in choices.items():
    if len(providers)!=1:continue
    selected=next(iter(providers));provider=mods.get(selected)
    if provider is not None and typ in provider['types']:self.witnessed[name][typ]=selected

def sanitized_arm(result,ledger,assets,cache,grammar,root,manifest,commitments,batch,mode):
 z=Sanitizer();aliases=result['trace']['resolver']['aliases'];files={r['path'] for r in manifest['files']}
 z.bind_typed(assets,aliases)
 target_rows=[]
 for n,r in ledger.items():
  rr=r['result'][0]
  target_rows.append({'requested':z.identifier(n),'declared':z.identifier(r['declared']),'source':z.source(r['selected_source'],root,files),'pinned_source':z.structural(r['pinned_source'].split('/')),'pinned_sha256':r['pinned_sha256'],'status':z.status(rr),'classification':z.identifier(r['classification']),'direct_success':r['direct_success'],'ledger_sha256':commit('target_row',oracle.norm(r,root)),'result_sha256':commit('result_row',oracle.norm(rr,root)),'diagnostic':z.diagnostic(r['resolver_error'],root),'artifact_sha256':r['artifact_sha256'],'manifest_sha256':r['manifest_sha256'],'index_sha256':r['index_sha256']})
 rows=[{'name':z.identifier(r['name']),'status':z.status(r),'source':z.source(r['source_path'],root,files),'row_sha256':commit('result_row',oracle.norm(r,root))}for r in result['rows']]
 tr=result['trace'];rr=tr['resolver']
 fetches=[]
 for n,events in sorted(tr['fetches'].items()):
  for e in events:
   f={'requested':z.identifier(n),'event_sha256':commit('fetch_event',oracle.norm(e,root))}
   if 'path'in e:f.update({'source':z.source(e['path'],root,files),'source_text_hash':e['source_text_hash']})
   else:f['diagnostic']=z.diagnostic(e,root)
   fetches.append(f)
 trace={'fetches':fetches,'parsed':[[z.identifier(n),[{'event_sha256':commit('parse_event',oracle.norm(e,root)),'declared':z.identifier(e['declared'])}if 'declared'in e else {'diagnostic':z.diagnostic(e,root)}for e in events]]for n,events in sorted(tr['parsed'].items())],'cache_hits':[[z.identifier(n),[{'declared':z.identifier(e['declared']),'fingerprint_requested':e['fingerprint_requested'],'allow_permissive':e['allow_permissive'],'event_sha256':commit('cache_hit',oracle.norm(e,root))}for e in events]]for n,events in sorted(tr['cache_hits'].items())],'resolver':{'aliases':[[z.identifier(n),z.identifier(d)]for n,d in sorted(aliases.items())],'modules':[z.identifier(n)for n in rr['modules']],'cached':[z.identifier(n)for n in rr['cached']],'source_paths':[[z.identifier(n),z.source(p,root,files)]for n,p in sorted(rr['source_paths'].items())],'source_fingerprints':[[z.identifier(n),h]for n,h in sorted(rr['source_fingerprints'].items())],'errors':[[z.identifier(n),z.diagnostic(e,root)]for n,e in sorted(rr['errors'].items())],'cycle_members_sha256':commit('cycle_members',rr['cycle_members'])}}
 owners=[z.owner(r)for r in assets['owners']]
 refs=[z.reference(r,assets,aliases)for r in assets['refs']]
 types=[z.typed(r)for r in assets['types']]
 constraints=[z.typed(r)for r in assets['object_constraints']]
 mods=[]
 for mod,obj in sorted(assets['modules'].items()):
  mods.append({'module':z.identifier(mod),'canonical_sha256':assets['canonhash'][mod+'.json'],'raw_sha256':assets['rawhash'][mod+'.json'],'warning_count':len(obj.get('warnings',[])),'imports':z.structural(obj['imports']),'module_fields_sha256':[[z.identifier(k),commit('module_field',a)]for k,a in sorted(obj.items())]})
 result={'batch':batch,'mode':mode,'commitments':commitments,'targets':target_rows,'dependency_result_rows':rows,'source_trace':trace,'asset_hashes':[[z.identifier(k),assets['rawhash'][k],assets['canonhash'][k],assets['raw_with_version063'][k]]for k in sorted(assets['rawhash'])],'modules':mods,'owner_rows':owners,'references':refs,'types':types,'object_constraints':constraints,'index_unique_count':len(assets['unique_index']),'cache_rows':[[z.identifier(k),dict(cache[k])]for k in sorted(cache)],'grammar':grammar,'unknown_structural_values':dict(sorted(z.unknown.items()))}
 return result

def compact_arms(A,B):
 # Per-module content-addressed structural rows retain all evidence while
 # avoiding duplicated unchanged modules across arms. Every segment's
 # domain-separated hash is a deterministic commitment to its ordered rows.
 tables={}
 kinds=('owner_rows','references','types','object_constraints')
 for a in (A,B):
  for k in kinds:
   rows=a[k];refs=[];group=[];previous=None
   def add_group(rows):
    if not rows:return
    key=commit('table_segment_'+k,rows)
    if key in tables:assert tables[key]=={'table':k,'rows':rows}
    else:tables[key]={'table':k,'rows':rows}
    refs.append({'sha256':key,'count':len(rows)})
   for row in rows:
    module=canonical(row[0])
    if previous is not None and module!=previous:
     add_group(group);group=[]
    group.append(row);previous=module
   add_group(group)
   a[k]={'encoding':'ordered_module_segments_v1','count':len(rows),'segments':refs}
 return tables
def expand_table(arm,k,tables):
 ref=arm[k];assert ref['encoding']=='ordered_module_segments_v1'
 out=[]
 for part in ref['segments']:
  table=tables[part['sha256']]
  assert table['table']==k and len(table['rows'])==part['count'] and commit('table_segment_'+k,table['rows'])==part['sha256']
  out.extend(table['rows'])
 assert len(out)==ref['count']
 return out

# Second egress boundary: exact field sets and bounded structural-only values.
# The public exporter independently parses the gzip then invokes this validator
# before writing a canonical new artifact; unknown schema is an explicit HOLD.
def _shape(x,fields,optional=()):
 assert type(x)is dict and set(fields)<=set(x)<=set(fields)|set(optional)
def _hex(x):assert isinstance(x,str)and HEX.fullmatch(x)
def _int(x):assert type(x)is int and -(2**63)<=x<=2**64-1
def _bool(x):assert type(x)is bool
def _nullable_hash(x):
 if x is not None:_hex(x)
def _token(x):
 if type(x)is dict:
  _shape(x,{'opaque_sha256'});_hex(x['opaque_sha256'])
 else:assert isinstance(x,str)and (ID.fullmatch(x)or x in OTYPES or x in TOKENS)
def _rel(x):
 if x is None:return
 if type(x)is dict:_token(x);return
 assert isinstance(x,str)and 0<len(x)<=4096 and all(ID.fullmatch(q)and q not in ('.','..')for q in x.split('/'))
def _struct(x,depth=0):
 assert depth<=20
 if x is None or type(x)is bool:return
 if type(x)is int:_int(x);return
 if type(x)is str:_token(x);return
 if type(x)is list:
  assert len(x)<=1_000_000
  for v in x:_struct(v,depth+1)
  return
 assert type(x)is dict and len(x)<=1_000_000
 if set(x)=={'opaque_sha256'}:_hex(x['opaque_sha256']);return
 for k,v in x.items():
  assert isinstance(k,str)and ID.fullmatch(k);_struct(v,depth+1)
def _hashrow(x,n):
 assert type(x)is list and len(x)==n
 _token(x[0])
 for y in x[1:]:_hex(y)
def _status(st):
 assert st in ('compiled','cached','failed','missing','skipped')
def _counts(d):
 assert type(d)is dict and set(d)<={'compiled','cached','failed','missing','skipped'}
 for k,n in d.items():_int(n);assert n>=0
def _diag(x):
 if x is None:return
 _shape(x,{'sha256'},{'error_type','line','column'});_hex(x['sha256'])
 for k in ('line','column'):
  if k in x and x[k]is not None:_int(x[k]);assert x[k]>=0
 if 'error_type'in x:_token(x['error_type'])
def _fingerprint(h):assert isinstance(h,str)and re.fullmatch(r'[0-9a-f]{64}(:permissive)?',h)
def _unknown(d):
 assert type(d)is dict and set(d)<={'identifier','integer_bound','structural_string','structural_mapping_key','structural_value','numeric_oid','opaque_oid_path','source_path','source_identity','status'}
 for n in d.values():_int(n);assert n>=0
COMMITMENT_LABELS={'requested_targets','exact_target_order','full_ordered_result_rows','normalized_result_groups','normalized_trace','normalized_target_ledger','raw_output_hash_map','canonical_asset_hash_map','all_owner_rows','absolute_unique_oid_index','ordered_reference_rows','typed_constraint_rows','object_constraint_rows'}
def _arm(x):
 _shape(x,{'batch','mode','commitments','targets','dependency_result_rows','source_trace','asset_hashes','modules','owner_rows','references','types','object_constraints','index_unique_count','cache_rows','grammar','unknown_structural_values','status_counts'})
 _int(x['batch']);assert x['mode'] in ('strict','permissive');_counts(x['status_counts'])
 _shape(x['commitments'],COMMITMENT_LABELS)
 for h in x['commitments'].values():_hex(h)
 for r in x['targets']:
  _shape(r,{'requested','declared','source','pinned_source','pinned_sha256','status','classification','direct_success','ledger_sha256','result_sha256','diagnostic','artifact_sha256','manifest_sha256','index_sha256'})
  for k in ('requested','declared','classification'):_token(r[k])
  _rel(r['source']);assert type(r['pinned_source'])is list
  for k in r['pinned_source']:_token(k)
  _status(r['status']);_bool(r['direct_success']);_diag(r['diagnostic'])
  for k in ('pinned_sha256','ledger_sha256','result_sha256'):_hex(r[k])
  for k in ('artifact_sha256','manifest_sha256','index_sha256'):_nullable_hash(r[k])
 for r in x['dependency_result_rows']:
  _shape(r,{'name','status','source','row_sha256'});_token(r['name']);_status(r['status']);_rel(r['source']);_hex(r['row_sha256'])
 tr=x['source_trace'];_shape(tr,{'fetches','parsed','cache_hits','resolver'})
 for r in tr['fetches']:
  _shape(r,{'requested','event_sha256'},{'source','source_text_hash','diagnostic'});_token(r['requested']);_hex(r['event_sha256'])
  if 'source'in r:_rel(r['source']);_hex(r['source_text_hash']);assert 'diagnostic'not in r
  else:_diag(r['diagnostic']);assert 'source_text_hash'not in r
 for n,events in tr['parsed']:
  _token(n)
  for r in events:
   if 'diagnostic'in r:_shape(r,{'diagnostic'});_diag(r['diagnostic'])
   else:_shape(r,{'event_sha256','declared'});_hex(r['event_sha256']);_token(r['declared'])
 for n,events in tr['cache_hits']:
  _token(n)
  for r in events:
   _shape(r,{'declared','fingerprint_requested','allow_permissive','event_sha256'})
   _token(r['declared']);_fingerprint(r['fingerprint_requested']);_bool(r['allow_permissive']);_hex(r['event_sha256'])
 rr=tr['resolver'];_shape(rr,{'aliases','modules','cached','source_paths','source_fingerprints','errors','cycle_members_sha256'})
 for n,d in rr['aliases']:_token(n);_token(d)
 for n in rr['modules']+rr['cached']:_token(n)
 for n,d in rr['source_paths']:_token(n);_rel(d)
 for n,h in rr['source_fingerprints']:_token(n);_fingerprint(h)
 for n,e in rr['errors']:_token(n);_diag(e)
 _hex(rr['cycle_members_sha256'])
 for r in x['asset_hashes']:_hashrow(r,4)
 for r in x['modules']:
  _shape(r,{'module','canonical_sha256','raw_sha256','warning_count','imports','module_fields_sha256'})
  _token(r['module']);_hex(r['canonical_sha256']);_hex(r['raw_sha256']);_int(r['warning_count']);_struct(r['imports'])
  for f in r['module_fields_sha256']:_hashrow(f,2)
 for k,e in x['cache_rows']:
  _token(k);_shape(e,{'declared','fingerprint','schema','bytes','sha256','normalized_payload_sha256','raw_with_schema4_sha256'})
  _token(e['declared']);_fingerprint(e['fingerprint']);assert e['schema']==4 and type(e['schema'])is int
  _int(e['bytes']);assert 0<=e['bytes']<=128*2**20
  for n in ('sha256','normalized_payload_sha256','raw_with_schema4_sha256'):_hex(e[n])
  assert e['raw_with_schema4_sha256']==e['sha256']
 for name,g in x['grammar'].items():
  assert re.fullmatch(r'smiv[12]_py312_lark1[.]3[.]1_[0-9a-f]{12}[.]lalr',name)
  _shape(g,{'bytes','sha256','header_sha256','cache_path_sha256'});_int(g['bytes']);_hex(g['sha256']);_hex(g['header_sha256']);_hex(g['cache_path_sha256'])
 _int(x['index_unique_count']);_unknown(x['unknown_structural_values'])
def _table_row(kind,row):
 assert type(row)is list
 if kind=='owner_rows':
  assert len(row)==10;_token(row[0]);assert row[1]in ('objects','notifications');_token(row[2]);_bool(row[3])
  if row[4] is not None:
   if type(row[4])is dict:_token(row[4])
   else:assert isinstance(row[4],str)and OID.fullmatch(row[4])
  _struct(row[5]);_token(row[6]);_token(row[7]);_bool(row[8]);_struct(row[9])
 elif kind=='references':
  assert len(row)==6;_token(row[0]);assert row[1]in ('objects','notifications');_token(row[2]);assert row[3]in ('index','augments','members','enterprise');_struct(row[4])
  for w in row[5]:
   _shape(w,{'provider_candidates','resolved'})
   for n in w['provider_candidates']:_token(n)
   for m,sec,sym,oid in w['resolved']:
    _token(m);assert sec in ('objects','notifications');_token(sym)
    assert oid is None or isinstance(oid,str)and OID.fullmatch(oid)
 elif kind=='types':
  assert len(row)==3;_token(row[0]);_token(row[1]);_struct(row[2])
 else:
  assert kind=='object_constraints' and len(row)==4;_token(row[0]);assert row[1]in ('objects','notifications');_token(row[2]);_struct(row[3])
  v=row[3].get('syntax') if isinstance(row[3],dict) else None
  if isinstance(v,dict) and v.get('kind')=='sequence_of_entry':
   _shape(v,{'kind','entry','provider','source_scalar_sha256'});_token(v['provider'])
   assert re.fullmatch(r'[A-Z](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,62}',v['entry'],re.ASCII)
   assert v['source_scalar_sha256']==commit('opaque_value','SEQUENCE OF '+v['entry'])

PROTOCOL='TSMI-V064-FORMATTER-CORPUS-V1'
HOLDS={'historical_baseline_mismatch','unexpected_target_behavior','changed_normalized_export_bytes','changed_exact_native_cache','changed_status_counts','changed_direct_success'}|{'changed_'+k for k in COMMITMENT_LABELS if k!='raw_output_hash_map'}
ABORT_HOLDS=frozenset('abort_'+k for k in ('history','provenance','source','receipt','targets','artifacts','cache','policy','schema','export','control','grammar'))
def validate_public_proof(x):
 _shape(x,{'protocol','mode','batch','historical_match','provenance','builds','A','B','delta','hold_codes','no_timing','shared_structural_tables'})
 assert x['protocol']==PROTOCOL and x['mode']in ('strict','permissive') and type(x['batch'])is int and 0<=x['batch']<=9
 assert x['no_timing']is True and type(x['historical_match']) is bool and type(x['hold_codes'])is list and sorted(set(x['hold_codes']))==x['hold_codes'] and set(x['hold_codes'])<=HOLDS
 _shape(x['builds'],{'A','B'})
 for arm,r in x['builds'].items():
  _shape(r,{'schema','source_sha','wheel_sha256','sdist_sha256','version','runtime_files','wheel_members','python_binary_sha256','lock_sha256'})
  assert r['schema']=='tsmi-correctness-build-v1' and r['version']==('0.6.3' if arm=='A' else '0.6.4') and 1<=r['runtime_files']<=120 and 4<=r['wheel_members']<=160 and re.fullmatch('[0-9a-f]{40}',r['source_sha'])
  for k in ('wheel_sha256','sdist_sha256','python_binary_sha256','lock_sha256'):_hex(r[k])
 pr=x['provenance'];_shape(pr,{'runner_os','runner_environment','run_id','run_attempt','workflow_sha','runner_image','kernel','python_version','toolchain_sha256','refs','trees','runtime','corpus','corpus_manifest_sha256','inputs_lock_sha256','runtime_lock_sha256','build_lock_sha256','resources'})
 assert pr['runner_os']=='ubuntu-24.04'and pr['runner_environment']=='github-hosted'and pr['run_attempt']==1 and pr['python_version']=='3.12.16'
 _int(pr['run_id']);assert re.fullmatch('[0-9a-f]{40}',pr['workflow_sha']) and re.fullmatch(r'[0-9.,_-]{1,64}',pr['runner_image']) and re.fullmatch(r'[A-Za-z0-9_.+-]{1,128}',pr['kernel'])
 for k in ('toolchain_sha256','corpus_manifest_sha256','inputs_lock_sha256','runtime_lock_sha256','build_lock_sha256'):_hex(pr[k])
 for k,names in [('refs',{'baseline','candidate'}),('trees',{'A','B'}),('runtime',{'A','B'})]:
  _shape(pr[k],names)
  for h in pr[k].values():assert re.fullmatch('[0-9a-f]{40}',h)
 co=pr['corpus'];_shape(co,{'commit','sha256','compressed_bytes','unpacked_mib_bytes','mib_files'});assert re.fullmatch('[0-9a-f]{40}',co['commit']);_hex(co['sha256'])
 for k in ('compressed_bytes','unpacked_mib_bytes','mib_files'):_int(co[k])
 r=pr['resources'];_shape(r,{'cpu_a','cpu_b','host_mem_bytes','initial_disk_free_bytes','service_memory_max','worker_address_space_max','tasks_max','cpu_quota_percent_per_arm'})
 for k in ('cpu_a','cpu_b'):assert re.fullmatch('[0-9]+,[0-9]+',r[k])
 for k in set(r)-{'cpu_a','cpu_b'}:_int(r[k])
 # Independent egress-side source and resource binding, not just syntactic hashes.
 import stage_inputs
 frozen=stage_inputs.load_case()
 assert pr['run_id']>0 and pr['corpus_manifest_sha256']=='e1cf72bf236d437afddcc8885e692c8eeca77e6baf2843ab376115931b1c2b45'
 assert pr['corpus']=={'commit':'511b1b61a75a7b485be817f888434a9ac23a628b','sha256':'9cd6b8b9e24fec81396c8d857350b83b4185062d053f3426cbcafedd34415f68','compressed_bytes':88696291,'unpacked_mib_bytes':433878906,'mib_files':4984}
 assert pr['build_lock_sha256']=='d50adec8aad0d341f9d835e7d0a1b2987d62f7e7fa86c6b9bba259876c9fb27c' and pr['runtime_lock_sha256']=='01d7739766d62f391a4f815b1dea0a9b3a3a4ea1785f58698540028ffff780c4' and pr['inputs_lock_sha256']=='016245f8c84b4d32ed9f66446bc09de2c5985e83361e57078757a36fb9b5c167'
 assert r['host_mem_bytes']>=13*1024**3 and r['initial_disk_free_bytes']>=6*1024**3
 assert (r['service_memory_max'],r['worker_address_space_max'],r['tasks_max'],r['cpu_quota_percent_per_arm'])==(6*1024**3,4*1024**3,128,200)
 assert len({int(v) for label in ('cpu_a','cpu_b') for v in r[label].split(',')})==4
 assert x['builds']['A']['python_binary_sha256']==x['builds']['B']['python_binary_sha256']
 for arm,label in (('A','baseline'),('B','candidate')):
  expected=frozen[label];build=x['builds'][arm]
  assert build['source_sha']==pr['refs'][label]==expected['commit'] and pr['trees'][arm]==expected['tree'] and pr['runtime'][arm]==expected['runtime_tree']
  assert build['lock_sha256']==pr['inputs_lock_sha256'] and all(build[k]==expected[k] for k in ('version','wheel_sha256','sdist_sha256','runtime_files','wheel_members'))
 tables=x['shared_structural_tables'];used=set()
 kinds=('owner_rows','references','types','object_constraints')
 for label in ('A','B'):
  a=x[label];assert all(type(row[1]['schema']) is int and row[1]['schema']==4 for row in a['cache_rows'])
  _arm(a);assert sum(a['status_counts'].values())==len(a['targets'])==(320 if x['batch']==9 else 500);assert a['batch']==x['batch'] and a['mode']==x['mode']
  for k in kinds:
   ref=a[k];_shape(ref,{'encoding','count','segments'});assert ref['encoding']=='ordered_module_segments_v1'
   total=0
   for seg in ref['segments']:
    _shape(seg,{'sha256','count'});_hex(seg['sha256']);_int(seg['count']);used.add(seg['sha256'])
    table=tables[seg['sha256']];_shape(table,{'table','rows'});assert table['table']==k and seg['count']==len(table['rows']);total+=seg['count']
   assert total==ref['count']
 assert used==set(tables)
 for key,table in tables.items():
  _hex(key);assert table['table']in kinds and commit('table_segment_'+table['table'],table['rows'])==key
  for row in table['rows']:_table_row(table['table'],row)
 # Reconstruct exact imported/local type ownership from the transmitted
 # structural type segments and source-selected alias map. No code/IO.
 for a in (x['A'],x['B']):
  aliases=dict(a['source_trace']['resolver']['aliases'])
  local={m['module']:set() for m in a['modules']}
  for seg in a['types']['segments']:
   for n,t,_ in tables[seg['sha256']]['rows']:
    local[n].add(t)
  mods={m['module']:m for m in a['modules']};wanted={}
  for n,m in mods.items():
   choices=collections.defaultdict(set)
   for t in local[n]:choices[t].add(n)
   for pr,syms in m['imports'].items():
    q=aliases.get(pr,pr)
    for t in syms:choices[t].add(q)
   wanted[n]={}
   for t,choiceset in choices.items():
    if len(choiceset)==1:
     q=next(iter(choiceset))
     if t in local.get(q,set()):wanted[n][t]=q
  for seg in a['object_constraints']['segments']:
   for n,_,_,fields in tables[seg['sha256']]['rows']:
    v=fields.get('syntax')
    if type(v)is dict and v.get('kind')=='sequence_of_entry':assert wanted[n].get(v['entry'])==v['provider']
 import focused_policy as policy
 assert policy.core.json_equal(x['delta'],policy.audit_public(x['A'],x['B']))
 # Independently bind the public A facts to the immutable historical package rows.
 raw=(Path(__file__).resolve().parent/'release-checked-commitments.json').read_bytes()
 assert digest(raw)=='c1cd09f9950523345c98759680f4a0e3c1cb5dff7ff251ee26496912a7522e67'
 h=oracle.js(raw)['modes'][x['mode']]['batches'][x['batch']];a=x['A'];ce=dict(a['cache_rows']);assert len(ce)==len(a['cache_rows'])
 historical=policy.core.json_equal(a['commitments'],h['commitments']) and policy.core.json_equal(a['status_counts'],h['status_counts']) and len(ce)==h['native_keys'] and cache_commit(ce,False)==h['historical_native_cache_rows'] and len(a['asset_hashes'])==h['assets'] and a['index_unique_count']==h['unique_index_entries'] and len(a['targets'])==h['targets']
 assert x['historical_match'] is historical

 assert set(x['hold_codes'])==set(x['delta']['mismatches'])|({'historical_baseline_mismatch'} if not x['historical_match'] else set())|({'unexpected_target_behavior'} if any(arm['status_counts'].get(k,0) for arm in (x['A'],x['B']) for k in ('missing','skipped')) else set())
 return True
