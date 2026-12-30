"""Fresh-run native same-work validator. No clocks collected here; validation is post-child."""
import hashlib,json,re
from pathlib import Path
from evidence import bundle,digest,sha
# Exact BASE_MIBS set source verified byte-identical in A and final C.
BASE_MIBS=frozenset(("SNMPv2-SMI","SNMPv2-TC","SNMPv2-CONF","SNMPv2-MIB","SNMPv2-SMI-v1","SNMPv2-TC-v1","RFC1155-SMI","RFC1213-MIB","RFC-1212","RFC-1215"))
BASE_CONSTANTS_SHA256="2b6203c6afc0fb4dc58ae1a311a0701f2e9a553ab652c373c792f913f1d01acd"

def _files(manifest):
    """Canonical manifest {files:[{path,sha256,...}],targets:[{name,path,...}]} or path mapping."""
    if isinstance(manifest,list):entries=manifest
    elif "files" in manifest:entries=manifest["files"]
    else:entries=[dict(path=n,**(d if isinstance(d,dict) else {"sha256":d})) for n,d in manifest.items()]
    out={x["path"]:x for x in entries};assert len(out)==len(entries)
    return out

def _source(path,root,files):
    root=Path(root).resolve();p=Path(path).resolve(strict=True);rel=p.relative_to(root).as_posix()
    assert rel in files and p.is_file()
    raw=p.read_bytes();assert len(raw)<=10*1024**2
    expected=files[rel];h=hashlib.sha256(raw).hexdigest();assert h==expected["sha256"]
    if "bytes" in expected:assert len(raw)==expected["bytes"]
    try:source=raw.decode("utf-8")
    except UnicodeDecodeError:source=raw.decode("latin-1")
    return dict(path=rel,raw_sha256=h,source_text_hash=hashlib.sha256(source.encode("utf-8")).hexdigest(),bytes=len(raw))

def _explicit_source(name,s,manifest,files):
    targets=manifest.get("targets",[]) if isinstance(manifest,dict) else []
    selected={t["name"]:t["path"] for t in targets}
    if name in selected:return selected[name]==s["path"]
    # Synthetic fixture manifests are unique by stem; never guess duplicate real paths.
    candidates=[p for p in files if Path(p).stem==name]
    return candidates==[s["path"]] or set(candidates)=={s["path"]}

def _record(record,version):
    assert record["version"]==version and record["profile"] is False and record["warmup"] is None
    assert record["stage_counts_inclusive"] is None and record["resolved_cycle_traces"]==[]
    assert record["post_exec_VmHWM_bytes"]>0 and record["post_exec_VmRSS_bytes"]>0
    results=record["results"];assert len(results)==1,"fresh process must have one native iteration"
    for it in results:
        assert it["native_wall_ns"]>0 and it["native_cpu_ns"]>0
        assert Path(it["output"]).is_dir()
    return results

def _cache(cache_dir,subdir,schema,perm,sources):
    """All primary and dependency native cache entry keys, declared identity, raw+AST SHA."""
    cache_dir=Path(cache_dir);c=cache_dir/subdir;assert c.is_dir()
    paths=sorted(c.iterdir());assert paths and all(p.is_file() and p.suffix==".json" for p in paths)
    entries={};suffix=":permissive" if perm else ""
    for p in paths:
        raw=p.read_bytes();d=json.loads(raw);name=d["name"]
        assert name in sources and d["cache_schema_version"]==schema
        s=sources[name];assert p.stem in (name,Path(s["path"]).stem)
        fp=d["source_fingerprint"];assert fp==s["source_text_hash"]+suffix
        # Same native schema/version cache must be byte-identical. Cross release raw
        # representation may change legitimately; preserve full normalized AST digest
        # for disclosure, not pretend as-built cache payloads were identical.
        d.pop("cache_schema_version")
        entries[p.name]=dict(declared=name,source_fingerprint=fp,sha256=hashlib.sha256(raw).hexdigest(),ast_sha256=digest(d),bytes=len(raw))
    assert set(x["declared"] for x in entries.values())==set(sources)
    assert all((n+".json") in entries for n in sources)
    return entries

def _semantic_rows(rows,sources,names,state,cache_entries):
    expected="compiled" if state=="cold" else "cached"
    by={}
    for r in rows:
        n=r["name"];assert n not in by and n in sources and r["status"]==expected and r["error"] is None
        # Only explicitly requested targets, no aliases; dependencies also require
        # true success, no extra unclassified target or missing dependency.
        assert bool(r["is_dependency"])==(n not in names)
        assert not r["missing_dependencies"]
        v=dict(r);warnings=list(v["warnings"])
        if state=="offline":
            assert r["source_path"] is None
            extra=[w for w in warnings if re.fullmatch(r"serving cached .+; source unavailable",w)]
            assert len(extra)==1
            allowed={f"serving cached {Path(k).stem!r}; source unavailable" for k,x in cache_entries.items() if x["declared"]==n}
            assert extra[0] in allowed
            warnings.remove(extra[0])
        else:
            assert r["source_path"] is not None
            assert not any("source unavailable" in w for w in warnings)
        v["warnings"]=warnings;v["status"]="success";v["source_path"]=sources[n]["path"];by[n]=v
    assert set(by)==set(sources) and set(names)<=set(by)
    return [by[n] for n in sorted(by)]

