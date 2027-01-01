"""Hosted corpus proof adapter; exact #111 perm prefix reconstruction + missing suffix.
Candidate compilation only under reviewed isolated launcher, never during unit checks.
"""
from __future__ import annotations
if not __debug__:raise RuntimeError('optimized interpreter forbidden')
import argparse,collections,gzip,hashlib,json,os,re,resource,shutil,signal,stat,subprocess,sys,time,zipfile
from pathlib import Path
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))  # exact sealed trusted controller source under python -I
import proof_core as c,public_proof as p,evidence as ev,oracle
HISTORY=HERE/'historical_commitments.json'
EXPECTED_A='59be58f911b7d14e027cbd59c8061fccf0638d7c3f3acfacf5822bfe032db71e'
EXPECTED_B='28c06337659df153ab7ec1d812aabdbbcacc523397006437b5a76eba29634a1b'
NAMESPACE={'A':('compiled-python',4),'B':('compiled-python-v5',5)}
BATCHES=tuple(range(10));MODES=('permissive',)
MAX_FILE=128*2**20
MAX_TOTAL=1024**3
MAX_EXPORT=100*2**20
ALLOWED_NEW={'DLINKSW-DOT1X-EXT-MIB','DLINKSW-MAC-AUTH-MIB','DLINKSW-NETWORK-ACCESS-MIB','DLINKSW-WEB-AUTH-MIB'}
def require(condition,code):
 if not condition:raise ValueError(code)
def read(path,max_bytes=MAX_FILE):
 # Regular no-follow reads with upper bound; arm workspace is not trusted.
 fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
 with os.fdopen(fd,'rb') as h:
  info=os.fstat(h.fileno());require(stat.S_ISREG(info.st_mode) and info.st_nlink==1 and 0<=info.st_size<=max_bytes,'unsafe_file')
  raw=h.read(info.st_size+1);require(len(raw)==info.st_size,'file_changed')
 return raw
def load(path,max_bytes=MAX_FILE):return oracle.js(read(path,max_bytes))
def write(path,value):
 raw=p.canonical(value)+b'\n'
 with path.open('xb') as h:h.write(raw)
def state_write(path,value):
 tmp=path.with_name(path.name+'.next')
 require(not tmp.exists(),'state_temp_exists')
 write(tmp,value);tmp.replace(path)
def hist():
 h=load(HISTORY,1<<20)
 require(h['protocol']=='TSMI-CORRECTNESS-V1' and h['mode']=='permissive' and h['corpus_manifest_sha256']==c.MANIFEST_SHA,'historical_protocol')
 require(len(h['baseline_batches'])==10 and [r['batch']for r in h['baseline_batches']]==list(BATCHES),'historical_order')
 require(h['prefix_expected']['native_keys']==584 and h['baseline_final_cache_keys']==4679 and h['suffix_indices']==list(range(1,10)),'historical_scope')
 return h
def check_dir(path):
 require(path.is_dir()and not path.is_symlink(),'unsafe_directory');return path
def check_mode(mode,batch):
 require(mode in MODES and type(batch)is int and batch in BATCHES,'mode_or_batch')
def work_paths(work,batch):
 check_dir(work);return work/f'batch-{batch:02d}'
def read_source(input):
 # source corpus sealed by launcher. Exact deterministic manifest, not a
 # transferred private corpus list.
 return c.bind(check_dir(input/'mibs'))
def env(home):
 # No GH metadata, tokens, or ambient credentials forwarded into child.
 out={'HOME':str(home),'PATH':'/usr/bin:/bin','LC_ALL':'C.UTF-8','LANG':'C.UTF-8','NO_COLOR':'1','COLUMNS':'200','PYTHONHASHSEED':'42','TZ':'UTC','PYTHONDONTWRITEBYTECODE':'1','PIP_NO_INDEX':'1','PIP_DISABLE_PIP_VERSION_CHECK':'1','SOURCE_DATE_EPOCH':'946684800'}
 # Launcher sets only trusted runtime library directory for GH toolcache Python.
 if os.environ.get('LD_LIBRARY_PATH'):out['LD_LIBRARY_PATH']=os.environ['LD_LIBRARY_PATH']
 return out
