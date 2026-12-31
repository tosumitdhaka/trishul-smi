"""Frozen input staging. Downloads are data only; source code is never imported here."""

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
LOCK = json.loads((HERE / "inputs.lock.json").read_text())


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args], timeout=45)


def relative(name):
    p = PurePosixPath(name)
    require(
        not p.is_absolute()
        and p.parts
        and ".." not in p.parts
        and "\\" not in name
        and "\0" not in name,
        "unsafe input path",
    )
    return p


def export_source(repo, sha, dest):
    """Read immutable Git blobs directly: no checkout, hooks, submodules or symlinks."""
    require(re.fullmatch(r"[0-9a-f]{40}", sha), "invalid commit")
    require(
        git(repo, "rev-parse", "--verify", sha + "^{commit}").decode().strip() == sha,
        "unverified commit",
    )
    rows = git(repo, "ls-tree", "-r", "-l", "-z", sha).split(b"\0")[:-1]
    require(0 < len(rows) <= 20000, "source file limit")
    total = 0
    dest.mkdir()
    for row in rows:
        meta, path = row.split(b"\t", 1)
        mode, kind, oid, size = meta.split()
        n = int(size)
        total += n
        require(
            mode in (b"100644", b"100755")
            and kind == b"blob"
            and 0 <= n <= 32 * 2**20
            and total <= 256 * 2**20,
            "unsupported source tree",
        )
        rel = relative(path.decode("utf-8"))
        require(".git" not in rel.parts, "reserved source path")
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        blob = git(repo, "cat-file", "blob", oid.decode())
        require(len(blob) == n, "source size mismatch")
        with target.open("xb") as stream:
            stream.write(blob)
        target.chmod(0o755 if mode == b"100755" else 0o644)
    return git(repo, "rev-parse", sha + "^{tree}").decode().strip()


def unpack_corpus(archive, dest):
    spec = LOCK["corpus"]
    require(
        archive.stat().st_size == spec["compressed_bytes"] and digest(archive) == spec["sha256"],
        "corpus archive hash mismatch",
    )
    dest.mkdir()
    total = count = 0
    with tarfile.open(archive, "r|gz") as tf:
        for member in tf:
            parts = relative(member.name).parts
            if parts[:2] != ("librenms-" + spec["commit"], "mibs") or len(parts) <= 2:
                continue
            p = dest.joinpath(*parts[2:])
            if member.isdir():
                p.mkdir(exist_ok=True, parents=True)
                continue
            total += member.size
            count += 1
            require(
                member.isreg()
                and 0 <= member.size <= 47947619
                and total <= spec["unpacked_mib_bytes"]
                and count <= spec["mib_files"],
                "corpus inventory mismatch",
            )
            p.parent.mkdir(exist_ok=True, parents=True)
            with tf.extractfile(member) as source, p.open("xb") as out:
                shutil.copyfileobj(source, out, 1 << 20)
            require(p.stat().st_size == member.size, "corpus truncation")
    require(
        total == spec["unpacked_mib_bytes"] and count == spec["mib_files"],
        "corpus coverage mismatch",
    )
    for item in spec["targets"]:
        p = dest / relative(item["path"])
        require(
            p.stat().st_size == item["bytes"] and digest(p) == item["sha256"],
            "target source hash mismatch",
        )


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("unexpected source redirect")


def fetch_corpus(dest):
    c = LOCK["corpus"]
    url = "https://codeload.github.com/librenms/librenms/tar.gz/" + c["commit"]
    archive = dest.parent / "librenms.tar.gz"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with opener.open(url, timeout=30) as src, archive.open("xb") as out:
        require(src.status == 200 and src.geturl() == url, "unexpected source response")
        left = c["compressed_bytes"]
        while part := src.read(min(1 << 20, left + 1)):
            left -= len(part)
            require(left >= 0, "corpus too large")
            out.write(part)
        require(left == 0, "corpus truncated")
    unpack_corpus(archive, dest)
    archive.unlink()


