"""Bound automatic work to exact runtime trees. No package or target code executes."""

import argparse
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench_refs import SHA, CanonicalGit, ResolutionError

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
    if event == "push":
        before = payload.get("before")
        if (
            payload.get("ref") != "refs/heads/main"
            or payload.get("after") != sha
            or not isinstance(before, str)
            or not SHA.fullmatch(before)
            or before == "0" * 40
            or before == sha
            or any(payload.get(k) is not False for k in ("created", "deleted", "forced"))
            or not git.ancestor(before, sha)
        ):
            raise ResolutionError("invalid_main_push_transition")
        return compare(git, before, sha, event, "push_runtime")
    if event == "schedule":
        last = git.git("rev-list", "-n1", "--since=7.days.ago", sha, "--", *sorted(SCOPE))
        if not last:
            return dict(
                event=event,
                status="SKIP",
                reason="no_recent_runtime_change",
                right=fingerprint(git, sha),
                scope=sorted(SCOPE),
            )
        if not SHA.fullmatch(last):
            raise ResolutionError("recent_runtime_revision_unverified")
    return dict(
        event=event, status="PROCEED", reason="resolve_selected_refs", right=fingerprint(git, sha)
    )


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
            if refs["repo"] != REPO or (
                a.event != "workflow_dispatch" and refs["candidate"]["sha"] != a.sha
            ):
                raise ResolutionError("unexpected_selected_source")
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
