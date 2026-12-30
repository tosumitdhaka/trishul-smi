"""Diagnostic-only native cache child. Production imports unchanged; profiling wrappers optional."""
import os,sys,time
worker_start_wall=time.perf_counter_ns();worker_start_cpu=time.process_time_ns()
import asyncio,dataclasses,hashlib,importlib.metadata,json,logging,resource,threading
from pathlib import Path
cfg=json.loads(Path(sys.argv[1]).read_text());record=Path(cfg["record"])
def deny(event,args):
    if event in {"socket.getaddrinfo","socket.gethostbyname","socket.gethostbyname_ex","socket.gethostbyaddr"}:raise RuntimeError("offline lookup prohibited")
    if event=="socket.connect" and getattr(args[0],"family",None) in (2,10):raise RuntimeError("offline connect prohibited")
sys.addaudithook(deny)
import trishul_smi
from trishul_smi import CompilerConfig,FileReader,MibCompiler
from trishul_smi import compiler as ci
from trishul_smi.resolver import resolver as ri,cache as ca,oid_resolver as oi
from trishul_smi.parser.smi_parser import SmiParser
from trishul_smi.output.json_fmt import JsonFormatter
assert importlib.metadata.version("trishul-smi")==cfg["version"]
assert Path(trishul_smi.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
import_wall=time.perf_counter_ns()-worker_start_wall;import_cpu=time.process_time_ns()-worker_start_cpu
logging.basicConfig(level=logging.WARNING,format="%(name)s: %(levelname)s: %(message)s")
profile=cfg["profile"]
names=cfg["names"];stages={};cycles=[];lock=threading.Lock();local=threading.local()
# All counters are inclusive and nested stages are deliberately not additive.
def add(key,wall,cpu,clock):
    with lock:
        rows=stages.setdefault(key,{"count":0,"wall_ns":0,"cpu_ns":0,"cpu_clock":clock})
        rows["count"]+=1;rows["wall_ns"]+=wall;rows["cpu_ns"]+=cpu
def syncwrap(obj,n,key=None,cache_guard=False):
    if not hasattr(obj,n):return
    old=getattr(obj,n);label=key or n
    def wrapped(*args,**kw):
        w=time.perf_counter_ns();c=time.thread_time_ns()
        if cache_guard:local.cache_depth=getattr(local,"cache_depth",0)+1
        try:return old(*args,**kw)
        finally:
            if cache_guard:local.cache_depth-=1
            add(label,time.perf_counter_ns()-w,time.thread_time_ns()-c,"thread")
    setattr(obj,n,wrapped)
def asyncwrap(obj,n,key,cycle=False):
    old=getattr(obj,n)
    async def wrapped(*args,**kw):
        w=time.perf_counter_ns();c=time.process_time_ns()
        try:
            r=await old(*args,**kw)
            if cycle:cycles.append({"cycle_members":r.cycle_members,"cached":sorted(r.cached),"source_paths":{k:str(v) for k,v in r.source_paths.items()},"aliases":r.aliases})
            return r
        finally:add(key,time.perf_counter_ns()-w,time.process_time_ns()-c,"process-inclusive-async")
    setattr(obj,n,wrapped)
stage_keys=["MibCache.get","MibCache.put","MibCache._path","MibCache._is_stale","cache.read_bytes","cache.orjson.loads","cache._module_from_dict","FileReader.fetch_with_source","MibResolver.resolve","MibResolver._record_module","MibResolver._reconcile_name","resolver._parse_wave_batch","SmiParser.parse","resolve_oids","_cycle_ends","_resolve_cycle","_lookup_external_parent","JsonFormatter.format","build_manifest_bytes","build_oid_index_bytes","_atomic_write","MibCompiler.compile_coroutine"]
if profile:
    for obj,n,key in [(ca.MibCache,"put","MibCache.put"),(ca.MibCache,"_path","MibCache._path"),(ca.MibCache,"_is_stale","MibCache._is_stale"),(ca,"_module_from_dict","cache._module_from_dict"),(ri.MibResolver,"_record_module","MibResolver._record_module"),(ri.MibResolver,"_reconcile_name","MibResolver._reconcile_name"),(ri,"_parse_wave_batch","resolver._parse_wave_batch"),(SmiParser,"parse","SmiParser.parse"),(ci,"resolve_oids","resolve_oids"),(oi,"_cycle_ends","_cycle_ends"),(oi,"_resolve_cycle","_resolve_cycle"),(oi,"_lookup_external_parent","_lookup_external_parent"),(JsonFormatter,"format","JsonFormatter.format"),(ci,"build_manifest_bytes","build_manifest_bytes"),(ci,"build_oid_index_bytes","build_oid_index_bytes"),(ci,"_atomic_write","_atomic_write")]:syncwrap(obj,n,key)
    syncwrap(ca.MibCache,"get","MibCache.get",cache_guard=True)
    orig_read=Path.read_bytes
    def read_wrapped(self,*a,**k):
        if not getattr(local,"cache_depth",0):return orig_read(self,*a,**k)
        w=time.perf_counter_ns();c=time.thread_time_ns()
        try:return orig_read(self,*a,**k)
        finally:add("cache.read_bytes",time.perf_counter_ns()-w,time.thread_time_ns()-c,"thread")
    Path.read_bytes=read_wrapped
    orig_load=ca.orjson.loads
    def load_wrapped(*a,**k):
        if not getattr(local,"cache_depth",0):return orig_load(*a,**k)
        w=time.perf_counter_ns();c=time.thread_time_ns()
        try:return orig_load(*a,**k)
        finally:add("cache.orjson.loads",time.perf_counter_ns()-w,time.thread_time_ns()-c,"thread")
    ca.orjson.loads=load_wrapped
    asyncwrap(FileReader,"fetch_with_source","FileReader.fetch_with_source")
    asyncwrap(ri.MibResolver,"resolve","MibResolver.resolve",cycle=True)
    asyncwrap(MibCompiler,"compile","MibCompiler.compile_coroutine")
def one(idx):
    out=Path(cfg["out"])/f"iter-{idx:03d}";out.mkdir(parents=True)
    w=time.perf_counter_ns();c=time.process_time_ns()
    comp=MibCompiler(CompilerConfig(output_dir=out,cache_dir=Path(cfg["cache"]),cache_ttl_days=0,emit_manifest=True,emit_oid_index=True,reproducible=True,no_texts=False,permissive=cfg["permissive"]))
    comp.add_reader(FileReader(*map(Path,cfg["dirs"])))
    ctor_wall=time.perf_counter_ns()-w;ctor_cpu=time.process_time_ns()-c
    w=time.perf_counter_ns();c=time.process_time_ns()
    result=asyncio.run(comp.compile(*names))
    native_wall=time.perf_counter_ns()-w;native_cpu=time.process_time_ns()-c
    rows=[]
    for r in result:
        d=dataclasses.asdict(r);d["output_paths"]=[Path(x).name for x in r.output_paths];d["source_path"]=str(r.source_path) if r.source_path is not None else None;rows.append(d)
    return {"iteration":idx,"constructor_wall_ns":ctor_wall,"constructor_cpu_ns":ctor_cpu,"native_wall_ns":native_wall,"native_cpu_ns":native_cpu,"rows":rows,"output":str(out)}
warmup=None
if cfg["warmup"]:
    warmup=one(0);stages.clear();cycles.clear()
results=[one(i+int(cfg["warmup"])) for i in range(cfg["reps"])]
status=Path("/proc/self/status").read_text().splitlines()
vm={x.split(":")[0]:int(x.split()[1])*1024 for x in status if x.startswith(("VmHWM:","VmRSS:"))}
usage=resource.getrusage(resource.RUSAGE_SELF)
data={"version":cfg["version"],"affinity":sorted(os.sched_getaffinity(0)),"profile":profile,"warmup":warmup,"results":results,"stage_counts_inclusive":{k:stages.get(k,{"count":0,"wall_ns":0,"cpu_ns":0,"cpu_clock":"not-called"}) for k in stage_keys} if profile else None,"resolved_cycle_traces":cycles,"import_and_setup_wall_ns":import_wall,"import_and_setup_cpu_ns":import_cpu,"post_exec_VmHWM_bytes":vm["VmHWM"],"post_exec_VmRSS_bytes":vm["VmRSS"],"worker_wall_ns":time.perf_counter_ns()-worker_start_wall,"worker_cpu_ns":time.process_time_ns()-worker_start_cpu,"self_user_s":usage.ru_utime,"self_system_s":usage.ru_stime}
record.write_text(json.dumps(data,sort_keys=True,separators=(",",":"))+"\n")