def cfg_for(work,batch,mode):
 d=work_paths(work,batch);cache=work/'cache'
 return {'version':'0.6.3','kind':'api','out':str(d/'output'),'record':str(d/'results.json'),'names':c.N[batch*500:(batch+1)*500],'dirs':[str(c.C/q)for q in c.M['directory_order']],'files':[],'cache':str(cache),'permissive':mode=='permissive','no_texts':False,'ttl0':False,'trace':True}
def grammar_hashes(folder,input,arm):
 check_dir(folder)
 src=check_dir(input/arm)
 expected=set()
 for dialect in ('smiv1','smiv2'):
  source=read(src/'trishul_smi/parser/grammar'/(dialect+'.lark'),1<<20).decode('utf8').replace('\r\n','\n').replace('\r','\n').encode('utf8')
  expected.add(f'{dialect}_py312_lark1.3.1_{p.digest(source)[:12]}.lalr')
 names={f.name for f in folder.iterdir()};require(names==expected,'grammar_inventory')
 return {name:{'bytes':len(raw),'sha256':p.digest(raw)}for name in sorted(names)for raw in [read(folder/name,MAX_FILE)]}
def arm_batch(a):
 check_mode(a.mode,a.batch);require(1<=a.seconds<=600,'child_timeout')
 read_source(a.input)
 w=a.work;d=work_paths(w,a.batch);require(not d.exists()and not d.is_symlink(),'batch_exists')
 # Previous batch directories remain; no replay or skipped warm state.
 require({x.name for x in w.glob('batch-*')}=={f'batch-{i:02d}' for i in range(a.batch)},'arm_batch_order')
 d.mkdir();(d/'output').mkdir();home=d/'home';home.mkdir()
 cache=w/'cache';grammar=w/'grammar'
 if a.batch==0:
  if not cache.exists():cache.mkdir()
  require(not list(check_dir(cache).iterdir()),'fresh_cache')
  if grammar.exists():require(not list(check_dir(grammar).iterdir()),'fresh_grammar')
 else:
  check_dir(cache);grammar_hashes(grammar,a.input,a.arm)
  gl=home/'.cache/trishul-smi/lark';gl.parent.mkdir(parents=True);shutil.copytree(grammar,gl)
 cfg=cfg_for(w,a.batch,a.mode);write(d/'config.json',cfg)
 py=w/'runtime/bin/python'
 require(py.is_file(),'missing_runtime')
 cpus=sorted(os.sched_getaffinity(0));require(len(cpus)==2,'cpu_affinity')
 def limits():
  resource.setrlimit(resource.RLIMIT_AS,(4*1024**3,4*1024**3));resource.setrlimit(resource.RLIMIT_FSIZE,(MAX_FILE,MAX_FILE))
 # All candidate stdout/error text stays ephemeral. Terminal returns fixed
 # stage code only, never exception content or executable output to workflow.
 with (d/'stdout.txt').open('xb')as so,(d/'stderr.txt').open('xb')as se:
  proc=subprocess.Popen([str(py),str(HERE/'child.py'),str(d/'config.json')],cwd=d,env=env(home),stdin=subprocess.DEVNULL,stdout=so,stderr=se,preexec_fn=limits,start_new_session=True)
  try:rc=proc.wait(timeout=a.seconds)
  except BaseException as e:
   try:os.killpg(proc.pid,signal.SIGKILL)
   except ProcessLookupError:pass
   proc.wait()
   if not isinstance(e,subprocess.TimeoutExpired):raise
   rc=124
 write(d/'receipt.json',{'arm':a.arm,'mode':a.mode,'batch':a.batch,'rc':rc,'cpus':cpus,'address_space_limit':4*1024**3,'file_size_limit':MAX_FILE,'timed':False})
 require(rc==0,'child_failed')
 if a.batch==0:
  gl=home/'.cache/trishul-smi/lark';grammar_hashes(gl,a.input,a.arm)
  if grammar.exists():require(not list(grammar.iterdir()),'fresh_grammar');grammar.rmdir()
  shutil.copytree(gl,grammar)
 grammar_hashes(grammar,a.input,a.arm)
 return 0

