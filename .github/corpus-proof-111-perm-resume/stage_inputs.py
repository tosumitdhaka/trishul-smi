"""Correctness-only trusted public input staging; never execute candidate source."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
from pathlib import Path

MAIN = "dd82e3d6104f3a37abb65ecd673b860fecdd628f"
BASE = "57cc5e76f3dcd12f60cd4ce2ee019d9c60cd87ab"
HEAD = "c67c6915dc58568ed625d1249ab3df8b8c4a370e"
TREES = {"A": "876cf1e7f971142ad8a8787649ba05911e88a314",
         "B": "78128cb156cdda7ee7f7c7e405eb0afb80a3c5db"}
RUNTIME = {"A": "ca6f053811862a23e19480f8d6e382802e275012",
           "B": "052db3d6e7f8229f99bd4eb409de27c380aef662"}
REPO = "tosumitdhaka/trishul-smi"

def require(ok, reason):
    if not ok:
        raise ValueError(reason)

def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args],
        stderr=subprocess.DEVNULL, timeout=45, text=True).strip()

def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()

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
    require(git(repo, "rev-parse", "refs/remotes/origin/plan/v064-permissive-parity") == BASE, "base")
    require(git(repo, "rev-parse", "refs/remotes/origin/feat/parity-unsigned32-hex-bound") == HEAD, "head")
    for arm, commit in (("A", BASE), ("B", HEAD)):
        require(git(repo, "rev-parse", commit + "^{tree}") == TREES[arm], "tree")
        require(git(repo, "rev-parse", commit + ":trishul_smi") == RUNTIME[arm], "runtime")
    subprocess.run(["git", "-C", str(repo), "merge-base", "--is-ancestor", MAIN, BASE],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=45)
    subprocess.run(["git", "-C", str(repo), "merge-base", "--is-ancestor", BASE, HEAD],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=45)
    trusted = repo / "benchmarks/ci"
    sys.path.insert(0, str(trusted))
    import stage  # trusted, pinned main file only
    dest.mkdir(mode=0o755)
    refs = {"repo": REPO, "baseline":{"sha":BASE,"tag":None},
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
