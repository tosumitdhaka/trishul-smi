"""Independent bundle, requested-target, CLI/cache, wheel provenance checks."""
import collections,hashlib,json,re,subprocess,zipfile
from pathlib import Path
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def digest(v):return hashlib.sha256(json.dumps(v,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()
def bundle(out,version,rows,permissive):
    hashes={};modules={};sidecars={};index={};duplicated=set()
    for p in sorted(out.iterdir()):
        assert p.is_file() and p.suffix==".json",p
        v=json.loads(p.read_bytes())
        assert v["schema_version"]=="1.1" and v["producer_version"]==version and v["generated_by"]=="trishul-smi" and v["generated_at"]=="1970-01-01T00:00:00Z"
        v.pop("producer_version");hashes[p.name]=digest(v)
        if p.name in {"manifest.json","oid_index.json"}:sidecars[p.name]=v;continue
        assert p.name==v["module"]+".json"
        assert (v.get("compile_mode")=="permissive")==permissive
        if not permissive:assert "warnings" not in v
        modules[p.name]=dict(module=v["module"],warning_count=len(v.get("warnings",[])))
        for typ in ("objects","notifications"):
            for name,e in v[typ].items():
                if "oid" not in e:continue
                oid=e["oid"];assert oid==".".join(map(str,e["oid_path"]))
                ref=dict(module=v["module"],object=name,**{"class":e["class"],"object_type":e["object_type"]})
                if e["object_type"]=="OBJECT-TYPE":ref["nodetype"]=e.get("nodetype","scalar")
                if oid in duplicated:continue
                if oid in index:index.pop(oid);duplicated.add(oid)
                else:index[oid]=ref
    if rows is not None:
        expected=set()
        for r in rows:
            if r["status"] in ("compiled","cached"):
                assert r["output_paths"]==[r["name"]+".json"]
                assert not any("formatter error" in w.lower() for w in r["warnings"])
                expected.update(r["output_paths"])
            else:assert not r["output_paths"]
        assert expected==set(modules),(expected-set(modules),set(modules)-expected)
    if modules:
        m=sidecars["manifest.json"]
        assert m["sidecars"]=={"oid_index":"oid_index.json"}
        assert len(m["modules"])==len(modules) and {x["file"] for x in m["modules"]}==set(modules)
        for e in m["modules"]:
            assert e["module"]==modules[e["file"]]["module"]
            if permissive:assert e["compile_mode"]=="permissive" and e["warning_count"]==modules[e["file"]]["warning_count"]
            else:assert "compile_mode" not in e and "warning_count" not in e
        assert sidecars["oid_index.json"]["oids"]==index,"OID index inconsistent with emitted module OIDs"
    else:assert not hashes
    return hashes
def ledger(names,manifest,corpus,rec,hashes):
    trace=rec["trace"];rr=trace["resolver"];assert rr is not None
    grouped=collections.defaultdict(list)
    for r in rec["rows"]:grouped[r["name"]].append(r)
    out={}
    for n in names:
        pinned=manifest[n]["path"];want=str(corpus/pinned)
        fetch=trace["fetches"].get(n,[]);parsed=trace["parsed"].get(n,[]);hits=trace["cache_hits"].get(n,[])
        observed={r["path"] for r in fetch if "path" in r}
        identities={r["declared"] for r in parsed+hits if "declared" in r}
        declared=rr["aliases"].get(n,n);mapped=grouped.get(declared,[]);selected=rr["source_paths"].get(declared)
        direct=False;category="unmapped_hold"
        if observed!={want}:category="pinned_reader_mismatch_hold"
        elif len(mapped)!=1:category="ambiguous_or_missing_result_hold"
        elif len(identities)>1:category="ambiguous_parse_identity_hold"
        elif selected==want and mapped[0]["source_path"]==want:
            if identities and identities!={declared}:category="identity_mismatch_hold"
            elif mapped[0]["status"] in ("compiled","cached"):category="alias_direct" if n!=declared else "direct";direct=True
            else:category="direct_failed"
        elif selected and selected!=want and (identities=={declared} or n==declared):category="coalesced_or_discarded"
        elif mapped[0]["status"]=="missing":category="missing_pinned_source_hold"
        out[n]=dict(requested=n,pinned_source=pinned,pinned_sha256=manifest[n]["sha256"],observed_fetches=fetch,parsed=parsed,cache_hits=hits,declared=declared,selected_source=selected,classification=category,direct_success=direct,result=mapped,resolver_error=rr["errors"].get(n),artifact_sha256=hashes.get(declared+".json"),manifest_sha256=hashes.get("manifest.json"),index_sha256=hashes.get("oid_index.json"))
    assert set(out)==set(names) and len(out)==len(names)
    return out
def wheel_source(source,commit,wheel):
    def git(*a):return subprocess.check_output(["git","-C",str(source),*a],text=True).strip()
    assert git("rev-parse","HEAD")==commit
    tree=git("rev-parse","HEAD^{tree}")
    assert git("status","--porcelain","--untracked-files=all")==""
    files=set(git("ls-tree","-r","--name-only",commit,"trishul_smi").splitlines())
    with zipfile.ZipFile(wheel) as z:
        packed={n for n in z.namelist() if n.startswith("trishul_smi/") and not n.endswith("/")}
        assert packed==files,(files-packed,packed-files)
        for n in sorted(files):assert subprocess.check_output(["git","-C",str(source),"show",commit+":"+n])==z.read(n),n
    return tree
def installed(venv,wheel):
    site=next((venv/"lib").glob("python*/site-packages"))
    with zipfile.ZipFile(wheel) as z:
        names=[n for n in z.namelist() if not n.endswith("/")]
        for n in names:
            if n.endswith(".dist-info/RECORD"):continue
            assert ".data/" not in n,n
            p=site/n;assert p.is_file() and p.read_bytes()==z.read(n),n
        if any(n.startswith("trishul_smi/") for n in names):
            actual={p.relative_to(site).as_posix() for p in (site/"trishul_smi").rglob("*") if p.is_file() and "__pycache__" not in p.parts}
            assert actual=={n for n in names if n.startswith("trishul_smi/")}
def cache_entry(folder,n,schema,perm):
    p=folder/"compiled"/(n+".json");assert p.is_file()
    d=json.loads(p.read_text());assert d["name"]==n and d["cache_schema_version"]==schema
    fp=d["source_fingerprint"];assert fp.endswith(":permissive")==perm and len(fp.split(":")[0])==64
    return d
def check_cli(p,version,kind,names,state,hashes):
    stdout=(p/"stdout.txt").read_text();stderr=(p/"stderr.txt").read_text()
    if kind=="version":return stdout.strip()==f"trishul-smi {version}"
    if kind=="help":return "Usage:" in stdout and "compile" in stdout and "--help" in stdout and not stderr.strip()
    rows=[]
    for line in stdout.splitlines():
        m=re.match(r"^\s*(✅|♻|❌|–)\s+(\S+)(?:\s+(.*))?$",line)
        if m:rows.append((m[1],m[2],(m[3] or "").strip()))
    expected="✅" if state=="cold" else "♻"
    if sorted(n for _,n,_ in rows)!=sorted(names) or not all(st==expected for st,_,_ in rows):return False
    if len(rows)!=len(names) or set(hashes)!={n+".json" for n in names}|{"manifest.json","oid_index.json"}:return False
    if state=="offline":return stdout.count("source unavailable")==len(names)
    return not any(x[2] for x in rows)
