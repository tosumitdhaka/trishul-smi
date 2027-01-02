from __future__ import annotations
if not __debug__:raise RuntimeError('optimized interpreter forbidden')
import argparse,collections,gzip,hashlib,json,os,re,resource,shutil,signal,stat,subprocess,sys,time,zipfile
from pathlib import Path
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))  # exact sealed trusted controller source under python -I
import continuation as cont
import proof_core as c,public_proof as p,evidence as ev,oracle,focused_policy as policy
HISTORY=HERE/'release-checked-commitments.json'
HISTORY_SHA='c1cd09f9950523345c98759680f4a0e3c1cb5dff7ff251ee26496912a7522e67'
NAMESPACE={'A':('compiled-python',4),'B':('compiled-python-v6',6)}
VERS={'A':'0.6.3','B':'0.6.4'}
BATCHES=tuple(range(10));MODES=('strict','permissive')
MAX_FILE=128*2**20;MAX_TOTAL=1024**3;MAX_EXPORT=100*2**20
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
 require(p.digest(read(HISTORY,1<<20))==HISTORY_SHA,'history_digest')
 h=load(HISTORY,1<<20)
 require(h['protocol']=='TSMI-CORRECTNESS-V1' and h['source_manifest_sha256']==c.MANIFEST_SHA and h['source_archive_sha256']==c.ARCHIVE and set(h['modes'])==set(MODES),'history_identity')
 return h
def case():
 h=load(HERE/'case.json',1<<20);require(h['protocol']==p.PROTOCOL and set(h)=={'protocol','baseline','candidate'},'case_protocol')
 for label,version in [('baseline','0.6.3'),('candidate','0.6.4')]:
  r=h[label];require(set(r)==set('commit tree runtime_tree version wheel_sha256 sdist_sha256 runtime_files wheel_members'.split())and r['version']==version,'case_shape')
  require(all(re.fullmatch(r'[0-9a-f]{40}',r[k]) for k in ('commit','runtime_tree','tree')) and all(p.HEX.fullmatch(r[k])for k in ('wheel_sha256','sdist_sha256')),'case_hashes')
 require(h['baseline']['commit']==hist()['release_sha'] and h['baseline']['wheel_sha256']==hist()['wheel_sha256'],'release_pin')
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
def cfg_for(work,batch,mode,arm):
 d=work_paths(work,batch);cache=work/'cache'
 return {'version':VERS[arm],'kind':'api','out':str(d/'output'),'record':str(d/'results.json'),'names':c.N[batch*500:(batch+1)*500],'dirs':[str(c.C/q)for q in c.M['directory_order']],'files':[],'cache':str(cache),'permissive':mode=='permissive','no_texts':False,'ttl0':False,'trace':True}
def stable_grammar(work):
 # Preserve actual batch00 HOME from first cold through every warm run.
 return work/'batch-00/home/.cache/trishul-smi/lark'
def check_stable_path(work):
 # An arm-owned older batch can change its siblings. lstat each component
 # in order; the external auditor calls only after the arms have quiesced.
 base=os.lstat(work);require(stat.S_ISDIR(base.st_mode),'grammar_location')
 q=work
 for part in ('batch-00','home','.cache','trishul-smi','lark'):
  q=q/part;v=os.lstat(q)
  require(stat.S_ISDIR(v.st_mode) and v.st_uid==base.st_uid and v.st_dev==base.st_dev,'grammar_location')
 for path in q.iterdir():
  v=os.lstat(path)
  require(stat.S_ISREG(v.st_mode) and v.st_uid==base.st_uid and v.st_dev==base.st_dev and v.st_nlink==1 and 0<v.st_size<=MAX_FILE,'grammar_location')
 return q
