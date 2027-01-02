# Benchmarks & Performance Reference

This document records the v0.6.4 release validation, earlier v0.6.3 candidate evidence and the historical **real-world 4,822-MIB LibreNMS corpus benchmark** (`trishul-smi 0.6.1` vs `pysmi 2.0.1`) and **synthetic corpus benchmarks** (`trishul-smi v0.5.5`, `trishul-smi v0.5.4`, and `pysmi 2.0.0`), along with the stage profiling baseline, the `v0.5.5` optimization breakdown, and concrete levers for future work.

---

## v0.6.4 vs v0.6.3: release validation

The [formatter patch](https://github.com/tosumitdhaka/trishul-smi/releases/tag/v0.6.4) was tested against [v0.6.3](https://github.com/tosumitdhaka/trishul-smi/releases/tag/v0.6.3). It did not change the parser, bundle IR or native cache schema.

| [Pinned LibreNMS corpus](https://github.com/tosumitdhaka/trishul-smi/actions/runs/53279967828) | v0.6.3 accepted / rejected | v0.6.4 accepted / rejected |
|---|---:|---:|
| Strict | 4,177 / 643 | 4,177 / 643 |
| Permissive | 4,602 / 218 | 4,602 / 218 |

Each version attempted the same 4,820 direct targets in each mode: **19,280 outcomes**, with no target changing status. Canonical bundle contents matched after accounting for the producer version. All 20 paired lookup cases using the released Python SNMP consumer returned the same results. These checks do not establish that every vendor MIB compiles or that third-party plugins produce identical output.

The [full benchmark](https://github.com/tosumitdhaka/trishul-smi/actions/runs/53296063877) compared source-built wheels from v0.6.3 (`dd82e3d`) and the v0.6.4 release candidate (`5148fc3`) on one Ubuntu 24.04 hosted VM with CPython 3.12.16. It completed **108/108 triplets** (two baseline runs and one candidate per triplet). All **28 primary checks** passed across seven workloads: native wall time, native CPU time, whole-process wall time and peak RSS. Two additional workloads were descriptive only. Paired native wall-time estimates across primary workloads ranged from −0.05% to +0.80%. No speedup is claimed; these results apply only to the measured workloads. They do not replace earlier HOLD results.

## v0.6.2 vs v0.6.3 candidate — release evidence (2026-12-30)

**Disposition: correctness GO; performance HOLD.** The measured code is the
frozen Python v0.6.3 runtime candidate, not a published release. The full
correctness comparison was independently classified with no unresolved
differences. The timed comparison stopped at the original 7,200-second
deadline with one material guard failure and an incomplete final panel.
This result does not establish an overall speedup, absence of regressions,
or a cause of the observed slowdown.

### Provenance and parity contract

| Item | Fixed measurement input |
|---|---|
| A — published v0.6.2 | Tag commit `ba19baf6814e4ab5d853ad161c8abfc10cf50baf`; PyPI wheel SHA-256 `8a23813252c3af4c08ec3ddc66c3f70e4914f076dc6694555fe776f865b34338` |
| B — v0.6.3 runtime candidate | [Commit `0c7c4511058ab11709e4ebe4edc98a8eeedf4d53`](https://github.com/tosumitdhaka/trishul-smi/commit/0c7c4511058ab11709e4ebe4edc98a8eeedf4d53), tree `5cbcac3ade21db4dcac66d0eaeec731f4d842ff7`; clean wheel build SHA-256 `ad1db07e48d4999d99cc0ec18a1a9febae37ffe18d09f2586cfc619cbfacb9bf` |
| Build provenance | CPython 3.12.16; `python -m build --wheel --no-isolation`, build 1.6.1, Hatchling 1.33.0, `SOURCE_DATE_EPOCH=1798626635`; builder dependency versions and runtime dependency wheel hashes in evidence JSON |
| Host | Linux 6.18.64 x86_64, AMD EPYC 7763, process affinity CPUs 0–1 (9 available), ext4; each child capped at 4 GiB virtual address space (`RLIMIT_AS`); cgroup CPU/memory quotas not observable; no exclusive host claimed |
| Corpus | [LibreNMS `511b1b61a75a7b485be817f888434a9ac23a628b`](https://github.com/librenms/librenms/tree/511b1b61a75a7b485be817f888434a9ac23a628b/mibs), 4,984 files in 418 reader directories, 4,822 distinct filename stems, 4,820 size-eligible direct targets and 364,152,375 eligible source bytes |
| Exclusions | `AX-SMC-MIB`, `METASWITCH-MIB`: over the existing 10 MiB direct input size limit; excluded identically |
| Corpus / fixtures | Archive SHA-256 `9cd6b8b9e24fec81396c8d857350b83b4185062d053f3426cbcafedd34415f68`; input-manifest SHA-256 `e1cf72bf236d437afddcc8885e692c8eeca77e6baf2843ab376115931b1c2b45`; synthetic-manifest SHA-256 `7158d9764b290036eb3794c4414578e464b4f0d54d0db5d4b61cf5008191a176` |

Both packages ran from separate installed environments outside their source
checkouts, with identical dependency wheel bytes (all 22 hashes recorded in
the evidence JSON). Only local FileReader inputs were used; no CLI online
flags; API IP connect/lookup audited; no independent OS network namespace
was available. OS page cache was not dropped. The tested output schema is
JSON IR 1.1 in both arms. Compiled caches are version-native (A schema 2,
B schema 3); no cross-version cache reuse in timing. The separate upgrade
test checked source-present rebuild and source-missing rejection of older
schema-2 entries even with TTL=0, current native warm/offline reuse, and
strict rejection of permissive-only offline cache entries.

### Full correctness comparison

Ten deterministic 500-target chunks per mode and version (last chunk 320),
40 completed arms, 19,280 direct request outcomes including cache hits.
These attempted-corpus counts are **correctness**, not same-work performance
ratios: acceptance rules changed.

| Mode | A successful (compiled + cached) | B successful (compiled + cached) | A failed | B failed | Expected change |
|---|---:|---:|---:|---:|---|
| Strict | 4,183 (3,962 + 221) | 4,177 (3,957 + 220) | 637 | 643 | −6 |
| Permissive | 4,596 (4,364 + 232) | 4,599 (4,367 + 232) | 224 | 221 | +3 |

All changes were classified; no held/unmapped cases. Strict loses four
direct malformed-input successes due to #105 and two dependent requests
whose imported module is now rejected. Permissive gains ENLOGIC-PDU-MIB,
MOXA-EDSG512E-MIB and MOXA-EDSG516E-MIB due to the #100 notification bucket,
retaining names, members and numeric trap OIDs. New #105 warnings are
source-located, retained on native cache hits, and reflected by manifest
warning counts. Certain previously failed inputs still fail, with the
diagnostic potentially advancing to another invalid construct. The
established collision policy is retained: the ENLOGIC rescue removes 374
now-ambiguous reverse-index keys and adds 72 unique keys; the two MOXA
rescues add 1,346 unique index entries with no old mapping removed or
changed. The unchanged semantic output and request/alias distinctions
were checked during classification; the full per-chunk findings are in
the evidence file.

No absolute OID numeric changes attributable to #80 were observed in this
corpus; it would be incorrect to claim a vendor-corpus rescue from that
fix. A separate untimed directed regression fixture demonstrated the
intended combined behavior: the B permissive candidate retained an
uppercase notification descriptor and resolved SCC-derived leaf and
notification OIDs 1.3.7 and 1.3.8, with warm/offline cached and index/IR
parity. A failed in both modes, and B strict failed as expected for that
notification input.
Independent unit and integration checks separately cover #80 resolvable
and truly cyclic OID chains.

### Same-work timing

The measured scenarios include startup/version/help, direct parse, cold
compile, directory discovery, warm and source-missing native-cache API/CLI
paths, and a deterministic real-vendor cohort. Synthetic fixtures have
1×25, 10×25, 50×50 and 1×500 objects (2, 2, 2 and 50 textual conventions per
module respectively); exact scenarios, input names, pairing order and
fixture hashes are in the evidence file. Seed 621063 selected 64 real
vendor targets from the common identical valid closure, 16 per byte-size
quartile. The eligible population was 4,177 strict and 4,574 permissive;
their intersection was 4,177. Vendor-cohort SHA-256
`911a255d6fd3658b4ed6e1f751ede1b9b5639da06595838e2a0cad790ae579ab`.
A fresh grouped gate and each completed pair checked actual expected
result/cache states and exact normalized artifacts. Changed or unequal
work was excluded. Tracing was used for correctness, not timing.

Balanced fresh process pairs used predetermined AB/BA order. Report
separate absolute medians and paired median B/A ratios (time >1 slower,
RSS >1 higher), with fixed-seed 4,000-draw paired bootstrap heuristic 95%
intervals, not universal confidence or tail percentiles. The time guard
is B/A ≤ 1/0.95 (5% reciprocal throughput-loss limit); RSS guard ≤1.10.
An upper interval bound within threshold passes; a lower bound above
threshold is a material failure; a straddling interval is inconclusive.
Wall includes interpreter startup, work and result serialization. The
native API compilation clock surrounds `asyncio.run(MibCompiler.compile(...))`;
parse-only sums `parser.parse` time. CPU and Linux `wait4` highwater are per
waited child. All valid outliers retained, no repeat-to-green.

**Observed:** 35/36 complete panels; 372 verified pairs in complete panels,
plus five verified pairs in the unfinished permissive vendor panel
(377 actual pairs total of 384 planned). Four complete panels passed the
paired guard, 30 were inconclusive, one was a material guard failure. The
final permissive vendor B arm in pair 6 was interrupted by the original
deadline (21.239 s elapsed, return code −9); its A arm never launched.
No completed-panel ratio or gate is assigned to those five partial-panel
pairs.

Selected measured rows (absolute medians of each arm are not themselves the
paired-ratio estimator):

| Scenario / metric | Pairs | A median | B median | Median paired B/A [heuristic 95% interval] | Guard |
|---|---:|---:|---:|---|---|
| API offline permissive — compile-call time | 12 | 7.536 ms | 8.607 ms | 1.22649 [1.12686, 1.36605] | **Material HOLD** |
| API offline permissive — whole-child wall | 12 | 297.257 ms | 333.683 ms | 1.18672 [0.96740, 1.30922] | Inconclusive |
| CLI offline permissive — whole-child wall | 12 | 445.060 ms | 414.419 ms | 0.92560 [0.88560, 1.03784] | Pass |
| Real-vendor strict, 64 direct targets — compile-call time | 12 | 18.614 s | 19.922 s | 1.00874 [0.94459, 1.13318] | Inconclusive |
| Real-vendor strict — whole-child wall | 12 | 18.976 s | 20.356 s | 1.01508 [0.94362, 1.10541] | Inconclusive |
| Real-vendor strict — wait4 peak RSS | 12 | 137,086,976 B | 136,675,328 B | 1.00149 [0.99145, 1.00451] | Pass |

The offline permissive inner API result is +22.65% paired elapsed time
(−18.47% reciprocal throughput); 10/12 pairs exceeded the time threshold.
Its whole-child wall interval includes 1 and crosses the guard; the CLI
offline permissive guard passed but is not evidence against the separately
measured inner call. The small absolute workload and noisy pairs do not
establish cause. Same-work outliers include 84.13/5.55 ms (offline strict)
and 343.20/7.42 ms (warm permissive), illustrating the importance of
timing variation.

Memory caveat: 345/372 complete pairs had identical reported wait4 peak
RSS. The highwater for tiny processes may reflect the inherited
fork/pre-exec parent highwater, not their actual post-exec footprint.
The real-vendor strict RSS row is useful above that observed floor; it
does not establish general memory equivalence.

### Data and proposed next diagnostic

[Normalized benchmark evidence JSON](data/trishul-smi-v063-public-benchmark-evidence.json)
(SHA-256 `152f3ff25b3a363d8562402b4b942565d4e86c4386618de6cf68676b7bf8dd6e`)
contains the 377 verified raw pairs, 35 complete summary rows, partial
panel and interrupted-child metadata, exact scenario plan, host/dependency
and corpus metadata, and the complete correctness classification. It
retains original proof digests including raw subprocess receipts
`98772a76340a88420f44beadf642931a9dfc2cf9494297d14fcd1ff58f32c5c5`,
summary `edaf530b81a5f40818147840bc32b5ff4708320369018218bafcecf1f3bdc2cc`,
timing provenance `d85d0d08d04dbddf2e0fa4a5edf9376d6ec26ad7b471c0ba1c55d25fc4106924`
and correctness provenance
`2e5baa5532793c22df210dbccacdd8223609de80d3dab5bdc9b057ddc20280a9`.
The normalized file does not contain private execution paths or raw vendor
sources; original receipt digests identify the exact measured source data.
Independent audit recalculated all completed-panel summaries, matched all
377 valid pairs to the planned order, and found no summary discrepancy.

**Proposed follow-up, pending a separate decision (not executed):**
First distinguish environmental timing noise from candidate code changes
on a stable isolated runner with two exclusive pinned CPUs, observable
cgroup limits and load logging. Predeclare fixed pair counts, AB/BA order,
A/A same-build noise controls, exact A/B wheels and the existing guard
thresholds; retain every outlier, with no rerun-to-green. Add 100–500-MIB
acyclic and genuine SCC fixtures alongside the existing tiny control,
strict/permissive native-cache and offline paths, validating exact outputs
on each arm. Measure post-exec VmHWM (or isolated process RSS) rather than
inherited highwater. Profile cache read/decode, OID resolution, JSON
serialization/atomic writes and setup/teardown separately with per-stage
wall and CPU clocks. Candidate hypotheses to test, not findings, include
schema-3 native-cache decode/read, alias/cycle-hint fast-path overhead
(including the empty-cycle hint), parser-warning handling, output writes
and `asyncio.run` setup/teardown. Optional code-only ablation variants
must be isolated from the release branch, use identical runtime dependencies
and be compared on the same valid work. The inner compile-call metric is
aggregate: attributing it solely to #80 or to a single subsystem is not
supported by this run.

The performance gate remains HOLD. No aggregate speedup, regression-free
claim, retry, merge, tag, or publication is inferred from this evidence.

---

## Real-World LibreNMS Corpus Benchmark (`v0.6.1` vs `pysmi 2.0.1`, 4,822 MIBs)

### Environment, Corpus & Parity Contract

- **Environment**: Debian GNU/Linux 12 (`Linux 6.12.105+ x86_64`), Intel Xeon Platinum 8481C (2 vCPUs), 7.8 GiB RAM, Python `3.11.2`, `trishul-smi 0.6.1`, `pysmi 2.0.1`.
- **Corpus**: `librenms/librenms` @ `511b1b61a75a7b485be817f888434a9ac23a628b` (`2026-12-11`) — **418 directories** (`mibs/` + 417 vendor subdirectories), 4,984 total files → 4,984 valid MIBs → **4,822 unique deduplicated target MIBs** (162 duplicate stems).
- **Parity Contract**: 100% offline (local `FileReader` only), cold empty cache and output directory, JSON output, `texts=ON` (`no_texts=False` / `genTexts=True`).

### Python API POV (Full 4,822 MIBs)

Executed across 10 deterministic 500-MIB chunks with cache and output directory reuse across chunks:

| Compiler | Wall Time | Throughput | Per-OK Latency | Peak RSS | Compiled OK | Failed | Speedup vs `pysmi 2.0.1` |
|---|---:|---:|---:|---:|---:|---:|---:|
| `trishul-smi 0.6.1` (strict) | **502.09 s** | **9.60 MIBs/s** | **120.0 ms/OK** | 2,366.6 MB | **4,185 (86.79%)** | 637 (13.21%) | **1.25×** wall / **1.29×** per-OK |
| `trishul-smi 0.6.1` (`--permissive`) | 654.21 s | 7.37 MIBs/s | **142.3 ms/OK** | 3,503.9 MB | **4,598 (95.35%)** | **224 (4.65%)** | 0.96× wall / **1.09×** per-OK |
| `pysmi 2.0.1` | 627.52 s | 7.68 MIBs/s | 155.0 ms/OK | **551.2 MB** | 4,048 (83.95%) | 774 (16.05%) | 1.00× baseline |

### CLI POV (First 1,000 Deterministic LibreNMS MIBs)

Single cold offline invocation over the first 1,000 deterministic LibreNMS MIBs (excluding the 2 >10 MB MIBs):

```bash
# trishul-smi 0.6.1 (strict)
tsmi compile <1000_MIBS...> --mib-dir <dir1> ... --cache-dir <empty_cache> -o <empty_out>

# trishul-smi 0.6.1 (permissive)
tsmi compile <1000_MIBS...> --mib-dir <dir1> ... --permissive --cache-dir <empty_cache> -o <empty_out>

# pysmi 2.0.1 (true offline parity via empty local borrower)
mibdump --mib-source=file://<dir1> ... --mib-borrower=file://<empty_dir> --destination-format=json --destination-directory=<empty_out> --generate-mib-texts <1000_MIBS...>
```

| CLI Invocation | Wall Time | Throughput | Peak RSS | JSONs Emitted | Speedup vs `mibdump` |
|---|---:|---:|---:|---:|---:|
| `tsmi compile` (strict) | **49.91 s** | **20.04 MIBs/s** | 858.8 MB | **920** | **1.94×** |
| `tsmi compile --permissive` | **85.52 s** | **11.69 MIBs/s** | 1,696.6 MB | **948** | **1.13×** |
| `mibdump` (`pysmi 2.0.1`) | 96.59 s | 10.35 MIBs/s | **476.7 MB** | 880 | 1.00× baseline |

### Coverage, Overlap & Output Quality (Full 4,822 MIBs)

- **Permissive rescue**: `--permissive` rescues **+413 MIBs** (`4,185 → 4,598`) with **0 regressions**, delivering **+550 more compiled MIBs** than `pysmi 2.0.1` (`4,598` vs `4,048`).

#### 2×2 Overlap: `trishul-smi 0.6.1` (strict) vs `pysmi 2.0.1`

| Outcome | Count | Share |
|---|---:|---:|
| Both OK | 3,893 | 80.73% |
| `trishul-smi` strict only | 292 | 6.06% |
| `pysmi 2.0.1` only | 155 | 3.21% |
| Both failed | 482 | 10.00% |

#### 2×2 Overlap: `trishul-smi 0.6.1` (`--permissive`) vs `pysmi 2.0.1`

| Outcome | Count | Share |
|---|---:|---:|
| Both OK | 3,973 | 82.39% |
| `trishul-smi --permissive` only | **625** | **12.96%** |
| `pysmi 2.0.1` only | **75** | **1.56%** |
| Both failed | 149 | 3.09% |

#### Output Quality Verification

| Compiler | Emitted JSON Files | Valid JSON | Non-Empty OID/Object Definitions | Provenance & Warnings |
|---|---:|---:|---:|---|
| `trishul-smi 0.6.1` (strict) | 4,185 | 100% | 99.4%–99.6% | Strict JSON IR v1.1 (no provenance fields) |
| `trishul-smi 0.6.1` (`--permissive`) | 4,598 | 100% | 99.4%–99.6% | `compile_mode: "permissive"` on all 4,598 files; 9,073 structured warnings across 190 vendor MIBs |
| `pysmi 2.0.1` | 4,044 (+4 untouched stub base MIBs) | 100% | 99.4%–99.6% | PySMI JSON output |

### Categorized Failure Breakdown (Full 4,822 MIBs)

#### `trishul-smi 0.6.1` — strict (637 failures)

| Failure Category | Count | Representative MIBs |
|---|---:|---|
| Missing / unresolved transitive imports | 342 | `ADIC-MANAGEMENT-MIB`, `AH-SYSTEM-MIB` |
| Syntax / parse errors | 293 | `A10-AX-MIB` (trailing comma), `A4400-RTM-MIB` (SMIv2 `STATUS current` in SMIv1), `ADIC-INTELLIGENT-STORAGE-MIB` (uppercase enum label) |
| >10 MB size limit | 2 | `AX-SMC-MIB` (11.19 MB), `METASWITCH-MIB` (45.73 MB) |

#### `trishul-smi 0.6.1` — `--permissive` (224 failures)

| Failure Category | Count | Representative MIBs |
|---|---:|---|
| Syntax / parse errors | 146 | `A4400-RTM-MIB` (SMIv2 `STATUS current` in SMIv1), `AH-SMI-MIB` (missing enum comma), `AH_TRAP_MIB` (underscores) |
| Missing / unresolved transitive imports | 76 | `AH-SYSTEM-MIB`, `APRISAXE-MIB-4RF` |
| >10 MB size limit | 2 | `AX-SMC-MIB` (11.19 MB), `METASWITCH-MIB` (45.73 MB) |

#### `pysmi 2.0.1` (774 failures)

| Failure Category | Count | Representative MIBs |
|---|---:|---|
| Missing transitive imports | 357 | `AX7700R-TRAP`, `AX7800R-TRAP` |
| Syntax / grammar errors | 195 | `RFC-1212`, `AH_TRAP_MIB`, `APRISAXE-TC-4RF` |
| Unknown parent OID | 110 | `ALGPWR-PDU-MIB`, `LSI-MegaRAID-SAS-MIB` |
| Duplicate symbols | 51 | `AtiEdgeSwitch-MIB`, `DEV-ID-MIB` |
| Missing imported symbols | 46 | `ARRIS-D5-DVB-PSIG-MIB` |
| Other semantic / codegen errors | 6 | — |
| Not returned (case / name mismatch) | 4 | `Juniper-Experiment` |
| Lexer errors | 3 | `AC-CONTROL-MIB` |
| >10 MB size limit | 2 | `AX-SMC-MIB` (11.19 MB), `METASWITCH-MIB` (45.73 MB) |

### Engineering Trade-Offs & Notes

- **Peak RSS memory profile**: `pysmi 2.0.1` is significantly leaner in memory (**551.2 MB** API / **476.7 MB** CLI) because it drops parse trees after codegen. `trishul-smi 0.6.1` retains the active batch's parsed dataclass ASTs in memory (**2,366.6 MB** strict / **3,503.9 MB** permissive across 500-MIB chunks; a single-shot 4,822-MIB batch exceeds 7.8 GiB RAM). For multi-thousand-MIB corpora on constrained hosts, chunking into 500-MIB batches with a shared cache directory keeps RSS bounded.
- **`pysmi`-only cluster (75 MIBs)**: Nearly all 75 MIBs that pass in `pysmi 2.0.1` but fail in `trishul-smi --permissive` cluster into two vendor quirks: SMIv2 `STATUS current` inside SMIv1 modules (`A4400-RTM-MIB`, `PNETMOD-MIB`, `ROOMALERT3E-MIB`) and missing commas between enumeration entries (`AH-SMI-MIB`, `E7-TC`, `NMS-CHASSIS`).
- **10 MB default size limit**: Both compilers enforce a 10 MB default MIB size limit (`AX-SMC-MIB` at 11.19 MB and `METASWITCH-MIB` at 45.73 MB). In `trishul-smi 0.6.1`, `MibSizeLimitError` propagates out of a batch `compile()` call unless oversized files are excluded or `--max-mib-size` is raised.

---

## 1. Methodology & Fairness Contract

Every synthetic benchmark measurement below adheres to a strict fairness contract:

- **Statistics**: **5-run medians** per workload to eliminate single-run jitter while preserving realistic variance.
- **Process isolation**: Each target runs inside an **isolated virtualenv** with `PYTHONPATH` unset so no editable source paths or stray site-packages leak across implementations.
- **100% offline**: All MIB resolution reads strictly from local disk fixtures; network access is disabled for both compilers.
- **Identical 4 corpora**: Both compilers compile the exact same 4 synthetic SMIv2 MIB corpora:
  - **Small**: `1` MIB — `25` `OBJECT-TYPE`s + `2` `TEXTUAL-CONVENTION`s + `1` `NOTIFICATION-TYPE`.
  - **Medium**: `10` MIBs — `250` `OBJECT-TYPE`s + `20` `TEXTUAL-CONVENTION`s.
  - **Large**: `50` MIBs — `2,500` `OBJECT-TYPE`s + `100` `TEXTUAL-CONVENTION`s.
  - **Heavy Single**: `1` MIB — `500` `OBJECT-TYPE`s + `50` `TEXTUAL-CONVENTION`s.
- **Symmetric text parity**: Every compilation benchmark is measured in both **`texts=ON`** (full `DESCRIPTION` / `REFERENCE` text emission) and **`texts=OFF`** (`--no-texts` / `genTexts=False`) modes.
- **Symmetric CLI invocation**: Explicit MIB names are passed to both CLIs, with `stdout` and `stderr` redirected to `subprocess.DEVNULL` so terminal rendering speed does not skew compile timings.
- **Correctness gate**: **100% compiled module count verification** is asserted on every run before timings are recorded.

---

## 2. Benchmark Results (`v0.5.5` vs `v0.5.4` vs `pysmi 2.0.0`)

### 2.1 CLI Startup Latency & Peak RSS

| Command | `v0.5.5` | `v0.5.4` | `pysmi 2.0.0` | Speedup vs `v0.5.4` | Speedup vs `pysmi` | RSS Delta vs `pysmi` |
|---|---:|---:|---:|---:|---:|---:|
| `--help` | **60.3 ms** (16.0 MB) | 151.2 ms (30.9 MB) | 135.2 ms (30.9 MB) | **2.51×** | **2.24×** | **-48%** |
| `--version` | **77.3 ms** (18.3 MB) | 119.1 ms (27.0 MB) | 135.8 ms (31.1 MB) | **1.54×** | **1.76×** | **-41%** |

### 2.2 Python API (`texts=ON`, median ms)

| Workload | `v0.5.5` (ms) | `v0.5.4` (ms) | `pysmi 2.0.0` (ms) | vs `v0.5.4` | vs `pysmi 2.0.0` |
|---|---:|---:|---:|---:|---:|
| Cold Small (1 MIB) | **30.7** | 158.4 | 215.3 | 5.16× | **7.02×** |
| Warm Small | **4.2** | 6.4 | 8.2 | 1.52× | **1.95×** |
| Cold Medium (10 MIBs) | **51.9** | 386.5 | 267.3 | 7.44× | **5.15×** |
| Warm Medium | **30.5** | 59.8 | 52.0 | 1.96× | **1.70×** |
| Warm Disk Cache Medium | **8.0** | 8.9 | 33.3 | 1.11× | **4.14×** |
| Cold Large (50 MIBs) | **263.7** | 881.3 | 618.3 | 3.34× | **2.34×** |
| Warm Large (50 MIBs) | **244.8** | 561.4 | 403.6 | 2.29× | **1.65×** |
| Warm Disk Cache Large (50 MIBs) | **42.7** | 46.4 | 294.1 | 1.09× | **6.89×** |
| Cold Heavy Single (500 objs) | **68.6** | 233.2 | 288.0 | 3.40× | **4.20×** |
| Warm Heavy Single | **47.2** | 90.1 | 73.4 | 1.91× | **1.56×** |

### 2.3 Python API (`texts=OFF`, median ms)

| Workload | `v0.5.5` (ms) | `v0.5.4` (ms) | `pysmi 2.0.0` (ms) | vs `v0.5.4` | vs `pysmi 2.0.0` |
|---|---:|---:|---:|---:|---:|
| Cold Small | **31.6** | 162.1 | 232.4 | 5.13× | **7.36×** |
| Warm Small | **4.3** | 6.9 | 8.4 | 1.59× | **1.94×** |
| Cold Medium | **52.2** | 392.0 | 255.3 | 7.51× | **4.89×** |
| Warm Medium | **31.4** | 65.2 | 52.6 | 2.07× | **1.67×** |
| Warm Disk Cache Medium | **8.3** | 8.1 | 32.7 | 0.98× | **3.93×** |
| Cold Large | **265.0** | 889.4 | 628.2 | 3.36× | **2.37×** |
| Warm Large | **232.5** | 494.2 | 425.4 | 2.13× | **1.83×** |
| Warm Disk Cache Large | **47.8** | 52.0 | 301.6 | 1.09× | **6.31×** |
| Cold Heavy Single | **73.0** | 239.0 | 281.8 | 3.28× | **3.86×** |
| Warm Heavy Single | **47.0** | 88.2 | 67.6 | 1.88× | **1.44×** |

### 2.4 CLI End-to-End (`texts=ON`, median ms)

| Workload | `v0.5.5` (ms) | `v0.5.4` (ms) | `pysmi 2.0.0` (ms) | vs `v0.5.4` | vs `pysmi 2.0.0` |
|---|---:|---:|---:|---:|---:|
| Cold Small | **256.5** | 365.3 | 357.2 | 1.42× | **1.39×** |
| Cold Medium | **288.4** | 630.2 | 411.8 | 2.19× | **1.43×** |
| Warm-Cache Medium | **213.9** | 218.3 | 384.9 | 1.02× | **1.80×** |
| Cold Large (50 MIBs) | **510.1** | 1127.0 | 806.3 | 2.21× | **1.58×** |
| Warm-Cache Large (50 MIBs) | **265.0** | 274.7 | 660.7 | 1.04× | **2.49×** |
| Cold Heavy Single | **322.5** | 490.3 | 449.9 | 1.52× | **1.40×** |
| Incremental 1-File Edit (50 MIBs) | **339.9** | 466.4 | 697.8 | 1.37× | **2.05×** |

### 2.5 CLI End-to-End (`texts=OFF`, median ms)

| Workload | `v0.5.5` (ms) | `v0.5.4` (ms) | `pysmi 2.0.0` (ms) | vs `v0.5.4` | vs `pysmi 2.0.0` |
|---|---:|---:|---:|---:|---:|
| Cold Small | **277.8** | 408.2 | 349.4 | 1.47× | **1.26×** |
| Cold Medium | **268.8** | 553.9 | 390.3 | 2.06× | **1.45×** |
| Warm-Cache Medium | **250.3** | 218.1 | 431.6 | 0.87× | **1.72×** |
| Cold Large (50 MIBs) | **524.1** | 1110.3 | 788.9 | 2.12× | **1.51×** |
| Warm-Cache Large (50 MIBs) | **291.2** | 307.2 | 671.2 | 1.05× | **2.30×** |
| Cold Heavy Single | **313.6** | 499.1 | 468.9 | 1.59× | **1.49×** |

---

## 3. Stage Profiling Baseline & `v0.5.5` Optimization Breakdown

### 3.1 `v0.5.4` Stage Profile (50-MIB Large Corpus)

Before `v0.5.5`, profiling the 50-MIB corpus showed where wall-clock time was spent:

| Pipeline Stage | Share of Compile Time (`v0.5.4`) |
|---|---:|
| Lark parse | **74.0%** |
| `MibTransformer` | **13.9%** |
| Preprocessor | **8.0%** |
| `JsonFormatter` | **3.6%** |
| `resolve_oids` | **0.5%** |

Parsing and AST transformation together accounted for **87.9%** of total compilation time, while CLI startup latency was dominated by eager imports (`rich`, `asyncio`, `ssl`, and package-level re-exports).

### 3.2 `v0.5.5` Optimizations Shipped

1. **Parser, LALR Disk Cache & Formatter Pipeline (PR #61)**:
   - **Keyed LALR disk cache**: Cached compiled Lark LALR tables on disk keyed by Python version, Lark version, and grammar content hash, protected by `_LARK_CACHE_LOCK` with corrupt-cache self-healing — cutting cold parser initialization dramatically.
   - **Inline LALR `MibTransformer`**: Passed `transformer=` directly into `Lark(...)` (with `reset()` in `finally`), switched to named keyword terminals, and set `propagate_positions=False`, eliminating intermediate parse-tree allocation and `@v_args(meta=True)` overhead.
   - **Single-pass preprocessing**: Replaced multi-pass character scanning with single-pass regex masking (`_mask_quotes_and_comments`) and added a `"MACRO"` fast-path to skip macro stripping when absent.
   - **Batched wave parsing**: Dispatched each resolver wave as a single `_parse_wave_batch` job off-loop on `_PARSE_EXECUTOR`, eliminating per-module thread-pool scheduling overhead.
   - **`JsonFormatter` hot-path cleanup**: Cached cross-module import maps and streamlined `_compact_int_arrays`.

2. **CLI Startup Latency & RSS Reduction (PR #62)**:
   - **`_LazyConsole` proxy**: Deferred `rich.console.Console` instantiation and imports until styled output is actually emitted.
   - **Lean Typer configuration**: Set `rich_markup_mode=None` and `pretty_exceptions_enable=False` so `--help` and `--version` never pull in `rich`.
   - **Deferred stdlib & package imports**: Deferred `asyncio`, `signal`, and `importlib.metadata` in `trishul_smi/cli/main.py`, and extended PEP 562 lazy exports in `trishul_smi/__init__.py` to `CompilerConfig`, `CompileResult`, `FileReader`, and `ZipReader`.

### 3.3 Why `lark.tools.standalone` Was Rejected

During PR #61 evaluation, pre-generating standalone Lark parser modules via `lark.tools.standalone` was benchmarked against Lark's native keyed disk cache and rejected:

- **Slower cold load**: Standalone parser import took **107.2 ms** vs **90.4 ms** for the native LALR disk cache.
- **Repository & wheel bloat**: Added roughly **~285 KB** of generated Python source to maintain and ship.
- **Class incompatibility**: Standalone-generated `Token`/`Tree`/`Transformer` classes are distinct from `lark`'s standard runtime classes, creating type and interoperability friction across the codebase.

---

## 4. Future Optimization Reference (`v0.6+`)

With `v0.5.5` eliminating the major Python-level overhead (eager imports, intermediate parse trees, multi-pass preprocessing, and uncached LALR table generation), the remaining bottlenecks suggest clear next levers for `v0.6+`:

1. **Native / Compiled Lexer & Parser (500+ MIB Corpora)**:
   - Pure-Python LALR parsing remains the primary CPU cost on large cold runs (`~245 ms` warm for 50 MIBs). If workloads grow to 500–2,000+ MIB vendor bundles, an optional Rust (PyO3) or Cython lexer/parser backend behind the existing `SmiParser` interface can deliver an additional order-of-magnitude reduction while keeping the pure-Python fallback intact.
2. **Parallel Scaling Under Free-Threaded Python (`3.13t+`) vs Multiprocessing**:
   - Because parsing is CPU-bound, `_PARSE_EXECUTOR` thread-pool waves are GIL-limited on standard CPython. Evaluating free-threaded Python (`3.13t` / `3.14t`) — or an opt-in process pool for large cold waves (> 100 MIBs) where IPC cost amortizes — can unlock multi-core scaling without hurting small/medium latency.
3. **Zero-Framework Fast Path for Ultra-Fast CLI Subcommands**:
   - `tsmi --help` (`60.3 ms`) and `tsmi --version` (`77.3 ms`) are now mostly bounded by `typer` / `click` import time. Dispatching trivial flags (`-V`, `--version`) in the entry-point shim before importing `typer` could drop `--version` below `35 ms` and `12 MB` RSS.
4. **Regression-Tracking Guidance**:
   - Always run benchmarks in a fresh isolated virtualenv (`PYTHONPATH` unset, offline) using 5-run medians across all 4 corpora with both `texts=ON` and `texts=OFF`.
   - Assert 100% compiled module count parity and track `tests/test_cli_startup.py` import-isolation assertions so new dependencies do not silently regress CLI startup latency or peak RSS.

---

## 5. Issues #88–#98 Optimization A/B/C Snapshot

Measured in an isolated offline Python 3.11.2 sandbox using a synthetic 500-object SMIv2 MIB (`BENCH-MIB`), 5-run medians (3-run median for `_attach_locations`), comparing (A) clean `main` baseline, (B) this PR branch, and (C) `pysmi 1.4.3` (`SmiV2Parser` AST-only parse — no OID resolution or JSON emission; not an apples-to-apples full-pipeline comparison).

| Workload | Baseline (A) | PR Branch (B) | Speedup / Delta | `pysmi 1.4.3` (C, AST only) |
| --- | ---: | ---: | ---: | ---: |
| `_attach_locations` (500 findings) | 50.05 ms | **10.53 ms** | **4.75× faster** | N/A |
| `topological_sort_with_cycles` (900-node cycle) | 1.62 ms | **1.52 ms** | **1.07× faster** | N/A |
| `MibObject` RAM (10,000 instances, `slots=True`) | 4.44 MB | **3.91 MB** | **11.9% smaller** | N/A |
| Full parse + indented JSON emit (500 objects) | 42.23 ms | 45.78 ms | 0.92× | 25.68 ms (AST only) |
| JSON payload size (indented vs `compact=True`) | 164,635 B | **118,904 B** | **27.8% smaller** | N/A |
| Compact JSON serialization time (`compact=True`) | N/A | 0.88 ms | — | N/A |
