"""Fresh installed-wheel API child. Optional forensic trace only for correctness."""
import asyncio,dataclasses,hashlib,importlib.metadata,json,logging,os,sys,time
from pathlib import Path
cfg=json.loads(Path(sys.argv[1]).read_text())
out=Path(cfg["out"]);out.mkdir(parents=True,exist_ok=True)
record=Path(cfg["record"])
def audit(event,args):
    if event in {"socket.getaddrinfo","socket.gethostbyname","socket.gethostbyname_ex","socket.gethostbyaddr"}:raise RuntimeError("offline API lookup denied")
    if event=="socket.connect" and getattr(args[0],"family",None) in (2,10):raise RuntimeError("offline API connect denied")
sys.addaudithook(audit)
import trishul_smi
from trishul_smi import CompilerConfig,FileReader,MibCompiler
from trishul_smi.parser.smi_parser import SmiParser
version=cfg["version"]
assert __debug__
assert importlib.metadata.version("trishul-smi")==version
assert Path(trishul_smi.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
rows=[];trace={};compile_ns=None
def error(e):return dict(error_type=type(e).__name__,error=str(e),line=getattr(e,"line",None),column=getattr(e,"column",None),hint=getattr(e,"hint",None))
logging.basicConfig(level=logging.WARNING,format="%(name)s: %(levelname)s: %(message)s")
if cfg["kind"]=="parse":
    parser=SmiParser()
    for f in cfg["files"]:
        p=Path(f);data=p.read_bytes()
        try:text=data.decode("utf-8")
        except UnicodeDecodeError:text=data.decode("latin-1")
        try:
            t=time.perf_counter_ns();module=parser.parse(text,permissive=cfg["permissive"]);elapsed=time.perf_counter_ns()-t
            digest=hashlib.sha256(json.dumps(dataclasses.asdict(module),sort_keys=True,default=str).encode()).hexdigest()
            rows.append(dict(name=p.stem,status="parsed",module=module.name,warnings=module.warnings,digest=digest,parse_ns=elapsed))
        except Exception as e:rows.append(dict(name=p.stem,status="failed",**error(e)))
else:
    reader=FileReader
    if cfg.get("trace"):
        from trishul_smi.resolver import resolver as impl
        from trishul_smi.resolver.cache import MibCache
        trace=dict(fetches={},parsed={},cache_hits={},resolver=None)
        class TraceReader(FileReader):
            async def fetch_with_source(self,name):
                try:text,path=await super().fetch_with_source(name)
                except Exception as e:
                    trace["fetches"].setdefault(name,[]).append(error(e));raise
                trace["fetches"].setdefault(name,[]).append(dict(path=str(path),source_text_hash=hashlib.sha256(text.encode()).hexdigest()))
                return text,path
        reader=TraceReader
        batch=impl._parse_wave_batch
        def batch_trace(*a,**k):
            result=batch(*a,**k)
            for n,v in result.items():trace["parsed"].setdefault(n,[]).append(error(v) if isinstance(v,Exception) else dict(declared=v.name,warnings=list(v.warnings)))
            return result
        impl._parse_wave_batch=batch_trace
        get=MibCache.get
        def cache_trace(self,name,*a,**k):
            v=get(self,name,*a,**k)
            if v is not None:trace["cache_hits"].setdefault(name,[]).append(dict(declared=v.name,warnings=list(v.warnings),fingerprint_requested=a[0] if a else k.get("fingerprint"),allow_permissive=k.get("allow_permissive",True)))
            return v
        MibCache.get=cache_trace
        resolve=impl.MibResolver.resolve
        async def resolver_trace(self,names):
            v=await resolve(self,names)
            trace["resolver"]=dict(aliases=v.aliases,cached=sorted(v.cached),source_paths={n:str(p) for n,p in v.source_paths.items()},source_fingerprints=v.source_fingerprints,errors={n:error(e) for n,e in v.errors.items()},cycle_members=v.cycle_members,modules=[m.name for m in v.modules])
            return v
        impl.MibResolver.resolve=resolver_trace
    comp=MibCompiler(CompilerConfig(output_dir=out,cache_dir=Path(cfg["cache"]) if cfg["cache"] else None,cache_ttl_days=0 if cfg.get("ttl0") else 7,emit_manifest=True,emit_oid_index=True,reproducible=True,no_texts=cfg["no_texts"],permissive=cfg["permissive"]))
    comp.add_reader(reader(*map(Path,cfg["dirs"])))
    t=time.perf_counter_ns()
    try:result=asyncio.run(comp.compile(*cfg["names"]))
    except BaseException as e:
        record.write_text(json.dumps(dict(version=version,rows=rows,trace=trace,fatal=error(e),affinity=sorted(os.sched_getaffinity(0))),sort_keys=True,indent=2)+"\n");raise
    compile_ns=time.perf_counter_ns()-t
    for r in result:
        d=dataclasses.asdict(r);d["output_paths"]=[Path(p).name for p in r.output_paths];d["source_path"]=str(r.source_path) if r.source_path is not None else None;rows.append(d)
record.write_text(json.dumps(dict(version=version,rows=rows,trace=trace,compile_ns=compile_ns,affinity=sorted(os.sched_getaffinity(0))),sort_keys=True,indent=2)+"\n")
