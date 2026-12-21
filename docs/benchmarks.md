# Benchmarks & Performance Reference

This document records both the **real-world 4,822-MIB LibreNMS corpus benchmark** (`trishul-smi 0.6.1` vs `pysmi 2.0.1`) and the **synthetic corpus benchmarks** (`trishul-smi v0.5.5`, `trishul-smi v0.5.4`, and `pysmi 2.0.0`), along with the stage profiling baseline, the `v0.5.5` optimization breakdown, and concrete levers for future work.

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