def build_receipt(input,work,arm):
 h=hist();r=load(work/'build.json',1<<20);base='baseline' if arm=='A' else 'candidate'
 require(r['schema']=='tsmi-correctness-build-v1' and r['source_sha']==h[base+'_commit'] and r['wheel_sha256']==h[base+'_wheel_sha256'] and r['runtime_files']==45 and r['version']=='0.6.3' and r['wheel_members']==50,'build_identity')
 require(all(p.HEX.fullmatch(r[k])for k in ('wheel_sha256','sdist_sha256','python_binary_sha256','lock_sha256')),'build_hash')
 stage=load(input/'provenance.json',1<<20)
 require(stage['inputs_lock_sha256']==r['lock_sha256'] and stage['runtime'][arm]==h[base+'_runtime_tree'],'build_lock_runtime')
 if arm=='B':require(r['sdist_sha256']=='fd0dfee1f03b13ab8abd8a89b6191ea7fe876d27964f773786c6141126a415c3','candidate_sdist')
 # Exact fixed scalar fields only, no arbitrary build metadata.
 return {k:r[k]for k in ('schema','source_sha','wheel_sha256','sdist_sha256','version','runtime_files','wheel_members','python_binary_sha256','lock_sha256')}
def stage_receipt(input):
 h=hist();s=load(input/'provenance.json',1<<20)
 require(s['schema']=='tsmi-correctness-stage-v1' and s['runner_os']=='ubuntu-24.04' and s['runner_environment']=='github-hosted' and s['run_attempt']==1 and type(s['run_id'])is int,'runner_stage')
 require(s['refs']['repo']=='tosumitdhaka/trishul-smi' and all(s['refs'][k]['sha']==h[k+'_commit']for k in ('baseline','candidate')),'stage_refs')
 require(s['trees']=={'A':'876cf1e7f971142ad8a8787649ba05911e88a314','B':'78128cb156cdda7ee7f7c7e405eb0afb80a3c5db'} and s['runtime']=={'A':h['baseline_runtime_tree'],'B':h['candidate_runtime_tree']},'stage_trees')
 require(s['corpus']=={'commit':c.CORPUS,'sha256':c.ARCHIVE,'compressed_bytes':88696291,'unpacked_mib_bytes':433878906,'mib_files':4984},'stage_corpus')
 require(all(p.HEX.fullmatch(s[k])for k in ('inputs_lock_sha256','build_lock_sha256','runtime_lock_sha256')) and re.fullmatch('[0-9a-f]{40}',s['workflow_sha']),'stage_lock')
 require(s['build_lock_sha256']=='d50adec8aad0d341f9d835e7d0a1b2987d62f7e7fa86c6b9bba259876c9fb27c' and s['runtime_lock_sha256']=='01d7739766d62f391a4f815b1dea0a9b3a3a4ea1785f58698540028ffff780c4' and s['inputs_lock_sha256']=='016245f8c84b4d32ed9f66446bc09de2c5985e83361e57078757a36fb9b5c167','exact_lock_sha')
 require(re.fullmatch(r'[0-9.,_-]{1,64}',s['runner_image']) and re.fullmatch(r'[A-Za-z0-9_.+-]{1,128}',s['kernel']) and isinstance(s['toolchain'],str)and s['toolchain'].startswith('3.12.16 '),'stage_environment')
 clean={'runner_os':s['runner_os'],'runner_environment':s['runner_environment'],'run_id':s['run_id'],'run_attempt':s['run_attempt'],'workflow_sha':s['workflow_sha'],'runner_image':s['runner_image'],'kernel':s['kernel'],'python_version':'3.12.16','toolchain_sha256':p.commit('toolchain',s['toolchain']),'refs':{'baseline':h['baseline_commit'],'candidate':h['candidate_commit']},'trees':s['trees'],'runtime':s['runtime'],'corpus':s['corpus'],'corpus_manifest_sha256':c.MANIFEST_SHA,'inputs_lock_sha256':s['inputs_lock_sha256'],'runtime_lock_sha256':s['runtime_lock_sha256'],'build_lock_sha256':s['build_lock_sha256']}
 res=s['resources'];require(all(type(res[k])is int and res[k]>=0 for k in ('host_mem_bytes','initial_disk_free_bytes','service_memory_max','worker_address_space_max','tasks_max','cpu_quota_percent_per_arm')),'resource_receipt')
 require(all(re.fullmatch('[0-9]+,[0-9]+',res[k])for k in ('cpu_a','cpu_b')),'cpu_sets')
 clean['resources']={k:res[k]for k in ('cpu_a','cpu_b','host_mem_bytes','initial_disk_free_bytes','service_memory_max','worker_address_space_max','tasks_max','cpu_quota_percent_per_arm')}
 return clean