def grammar_hashes(folder,input,arm,stable):
 # Child passes Lark(parser="lalr", propagate_positions=False, transformer=T,
 # cache=str(absolute_path)); Lark 1.3.1 excludes transformer from the digest.
 # Inspect only the textual checksum prefix; never deserialize compiler pickles.
 require(stable.is_absolute(),'grammar_location')
 expected_header={}
 check_dir(folder)
 src=check_dir(input/arm)
 expected=set()
 for dialect in ('smiv1','smiv2'):
  source=read(src/'trishul_smi/parser/grammar'/(dialect+'.lark'),1<<20).decode('utf8').replace('\r\n','\n').replace('\r','\n').encode('utf8')
  name=f'{dialect}_py312_lark1.3.1_{p.digest(source)[:12]}.lalr'
  expected.add(name)
  path=str(stable/name)
  expected_header[name]=p.digest(source+('parserlalrpropagate_positionsFalsecache'+path+'1.3.1(3, 12)').encode('utf8'))
 names={f.name for f in folder.iterdir()};require(names==expected,'grammar_inventory')
 rows={}
 for name in sorted(names):
  raw=read(folder/name,MAX_FILE)
  require(raw[:65]==(expected_header[name]+'\n').encode('ascii'),'grammar_header')
  rows[name]={'bytes':len(raw),'sha256':p.digest(raw),'header_sha256':expected_header[name],'cache_path_sha256':p.digest(str(stable/name).encode('utf8'))}
 return rows
def arm_batch(a):
 check_mode(a.mode,a.batch);require(1<=a.seconds<=600,'child_timeout')
 read_source(a.input)
 w=a.work;d=work_paths(w,a.batch);require(not d.exists()and not d.is_symlink(),'batch_exists')
 # Previous batch directories remain; no replay or skipped warm state.
 require({x.name for x in w.glob('batch-*')}=={f'batch-{i:02d}' for i in range(a.batch)},'arm_batch_order')
 d.mkdir();(d/'output').mkdir();home=w/'batch-00/home';gl=stable_grammar(w)
 if a.batch==0:home.mkdir()
 else:check_dir(home)
 cache=w/'cache';grammar=w/'grammar'
 if a.batch==0:
  if not cache.exists():cache.mkdir()
  require(not list(check_dir(cache).iterdir()),'fresh_cache')
  if grammar.exists():require(not list(check_dir(grammar).iterdir()),'fresh_grammar')
 else:
  check_dir(cache);check_stable_path(w)
  require(grammar_hashes(gl,a.input,a.arm,gl)==grammar_hashes(grammar,a.input,a.arm,gl),'warm_grammar_before')
 cfg=cfg_for(w,a.batch,a.mode,a.arm);write(d/'config.json',cfg)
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
 check_stable_path(w)
 if a.batch==0:
  grammar_hashes(gl,a.input,a.arm,gl)
  if grammar.exists():require(not list(grammar.iterdir()),'fresh_grammar');grammar.rmdir()
  shutil.copytree(gl,grammar)
 require(grammar_hashes(gl,a.input,a.arm,gl)==grammar_hashes(grammar,a.input,a.arm,gl),'warm_grammar_mutation')
 return 0

def build_receipt(input,work,arm):
 h=case();r=load(work/'build.json',1<<20);base=h['baseline' if arm=='A' else 'candidate']
 require(r['schema']=='tsmi-correctness-build-v1' and r['source_sha']==base['commit'] and all(r[k]==base[k] for k in ('version','wheel_sha256','sdist_sha256','runtime_files','wheel_members')),'build_identity')
 require(all(p.HEX.fullmatch(r[k])for k in ('wheel_sha256','sdist_sha256','python_binary_sha256','lock_sha256')),'build_hash')
 stage=load(input/'provenance.json',1<<20);require(stage['inputs_lock_sha256']==r['lock_sha256'] and stage['runtime'][arm]==base['runtime_tree'],'build_lock_runtime')
 # Exact fixed scalar fields only, no arbitrary build metadata.
 return {k:r[k]for k in ('schema','source_sha','wheel_sha256','sdist_sha256','version','runtime_files','wheel_members','python_binary_sha256','lock_sha256')}
