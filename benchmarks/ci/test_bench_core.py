"""Offline deterministic controller/ref tests. They do not benchmark a product."""

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bench_core as core
import bench_host as host
import bench_refs as refs
import cycle_method as method


def manifest():
    return {
        "schema": 1,
        "provenance": {
            "refs": {
                "repo": "example/test",
                "baseline": {"sha": "1" * 40, "tag": "v1.0.0"},
                "candidate": {"sha": "2" * 40, "tag": None},
            },
            "artifact_sha256": {"A": "a" * 64, "B": "b" * 64},
            "fixture_sha256": "c" * 64,
            "toolchain": {"python": "test fixture"},
        },
        "arms": {"A": {"argv": [sys.executable, "armA"]}, "B": {"argv": [sys.executable, "armB"]}},
        "sentinel": "case0",
        "panels": [
            dict(case=f"case{i}", kind="primary" if i < 8 else "descriptive", smoke=i == 0)
            for i in range(10)
        ],
    }


def release(s, i, **extra):
    return {
        "id": i,
        "tag_name": s,
        "draft": False,
        "prerelease": False,
        "published_at": "2026-01-01T00:00:00Z",
        **extra,
    }


class TestRefs(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)

        def git(*args):
            return subprocess.check_output(
                [
                    "/usr/bin/git",
                    "-C",
                    str(self.root),
                    "-c",
                    "user.name=Test",
                    "-c",
                    "user.email=test@example.invalid",
                    "-c",
                    "commit.gpgsign=false",
                    *args,
                ],
                text=True,
                stderr=subprocess.DEVNULL,
            ).strip()

        self.run_git = git
        git("init", "-b", "main")
        git("remote", "add", "origin", "https://github.com/example/repo.git")
        self.shas = []
        for i in range(4):
            git("commit", "--allow-empty", "-m", str(i))
            self.shas.append(git("rev-parse", "HEAD"))
            if i < 3:
                git("tag", "-a", f"v1.0.{i}", "-m", "annotated tag")
        git("update-ref", "refs/remotes/origin/main", self.shas[-1])
        self.git = refs.CanonicalGit("example/repo", self.root)
        self.rows = [
            release("v1.0.1", 2),
            release("v1.0.0", 1),
            release("v1.0.2", 3),
            release("v9.0.0", 4, prerelease=True),
            release("v8.0.0", 5, draft=True),
        ]
        self.tags = {f"v1.0.{i}": self.shas[i] for i in range(3)}

    def api(self, repo, path):
        self.assertEqual(repo, "example/repo")
        if path.startswith("releases?"):
            return self.rows
        if path.startswith("git/ref/tags/"):
            return {"object": {"sha": "a" * 40, "type": "tag"}}
        if path.startswith("git/tags/"):
            return {"object": {"sha": self.expected_tag, "type": "commit"}}
        raise AssertionError(path)

    def actual_api(self, repo, path):
        # Use the actual fixture's annotated tag objects and peeling process.
        self.assertEqual(repo, "example/repo")
        if path.startswith("releases?"):
            return self.rows
        if path.startswith("git/ref/tags/"):
            tag = path.split("/")[-1]
            return {"object": {"sha": self.run_git("rev-parse", "refs/tags/" + tag), "type": "tag"}}
        if path.startswith("git/tags/"):
            return {
                "object": {
                    "sha": self.run_git("rev-parse", path.split("/")[-1] + "^{commit}"),
                    "type": "commit",
                }
            }
        raise AssertionError(path)

    def call(self, candidate="auto", baseline="previous", default=None, get=None):
        return refs.resolve(
            self.git, candidate, baseline, default or self.shas[-1], get or self.actual_api
        )

    def test_unreleased_main_picks_highest_semver(self):
        self.assertEqual(self.call()["baseline"]["tag"], "v1.0.2")

    def test_release_candidate_by_sha_not_head_picks_predecessor(self):
        r = self.call(candidate=self.shas[1])
        self.assertEqual(r["baseline"]["sha"], self.shas[0])
        self.assertEqual(r["candidate"]["tag"], "v1.0.1")

    def test_explicit_tags_and_sha(self):
        self.assertEqual(
            self.call(candidate="v1.0.2", baseline=self.shas[0])["baseline"]["sha"], self.shas[0]
        )

    def test_same_commit_refused(self):
        with self.assertRaisesRegex(refs.ResolutionError, "same commit"):
            self.call(candidate="v1.0.2", baseline=self.shas[2])

    def test_no_predecessor(self):
        with self.assertRaisesRegex(refs.ResolutionError, "no preceding"):
            self.call(candidate="v1.0.0")

    def test_duplicate_version(self):
        self.rows.append(release("1.0.0", 6))
        with self.assertRaisesRegex(refs.ResolutionError, "ambiguous"):
            self.call()

    def test_unreachable_and_misleading_refs(self):
        self.run_git("update-ref", "refs/remotes/origin/main", self.shas[2])
        with self.assertRaisesRegex(refs.ResolutionError, "reachable"):
            self.call(candidate=self.shas[3])
        for candidate in ["--help", "main~1", "0123456", "https://example.com/evil", "../v1.0.0"]:
            with self.subTest(c=candidate), self.assertRaises(refs.ResolutionError):
                self.call(candidate=candidate)

    def test_remote_tag_changed(self):
        def fake(repo, path):
            if path.startswith("git/tags/"):
                return {"object": {"sha": "0" * 40, "type": "commit"}}
            return self.actual_api(repo, path)

        with self.assertRaisesRegex(refs.ResolutionError, "remote tag"):
            self.call(get=fake)

    def test_canonical_origin(self):
        self.run_git("remote", "set-url", "origin", "https://example.invalid/repo")
        with self.assertRaisesRegex(refs.ResolutionError, "canonical"):
            refs.CanonicalGit("example/repo", self.root)