def validate_ingress(rec,mode):
 # Public scalar copies only after fixed shape/status/trace checks. Anything
 # malformed is a generic HOLD; do not propagate attacker-controlled keys.
 trace=rec['trace'];require(set(trace)=={'fetches','parsed','cache_hits','resolver'},'trace_shape')
 rr=trace['resolver'];require(set(rr)=={'aliases','cached','source_paths','source_fingerprints','errors','cycle_members','modules'},'resolver_shape')
 allowed_status={'compiled','cached','failed','missing','skipped'}
 for row in rec['rows']:
  require(type(row['status'])is str and row['status']in allowed_status,'unsupported_status')
  require(type(row['name'])is str and c.MIB.fullmatch(row['name']),'result_name')
 errors={'error_type','error','line','column','hint'}
 for key in ('fetches','parsed','cache_hits'):
  require(isinstance(trace[key],dict),'trace_map')
  for n,events in trace[key].items():
   require(c.MIB.fullmatch(n) and type(events)is list,'trace_event_identity')
   for event in events:
    require(isinstance(event,dict),'trace_event_shape')
    keys=set(event)
    if key=='fetches':require(keys in ({'path','source_text_hash'},errors),'fetch_shape')
    elif key=='parsed':require(keys in ({'declared','warnings'},errors),'parse_shape')
    else:
     require(keys=={'declared','warnings','fingerprint_requested','allow_permissive'} and type(event['allow_permissive'])is bool,'cache_trace_shape')
 for obj in rr['errors'].values():require(isinstance(obj,dict) and set(obj)==errors,'resolver_error_shape')
 return allowed_status

def arm_records(input,work,arm,mode,batch,witnesses):
 build=build_receipt(input,work,arm)
 d=work_paths(work,batch);check_dir(d);out=check_dir(d/'output')
 cfg=load(d/'config.json',1<<20);require(c.json_equal(cfg,cfg_for(work,batch,mode)),'arm_config_drift')
 receipt=load(d/'receipt.json',1<<20);require(receipt['arm']==arm and receipt['mode']==mode and receipt['batch']==batch and receipt['rc']==0 and receipt['timed'] is False,'arm_receipt')
 require(receipt['address_space_limit']==4*1024**3 and receipt['file_size_limit']==MAX_FILE and len(receipt['cpus'])==2,'arm_caps')
 rec=load(d/'results.json');require(rec['affinity']==receipt['cpus'] and rec['version']=='0.6.3' and 'fatal' not in rec,'arm_result')
 # Prior pure validated source identity and cache witness semantics.
 allowed_status=validate_ingress(rec,mode)
 c.validate_emitted_sources(rec,c.C,mode,witnesses)
 c.safe_outputs(out,rec['rows'])
 # First oracle existing full module/index reconstruction.
 hs=ev.bundle(out,'0.6.3',rec['rows'],mode=='permissive')
 ll=ev.ledger(cfg['names'],c.F,c.C,rec,hs);c.validate_names(cfg['names'],rec,hs,ll)
 # Second independent owner grouping over exact same raw files; no new compile.
 total=0
 def items():
  nonlocal total
  for f in sorted(out.iterdir()):
   raw=read(f);total+=len(raw);require(total<=MAX_TOTAL,'output_total')
   yield f.name,raw
 assets=p.raw_assets(items());require(assets['canonhash']==hs,'independent_asset_disagreement')
 cache=c.validate_cache(check_dir(work/'cache'),*NAMESPACE[arm],witnesses)
 grammar=grammar_hashes(work/'grammar',input,arm)
 commitments=p.batch_commitments(rec,ll,hs,assets,str(c.C),cfg['names'])
 status=dict(collections.Counter(r['result'][0]['status']for r in ll.values()));require(set(status)<=allowed_status,'unsupported_target_status')
 return {'result':rec,'ledger':ll,'assets':assets,'cache':cache,'grammar':grammar,'commitments':commitments,'status':status,'cpus':receipt['cpus'],'build':build}

