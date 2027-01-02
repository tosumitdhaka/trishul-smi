"""Correctness-only trusted public input staging; never execute candidate source."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
import platform
import re
import urllib.request
import subprocess
import sys
from pathlib import Path

MAIN = "c239a2297ddc31a48dab459fcb9a1a20c2cb8733"
BASE = "dd82e3d6104f3a37abb65ecd673b860fecdd628f"
REPO = "tosumitdhaka/trishul-smi"
PROTOCOL = "TSMI-V064-FORMATTER-CORPUS-V1"
PUBLISHED = {
    "trishul_smi-0.6.3-py3-none-any.whl":(162912,"9b29a03dcbafd3c2ba6e968a83bd6620abffaefff256b611eb75b33b56f8a8c4"),
    "trishul_smi-0.6.3.tar.gz":(4434317,"09ae96bd54451c1c60a8cd8c6d47661f56f978e193d0f1aa02fca9c1dbe772dd"),
}
def require(ok, reason):
    if not ok:
        raise ValueError(reason)

def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args],
        stderr=subprocess.DEVNULL, timeout=45, text=True).strip()

def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()

def load_case():
    x=json.loads(Path(__file__).with_name("case.json").read_bytes())
    require(set(x)=={"protocol","baseline","candidate"} and x["protocol"]==PROTOCOL,"case")
    for name,version in (("baseline","0.6.3"),("candidate","0.6.4")):
        v=x[name]
        require(set(v)=={"commit","tree","runtime_tree","version","wheel_sha256","sdist_sha256","runtime_files","wheel_members"} and v["version"]==version,"case_shape")
        for k,n in (("commit",40),("tree",40),("runtime_tree",40),("wheel_sha256",64),("sdist_sha256",64)):
            require(isinstance(v[k],str) and re.fullmatch("[0-9a-f]{"+str(n)+"}",v[k]) and len(set(v[k]))>1,"case_hash")
        require(type(v["runtime_files"]) is int and 1<=v["runtime_files"]<1995 and type(v["wheel_members"]) is int and v["wheel_members"]==v["runtime_files"]+5,"case_inventory")
    a=x["baseline"]
    require((a["commit"],a["tree"],a["runtime_tree"],a["version"],a["wheel_sha256"],a["sdist_sha256"],a["runtime_files"],a["wheel_members"]) == (BASE,"2eca527505d73096fd2dc51d703baf0b6340617c","ca6f053811862a23e19480f8d6e382802e275012","0.6.3",tuple(PUBLISHED.values())[0][1],tuple(PUBLISHED.values())[1][1],45,50),"release_case")
    return x

def fetch_published(dest, stage):
    # Both immutable public file URLs, sizes and SHA256s independently read from
    # PyPI's release record. No runtime resolver, source build hook or redirect.
    paths={
        "trishul_smi-0.6.3-py3-none-any.whl":"c5/a0/558ff8737784dab6a97513add2a120219ca488a6d924050bc08a7fa90dcd",
        "trishul_smi-0.6.3.tar.gz":"40/cb/1014100054e5dee7978e22b12e31a42b06015f3e5eceb546794724f2a75f",
    }
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),stage.NoRedirect())
    dest.mkdir()
    for name,(size,h) in PUBLISHED.items():
        require(re.fullmatch(r"[0-9a-f]{2}/[0-9a-f]{2}/[0-9a-f]{60}",paths[name]),"package_path")
        url="https://files.pythonhosted.org/packages/"+paths[name]+"/"+name
        path=dest/name
        with opener.open(url,timeout=30) as r,path.open("xb") as f:
            require(r.status==200 and r.geturl()==url,"pypi_file_response")
            left=size
            while chunk:=r.read(min(left+1,1<<20)):
                left-=len(chunk)
                require(left>=0,"pypi_file_size")
                f.write(chunk)
            require(left==0,"pypi_file_truncated")
        require(digest(path)==h,"published_bytes")

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--repo", type=Path, required=True)
    p.add_argument("--dest", type=Path, required=True)
    a = p.parse_args()
    require(sys.version_info[:3] == (3,12,16), "toolchain")
    repo, dest = a.repo.resolve(strict=True), a.dest
    require(not dest.exists() and dest.parent.is_dir(), "destination")
    require(git(repo, "remote", "get-url", "origin") in
            {f"https://github.com/{REPO}", f"https://github.com/{REPO}.git"}, "origin")
    require(git(repo, "rev-parse", "refs/remotes/origin/main") == MAIN, "main")
    case=load_case()
    HEAD=case["candidate"]["commit"]
    TREES={arm:case[key]["tree"] for arm,key in (("A","baseline"),("B","candidate"))}
    RUNTIME={arm:case[key]["runtime_tree"] for arm,key in (("A","baseline"),("B","candidate"))}
    # Bind the candidate to the explicitly named, canonical repository branch before export.
    require(git(repo,"rev-parse","refs/remotes/origin/release/v0.6.4-focused-correctness")==HEAD,"source_ref")
    require(git(repo,"rev-parse","refs/tags/v0.6.3^{commit}")==BASE,"baseline_release_tag")
    for arm, commit in (("A",BASE),("B",HEAD)):
        require(git(repo,"rev-parse",commit+"^{tree}")==TREES[arm],"tree")
        require(git(repo,"rev-parse",commit+":trishul_smi")==RUNTIME[arm],"runtime")
    for older,newer in ((BASE,MAIN),(MAIN,HEAD)):
        subprocess.run(["git","-C",str(repo),"merge-base","--is-ancestor",older,newer],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=45)
    trusted = repo / "benchmarks/ci"
    sys.path.insert(0, str(trusted))
    import stage  # trusted, pinned main file only
    dest.mkdir(mode=0o755)
    refs = {"repo": REPO, "baseline":{"sha":BASE,"tag":"v0.6.3"},
            "candidate":{"sha":HEAD,"tag":None}}
    for arm, commit in (("A",BASE), ("B",HEAD)):
        require(stage.export_source(repo, commit, dest / arm) == TREES[arm], "export_tree")
    wheels = dest / "wheels"
    wheels.mkdir()
    env = {"PATH":os.environ["PATH"], "HOME":os.environ["HOME"],
           "LC_ALL":"C.UTF-8","LANG":"C.UTF-8","TZ":"UTC"}
    if "LD_LIBRARY_PATH" in os.environ:
        env["LD_LIBRARY_PATH"] = os.environ["LD_LIBRARY_PATH"]
    subprocess.run([sys.executable,"-I","-m","pip","--isolated",
        "--disable-pip-version-check","download","--no-deps","--only-binary=:all:",
        "--no-cache-dir","--require-hashes","--index-url","https://pypi.org/simple",
        "--dest",str(wheels),"-r",str(trusted/"build.lock"),"-r",str(trusted/"runtime.lock")],
        cwd=dest,env=env,check=True,timeout=300,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    stage.check_wheels(wheels)
    fetch_published(dest/"published",stage)
    stage.fetch_corpus(dest/"mibs")
    (dest/"refs.json").write_text(json.dumps(refs,sort_keys=True)+"\n",encoding="utf8")
    (dest/"provenance.json").write_text(json.dumps({
        "schema":"tsmi-correctness-stage-v1","refs":refs,"trees":TREES,"runtime":RUNTIME,
        "inputs_lock_sha256":digest(trusted/"inputs.lock.json"),
        "build_lock_sha256":digest(trusted/"build.lock"),
        "runtime_lock_sha256":digest(trusted/"runtime.lock"),
        "corpus":{key:stage.LOCK["corpus"][key] for key in
                ("commit","sha256","compressed_bytes","unpacked_mib_bytes","mib_files")},
        "toolchain":sys.version,"kernel":platform.release(),"runner_os":"ubuntu-24.04",
        "run_id":int(os.environ["CORPUS_RUN_ID"]),"run_attempt":int(os.environ["CORPUS_RUN_ATTEMPT"]),
        "workflow_sha":os.environ["CORPUS_WORKFLOW_SHA"],"runner_image":os.environ["CORPUS_IMAGE_VERSION"],
        "runner_environment":os.environ["CORPUS_RUNNER_ENVIRONMENT"],
        "resources":{"cpu_a":os.environ["CORPUS_CPU_A"],"cpu_b":os.environ["CORPUS_CPU_B"],
                     "host_mem_bytes":int(os.environ["CORPUS_HOST_MEM"]),"initial_disk_free_bytes":int(os.environ["CORPUS_HOST_FREE"]),
                     "service_memory_max":6442450944,"worker_address_space_max":4294967296,"tasks_max":128,"cpu_quota_percent_per_arm":200}},
        sort_keys=True)+"\n",encoding="utf8")

if __name__ == "__main__":
    try:
        main()
    except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError):
        # Do not emit source paths, vendor text, arbitrary exception strings or subprocess output.
        print("HOLD: public input staging failed.", file=sys.stderr)
        raise SystemExit(3) from None
