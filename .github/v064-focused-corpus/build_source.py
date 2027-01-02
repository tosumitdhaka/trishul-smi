"""Correctness-only offline wheel build/install; no benchmark primers or timing."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

def require(ok, message):
    if not ok:
        raise ValueError(message)

def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()

def run(argv,cwd,env,timeout=240):
    return subprocess.run(list(map(str,argv)),cwd=cwd,env=env,check=True,
             timeout=timeout,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--trusted-ci",type=Path,required=True)
    p.add_argument("--input",type=Path,required=True)
    p.add_argument("--work",type=Path,required=True)
    p.add_argument("--arm",choices=["A","B"],required=True)
    a=p.parse_args()
    require(sys.version_info[:3]==(3,12,16),"toolchain")
    trusted=a.trusted_ci.resolve(strict=True)
    sys.path.insert(0,str(trusted))
    from build_arm import validate_wheel
    lock=json.loads((trusted/"inputs.lock.json").read_bytes())
    input_dir=a.input.resolve(strict=True)
    w=a.work.resolve(strict=True)
    source=input_dir/a.arm
    case=json.loads(Path(__file__).with_name("case.json").read_bytes())
    zcase=case["baseline" if a.arm=="A" else "candidate"]
    refs=json.loads((input_dir/"refs.json").read_bytes())
    for k in ("tmp","home","dist"):
        (w/k).mkdir()
    env={"HOME":str(w/"home"),"TMPDIR":str(w/"tmp"),
         "PATH":str(Path(sys.executable).parent)+":/usr/bin:/bin",
         "LC_ALL":"C.UTF-8","LANG":"C.UTF-8","TZ":"UTC","PIP_NO_INDEX":"1",
         "PIP_FIND_LINKS":str(input_dir/"wheels"),"PIP_DISABLE_PIP_VERSION_CHECK":"1",
         "PYTHONDONTWRITEBYTECODE":"1","PYTHONHASHSEED":"42","SOURCE_DATE_EPOCH":"946684800"}
    if "LD_LIBRARY_PATH" in os.environ:
        env["LD_LIBRARY_PATH"]=os.environ["LD_LIBRARY_PATH"]
    def make_env(name, items):
        root=w/name
        run([sys.executable,"-I","-m","venv",root],w,env)
        py=root/"bin/python"
        wheels=[input_dir/"wheels"/row["file"] for row in items]
        for path,row in zip(wheels,items,strict=True):
            require(path.stat().st_size==row["size"] and sha(path)==row["sha256"],"wheel_lock")
        run([py,"-I","-m","pip","--isolated","install","--no-index","--no-deps",
             "--no-compile","--no-cache-dir",*wheels],w,env)
        return py
    builder=make_env("builder",lock["wheelhouse"]["build"])
    py=make_env("runtime",lock["wheelhouse"]["runtime"])
    shutil.copytree(source,w/"src")
    if a.arm=="A":
        for name in ("trishul_smi-0.6.3-py3-none-any.whl","trishul_smi-0.6.3.tar.gz"):
            shutil.copyfile(input_dir/"published"/name,w/"dist"/name)
    else:
        run([builder,"-I","-m","build","--no-isolation","--outdir",w/"dist",w/"src"],w,env)
    wheels=list((w/"dist").glob("*.whl")); sdists=list((w/"dist").glob("*.tar.gz"))
    require(len(wheels)==len(sdists)==1,"dist_inventory")
    wheel,sdist=wheels[0],sdists[0]
    require(sha(wheel)==zcase["wheel_sha256"] and sha(sdist)==zcase["sdist_sha256"],"exact_distribution")
    version,count=validate_wheel(source,wheel)
    require(version==zcase["version"] and count==zcase["runtime_files"],"package_identity")
    with zipfile.ZipFile(wheel) as z:
        names=set(z.namelist())
        expected_meta={f"trishul_smi-{version}.dist-info/"+n for n in
                       ("METADATA","WHEEL","entry_points.txt","licenses/LICENSE","RECORD")}
        require(len(names)==zcase["wheel_members"] and {n for n in names if not n.startswith("trishul_smi/")}==expected_meta,
                "metadata_inventory")
    run([py,"-I","-m","pip","--isolated","install","--no-index","--no-deps","--no-cache-dir",
         "--no-compile",wheel],w,env)
    run([py,"-I","-m","pip","check"],w,env)
    for name in ("trishul-smi","tsmi"):
        result=subprocess.run([w/f"runtime/bin/{name}","--version"],cwd=w,env=env,check=True,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=30)
        require(result.stdout.strip().split()[-1:]==[version.encode()],"cli_version")
    site=w/"runtime/lib/python3.12/site-packages"
    for f in (source/"trishul_smi").rglob("*"):
        if f.is_file():
            require((site/f.relative_to(source)).read_bytes()==f.read_bytes(),"installed_payload")
    meta={"schema":"tsmi-correctness-build-v1","source_sha":refs["baseline" if a.arm=="A" else "candidate"]["sha"],
          "wheel_sha256":sha(wheel),"sdist_sha256":sha(sdist),"version":version,"runtime_files":count,
          "wheel_members":len(names),"python_binary_sha256":sha(Path(sys.executable)),
          "lock_sha256":sha(trusted/"inputs.lock.json")}
    (w/"build.json").write_text(json.dumps(meta,sort_keys=True)+"\n",encoding="utf8")

if __name__=="__main__":
    try:
        main()
    except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError,zipfile.BadZipFile):
        print("HOLD: offline exact-source package qualification failed.",file=sys.stderr)
        raise SystemExit(3) from None