def stage_receipt(input):
 h=case();s=load(input/'provenance.json',1<<20)
 require(s['schema']=='tsmi-correctness-stage-v1' and s['runner_os']=='ubuntu-24.04' and s['runner_environment']=='github-hosted' and s['run_attempt']==1 and type(s['run_id'])is int,'runner_stage')
 require(s['refs']['repo']=='tosumitdhaka/trishul-smi' and all(s['refs'][k]['sha']==h[k]['commit']for k in ('baseline','candidate')),'stage_refs')
 require(s['trees']=={'A':h['baseline']['tree'],'B':h['candidate']['tree']} and s['runtime']=={'A':h['baseline']['runtime_tree'],'B':h['candidate']['runtime_tree']},'stage_trees')
 require(s['corpus']=={'commit':c.CORPUS,'sha256':c.ARCHIVE,'compressed_bytes':88696291,'unpacked_mib_bytes':433878906,'mib_files':4984},'stage_corpus')
 require(all(p.HEX.fullmatch(s[k])for k in ('inputs_lock_sha256','build_lock_sha256','runtime_lock_sha256')) and re.fullmatch('[0-9a-f]{40}',s['workflow_sha']),'stage_lock')
 require(s['build_lock_sha256']=='d50adec8aad0d341f9d835e7d0a1b2987d62f7e7fa86c6b9bba259876c9fb27c' and s['runtime_lock_sha256']=='01d7739766d62f391a4f815b1dea0a9b3a3a4ea1785f58698540028ffff780c4' and s['inputs_lock_sha256']=='016245f8c84b4d32ed9f66446bc09de2c5985e83361e57078757a36fb9b5c167','exact_lock_sha')
 require(re.fullmatch(r'[0-9.,_-]{1,64}',s['runner_image']) and re.fullmatch(r'[A-Za-z0-9_.+-]{1,128}',s['kernel']) and isinstance(s['toolchain'],str)and s['toolchain'].startswith('3.12.16 '),'stage_environment')
 clean={'runner_os':s['runner_os'],'runner_environment':s['runner_environment'],'run_id':s['run_id'],'run_attempt':s['run_attempt'],'workflow_sha':s['workflow_sha'],'runner_image':s['runner_image'],'kernel':s['kernel'],'python_version':'3.12.16','toolchain_sha256':p.commit('toolchain',s['toolchain']),'refs':{'baseline':h['baseline']['commit'],'candidate':h['candidate']['commit']},'trees':s['trees'],'runtime':s['runtime'],'corpus':s['corpus'],'corpus_manifest_sha256':c.MANIFEST_SHA,'inputs_lock_sha256':s['inputs_lock_sha256'],'runtime_lock_sha256':s['runtime_lock_sha256'],'build_lock_sha256':s['build_lock_sha256']}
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
  require(set(row)==set('name status output_paths warnings error is_dependency missing_dependencies source_path'.split()) and type(row['warnings']) is list and type(row['output_paths']) is list and type(row['missing_dependencies']) is list and type(row['is_dependency'])is bool,'compile_result_shape')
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
 cfg=load(d/'config.json',1<<20);require(c.json_equal(cfg,cfg_for(work,batch,mode,arm)),'arm_config_drift')
 receipt=load(d/'receipt.json',1<<20);require(receipt['arm']==arm and receipt['mode']==mode and receipt['batch']==batch and receipt['rc']==0 and receipt['timed'] is False,'arm_receipt')
 require(receipt['address_space_limit']==4*1024**3 and receipt['file_size_limit']==MAX_FILE and len(receipt['cpus'])==2,'arm_caps')
 rec=load(d/'results.json');require(rec['affinity']==receipt['cpus'] and rec['version']==VERS[arm] and 'fatal' not in rec,'arm_result')
 # Prior pure validated source identity and cache witness semantics.
 allowed_status=validate_ingress(rec,mode)
 c.validate_emitted_sources(rec,c.C,mode,witnesses)
 c.safe_outputs(out,rec['rows'])
 # First oracle existing full module/index reconstruction.
 hs=ev.bundle(out,VERS[arm],rec['rows'],mode=='permissive')
 ll=ev.ledger(cfg['names'],c.F,c.C,rec,hs);c.validate_names(cfg['names'],rec,hs,ll)
 # Second independent owner grouping over exact same raw files; no new compile.
 total=0
 def items():
  nonlocal total
  for f in sorted(out.iterdir()):
   raw=read(f);total+=len(raw);require(total<=MAX_TOTAL,'output_total')
   yield f.name,raw
 assets=p.raw_assets(items(),VERS[arm]);require(assets['canonhash']==hs,'independent_asset_disagreement')
 cache=c.validate_cache(check_dir(work/'cache'),*NAMESPACE[arm],witnesses)
 gl=check_stable_path(work);grammar=grammar_hashes(work/'grammar',input,arm,gl)
 require(grammar==grammar_hashes(gl,input,arm,gl),'warm_grammar_mutation')
 commitments=p.batch_commitments(rec,ll,hs,assets,str(c.C),cfg['names'])
 status=dict(collections.Counter(r['result'][0]['status']for r in ll.values()));require(set(status)<=allowed_status,'unsupported_target_status')
 return {'result':rec,'ledger':ll,'assets':assets,'cache':cache,'grammar':grammar,'commitments':commitments,'status':status,'cpus':receipt['cpus'],'build':build}


