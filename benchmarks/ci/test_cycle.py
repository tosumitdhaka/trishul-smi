"""Offline, mocked inputs; these tests neither invoke the product nor collect product timing."""
import copy
import json
import re
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import bench_core as c
import cycle_binding as b
import cycle_method as m
from test_bench_core import manifest


def staged(profile="full"):
    d = manifest()
    return dict(d, protocol=m.PROTOCOL, cohort=profile, sentinel=m.SENTINEL, sentinel_reps=1,
                sentinel_witness={"case":m.SENTINEL, "units":16, "semantic_sha256":"a"*64},
                panels=m.panels())


class BindingTests(unittest.TestCase):
    def setUp(self):
        self.final = b.FINAL
        self.git = Mock(repo=b.REPO)
        def fixture_git(*a, **kw):
            if a[0] == "diff":
                return False
            if a[-1].endswith("^{tree}"):
                return b.TREES[a[-1].removesuffix("^{tree}")]
            return self.final
        self.git.git.side_effect = fixture_git
        self.git.ancestor.return_value = True
        item = {"full_name":b.REPO, "private":False}
        self.pr = {"number":106, "state":"open", "merged":False,
                   "base":{"ref":"main", "repo":item},
                   "head":{"ref":"release/v0.6.3", "repo":item, "sha": self.final}}
        self.refs = {"repo":b.REPO, "candidate":{"sha":self.final, "tag":None},
                     "baseline":{"sha":b.RELEASE, "tag":"v0.6.2", "release_id":491305711,
                                 "published_at":"2026-12-14T00:00:00Z"}}

    def test_unbound_or_reused_sha_rejected(self):
        for s in ("UNBOUND_NO_LAUNCH", "HEAD", "0"*40, "a"*40, b.RELEASE, b.PRIOR, b.PRIOR_HEAD):
            with self.subTest(s=s), self.assertRaises(ValueError):
                b.pair("full", s)

    def test_released_and_unreleased_sources_are_distinct(self):
        self.assertEqual(b.pair("full",self.final), (self.final,"v0.6.2"))
        self.assertEqual(b.pair("incremental",self.final), (self.final,b.PRIOR))
        b.verify("full",self.final,self.refs,self.pr,self.git)
        with self.assertRaises(ValueError):
            b.verify("incremental",self.final,self.refs,self.pr,self.git)
        self.refs["baseline"] = {"sha":b.PRIOR,"tag":None}
        b.verify("incremental",self.final,self.refs,self.pr,self.git)
        self.refs["baseline"]["release_id"] = 1
        with self.assertRaises(ValueError):
            b.verify("incremental",self.final,self.refs,self.pr,self.git)

    def test_identity_requires_actual_current_same_repo_pr(self):
        for path, value in [(("head","sha"),"f"*40), (("head","repo","full_name"),"fork/repo"),
                            (("head","repo","private"),True), (("base","ref"),"other"),
                            (("number",),107), (("state",),"closed"), (("merged",),True)]:
            doc = copy.deepcopy(self.pr); row = doc
            for k in path[:-1]:
                row=row[k]
            row[path[-1]]=value
            with self.subTest(path=path), self.assertRaises(ValueError):
                b.verify("full",self.final,self.refs,doc,self.git)
        self.git.ancestor.return_value = False
        with self.assertRaises(ValueError):
            b.verify("full",self.final,self.refs,self.pr,self.git)

    def test_wrong_git_tree_rejected_even_if_sha_and_pr_identity_match(self):
        old = self.git.git.side_effect
        self.git.git.side_effect = lambda *a, **kw: ("0"*40 if a[-1] == b.FINAL+"^{tree}"
                                                      else old(*a, **kw))
        with self.assertRaisesRegex(ValueError,"wrong frozen source tree"):
            b.verify("full", self.final, self.refs, self.pr, self.git)

    def test_staged_exact_source_lock_inventory_and_versions(self):
        for profile, baseline, version in [("full",b.RELEASE,"0.6.2"),("incremental",b.PRIOR,"0.6.3")]:
            prov = {"refs":{"repo":b.REPO, "baseline":{"sha":baseline}, "candidate":{"sha":b.FINAL}},
                    "trees":{"A":b.TREES[baseline], "B":b.TREES[b.FINAL]},
                    "inputs_lock_sha256":b.LOCK_SHA256}
            for arm, source, v in [("A",baseline,version),("B",b.FINAL,"0.6.3")]:
                receipt = {"source_sha":source,"runtime_files":45,"version":v,
                           "common_dependency_lock":b.LOCK_SHA256,
                           "wheel_sha256":b.FINAL_WHEEL_SHA256 if arm=="B" else "a"*64,
                           "sdist_sha256":b.FINAL_SDIST_SHA256 if arm=="B" else "b"*64}
                b.verify_build_binding(profile,prov,arm,receipt)
                for k,v in [("source_sha","1"*40),("runtime_files",44),("version","0.6.4"),
                            ("common_dependency_lock","0"*64)]:
                    with self.subTest(profile=profile,arm=arm,field=k), self.assertRaises(ValueError):
                        b.verify_build_binding(profile,prov,arm,dict(receipt,**{k:v}))
                if arm == "B":
                    for k in ("wheel_sha256", "sdist_sha256"):
                        with self.assertRaisesRegex(ValueError,"candidate artifact differs"):
                            b.verify_build_binding(profile,prov,arm,dict(receipt,**{k:"0"*64}))
                p = copy.deepcopy(prov)
                p["trees"][arm] = "f"*40
                with self.assertRaisesRegex(ValueError,"exported tree binding"):
                    b.verify_build_binding(profile,p,arm,receipt)

    def test_recreated_one_shot_branch_rejected_even_on_attempt_one(self):
        row = {"id":101, "run_attempt":1, "event":"push", "head_branch":b.BRANCH,
               "head_sha":"e"*40, "head_repository":{"full_name":b.REPO}}
        b.verify_one_run({"total_count":1, "workflow_runs":[row]}, "101", "e"*40, "1")
        for count, rows, attempt in [(2,[row,dict(row,id=102)],"1"),(1,[row],"2"),
                                     (0,[],"1"),(1,[dict(row,head_sha="f"*40)],"1")]:
            with self.subTest(count=count,attempt=attempt), self.assertRaises(ValueError):
                b.verify_one_run({"total_count":count,"workflow_runs":rows},"101","e"*40,attempt)

    def test_stamp_exact_trigger_no_unbound_env_override(self):
        here = Path(__file__).resolve().parent
        sh = (here/"run.sh").read_text()
        wf = (here.parent.parent/".github/workflows/benchmark.yml").read_text()
        self.assertIn("refs/heads/"+b.BRANCH,sh)
        self.assertIn("refs/heads/"+b.BRANCH,wf)
        self.assertIn("created",wf);self.assertIn("github.run_attempt == 1",wf)
        self.assertIn('p["before"] == "0" * 40',sh)
        self.assertIn('p["after"] == os.environ["GITHUB_SHA"]',sh)
        self.assertIn("fail-fast: false",wf)
        self.assertIn("profile: [full, incremental]",wf)
        self.assertNotIn("pull_request_target",wf);self.assertNotIn("secrets.",wf)
        self.assertNotIn("continue-on-error",wf)
        self.assertNotIn(" CANDIDATE:",wf)
        self.assertTrue(all(re.search(r"@[a-f0-9]{40}(?: |$)",ln)
                            for ln in wf.splitlines() if "uses:" in ln))


