# Python SMI optimization cohort: method freeze (prospective)

This protocol is for one newly changed, independently reviewed #106 runtime. It does not supersede the original v0.6.2 comparison (GitHub run 52914765651: before any of 108 triplets, leaf PSI some 59.823% > 10%) or the baseline-only diagnostic (52919017229: 25 controls, causal criterion not satisfied). No speed or non-regression conclusion can be taken from either. The method is now bound to one immutable candidate and refuses all other revisions. It is not a merge/release check.

## Two distinct questions, no pooled data

* **Published-release comparison:** the released v0.6.2 source, release ID 491305711, tag peeled to ba19baf6814e4ab5d853ad161c8abfc10cf50baf, versus final #106. Build each published/candidate *source* into its own sdist and installed wheel using the same locked 22 runtime and 8 build dependencies. No claim about an as-downloaded published wheel.
* **Incremental comparison:** the prior unreleased #106 runtime affc0fe94a1da18a71e5eb3d3d71880b9bc8fb2b versus the same final #106. Estimate the effect of this cycle specifically on the prespecified real16 cold strict compile. This panel exercises the parser, reader, OID resolution and JSON/sidecar generation on the public API, including actual writing. It is not an estimate of all compilation, cache or CLI workloads.

One trusted push to a previously unused literal public branch. Each question gets a distinct standard free GitHub-hosted Ubuntu 24.04 VM; both of its arms execute on that same VM, with two distinct exposed CPU cores and an enforced 8 GiB memory budget. Do **not** compare/aggregate absolute metrics across VMs. Both jobs are independent, no fail-fast, no substitute cases, re-run, self-hosted or paid fallback. Check #106 head, base, repo, prior ancestry, changed runtime, canonical published release metadata or unreleased canonical prior SHA as relevant. No checked-out PR workflow ever executes.

## Exact source freeze

* Candidate PR #106 head ca1ed3d32e319476fc075bf24fa150e4d2836532, tree d68189823397eb6e3a65edf99ace123d1141b846 (version 0.6.3).
* Release baseline tree a933fe9ebef028cc07ad1447459cda3d3deded74; prior runtime tree 43d8d45fc558712bd895747efd2792a66470ecf6; old docs-only PR head f459926bb08054d7cfc37d91737fc1fe536e3200/tree 7615980f1821c7f54309c43e3103b15ca675dd40, ancestor of the final candidate.
* Each arm must install exactly 45 tracked package payload files and expected version; the existing builder checks every byte, both in the wheel and installed package against exported Git sources. Record newly created wheel/sdist hashes. With the same fixed SOURCE_DATE_EPOCH=946684800, CPython 3.12.16 and eight locked build wheels, an independent clean official-source rebuild reproduced the reviewed candidate wheel SHA256 dd6fc48106bfb46697a72adfc4d3d5a1a39687aeaf688fcfbf6e9c9f1825ff02 and sdist SHA256 abdd2d9714a515c18b8ad8f178fe4bade1591b0786a73c207e5c9175f3597e0d. Require those hashes for each candidate arm before any measurement; if the reproducible build differs, preserve the HOLD rather than silently substituting a wheel.
* Distinct from the actual sample hardware, original method commit 81d1b4a belongs to #107's prior one-shot launcher. Unbound preregistration patch SHA256 623c46a12d50431b528cc62b7ff15dda795b8646e65add816442e97ca8000599; measurement design module SHA256 5f1020ce7c2f718f07db85e14a22d27824f8c06d251d6a632e33870a02c382e8 is unchanged. This final binding adds exact source/trees/installed inventory only.

## Qualification and measurement