def compare(A,B,mode,pa,pb):
 errset,rowdata,badrows,changes,badtrace=policy.trace_policy(A,B,mode)
 chk,holds=policy.compare_policy(A,B,mode,pa,pb)
 if not policy.mandatory_warn(A,B,mode,pa,pb):holds.append('required_trap_warning')
 if not policy.order_ok(A,B,mode,errset,rowdata):holds.append('result_order_changed')
 if badrows:holds.append('unexplained_result_delta')
 if badtrace:holds.append('unexplained_trace_delta')
 x=A['assets'];y=B['assets'];old=A['ledger'];new=B['ledger']
 rawbad=sorted(k for k in x['rawhash'].keys()&y['rawhash'].keys() if x['canonhash'][k]==y['canonhash'][k] and x['rawhash'][k]!=y['raw_with_version063'][k])
 if rawbad:holds.append('unexplained_exported_bytes')
 gained=sorted(n for n in old if new[n]['direct_success']and not old[n]['direct_success'])
 lost=sorted(n for n in old if old[n]['direct_success']and not new[n]['direct_success'])
 z=p.Sanitizer();z.bind_typed(y,B['result']['trace']['resolver']['aliases'])
 # The comparison covers actual *changed typed values*. Unchanged historically
 # opaque values remain raw-committed, not mislabeled as a new parser change.
 for kind in ('types','object_constraints'):
  def rows(asset):
   return {tuple(r[:-1]):r for r in asset[kind]}
  ox,ny=rows(x),rows(y)
  for k,r in ny.items():
   if k not in ox or not c.json_equal(ox[k][-1],r[-1]):z.typed(r)
 cnt=sum(z.unknown.values())
 if cnt:holds.append('changed_structural_opaque')
 X=x['all_owners'];Y=y['all_owners']
 owners=[[k,X.get(k,[]),Y.get(k,[])]for k in sorted(X.keys()|Y.keys()) if not c.json_equal(X.get(k,[]),Y.get(k,[]))]
 oldix=x['unique_index'];newix=y['unique_index']
 def anchor(ix,k):
  return [k,ix[k]] if k in ix else policy.proper(ix,k)
 inst=[]
 # For all pre-existing singleton queries, compare numeric exact and a .0
 # instance probe. Old, removed, and promoted overlap owners remain visible.
 if owners:
  for k in sorted(oldix):
   for q in (k,k+'.0'):
    left=anchor(oldix,q);right=anchor(newix,q)
    if not c.json_equal(left,right):inst.append([q,left,right])
 inst.sort(key=lambda r:r[0]);inst=[r for i,r in enumerate(inst) if i==0 or r!=inst[i-1]]
 # Owner sets must exactly follow actual source-explained removals checked by
 # policy. An unchanged base singleton may only get a more specific promoted
 # lookup through one of the two predeclared source-proven FS-SMI overlaps.
 for q,left,right in inst:
  if left and left[0] in newix and (not right or right[0] not in policy.PROMOTED):
   holds.append('legacy_ambiguous_shadow_regression')
 delta={'gained_count':len(gained),'lost_count':len(lost),'gained':gained,'lost':lost,'explained':chk['intentional_direct_rejections'],'bad_targets':chk['unexplained_direct_deltas'],'bad_raw_exports':rawbad,'removed_modules':chk['removed_modules'],'added_modules':chk['added_modules'],'bad_modules':chk['unexplained_surviving_modules'],'cache_removed':chk['native_disappeared'],'cache_added':chk['native_added'],'cache_bad':chk['native_unexplained'],'trace_changes':changes,'row_changes':rowdata,'owner_changes':owners,'duplicate_anchors':chk['ancestor_changes'],'instance_anchors':inst,'singleton_promotions':chk['promoted_indices'],'source_markers':sorted(errset),'structural_changed_unknown':cnt}
 return delta,sorted(set(holds)),errset

