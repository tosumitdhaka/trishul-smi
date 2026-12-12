<div align="center">

<h1>trishul-smi</h1>

<p>
  <strong>Fast pure-Python SNMP MIB compiler, validator, linter, and SARIF analyzer</strong><br/>
  Up to 7× faster than PySMI, with permissive vendor mode and versioned JSON IR v1.1 bundles.
</p>

<p>
  <a href="https://pypi.org/project/trishul-smi/"><img src="https://img.shields.io/pypi/v/trishul-smi?style=flat-square" alt="PyPI version" /></a>
  <a href="https://pypistats.org/packages/trishul-smi"><img src="https://img.shields.io/pypi/dm/trishul-smi?style=flat-square&label=downloads" alt="PyPI monthly downloads" /></a>
  <a href="https://pepy.tech/projects/trishul-smi"><img src="https://img.shields.io/pepy/dt/trishul-smi?style=flat-square&label=total%20downloads" alt="Total PyPI downloads" /></a>
  <a href="https://pypi.org/project/trishul-smi/"><img src="https://img.shields.io/pypi/pyversions/trishul-smi?style=flat-square" alt="Python versions" /></a>
  <a href="https://pypi.org/project/trishul-smi/"><img src="https://img.shields.io/pypi/wheel/trishul-smi?style=flat-square" alt="Wheel" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue?style=flat-square" alt="MIT License" /></a>
</p>

<p>
  <a href="https://github.com/tosumitdhaka/trishul-smi/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/tosumitdhaka/trishul-smi/ci.yml?style=flat-square&label=CI" alt="CI" /></a>
  <a href="https://github.com/tosumitdhaka/trishul-smi/stargazers"><img src="https://img.shields.io/github/stars/tosumitdhaka/trishul-smi?style=flat-square" alt="GitHub Stars" /></a>
  <a href="https://github.com/tosumitdhaka/trishul-smi/forks"><img src="https://img.shields.io/github/forks/tosumitdhaka/trishul-smi?style=flat-square" alt="GitHub Forks" /></a>
  <a href="https://github.com/tosumitdhaka/trishul-smi/issues"><img src="https://img.shields.io/github/issues/tosumitdhaka/trishul-smi?style=flat-square" alt="GitHub Issues" /></a>
</p>

<p>
  <a href="#features">Features</a> ·
  <a href="#quick-start">Quick Start</a> ·
  <a href="#cli-commands">CLI</a> ·
  <a href="#benchmarks--pysmi-comparison">Benchmarks</a> ·
  <a href="#rust-alternative-trishul-smi-rust--trishul-ecosystem">Rust Alternative</a> ·
  <a href="#documentation">Docs</a>
</p>

</div>

`trishul-smi` fetches, parses, validates, lints, and compiles SNMP MIB definitions (SMIv1 and SMIv2) into portable **JSON IR v1.1** module files plus optional `manifest.json` and `oid_index.json` bundle sidecars. It resolves transitive imports automatically, caches compiled modules on disk, and ships both a lean CLI and an async Python API with no external SNMP toolchain required.

