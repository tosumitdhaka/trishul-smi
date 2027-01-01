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

def raw_assets(items):
 """Independent raw JSON parse + owner grouping, not ev.bundle's index loop."""
 owners=[]; refs=[];types=[]; object_constraints=[]; rawhash={}; canonhash={}; modules={}; index_obj=None;manifest=None
 for name,raw in items:
  assert name not in rawhash and PurePosixPath(name).name==name and name.endswith('.json')
  obj=oracle.js(raw);rawhash[name]=digest(raw)
  assert obj['producer_version']=='0.6.3' and obj['generated_by']=='trishul-smi' and obj['schema_version']=='1.1' and obj['generated_at']=='1970-01-01T00:00:00Z'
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
 return {'rawhash':rawhash,'canonhash':canonhash,'modules':modules,'owners':owners,'refs':refs,'types':types,'object_constraints':object_constraints,'unique_index':rebuilt,'all_owners':dict(grouped),'manifest':manifest}

def batch_commitments(rec,ledger,hs,assets,corpus_root,targets):
 assert set(targets)==set(ledger) and len(targets)==len(ledger) and hs==assets['canonhash']
 return {'requested_targets':commit('requested_targets',list(ledger)),'exact_target_order':commit('exact_target_order',targets),'full_ordered_result_rows':commit('full_ordered_result_rows',oracle.norm(rec['rows'],corpus_root)),'normalized_result_groups':commit('normalized_result_groups',oracle.groups(rec['rows'],corpus_root)),'normalized_trace':commit('normalized_trace',oracle.norm(rec['trace'],corpus_root)),'normalized_target_ledger':commit('normalized_target_ledger',oracle.norm(ledger,corpus_root)),'raw_output_hash_map':commit('raw_output_hash_map',assets['rawhash']),'canonical_asset_hash_map':commit('canonical_asset_hash_map',hs),'all_owner_rows':commit('all_owner_rows',assets['owners']),'absolute_unique_oid_index':commit('absolute_unique_oid_index',assets['unique_index']),'ordered_reference_rows':commit('ordered_reference_rows',assets['refs']),'typed_constraint_rows':commit('typed_constraint_rows',assets['types']),'object_constraint_rows':commit('object_constraint_rows',assets['object_constraints'])}

def cache_commit(entries,full):
 fields=('declared','fingerprint','schema','bytes','sha256') if not full else ('declared','fingerprint','schema','bytes','sha256','normalized_payload_sha256','raw_with_schema4_sha256')
 rows=[[k,{f:entries[k][f]for f in fields}]for k in sorted(entries)]
 return commit('exact_native_cache_rows' if full else 'historical_native_cache_rows',rows)

class Sanitizer:
 """Structural, no free-form messages/text. Unknown values hashed and counted."""
 def __init__(self):self.unknown=collections.Counter()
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
  return [self.identifier(r[0]),*[self.structural(x)for x in r[1:]]]

