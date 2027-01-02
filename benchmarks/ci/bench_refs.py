"""Resolve trusted benchmark revisions against the canonical public repository.

Requires a fresh, full clone of the canonical repository with tags and origin
branches. A SHA in an unrelated/fork checkout is not a trusted benchmark input.
All network operations occur during staging; the measured job is offline.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote

SHA = re.compile(r"[0-9a-f]{40}")
STABLE = re.compile(r"v?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
TAG = re.compile(
    r"v?(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}(?:-[0-9A-Za-z][0-9A-Za-z.-]{0,48})?"
)
REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9][A-Za-z0-9_.-]{0,99}")
MAX_PAGES = 20
CANONICAL_REPO = "tosumitdhaka/trishul-smi"


class ResolutionError(ValueError):
    """A revision or its provenance could not be established."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, hdrs, newurl):
        raise ResolutionError("canonical GitHub API redirect refused")


def api(repo, tail):
    # The caller supplies only validated repo names, generated page numbers,
    # SHA values, or URL-quoted tag names. Do not accept arbitrary URLs.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "trishul-bench-ref-v1"}
    request = urllib.request.Request(
        "https://api.github.com/repos/" + repo + "/" + tail,
        headers=headers,
    )
    token = os.environ.get("BENCH_REF_TOKEN")
    trusted_workflow = (
        repo == CANONICAL_REPO == os.environ.get("GITHUB_REPOSITORY")
        and os.environ.get("GITHUB_ACTIONS") == "true"
        and os.environ.get("GITHUB_REF") == "refs/heads/main"
        and os.environ.get("GITHUB_WORKFLOW_REF")
        == f"{CANONICAL_REPO}/.github/workflows/benchmark.yml@refs/heads/main"
        and os.environ.get("GITHUB_EVENT_NAME") in {"workflow_dispatch", "push", "schedule"}
    )
    if trusted_workflow and not token:
        raise ResolutionError("canonical release metadata credential missing")
    if token is not None:
        valid_tail = (
            tail in {f"releases?per_page=100&page={page}" for page in range(1, MAX_PAGES + 1)}
            or (
                tail.startswith("git/ref/tags/")
                and TAG.fullmatch(tail.removeprefix("git/ref/tags/"))
            )
            or (tail.startswith("git/tags/") and SHA.fullmatch(tail.removeprefix("git/tags/")))
        )
        if not (valid_tail and trusted_workflow and re.fullmatch(r"[!-~]{1,4096}", token)):
            raise ResolutionError("credential not allowed for this metadata request")
        request.add_unredirected_header("Authorization", "Bearer " + token)
    with opener.open(request, timeout=15) as stream:
        data = stream.read(4_000_001)
    if len(data) > 4_000_000:
        raise ResolutionError("GitHub metadata size cap")
    return json.loads(data)


class CanonicalGit:
    def __init__(self, repo, checkout):
        if not REPO.fullmatch(repo):
            raise ResolutionError("invalid repository identifier")
        self.repo = repo
        self.checkout = Path(checkout).resolve(strict=True)
        url = self.git("remote", "get-url", "origin")
        if url not in {f"https://github.com/{repo}", f"https://github.com/{repo}.git"}:
            raise ResolutionError("origin is not the specified canonical HTTPS repository")
        if self.git("rev-parse", "--is-shallow-repository") != "false":
            raise ResolutionError("full canonical history required")

    def git(self, *args, status=False):
        env = {
            "PATH": "/usr/bin:/bin",
            "LC_ALL": "C",
            "HOME": "/nonexistent",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_NO_REPLACE_OBJECTS": "1",
            "GIT_OPTIONAL_LOCKS": "0",
        }
        p = subprocess.run(
            ["/usr/bin/git", "-C", str(self.checkout), "-c", "core.hooksPath=/dev/null", *args],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=15,
            check=False,
        )
        if status and p.returncode in (0, 1):
            return p.returncode == 0
        if p.returncode:
            raise ResolutionError("git could not establish immutable revision")
        if len(p.stdout) > 2_000_000:
            raise ResolutionError("git metadata size cap")
        return p.stdout.decode("utf-8").strip()

    def commit(self, value):
        if SHA.fullmatch(value):
            ref = value
        elif TAG.fullmatch(value):
            ref = "refs/tags/" + value
        else:
            raise ResolutionError("only full lowercase commit SHA or version tag accepted")
        sha = self.git("rev-parse", "--verify", ref + "^{commit}")
        if not SHA.fullmatch(sha) or (SHA.fullmatch(value) and value != sha):
            raise ResolutionError("not an exact commit")
        return sha

    def on_origin_branch(self, sha):
        return bool(
            self.git(
                "for-each-ref", "--contains=" + sha, "--format=%(refname)", "refs/remotes/origin/"
            )
        )

    def version_tags(self, sha):
        return sorted(
            t for t in self.git("tag", "--points-at", sha).splitlines() if TAG.fullmatch(t)
        )

    def ancestor(self, old, new):
        return self.git("merge-base", "--is-ancestor", old, new, status=True)


