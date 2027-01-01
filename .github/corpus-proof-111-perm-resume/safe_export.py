"""Validate exact sanitized receipt schema and re-emit a fresh bounded ZIP."""
from __future__ import annotations
import gzip,hashlib,io,json,os,re,stat,sys,zipfile,zlib
from pathlib import Path
MAX=128*1024**2
MAX_PACKED=120*1024**2
MAX_DOC=256*1024**2
MAX_SUMMARY=1024**2
PROTOCOL="TSMI-CORRECTNESS-V1"
HOLDS={"no_audited_batch","lost_direct","changed_surviving_root","unexpected_new_target",
       "existing_artifact_changed_or_removed","index_owner_removed_or_reassigned",
       "existing_oid_owner_set_changed","new_ambiguous_oid","native_cache_lost_or_changed",
       "historical_baseline_mismatch","candidate_prefix_reconstruction_mismatch",
       "new_root_absolute_or_reference_witness_missing","new_or_changed_structural_opaque_values"}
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

def flags(xs):
    check(type(xs) is list and len(xs)<=len(HOLDS) and len(xs)==len(set(xs)) and set(xs)<=HOLDS)

def ident(x):
    if type(x) is dict:
        exact_keys(x,"opaque_sha256");digest(x["opaque_sha256"])
    else:
        check(type(x) is str and SOURCE_ID.fullmatch(x))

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

def validate_and_export(root,validate_public_proof):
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
            batches=sorted(n for n in names if n!="summary.json")
            check(batches==[f"batch-{i:02}.json.gz" for i in range(len(batches))])
            check(sum(z.getinfo(n).file_size for n in batches)<=MAX_PACKED and z.getinfo("summary.json").file_size<=MAX_SUMMARY)
            summary=decode_canonical(z.read("summary.json"),True)
            exact_keys(summary,"protocol status audited_batch_count prefix_reconstruction_counted_twice suffix_counts new_direct automatic_hold_codes receipts no_timing independent_approval")
            check(summary["protocol"]==PROTOCOL and summary["prefix_reconstruction_counted_twice"] is False and summary["no_timing"] is True and summary["independent_approval"] is False)
            nat(summary["audited_batch_count"],10)
            check(summary["audited_batch_count"]==len(batches) and type(summary["receipts"]) is list and len(summary["receipts"])==len(batches))
            check(summary["status"] in ("CORRECTNESS_COMPLETE_HOLD_PENDING_INDEPENDENT_REVIEW","HOLD_INCOMPLETE_OR_ADVERSE"))
            flags(summary["automatic_hold_codes"])
            check((summary["status"]=="CORRECTNESS_COMPLETE_HOLD_PENDING_INDEPENDENT_REVIEW")==(len(batches)==10 and not summary["automatic_hold_codes"]))
            check(type(summary["new_direct"]) is list and len(summary["new_direct"])<=4820)
            for x in summary["new_direct"]:ident(x)
            sums={"accepted":0,"failed":0,"new":0,"lost":0};new=[]
            for i,(name,r) in enumerate(zip(batches,summary["receipts"])):
                exact_keys(r,"batch file bytes sha256 baseline_historical_match prefix_reconstruction_match automatic_hold_codes")
                nat(r["batch"],9);check(r["batch"]==i and r["file"]==name)
                nat(r["bytes"],MAX_PACKED);digest(r["sha256"]);flags(r["automatic_hold_codes"])
                check(type(r["baseline_historical_match"]) is bool and (type(r["prefix_reconstruction_match"]) is bool if i==0 else r["prefix_reconstruction_match"] is None))
                check(i==len(batches)-1 or not r["automatic_hold_codes"])
                raw=z.read(name)
                check(len(raw)==r["bytes"] and hashlib.sha256(raw).hexdigest()==r["sha256"])
                plain,repacked=single_gzip(raw)
                proof=decode_canonical(plain)
                # Independent exact reviewed public table schema; no permissive
                # fallback if missing, unknown field, free-form text, or invalid.
                check(validate_public_proof(proof) is True)
                check(proof["protocol"]==PROTOCOL and proof["mode"]=="permissive" and type(proof["batch"]) is int and proof["batch"]==i and proof["no_timing"] is True)
                check(proof["baseline_historical_match"] is r["baseline_historical_match"] and proof["candidate_prefix_reconstruction_match"] is r["prefix_reconstruction_match"])
                check(proof["candidate_prefix_counted"] is (False if i==0 else None) and proof["candidate_suffix_counted"] is (i>0))
                check(proof["delta"]["automatic_hold_codes"]==r["automatic_hold_codes"])
                n=320 if i==9 else 500
                status_counts(proof["baseline_status"],n);status_counts(proof["candidate_status"],n)
                if i:
                    st=proof["candidate_status"];delta=proof["delta"]
                    sums["accepted"]+=st.get("compiled",0)+st.get("cached",0)
                    sums["failed"]+=st.get("failed",0)
                    sums["new"]+=len(delta["new_direct"]);sums["lost"]+=len(delta["lost_direct"])
                    new+=delta["new_direct"]
                write_member(out,name,repacked)
            if batches:
                check(summary["automatic_hold_codes"]==summary["receipts"][-1]["automatic_hold_codes"])
                check(summary["suffix_counts"]==sums and summary["new_direct"]==new)
                for value in summary["suffix_counts"].values():nat(value,4320)
            else:
                check(summary["suffix_counts"]=={} and summary["new_direct"]==[] and summary["automatic_hold_codes"]==["no_audited_batch"])
            write_member(out,"summary.json",canonical(summary)+b"\n")
        check(output.tell()<=MAX)
        return output.getvalue()
    finally:
        if fd is not None:os.close(fd)
        os.close(directory)

def main():
    check(__debug__ and len(sys.argv)==2)
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    from public_proof import validate_public_proof
    raw=validate_and_export(Path(sys.argv[1]),validate_public_proof)
    sys.stdout.buffer.write(raw)
if __name__=="__main__":
    try:main()
    except BaseException:raise SystemExit(3) from None
