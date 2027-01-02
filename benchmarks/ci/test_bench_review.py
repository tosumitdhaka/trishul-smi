"""Regression tests from independent methodology and containment reviews."""

import io
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import bench_core as c
import bench_host as h
import bench_refs as r
import test_bench_core as base


class TestSourceCorrections(unittest.TestCase):
    setUp = base.TestRefs.setUp
    call = base.TestRefs.call
    actual_api = base.TestRefs.actual_api

    def test_tag_on_retired_branch_does_not_block_unrelated_comparison(self):
        # Include a published release on history not reachable via any current branch.
        root = self.run_git("commit-tree", self.run_git("rev-parse", "HEAD^{tree}"), "-m", "other")
        self.run_git("tag", "-a", "v2.0.0", "-m", "retired", root)
        self.rows.append(base.release("v2.0.0", 77))
        self.assertEqual(self.call()["baseline"]["tag"], "v1.0.2")
        self.assertEqual(self.call(baseline=root)["baseline"]["tag"], "v2.0.0")

    def test_exact_release_metadata_for_multiple_versions_one_sha(self):
        self.run_git("tag", "-a", "v1.0.3", "-m", "repack", self.shas[2])
        self.rows.append(base.release("v1.0.3", 88))
        self.assertEqual(self.call(candidate="v1.0.2")["candidate"]["release_id"], 3)

    def test_resolution_error_file_without_traceback(self):
        out = self.root / "hold.json"
        args = [
            "--git-dir",
            str(self.root),
            "--repo",
            "example/repo",
            "--default-sha",
            self.shas[-1],
            "--out",
            str(out),
            "--candidate",
            "--bad-invalid",
        ]
        args[-2:] = ["--candidate=main~1"]
        with patch.object(r, "api", side_effect=AssertionError("no network for invalid input")):
            self.assertEqual(r.main(args), 3)
        artifact = json.loads(out.read_text())
        self.assertEqual(artifact["status"], "HOLD")

    def test_explicit_prerelease_upper_version_bound(self):
        self.run_git("tag", "-a", "v1.0.1-rc1", "-m", "explicit prerelease", self.shas[-1])
        self.assertEqual(self.call(candidate="v1.0.1-rc1")["baseline"]["tag"], "v1.0.0")

    def test_ambiguous_sha_release_aliases_require_tag(self):
        self.run_git("tag", "-a", "v1.0.3", "-m", "republished", self.shas[2])
        self.rows.append(base.release("v1.0.3", 88))
        with self.assertRaisesRegex(r.ResolutionError, "multiple published"):
            self.call(candidate=self.shas[2])
        self.assertEqual(self.call(candidate="v1.0.3")["candidate"]["release_id"], 88)

    def test_public_metadata_refuses_credentials(self):
        with patch.dict(
            os.environ,
            {
                "BENCH_REF_TOKEN": "testtoken",
                "GITHUB_EVENT_NAME": "pull_request",
                "GITHUB_REF": "refs/heads/main",
                "GITHUB_REPOSITORY": "example/repo",
            },
            clear=True,
        ):
            with self.assertRaisesRegex(r.ResolutionError, "credential not allowed"):
                r.api("example/repo", "releases?per_page=100&page=1")
        opener = Mock()
        stream = Mock()
        stream.read.return_value = b"[]"
        opener.open.return_value.__enter__ = Mock(return_value=stream)
        opener.open.return_value.__exit__ = Mock(return_value=False)
        with (
            patch.dict(
                os.environ,
                {
                    "GITHUB_EVENT_NAME": "workflow_dispatch",
                    "GITHUB_REF": "refs/heads/main",
                    "GITHUB_REPOSITORY": "example/repo",
                },
                clear=True,
            ),
            patch.object(r.urllib.request, "build_opener", return_value=opener),
        ):
            self.assertEqual(r.api("example/repo", "releases?per_page=100&page=1"), [])
        req = opener.open.call_args.args[0]
        self.assertEqual(
            req.full_url, "https://api.github.com/repos/example/repo/releases?per_page=100&page=1"
        )
        self.assertIsNone(req.get_header("Authorization"))

    def test_token_only_for_canonical_metadata_resolver(self):
        # Fake ephemeral credential. No network or live credentials in tests.
        workflow_ref = r.CANONICAL_REPO + "/.github/workflows/benchmark.yml@refs/heads/main"
        env = {
            "BENCH_REF_TOKEN": "test-read-only",
            "GITHUB_ACTIONS": "true",
            "GITHUB_EVENT_NAME": "workflow_dispatch",
            "GITHUB_REF": "refs/heads/main",
            "GITHUB_REPOSITORY": r.CANONICAL_REPO,
            "GITHUB_WORKFLOW_REF": workflow_ref,
        }
        first = "releases?per_page=100&page=1"
        self.run_git("remote", "set-url", "origin", f"https://github.com/{r.CANONICAL_REPO}.git")
        tagsha = self.run_git("rev-parse", "refs/tags/v1.0.2")
        records = {
            first: self.rows,
            "git/ref/tags/v1.0.2": {"object": {"type": "tag", "sha": tagsha}},
            "git/tags/" + tagsha: {"object": {"type": "commit", "sha": self.shas[2]}},
        }
        seen = []

        def open_metadata(request, *, timeout):
            self.assertEqual(request.get_header("Authorization"), "Bearer test-read-only")
            self.assertNotIn("Authorization", request.headers)  # not redirectable
            self.assertEqual(timeout, 15)
            prefix = "https://api.github.com/repos/" + r.CANONICAL_REPO + "/"
            self.assertTrue(request.full_url.startswith(prefix))
            key = request.full_url[len(prefix) :]
            seen.append(key)
            return io.BytesIO(json.dumps(records[key]).encode())

        args = [
            "--repo",
            r.CANONICAL_REPO,
            "--git-dir",
            str(self.root),
            "--default-sha",
            self.shas[-1],
            "--candidate",
            self.shas[-1],
            "--baseline",
            "v1.0.2",
        ]
        opener = Mock()
        opener.open.side_effect = open_metadata
        with (
            patch.dict(os.environ, env, clear=True),
            patch.object(r.urllib.request, "build_opener", return_value=opener) as transport,
            patch.object(r.subprocess, "run", wraps=r.subprocess.run) as child,
        ):
            out = self.root / "ok.json"
            self.assertEqual(r.main([*args, "--out", str(out)]), 0)
            self.assertEqual(json.loads(out.read_text())["baseline"]["sha"], self.shas[2])
            self.assertNotIn(env["BENCH_REF_TOKEN"], out.read_text())
            self.assertEqual(seen, list(records))
            for call in child.call_args_list:
                self.assertNotIn("BENCH_REF_TOKEN", call.kwargs["env"])
                self.assertNotIn(env["BENCH_REF_TOKEN"], repr(call))
            for call in transport.call_args_list:
                proxy, redirect = call.args
                self.assertEqual(proxy.proxies, {})
                with self.assertRaisesRegex(r.ResolutionError, "redirect refused"):
                    redirect.redirect_request(None, None, 302, "", {}, "https://example.invalid/")
            opener.open.reset_mock()
            for repo, path, changed in (
                ("other/repo", first, {}),
                (r.CANONICAL_REPO, first, {"GITHUB_EVENT_NAME": "pull_request"}),
                (r.CANONICAL_REPO, first, {"GITHUB_REF": "refs/heads/topic"}),
                (r.CANONICAL_REPO, first, {"GITHUB_WORKFLOW_REF": "other"}),
                (r.CANONICAL_REPO, "releases?per_page=100&page=21", {}),
                (r.CANONICAL_REPO, "git/ref/tags/../other", {}),
                (r.CANONICAL_REPO, "git/tags/xx", {}),
            ):
                with (
                    self.subTest(repo=repo, path=path, key=list(changed)),
                    patch.dict(os.environ, changed),
                ):
                    with self.assertRaisesRegex(r.ResolutionError, "credential not allowed"):
                        r.api(repo, path)
            for missing in (None, ""):
                with patch.dict(os.environ, env, clear=True):
                    if missing is None:
                        del os.environ["BENCH_REF_TOKEN"]
                    else:
                        os.environ["BENCH_REF_TOKEN"] = missing
                    with self.assertRaisesRegex(r.ResolutionError, "credential missing"):
                        r.api(r.CANONICAL_REPO, first)
            opener.open.assert_not_called()
            for code in (401, 403):
                opener.open.side_effect = r.urllib.error.HTTPError(
                    "https://api.github.com", code, env["BENCH_REF_TOKEN"], {}, None
                )
                out = self.root / f"hold{code}.json"
                self.assertEqual(r.main([*args, "--out", str(out)]), 3)
                self.assertEqual(
                    json.loads(out.read_text()),
                    {
                        "schema": 1,
                        "status": "HOLD",
                        "reason": f"canonical_release_metadata_http_{code}",
                    },
                )

    def test_token_is_step_scoped_away_from_workloads(self):
        workflow = (
            Path(__file__).resolve().parents[2] / ".github/workflows/benchmark.yml"
        ).read_text()
        pre, rest = workflow.split("      - name: Resolve canonical release metadata", 1)
        resolver, subsequent = rest.split("      - name: Require equivalent output", 1)
        self.assertNotIn("github.token", pre + subsequent)
        self.assertIn("BENCH_REF_TOKEN: ${{ github.token }}", resolver)
        self.assertIn("python3 -I benchmarks/ci/bench_refs.py", resolver)
        self.assertNotIn("run.sh", resolver)
        self.assertIn("run.sh preflight", pre)
        self.assertIn("run.sh compare", subsequent)
        self.assertIn("if: steps.preflight.outputs.cpus != ''", resolver)
        self.assertIn("if: steps.preflight.outputs.cpus != ''", subsequent)


