"""One fresh-process enum-rich formatter-only observation. Parsing/OID resolution are setup."""
import os,sys,time
worker_start_wall=time.perf_counter_ns();worker_start_cpu=time.process_time_ns()
import hashlib,importlib.metadata,json,resource
from pathlib import Path
cfg=json.loads(Path(sys.argv[1]).read_text());version=cfg["version"];record=Path(cfg["record"])
def deny(event,args):
    if event in {"socket.getaddrinfo","socket.gethostbyname","socket.gethostbyname_ex","socket.gethostbyaddr"}:raise RuntimeError("offline lookup prohibited")
    if event=="socket.connect" and getattr(args[0],"family",None) in (2,10):raise RuntimeError("offline connect prohibited")
sys.addaudithook(deny)
import trishul_smi
from trishul_smi.parser.smi_parser import SmiParser
from trishul_smi.resolver.oid_resolver import resolve_oids
from trishul_smi.output.json_fmt import JsonFormatter
from trishul_smi.output.json_ir import make_json_artifact_metadata
assert importlib.metadata.version("trishul-smi")==version
assert Path(trishul_smi.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
assert cfg["names"]==["ENUMBENCH-MIB"] and cfg.get("reps",1)==1 and not cfg.get("warmup") and not cfg.get("profile")
src=Path(cfg["source"]);raw=src.read_bytes()
assert hashlib.sha256(raw).hexdigest()=="052ae4f247598ef03cc362428085b65cb068d6405533730e9f98b18c9ba2625d"
module=SmiParser().parse(raw.decode("utf-8"),permissive=False)
assert module.name=="ENUMBENCH-MIB" and not module.warnings
resolve_oids([module])
fmt=JsonFormatter(no_texts=False,compact=False,permissive=False,modules_by_name={module.name:module},artifact_metadata=make_json_artifact_metadata(reproducible=True))
import_setup_wall=time.perf_counter_ns()-worker_start_wall;import_setup_cpu=time.process_time_ns()-worker_start_cpu
validate_only=bool(cfg.get("validate_only",False));calls=1 if validate_only else 16
assert cfg.get("format_calls",16)==16
outputs=[];per_call=[]
for i in range(calls):
    if not validate_only:w=time.perf_counter_ns();c=time.process_time_ns()
    outputs.append(fmt.format(module))
    if not validate_only:per_call.append(dict(wall_ns=time.perf_counter_ns()-w,cpu_ns=time.process_time_ns()-c))
# Every call must emit exactly identical bytes. Validate outside native format clock.
assert len(set(outputs))==1
artifact=json.loads(outputs[0]);assert artifact["schema_version"]=="1.1" and artifact["producer_version"]==version and artifact["generated_by"]=="trishul-smi" and artifact["generated_at"]=="1970-01-01T00:00:00Z"
assert artifact["module"]==module.name and not artifact.get("warnings")
assert set(artifact["objects"])=={"enumRoot"}|{f"enumObj{i:03d}" for i in range(512)}
for i in range(512):
    row=artifact["objects"][f"enumObj{i:03d}"]
    assert row["enums"]==({"enabled":1,"disabled":2} if i%2 else {"up":1,"down":2,"testing":3})
    expected=[1,3,6,1,4,1,55558,1,i+1]
    assert row["oid_path"]==expected and row["oid"]==".".join(map(str,expected))
artifact.pop("producer_version")
semantic_sha=hashlib.sha256(json.dumps(artifact,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()
assert not cfg.get("expected_semantic_sha256") or cfg["expected_semantic_sha256"]==semantic_sha
out=Path(cfg["out"]);out.mkdir(parents=True,exist_ok=True);p=out/"ENUMBENCH-MIB.json";p.write_bytes(outputs[0])
status=Path("/proc/self/status").read_text().splitlines();vm={x.split(":")[0]:int(x.split()[1])*1024 for x in status if x.startswith(("VmHWM:","VmRSS:"))}
usage=resource.getrusage(resource.RUSAGE_SELF)
result=dict(iteration=0,native_wall_ns=sum(x["wall_ns"] for x in per_call),native_cpu_ns=sum(x["cpu_ns"] for x in per_call),semantic_sha256=semantic_sha,format_calls=calls,per_call=per_call,output=str(out),output_sha256=hashlib.sha256(outputs[0]).hexdigest(),validated_enums=512)
data=dict(version=version,affinity=sorted(os.sched_getaffinity(0)),profile=False,warmup=None,results=[result],stage_counts_inclusive=None,resolved_cycle_traces=[],semantic_sha256=semantic_sha,validate_only=validate_only,import_and_setup_wall_ns=import_setup_wall,import_and_setup_cpu_ns=import_setup_cpu,post_exec_VmHWM_bytes=vm["VmHWM"],post_exec_VmRSS_bytes=vm["VmRSS"],worker_wall_ns=time.perf_counter_ns()-worker_start_wall,worker_cpu_ns=time.process_time_ns()-worker_start_cpu,self_user_s=usage.ru_utime,self_system_s=usage.ru_stime)
record.write_text(json.dumps(data,sort_keys=True,separators=(",",":"))+"\n")