def check_wheels(folder):
    expected = {w["file"]: w for s in LOCK["wheelhouse"].values() for w in s}
    require(set(expected) == {p.name for p in folder.iterdir()}, "wheelhouse inventory mismatch")
    for name, row in expected.items():
        p = folder / name
        require(
            p.is_file()
            and not p.is_symlink()
            and p.stat().st_size == row["size"]
            and digest(p) == row["sha256"],
            "locked wheel mismatch",
        )


def compare_kind(policy, refs):
    require(
        policy.get("status") == "PROCEED"
        and policy["left"]["commit"] == refs["baseline"]["sha"]
        and policy["right"]["commit"] == refs["candidate"]["sha"],
        "invalid policy revisions",
    )
    same = policy["left"]["objects"] == policy["right"]["objects"]
    require(
        (not same and policy["reason"] == "changed_selected_runtime")
        or (
            same
            and policy["reason"] == "manual_same_runtime_control"
            and policy["event"] == "workflow_dispatch"
        ),
        "unexpected runtime comparison",
    )
    return "manual_same_runtime_control" if same else "distinct_runtime_inputs"


def stage_profile_corpus(dest, profile):
    require(profile in ("smoke", "full"), "unsupported corpus profile")
    fetch_corpus(dest / "mibs")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True, type=Path)
    ap.add_argument("--refs", required=True, type=Path)
    ap.add_argument("--selection-policy", required=True, type=Path)
    ap.add_argument("--dest", required=True, type=Path)
    ap.add_argument("--profile", choices=("smoke", "full"), required=True)
    a = ap.parse_args()
    require(sys.version_info[:3] == (3, 12, 16), "unsupported interpreter")
    repo, dest = a.repo.resolve(), a.dest.resolve()
    refs = json.loads(a.refs.read_text())
    comparison = compare_kind(json.loads(a.selection_policy.read_bytes()), refs)
    require(refs["repo"] == "tosumitdhaka/trishul-smi", "unsupported repository")
    dest.mkdir(mode=0o755)
    sys.path.insert(0, str(HERE))
    from fixtures import materialize

    materialize(dest / "fixtures", LOCK)
    (dest / "refs.json").write_text(json.dumps(refs, sort_keys=True) + "\n")
    trees = {
        arm: export_source(repo, refs[key]["sha"], dest / arm)
        for arm, key in (("A", "baseline"), ("B", "candidate"))
    }
    wheels = dest / "wheels"
    wheels.mkdir()
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "LD_LIBRARY_PATH") if k in os.environ}
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-m",
            "pip",
            "--isolated",
            "--disable-pip-version-check",
            "download",
            "--no-deps",
            "--only-binary=:all:",
            "--no-cache-dir",
            "--require-hashes",
            "--index-url",
            "https://pypi.org/simple",
            "--dest",
            str(wheels),
            "-r",
            str(HERE / "build.lock"),
            "-r",
            str(HERE / "runtime.lock"),
        ],
        env=env,
        cwd=dest,
        check=True,
        timeout=300,
        stdout=subprocess.DEVNULL,
    )
    check_wheels(wheels)
    stage_profile_corpus(dest, a.profile)
    (dest / "provenance.json").write_text(
        json.dumps(
            {
                "format": 1,
                "refs": refs,
                "comparison_kind": comparison,
                "trees": trees,
                "profile": LOCK["profile"],
                "inputs_lock_sha256": digest(HERE / "inputs.lock.json"),
                "runner_image": os.getenv("ImageVersion"),
                "runner_os": os.getenv("ImageOS"),
                "runner_environment": os.getenv("BENCH_RUNNER_ENVIRONMENT"),
                "runner_arch": os.getenv("RUNNER_ARCH"),
                "kernel": platform.release(),
                "ubuntu_release": platform.freedesktop_os_release().get("VERSION_ID"),
                "job": os.getenv("GITHUB_JOB"),
                "workflow_ref": os.getenv("GITHUB_WORKFLOW_REF"),
                "workflow_sha": os.getenv("GITHUB_WORKFLOW_SHA"),
                "run_id": os.getenv("GITHUB_RUN_ID"),
                "run_attempt": os.getenv("GITHUB_RUN_ATTEMPT"),
                "toolchain": sys.version,
                "harness_sha": os.getenv("HARNESS_SHA"),
            },
            sort_keys=True,
        )
        + "\n"
    )


if __name__ == "__main__":
    main()
