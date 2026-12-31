"""Benign unit/oracle tests only. Never execute diagnostic CPU loops or worker subprocesses."""
import json
import sys
import unittest
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import psi_diagnostic as d
import psi_refs
from psi_synthetic import expected, work


class DiagnosticPlan(unittest.TestCase):
    def test_checksum_oracle(self):
        for n in (0, 1, 7, 31, 257):
            for x in (0, 1, 12345, 1515870810):
                self.assertEqual(work(n, x), expected(n, x))
        self.assertEqual(expected(8000000, 1515870810), 1171846912)

    def test_order_and_manifest(self):
        rows = [d.order(b) for b in range(5)]
        self.assertEqual(len({(b, c) for b, row in enumerate(rows) for c in row}), 25)
        for i in range(5):
            self.assertEqual(Counter(row[i] for row in rows), Counter(d.P["cases"]))
        self.assertEqual(len({(a,b) for row in rows for a,b in zip(row,row[1:])}), 15)
        self.assertTrue(all(len(r["digest"]) == 64 for r in d.P["case_receipts"].values()))
        self.assertEqual(d.P["pressure_limits"], {"leaf_some": 0.10, "leaf_full": 0.02})

    @staticmethod
    def complete():
        return [
            dict(case=c, block=b, position=i,
                 status="expected_some_pressure" if c in ("same_core","tiny512") else "clean",
                 worker_wait_fraction=0.12, runnable_overlap_snapshots=2, live_tasks_max=2,
                 wait4_cpu_fraction=.99, observer_cpu_fraction=.03, owned_task_identities=1 if c == "solo" else 2,
                 both_slots_snapshots=2 if c == "spread" else 0)
            for b in range(5) for i, c in enumerate(d.order(b))
        ]

    def test_indeterminate_or_missing_overlap(self):
        rows = self.complete()
        self.assertTrue(d.decision(rows))
        suspect = [r for r in rows if r["case"] == "tiny512"]
        suspect[0]["worker_wait_fraction"] = 0.099
        self.assertTrue(d.decision(rows))
        suspect[1]["runnable_overlap_snapshots"] = 1
        self.assertFalse(d.decision(rows))

    def test_missing_or_control_hold(self):
        rows = self.complete()
        self.assertFalse(d.decision(rows[:-1]))
        next(r for r in rows if r["case"] == "spread")["status"] = "HOLD"
        self.assertFalse(d.decision(rows))

    def test_aggregate_cpu_and_spread_witnesses_are_required(self):
        rows = self.complete()
        suspect = [r for r in rows if r["case"] == "same_core"]
        suspect[0]["wait4_cpu_fraction"] = .94
        suspect[1]["wait4_cpu_fraction"] = .94
        self.assertFalse(d.decision(rows))
        rows = self.complete()
        next(r for r in rows if r["case"] == "spread")["both_slots_snapshots"] = 1
        self.assertFalse(d.decision(rows))
        rows = self.complete()
        rows[0]["observer_cpu_fraction"] = .11
        self.assertFalse(d.decision(rows))

    def test_observed_task_stats_lower_bound(self):
        e = d.TaskEvidence(0, "same_core")
        e.observe([[10, 100, 10, 100, "R", 0, 0, 5, 1, 1],
                   [11, 100, 11, 100, "R", 0, 0, 7, 2, 1]], 1)
        e.observe([[10, 100, 10, 100, "R", 0, 0, 9, 3, 2]], 0)
        v = e.summarize(20)
        self.assertEqual(v["worker_wait_ns"], 2)
        self.assertEqual(v["runnable_overlap_snapshots"], 1)
        self.assertEqual(v["miss_count"], 1)
        self.assertEqual(v["worker_wait_fraction"], .1)

    def test_spread_transition_excluded_from_wait_bound(self):
        e = d.TaskEvidence(0, "spread")
        e.observe([[10, 100, 10, 100, "R", 0, 0, 5, 1, 1]], 0)
        e.observe([[10, 100, 10, 100, "R", 2, 2, 9, 3, 2]], 0)
        self.assertEqual(e.summarize(20)["worker_wait_ns"], 0)
        self.assertEqual(e.summarize(20)["affinity_transition_tasks"], 1)

    def test_baseline_ref_receipt_no_candidate(self):
        class Git:
            repo = psi_refs.REPO
            def commit(self, tag):
                if tag != "v0.6.2":
                    raise AssertionError("unexpected reference")
                return d.B["sha"]
        def get(repo, tail):
            self.assertEqual(repo, psi_refs.REPO)
            if tail.startswith("releases?"):
                return [{"tag_name": "v0.6.2", "id": d.B["release_id"], "draft": False,
                         "prerelease": False, "published_at": "2026-12-21T14:03:34Z"}]
            if tail == "git/ref/tags/v0.6.2":
                return {"object": {"type": "commit", "sha": d.B["sha"]}}
            raise AssertionError(tail)
        r = psi_refs.resolve(Git(), get)
        self.assertNotIn("candidate", r)
        self.assertEqual(r["baseline"]["sha"], d.B["sha"])


if __name__ == "__main__":
    unittest.main()
