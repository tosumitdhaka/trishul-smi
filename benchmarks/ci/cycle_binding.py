"""One-use immutable bindings for the independently reviewed optimized candidate."""

import argparse
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from bench_refs import CanonicalGit, api

REPO = "tosumitdhaka/trishul-smi"
BRANCH = "bench/python-smi-v063-optcycle-20261231-v1"
RELEASE = "ba19baf6814e4ab5d853ad161c8abfc10cf50baf"
PRIOR = "affc0fe94a1da18a71e5eb3d3d71880b9bc8fb2b"
PRIOR_HEAD = "f459926bb08054d7cfc37d91737fc1fe536e3200"
# One frozen candidate; never follow a moving PR head or accept caller-provided revisions.
FINAL = "ca1ed3d32e319476fc075bf24fa150e4d2836532"
TREES = {
    RELEASE: "a933fe9ebef028cc07ad1447459cda3d3deded74",
    PRIOR: "43d8d45fc558712bd895747efd2792a66470ecf6",
    PRIOR_HEAD: "7615980f1821c7f54309c43e3103b15ca675dd40",
    FINAL: "d68189823397eb6e3a65edf99ace123d1141b846",
}
LOCK_SHA256 = "016245f8c84b4d32ed9f66446bc09de2c5985e83361e57078757a36fb9b5c167"
FINAL_WHEEL_SHA256 = "dd6fc48106bfb46697a72adfc4d3d5a1a39687aeaf688fcfbf6e9c9f1825ff02"
FINAL_SDIST_SHA256 = "abdd2d9714a515c18b8ad8f178fe4bade1591b0786a73c207e5c9175f3597e0d"


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def pair(profile, final):
    check(profile in ("full", "incremental"), "unknown profile")
    check(isinstance(final, str) and re.fullmatch("[0-9a-f]{40}", final), "unbound candidate")
    check(final == FINAL, "candidate is not the frozen optimization revision")
    return final, ("v0.6.2" if profile == "full" else PRIOR)


def verify(profile, final, refs, pr, git):
    pair(profile, final)
    check(git.repo == refs["repo"] == REPO, "wrong repository")
    check(pr["number"] == 106 and pr["state"] == "open" and not pr["merged"], "wrong PR")
    check(pr["base"]["ref"] == "main" and pr["head"]["ref"] == "release/v0.6.3", "wrong PR refs")
    check(all(pr[x]["repo"]["full_name"] == REPO and pr[x]["repo"]["private"] is False
              for x in ("head", "base")), "not same public canonical repository")
    check(pr["head"]["sha"] == refs["candidate"]["sha"] == final, "PR head changed")
    check(refs["candidate"].get("tag") is None, "candidate is not an unreleased head")
    check(git.git("rev-parse", "--verify", "refs/remotes/origin/release/v0.6.3^{commit}") == final,
          "checkout release branch differs")
    for revision, tree in TREES.items():
        check(git.git("rev-parse", "--verify", revision + "^{tree}") == tree, "wrong frozen source tree")
    check(git.ancestor(RELEASE, PRIOR) and git.ancestor(PRIOR, PRIOR_HEAD)
          and git.ancestor(PRIOR_HEAD, final), "unexpected ancestry")
    check(not git.git("diff", "--quiet", PRIOR, final, "--", "trishul_smi", status=True),
          "no changed runtime in candidate")
    b = refs["baseline"]
    if profile == "full":
        check(b["sha"] == RELEASE and b["tag"] == "v0.6.2" and b["release_id"] == 491305711
              and b["published_at"], "wrong published baseline")
    else:
        check(b["sha"] == PRIOR and b.get("tag") is None and "release_id" not in b,
              "wrong prior unreleased runtime baseline")


def verify_build_binding(profile, provenance, arm, receipt):
    pair(profile, FINAL)
    check(arm in ("A", "B"), "wrong arm")
    baseline = RELEASE if profile == "full" else PRIOR
    expected = {"A": baseline, "B": FINAL}
    refs = provenance["refs"]
    check(refs["repo"] == REPO
          and refs["baseline"]["sha"] == baseline and refs["candidate"]["sha"] == FINAL,
          "staged sources differ from frozen pair")
    check(provenance["trees"] == {a: TREES[sha] for a, sha in expected.items()},
          "exported tree binding")
    sha = expected[arm]
    check(provenance["inputs_lock_sha256"] == LOCK_SHA256
          and receipt["common_dependency_lock"] == LOCK_SHA256,
          "staged dependency or fixture lock mismatch")
    check(receipt["source_sha"] == sha and receipt["runtime_files"] == 45
          and receipt["version"] == ("0.6.2" if sha == RELEASE else "0.6.3"),
          "installed source/version/inventory mismatch")
    if arm == "B":
        check(receipt["wheel_sha256"] == FINAL_WHEEL_SHA256
              and receipt["sdist_sha256"] == FINAL_SDIST_SHA256,
              "candidate artifact differs from independently reproduced reviewed build")


def verify_one_run(runs, run_id, checkout_sha, run_attempt):
    # A second branch creation would be attempt 1 of a *new* run ID. Reject it too.
    check(isinstance(run_id, str) and run_id.isdigit() and run_attempt == "1", "invalid run")
    check(runs["total_count"] == 1 and len(runs["workflow_runs"]) == 1, "not unique branch run")
    one = runs["workflow_runs"][0]
    check(str(one["id"]) == run_id and one["run_attempt"] == 1 and one["event"] == "push"
          and one["head_branch"] == BRANCH and one["head_sha"] == checkout_sha
          and one["head_repository"]["full_name"] == REPO, "different branch history")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=("baseline", "candidate", "verify"))
    p.add_argument("profile", choices=("full", "incremental"))
    p.add_argument("--refs", type=Path)
    p.add_argument("--checkout", type=Path)
    a = p.parse_args()
    candidate, baseline = pair(a.profile, FINAL)
    if a.cmd == "verify":
        check(a.refs is not None and a.checkout is not None, "missing source receipt")
        suffix = "actions/workflows/benchmark.yml/runs?event=push&per_page=2&branch=" + quote(BRANCH, safe="")
        verify_one_run(api(REPO, suffix), os.environ.get("GITHUB_RUN_ID"),
                       os.environ.get("GITHUB_SHA"), os.environ.get("GITHUB_RUN_ATTEMPT"))
        verify(a.profile, FINAL, json.loads(a.refs.read_bytes()), api(REPO, "pulls/106"),
               CanonicalGit(REPO, a.checkout))
    else:
        print(baseline if a.cmd == "baseline" else candidate)


if __name__ == "__main__":
    main()
