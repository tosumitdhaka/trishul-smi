"""Resolve only the preregistered published baseline, never a candidate."""
import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from bench_refs import CanonicalGit, api, stable_releases, verify_remote_tag

PLAN = json.loads((HERE / "psi_plan.json").read_bytes())
REPO = "tosumitdhaka/trishul-smi"


def resolve(git, get=api):
    b = PLAN["baseline"]
    tag = b["tag"]
    sha = git.commit(tag)
    if sha != b["sha"]:
        raise ValueError("baseline identity")
    entry = stable_releases(git.repo, get).get((0, 6, 2))
    if entry is None or entry[0] != tag or entry[1] != b["release_id"] or not entry[2]:
        raise ValueError("baseline publication")
    verify_remote_tag(git.repo, tag, sha, get)
    return {"schema": 1, "repo": REPO, "baseline": {
        "sha": sha, "tag": tag, "release_id": entry[1], "published_at": entry[2]
    }}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--repo", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    a = p.parse_args()
    code = 0
    try:
        r = resolve(CanonicalGit(REPO, a.repo))
    except Exception as exc:
        code, r = 3, {"schema": 1, "status": "HOLD", "reason": type(exc).__name__}
    with a.out.open("x") as f:
        json.dump(r, f, sort_keys=True)
        f.write("\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