def _closure(graph,sources,entries):
    alias={Path(k).stem:v["declared"] for k,v in entries.items()}
    edges={}
    for n,deps in graph.items():
        row={}
        for dep in deps:
            if dep in sources:row[dep]=dict(kind="declared",provider=dep)
            elif dep in alias and alias[dep] in sources:row[dep]=dict(kind="source-cache-alias",provider=alias[dep])
            elif dep in BASE_MIBS:row[dep]=dict(kind="known-transitive-base-exemption",provider=dep)
            else:raise AssertionError(f"Unresolved/unrecognized import provider {dep!r} for {n!r}")
        edges[n]=row
    return dict(base_constants_sha256=BASE_CONSTANTS_SHA256,edges=edges,aliases={k:v for k,v in alias.items() if k!=v})
def inspect_prime(record,cache_dir,*,version,names,permissive,subdir,schema,source_root,manifest):
    names=list(names);assert names and len(set(names))==len(names)
    it=_record(record,version)[0];rows=it["rows"];files=_files(manifest);sources={}
    for r in rows:
        assert r["name"] not in sources and r["status"]=="compiled" and r["source_path"] is not None
        src=_source(r["source_path"],source_root,files)
        if r["name"] in names:assert _explicit_source(r["name"],src,manifest,files)
        sources[r["name"]]=src
    entries=_cache(cache_dir,subdir,schema,permissive,sources)
    canonical=_semantic_rows(rows,sources,names,"cold",entries)
    assets=bundle(Path(it["output"]),version,rows,permissive)
    assert set(assets)=={n+".json" for n in sources}|{"manifest.json","oid_index.json"}
    # Independent closure: the actual emitted imports must either have a declared
    # source/cache entry (including named source aliases) or be an infrastructure
    # base import with no missing_dependencies. Compare actual import graph exactly.
    import_graph={n:json.loads((Path(it["output"])/(n+".json")).read_text())["imports"] for n in sources}
    semantic=dict(names=names,mode="permissive" if permissive else "strict",sources=sources,rows=canonical,assets=assets,imports=import_graph,closure=_closure(import_graph,sources,entries))
    return dict(version=version,subdir=subdir,schema=schema,permissive=permissive,semantic=semantic,semantic_sha256=digest(semantic),cache=entries)

def cache_precheck(cache_dir,prime):
    """Driver calls before a warm/offline child: exact copy from separately primed own arm/mode."""
    entries=_cache(cache_dir,prime["subdir"],prime["schema"],prime["permissive"],prime["semantic"]["sources"])
    assert entries==prime["cache"]
    return digest(entries)

def check_cross_arm(primes):
    assert len(primes)==3 and [p["version"] for p in primes]==["0.6.2","0.6.2","0.6.3"]
    assert all(p["semantic"]==primes[0]["semantic"] and p["semantic_sha256"]==primes[0]["semantic_sha256"] for p in primes)
    assert primes[0]["cache"]==primes[1]["cache"],"A/A native cache primes not byte-identical"
    def identity(p):return {k:(v["declared"],v["source_fingerprint"]) for k,v in p["cache"].items()}
    assert all(identity(p)==identity(primes[0]) for p in primes)
    # As-built cache payloads may differ between versions even with equal output;
    # retain key/AST/raw digest/byte counts rather than assuming equal native data.
    return dict(semantic_sha256=primes[0]["semantic_sha256"],cache_same_normalized_ast={k:primes[0]["cache"][k]["ast_sha256"]==primes[2]["cache"][k]["ast_sha256"] for k in primes[0]["cache"]},cache_bytes=[sum(x["bytes"] for x in p["cache"].values()) for p in primes])

def validate_run(record,prime,*,version,names,permissive,state,cache_dir,source_root,manifest):
    assert state in ("cold","warm","offline") and version==prime["version"] and list(names)==prime["semantic"]["names"] and permissive==prime["permissive"]
    files=_files(manifest);sources=prime["semantic"]["sources"]
    entries=_cache(cache_dir,prime["subdir"],prime["schema"],permissive,sources)
    assert entries==prime["cache"],"native cache bytes altered vs own prime"
    output=[]
    for it in _record(record,version):
        rows=it["rows"]
        if state!="offline":
            for r in rows:assert _source(r["source_path"],source_root,files)==sources[r["name"]]
        canonical=_semantic_rows(rows,sources,names,state,entries)
        assets=bundle(Path(it["output"]),version,rows,permissive)
        import_graph={n:json.loads((Path(it["output"])/(n+".json")).read_text())["imports"] for n in sources}
        semantic=dict(names=list(names),mode="permissive" if permissive else "strict",sources=sources,rows=canonical,assets=assets,imports=import_graph,closure=_closure(import_graph,sources,entries))
        assert semantic==prime["semantic"]
        output.append(digest(semantic))
    assert output==[prime["semantic_sha256"]]
    return output