def compare(a,b):
 validate_ingress(a['result'],'permissive');validate_ingress(b['result'],'permissive')
 x=a['assets'];y=b['assets'];old=a['ledger'];new=b['ledger']
 new_names=sorted(k for k in new if new[k]['direct_success'] and not old[k]['direct_success'])
 lost=sorted(k for k in old if old[k]['direct_success'] and not new[k]['direct_success'])
 changed_common=sorted(k for k in old if old[k]['direct_success'] and new[k]['direct_success'] and old[k]['artifact_sha256']!=new[k]['artifact_sha256'])
 ad=c.mapping_delta(x['canonhash'],y['canonhash'])
 raw=c.mapping_delta(x['rawhash'],y['rawhash'])
 index=c.mapping_delta(x['unique_index'],y['unique_index'])
 all_owner_changed={k for k in x['all_owners'].keys()|y['all_owners'].keys() if not c.json_equal(sorted(x['all_owners'].get(k,[]),key=p.canonical),sorted(y['all_owners'].get(k,[]),key=p.canonical))}
 owner_keys=set(index['added'])|set(index['removed'])|set(index['changed'])|all_owner_changed
 owner_delta=[[k,x['all_owners'].get(k,[]),y['all_owners'].get(k,[])]for k in sorted(owner_keys)]
 z=p.Sanitizer()
 safe_owner_delta=[[k,z.structural(oldv),z.structural(newv)]for k,oldv,newv in owner_delta]
 field_deltas={}
 for k in ad['changed']:
  if k in ('manifest.json','oid_index.json'):
   # Complete old/new hash commitments and exact index owner delta retained;
   # manifest closure validated by both independent raw oracles.
   field_deltas[k]={'prior_sha256':x['canonhash'][k],'candidate_sha256':y['canonhash'][k]}
  else:
   name=k.removesuffix('.json');fields=c.module_fields(x['modules'][name],y['modules'][name])
   field_deltas[k]={'typed_field_delta_sha256':p.commit('module_field_deltas',fields),'changed_field_names':[z.identifier(n)for n in sorted(fields)]}
 source_delta=c.trace_compare(a['result'],b['result'],str(c.C))
 require(set(source_delta)<={'fetches','parsed','cache_hits','resolver'},'unsupported_trace_category')
 # No raw trace/error messages: source and diagnostic digests published by each arm.
 # Actual new roots' required missing-ref/provider/OID screen from existing
 # semantics uses private candidate output directory, returned via audit code below.
 cache=c.cache_delta(a['cache'],b['cache'])
 raw_cache_changed={k:[a['cache'][k]['sha256'],b['cache'][k]['raw_with_schema4_sha256']]for k in a['cache'].keys()&b['cache'].keys() if a['cache'][k]['sha256']!=b['cache'][k]['raw_with_schema4_sha256'] or a['cache'][k]['bytes']!=b['cache'][k]['bytes']}
 flags=[]
 new_modules={k.removesuffix('.json') for k in ad['added']+ad['changed'] if k not in ('manifest.json','oid_index.json')}
 changed_sanitizer=p.Sanitizer()
 for r in y['owners']:
  if r[0] in new_modules:changed_sanitizer.owner(r)
 for r in y['refs']:
  if r[0] in new_modules:changed_sanitizer.reference(r,y,b['result']['trace']['resolver']['aliases'])
 for r in y['types']+y['object_constraints']:
  if r[0] in new_modules:changed_sanitizer.typed(r)
 if changed_sanitizer.unknown:flags.append('new_or_changed_structural_opaque_values')
 if lost:flags.append('lost_direct')
 if changed_common:flags.append('changed_surviving_root')
 if set(new_names)-ALLOWED_NEW:flags.append('unexpected_new_target')
 if ad['removed'] or set(ad['changed'])-{'manifest.json','oid_index.json'}:flags.append('existing_artifact_changed_or_removed')
 if index['removed'] or index['changed']:flags.append('index_owner_removed_or_reassigned')
 if any(k in x['all_owners'] and k in all_owner_changed for k in owner_keys):flags.append('existing_oid_owner_set_changed')
 if any(k not in x['all_owners'] and len(y['all_owners'].get(k,[]))>1 for k in owner_keys):flags.append('new_ambiguous_oid')
 if cache['lost'] or cache['changed_common'] or raw_cache_changed:flags.append('native_cache_lost_or_changed')
 return {'new_direct':[z.identifier(n)for n in new_names],'lost_direct':[z.identifier(n)for n in lost],'changed_surviving':[z.identifier(n)for n in changed_common],'canonical_asset_delta':z.structural(ad),'raw_asset_delta':z.structural(raw),'unique_index_delta_counts':{k:len(v)for k,v in index.items()},'index_owner_deltas':safe_owner_delta,'all_owner_set_changed_count':len(all_owner_changed),'field_deltas':field_deltas,'source_trace_delta_sha256':p.commit('source_trace_delta',source_delta),'source_trace_delta_categories':sorted(source_delta),'result_row_delta_sha256':p.commit('result_row_delta',c.same_rows(a['result'],b['result'],str(c.C))),'target_ledger_delta_sha256':p.commit('target_ledger_delta',[n for n in old if not c.json_equal(oracle.norm(old[n],str(c.C)),oracle.norm(new[n],str(c.C)))]),'native_cache_delta_sha256':p.commit('native_cache_delta',cache),'native_cache_added':len(cache['added']),'native_cache_lost':len(cache['lost']),'native_cache_changed':len(cache['changed_common']),'native_cache_raw_beyond_epoch_changed':[[z.identifier(k),v]for k,v in sorted(raw_cache_changed.items())],'automatic_hold_codes':flags,'new_changed_structural_unknown_counts':dict(changed_sanitizer.unknown),'unknown_structural_values':dict(z.unknown)}

