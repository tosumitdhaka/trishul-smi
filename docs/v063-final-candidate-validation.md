# v0.6.3 candidate: correctness, cache interoperability and performance gates

> Historical snapshot of the December 30 candidate. Its observation-era
> statuses and limitations are retained below. See the
> [December 31 optimization validation and release decision](v063-optimization-validation.md)
> for the later optimized runtime, completed ordinary CI, actual paired
> measurements and unresolved full performance HOLD.

**Disposition: correctness passed independently; performance and release remain on hold.** This addendum describes the reviewed Python candidate runtime as of 2026-12-30. It does not supersede the measured results for the earlier runtime in [benchmarks.md](benchmarks.md). No release has been published.

## Revisions and comparison contract

| Arm | Source | Wheel SHA-256 | Role |
|---|---|---|---|
| A | [v0.6.2, `ba19baf`](https://github.com/tosumitdhaka/trishul-smi/commit/ba19baf6814e4ab5d853ad161c8abfc10cf50baf) | `8a23813252c3af4c08ec3ddc66c3f70e4914f076dc6694555fe776f865b34338` | Published package, archived measurement |
| B | [`0c7c451`](https://github.com/tosumitdhaka/trishul-smi/commit/0c7c4511058ab11709e4ebe4edc98a8eeedf4d53) | `ad1db07e48d4999d99cc0ec18a1a9febae37ffe18d09f2586cfc619cbfacb9bf` | Earlier v0.6.3 runtime, archived measurement |
| C | [`affc0fe`](https://github.com/tosumitdhaka/trishul-smi/commit/affc0fe94a1da18a71e5eb3d3d71880b9bc8fb2b), tree `43d8d45fc558712bd895747efd2792a66470ecf6` | `fc7ba3005da5ceb0f8da7acaf96d150c5faf29c153fdf52bd2114c0e8ed64007` | Reviewed candidate runtime; new correctness execution |

The C wheel was built from its sdist using CPython 3.12.16, build 1.6.1, Hatchling 1.33.0 and SOURCE_DATE_EPOCH=1798626635. All 45 packaged runtime files and README metadata matched the reviewed source. The local build commit and GitHub commit have identical trees; connector signer/timestamp differences account for their different commit SHAs.

The same [pinned LibreNMS source](https://github.com/librenms/librenms/tree/511b1b61a75a7b485be817f888434a9ac23a628b/mibs) supplied 4,984 files in 418 directories, 4,822 distinct filename stems, and 4,820 eligible direct targets (364,152,375 raw source bytes). AX-SMC-MIB and METASWITCH-MIB were excluded identically by the existing 10 MiB direct-source limit. Input-manifest SHA-256 `e1cf72bf236d437afddcc8885e692c8eeca77e6baf2843ab376115931b1c2b45`.

C used a fresh isolated installed wheel, identical bytes for all 22 runtime dependency wheels, local file readers, and separate strict/permissive native caches. Each mode used ten fixed chunks (nine of 500 targets and a final 320). A and B results came from the original archived arms; they were not retimed or rerun. JSON IR remains 1.1, native caches 2/3/4 respectively. The [machine-readable summary](data/trishul-smi-v063-final-candidate-correctness.json) records counts, receipt digests and classifications. It does not redistribute raw third-party MIBs or complete private receipts.

## Corpus outcome (4,820 direct targets per cell)

| Mode | Arm | Compiled | Cached | Successful | Failed | Success rate |
|---|---|---:|---:|---:|---:|---:|
| Strict | A | 3,962 | 221 | **4,183** | 637 | 86.78% |
| Strict | B | 3,957 | 220 | **4,177** | 643 | 86.66% |
| Strict | C | 3,957 | 220 | **4,177** | 643 | 86.66% |
| Permissive | A | 4,364 | 232 | **4,596** | 224 | 95.35% |
| Permissive | B | 4,367 | 232 | **4,599** | 221 | 95.41% |
| Permissive | C | 4,370 | 232 | **4,602** | 218 | 95.48% |

These are explicitly requested target statuses, not JSON file counts; aliases/collisions and dependency outputs differ from request counts. Cache hits count as successful, not a new parse.

### Strict behavior

The original #105 intentionally rejected four directly malformed inputs: AC-CONTROL-MIB and AC-MEDIA-MIB (trailing enum-label hyphens), AE-ALARM-TABLE-MIB (terminal OBJECTS comma) and TN-SA-MIB (terminal INDEX comma). AE-PM-TABLE-MIB and AE-VOICE-STATS-MIB depend on the now-rejected AE-ALARM-TABLE-MIB. All six still succeed permissively.

Relative to B, C had zero further strict outcome or artifact/index differences. Two failed-target diagnostics changed: DASAN-NOTIFICATION still rejects an empty OBJECTS list, but expected tokens now describe both identifier forms; PBN-MIB still rejects the same uppercase member with a more precise descriptor-case hint. Neither is new acceptance.

### Permissive behavior

B accepted ENLOGIC-PDU-MIB, MOXA-EDSG512E-MIB and MOXA-EDSG516E-MIB that failed in A. C accepted three more explicit targets through narrowly scoped notification-reference syntax, with no other surviving canonical module changes. DASAN-NOTIFICATION still fails permissively, with the same diagnostic-only token refinement.

| New C target | Objects | Notifications | Warnings | New OID index keys | Former unique keys omitted as duplicates |
|---|---:|---:|---:|---:|---:|
| [GS-HT8XX-MIB](https://github.com/librenms/librenms/blob/511b1b61a75a7b485be817f888434a9ac23a628b/mibs/grandstream/GS-HT8XX-MIB) | 50 | 1 | 21 | 48 | 1 |
| [PBN-MIB](https://github.com/librenms/librenms/blob/511b1b61a75a7b485be817f888434a9ac23a628b/mibs/pbn/PBN-MIB) | 497 | 39 | 2 | 535 | 1 |
| [SNR-ERD-4](https://github.com/librenms/librenms/blob/511b1b61a75a7b485be817f888434a9ac23a628b/mibs/snrerd/SNR-ERD-4) | 118 | 38 | 67 | 156 | 0 |

GS preserves 33 ordered local notification references, TimedTrap OID 1.3.6.1.4.1.42397.1.2.5.1, PartNo OID 1.3.6.1.4.1.42397.1.2.1. SNR preserves all 38 ordered case-sensitive notification references in erd4Group (1.3.6.1.4.1.40418.2.6.99). Both GS/SNR passed installed-wheel cold, warm and offline checks; three output files per module matched byte-for-byte across cache states.

PBN's transmitterLaserTemperatureLow (1.3.6.1.4.1.11606.7.1.45.0.6) preserves original member names unitStatus and LaserTemp, neither declared by that source. The separately declared laserTemperature is a different name. This is source-preserving opt-in syntax acceptance, **not member resolution or full semantic conformance**.

The GS and PBN omissions apply the existing duplicate-OID ambiguity rule: a formerly unique mapping is omitted when a newly emitted module creates another definition at that OID. No index reassignment occurred and no unrelated surviving module changed. Historic ENLOGIC/MOXA sidecar changes remain separately classified in the original frozen report.

### Independent audit

The read-only verifier exited 0, classified every observed difference, and found no unexplained delta or source-identity hold. It verified 9,640 current direct results across 20 C archives, metadata from all 40 previous A/B archives; 4,820 pinned raw/decoded source hashes; 10,401 canonical module/sidecar hashes; 1,809,230 independently reconstructed OID-index entries (sum across bundles, **not** unique cross-corpus OIDs); actual schema-4 source/mode/cache-file witnesses for 4,520 strict and 4,679 permissive cache entries. Its independent receipt SHA-256 is `d65849e3d21ea32e09f4fd1c60af9c638c1b411fd431eb4b236905fa68f3fe2b`; full coverage SHA `9a1b70934c0940e5338d453eff818b9f5080207664ce0a03445a06df4fcecbb5`. All 4,177 common same-work targets were classified; every original vendor64 target survived, 16 per original quartile. A fixed 16-target subset has 32 actual mode-target recursive closure receipts; fresh grouped native parity must precede measurement.

The #80 fix has no attributed absolute-OID change in this vendor corpus. The directed SCC regression fixture separately demonstrates repaired resolvable chains and missing-parent/true-cycle controls. This corpus is not proof of every SMI semantic rule or dependency graph.

## Cache and formatter work counts, not elapsed-time measurements

C uses the same root but owns only compiled-python/, schema 4. Old compiled/ and Rust sibling entries stay untouched, never copied or silently trusted. Source-backed re-prime in the intended mode is mandatory before offline fallback, including TTL zero. In disposable shared-root tests the released Rust 0.1.2 wheel and the new Python wheel alternated native offline cache use without modifying the other producer's stored bytes. Two unpatched producers still require separate roots. Native payloads are not cross-runtime interchange.

| Controlled test | Before scoped optimization | After |
|---|---:|---:|
| Textual-convention enum walks, one module | 25 | 2 |
| Enum walks, sixteen acyclic modules | 400 | 16 |
| Enum walks, eight cyclic-shaped modules | 200 | 8 |
| Known object-class fallback normalization calls | 1 | 0 |
| Model hydration calls, stale source fingerprint | 1 | 0 |
| Model hydration calls, matching fingerprint | 1 | 1 |

The per-format memo caps at 128 distinct keys; it handles positive/negative results, local inline constraints, provider/module scope, aliases/cycles and overflow, with no retained cross-call state. All 224 artifact files and four direct formatter buffers matched across 24 writer panels and four direct-format panels (three shapes, text/no-text, all sidecar flag combinations, compact/pretty). These are deterministic operation-count and byte-parity checks; no wall-time, CPU or RSS improvement claimed.

An optional sidecar wrapper optimization was not retained: an independent mutable-config-during-await regression demonstrated a missing manifest. The original behavior was restored and the regression test passed.

## Timing: evidence and limits

The [frozen A/B study](benchmarks.md) completed 35/36 timing panels: 4 guard passes, 30 inconclusive, 1 material guard. Tiny offline permissive API medians 7.536→8.607 ms, median paired B/A 1.22649 [1.12686–1.36605]. The incomplete final panel and all outliers remain in the report. These medians and paired ratio are different summaries, not universal library rates.

A separate targeted diagnostic of earlier B used 120 primary A0/A1/B triplets and 30 profile triplets. All 450 measured children observed >2% CPU steal on at least one pinned CPU; same-arm native A/A controls were unstable in all nine primary panels. On the 24-triplet tiny offline permissive panel, paired CPU/wall deltas were +0.125/+0.238 ms; A/A intervals approximately 0.816–1.171 CPU and 0.812–1.215 wall. Stage measurements did not establish a deterministic cache-read/decode/model-reconstruction/OID/record/output penalty explaining the earlier observation. Host contention is plausible but causality unproven. This is not timing of C, and cannot clear the prior HOLD.

### Alternate runner: stopped by an active host-quality guard

The [one-shot standard Linux runner](https://github.com/tosumitdhaka/trishul-smi/actions/runs/52772965565), job [163342177152](https://github.com/tosumitdhaka/trishul-smi/actions/runs/52772965565/job/163342177152), attempt 1, ran on diagnostic branch `bench/v063-affc0fe94a1d-20261230t1437z` at [`558b21c`](https://github.com/tosumitdhaka/trishul-smi/commit/558b21c36cba5c8c17b63856ae880152213eedba), whose parent was exact candidate `affc0fe`. Its independent preflight verified the frozen source and manifest. Actual staged validation checked the earlier published v0.6.2 wheel, the exact C wheel and 22 dependency identities, and attested 45 candidate runtime files. The remote wheel bytes were validated by the staged code, not separately exported. The actual runner reported Linux 7.0.0-1018-aws, x86_64 Intel Xeon 6975P-C, CPython 3.12.16; exclusive execution was not established.

All five idle probes passed. The two baseline A0/A1 native cache-prime artifacts matched. The first active A0 permissive/offline baseline sentinel completed 64 native calls with rc=0 and the expected output. Its active CPU pressure window then breached the preregistered quality guard:

| Observed active baseline control | Recorded | Gate |
|---|---:|---|
| Leaf CPU pressure `some` | 59,277 / 325,161 µs = **18.23%** | Maximum 10%: failed |
| Leaf CPU pressure `full` | 116 / 325,161 µs = 0.036% | Maximum 2%: within bound |
| Visible pinned-CPU steal and cgroup throttling | Zero ticks / zero µs | No violation observed |
| Native wall sum over 64 calls | 93.34538 ms | Later 250 ms minimum check was **not reached** |
| Native CPU sum over 64 calls | 92.86621 ms | Control only; no candidate comparison |
| Whole sentinel child wall | 324.821252 ms | Control only |

The sole recorded stop was `leaf_cpu_pressure_limit`, terminal `active_host_hold`, execution exit 3. Pressure measures runnable-task delay inside the observed cgroup; it can include work from the same job, and neither external scheduler causality nor any product-caused regression is established. The 64-call native duration was also shorter than the frozen 250 ms minimum, but that later check was never reached, so it is not a second observed failure.

The workflow concluded failure and exported its sanitized evidence successfully. Independent verification reconstructed all 15 canonical row hashes and the terminal chain. The stream root is `6259ea7cf6d79919cf1a0fe14d8afcfbd7ef3dc6731266c7d7502132e16b4c30`, the manifest hash `b79719cd56f76dbee2f56a54e49cd529316efa9d606b9cfa18a269c169c2dd7f`, and the independent actual terminal receipt SHA-256 `e5e13b0ab5fd6f144677135eddbfd8607d16b746fd929530dd0eec329f84f449`. All row hashes, source pack/workflow/verifier and exact-wheel bindings are in the normalized data.

**Zero completed A/A sentinel pairs, zero measured C children, zero of 108 planned comparison triplets (96 primary, 12 descriptive).** There is no comparative final-candidate wall/CPU/RSS result. The host-quality stop was fail-closed; no retry or threshold relaxation was performed. Prior noisy-host A/B evidence remains separate and the performance gate remains **HOLD**. A separate, prospective stable-host Linux protocol uses a fixed 512-call active sentinel (rather than 64), with the original 250 ms minimum, same host/noise/equal-work thresholds, and the same 108 planned comparison triplets (96 primary, 12 descriptive). This private local-run handoff has not been executed; it supplies no performance result and is not a retry of the completed hosted run.

## Scope of Python/Rust parity

The separate, open [Rust SMI PR #27](https://github.com/tosumitdhaka/trishul-smi-rust/pull/27) at `12d8ed51871b58940cbe2d86f0f5fbab34ecc3c9` remains unreleased, with version 0.1.2 unchanged. Its bounded parser work covers supported zero-length OCTET STRING defaults and scoped notification descriptor/member checks. Rust uses its own `compiled-rust/` schema 3, Python `compiled-python/` schema 4. Both retain portable JSON IR 1.1; native parsed caches are not interchange formats.

The separate normalized fixture matrix covered 53 configurations × two modes × four installed package variants (424 compiler invocations and 496 parses). Final Python/Rust matched complete source-acceptance rows in 91/106 cases and complete module status/output sets in 90/106; all 72 shared emitted modules matched the tested common name/class/numeric OID/syntax/INDEX/AUGMENTS/member projection. Mixed native-cache tests covered 20 fresh invocations. Raw notification metadata, arbitrary imported custom textual conventions, other legacy grammar differences and missing-dependency/partial-output contracts remain outside that equivalence claim. This is limited representation parity, not universal IR, parser, API or performance equivalence.

Rust's exact [CI run 52767765251](https://github.com/tosumitdhaka/trishul-smi-rust/actions/runs/52767765251) finished 11/12 successful; the [macOS job](https://github.com/tosumitdhaka/trishul-smi-rust/actions/runs/52767765251/job/163324427897) cancelled with zero recorded steps. The overall run is failure, and the missing macOS result is not a test assertion failure or pass. Neither repository's release gate is cleared. No SNMP runtime change is implied.

## Release gate

Actual C local gate 7/7: 1,504 tests passed, one skipped, 95.37% coverage; Ruff format/lint, mypy, distribution build, wheel duplicate check and clean installed-wheel offline smoke. [Hosted CI run 52764766635](https://github.com/tosumitdhaka/trishul-smi/actions/runs/52764766635), attempt 1, 8/9 successful: Linux Python 3.10–3.13, Windows Python 3.12 and static checks passed. [macOS 3.12](https://github.com/tosumitdhaka/trishul-smi/actions/runs/52764766635/job/163314366336) cancelled with zero recorded steps; no test outcome. The workflow's overall conclusion is failure. Exact required CI remains uncleared.

Correctness is independently classified GO, not release clearance. The alternate runner produced no candidate comparison; stable controlled final-candidate performance and complete hosted CI remain outstanding. No merge, tag, package publication or automatic broader issue closure is authorized by this report.
