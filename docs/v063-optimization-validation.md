# v0.6.3 optimization checkpoint (2026-12-31)

**Correctness GO; targeted performance improvement demonstrated; full release performance HOLD.** The eight optimization commits in [PR #106](https://github.com/tosumitdhaka/trishul-smi/pull/106) preserve the prior candidate's corpus output and improve one prespecified incremental cold strict workload. The published-release comparison was incomplete and cannot establish universal non-regression or release approval. The runtime was unreleased at the time of measurement.

This checkpoint concerns the exact reviewed runtime [ca1ed3d3](https://github.com/tosumitdhaka/trishul-smi/commit/ca1ed3d32e319476fc075bf24fa150e4d2836532), Git tree `d68189823397eb6e3a65edf99ace123d1141b846`. The [Dec 30 candidate validation](v063-final-candidate-validation.md) and [earlier benchmark history](benchmarks.md) are preserved as observations on earlier source revisions, including their adverse measurements. The present document adds evidence; it does not reclassify an earlier HOLD.

## Source changes and correctness

The eight reviewable commits change six runtime files and four test files:

- Parser: extract OBJECT-TYPE clauses in one pass, preserving first-match wrappers (including empty payloads), independent wrapper matching and warning order. Use a bounded positive dialect marker only before strings/comments and with a proven right boundary; otherwise keep full masking. Skip wrapped-comment retry scanning only if no comment opener is present.
- OID resolution: share a resolved numeric parent prefix across sibling fanout, skip unnecessary leaf work, and keep independently owned OID paths. Provider, alias, SCC, duplicate and unresolved-parent policies remain unchanged.
- Local reader: use the opened regular file's size only as an allocation hint. Continue reading on the same descriptor when the hint is stale, retaining the existing cap+1 size sentinel, containment, decoding and errors.
- JSON: avoid unnecessary OID role work and preserve canonical OID path conversion; release temporary serialization dictionaries before pretty-print compaction without modifying artifact/writer sequencing.

Targeted deterministic probes measured reduced work or temporary allocations, **not elapsed performance or process peak RSS**:

| Probe | Before | Optimized |
|---|---:|---:|
| IF-MIB OBJECT-TYPE child visits (66 assignments) | 3,884 | 660 |
| IF-MIB OBJECT-TYPE type predicates | 4,148 | 2,787 |
| IF-MIB full dialect-mask characters | 71,691 | 0 |
| IF-MIB OID decimal conversions | 918 | 247 |
| IF-MIB resolved parent-path lookups | 91 | 16 |
| Local-reader traced peak allocation, six real MIBs (bytes) | 10,493,279–10,493,366 | 19,565–146,401 |
| IF-MIB pretty JSON traced peak (bytes) | 473,218 | 369,598 |
| SNMPv2 pretty JSON traced peak (bytes) | 241,526 | 191,753 |
| Synthetic 2,000-object pretty JSON traced peak (bytes) | 4,252,357 | 3,039,915 |

The table is scoped to the final independently checked targeted probes, not a combined speedup estimate. The dialect-mask fast path is not universally applicable: the PBN-MIB probe still masked all 212,944 characters, and an SMIv1 RFC1213 fixture used the full fallback (with two additional 207-character regex search windows). Cache schema 4, Python producer namespace, strict default, JSON IR schema 1.1 and existing unresolved-OID semantics are unchanged by these optimizations.

### Complete pinned corpus

The [pinned LibreNMS revision](https://github.com/librenms/librenms/tree/511b1b61a75a7b485be817f888434a9ac23a628b/mibs) includes 4,984 files, 418 reader directories and 4,822 distinct stems. AX-SMC-MIB and METASWITCH-MIB remain excluded as direct targets by the 10 MiB source size limit. Input manifest SHA-256 `e1cf72bf236d437afddcc8885e692c8eeca77e6baf2843ab376115931b1c2b45`, archive SHA-256 `9cd6b8b9e24fec81396c8d857350b83b4185062d053f3426cbcafedd34415f68`. All 4,820 eligible direct targets per mode were re-executed from the installed exact candidate wheel, in 20 deterministic chunks total. This is an untimed correctness comparison; the earlier arms are archived, not rerun.

| Mode | Published v0.6.2 successful / failed | Prior v0.6.3 candidate successful / failed | Optimized compiled + cached / failed | Optimized success rate |
|---|---:|---:|---:|---:|
| Strict | 4,183 / 637 | 4,177 / 643 | 3,957 + 220 / 643 | 86.66% |
| Permissive | 4,596 / 224 | 4,602 / 218 | 4,370 + 232 / 218 | 95.48% |

The **9,640/9,640** direct outcomes match the prior candidate `affc0fe` in both modes. Independent audit found all 10,401 canonical module/sidecar artifacts, 1,809,230 reconstructed OID-index entries and 9,199 schema-4 cache entries byte-identical. All 78 raw diagnostic differences were independently verified as reader-directory-list relocation only; no unexplained diagnostic or output change. The previously classified six strict losses (four intentional malformed-source rejections, two dependent requests) remain as documented; all six prior permissive gains are retained. PBN's unresolved member names remain unresolved. Counts are direct request outcomes, including cache hits, not unique modules emitted or throughput.

The representative 16-MIB timing cohort and its 32 mode-specific dependency-closure witnesses remained identical. Actual installed CLI checks on six real MIBs in strict/permissive cold, warm and offline paths matched all 48 artifact hashes and 36 cache snapshots. Twelve installed Python/Rust alternating native-cache API invocations across both prime orders and nine actual published Python v0.6.2 cache-upgrade checks preserved foreign and legacy bytes/mtimes. Separate Python/Rust parity limitations remain documented in the prior candidate report.

### Runtime gates

[Exact runtime CI run 53010706258](https://github.com/tosumitdhaka/trishul-smi/actions/runs/53010706258) passed 9/9 jobs, including Linux Python 3.10–3.13, Windows 3.12, macOS 3.12, Ruff, mypy and Bandit. The independent offline seven-stage release gate passed with 1,554 tests, one skip and 95.37% coverage (zero medium/high Bandit findings). The first local QA attempt encountered an HTTPX optional SOCKS-adapter error imposed by the host environment; the QA-only adapter restored the mocked HTTP fixtures. No product dependency changed. Two deterministic offline builds, plus an independent recovery build, reproduced the exact candidate wheel and sdist. The wheel's 45 runtime files and source distribution's 143 tracked source files matched the frozen Git source.

The benchmark below measures that runtime, not a subsequent documentation-only commit. Passing runtime correctness checks and ordinary CI does not satisfy the separate full performance gate.

## Actual same-host timing

Run: [GitHub Actions 53017024317](https://github.com/tosumitdhaka/trishul-smi/actions/runs/53017024317), canonical one-shot push, attempt 1, 2026-12-31 UTC. No rerun or resampling. The normalized results below were independently recomputed from both original official artifacts (all 32 measured metric rows and 24 rate medians).

### Results

The two benchmark jobs ran on different standard free GitHub-hosted Ubuntu 24.04 VMs. Within a job all arms ran on the same VM, under the same 2-CPU/8-GiB limits, exact CPython 3.12.16, 30 locked dependency wheels (22 runtime and 8 build), hash-pinned fixtures, and isolated offline execution. No absolute between-VM comparison is valid. A0 and A1 are independent observations of the SAME baseline, not different versions.

### Incremental: previous PR #106 runtime → optimized PR #106 runtime

12/12 triplets, 36 fresh timed workers. **All four metric gates pass.** Paired native latency is 2.93% lower (about 3.02% reciprocal throughput gain; heuristic 95% candidate/baseline ratio 0.968293–0.973736): the prespecified improvement criterion is met. This is evidence for this one workload, not release-wide clearance. Native target throughput medians 13.33/13.44 → 13.75 MIB targets/s.

| Metric | A0 | A1 | Optimized | Paired change | 95% ratio interval | Gate |
|---|---:|---:|---:|---:|---:|---|
| Native compile/format wall (ms) | 1200.528 | 1190.578 | 1163.456 | -2.93% | [0.9683, 0.9737] | pass |
| Native CPU (ms) | 1200.496 | 1190.164 | 1163.439 | -2.93% | [0.9683, 0.9737] | pass |
| Whole-worker wall (ms) | 1565.008 | 1554.009 | 1525.953 | -2.24% | [0.9758, 0.9852] | pass |
| Peak RSS (MiB) | 46.932 | 48.158 | 48.457 | +0.92% | [0.9906, 1.0197] | pass |

### Published v0.6.2 source → optimized v0.6.3 source

90/108 complete qualified triplets across seven of nine panels; 270 complete-panel timed workers, one observed partial baseline A0 worker in the eighth panel, and 53 planned workers not executed. 23/24 complete primary metric gates pass, one A/A noise HOLD, four descriptive metrics. No completed material regression gate. The full job stopped at the first adverse host guard, so neither universal non-regression nor a full release PASS is established.

| Workload | Complete / planned | Native A0 (ms) | A1 (ms) | Optimized (ms) | Paired latency change | Native wall ratio [95%] | Gate |
|---|---:|---:|---:|---:|---:|---|---|
| tiny-offline-permissive | 24/24 | 2.390 | 2.378 | 2.379 | -0.86% | 0.9914 [0.9699, 1.0090] | pass |
| tiny-offline-strict | 12/12 | 2.440 | 2.452 | 2.402 | -2.29% | 0.9771 [0.9438, 0.9858] | pass |
| tiny-warm-permissive | 12/12 | 2.506 | 2.518 | 2.412 | -3.52% | 0.9648 [0.9412, 0.9788] | pass |
| real16-offline-permissive | 12/12 | 80.930 | 80.683 | 77.288 | -4.49% | 0.9551 [0.9407, 0.9822] | pass |
| real16-cold-strict | 12/12 | 973.772 | 963.014 | 953.454 | -2.04% | 0.9796 [0.9644, 0.9873] | pass |
| real16-cold-permissive | 12/12 | 967.629 | 962.137 | 933.254 | -2.24% | 0.9776 [0.9541, 1.0006] | pass |
| real16-warm-permissive | 6/6 | 277.590 | 278.732 | 270.675 | -2.01% | 0.9799 [0.9656, 1.0361] | descriptive |
| real16-offline-strict | 0/6 | — | — | — | — | — | Stopped after first invalid A0 child; no qualified complete triplet |
| enum-format-strict | 0/12 | — | — | — | — | — | Never reached after prior host guard HOLD |

| Workload | Native throughput A0/A1 → candidate (MIB targets/s) | Peak RSS A0/A1 → candidate (MiB) | RSS paired change | RSS gate |
|---|---:|---:|---:|---|
| tiny-offline-permissive | 418.50 / 420.58 → 420.26 | 32.95 / 32.96 → 32.83 | -0.36% | pass |
| tiny-offline-strict | 409.89 / 407.85 → 416.35 | 32.96 / 32.89 → 32.92 | +0.05% | pass |
| tiny-warm-permissive | 399.12 / 397.22 → 414.62 | 32.90 / 32.85 → 32.93 | +0.23% | pass |
| real16-offline-permissive | 197.71 / 198.31 → 207.02 | 39.65 / 39.67 → 39.13 | -1.51% | pass |
| real16-cold-strict | 16.43 / 16.61 → 16.78 | 48.13 / 47.99 → 48.48 | +0.60% | pass |
| real16-cold-permissive | 16.54 / 16.63 → 17.14 | 48.07 / 47.88 → 48.17 | +1.45% | pass |
| real16-warm-permissive | 57.64 / 57.40 → 59.11 | 40.59 / 40.65 → 40.23 | -0.94% | descriptive |

### Full release comparison — CPU and whole worker latency

| Workload | Metric | A0 (ms) | A1 (ms) | Candidate (ms) | Paired change | 95% ratio interval | Gate |
|---|---|---:|---:|---:|---:|---:|---|
| tiny-offline-permissive | Native CPU | 2.373 | 2.362 | 2.364 | -0.86% | [0.9696, 1.0087] | pass |
| tiny-offline-permissive | Whole-worker wall | 212.693 | 211.564 | 213.552 | +0.85% | [1.0037, 1.0184] | pass |
| tiny-offline-strict | Native CPU | 2.424 | 2.435 | 2.386 | -2.29% | [0.9453, 0.9854] | hold_noise |
| tiny-offline-strict | Whole-worker wall | 216.243 | 216.419 | 219.597 | +0.88% | [1.0025, 1.0212] | pass |
| tiny-warm-permissive | Native CPU | 2.489 | 2.501 | 2.391 | -3.72% | [0.9410, 0.9740] | pass |
| tiny-warm-permissive | Whole-worker wall | 212.585 | 214.102 | 213.987 | +1.25% | [1.0028, 1.0161] | pass |
| real16-offline-permissive | Native CPU | 80.898 | 80.663 | 77.267 | -4.49% | [0.9407, 0.9822] | pass |
| real16-offline-permissive | Whole-worker wall | 389.199 | 388.951 | 389.480 | +0.50% | [0.9886, 1.0132] | pass |
| real16-cold-strict | Native CPU | 973.508 | 962.926 | 953.380 | -2.03% | [0.9644, 0.9873] | pass |
| real16-cold-strict | Whole-worker wall | 1296.029 | 1279.322 | 1276.203 | -1.43% | [0.9708, 0.9944] | pass |
| real16-cold-permissive | Native CPU | 967.524 | 962.044 | 933.144 | -2.24% | [0.9541, 1.0006] | pass |
| real16-cold-permissive | Whole-worker wall | 1286.929 | 1283.833 | 1245.398 | -0.98% | [0.9592, 1.0045] | pass |
| real16-warm-permissive | Native CPU | 277.547 | 278.703 | 270.624 | -2.02% | [0.9656, 1.0361] | descriptive |
| real16-warm-permissive | Whole-worker wall | 591.849 | 595.262 | 587.766 | -0.59% | [0.9780, 1.0276] | descriptive |

### Gate failures, limits and qualification

* Full terminal: **HOLD, active_host_hold**. First real16 offline strict A0 (block 0) returned correct work, but the service-leaf CPU PSI **full** stall was 9,957 µs over 427,665 µs = **2.3282%**, above the fixed 2% bound. PSI some was 4.4053% (<10%); visible steal, throttling and memory event deltas were zero. No corresponding A1/B triplet; do not use the isolated A0 number as a comparison. Remaining five offline strict blocks and all twelve enum-formatter blocks were never reached. This is a host qualification failure, not a measured candidate regression.
* Full tiny-offline strict CPU A/A 95% interval [0.975340, 1.053511] exceeded 1/0.95 = 1.052632 on its upper side; the candidate metric itself looked faster but the baseline was not sufficiently stable. The separate wall, whole and memory metric gates passed. Do not reinterpret CPU as a pass.
* Tiny offline permissive native wall passes non-inferiority in this run, 0.991355 [0.969855, 1.009011]; the prior +22.65% paired HOLD is not reproducibly seen here. This does not erase the adverse earlier evidence. Full native wall speed reductions are supported on complete primary tiny offline strict, tiny warm permissive, real16 offline permissive, real16 cold strict; real16 cold permissive interval crosses 1, and real16 warm permissive is descriptive. Whole worker latency includes interpreter startup, setup, verification and tear-down outside native compile. The three tiny complete panels had small whole-worker increases (+0.85%, +0.88% and +1.25%), each inside the timing guard. Real16 offline permissive whole-worker wall also increased 0.50%. These increases are not erased by native-call gains.
* Earlier run 52914765651 stopped before all actual triplets; separately preregistered baseline-only diagnostic 52919017229 did not satisfy its causal criterion. This newly prespecified optimization comparison uses one real16 cold strict public compile per active baseline process, not the earlier artificial 512× tiny loop. Neither prior failure is changed or declared disproved.

| Cohort | Guest CPU model | 5 idle probes | 24 active A/A workers min native | Active max PSI some/full | Timing max PSI some/full | Timed workers |
|---|---|---|---:|---:|---:|---:|
| full | AMD EPYC 9V45 96-Core Processor | pass | 947.351 ms | 3.094% / 0.016% | 4.405% / 2.328% | 271 |
| incremental | INTEL(R) XEON(R) PLATINUM 8573C | pass | 1162.545 ms | 2.375% / 0.078% | 2.541% / 0.075% | 36 |

Both active A/A sentinel intervals passed their preregistered fixed bounds; both idle sets passed; observed visible steal/throttling zero. Hosted guest exclusivity was unproven. Full 48 short-worker blocks also qualified. The incomplete final host window was retained. No averaging or dropping failed blocks.

### Correctness and source provenance

Both jobs verified the installed API/CLI parity and same-work module/status/closure/artifact witnesses before timing. Full: 10 installed API cases and strict/permissive CLI in each arm, 27 timed-style correctness witnesses across 9 cases, all matching; incremental: three installed API cases and strict/permissive CLI, 3 timed-style correctness witnesses, all matching. Candidate installed wheel/sdist in BOTH jobs matched the independently reproduced reviewed optimized source; all 45 tracked source-package files match the exported tree. The pinned LibreNMS revision and fixture lock remained unchanged.

As summarized in the untimed corpus section above, the candidate full deterministic verification saw 9,640/9,640 outcomes across strict/permissive. Strict 4,177 successful / 643 failed; permissive 4,602 / 218. Compared with published v0.6.2, strict has six previously explained intentional malformed-input/downstream rejections, and permissive accepts six additional modules. Compared with the prior #106 runtime this optimization preserves every previous requested outcome and all independently audited canonical outputs, numeric index entries and native cache entries. This is a correctness gate, not proof of faster performance.

| Cohort | Baseline source SHA | Candidate source SHA | Baseline wheel SHA256 | Candidate wheel SHA256 |
|---|---|---|---|---|
| full | `ba19baf6814e4ab5d853ad161c8abfc10cf50baf` | `ca1ed3d32e319476fc075bf24fa150e4d2836532` | `6a0a723271a7b2b6c7b393649fbcb76dd71c91ed3bec140dbae005c9035b3d28` | `dd6fc48106bfb46697a72adfc4d3d5a1a39687aeaf688fcfbf6e9c9f1825ff02` |
| incremental | `affc0fe94a1da18a71e5eb3d3d71880b9bc8fb2b` | `ca1ed3d32e319476fc075bf24fa150e4d2836532` | `498dc90073802dbf39e84c3ded8c62a059c0eb94bae3975063aef1f86a299bb7` | `dd6fc48106bfb46697a72adfc4d3d5a1a39687aeaf688fcfbf6e9c9f1825ff02` |

Candidate tree `d68189823397eb6e3a65edf99ace123d1141b846`; sdist `abdd2d9714a515c18b8ad8f178fe4bade1591b0786a73c207e5c9175f3597e0d`. Common lock `016245f8c84b4d32ed9f66446bc09de2c5985e83361e57078757a36fb9b5c167`. Image 20261129.29.1, kernel 7.0.0-1020-azure, Ubuntu24.04 x64, launcher remote `a1570c4dce8d6e4c1c6d853bd969d0c2c962925f`, exact tree `bef9a302a72d90cbb3402f7fa8fd492b1eb67015`. The v0.6.2 baseline was a source-built wheel from the published tag, not a downloaded published archive. Both jobs measured the same candidate wheel and sdist built using `SOURCE_DATE_EPOCH=946684800` and the same locked build/runtime packages.

### Interpretation

The reported paired metric is the median of log(candidate/geomean(A0,A1)), back-transformed, with 4,000 fixed-seed bootstrap draws (seed 621063). The percentage in the tables is (candidate ratio − 1)×100; a negative latency or RSS change is a reduction. Ratio ≤ 1/0.95 for timing and ≤1.10 for RSS is the non-inferiority bound, subject to the baseline interval and host checks. The incremental improvement needs native wall ratio upper95 <1 plus all four qualified guards, which it achieved. Six-block panels are descriptive. Unit rate medians are separate per-arm medians and are not the same estimator as the paired gain. One real16 invocation compiles sixteen requested targets plus the actual verified dependency closure.

**Recommendation at the measurement checkpoint:** retain all valid measured gains
and the partial full HOLD; leave the release unapproved on performance grounds until
the specified gating decision is resolved. These measurements do not justify
cross-VM or universal performance claims.

**Maintainer decision (2026-12-31 UTC):** proceed with the v0.6.3 patch release
with the full performance HOLD explicitly disclosed, subject to the usual release
checks. This is acceptance of measured uncertainty, not a reclassification of the
benchmark result or a claim that the missing workloads passed. The optimized
runtime and its subsequent documentation-only checkpoint
[CI run 53020740096](https://github.com/tosumitdhaka/trishul-smi/actions/runs/53020740096)
both passed all nine ordinary CI jobs, including macOS. This decision does not
alter any source-pinned benchmark receipts, raw hashes, measured package identities,
or prior adverse results. See the [changelog](CHANGELOG.md#063--2026-12-31).

### Raw official evidence

| Cohort | GitHub artifact ID | Original ZIP bytes | ZIP SHA256 | Event count | Raw events SHA256 |
|---|---:|---:|---|---:|---|
| full | 18350987622 | 67,538 | `32e4be61e5b74df6e9900b753cc0cc923a765642c8af37a62e25aaddb24477e5` | 1031 | `56b2ae2d3c6de3cb993c54470617c641b94e523feda29804a659decbe68e48aa` |
| incremental | 18351441479 | 16,845 | `2a137263433d66fdd54a9e655dee4030fa14fefc77863184f6111f275b5fb0a1` | 200 | `b02558c32225899108211fc199c15858bacac6dd36272dc3f11b0e70103477cb` |

Both original GitHub artifact ZIPs were verified against the official digest and passed CRC. They contain every exported raw row, event, correctness receipt, ref, summary and workflow receipt. The [normalized CSV](data/trishul-smi-v063-optimization-benchmark-metrics.csv) includes all 40 planned metric rows (32 measured, 8 explicitly unmeasured), including A/A and candidate ratio intervals and per-arm native rates; no metric rows omitted. Normalized LF CSV SHA-256 `2a813ceb64f2d3d928d2fbb98748a6b2b4907a74d2e7bd8d1763b800828c4eca`; original CRLF normalized export SHA-256 `3a844b680d3366d2107b8c32600ee53eae107bd76c57372534bb1d18cc163639` (line endings only; all parsed cells identical). Official artifacts may expire; the listed hashes identify the measured evidence. No raw vendor sources or environment-specific paths are redistributed. Exact manifest and installed correctness receipt hashes:

| Cohort | Timing manifest SHA-256 | Correctness SHA-256 |
|---|---|---|
| full | `d2c00c30bc9bacc2ddf833859e4f67dac646e65355790a056d1d7ca69b9ba8e6` | `5421ba2f48d3282688b72461d3bf2edf030a53c30a4c58ce0d22ac088de13681` |
| incremental | `6fc634bea1bc9cf2b9db3e0d10d5fd28700aa420fba30c87a7b92985d3d88447` | `bb4551bd3ef8479b49aabc3c93f1b3e350cf50784bc0cd6275fc910e6588ebc6` |

The [immutable benchmark launcher](https://github.com/tosumitdhaka/trishul-smi/tree/a1570c4dce8d6e4c1c6d853bd969d0c2c962925f/benchmarks/ci) records the fixture selection, resource checks, dependency locks, triplet plan and analysis thresholds. The full terminal is HOLD, not a candidate regression measurement in the missing panels. The incremental terminal is TARGET_ONLY. Do not rerun the same retained experiment merely to obtain a green gate or impute missing values.

Official job log SHA-256 (decoded UTF-8 logs preserved separately):
- job-full-53017024317.log: `bdd087b359d0cdc98203bf05fe36220a9810470b83ec4a44d445e741466fd9e1`
- job-incremental-53017024317.log: `87acee5ffa79ee83cc7566e6c0b9bd99264ed6a7a3e989235c2da3e0db8ebb12`
- job-validate-53017024317.log: `e5b451cf26b0352f2c64be8a3d81d7046a19118805654a8e6ffe214027b6882f`