def audit_batch(a):
 check_mode(a.mode,a.batch);history=hist();read_source(a.input);provenance=stage_receipt(a.input)
 report=check_dir(a.report);statepath=report/'state.json'
 state=load(statepath,4<<20) if statepath.exists()else {'next':0,'witnesses':{'A':[],'B':[]},'receipts':[],'suffix_counts':{'accepted':0,'failed':0,'new':0,'lost':0},'new_direct':[],'automatic_hold_codes':[]}
 require(state['next']==a.batch and not state['automatic_hold_codes'],'audit_order_or_prior_hold')
 wa={tuple(x)for x in state['witnesses']['A']};wb={tuple(x)for x in state['witnesses']['B']}
 A=arm_records(a.input,a.arm_a,'A',a.mode,a.batch,wa);B=arm_records(a.input,a.arm_b,'B',a.mode,a.batch,wb)
 require(not(set(A['cpus'])&set(B['cpus'])),'arm_cpu_overlap')
 old=history['baseline_batches'][a.batch];statusA=A['status'];statusB=B['status']
 # Exact historical baseline authenticated for every ordered batch and warm cache.
 baseline_equal=(A['commitments']==old['commitments'] and statusA==old['status_counts'] and len(A['cache'])==old['native_keys'] and p.cache_commit(A['cache'],False)==old['historical_native_cache_rows'] and len(A['assets']['canonhash'])==old['assets'] and len(A['assets']['unique_index'])==old['unique_index_entries'])
 prefix=history['prefix_expected'];prefix_equal=None
 if a.batch==0:
  prefix_equal=(B['commitments']==prefix['commitments'] and statusB==prefix['status_counts'] and len(B['cache'])==prefix['native_keys'] and p.cache_commit(B['cache'],True)==prefix['exact_native_cache_rows'] and sorted(B['grammar'])==prefix['grammar_settings']['files'] and len(B['assets']['canonhash'])==prefix['assets'] and len(B['assets']['unique_index'])==prefix['unique_index_entries'])
 delta=compare(A,B)
 if not baseline_equal:delta['automatic_hold_codes'].append('historical_baseline_mismatch')
 if prefix_equal is False:delta['automatic_hold_codes'].append('candidate_prefix_reconstruction_mismatch')
 # Current candidate new-root source/dependency/OID screen, no arbitrary raw
 # text exported. New owners and refs already emitted in sanitized arm rows.
 screens={}
 z=p.Sanitizer()
 for n in [k for k in B['ledger'] if B['ledger'][k]['direct_success'] and not A['ledger'][k]['direct_success']]:
  s=c.output_screen(a.arm_b/f'batch-{a.batch:02d}'/'output',n,B['result']['trace']['resolver']['aliases'])
  screens[z.identifier(n) if isinstance(z.identifier(n),str)else p.commit('source_unknown',n)]={'screen_sha256':p.commit('necessary_screen',s),'missing_absolute':z.structural(s['missing_absolute']),'missing_provider_artifacts':z.structural(s['missing_provider_artifacts']),'missing_ref_witnesses_sha256':p.commit('missing_ref_witnesses',s['missing_ref_witnesses']),'missing_ref_count':len(s['missing_ref_witnesses']),'screen_only':True}
 if any(v['missing_absolute'] or v['missing_ref_count'] for v in screens.values()):delta['automatic_hold_codes'].append('new_root_absolute_or_reference_witness_missing')
 proof={'protocol':'TSMI-CORRECTNESS-V1','mode':a.mode,'batch':a.batch,'baseline_historical_match':baseline_equal,'candidate_prefix_reconstruction_match':prefix_equal,'provenance':provenance,'builds':{'A':A['build'],'B':B['build']},'candidate_prefix_counted':False if a.batch==0 else None,'candidate_suffix_counted':a.batch>0,'baseline_status':statusA,'candidate_status':statusB,'baseline_cache_historical_commitment':p.cache_commit(A['cache'],False),'candidate_cache_raw_commitment':p.cache_commit(B['cache'],True),'A':p.sanitized_arm(A['result'],A['ledger'],A['assets'],A['cache'],A['grammar'],str(c.C),c.M,A['commitments'],a.batch,a.mode),'B':p.sanitized_arm(B['result'],B['ledger'],B['assets'],B['cache'],B['grammar'],str(c.C),c.M,B['commitments'],a.batch,a.mode),'delta':delta,'new_root_screens':screens,'review_status':'HOLD_PENDING_INDEPENDENT_CLASSIFICATION','no_timing':True}
 proof['shared_structural_tables']=p.compact_arms(proof['A'],proof['B'])
 require(p.validate_public_proof(proof),'public_schema')
 # Both raw artifacts are read only in trusted comparator process. Publish
 # only validated allowlisted data, never raw strings or arbitrary logs.
 name=f'batch-{a.batch:02d}.json.gz';dest=report/name
 packed=gzip.compress(p.canonical(proof),compresslevel=6,mtime=0)
 require(len(packed)<=MAX_EXPORT and sum(r['bytes']for r in state['receipts'])+len(packed)<=120*2**20,'sanitized_export_size')
 with dest.open('xb')as f:f.write(packed)
 state['receipts'].append({'batch':a.batch,'file':name,'bytes':len(packed),'sha256':p.digest(packed),'baseline_historical_match':baseline_equal,'prefix_reconstruction_match':prefix_equal,'automatic_hold_codes':delta['automatic_hold_codes']})
 state['witnesses']={'A':[list(x)for x in sorted(wa)],'B':[list(x)for x in sorted(wb)]}
 state['next']+=1
 state['automatic_hold_codes']=delta['automatic_hold_codes']
 if a.batch>0:
  state['suffix_counts']['accepted']+=statusB.get('compiled',0)+statusB.get('cached',0)
  state['suffix_counts']['failed']+=statusB.get('failed',0)
  state['suffix_counts']['new']+=len(delta['new_direct']);state['suffix_counts']['lost']+=len(delta['lost_direct'])
  state['new_direct']+=delta['new_direct']
 state_write(statepath,state)
 # Inconclusive or adverse evidence stays saved, no further batch authorized.
 return 3 if delta['automatic_hold_codes']else 0

