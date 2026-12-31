"""Build one immutable source revision offline, then install and check its wheel."""

import argparse
import email
import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def run(argv, cwd, env, timeout=180):
    return subprocess.run(
        list(map(str, argv)),
        cwd=cwd,
        env=env,
        check=True,
        timeout=timeout,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def validate_wheel(source, wheel):
    """The entire installed package payload must correspond to the requested Git tree."""
    expected = {
        p.relative_to(source).as_posix(): p
        for p in (source / "trishul_smi").rglob("*")
        if p.is_file()
    }
    check(bool(expected), "missing package sources")
    with zipfile.ZipFile(wheel) as z:
        names = z.namelist()
        check(
            len(names) == len(set(names))
            and len(names) < 2000
            and sum(m.file_size for m in z.infolist()) < 128 << 20,
            "invalid wheel inventory",
        )
        check(not z.testzip(), "wheel failed CRC")
        for n in names:
            p = PurePosixPath(n)
            check(
                not p.is_absolute() and ".." not in p.parts and "\\" not in n and "\0" not in n,
                "unsafe wheel path",
            )
        metadata = [n for n in names if n.endswith(".dist-info/METADATA")]
        check(len(metadata) == 1, "bad wheel metadata")
        dist = metadata[0].split("/")[0] + "/"
        check(
            all(n.startswith("trishul_smi/") or n.startswith(dist) for n in names),
            "unexpected wheel installation path",
        )
        payload = {n for n in names if n.startswith("trishul_smi/") and not n.endswith("/")}
        check(
            set(expected) == payload
            and all(z.read(n) == p.read_bytes() for n, p in expected.items()),
            "wheel/source drift",
        )
        msg = email.message_from_bytes(z.read(metadata[0]))
        check(
            msg["Name"].lower().replace("_", "-") == "trishul-smi" and bool(msg["Version"]),
            "wheel identity mismatch",
        )
        return msg["Version"], len(expected)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--input", required=True, type=Path)
    p.add_argument("--arm", choices=["A", "B"], required=True)
    p.add_argument("--profile", choices=["smoke", "full"], default="smoke")
    p.add_argument("--out", required=True, type=Path)
    args = p.parse_args()
    data, work = args.input.resolve(), args.out.resolve()
    lock = json.loads((HERE / "inputs.lock.json").read_text())
    source = data / args.arm
    check(sys.version_info[:3] == (3, 12, 16), "unsupported build toolchain")
    if os.environ.get("TRISHUL_BENCH_SERVICE") == "1":
        sys.path.insert(0, str(HERE))
        from bench_core import host_profile
        from bench_host import Host

        host_profile(Host())  # Require the isolated hard profile before executing build hooks.
    # HOME/TMPDIR, checkout and build environments are private to this arm, never shared.
    for k in ("tmp", "home"):
        (work / k).mkdir()
    env = {
        "HOME": str(work / "home"),
        "TMPDIR": str(work / "tmp"),
        "PATH": str(Path(sys.executable).parent) + ":/usr/bin:/bin",
        "LC_ALL": "C.UTF-8",
        "TZ": "UTC",
        "PIP_NO_INDEX": "1",
        "PIP_FIND_LINKS": str(data / "wheels"),
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "SOURCE_DATE_EPOCH": "946684800",
    }
    if "LD_LIBRARY_PATH" in os.environ:
        env["LD_LIBRARY_PATH"] = os.environ["LD_LIBRARY_PATH"]

    def env_arm(name, items):
        root = work / name
        run([sys.executable, "-I", "-m", "venv", root], work, env)
        py = root / "bin/python"
        wheels = [data / "wheels" / row["file"] for row in items]
        for row, whl in zip(items, wheels, strict=True):
            check(
                whl.stat().st_size == row["size"] and sha(whl) == row["sha256"],
                "wheel lock changed",
            )
        run(
            [
                py,
                "-I",
                "-m",
                "pip",
                "--isolated",
                "install",
                "--no-index",
                "--no-deps",
                "--no-compile",
                "--no-cache-dir",
                *wheels,
            ],
            work,
            env,
        )
        return py

    builder = env_arm("builder", lock["wheelhouse"]["build"])
    py = env_arm("runtime", lock["wheelhouse"]["runtime"])
    shutil.copytree(source, work / "src")
    # By default build makes a source distribution and makes the wheel FROM it.
    run(
        [builder, "-I", "-m", "build", "--no-isolation", "--outdir", work / "dist", work / "src"],
        work,
        env,
    )
    wheels = list((work / "dist").glob("*.whl"))
    sdists = list((work / "dist").glob("*.tar.gz"))
    check(len(wheels) == len(sdists) == 1, "missing exact build artifacts")
    whl = wheels[0]
    version, inventory = validate_wheel(source, whl)
    refs = json.loads((data / "refs.json").read_text())
    tag = refs["baseline" if args.arm == "A" else "candidate"].get("tag")
    if tag is not None:
        check(tag.removeprefix("v") == version, "version/tag mismatch")
    run(
        [
            py,
            "-I",
            "-m",
            "pip",
            "--isolated",
            "install",
            "--no-index",
            "--no-deps",
            "--no-cache-dir",
            "--no-compile",
            whl,
        ],
        work,
        env,
    )
    run([py, "-I", "-m", "pip", "check"], work, env)
    cmd = (
        "import trishul_smi,sys,importlib.metadata as im;from pathlib import Path;"
        "assert Path(trishul_smi.__file__).resolve().is_relative_to(Path(sys.prefix).resolve());"
        "assert im.version('trishul-smi')==sys.argv[1]"
    )
    run([py, "-I", "-c", cmd, version], work, env)
    run([work / "runtime/bin/tsmi", "version"], work, env)
    # Each arm and mode owns its prime. Never prime in a temporal worker.
    for g in ("tiny", "real16") if args.profile == "full" else ("tiny",):
        for mode in ("strict", "permissive"):
            prime = work / "primes" / (g + "-" + mode)
            prime.mkdir(parents=True)
            run(
                [
                    py,
                    "-I",
                    "-B",
                    HERE / "python_worker.py",
                    "--input",
                    data,
                    "--case",
                    g + "-cold-" + mode,
                    "--reps",
                    "1",
                    "--prime-only",
                    "--check-only",
                ],
                prime,
                env,
                120,
            )
    # Verify installed runtime bytes, not just the wheel inventory.
    site = work / "runtime/lib/python3.12/site-packages"
    for file in (source / "trishul_smi").rglob("*"):
        if file.is_file():
            check(
                (site / file.relative_to(source)).read_bytes() == file.read_bytes(),
                "installed runtime mismatch",
            )
    (work / "build.json").write_text(
        json.dumps(
            {
                "version": version,
                "wheel_sha256": sha(whl),
                "sdist_sha256": sha(sdists[0]),
                "runtime_files": inventory,
                "python_sha256": sha(Path(sys.executable)),
                "common_dependency_lock": sha(HERE / "inputs.lock.json"),
                "source_sha": refs["baseline" if args.arm == "A" else "candidate"]["sha"],
            },
            sort_keys=True,
        )
        + "\n"
    )


if __name__ == "__main__":
    main()