class PlanTests(unittest.TestCase):
    def test_frozen_panels_and_witness(self):
        for profile, n in [("full",108),("incremental",12)]:
            self.assertEqual(sum(x["blocks"] for x in c.validate_cohort(staged(profile),profile)),n)
        for edit in [lambda s:s.update(sentinel="tiny-offline-permissive"),
                     lambda s:s.update(sentinel_reps=512), lambda s:s.update(sentinel_reps=True),
                     lambda s:s["sentinel_witness"].update(units=1),
                     lambda s:s["sentinel_witness"].update(case="other"),
                     lambda s:s.update(cohort="incremental"),
                     lambda s:s["panels"].reverse(),
                     lambda s:s["panels"][4].update(reps=8)]:
            s=staged();edit(s)
            with self.assertRaises((ValueError,c.BenchmarkInputError)):
                c.validate_cohort(s,"full")

    def test_primary_endpoint_not_just_noninferiority(self):
        def metrics(upper=1.01, rss="pass"):
            z={k:dict(gate="pass", C_over_sqrt_A0A1=[0.99,0.96,upper]) for k in c.KPIS}
            z["peak_rss_bytes"]["gate"]=rss
            return z
        self.assertEqual(m.incremental_outcome(metrics()),"no_demonstrated_native_wall_improvement")
        self.assertEqual(m.incremental_outcome(metrics(1.0)),"no_demonstrated_native_wall_improvement")
        self.assertEqual(m.incremental_outcome(metrics(0.99)),"supported_native_wall_improvement_on_this_panel")
        self.assertEqual(m.incremental_outcome(metrics(0.99,"inconclusive")),"held")

    def test_too_short_real16_even_by_one_ns_stops_before_measurement(self):
        with tempfile.TemporaryDirectory() as td:
            obj=object.__new__(c.Controller)
            obj.m=staged("incremental"); obj.profile="incremental"; obj.report=c.Report(Path(td)/"out")
            obj.host=Mock();obj.host.delta.return_value={"reasons":[]}
            obj.expected={m.SENTINEL:("a"*64,16)};obj.deadline=time.monotonic()+100
            calls=[]
            def one(arm,case,reps,phase,block):
                calls.append((phase,case,reps,arm))
                return {k:249999999 for k in c.KPIS}
            obj.one=one
            with patch.object(time,"sleep"), self.assertRaisesRegex(c.BenchmarkHoldError,"under_250ms"):
                obj.execute()
            self.assertEqual(calls[-1],("sentinel",m.SENTINEL,1,"A0"))
            self.assertEqual(sum(x[0]=="measure" for x in calls),0)
            self.assertEqual(sum(json.loads(r)["kind"]=="idle" for r in (obj.report.dir/"events.jsonl").read_text().splitlines()),5)