class TestControls(unittest.TestCase):
    def test_full_protocol_and_permutations(self):
        m = core.validate(manifest())
        self.assertEqual(sum(p["blocks"] for p in m["panels"]), 108)
        self.assertEqual(len({tuple(host.order(i)) for i in range(6)}), 6)
        # The original nine-panel allocation also fits the frozen full budget.
        m["panels"].pop(1)
        m["panels"][0]["blocks"] = 24
        core.validate(m)

    def test_manifest_rejection(self):
        edits = [
            lambda m: m["panels"][0].update(blocks=3),
            lambda m: m["panels"][0].update(reps=513),
            lambda m: m["panels"][1].update(case="case0"),
            lambda m: m["panels"][1].update(case="bad|label"),
            lambda m: m["arms"]["A"].update(argv=["echo"]),
            lambda m: m["arms"]["B"].update(argv=m["arms"]["A"]["argv"]),
            lambda m: m.update(provenance={}),
        ]
        for edit in edits:
            m = manifest()
            edit(m)
            with self.assertRaises(core.BenchmarkInputError):
                core.validate(m)

    def test_intervals_semantics(self):
        for ratio, gate in ((1.02, "pass"), (1.08, "material_hold")):
            result = host.assess([(100.0, 100.0, 100.0 * ratio)] * 12)
            self.assertEqual(result["gate"], gate)
        self.assertEqual(host.assess([(100.0, 100.0, 90.0)] * 6)["gate"], "descriptive")
        self.assertEqual(host.assess([(100.0, 120.0, 90.0)] * 12)["gate"], "hold_noise")
        self.assertFalse(host.sentinel([(100.0, 130.0)] * 12))

    def test_metric_record_is_closed(self):
        safe = dict(
            semantic_sha256="a" * 64,
            reps=512,
            units=1024,
            native_cpu_ns=12,
            native_wall_ns=20,
            peak_rss_bytes=1024,
        )
        self.assertEqual(core.worker_receipt(safe, 512), safe)
        for bad in [
            dict(units=1),
            dict(reps=511),
            dict(native_cpu_ns=True),
            dict(semantic_sha256="no"),
            dict(native_wall_ns=0),
        ]:
            with self.assertRaises(core.BenchmarkInputError):
                core.worker_receipt({**safe, **bad}, 512)

    def test_pressure_thresholds(self):
        h = object.__new__(host.Host)
        h.cpus = (0, 1)

        def snap(t, psi=0, full=0, throttle=0, mem=0, steal=0):
            return {
                "t": t,
                "cores": {i: [0, 0, 0, t // 10000000, 0, 0, 0, steal] for i in h.cpus},
                "cg": [
                    {
                        "cpu": {"throttled_usec": throttle},
                        "pressure": {"some": psi, "full": full},
                        "mem": {"oom": mem, "oom_kill": 0, "max": 0, "high": 0},
                    }
                ],
                "psi": None,
                "load1": 0.0,
            }

        before = snap(1000000000)
        for overrides, why in [
            ({"psi": 100001}, "leaf_cpu_pressure_limit"),
            ({"full": 20001}, "leaf_cpu_pressure_limit"),
            ({"throttle": 10001}, "throttle_reset_or_above_1pct"),
            ({"mem": 1}, "memory_pressure_or_counter_reset"),
            ({"steal": 3}, "visible_steal_above_2pct"),
        ]:
            self.assertIn(why, h.delta(before, snap(2000000000, **overrides))["reasons"])
        self.assertFalse(h.delta(before, snap(2000000000, psi=100000, full=20000))["reasons"])

    def test_early_hold_persists_exact_artifacts_no_work(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            m = root / "m.json"
            doc = manifest()
            doc.update(protocol=method.PROTOCOL, cohort="full", panels=method.panels(),
                       sentinel=method.SENTINEL, sentinel_reps=1,
                       sentinel_witness={"case":method.SENTINEL, "units":16,"semantic_sha256":"a"*64})
            m.write_text(json.dumps(doc))
            with (
                patch.object(core, "Host", side_effect=RuntimeError("no cgroups")),
                patch.object(core, "run_child") as run,
            ):
                self.assertEqual(
                    core.main(
                        ["--manifest", str(m), "--profile", "full", "--out", str(root / "out")]
                    ),
                    3,
                )
                run.assert_not_called()
            out = root / "out"
            self.assertEqual(
                {p.name for p in out.iterdir()},
                {"rows.csv", "events.jsonl", "summary.md", "summary.json"},
            )
            summary = json.loads((out / "summary.json").read_text())
            self.assertEqual(summary["status"], "HOLD")
            self.assertEqual(summary["events"], 2)
            self.assertEqual(summary["panels"], {})
            self.assertIn("HOLD", (out / "summary.md").read_text())

    def test_control_flow_without_real_timing(self):
        for profile, expect_calls in [("incremental", 36), ("full", 324)]:
            with tempfile.TemporaryDirectory() as t:
                c = object.__new__(core.Controller)
                m = manifest()
                m["panels"][0]["reps"] = 8
                c.m = core.validate(m)
                c.m.update(
                    protocol=method.PROTOCOL, cohort=profile, panels=method.panels(),
                    sentinel=method.SENTINEL, sentinel_reps=1,
                    sentinel_witness={"case": method.SENTINEL, "units": 16, "semantic_sha256": "f"*64},
                )
                c.profile = profile
                c.report = core.Report(Path(t) / "out")
                c.host = type(
                    "Fake",
                    (),
                    {
                        "snap": lambda self: 0,
                        "delta": lambda self, a, b, idle=False: {
                            "reasons": [],
                            "elapsed_us": 900000,
                        },
                    },
                )()
                c.expected = {}
                c.deadline = time.monotonic() + 100
                calls = []

                def one(arm, case, reps, phase, block, calls=calls):
                    calls.append((arm, case, reps, phase, block))
                    if phase == "correctness":
                        c.expected[case] = ("f" * 64, 16 if case == method.SENTINEL else 1)
                    return {**{k: 300000000 for k in core.KPIS}, "units": 16 if case == method.SENTINEL else 1}

                c.one = one
                with (
                    patch.object(time, "sleep"),
                    patch.object(
                        core,
                        "assess",
                        wraps=lambda rows, threshold, primary: {
                            "gate": "pass" if primary else "descriptive",
                            "arm_medians": [1, 1, 1],
                            "C_over_sqrt_A0A1": [1, 1, 1],
                        },
                    ) as evaluate,
                ):
                    c.execute()
                    self.assertTrue(evaluate.called)
                self.assertEqual(sum(x[3] == "measure" for x in calls), expect_calls)
                qual = [x for x in calls if x[3] == "sentinel"]
                self.assertEqual(len(qual), 24)
                self.assertTrue(all(x[1:3] == (method.SENTINEL, 1) for x in qual))
                self.assertEqual([x[0] for x in qual], ["A0", "A1", "A1", "A0"] * 6)
                self.assertTrue(all(x[2] == 1 for x in calls))
                self.assertEqual(len([x for x in calls if x[1:4] == (method.SENTINEL, 1, "measure")]), 36)
                self.assertIn(("A0", method.SENTINEL, 1, "correctness", -1), calls)
                self.assertEqual(calls[0][3], "correctness")

    def test_functional_subprocess_and_owned_timeout(self):
        # Administrative functionality only: a fixed string, then a sleeping
        # dummy process. No SMI compiler, timing sample, or host calibration.
        before = {s: signal.signal(s, core.interrupt) for s in core.SIGNALS}
        try:
            with tempfile.TemporaryDirectory() as t:
                cpu = min(os.sched_getaffinity(0))
                rc, _, raw, _, _ = core.run_child(
                    [sys.executable, "-I", "-c", "print('ok')"],
                    {"PATH": "/usr/bin:/bin"},
                    t,
                    cpu,
                    time.monotonic() + 5,
                )
                self.assertEqual((rc, raw), (0, b"ok\n"))
                with self.assertRaisesRegex(core.BenchmarkHoldError, "timeout"):
                    core.run_child(
                        [sys.executable, "-I", "-c", "import time;time.sleep(3)"],
                        {},
                        t,
                        cpu,
                        time.monotonic() + 0.05,
                    )
        finally:
            for s, h in before.items():
                signal.signal(s, h)


if __name__ == "__main__":
    unittest.main()