def finalize(a):
 report=check_dir(a.report);statepath=report/'state.json'
 state=load(statepath,4<<20)if statepath.exists()else {'next':0,'receipts':[],'suffix_counts':{},'new_direct':[],'automatic_hold_codes':['no_audited_batch']}
 require([r['batch']for r in state['receipts']]==list(range(state['next'])),'receipt_order')
 require(0<=state['next']<=10,'receipt_count')
 files=[];total=0
 for r in state['receipts']:
  name=f"batch-{r['batch']:02d}.json.gz";require(name==r['file'],'receipt_name')
  f=report/name;raw=read(f,MAX_EXPORT);require(len(raw)==r['bytes'] and p.digest(raw)==r['sha256'],'receipt_digest')
  total+=len(raw);require(total<=120*2**20,'artifact_total');files.append((name,raw))
 summary={'protocol':'TSMI-CORRECTNESS-V1','status':'CORRECTNESS_COMPLETE_HOLD_PENDING_INDEPENDENT_REVIEW'if state['next']==10 and not state['automatic_hold_codes']else'HOLD_INCOMPLETE_OR_ADVERSE','audited_batch_count':state['next'],'prefix_reconstruction_counted_twice':False,'suffix_counts':state['suffix_counts'],'new_direct':state['new_direct'],'automatic_hold_codes':state['automatic_hold_codes'],'receipts':state['receipts'],'no_timing':True,'independent_approval':False}
 require(not (report/'sanitized-evidence.zip').exists(),'artifact_exists')
 with zipfile.ZipFile(report/'sanitized-evidence.zip','x',compression=zipfile.ZIP_STORED)as z:
  for name,raw in files:z.writestr(name,raw)
  z.writestr('summary.json',p.canonical(summary)+b'\n')
 # Final process disposition says collection only, never marked performance or
 # semantic GO; actual independent review is a separate gate.
 return 3

def main():
 q=argparse.ArgumentParser();sub=q.add_subparsers(dest='task',required=True)
 r=sub.add_parser('arm-batch');r.add_argument('--arm',choices=['A','B'],required=True);r.add_argument('--work',type=Path,required=True);r.add_argument('--seconds',type=int,required=True)
 a=sub.add_parser('audit-batch')
 for n in ('arm-a','arm-b','report'):a.add_argument('--'+n,type=Path,required=True)
 for parser in (r,a):
  parser.add_argument('--batch',type=int,required=True);parser.add_argument('--input',type=Path,required=True);parser.add_argument('--mode',choices=MODES,required=True)
 f=sub.add_parser('finalize');f.add_argument('--report',type=Path,required=True)
 args=q.parse_args()
 try:
  if args.task=='arm-batch':return arm_batch(args)
  if args.task=='audit-batch':return audit_batch(args)
  return finalize(args)
 except BaseException:
  # No untrusted exception text, paths, raw fixture snippets or traceback to
  # public action stdout. Launcher records stage/exit with a fixed status.
  print('CORPUS_PROOF_HOLD',file=sys.stderr);return 3
if __name__=='__main__':sys.exit(main())