1. Exact CPython 3.12.16 and pinned checkout/setup/upload actions. Rebuild/install each arm separately in a no-network, no-capability, no-new-privileges systemd unit under an unprivileged user with a dedicated writable directory. Verify wheel source contents, hashes, dependency inventory, installed metadata and CLI. No sharing build environments or native cache trees across arms. All actual compiler and formatter work is against immutable local fixtures. Record actual runner image, kernel, CPU model/topology, resource ceilings, refs and artifact hashes.
2. Frozen LibreNMS 511b1b61a75a7b485be817f888434a9ac23a628b source tree, selected real16, fixture hashes, synthetic tiny/enum inputs and source/closure validation from #107/reviewed previous launcher remain unchanged. Require matching strict/permissive installed-CLI and public-API semantics, per target status/dependencies, normalized IR/OID/manifest proof rather than merely a successful exit. Qualifier is a fresh *cold* compile with no preexisting cache; all targets and closure must report **compiled**, and the unit is 16 named targets, not the number of closure members. A fresh comparison worker rechecks actual digest and units against its correct installed witness.
3. Five 1-second idle probes; unchanged observer and gates (including per-core visible steal ≤2%, leaf PSI some ≤10% and full ≤2%, throttling ≤1%, no memory events, true cpuset/quota/limit requirement, no unowned process/child cgroup). As before, active controls and actual measured children independently apply host guards; passing idle cannot qualify an invalid active window.
4. In **each** cohort: 12 alternating baseline A0/A1 pairs, **24 fresh processes**, each running **exactly one** true cold strict public compile of the sixteen targets. All 24 must have native wall ≥250ms. All three active time metrics must clear their baseline-vs-itself interval [.95, 1/.95]; retain 480s active deadline. This intentionally replaces an artificial 512-call cache loop as the qualification workload, not the observer or thresholds. The earlier baseline-only five real16 observations (0.902–0.952s native) only motivate feasibility: they are not new controls/data or evidence of the causal hypothesis. This control does not approximate all cache workloads: the original tiny offline cell is still first in the full suite, with its own per-child and triplet host gates; a fresh failure is kept.
5. Stage public inputs ≤12 minutes; each offline build ≤5m; correctness ≤10m. Full measurement ≤65m (105m total GH bound), incremental ≤20m (65m total GH bound), including active qualification. Each timed child runs in a new process, private working dir and output/cache, with the controller on the second allowed CPU. Existing short-worker block guard (≥250ms total, duty ≥50%, no host failure). All positive/negative evidence retained, no selecting post-hoc candidates/jobs or dropping unfavorable samples.

### Full: exactly 108 balanced A0/A1/B triplets

| In order | Triplets | Class | Unit |
|---|---:|---|---|
| tiny offline permissive | 24 | primary | target |
| tiny offline strict | 12 | primary | target |
| tiny warm permissive | 12 | primary | target |
| real16 offline permissive | 12 | primary | targets |
| real16 cold strict | 12 | primary | targets |
| real16 cold permissive | 12 | primary | targets |
| real16 warm permissive | 6 | descriptive | targets |
| real16 offline strict | 6 | descriptive | targets |
| enum formatter strict | 12 | primary | 16 format calls |

### Incremental: exactly 12 balanced real16 cold strict triplets

Single panel, no repeated 108-block suite. Same qualification/assessments. New fixed analysis endpoint: only call this workload faster if all four guards pass **and** native wall's paired candidate ratio 95% upper limit is **strictly below 1.0**. Otherwise report measurable slowdown/uncertainty or no demonstrated gain as applicable. A positive result is narrow; no broad release clearance even if all 12 complete.

### Raw evidence and decision

Every six blocks use all six orderings of A0/A1/B. Existing paired log median B/sqrt(A0×A1), bootstrap 4,000 draws with seed 621063. Report independent absolute A0/A1/B medians for native wall/CPU, whole worker wall, post-exec peak RSS; median throughput on declared units; paired ratios and intervals; work and stage counts; adverse/partial rows. A/A intervals wholly within reciprocal bounds for each endpoint, candidate interval upper ≤1/.95 (~5.26% time; 5% throughput loss) or RSS ≤1.10 to pass. Lower above guard = material HOLD; crossing = inconclusive; noisy baseline = HOLD. Primary gate requires every primary metric/panel. Six-block panels descriptive only. Do not discard, re-run or change thresholds if results are inconvenient. Two separately named 30-day artifact bundles contain raw rows, events, summary and correctness receipts; retain them within that window. Do not claim absolute speed or release gain before actual evidence and independent audit.