def audit_batch(a):
 check_mode(a.mode,a.batch);read_source(a.input);history=hist()['modes'][a.mode];prov=stage_receipt(a.input)
 report=check_dir(a.report);statepath=report/'state.json'
 state=load(statepath,4<<20) if statepath.exists()else {'mode':a.mode,'next':0,'witnesses':{'A':[],'B':[]},'receipts':[],'totals':empty(),'markers':[],'lost':[],'wins':[],'hold_codes':[],'promotions':[],'removed_singletons':0}
 require(state['mode']==a.mode and state['next']==a.batch and 'historical_baseline_mismatch' not in state['hold_codes'],'audit_order')
 wa={tuple(q)for q in state['witnesses']['A']};wb={tuple(q)for q in state['witnesses']['B']}
 A=arm_records(a.input,a.arm_a,'A',a.mode,a.batch,wa);B=arm_records(a.input,a.arm_b,'B',a.mode,a.batch,wb);B['prior_marker_errors']=set(state['markers'])
 require(not(set(A['cpus'])&set(B['cpus'])),'cpu_overlap')
 # Immutable auditor-owned first-cold bytes guard; a worker's snapshot alone
 # cannot attest its own warm state. Compare before any suffix acceptance.
 observed={k:v['grammar'] for k,v in [('A',A),('B',B)]}
 if a.batch==0:state['grammar_baseline']=observed
 else:require(c.json_equal(observed,state['grammar_baseline']),'grammar_baseline_changed')
 row=history['batches'][a.batch]
 historical=(c.json_equal(A['commitments'],row['commitments']) and c.json_equal(A['status'],row['status_counts']) and len(A['cache'])==row['native_keys'] and p.cache_commit(A['cache'],False)==row['historical_native_cache_rows'] and len(A['assets']['rawhash'])==row['assets'] and len(A['assets']['unique_index'])==row['unique_index_entries'] and len(A['ledger'])==row['targets'])
 delta,holds,markers=compare(A,B,a.mode,a.arm_a/'cache'/NAMESPACE['A'][0],a.arm_b/'cache'/NAMESPACE['B'][0])
 if not historical:holds.append('historical_baseline_mismatch')
 if any(arm['status'].get(k,0)for arm in (A,B) for k in ('missing','skipped')):holds.append('unexpected_target_behavior')
 holds=sorted(set(holds));proof={'protocol':p.PROTOCOL,'mode':a.mode,'batch':a.batch,'historical_match':historical,'hold_codes':holds,'no_timing':True,'provenance':prov,'builds':{'A':A['build'],'B':B['build']},'delta':delta}
 for label,arm in [('A',A),('B',B)]:
  sa=p.sanitized_arm(arm['result'],arm['ledger'],arm['assets'],arm['cache'],arm['grammar'],str(c.C),c.M,arm['commitments'],a.batch,a.mode)
  sa['status_counts']=arm['status'];proof[label]=sa
  state['totals'][label]['accepted']+=arm['status'].get('compiled',0)+arm['status'].get('cached',0);state['totals'][label]['failed']+=sum(arm['status'].get(k,0) for k in ('failed','missing','skipped'))
 proof['shared_structural_tables']=p.compact_arms(proof['A'],proof['B'])
 require(p.validate_public_proof(proof),'schema')
 if a.batch==0:
  try:verified=cont.verify_prefix(proof)
  except (ValueError,KeyError,AssertionError,TypeError):verified=False
  require(verified,'continuation_prefix_mismatch')
 name=cont.file_for(a.batch);dest=report/name
 raw=p.canonical(proof);require(len(raw)<=256*2**20,'document_cap')
 packed=gzip.compress(raw,compresslevel=6,mtime=0)
 require(len(packed)<=MAX_EXPORT and sum(r['bytes'] for r in state['receipts'])+len(packed)<=120*2**20,'sanitized_export_size')
 with dest.open('xb') as stream:stream.write(packed)
 state['receipts'].append({'batch':a.batch,'file':name,'bytes':len(packed),'sha256':p.digest(packed),'historical_match':historical,'hold_codes':holds})
 state['next']+=1;state['witnesses']={'A':[list(q) for q in sorted(wa)],'B':[list(q) for q in sorted(wb)]};state['markers']=sorted(set(state['markers'])|markers)
 state['totals']['gained']+=delta['gained_count'];state['totals']['lost']+=delta['lost_count']
 state['lost']+=delta['lost'];state['wins']+=delta['gained'];state['hold_codes']=sorted(set(state['hold_codes'])|set(holds))
 state['promotions']+= [[a.batch,r[0]] for r in delta['singleton_promotions']]
 state['removed_singletons']+=sum(len(before)==1 and len(after)!=1 for _,before,after in delta['owner_changes'])
 state_write(statepath,state)
 return 0 if historical else 3

