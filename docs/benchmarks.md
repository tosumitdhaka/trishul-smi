# Benchmarks & Performance Reference

This document records the apples-to-apples performance benchmarks comparing `trishul-smi v0.5.5`, `trishul-smi v0.5.4`, and `pysmi 2.0.0`, along with the stage profiling baseline, the `v0.5.5` optimization breakdown, and concrete levers for future `v0.6+` work.

`trishul-smi v0.5.5` outperforms `pysmi 2.0.0` across every apples-to-apples metric — CLI startup latency and RSS, Python API (cold, warm, and disk-cached), and CLI end-to-end compilation (cold, warm-cache, and incremental) — under both `texts=ON` and `texts=OFF` parity.

---

## 1. Methodology & Fairness Contract

Every benchmark measurement adheres to a strict fairness contract:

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