def sanitized_arm(result,ledger,assets,cache,grammar,root,manifest,commitments,batch,mode):
 z=Sanitizer();aliases=result['trace']['resolver']['aliases'];files={r['path'] for r in manifest['files']}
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
 result={'batch':batch,'mode':mode,'commitments':commitments,'targets':target_rows,'dependency_result_rows':rows,'source_trace':trace,'asset_hashes':[[z.identifier(k),assets['rawhash'][k],assets['canonhash'][k]]for k in sorted(assets['rawhash'])],'modules':mods,'owner_rows':owners,'references':refs,'types':types,'object_constraints':constraints,'index_unique_count':len(assets['unique_index']),'cache_rows':[[z.identifier(k),dict(cache[k])]for k in sorted(cache)],'grammar':grammar,'unknown_structural_values':dict(sorted(z.unknown.items()))}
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
 _shape(x,{'batch','mode','commitments','targets','dependency_result_rows','source_trace','asset_hashes','modules','owner_rows','references','types','object_constraints','index_unique_count','cache_rows','grammar','unknown_structural_values'})
 _int(x['batch']);assert x['mode']=='permissive'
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
 for r in x['asset_hashes']:_hashrow(r,3)
 for r in x['modules']:
  _shape(r,{'module','canonical_sha256','raw_sha256','warning_count','imports','module_fields_sha256'})
  _token(r['module']);_hex(r['canonical_sha256']);_hex(r['raw_sha256']);_int(r['warning_count']);_struct(r['imports'])
  for f in r['module_fields_sha256']:_hashrow(f,2)
 for k,e in x['cache_rows']:
  _token(k);_shape(e,{'declared','fingerprint','schema','bytes','sha256','normalized_payload_sha256','raw_with_schema4_sha256'})
  _token(e['declared']);_fingerprint(e['fingerprint']);assert e['schema']in (4,5)and type(e['schema'])is int
  _int(e['bytes']);assert 0<=e['bytes']<=128*2**20
  for n in ('sha256','normalized_payload_sha256','raw_with_schema4_sha256'):_hex(e[n])
 for name,g in x['grammar'].items():
  assert re.fullmatch(r'smiv[12]_py312_lark1[.]3[.]1_[0-9a-f]{12}[.]lalr',name)
  _shape(g,{'bytes','sha256'});_int(g['bytes']);_hex(g['sha256'])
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
def validate_public_proof(x):
 _shape(x,{'protocol','mode','batch','baseline_historical_match','candidate_prefix_reconstruction_match','provenance','builds','candidate_prefix_counted','candidate_suffix_counted','baseline_status','candidate_status','baseline_cache_historical_commitment','candidate_cache_raw_commitment','A','B','delta','new_root_screens','review_status','no_timing','shared_structural_tables'})
 assert x['protocol']=='TSMI-CORRECTNESS-V1' and x['mode']=='permissive' and type(x['batch'])is int and 0<=x['batch']<=9
 assert x['review_status']=='HOLD_PENDING_INDEPENDENT_CLASSIFICATION' and x['no_timing']is True
 _bool(x['baseline_historical_match'])
 if x['batch']==0:assert x['candidate_prefix_reconstruction_match']in (True,False) and x['candidate_prefix_counted']is False and x['candidate_suffix_counted']is False
 else:assert x['candidate_prefix_reconstruction_match']is None and x['candidate_prefix_counted']is None and x['candidate_suffix_counted']is True
 _counts(x['baseline_status']);_counts(x['candidate_status']);_hex(x['baseline_cache_historical_commitment']);_hex(x['candidate_cache_raw_commitment'])
 _shape(x['builds'],{'A','B'})
 for r in x['builds'].values():
  _shape(r,{'schema','source_sha','wheel_sha256','sdist_sha256','version','runtime_files','wheel_members','python_binary_sha256','lock_sha256'})
  assert r['schema']=='tsmi-correctness-build-v1' and r['version']=='0.6.3' and r['runtime_files']==45 and r['wheel_members']==50 and re.fullmatch('[0-9a-f]{40}',r['source_sha'])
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
 tables=x['shared_structural_tables'];used=set()
 kinds=('owner_rows','references','types','object_constraints')
 for a in (x['A'],x['B']):
  _arm(a);assert a['batch']==x['batch'] and a['mode']==x['mode']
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
 d=x['delta'];_shape(d,{'new_direct','lost_direct','changed_surviving','canonical_asset_delta','raw_asset_delta','unique_index_delta_counts','index_owner_deltas','all_owner_set_changed_count','field_deltas','source_trace_delta_sha256','source_trace_delta_categories','result_row_delta_sha256','target_ledger_delta_sha256','native_cache_delta_sha256','native_cache_added','native_cache_lost','native_cache_changed','native_cache_raw_beyond_epoch_changed','automatic_hold_codes','new_changed_structural_unknown_counts','unknown_structural_values'})
 for k in ('new_direct','lost_direct','changed_surviving'):
  for n in d[k]:_token(n)
 for k in ('canonical_asset_delta','raw_asset_delta'):
  _shape(d[k],{'added','removed','changed'})
  for rows in d[k].values():
   for n in rows:_token(n)
 _shape(d['unique_index_delta_counts'],{'added','removed','changed'})
 for n in d['unique_index_delta_counts'].values():_int(n)
 for oid,before,after in d['index_owner_deltas']:
  assert isinstance(oid,str)and OID.fullmatch(oid);_struct(before);_struct(after)
 for n,r in d['field_deltas'].items():
  _token(n)
  if n in ('manifest.json','oid_index.json'):_shape(r,{'prior_sha256','candidate_sha256'});_hex(r['prior_sha256']);_hex(r['candidate_sha256'])
  else:
   _shape(r,{'typed_field_delta_sha256','changed_field_names'});_hex(r['typed_field_delta_sha256'])
   for k in r['changed_field_names']:_token(k)
 for k in ('source_trace_delta_sha256','result_row_delta_sha256','target_ledger_delta_sha256','native_cache_delta_sha256'):_hex(d[k])
 assert set(d['source_trace_delta_categories'])<={'fetches','parsed','cache_hits','resolver'}
 for k in ('all_owner_set_changed_count','native_cache_added','native_cache_lost','native_cache_changed'):_int(d[k])
 for row in d['native_cache_raw_beyond_epoch_changed']:
  assert len(row)==2;_token(row[0]);assert len(row[1])==2
  for h in row[1]:_hex(h)
 assert set(d['automatic_hold_codes'])<={'new_or_changed_structural_opaque_values','lost_direct','changed_surviving_root','unexpected_new_target','existing_artifact_changed_or_removed','index_owner_removed_or_reassigned','existing_oid_owner_set_changed','new_ambiguous_oid','native_cache_lost_or_changed','historical_baseline_mismatch','candidate_prefix_reconstruction_mismatch','new_root_absolute_or_reference_witness_missing'}
 _unknown(d['new_changed_structural_unknown_counts']);_unknown(d['unknown_structural_values'])
 for n,r in x['new_root_screens'].items():
  _token(n);_shape(r,{'screen_sha256','missing_absolute','missing_provider_artifacts','missing_ref_witnesses_sha256','missing_ref_count','screen_only'})
  _hex(r['screen_sha256']);_hex(r['missing_ref_witnesses_sha256']);_struct(r['missing_absolute']);_struct(r['missing_provider_artifacts']);_int(r['missing_ref_count']);assert r['screen_only']is True
 return True