def empty():
 return {'A':{'accepted':0,'failed':0},'B':{'accepted':0,'failed':0},'gained':0,'lost':0}

def finalize(a):
 report=check_dir(a.report);f=report/'state.json';s=load(f,4<<20)if f.exists()else {'next':0,'receipts':[],'totals':empty(),'mode':a.mode,'hold_codes':[]}
 require(a.mode in MODES and s['mode']==a.mode and [r['batch']for r in s['receipts']]==list(range(s['next'])) and 0<=s['next']<=10,'final_order')
 holds=set(s['hold_codes'])
 if s['next']<10:
  holds.add('incomplete')
  fail=report/'audit-abort.json'
  if fail.exists():
   v=load(fail,512)
   require(set(v)=={'batch','hold'} and v['batch']==s['next'] and v['hold'] in p.ABORT_HOLDS,'unsafe_abort')
   holds.add(v['hold'])
 else:
  strict=a.mode=='strict';counts=(4177,643,4166,654) if strict else (4602,218,4602,218)
  if tuple(s['totals'][k][v]for k in ('A','B')for v in ('accepted','failed'))!=counts:holds.add('final_accounting')
  expected=sorted(policy.LOSSES) if strict else []
  if sorted(s['lost'])!=expected or s['wins']:holds.add('expected_markers')
  if s['removed_singletons']!=(14602 if strict else 0) or sorted(s['promotions'])!=([[3,k]for k in sorted(policy.PROMOTED)] if strict else []):holds.add('expected_markers')
 status='HOLD_INCOMPLETE_OR_ADVERSE' if holds else 'COLLECTED_PENDING_INDEPENDENT_REVIEW'
 summary={'protocol':p.PROTOCOL,'mode':a.mode,'status':status,'audited_batch_count':s['next'],'totals':s['totals'],'hold_codes':sorted(holds),'receipts':s['receipts'],'no_timing':True,'independent_approval':False,'continuation':cont.accounting(a.mode,s['next'],s['totals'])}
 with zipfile.ZipFile(report/'sanitized-evidence.zip','x',compression=zipfile.ZIP_STORED)as z:
  for r in s['receipts']:
   name=cont.file_for(r['batch']);raw=read(report/name,MAX_EXPORT)
   require(name==r['file'] and len(raw)==r['bytes'] and p.digest(raw)==r['sha256'],'receipt_hash')
   z.writestr(name,raw)
  z.writestr('summary.json',p.canonical(summary)+b'\n')
 return 3 if holds else 0

