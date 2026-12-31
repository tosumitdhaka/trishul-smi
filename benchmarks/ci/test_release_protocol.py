"""Release-integration contracts; no benchmark or host calibration runs in these tests."""

import unittest
from pathlib import Path
from unittest.mock import patch

import auto_policy as policy
import bench_core as core
import compose
import stage
import test_bench_core as base
from bench_refs import CanonicalGit, ResolutionError

HERE = Path(__file__).resolve().parent


class TestReleaseProtocol(unittest.TestCase):
    def test_real_sentinel_gets_verified_even_in_smoke(self):
        self.assertIn("real16-cold-strict", compose.check_cases("smoke"))
        self.assertEqual(compose.check_cases("smoke").count("real16-cold-strict"), 1)

    def test_smoke_and_full_stage_same_locked_corpus(self):
        with patch.object(stage, "fetch_corpus") as fetch:
            for profile in ("smoke", "full"):
                stage.stage_profile_corpus(Path("/unused"), profile)
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual(fetch.call_args.args, (Path("/unused/mibs"),))

    def test_control_matches_installed_artifact_and_exact_call_count(self):
        import protocol

        witness = dict(case=protocol.SENTINEL, units=16, semantic_sha256="3" * 64)
        m = dict(
            protocol=protocol.PROTOCOL,
            cohort="smoke",
            sentinel=protocol.SENTINEL,
            sentinel_reps=1,
            sentinel_witness=witness,
            panels=protocol.panels(),
        )
        self.assertEqual(len(core.validate_cohort(m, "smoke")), 2)
        for override in (
            dict(sentinel_reps=512),
            dict(sentinel_reps=True),
            dict(sentinel_witness={**witness, "units": 1}),
            dict(sentinel="tiny-offline-permissive"),
            dict(cohort="full"),
        ):
            with self.subTest(override=override), self.assertRaises(core.BenchmarkInputError):
                core.validate_cohort({**m, **override}, "smoke")
        for m2 in (m["panels"][:-1], list(reversed(m["panels"]))):
            with self.assertRaises(core.BenchmarkInputError):
                core.validate_cohort({**m, "panels": m2}, "smoke")


class TestPolicy(unittest.TestCase):
    def setUp(self):
        base.TestRefs.setUp(self)
        self.run_git("remote", "set-url", "origin", "https://github.com/" + policy.REPO + ".git")
        self.g = CanonicalGit(policy.REPO, self.root)
        (self.root / "trishul_smi").mkdir()
        (self.root / "trishul_smi/version.py").write_text("V=1")
        (self.root / "pyproject.toml").write_text("[project]")
        self.run_git("add", ".")
        self.run_git("commit", "-m", "runtime")
        self.first = self.run_git("rev-parse", "HEAD")
        (self.root / "README.md").write_text("release notes")
        self.run_git("add", ".")
        self.run_git("commit", "-m", "docs")
        self.second = self.run_git("rev-parse", "HEAD")
        self.payload = dict(
            repository=dict(full_name=policy.REPO, private=False, visibility="public"),
            before=self.first,
            after=self.second,
            ref="refs/heads/main",
            created=False,
            deleted=False,
            forced=False,
        )

    def test_main_merge_equivalent_runtime_is_explicit_skip(self):
        r = policy.event_policy(self.g, "push", self.payload, self.second)
        self.assertEqual((r["status"], r["reason"]), ("SKIP", "unchanged_push_runtime"))
        self.assertEqual(r["left"]["objects"], r["right"]["objects"])

    def test_checked_runtime_commit_and_pyproject_each_trigger(self):
        for path in ("pyproject.toml", "trishul_smi/version.py"):
            prior = self.run_git("rev-parse", "HEAD")
            (self.root / path).write_text("modified")
            self.run_git("add", path)
            self.run_git("commit", "-m", "change")
            after = self.run_git("rev-parse", "HEAD")
            r = policy.event_policy(
                self.g, "push", dict(self.payload, before=prior, after=after), after
            )
            self.assertEqual(r["status"], "PROCEED")

    def test_reject_unproven_events_and_missing_scope(self):
        for bad_event in (
            {"before": "0" * 40},
            {"before": "main"},
            {"after": self.first},
            {"forced": True},
            {"ref": "refs/heads/foreign"},
            {"repository": {"full_name": policy.REPO, "private": True}},
        ):
            with self.subTest(patch=bad_event), self.assertRaises(ResolutionError):
                policy.event_policy(self.g, "push", {**self.payload, **bad_event}, self.second)
        with self.assertRaises(ResolutionError):
            policy.fingerprint(self.g, self.shas[0])

    def test_identical_selected_runtime_skips_only_automatic(self):
        for e, want in (("schedule", "SKIP"), ("push", "SKIP"), ("workflow_dispatch", "PROCEED")):
            r = policy.compare(self.g, self.first, self.second, e, "selected_runtime")
            self.assertEqual(r["status"], want)
            if e == "workflow_dispatch":
                self.assertEqual(r["reason"], "manual_same_runtime_control")

    def test_no_receipt_fallback_and_no_privileged_pr_timing(self):
        wf = (HERE.parent.parent / ".github/workflows/benchmark.yml").read_text()
        self.assertIn('"stage":"no_launcher_receipt"', wf)
        self.assertIn("if-no-files-found: error", wf)
        self.assertIn("refs/heads/main", wf)
        self.assertNotIn("pull_request_target", wf)
        self.assertNotIn("continue-on-error", wf)