class TestControllerCorrections(unittest.TestCase):
    def test_cgroup_requires_enforced_leaf_cpu_set_and_memory_limit(self):
        with self.assertRaises(c.BenchmarkHoldError):
            c.enforce_limits(
                {"visible_limits": [{"effective_cpus": "0-3", "memory_max": str(8 << 30)}]}, (0, 1)
            )
        with self.assertRaises(c.BenchmarkHoldError):
            c.enforce_limits(
                {
                    "visible_limits": [
                        {"effective_cpus": "0-1", "memory_max": "max"},
                        {"effective_cpus": "0-3", "memory_max": str(8 << 30)},
                    ]
                },
                (0, 1),
            )
        self.assertEqual(
            c.enforce_limits(
                {"visible_limits": [{"effective_cpus": "0,2", "memory_max": str(8 << 30)}]}, (0, 2)
            ),
            8 << 30,
        )

    def test_leftover_task_refused_without_signalling_any_pid(self):
        with tempfile.TemporaryDirectory() as td:
            leaf = Path(td)
            (leaf / "cgroup.procs").write_text(f"{os.getpid()}\n1\n")
            (leaf / "cgroup.stat").write_text("nr_descendants 0\n")
            with (
                patch("os.kill") as kill,
                patch.object(time, "sleep"),
                self.assertRaises(c.BenchmarkHoldError),
            ):
                c.quiet_leaf(leaf)
            kill.assert_not_called()
            (leaf / "cgroup.procs").write_text(str(os.getpid()) + "\n")
            c.quiet_leaf(leaf)

    def test_missing_leaf_counters_not_hidden_by_an_ancestor(self):
        host = object.__new__(h.Host)
        host.cpus = (0, 1)
        host.required_throttle = {0, 1}
        host.required_memory = {0}

        def snap(t):
            return {
                "t": t,
                "cores": {i: [0, 0, 0, t // 10000000, 0, 0, 0, 0] for i in host.cpus},
                "cg": [
                    {"cpu": {}, "pressure": {"some": 1, "full": 0}, "mem": {"oom": 0}},
                    {"cpu": {"throttled_usec": 0}, "pressure": None, "mem": None},
                ],
                "psi": None,
                "load1": 0.0,
            }

        reasons = host.delta(snap(1_000_000_000), snap(2_000_000_000))["reasons"]
        self.assertIn("required_throttle_counter_missing", reasons)
        self.assertIn("required_memory_counters_missing", reasons)

    def _case(self, td):
        d = Path(td)
        r = c.Report(d / "out")
        ctrl = object.__new__(c.Controller)
        ctrl.m = base.manifest()
        ctrl.profile = "smoke"
        ctrl.deadline = time.monotonic() + 10
        ctrl.report = r
        ctrl.expected = {"case0": ("a" * 64, 1)}
        ctrl.host = Mock()
        ctrl.host.cpus = (0, 1)
        ctrl.host.cgs = [d]
        ctrl.host.delta.return_value = {"reasons": []}
        return ctrl

    def test_baseline_nonzero_and_host_invalid_not_product_failure(self):
        for arm, rc, reasons, exc in [
            ("A0", 42, [], c.BenchmarkHoldError),
            ("B", 42, ["memory_pressure_or_counter_reset"], c.BenchmarkHoldError),
            ("B", 1, [], c.BenchmarkHoldError),
            ("B", 42, [], c.BenchmarkInputError),
        ]:
            with self.subTest(arm=arm, rc=rc, reasons=reasons), tempfile.TemporaryDirectory() as td:
                ctrl = self._case(td)
                ctrl.host.delta.return_value = {"reasons": reasons}
                with (
                    patch.object(c, "quiet_leaf", create=True),
                    patch.object(c, "run_child", return_value=(rc, 1, b"", 0.0, 0.0)),
                    self.assertRaises(exc),
                ):
                    ctrl.one(arm, "case0", 1, "correctness", -1)
                self.assertIn("child_exit", (Path(td) / "out/events.jsonl").read_text())

    def test_aborted_child_evidence_no_invented_metrics(self):
        with tempfile.TemporaryDirectory() as td:
            ctrl = self._case(td)
            with (
                patch.object(c, "quiet_leaf", create=True),
                patch.object(c, "run_child", side_effect=c.BenchmarkHoldError("timeout")),
                self.assertRaises(c.BenchmarkHoldError),
            ):
                ctrl.one("A0", "case0", 1, "sentinel", 5)
            ev = [json.loads(x) for x in (Path(td) / "out/events.jsonl").read_text().splitlines()]
            self.assertEqual([e["kind"] for e in ev], ["child_start", "child_abort"])
            self.assertEqual(ev[-1]["block"], 5)
            self.assertNotIn("native_wall_ns", ev[-1])

    def test_forged_native_cpu_over_observed_process_cpu(self):
        with tempfile.TemporaryDirectory() as td:
            ctrl = self._case(td)
            raw = json.dumps(
                dict(
                    reps=1,
                    units=1,
                    semantic_sha256="a" * 64,
                    native_cpu_ns=2**62,
                    native_wall_ns=1,
                    peak_rss_bytes=500,
                )
            ).encode()
            with (
                patch.object(c, "quiet_leaf", create=True),
                patch.object(c, "run_child", return_value=(0, 900, raw, 0.01, 0.01)),
                self.assertRaises(c.BenchmarkHoldError),
            ):
                ctrl.one("B", "case0", 1, "measure", 0)