def main():
 q=argparse.ArgumentParser();sub=q.add_subparsers(dest='task',required=True)
 r=sub.add_parser('arm-batch');r.add_argument('--arm',choices=['A','B'],required=True);r.add_argument('--work',type=Path,required=True);r.add_argument('--seconds',type=int,required=True)
 a=sub.add_parser('audit-batch')
 for n in ('arm-a','arm-b','report'):a.add_argument('--'+n,type=Path,required=True)
 for parser in (r,a):
  parser.add_argument('--batch',type=int,required=True);parser.add_argument('--input',type=Path,required=True);parser.add_argument('--mode',choices=MODES,required=True)
 f=sub.add_parser('finalize');f.add_argument('--report',type=Path,required=True);f.add_argument('--mode',choices=MODES,required=True)
 args=q.parse_args()
 try:
  if args.task=='arm-batch':return arm_batch(args)
  if args.task=='audit-batch':return audit_batch(args)
  return finalize(args)
 except BaseException as exc:
  # At most one bounded machine-coded reason when no safe batch could be
  # written. Never export exception text, member value, or filesystem path.
  if args.task=='audit-batch':
   try:
    mapping={'hist':'history','case':'provenance','stage_receipt':'provenance','build_receipt':'provenance','bind':'source','validate_emitted_sources':'source','validate_names':'targets','ledger':'targets','validate_ingress':'receipt','bundle':'artifacts','raw_assets':'artifacts','safe_outputs':'artifacts','validate_cache':'cache','trace_policy':'policy','compare_policy':'policy','compare':'policy','compact_arms':'schema','validate_public_proof':'schema','_arm':'schema','_table_row':'schema','sanitized_arm':'schema'}
    reason='control';t=exc.__traceback__
    while t is not None:
     reason=mapping.get(t.tb_frame.f_code.co_name,reason);t=t.tb_next
    if type(exc)is ValueError and exc.args in [('sanitized_export_size',),('document_cap',)]:reason='export'
    if type(exc)is ValueError and exc.args==('continuation_prefix_mismatch',):reason='prefix'
    if type(exc)is ValueError and exc.args==('grammar_baseline_changed',):reason='grammar'
    write(check_dir(args.report)/'audit-abort.json',{'batch':args.batch,'hold':'abort_'+reason})
   except BaseException:pass
  if args.task=='arm-batch':
   # Only stable, non-content-bearing exit statuses reach the launcher.
   groups={'arm_batch_order':41,'batch_exists':41,'fresh_cache':42,'fresh_grammar':42,'grammar_location':43,'grammar_inventory':43,'grammar_header':44,'warm_grammar_before':45,'missing_runtime':46,'cpu_affinity':46,'child_failed':47,'warm_grammar_mutation':48}
   return groups.get(exc.args[0],49) if type(exc)is ValueError and len(exc.args)==1 and type(exc.args[0]) is str else 49
  print('CORPUS_PROOF_HOLD',file=sys.stderr);return 3
if __name__=='__main__':sys.exit(main())