> [!TIP]
> **Looking for a native Rust implementation?** See [**trishul-smi-rust**](https://github.com/tosumitdhaka/trishul-smi-rust) — a pure-Rust (`#![forbid(unsafe_code)]`) port with drop-in JSON IR v1.1 bundle compatibility and optional PyO3 bindings (`trishul-smi-rs`).

> [!NOTE]
> **Need custom integration, MIB/telemetry workflows, or production deployment support?** Fixed-scope engineering sprints and 48-hour fixes: [trishul-dev.com/hire](https://www.trishul-dev.com/hire)

---

## Features

```mermaid
flowchart LR
  A["Sources (Local / HTTP / ZIP)"] --> B["SMIv1/v2 Parser & Fast Validator"]
  B --> C["Dependency + OID Resolver & SHA-256 Cache"]
  C --> D["JSON IR v1.1 + Sidecars / Lint & SARIF 2.1.0 / Plugins"]
```

### Fast Compiler & JSON IR v1.1 Bundles

- **SMIv1 + SMIv2 auto-detection** — separate Lark grammars with full transitive import closure, Tarjan SCC cycle-tolerant ordering, and absolute numeric OID resolution.
- **Versioned JSON IR v1.1 + deterministic sidecars** — atomic `<Module>.json` artifacts (`schema_version`, `producer_version`, `generated_by`, `generated_at`) with optional `--emit-manifest` (`manifest.json`) and `--emit-oid-index` (`oid_index.json`).
- **Fingerprinted disk cache & reproducibility** — SHA-256 content-fingerprinted cache with atomic writes, `--reproducible` byte-identical artifacts, and `tsmi convert FILE.py` reverse conversion (compiled PySNMP `.py` → JSON).

### Fast MIB Validation (`v0.6.1`)

- **Pre-flight `tsmi check` CLI** — validate MIB files or directories without dependency resolution or disk writes using `--fast` (zero-Lark header sniffing), full ASN.1/SMI parse validation, `--permissive`, and `--format text|json`.
- **Lightweight Python validation API** — `is_mib_source`, `is_mib_file`, `validate_mib`, and `ValidationResult` lazily exported from `trishul_smi` to separate non-MIB files from genuine SMI syntax errors.
- **Smart `--mib-dir` auto-discovery** — `tsmi compile -d`, `tsmi lint -d`, and watch mode automatically skip non-MIB files (`README.txt`, `LICENSE.txt`, HTML pages, binaries) while explicit non-MIB requests still fail loudly with actionable hints.

### Real-World Vendor Compatibility

- **Contextual RFC 2578 parse diagnostics** — strict-mode parse errors report exact line/column coordinates, a formatted source excerpt with caret indicator, and actionable RFC 2578 hints.
- **Opt-in `--permissive` mode (`CompilerConfig(permissive=True)`)** — accepts uppercase-initial enum/BITS labels, uppercase `OBJECT-TYPE`/`OBJECT IDENTIFIER`/`MODULE-IDENTITY`/`OBJECT-IDENTITY` descriptors and OID references, and trailing commas in `SEQUENCE` blocks with line-numbered warnings and strict/permissive cache isolation.
- **Permissive JSON provenance (`v0.6.1`)** — permissive compiles record `"compile_mode": "permissive"` and deterministic parser `"warnings"` in `<Module>.json`, plus `"compile_mode"` and `"warning_count"` per module in `manifest.json` (strict compiles remain byte-identical to `v0.6.0`).
- **Vendor grammar coverage** — handles wrapped inline comment continuations, `SNMPv2-PDU` forms, tagged ASN.1 base types, Juniper `ACCESS not-implemented` variations, and lowercase local type references.

### SMIv2 Linting, Auto-Fix & SARIF 2.1.0

- **12 checks across two profiles** — `--profile core` (default, 8 checks including `duplicate-enum-label`) and `--profile strict` (+4 conformance checks: `invalid-named-number-label`, `identifier-length`, `duplicate-enum-value`, `invalid-index-reference`), with `--select`, `--ignore`, and `--fail-level error|all`.
- **Mechanical local auto-remediation** — `--fix` repairs uniquely resolvable type-role `missing-import` and `unused-import` findings atomically in local `--mib-dir` files; `--fix --diff` previews unified diffs without writing.
- **CI & Code Scanning native** — `line`/`column` locations on `LintFinding` and `--format sarif` emitting SARIF 2.1.0 for GitHub Code Scanning.

### Lean CLI, Watch Mode & Extensibility

- **Zero-framework version fast path** — `tsmi --version`, `tsmi -V`, and `tsmi version` run in **17.9 ms / 9.7 MB RSS** without importing `typer`, `click`, or `rich`.
- **Incremental watch mode** — `tsmi compile --watch` debounces edits, recompiles only the changed module and its transitive dependents, and auto-adopts new MIB files added to `--mib-dir`.
- **Pluggable readers & formatters** — composable `FileReader`, `HttpReader`, `ZipReader`, and `ReaderChain`, plus third-party output backends via the `trishul_smi.formatters` entry-point group.

---

## Installation

```bash
pip install trishul-smi
```

Requires **Python ≥ 3.10** on Linux, macOS, or Windows.

Installing the package exposes three equivalent CLI entry points:

- `tsmi`
- `trishul-smi`
- `python -m trishul_smi`

For local development (tests, `mypy`, `ruff`):

```bash
pip install -e ".[dev]"
```

---

## Quick Start

### CLI

```bash
# Compile from a local MIB directory
tsmi compile IF-MIB --mib-dir /usr/share/snmp/mibs

# Fetch from the internet and emit JSON IR v1.1 + bundle sidecars
tsmi compile IF-MIB IP-MIB --online --emit-manifest --emit-oid-index -o ./out

# Compile non-strict vendor MIBs with warnings and JSON provenance
tsmi compile VENDOR-MIB --mib-dir /usr/share/snmp/mibs --permissive

# Fast pre-flight MIB validation (header sniff vs full parse)
tsmi check /usr/share/snmp/mibs --fast
tsmi check /usr/share/snmp/mibs/IF-MIB.txt --permissive --format json

# Run strict SMIv2 lint and emit SARIF 2.1.0 for GitHub Code Scanning
tsmi lint --mib-dir /usr/share/snmp/mibs --profile strict --format sarif > trishul-smi.sarif

# Preview mechanical import fixes without modifying files
tsmi lint --mib-dir /usr/share/snmp/mibs --fix --diff

# Reverse-convert a compiled PySNMP .py MIB to JSON IR
tsmi convert IF_MIB.py -o ./out
```

Contextual RFC 2578 parse diagnostic (strict default):

```text
Failed to parse MIB (smiv2). Line 9, col 9 (token 'Indeterminate').
Hint: Named-number label must start with a lowercase letter (RFC 2578 §7.1.4).
9 |         Indeterminate(2),
  |         ^
```

### Python API

Async compilation with `MibCompiler`:

```python
import asyncio
from pathlib import Path
from trishul_smi import CompilerConfig, FileReader, MibCompiler

async def main() -> None:
    config = CompilerConfig(
        output_dir=Path("./out"),
        emit_manifest=True,
        emit_oid_index=True,
    )
    compiler = MibCompiler(config).add_reader(FileReader("/usr/share/snmp/mibs"))
    results = await compiler.compile("IF-MIB", "IP-MIB")
    for result in results:
        print(result.name, result.status, result.output_paths)

asyncio.run(main())
```

Fast pre-flight validation without resolving dependencies:

```python
from pathlib import Path
from trishul_smi import is_mib_file, validate_mib

path = Path("/usr/share/snmp/mibs/IF-MIB.txt")
if is_mib_file(path):
    res = validate_mib(path, permissive=False)
    print(res.valid, res.module_name, res.dialect, res.warnings)
```

---

## CLI Commands

| Command | Purpose | Key Flags |
|---|---|---|
| `tsmi compile` | Compile SMIv1/SMIv2 MIBs to JSON IR v1.1 | `-d`/`--mib-dir`, `--online`, `-o`/`--output-dir`, `--emit-manifest`, `--emit-oid-index`, `--permissive`, `--reproducible`, `--no-texts`, `--watch` |
| `tsmi check` | Fast pre-flight MIB validation without resolving imports | `--fast`, `--permissive`, `-f`/`--format text\|json` |
| `tsmi lint` | Run 12-rule SMIv2 closure linter & auto-fixer | `-d`/`--mib-dir`, `--profile core\|strict`, `--select`, `--ignore`, `--fail-level error\|all`, `--fix`, `--diff`, `-f`/`--format text\|json\|sarif` |
| `tsmi convert` | Reverse-convert a compiled PySNMP `.py` MIB to JSON | `-o`/`--output-dir`, `--no-texts`, `--reproducible` |
| `tsmi version` | Print `trishul-smi <version>` via zero-framework fast path | Also available as `tsmi --version` / `tsmi -V` |

See the full [CLI Reference](docs/cli.md) for all flags, exit codes, and output examples.

---

## Benchmarks & PySMI Comparison

`trishul-smi v0.6.0` outperforms `pysmi 2.0.0` across every apples-to-apples synthetic metric — CLI startup and memory footprint, Python API (cold, warm, and disk-cached), and end-to-end CLI compilation under offline `texts=ON` parity.

| Workload (5-run median, offline, `texts=ON`) | `trishul-smi v0.6.0` | `pysmi 2.0.0` | Speedup vs PySMI |
|---|---:|---:|---:|
| CLI `--version` (latency / peak RSS) | **17.9 ms** / **9.7 MB** | 135.8 ms / 31.1 MB | **7.59×** (-69% RSS) |
| CLI `--help` (latency / peak RSS) | **61.8 ms** / **15.8 MB** | 135.2 ms / 30.9 MB | **2.19×** (-49% RSS) |
| Python API — Cold Small (1 MIB) | **30.7 ms** | 215.3 ms | **7.02×** |
| Python API — Cold Medium (10 MIBs) | **51.9 ms** | 267.3 ms | **5.15×** |
| Python API — Cold Large (50 MIBs, 2,500 objs) | **260.4 ms** | 618.3 ms | **2.37×** |
| Python API — Warm Large (50 MIBs) | **228.0 ms** | 403.6 ms | **1.77×** |
| Python API — Cached Large (50 MIBs) | **38.0 ms** | 294.1 ms | **7.74×** |
| CLI — Cold Large (50 MIBs) | **490.7 ms** | 806.3 ms | **1.64×** |
| CLI — Warm-Cache Large (50 MIBs) | **266.2 ms** | 660.7 ms | **2.48×** |

### Real-World LibreNMS Corpus (4,822 MIBs — `v0.6.1` vs `pysmi 2.0.1`)

100% offline, cold cache, JSON output with `texts=ON` against `librenms/librenms` (418 vendor directories, 4,822 unique MIBs):

| Workload / Mode | Coverage / Emitted JSONs | Wall Time | Speedup vs `pysmi` | Peak RSS |
|---|---:|---:|---:|---:|
| **API (4,822 MIBs)** — `trishul-smi 0.6.1` (strict) | **4,185 (86.79%)** | **502.09 s** | **1.25×** wall / **1.29×** per-OK | 2,366.6 MB |
| **API (4,822 MIBs)** — `trishul-smi 0.6.1` (`--permissive`) | **4,598 (95.35%)** | 654.21 s | 0.96× wall / **1.09×** per-OK | 3,503.9 MB |
| **API (4,822 MIBs)** — `pysmi 2.0.1` | 4,048 (83.95%) | 627.52 s | 1.00× baseline | **551.2 MB** |
| **CLI (1,000 MIBs)** — `tsmi compile` (strict) | **920 JSONs** | **49.91 s** | **1.94×** | 858.8 MB |
| **CLI (1,000 MIBs)** — `tsmi compile --permissive` | **948 JSONs** | **85.52 s** | **1.13×** | 1,696.6 MB |
| **CLI (1,000 MIBs)** — `mibdump` (`pysmi 2.0.1`) | 880 JSONs | 96.59 s | 1.00× baseline | **476.7 MB** |

- **Coverage & `--permissive` rescue**: `trishul-smi --permissive` compiles **95.35%** of LibreNMS vs **83.95%** for `pysmi 2.0.1` — rescuing **+413** MIBs over strict mode (`0` regressions) and compiling **625** unique MIBs that `pysmi` fails vs **75** `pysmi`-only passes.
- **Failure breakdown**: `trishul-smi --permissive` cuts failures from **774** (`pysmi`) to **224** — remaining misses are 146 vendor syntax quirks (e.g., SMIv2 `STATUS current` in SMIv1, missing enum commas), 76 missing transitive imports, and 2 >10 MB files (`AX-SMC-MIB`, `METASWITCH-MIB`), whereas `pysmi` hits 357 missing imports, 195 syntax errors, 110 unknown parent OIDs, and 51 duplicate symbols.
- **Memory trade-off**: `pysmi` uses less Peak RSS (**551.2 MB** API / **476.7 MB** CLI) because it drops parse trees after codegen, whereas `trishul-smi` holds active batch ASTs in memory (**2,366.6 MB** strict / **3,503.9 MB** permissive on 500-MIB chunks).

See the full [Real-World LibreNMS Corpus Benchmark](docs/benchmarks.md#real-world-librenms-corpus-benchmark-v061-vs-pysmi-201-4822-mibs) in [Benchmarks](docs/benchmarks.md) for methodology, overlap matrices, failure tables, and stage profiling.

---

## Rust Alternative (`trishul-smi-rust`) & Trishul Ecosystem

If you need a standalone native binary, maximum throughput on large MIB corpora, or direct pairing with a Rust SNMP runtime, use [**trishul-smi-rust**](https://github.com/tosumitdhaka/trishul-smi-rust). Choose Python `trishul-smi` when you want zero-build `pip install`, an async Python API, PySNMP `.py` reverse conversion, or Python formatter plugins.

| Dimension | `trishul-smi` (Python) | [`trishul-smi-rust`](https://github.com/tosumitdhaka/trishul-smi-rust) (Rust) |
|---|---|---|
| **Language / Runtime** | Pure Python (≥ 3.10), Lark parser, `asyncio` + `orjson` | Pure Rust, `#![forbid(unsafe_code)]`, hand-written lexer/parser |
| **Distribution / Install** | Published on PyPI (`pip install trishul-smi`) | Rust source repo / crate (not yet on crates.io), with optional PyO3 bindings (`trishul-smi-rs`) |
| **JSON IR Contract** | Emits JSON IR v1.1 + `manifest.json` + `oid_index.json` | Drop-in compatible JSON IR v1.1 + `manifest.json` + `oid_index.json` |
| **Unique Strengths** | Zero-build `pip install`, async Python API, `tsmi convert` (PySNMP `.py` → JSON), `trishul_smi.formatters` plugin entry points | Standalone native binary, `#![forbid(unsafe_code)]`, `rayon` parallel parsing, `postcard` binary cache, direct pairing with `trishul-snmp-rust` |

### Trishul SNMP & MIB Ecosystem

- [trishul-smi-rust](https://github.com/tosumitdhaka/trishul-smi-rust) — pure-Rust SMIv1/SMIv2 MIB compiler, validator, and linter emitting drop-in JSON IR v1.1 bundles
- [trishul-snmp](https://github.com/tosumitdhaka/trishul-snmp) — async Python SNMP client consuming `trishul-smi` JSON MIB bundles
- [trishul-snmp-rust](https://github.com/tosumitdhaka/trishul-snmp-rust) — native Rust SNMP engine paired with `trishul-smi-rust` JSON IR v1.1
- [trishul-snmp-suite](https://github.com/tosumitdhaka/trishul-snmp-suite) — integrated SNMP & MIB tooling suite across the Trishul ecosystem

---

## Security & Reliability Guarantees

- **Strict MIB name allowlist** — all readers and cache keys enforce `^[A-Za-z0-9][A-Za-z0-9._-]*$` (max 250 characters) to prevent path traversal and injection.
- **Symlink containment & bounded local reads** — `FileReader` resolves symlinks against the configured root (`is_relative_to`) and enforces `max_mib_size` before reading full files.
- **SSRF & redirect protection** — `HttpReader` restricts schemes to `http`/`https`, blocks non-public and multicast IP targets, and validates every redirect hop against scheme downgrades and SSRF targets.
- **Zip-bomb DoS budgets** — `ZipReader` caps per-entry decompressed size, nested-archive count, and aggregate nested-archive bytes in memory without writing temporary files.
- **Atomic SHA-256 disk cache** — `MibCache` serializes exclusively with `orjson` (no `pickle`), keys entries by content fingerprint and strict/permissive mode, and commits via temp-file rename.

---

## Documentation

- [CLI Reference](docs/cli.md) — all commands, options, exit codes, and output format examples
- [Python API](docs/python-api.md) — embedding `trishul-smi` as a library
- [Configuration](docs/configuration.md) — `CompilerConfig` fields and defaults
- [JSON Bundle Contract](docs/json-bundles.md) — atomic module JSON, optional sidecars, and runtime guarantees
- [smilint Conformance Matrix](docs/smilint-conformance.md) — smilint levels 1–9 mapping, profiles, and SARIF
- [Architecture](docs/architecture.md) — package structure, data flow, and design principles
- [Benchmarks](docs/benchmarks.md) — real-world 4,822-MIB LibreNMS & synthetic PySMI comparisons, stage profiling, and optimization notes
- [Roadmap](docs/roadmap.md) — planned features and known limitations
- [Changelog](docs/CHANGELOG.md) — version history

## Repository

- [Contributing](.github/CONTRIBUTING.md) — dev setup, quality gates, and repo conventions
- [Contributors](.github/CONTRIBUTORS.md) — maintainer and contributor credits
- [Security Policy](SECURITY.md) — vulnerability reporting and supported versions
- [Release Checklist](docs/release-checklist.md) — maintainer release process

---

## Commercial Support & Custom Work

- **Vendor MIB corpus onboarding & conformance** — bulk compilation of proprietary vendor MIBs, custom `--permissive` / `--profile strict` validation profiles, and parse-diagnostic remediation
- **Custom formatter plugins & CI/CD lint pipelines** — bespoke `trishul_smi.formatters` output backends and automated `tsmi lint --format sarif` code-scanning gates
- **JSON MIB bundle integration** — wiring atomic module JSON, `manifest.json`, and `oid_index.json` sidecars into SNMP monitoring, polling, and telemetry platforms

Book a fixed-scope sprint or 48-hour fix at [trishul-dev.com/hire](https://www.trishul-dev.com/hire), or reach out directly at [sumit.dhaka@trishul-dev.com](mailto:sumit.dhaka@trishul-dev.com).

---

## License

MIT — see [LICENSE](LICENSE).
