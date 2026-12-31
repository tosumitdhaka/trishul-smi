"""Bound automatic work to exact runtime trees. No package or target code executes."""

import argparse
import os
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench_refs import SHA, CanonicalGit, ResolutionError, api

REPO = "tosumitdhaka/trishul-smi"
SCOPE = {"pyproject.toml": ("100644", "blob"), "trishul_smi": ("040000", "tree")}


def fingerprint(git, sha):
    if not isinstance(sha, str) or not SHA.fullmatch(sha) or git.commit(sha) != sha:
        raise ResolutionError("runtime_commit_unverified")
    lines = git.git("ls-tree", sha, "--", *sorted(SCOPE)).splitlines()
    objects = {}
    for row in lines:
        meta, name = row.split("\t")
        mode, kind, oid = meta.split()
        if SCOPE.get(name) != (mode, kind) or name in objects or not SHA.fullmatch(oid):
            raise ResolutionError("runtime_scope_unverified")
        objects[name] = oid
    if objects.keys() != SCOPE.keys():
        raise ResolutionError("runtime_scope_missing")
    return {"commit": sha, "objects": objects}


def compare(git, first, second, event, kind):
    left, right = fingerprint(git, first), fingerprint(git, second)
    same = left["objects"] == right["objects"]
    manual = event == "workflow_dispatch"
    reason = (
        "manual_same_runtime_control"
        if same and manual
        else "unchanged_" + kind
        if same
        else "changed_" + kind
    )
    return dict(
        status="SKIP" if same and not manual else "PROCEED",
        reason=reason,
        event=event,
        scope=sorted(SCOPE),
        left=left,
        right=right,
    )


def event_policy(git, event, payload, sha):
    if (
        event not in ("push", "schedule", "workflow_dispatch")
        or not SHA.fullmatch(sha)
        or git.git("rev-parse", "--verify", "HEAD^{commit}") != sha
    ):
        raise ResolutionError("unexpected_harness_checkout")
    repo = payload.get("repository", {})
    if (
        repo.get("full_name") != REPO
        or repo.get("private") is not False
        or repo.get("visibility", "public") != "public"
    ):
        raise ResolutionError("not_canonical_public_event")
    if (event != "push" or payload.get("ref") != "refs/heads/bench/python-smi-v063-ci107-smoke-20270101-v1" or payload.get("after") != sha
            or payload.get("before") != "0" * 40 or payload.get("created") is not True
            or payload.get("deleted") is not False or payload.get("forced") is not False
            or os.environ.get("GITHUB_RUN_ATTEMPT") != "1"):
        raise ResolutionError("not_single_creation_event")
    if git.git("rev-list","--parents","-n1",sha).split() != [sha, "0b52e6f7f7c353f2f9a562f2b2f347f866e9a2d8"]:
        raise ResolutionError("unexpected_qualification_parent")
    delta=git.git("diff-tree","--no-commit-id","-r","--name-status","--no-renames","0b52e6f7f7c353f2f9a562f2b2f347f866e9a2d8",sha)
    if sorted(delta.splitlines()) != sorted(["A\t"+p for p in ('.github/workflows/ci107-qualified-once.yml', 'benchmarks/ci/ci107_once.sh', 'benchmarks/ci/auto_policy_once.py')]):
        raise ResolutionError("qualification_paths_not_additive")
    rid=os.environ.get("GITHUB_RUN_ID","")
    if not rid.isdigit() or len(rid)>32:
        raise ResolutionError("invalid_run_identity")
    results=api(REPO,"actions/runs?branch=bench%2Fpython-smi-v063-ci107-smoke-20270101-v1&event=push&per_page=100")
    rows=results.get("workflow_runs",[])
    if results.get("total_count") != 1 or len(rows)!=1:
        raise ResolutionError("qualification_not_unique")
    run=rows[0]
    if (str(run.get("id"))!=rid or run.get("head_sha")!=sha or run.get("head_branch")!="bench/python-smi-v063-ci107-smoke-20270101-v1"
            or run.get("run_attempt")!=1 or run.get("event")!="push"
            or run.get("path") != ".github/workflows/ci107-qualified-once.yml"
            or run.get("head_repository",{}).get("full_name")!=REPO):
        raise ResolutionError("unexpected_qualification_run")
    return dict(event=event,status="PROCEED",reason="one_use_qualification_branch_creation",
                harness=sha, candidate="0b52e6f7f7c353f2f9a562f2b2f347f866e9a2d8", baseline="ba19baf6814e4ab5d853ad161c8abfc10cf50baf", run_id=rid)


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--repo-dir", required=True, type=Path)
    p.add_argument("--event", choices=["push", "schedule", "workflow_dispatch"], required=True)
    p.add_argument("--sha", required=True)
    phase = p.add_mutually_exclusive_group(required=True)
    phase.add_argument("--event-file", type=Path)
    phase.add_argument("--refs", type=Path)
    p.add_argument("--out", required=True, type=Path)
    a = p.parse_args(argv)
    try:
        g = CanonicalGit(REPO, a.repo_dir)
        if a.event_file:
            # GitHub push events can be large. Refuse oversize input instead of truncating.
            with a.event_file.open("rb") as f:
                raw = f.read(26_214_401)
            if len(raw) > 26_214_400:
                raise ResolutionError("event_size_cap")
            result = event_policy(g, a.event, json.loads(raw), a.sha)
        else:
            refs = json.loads(a.refs.read_bytes())
            if (refs["repo"] != REPO or a.event!="push" or refs["candidate"]["sha"]!="0b52e6f7f7c353f2f9a562f2b2f347f866e9a2d8"
                    or refs["baseline"]["sha"]!="ba19baf6814e4ab5d853ad161c8abfc10cf50baf" or refs["baseline"].get("tag")!="v0.6.2"
                    or not refs["baseline"].get("release_id")):
                raise ResolutionError("unexpected_qualification_revisions")
            result = compare(
                g, refs["baseline"]["sha"], refs["candidate"]["sha"], a.event, "selected_runtime"
            )
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        subprocess.SubprocessError,
    ) as exc:
        result = dict(
            status="HOLD",
            reason=str(exc) if isinstance(exc, ResolutionError) else "unverified_policy_input",
        )
    a.out.write_text(json.dumps(result, sort_keys=True) + "\n")
    return {"PROCEED": 0, "SKIP": 10, "HOLD": 3}[result["status"]]


if __name__ == "__main__":
    sys.exit(main())
