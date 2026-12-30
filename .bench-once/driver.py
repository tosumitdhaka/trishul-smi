"""One-shot bounded benchmark driver. Temporary diagnostics only; stdout sanitized."""
from __future__ import annotations
import argparse,base64,hashlib,json,math,os,platform,re,resource,shutil,signal,statistics,subprocess,sys,sysconfig,time
from pathlib import Path
BASE=Path(__file__).resolve().parent
sys.path.insert(0,str(BASE))
from host_gates import Host,assess,order,sentinel,TIME_GUARD,RSS_GUARD
from stage_inputs import stage,sha
from native_parity import inspect_prime,validate_run,check_cross_arm,cache_precheck
PANELS=[
 ('tiny-offline-p','tiny',True,'offline',24),
 ('tiny-offline-s','tiny',False,'offline',12),
 ('tiny-warm-p','tiny',True,'warm',12),
 ('real16-offline-p','real16',True,'offline',12),
 ('real16-cold-s','real16',False,'cold',12),
 ('real16-cold-p','real16',True,'cold',12),
 ('real16-warm-p','real16',True,'warm',6),
 ('real16-offline-s','real16',False,'offline',6),
 ('format-repeat-s','fmt',False,'format',12)]
ARMS=('A0','A1','C');MODE={'A0':('0.6.2',2,'compiled'),'A1':('0.6.2',2,'compiled'),'C':('0.6.3',4,'compiled-python')}
KPIS=('whole_wall','native_wall','native_cpu','rss')
def jd(v):return json.dumps(v,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
def digest(v):return hashlib.sha256(jd(v)).hexdigest()
def check(ok,why):
    if not ok:raise RuntimeError(why)
def write(p,v):p.write_bytes(jd(v))
class Receipts:
    def __init__(self,p):
        self.dir=p;self.lines=0;self.r=hashlib.sha256();self.size=0
        self.p=p/'canonical.jsonl'
        check(not self.p.exists(),'nonempty_receipts')
    def add(self,v):
        b=jd(v);nextline=self.lines+1
        line=b'SMIROW1 '+str(nextline).encode()+b' '+hashlib.sha256(b).hexdigest().encode()+b' '+base64.urlsafe_b64encode(b)
        future=self.size+len(line)+1
        limit=3904000 if v['kind'] in ('terminal','hold') else 3880000
        check(len(b)<=24576 and future<=limit,'log_budget')
        self.size=future;self.lines=nextline
        with self.p.open('ab') as f:f.write(b+b'\n');f.flush()
        self.r.update(b+b'\n')
        print(line.decode('ascii'),flush=True)
    def terminal(self,status):
        self.add(dict(kind='terminal',status=status,prior_rows=self.lines,prior_raw_sha=self.r.hexdigest()))
class Runner:
    def __init__(self,m,work,repo,deadline,rec):
        self.m=m;self.work=work;self.repo=repo;self.deadline=deadline; self.rec=rec
        self.primes={};self.groups={};self.held={};self.next=0
    def bind(self,stage_result):
        self.h=Host();self.wcpu,self.pcpu=self.h.cpus;os.sched_setaffinity(0,{self.pcpu})
        self.arms=stage_result['arms'];self.corpus=Path(stage_result['mibs'])
        cm=json.loads((self.work/'corpus-manifest.json').read_bytes())
        for g,rule in self.m['groups'].items():
            source=self.corpus if g=='real16' else BASE/rule['fixture']
            mani=cm if g=='real16' else rule['source_manifest']
            dirs=[source/f for f in cm['directory_order']] if g=='real16' else [source]
            names=rule['names']
            if g=='real16':
                wanted={r['name']:r for r in rule['targets']}
                indexed={r['name']:r for r in cm['targets']}
                check(set(wanted)==set(names) and all(indexed.get(n)==r for n,r in wanted.items()),'real16_pinned_source_selection_mismatch')
                check(sorted(sum(rule['selected_quartiles'],[]))==sorted(names) and all(len(q)==4 for q in rule['selected_quartiles']),'real16_frozen_quartiles')
            check(len(names)==(16 if g=='real16' else 1) and len(set(names))==len(names),'invalid_direct_count')
            self.groups[g]=(source,mani,dirs,names)
        check(set(self.groups)=={'tiny','real16','fmt'},'invalid_group_inventory')
        (self.work/'empty').mkdir()
        self.rec.add(dict(kind='host',architecture=platform.machine(),kernel=platform.release(),python=platform.python_version(),
            cpu_model=next((x.split(':',1)[1].strip()[:120] for x in Path('/proc/cpuinfo').read_text().splitlines() if x.startswith('model name')),'not exposed'),
            host=self.h.info(),snapshot=self.h.snap(),candidate=self.m['candidate_sha'],wheel=self.m['candidate_wheel_sha'],
            baseline=self.m['baseline']['sha256'],corpus_sha=self.m['corpus_sha256'],manifest_sha=sha(BASE/'manifest.json'),
            python_binary_sha=sha(Path(sys.executable).resolve()),installed_dependency_inventory=stage_result['dependency_inventory'],
            exact_candidate_files=stage_result['runtime_files']))
    def idle_gate(self):
        for i in range(5):
            a=self.h.snap();time.sleep(1);d=self.h.delta(a,self.h.snap(),idle=True)
            self.rec.add(dict(kind='idle',i=i,host=d));check(not d['reasons'],'idle_host_hold')
    def child(self,arm,group,perm,state,phase,block,reps=1):
        check(time.monotonic()<self.deadline,'phase_deadline')
        source,mani,dirs,names=self.groups[group];ver,schema,sub=MODE[arm];k=(group,perm,arm)
        p=self.work/'calls'/f'{self.next:05d}';self.next+=1;p.mkdir(parents=True)
        cache=p/'cache'; home=p/'home';home.mkdir();grammar=home/'.cache'/'trishul-smi'/'lark'
        if k in self.primes:
            prime,cache_ref,gref=self.primes[k]
            if state in ('warm','offline','sentinel'):
                shutil.copytree(cache_ref,cache)
            if gref.is_dir():
                grammar.parent.mkdir(parents=True);shutil.copytree(gref,grammar)
        # Local cache native cold means zero cache files, not cold OS page cache.
        pre_cache={f.name:sha(f) for f in (cache/sub).glob('*.json')} if cache.exists() else {}
        if state in ('cold','prime','format'):check(not pre_cache,'cold_cache_not_empty')
        if state in ('warm','offline','sentinel'):
            check(bool(pre_cache),'native_cache_not_primed');cache_precheck(cache,self.primes[k][0])
        arg=dict(version=ver,out=str(p/'out'),record=str(p/'result.json'),cache=str(cache),
              dirs=list(map(str,[self.work/'empty'] if state in ('offline','sentinel') else dirs)),
              names=names,permissive=perm,profile=False,warmup=False,reps=reps)
        if state=='format':
            arg.update(source=str(source/'ENUMBENCH-MIB.mib'),format_calls=16,validate_only=(phase=='preflight'),expected_semantic_sha256=self.m['expected_format_sha256'])
        write(p/'cfg.json',arg)
        exe=self.arms[arm]
        env=dict(PATH=f'{Path(exe).parent}:/usr/bin:/bin',HOME=str(home),TMPDIR=str(self.work/'tmp'),
             LD_LIBRARY_PATH=sysconfig.get_config_var('LIBDIR'),LC_ALL='C.UTF-8',LANG='C.UTF-8',TZ='UTC',
             PYTHONHASHSEED='42',PYTHONNOUSERSITE='1',PYTHONDONTWRITEBYTECODE='1',OMP_NUM_THREADS='1',
             OPENBLAS_NUM_THREADS='1',PIP_DISABLE_PIP_VERSION_CHECK='1',NO_COLOR='1')
        def child_limits():
            os.sched_setaffinity(0,{self.wcpu});resource.setrlimit(resource.RLIMIT_AS,(4<<30,4<<30))
        task=BASE/('format_child.py' if state=='format' else 'child.py')
        h0=self.h.snap();t0=time.perf_counter_ns()
        proc=subprocess.Popen([exe,'-s','-P','-B',task,p/'cfg.json'],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
              env=env,cwd=p,start_new_session=True,preexec_fn=child_limits)
        # Blocking waitpid: wait(timeout) on POSIX polls in up to 50 ms steps, corrupting wall time.
        timeout_hit=False
        def expire(signum,frame):
            nonlocal timeout_hit
            timeout_hit=True
            try:os.killpg(proc.pid,signal.SIGKILL)
            except ProcessLookupError:pass
        prev=signal.signal(signal.SIGALRM,expire)
        signal.setitimer(signal.ITIMER_REAL,max(.001,min(180,self.deadline-time.monotonic())))
        try:
            _,st,ru=os.wait4(proc.pid,0)
            wall=time.perf_counter_ns()-t0
            rc=os.waitstatus_to_exitcode(st);proc.returncode=rc
        finally:signal.setitimer(signal.ITIMER_REAL,0);signal.signal(signal.SIGALRM,prev)
        delta=self.h.delta(h0,self.h.snap())
        self.rec.add(dict(kind='child_exit',index=self.next-1,arm=arm,group=group,permissive=perm,
            state=state,phase=phase,block=block,reps=reps,whole_wall_ns=wall,rc=rc,timed_out=timeout_hit,
            cpu_user_s=ru.ru_utime,cpu_sys_s=ru.ru_stime,host=delta))
        check(not timeout_hit,'child_timeout');check(rc==0,'child_nonzero')
        rr=json.loads((p/'result.json').read_bytes())
        check(rr['version']==ver and rr['affinity']==[self.wcpu] and len(rr['results'])==reps and not rr['warmup'],'child_identity')
        if state=='prime':
            proof=inspect_prime(rr,cache,version=ver,names=names,permissive=perm,subdir=sub,schema=schema,source_root=source,manifest=mani)
            self.primes[k]=(proof,cache,grammar);sig=digest(proof['semantic'])
        elif state=='format':
            values=[v['semantic_sha256'] for v in rr['results']]
            check(all(x==self.m['expected_format_sha256'] for x in values),'format_artifact_delta');sig=values[0]
        else:
            expected_state='offline' if state=='sentinel' else state
            sigs=[]
            for one in rr['results']:
                sigs.extend(validate_run(dict(rr,results=[one]),self.primes[k][0],version=ver,names=names,permissive=perm,state=expected_state,cache_dir=cache,source_root=source,manifest=mani))
            check(len(sigs)==reps and len(set(sigs))==1,'repeat_artifact_delta');sig=sigs[0]
        if state in ('warm','offline','sentinel'):
            check(pre_cache=={f.name:sha(f) for f in (cache/sub).glob('*.json')},'native_cache_modified_on_hit')
        result=dict(whole_wall=wall, native_wall=sum(v['native_wall_ns'] for v in rr['results']),
            native_cpu=sum(v['native_cpu_ns'] for v in rr['results']),rss=rr['post_exec_VmHWM_bytes'],
            cpu_user_s=rr['self_user_s'],cpu_sys_s=rr['self_system_s'])
        check(all(math.isfinite(result[x]) and (result[x]>=0 if phase=='preflight' and state=='format' and x in ('native_wall','native_cpu') else result[x]>0) for x in KPIS),'invalid_metric')
        iterations=[{'wall_ns':v['native_wall_ns'],'cpu_ns':v['native_cpu_ns']} for v in rr['results']]
        detail={'iteration_clocks':iterations} if reps>1 else {}
        if state=='format':
            detail['format_call_clocks']=rr['results'][0]['per_call']
            check(len(detail['format_call_clocks'])==(0 if phase=='preflight' else 16) and
                  sum(v['wall_ns'] for v in detail['format_call_clocks'])==result['native_wall'] and
                  sum(v['cpu_ns'] for v in detail['format_call_clocks'])==result['native_cpu'],'format_call_clock_receipt')
        self.rec.add(dict(kind='child',index=self.next-1,arm=arm,group=group,permissive=perm,state=state,phase=phase,
            block=block,reps=reps,metric=result,artifact=sig,detail=detail))
        # No per-sample/outlier removal; stop the entire attempt on a measured contamination.
        if phase in ('sentinel','measure'):
            check(not delta['reasons'],'active_host_hold')
        if state=='sentinel':check(result['native_wall']>=250000000,'active_sentinel_too_short')
        if state!='prime':shutil.rmtree(p)
        check(time.monotonic()<=self.deadline,'phase_deadline_after_validation')
        return result,sig
    def warm(self,group,perm,arms):
        for arm in arms:
            if (group,perm,arm) not in self.primes:self.child(arm,group,perm,'prime','preflight',-1)
    def active(self):
        self.idle_gate();self.warm('tiny',True,('A0','A1'));vals=[]
        for b in range(12):
            by={}
            for arm in (('A0','A1') if b%2==0 else ('A1','A0')):
                by[arm]=self.child(arm,'tiny',True,'sentinel','sentinel',b,64)[0]
            vals.append(by)
        for key in ('native_wall','native_cpu','whole_wall'):
            check(sentinel([(v['A0'][key],v['A1'][key]) for v in vals]),'active_AA_hold_'+key)
        self.rec.add(dict(kind='sentinel_outcome',pass_active=True,pairs=12))
    def preflight(self):
        for group,perm in (('tiny',True),('tiny',False),('real16',True),('real16',False)):
            try:
                self.warm(group,perm,ARMS)
                proofs=[self.primes[group,perm,a][0] for a in ARMS]
                closure=check_cross_arm(proofs);z=proofs[0]['semantic']
                self.rec.add(dict(kind='closure',group=group,permissive=perm,semantic_sha=closure['semantic_sha256'],
                    direct_count=len(z['names']),closure_modules=len(z['sources']),asset_count=len(z['assets']),
                    all_normalized_cache_AST_equal=all(closure['cache_same_normalized_ast'].values()),
                    normalized_cache_ast_equal_keys=sum(closure['cache_same_normalized_ast'].values()),
                    inputs_sha=digest(z['sources']),imports_sha=digest(z['imports']),artifacts_sha=digest(z['assets']),
                    rows_sha=digest(z['rows']),producer_cache_bytes=closure['cache_bytes'],
                    own_cache_sha=[digest(q['cache']) for q in proofs]))
            except AssertionError:
                for label,g,p,state,n in PANELS:
                    if (g,p)==(group,perm): self.held[label]='group_closure_preflight_difference'
                self.rec.add(dict(kind='group_hold',group=group,permissive=perm,reason='group_closure_preflight_difference'))
        for label,g,p,s,n in PANELS:
            if label in self.held:continue
            try:
                signatures=[self.child(a,g,p,s,'preflight',-1)[1] for a in ARMS]
                if len(set(signatures))!=1:raise AssertionError()
            except AssertionError:
                self.held[label]='preflight_semantic_difference'
                self.rec.add(dict(kind='panel_hold',label=label,reason='preflight_semantic_difference'))
    def measure(self):
        for label,g,perm,state,n in PANELS:
            if label in self.held:continue
            rows=[];self.rec.add(dict(kind='panel_start',label=label,n=n))
            for b in range(n):
                obs={};sig=[];bh=self.h.snap()
                for a in order(b):
                    m,f=self.child(a,g,perm,state,'measure',b);obs[a]=m;sig.append(f)
                if any(ob['whole_wall']<250000000 for ob in obs.values()):
                    hd=self.h.delta(bh,self.h.snap());duty=sum(ob['whole_wall'] for ob in obs.values())/(1000*hd['elapsed_us'])
                    self.rec.add(dict(kind='short_block_window',label=label,block=b,child_duty=duty,host=hd))
                    check(hd['elapsed_us']>=250000 and duty>=0.5,'short_block_host_window_indeterminate')
                    check(not hd['reasons'],'short_block_host_hold')
                check(len(set(sig))==1,'timed_semantic_delta');rows.append(obs)
            out={k:assess([tuple(row[a][k] for a in ARMS) for row in rows],RSS_GUARD if k=='rss' else TIME_GUARD,primary=n>=12) for k in KPIS}
            count=16 if g=='fmt' else len(self.groups[g][3])
            rates=[statistics.median(count*1e9/r[a]['native_wall'] for r in rows) for a in ARMS]
            if n>=12 and any(v['gate']!='pass' for v in out.values()):self.held[label]='measured_guard_held'
            self.rec.add(dict(kind='panel',label=label,metrics=out,n=n,units_per_sample=count,
                unit='format_calls' if g=='fmt' else 'explicit_targets',native_units_per_second=rates))
            # An isolated tiny-panel A/A equivalence failure does not invalidate predeclared larger workloads.
            # Never replace, drop or resample an adverse observation; per-child host failures still terminate.
            if n>=12 and not all(v['negative_control_ok'] for v in out.values()):self.held[label]='panel_AA_inconclusive'

def execute(args):
    work=args.work.resolve();rec=Receipts(work/'receipts')
    try:
        m=json.loads(args.manifest.read_bytes());start=float(args.job_start.read_text())
        check(all(re.fullmatch('[0-9a-f]{40}',m[k]) for k in ('candidate_sha','candidate_tree')),'source_unfrozen')
        check(len(m['groups']['real16']['names'])==16 and m['candidate_wheel_sha']!=m['baseline']['sha256'],'bad_cohort')
        rec.add(dict(kind='launch',candidate_sha=m['candidate_sha'],candidate_tree=m['candidate_tree'],
             candidate_wheel_sha=m['candidate_wheel_sha'],baseline_wheel_sha=m['baseline']['sha256'],
             input_manifest_sha=sha(args.manifest),source_sums_sha=sha(BASE/'SHA256SUMS'),
             total_s=args.total_seconds,setup_s=args.setup_seconds,sentinel_s=args.sentinel_seconds,measurement_s=args.measure_seconds))
        remaining=start+args.total_seconds;setup=min(start+args.setup_seconds,remaining)
        staged=stage(m,work,args.source,setup)
        e=Runner(m,work,args.source,remaining,rec);e.bind(staged)
        e.deadline=min(time.monotonic()+args.sentinel_seconds,remaining)
        e.active();e.preflight()
        check(time.monotonic()<remaining,'deadline_after_preflight')
        e.deadline=min(time.monotonic()+args.measure_seconds,remaining);e.measure()
        check(time.monotonic()<=e.deadline,'measurement_deadline_after_analysis')
        rec.terminal('completed_with_holds' if e.held else 'completed')
    except Exception as exc:
        # Fixed bounded message codes only; never echo paths, repository or vendor diagnostic contents.
        s=str(exc);code=s if re.fullmatch(r'[a-zA-Z0-9_]{1,100}',s) else type(exc).__name__
        rec.add(dict(kind='hold',reason=code));rec.terminal('hold')
        raise SystemExit(3)
def export(args):
    check(args.attempt=='1' and args.expected_run.isdecimal(),'run_identity')
    p=args.receipts/'canonical.jsonl';size=p.stat().st_size
    check(size<=args.max_log_bytes,'evidence_size');h=hashlib.sha256();rows=0;terminal=None;panels=[]
    with p.open('rb') as f:
        for line in f:
            msg=json.loads(line)
            check(line==jd(msg)+b'\n','noncanonical_receipt')
            if msg['kind']=='terminal':
                check(terminal is None and msg['prior_rows']==rows and msg['prior_raw_sha']==h.hexdigest(),'terminal_root_mismatch')
                terminal=msg
            else:check(terminal is None,'rows_after_root')
            if msg['kind']=='panel':panels.append(msg)
            h.update(line);rows+=1
    check(terminal and terminal['status'] in ('completed','completed_with_holds','hold'),'missing_terminal')
    print('SMIROOT1',rows,h.hexdigest(),terminal['status'],flush=True)
    with args.summary.open('a') as f:
        f.write(f"SMI diagnostic run {args.expected_run}, attempt 1: {terminal['status']}; {rows} canonical receipts, SHA256 {h.hexdigest()}.\n\n")
        for v in panels:
            age=v['metrics']['native_wall'];mem=v['metrics']['rss'];ratio=age['C_over_sqrt_A0A1']
            native=[round(x/1e6,3) for x in age['arm_medians']];rss=[round(x/1048576,2) for x in mem['arm_medians']]
            rates=[round(x,2) for x in v['native_units_per_second']]
            f.write(f"- {v['label']}: {v['n']} blocks. Native wall A0/A1/C {native} ms; paired {ratio[0]:.4f} [{ratio[1]:.4f}, {ratio[2]:.4f}], {age['gate']}. {v['unit']}/s {rates}. Peak RSS A0/A1/C {rss} MiB ({mem['gate']}).\n")
            for metric in ('whole_wall','native_cpu'):
                z=v['metrics'][metric];times=[round(x/1e6,3) for x in z['arm_medians']];q=z['C_over_sqrt_A0A1']
                f.write(f"  - {metric} A0/A1/C {times} ms, paired {q[0]:.4f} [{q[1]:.4f}, {q[2]:.4f}] ({z['gate']}).\n")
            q=mem['C_over_sqrt_A0A1'];f.write(f"  - Peak RSS paired {q[0]:.4f} [{q[1]:.4f}, {q[2]:.4f}].\n")
def main():
    pp=argparse.ArgumentParser();sp=pp.add_subparsers(dest='op',required=True)
    e=sp.add_parser('execute')
    e.add_argument('--manifest',type=Path,required=True);e.add_argument('--source',type=Path,required=True);e.add_argument('--work',type=Path,required=True)
    e.add_argument('--job-start',type=Path,required=True)
    for k in ('total','setup','sentinel','measure'):e.add_argument('--'+k+'-seconds',type=int,required=True)
    p=sp.add_parser('export');p.add_argument('--manifest',type=Path,required=True);p.add_argument('--receipts',type=Path,required=True)
    p.add_argument('--expected-run',required=True);p.add_argument('--attempt',required=True);p.add_argument('--max-log-bytes',type=int,required=True);p.add_argument('--summary',type=Path,required=True)
    a=pp.parse_args()
    if a.op=='execute':execute(a)
    else:export(a)
if __name__=='__main__':main()