def stable_releases(repo, get):
    found = {}
    for page in range(1, MAX_PAGES + 1):
        rows = get(repo, f"releases?per_page=100&page={page}")
        if not isinstance(rows, list) or len(rows) > 100:
            raise ResolutionError("unexpected GitHub release response")
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("tag_name"), str):
                raise ResolutionError("malformed release metadata")
            tag = row["tag_name"]
            m = STABLE.fullmatch(tag)
            if (
                row.get("draft") is not False
                or row.get("prerelease") is not False
                or not row.get("published_at")
                or not m
            ):
                continue
            version = tuple(int(s) for s in m.groups())
            if version in found:
                raise ResolutionError("ambiguous or duplicate published stable version")
            found[version] = (tag, row["id"], row["published_at"])
        if len(rows) < 100:
            return found
    raise ResolutionError("release pagination cap; no partial baseline selection")


def verify_remote_tag(repo, tag, expected, get):
    obj = get(repo, "git/ref/tags/" + quote(tag, safe=""))["object"]
    for _ in range(8):
        sha = obj.get("sha", "")
        if not SHA.fullmatch(sha):
            break
        if obj.get("type") == "commit" and sha == expected:
            return
        if obj.get("type") != "tag":
            break
        obj = get(repo, "git/tags/" + sha)["object"]
    raise ResolutionError("remote tag and staged commit differ")


def resolve(git, candidate, baseline, default_sha, get=api):
    if not REPO.fullmatch(git.repo) or not SHA.fullmatch(default_sha):
        raise ResolutionError("invalid canonical identity")
    given = default_sha if candidate == "auto" else candidate
    c = git.commit(given)
    releases = stable_releases(git.repo, get)
    by_sha, by_tag, entries = {}, {}, []
    for v, (tag, rid, published) in sorted(releases.items(), reverse=True):
        sha = git.commit(tag)
        entry = dict(sha=sha, tag=tag, release_id=rid, published_at=published)
        entries.append((v, entry))
        by_sha.setdefault(sha, []).append((v, entry))
        by_tag[tag] = (v, entry)

    def source(value, sha):
        # Exact selected published tag gets its own ID even when several
        # published versions share one commit. Explicit canonical tags need
        # not remain reachable from any surviving branch.
        if TAG.fullmatch(value):
            # For an RC or an unpublished version tag, only a lower stable
            # version can be its "previous" release, even on a backport.
            version = tuple(int(v) for v in value.removeprefix("v").split("-", 1)[0].split("."))
            return by_tag.get(value, (version, dict(sha=sha, tag=value)))
        if sha in by_sha:
            if len(by_sha[sha]) != 1:
                raise ResolutionError("multiple published versions share SHA; specify exact tag")
            return by_sha[sha][0]
        if git.on_origin_branch(sha):
            return None, dict(sha=sha, tag=None)
        tags = git.version_tags(sha)
        if tags:
            return None, dict(sha=sha, tag=tags[0])
        raise ResolutionError("revision is not reachable from a canonical branch or version tag")

    cv, candidate_entry = source(given, c)
    if baseline == "previous":
        candidates = [
            e
            for v, e in entries
            if e["sha"] != c and (cv is None or v < cv) and git.ancestor(e["sha"], c)
        ]
        if not candidates:
            raise ResolutionError("no preceding published stable release on candidate ancestry")
        b = candidates[0]
    else:
        _, b = source(baseline, git.commit(baseline))
    if c == b["sha"]:
        raise ResolutionError("candidate and baseline are the same commit")
    for entry in (candidate_entry, b):
        if entry.get("tag"):
            verify_remote_tag(git.repo, entry["tag"], entry["sha"], get)
    return dict(schema=1, repo=git.repo, candidate=candidate_entry, baseline=b)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    for key in ("git-dir", "repo", "default-sha", "out"):
        p.add_argument("--" + key, required=True)
    p.add_argument("--candidate", default="auto")
    p.add_argument("--baseline", default="previous")
    a = p.parse_args(argv)
    code = 0
    try:
        result = resolve(CanonicalGit(a.repo, a.git_dir), a.candidate, a.baseline, a.default_sha)
    except ResolutionError as exc:
        code = 3
        result = {"schema": 1, "status": "HOLD", "reason": str(exc)}
    except urllib.error.HTTPError as exc:
        code = 3
        result = {
            "schema": 1,
            "status": "HOLD",
            "reason": f"canonical_release_metadata_http_{exc.code}",
        }
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
        code = 3
        result = {"schema": 1, "status": "HOLD", "reason": "release_setup_" + type(exc).__name__}
    with open(a.out, "x", encoding="utf-8") as f:
        json.dump(result, f, sort_keys=True, allow_nan=False)
        f.write("\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
