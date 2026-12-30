"""Configure the frozen panel schedule and validate both installed revisions before clocks."""

import argparse
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PANELS = [
    ("tiny-offline-permissive", "primary", 24, True),
    ("tiny-offline-strict", "primary", 12, False),
    ("tiny-warm-permissive", "primary", 12, True),
    ("real16-offline-permissive", "primary", 12, False),
    ("real16-cold-strict", "primary", 12, False),
    ("real16-cold-permissive", "primary", 12, False),
    ("real16-warm-permissive", "descriptive", 6, False),
    ("real16-offline-strict", "descriptive", 6, False),
    ("enum-format-strict", "primary", 12, False),
]


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def runtime_libdir():
    # setup-python and other relocatable builds can retain a stale build-time LIBDIR.
    lib = Path(sys.base_prefix).resolve() / sys.platlibdir
    require(lib.is_dir() and ":" not in str(lib), "installed runtime libdir missing")
    return str(lib)


def checkpoint(work, proofs):
    # Publish complete JSON atomically so cancellation cannot erase prior rows.
    pending = work / "correctness.json.part"
    pending.write_text(json.dumps(proofs, sort_keys=True) + "\n")
    pending.replace(work / "correctness.json")


def checked(argv, tmp, timeout):
    # Sealed memfd prevents unbounded stdout, and the direct child PID is held
    # until its owned process group is killed/reaped. Never print child data.
    sys.path.insert(0, str(HERE))
    from bench_core import BenchmarkHoldError, interrupt, run_child
    from bench_host import Host

    native_host = os.environ.get("TRISHUL_BENCH_SERVICE") == "1"
    host = Host() if native_host else None

    def clean():
        if host is not None:
            leaf = host.cgs[0]
            require(
                set((leaf / "cgroup.procs").read_text().split()) == {str(os.getpid())}
                and not any(p.is_dir() for p in leaf.iterdir()),
                "unowned service workers",
            )

    clean()
    old = signal.signal(signal.SIGALRM, interrupt)
    try:
        rc, _, raw, _, _ = run_child(
            list(map(str, argv)),
            dict(os.environ),
            tmp,
            min(os.sched_getaffinity(0)),
            time.monotonic() + timeout,
        )
    except BenchmarkHoldError as exc:
        raise ValueError("offline check did not finish") from exc
    finally:
        signal.signal(signal.SIGALRM, old)
    clean()
    require(rc == 0, "installed program returned nonzero")
    return raw


def cli_smoke(runtime, tmp, version, data):
    sys.path.insert(0, str(HERE))
    from python_worker import validate_bundle

    name = "BENCHSMALL000-MIB"
    for mode in ("strict", "permissive"):
        out = tmp / ("cli-" + mode)
        cmd = [
            runtime / "bin/tsmi",
            "compile",
            name,
            "-d",
            data / "fixtures/small",
            "-o",
            out,
            "--cache-dir",
            tmp / ("cache-" + mode),
            "--emit-manifest",
            "--emit-oid-index",
            "--reproducible",
        ]
        if mode == "permissive":
            cmd.append("--permissive")
        checked(cmd, tmp, 40)
        hashes, _ = validate_bundle(out, [name], version, mode == "permissive")
        yield mode, hashes


def compose(root, work, profile):
    data = root / "input"
    provenance = json.loads((data / "provenance.json").read_bytes())
    arms = {}
    builds = {}
    proofs = {}
    selected = [x[0] for x in PANELS if profile == "full" or x[3]]
    # Even smoke checks strict and permissive syntax, cold and cached compilation.
    cases = list(dict.fromkeys(["tiny-cold-strict", "tiny-offline-strict", *selected]))
    for arm in ("A", "B"):
        path = root / ("build-" + arm)
        b = json.loads((path / "build.json").read_bytes())
        require(
            b["source_sha"] == provenance["refs"]["baseline" if arm == "A" else "candidate"]["sha"]
            and re.fullmatch(r"[0-9a-f]{64}", b["wheel_sha256"])
            and re.fullmatch(r"[0-9a-f]{64}", b["sdist_sha256"])
            and b["common_dependency_lock"] == provenance["inputs_lock_sha256"],
            "invalid build receipt",
        )
        builds[arm] = b
        argv = [
            str(path / "runtime/bin/python"),
            "-I",
            "-B",
            str(HERE / "python_worker.py"),
            "--input",
            str(data),
            "--prime-root",
            str(path / "primes"),
        ]
        arms[arm] = {"argv": argv}
        proof = {}
        proofs[arm] = proof

        for case in cases:
            proof[case] = {"state": "incomplete"}
            checkpoint(work, proofs)
            with tempfile.TemporaryDirectory(dir=work) as tmp:
                raw = checked([*argv, "--case", case, "--reps", "1", "--check-only"], tmp, 120)
                require(0 < len(raw) < 512, "unsupported or invalid installed fixture: " + case)
                r = json.loads(raw)
                require(
                    r["case"] == case
                    and re.fullmatch(r"[0-9a-f]{64}", r["semantic_sha256"])
                    and r["units"] == (16 if case.startswith("real16-") else 1),
                    "invalid fixture witness",
                )
                proof[case] = r
                checkpoint(work, proofs)
        with tempfile.TemporaryDirectory(dir=work) as tmp:
            proof["installed_cli"] = dict(
                cli_smoke(path / "runtime", Path(tmp), b["version"], data)
            )
        proofs[arm] = proof
    # Keep the exact proof receipts even on a genuine changed-output HOLD.
    checkpoint(work, proofs)
    require(proofs["A"] == proofs["B"], "semantic differences: not equal work")
    provenance.update(
        {
            "artifact_sha256": {arm: b["wheel_sha256"] for arm, b in builds.items()},
            "fixture_sha256": provenance["inputs_lock_sha256"],
            "toolchain": {
                "python": sys.version,
                "python_binary_sha256": builds["A"]["python_sha256"],
                "common_wheel_lock": provenance["inputs_lock_sha256"],
            },
            "build": builds,
            "correctness_sha256": hashlib.sha256(
                (work / "correctness.json").read_bytes()
            ).hexdigest(),
            "correctness_cases": cases,
            "baseline_source_mode": "source-built wheel from pinned sdist; not published wheel",
        }
    )
    return {
        "schema": 1,
        "arms": arms,
        "provenance": provenance,
        "library_dirs": [runtime_libdir()],
        "sentinel": "tiny-offline-permissive",
        "panels": [{"case": c, "kind": k, "blocks": n, "smoke": s} for c, k, n, s in PANELS],
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--profile", choices=("smoke", "full"), required=True)
    a = p.parse_args()
    root = a.root.resolve()
    work = root / "measure"
    try:
        m = compose(root, work, a.profile)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        # Full source text/diagnostics and untrusted program stdout are not exported.
        print(
            "HOLD: package, fixture execution, or semantic parity is unverified.",
            file=sys.stderr,
        )
        raise SystemExit(3) from None
    with (work / "stage.json").open("x") as f:
        json.dump(m, f, sort_keys=True)


if __name__ == "__main__":
    main()
