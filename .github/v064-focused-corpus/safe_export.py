"""Validate exact sanitized receipt schema and re-emit a fresh bounded ZIP."""
from __future__ import annotations
import gzip,hashlib,io,json,os,re,stat,sys,zipfile,zlib
from pathlib import Path
MAX=128*1024**2
MAX_PACKED=120*1024**2
MAX_DOC=256*1024**2
MAX_SUMMARY=1024**2
PROTOCOL="TSMI-V064-FORMATTER-CORPUS-V1"
HEX=re.compile(r"[0-9a-f]{64}")
SOURCE_ID=re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,511}")
STATES={"compiled","cached","failed","missing","skipped"}

def check(ok):
    if not ok: raise ValueError("unsafe_sanitized_receipt")

def exact_keys(obj,keys):
    check(type(obj) is dict and set(obj)==set(keys.split()))

def nat(x,cap):
    check(type(x) is int and 0<=x<=cap)

def digest(x):
    check(type(x) is str and HEX.fullmatch(x))

def flags(xs,allowed):
    check(type(xs) is list and all(type(v) is str and len(v)<=90 for v in xs))
    check(len(xs)<=len(allowed) and len(xs)==len(set(xs)) and set(xs)<=allowed)

def canonical(x):
    return json.dumps(x,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode("utf8")

def unique_pairs(xs):
    obj=dict(xs)
    check(len(obj)==len(xs))
    return obj

def decode_canonical(raw,newline=False):
    obj=json.loads(raw,object_pairs_hook=unique_pairs,parse_constant=lambda _: (_ for _ in ()).throw(ValueError("constant")))
    check(raw==canonical(obj)+(b"\n" if newline else b""))
    return obj

def single_gzip(raw):
    # Deterministic gzip header (no extra/name/comment, mtime0, compresslevel6).
    check(18<=len(raw)<=MAX_PACKED and raw[:9]==b"\x1f\x8b\x08\0\0\0\0\0\0" and raw[9] in (3,255))
    d=zlib.decompressobj(16+zlib.MAX_WBITS)
    plain=d.decompress(raw,MAX_DOC+1)
    check(len(plain)<=MAX_DOC and d.eof and not d.unused_data and not d.unconsumed_tail)
    check(d.flush()==b"")
    # Canonical compressed output eliminates forwarding arbitrary gzip metadata
    # or arbitrary deflate encoding. Exact same pinned Python/zlib in auditor.
    repacked=gzip.compress(plain,compresslevel=6,mtime=0)
    check(repacked==raw)
    return plain,repacked

def status_counts(x,n):
    check(type(x) is dict and set(x)<=STATES)
    for v in x.values():nat(v,n)
    check(sum(x.values())==n)

def write_member(z,name,raw):
    i=zipfile.ZipInfo(name,date_time=(1980,1,1,0,0,0))
    i.create_system=3;i.external_attr=(stat.S_IFREG|0o600)<<16
    i.compress_type=zipfile.ZIP_STORED
    z.writestr(i,raw)

def validate_and_export(root,mode,validate_public_proof,holds,abort_holds,run_id,workflow_sha):
    check(type(run_id) is int and run_id>0 and isinstance(workflow_sha,str) and re.fullmatch('[0-9a-f]{40}',workflow_sha))
    check(mode in ("strict","permissive"))
    abort=set(abort_holds)
    allowed=set(holds)-abort
    extra={"incomplete","final_accounting","unexpected_direct_delta"}
    directory=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    fd=None
    try:
        fd=os.open("sanitized-evidence.zip",os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=directory)
        s=os.fstat(fd)
        check(stat.S_ISREG(s.st_mode) and s.st_nlink==1 and 0<s.st_size<=MAX)
        output=io.BytesIO()
        with os.fdopen(os.dup(fd),"rb") as stream, zipfile.ZipFile(stream) as z, zipfile.ZipFile(output,"w",compression=zipfile.ZIP_STORED) as out:
            infos=z.infolist();names=[i.filename for i in infos]
            check(not z.comment and len(names)==len(set(names)) and 1<=len(names)<=11 and "summary.json" in names)
            check(all(not i.is_dir() and not i.flag_bits&1 and not i.comment and not i.extra
                      and i.compress_type==zipfile.ZIP_STORED
                      and stat.S_IFMT(i.external_attr>>16) in (0,stat.S_IFREG)
                      and i.file_size==i.compress_size and i.file_size>0 for i in infos))
            batches=[f'batch-{i:02d}.json.gz' for i in range(len(names)-1)]
            check(set(names)=={"summary.json",*batches})
            check(sum(z.getinfo(n).file_size for n in batches)<=MAX_PACKED and z.getinfo("summary.json").file_size<=MAX_SUMMARY)
            summary=decode_canonical(z.read("summary.json"),True)
            exact_keys(summary,"protocol mode status audited_batch_count totals hold_codes receipts no_timing independent_approval")
            check(summary["protocol"]==PROTOCOL and summary["mode"]==mode and summary["no_timing"] is True and summary["independent_approval"] is False)
            nat(summary["audited_batch_count"],10)
            check(summary["audited_batch_count"]==len(batches) and type(summary["receipts"]) is list and len(summary["receipts"])==len(batches))
            check(summary["status"] in ("COLLECTED_PENDING_INDEPENDENT_REVIEW","HOLD_INCOMPLETE_OR_ADVERSE"))
            flags(summary["hold_codes"],allowed|extra|abort)
            abort_flags=set(summary["hold_codes"])&abort
            check(len(abort_flags)<=1)
            if abort_flags:
                check(len(batches)<10 and "incomplete" in summary["hold_codes"])
            check((summary["status"]=="COLLECTED_PENDING_INDEPENDENT_REVIEW")==(len(batches)==10 and not summary["hold_codes"]))
            exact_keys(summary["totals"],"A B gained lost")
            sums={"A":{"accepted":0,"failed":0},"B":{"accepted":0,"failed":0},"gained":0,"lost":0}
            all_flags=set();initial_grammar=None;initial_build=None
            for arm in ("A","B"):
                exact_keys(summary["totals"][arm],"accepted failed")
                for v in summary["totals"][arm].values():nat(v,4820)
            for k in ("gained","lost"):nat(summary["totals"][k],4820)
            for i,(name,r) in enumerate(zip(batches,summary["receipts"],strict=True)):
                exact_keys(r,"batch file bytes sha256 historical_match hold_codes")
                nat(r["batch"],9);check(r["batch"]==i and r["file"]==name)
                nat(r["bytes"],MAX_PACKED);digest(r["sha256"]);flags(r["hold_codes"],allowed)
                check(type(r["historical_match"]) is bool and (r["historical_match"] or bool(r["hold_codes"])))
                all_flags.update(r["hold_codes"])
                raw=z.read(name)
                check(len(raw)==r["bytes"] and hashlib.sha256(raw).hexdigest()==r["sha256"])
                plain,repacked=single_gzip(raw)
                proof=decode_canonical(plain)
                check(proof["provenance"]["run_id"]==run_id and proof["provenance"]["workflow_sha"]==workflow_sha)
                check(validate_public_proof(proof) is True)
                observed={a:proof[a]["grammar"] for a in ("A","B")}
                context={k:proof[k] for k in ("builds","provenance")}
                if i==0:
                    initial_grammar=observed;initial_build=context
                else:
                    check(canonical(observed)==canonical(initial_grammar))
                    check(canonical(context)==canonical(initial_build))
                check(proof["protocol"]==PROTOCOL and proof["mode"]==mode and type(proof["batch"]) is int and proof["batch"]==i and proof["no_timing"] is True)
                check(proof["historical_match"] is r["historical_match"] and proof["hold_codes"]==r["hold_codes"])
                n=320 if i==9 else 500
                for arm in ("A","B"):
                    st=proof[arm]["status_counts"]
                    check(set(st)<=STATES)
                    if st.get("missing",0) or st.get("skipped",0):
                        check("unexpected_target_behavior" in r["hold_codes"])
                    status_counts(st,n)
                    sums[arm]["accepted"]+=st.get("compiled",0)+st.get("cached",0)
                    sums[arm]["failed"]+=sum(st.get(k,0) for k in ("failed","missing","skipped"))
                for k in ("gained","lost"):
                    v=proof["delta"][k+"_count"];nat(v,n);sums[k]+=v
                write_member(out,name,repacked)
            check(summary["totals"]==sums)
            final_flags=set(all_flags)|abort_flags
            if len(batches)!=10:final_flags.add("incomplete")
            else:
                expected=(4177,643) if mode=="strict" else (4602,218)
                if any((sums[k]["accepted"],sums[k]["failed"])!=expected for k in ("A","B")):final_flags.add("final_accounting")
                if sums["gained"] or sums["lost"]:final_flags.add("unexpected_direct_delta")
            check(set(summary["hold_codes"])==final_flags)
            check(("incomplete" in summary["hold_codes"])==(len(batches)!=10))
            check(sums["A"]["accepted"]+sums["gained"]-sums["lost"]==sums["B"]["accepted"])
            write_member(out,"summary.json",canonical(summary)+b"\n")
        check(output.tell()<=MAX)
        return output.getvalue()
    finally:
        if fd is not None:os.close(fd)
        os.close(directory)

def main():
    check(__debug__ and len(sys.argv)==5 and sys.argv[3].isascii() and sys.argv[3].isdigit())
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    from public_proof import ABORT_HOLDS,HOLDS,validate_public_proof
    raw=validate_and_export(Path(sys.argv[1]),sys.argv[2],validate_public_proof,HOLDS,ABORT_HOLDS,int(sys.argv[3]),sys.argv[4])
    sys.stdout.buffer.write(raw)
if __name__=="__main__":
    try:main()
    except BaseException:raise SystemExit(3) from None
