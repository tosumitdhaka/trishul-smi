<div align="center">

# trishul-smi

**Fast pure-Python SNMP MIB compiler, validator, linter, and SARIF analyzer.**

[![PyPI version](https://img.shields.io/pypi/v/trishul-smi?style=flat&color=E8792A)](https://pypi.org/project/trishul-smi/)
[![Python versions](https://img.shields.io/pypi/pyversions/trishul-smi?style=flat&color=2563EB)](https://pypi.org/project/trishul-smi/)
[![CI](https://img.shields.io/github/actions/workflow/status/tosumitdhaka/trishul-smi/ci.yml?branch=main&style=flat&label=CI)](https://github.com/tosumitdhaka/trishul-smi/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/github/license/tosumitdhaka/trishul-smi?style=flat&color=16A34A)](LICENSE)
<br/>
[![Monthly Downloads](https://img.shields.io/pypi/dm/trishul-smi?style=flat&label=monthly%20downloads&color=0EA5E9)](https://pypistats.org/packages/trishul-smi)
[![Total Downloads](https://img.shields.io/pepy/dt/trishul-smi?style=flat&label=total%20downloads&color=0EA5E9)](https://pepy.tech/projects/trishul-smi)
[![GitHub Stars](https://img.shields.io/github/stars/tosumitdhaka/trishul-smi?style=flat&logo=github&color=F59E0B)](https://github.com/tosumitdhaka/trishul-smi/stargazers)
<br/>
[![XERJ Corpus Hub contributor](https://hub.xerj.org/contributors/tosumitdhaka/badge.svg)](https://hub.xerj.org/contributors/tosumitdhaka)

**95.48%** pinned LibreNMS permissive coverage (v0.6.3) · **JSON IR v1.1** bundles · **SARIF 2.1.0** linting

[Features](#features) · [Quick Start](#quick-start) · [CLI](#cli-commands) · [Python API](#python-api) · [Benchmarks](#benchmarks--pysmi-comparison) · [Docs](#documentation)

<sub>Part of the <a href="https://www.trishul-dev.com">Trishul Ecosystem</a> · Live stats: <a href="https://pypistats.org/packages/trishul-smi">PyPI Stats</a> · <a href="https://pepy.tech/projects/trishul-smi">PePy</a></sub>

</div>

<div align="center">

![Trishul SMI flags an uppercase MIB label in strict mode, then compiles with a warning and preserves Critical = 2 in JSON.](docs/media/trishul-smi-permissive.gif)

[**Download the full walkthrough (MP4, 60 seconds)**](docs/media/trishul-smi-fan-state.mp4?raw=true)

</div>

`trishul-smi` fetches, validates, lints, and compiles SNMP MIB definitions (SMIv1 and SMIv2) into portable **JSON IR v1.1** module files with optional `manifest.json` and `oid_index.json` bundle sidecars. It resolves transitive imports automatically, caches compiled modules on disk via SHA-256 fingerprints, and ships both a lean CLI (`tsmi`) and an async Python API — with zero external SNMP toolchain required.

> [!TIP]
> **Need a standalone native binary?** See [**trishul-smi-rust**](https://github.com/tosumitdhaka/trishul-smi-rust) — a pure-Rust (`#![forbid(unsafe_code)]`) port with drop-in JSON IR v1.1 bundle compatibility and optional PyO3 bindings.

> [!NOTE]
> **Need custom vendor MIB onboarding, CI/CD lint pipelines, or telemetry integration?** Fixed-scope engineering sprints and 48-hour fixes: [trishul-dev.com/hire](https://www.trishul-dev.com/hire)

---

## Features

```mermaid
flowchart LR
  A["Sources<br/>File · HTTP · ZIP"] --> B["Pre-Flight Validator<br/>& SMIv1/v2 Parser"]
  B --> C["Transitive Resolver<br/>OID Tree · SHA-256 Cache"]
  C --> D["JSON IR v1.1 + Sidecars<br/>manifest · oid_index"]
  C --> E["12-Rule Linter<br/>Auto-Fix · SARIF 2.1.0"]
  C --> F["Plugin Formatters<br/>trishul_smi.formatters"]
```

| Capability | Highlights |
|---|---|
| **SMIv1 & SMIv2 Compiler** | Auto-detecting Lark LALR grammars, full transitive import closure, Tarjan SCC cycle-tolerant ordering, and absolute numeric OID resolution |
| **JSON IR v1.1 Bundles** | Atomic `<Module>.json` artifacts (`schema_version`, `producer_version`, `generated_by`, `generated_at`), optional `manifest.json` & `oid_index.json`, and `--reproducible` byte-identical builds |
| **Fast Pre-Flight Validation** | `tsmi check` CLI (`--fast` zero-Lark header sniffing or full ASN.1 parse, `--format text\|json`) plus lazy `is_mib_source`, `is_mib_file`, and `validate_mib` Python API |
| **Vendor MIB Compatibility** | Contextual RFC 2578 diagnostics with source excerpts, opt-in `--permissive` mode with line-numbered warnings, strict/permissive cache isolation, and permissive JSON provenance |
| **Linter, Auto-Fix & SARIF** | 12 checks across `core` (8) and `strict` (+4 conformance) profiles, atomic local `--fix` / `--fix --diff` import remediation, and native SARIF 2.1.0 output for GitHub Code Scanning |
| **Lean CLI & Extensibility** | Zero-framework `tsmi --version` fast path (14.6 ms / 9.2 MB RSS), incremental `--watch` mode, `tsmi convert` (PySNMP `.py` → JSON), and pluggable `trishul_smi.formatters` |

---

## Installation

```bash
pip install trishul-smi
```

Requires **Python ≥ 3.10** on Linux, macOS, or Windows. Installing the package provides three equivalent CLI entry points: `tsmi`, `trishul-smi`, and `python -m trishul_smi`.

**Repository CI (standard CPython):**

| Platform | Tested Python versions |
|---|---|
| Linux | 3.10–3.15 |
| macOS | 3.12, 3.14, 3.15 |
| Windows | 3.12, 3.14, 3.15 |

The [CI workflow](.github/workflows/ci.yml) tests the repository source (see the [15/15 passing matrix-expansion run](https://github.com/tosumitdhaka/trishul-smi/actions/runs/53150831491)). The Python versions badge reflects published PyPI metadata, not necessarily the latest source CI matrix.

For local development (tests, `mypy`, `ruff`):

```bash
pip install -e ".[dev]"
```

---

## Quick Start

### Try It Offline (Zero Dependencies)

Save these three lines as **`DEMO-MIB.mib`** in an empty directory — no external MIB collection required:

```asn1
DEMO-MIB DEFINITIONS ::= BEGIN
demoRoot OBJECT IDENTIFIER ::= { iso 3 6 1 4 1 99999 }
END
```

Validate syntax and compile to a JSON IR v1.1 bundle with sidecars:

```bash
tsmi check DEMO-MIB.mib
tsmi compile -d . -o out --emit-manifest --emit-oid-index
```

This writes `out/DEMO-MIB.json`, `out/manifest.json`, and `out/oid_index.json`.

### Real-World Workflows

```bash
# Compile vendor MIBs from a local directory (auto-skips non-MIB files like README/LICENSE)
tsmi compile IF-MIB --mib-dir /usr/share/snmp/mibs -o ./out

# Fetch missing dependencies online and emit deterministic bundle sidecars
tsmi compile IF-MIB IP-MIB --online --emit-manifest --emit-oid-index --reproducible -o ./out

# Compile non-strict vendor MIBs with structured warnings and JSON provenance
tsmi compile VENDOR-MIB --mib-dir /usr/share/snmp/mibs --permissive

# Fast pre-flight directory scan (header sniff vs full ASN.1 parse)
tsmi check /usr/share/snmp/mibs --fast
tsmi check /usr/share/snmp/mibs/IF-MIB.txt --permissive --format json

# Run strict SMIv2 conformance linting and export SARIF 2.1.0 for GitHub Code Scanning
tsmi lint --mib-dir /usr/share/snmp/mibs --profile strict --format sarif > trishul-smi.sarif

# Preview mechanical import auto-fixes without modifying files
tsmi lint --mib-dir /usr/share/snmp/mibs --fix --diff

# Reverse-convert a compiled PySNMP .py MIB module to JSON IR
tsmi convert IF_MIB.py -o ./out
```

When strict mode rejects a vendor syntax error, `tsmi` pinpoints the exact location and RFC rule:

```text
Failed to parse MIB (smiv2). Line 9, col 9 (token 'Indeterminate').
Hint: Named-number label must start with a lowercase letter (RFC 2578 §7.1.4).
9 |         Indeterminate(2),
  |         ^
```

**Upgrading from v0.6.3:** Strict mode now rejects a trailing comma in an
INTEGER enumeration or BITS list and an uppercase-initial SMIv1 `TRAP-TYPE`
descriptor. Correct the source, or compile in `--permissive` mode to keep
the original spelling and values with a source-located warning. This does
not change the portable JSON IR v1.1 contract.

Keep passing the same cache root. v0.6.4 writes native cache entries in
`compiled-python-v6/` and does not read, migrate or delete v0.6.3 entries in
`compiled-python/`. Before disconnecting from the sources, compile once in
the intended mode. Check statuses and numeric OIDs in a fresh output directory.
A rollback to v0.6.3 uses its own untouched cache; use a fresh output directory
there, too. See the [CLI cache guidance](docs/cli.md).

**Upgrading from v0.6.2 to v0.6.3:** v0.6.3 also rejects trailing hyphens in INTEGER/BITS
labels and trailing commas in INDEX and OBJECTS lists in strict mode.
Use `--permissive` for vendor MIBs that need those constructs, with warnings.
The option also accepts uppercase-initial non-reserved SMIv2 NOTIFICATION-TYPE
descriptors, their OBJECTS member references and NOTIFICATION-GROUP
NOTIFICATIONS member references. Spelling and member order are preserved;
strict mode still rejects these uppercase descriptors and references. The resolver now completes resolvable explicit-provider OID chains across
circular imports without inventing OIDs for true cycles or missing parents.
The cache root stays the same. **v0.6.3** writes its native schema-4 entries under
`compiled-python/` and leaves old `compiled/` files untouched. Before going
offline, compile once from trusted MIB sources in the mode you intend to use,
even with an unlimited TTL. Use a fresh output directory and check the required
module statuses and numeric OIDs before switching consumers. A file left by an
earlier successful compile is not proof that a later strict compile succeeded.
See the [changelog](docs/CHANGELOG.md#063--2026-12-31).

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

## Python API

### Async Compilation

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
    compiler = MibCompiler(config).add_reader(FileReader("."))
    for result in await compiler.compile("DEMO-MIB"):
        print(result.name, result.status, result.output_paths)

asyncio.run(main())
```

### Lightweight Pre-Flight Validation

Validate files without resolving transitive imports or writing to disk:

```python
from pathlib import Path
from trishul_smi import is_mib_file, validate_mib

path = Path("DEMO-MIB.mib")
if is_mib_file(path):
    res = validate_mib(path, permissive=False)
    print(res.valid, res.module_name, res.dialect, res.warnings)
```

See the [Python API guide](docs/python-api.md) for `HttpReader`, `ZipReader`, `ReaderChain`, permissive provenance, and custom formatter plugins.

---

## Benchmarks & PySMI Comparison

**v0.6.3 correctness (2026-12-31):** Across 4,820 eligible direct targets
from the pinned LibreNMS corpus, the optimized runtime (`ca1ed3d3`) achieved
4,177 strict successes (86.66%) and 4,602 permissive successes (95.48%).
Compared with v0.6.2, four malformed inputs are intentionally rejected in
strict mode and two dependent requests are blocked; permissive mode accepts
six additional targets. All 9,640 outcomes and the canonical outputs match
the prior reviewed v0.6.3 runtime (`affc0fe`). PBN-MIB's new syntax acceptance
preserves unresolved member names; this is not full standards conformance.

**Measured optimization:** Compared with that prior candidate (`affc0fe`),
the optimized runtime (`ca1ed3d3`) reduced paired native compile/format
latency by **2.93%** for the prespecified 16-MIB cold strict workload
(12/12 triplets, four qualified metric gates passed). The separate v0.6.2
comparison on standard GitHub-hosted Linux completed 90/108 triplets;
23/24 completed primary metric gates passed, one was held for baseline noise,
and two workloads were unmeasured after a host-pressure stop. No measured
completed material regression gate occurred, but the full performance gate
remains **HOLD**. No release-wide speedup or non-regression is claimed.
The maintainer elected to proceed with the patch release with this measured
uncertainty disclosed. Ordinary CI on the optimized runtime and the
evidence-only documentation checkpoint passed all nine jobs, including macOS.

For the exact sources, same-host timings, throughput, peak RSS, corpus
and cache migration, see [v0.6.3 optimization validation](docs/v063-optimization-validation.md).
[Dec 30 candidate validation](docs/v063-final-candidate-validation.md) and
[earlier benchmark evidence](docs/benchmarks.md) are retained as historical
observations, including adverse and incomplete results.

The following historical benchmarks follow an apples-to-apples Python ecosystem contract: **pre-sprint baseline (`trishul-smi 0.5.3`, 2026-09-29)** vs **measured release (`trishul-smi 0.6.1`)** vs **Python ecosystem flagbearer (`pysmi 2.0.1`)**, 100% offline (`texts=ON`, JSON output, isolated virtualenvs, `PYTHONPATH` unset). These are historical v0.6.1 results; they have not been re-measured for v0.6.3.

### CLI Startup, Pre-Flight Check & Synthetic Compilation (`v0.5.3` vs `v0.6.1` vs `pysmi 2.0.1`)

Measured on Linux x86_64 (Intel Xeon 6985P-C, 2 vCPUs, 7.8 GiB RAM, Python 3.13.18), **5-run medians** with 100% compiled-module count verification:

| Workload | v0.5.3 (Pre-Sprint) | v0.6.1 (Measured) | pysmi 2.0.1 | vs v0.5.3 | vs pysmi |
|---|---:|---:|---:|---:|---:|
| CLI `--version`¹ | 483.3 ms | **14.6 ms** | 228.9 ms | **33.2×** | **15.7×** |
| CLI `--help` | 313.1 ms | **69.9 ms** | 167.4 ms | **4.48×** | **2.40×** |
| Python API — Cold Small (1 MIB, 25 objs) | 309.0 ms | **121.8 ms** | 567.4 ms | **2.54×** | **4.66×** |
| Python API — Cold Medium (10 MIBs, 250 objs) | 480.1 ms | **146.9 ms** | 704.3 ms | **3.27×** | **4.79×** |
| Python API — Cold Large (50 MIBs, 2,500 objs) | 2,127 ms | **713.6 ms** | 1,528 ms | **2.98×** | **2.14×** |
| Python API — Warm Large (50 MIBs) | 1,817 ms | **298.2 ms** | 573.2 ms | **6.09×** | **1.92×** |
| Python API — Cached Large (50 MIBs) | 40.8 ms | **43.2 ms** | 487.9 ms | 0.94× | **11.3×** |
| CLI — Cold Large (50 MIBs) | 932.8 ms | **625.6 ms** | 1,450 ms | **1.49×** | **2.32×** |
| CLI — Warm-Cache Large (50 MIBs) | 465.3 ms | **494.5 ms** | 1,143 ms | 0.94× | **2.31×** |
| CLI — `tsmi check --fast` (53 files)² | — | **170.4 ms** | — | New | **2.66×** |

<sub>¹ 5-run medians, offline, `texts=ON`. Pre-sprint `v0.5.3` uses `tsmi version` (`--version` fast path added in `v0.6.1`). Peak RSS: `--version` **9.2 MB** vs 36.5 MB in `v0.5.3` (−75%) and 29.7 MB in `pysmi` (−69%); `--help` **17.2 MB** vs 31.3 MB (−45%) and 29.7 MB (−42%). ² `tsmi check --fast` (28.0 MB RSS) speedup is measured against full `tsmi check` (453.1 ms).</sub>

### Real-World LibreNMS Corpus (4,822 MIBs — `v0.6.1` vs `pysmi 2.0.1`)

100% offline, cold cache, JSON output with `texts=ON` against `librenms/librenms` (`2026-12-11` snapshot: 418 vendor directories, 4,822 unique deduplicated MIBs) on Debian 12 x86_64 (Intel Xeon Platinum 8481C, 2 vCPUs, 7.8 GiB RAM, Python 3.11.2):

| Workload / Mode | Compiled JSONs | Wall Time | vs pysmi | Peak RSS |
|---|---:|---:|---:|---:|
| API (4,822 MIBs) — `trishul-smi 0.6.1` (strict) | **4,185 (86.8%)** | **502.1 s** | **1.25×** | 2,367 MB |
| API (4,822 MIBs) — `trishul-smi 0.6.1` (`--permissive`) | **4,598 (95.4%)** | **654.2 s** | 0.96× | 3,504 MB |
| API (4,822 MIBs) — `pysmi 2.0.1` | 4,048 (84.0%) | 627.5 s | 1.00× | 551.2 MB |
| CLI (1,000 MIBs) — `tsmi compile` (strict) | **920** | **49.9 s** | **1.94×** | 858.8 MB |
| CLI (1,000 MIBs) — `tsmi compile --permissive` | **948** | **85.5 s** | **1.13×** | 1,697 MB |
| CLI (1,000 MIBs) — `mibdump` (`pysmi 2.0.1`) | 880 | 96.6 s | 1.00× | 476.7 MB |

- **Vendor coverage & `--permissive` rescue**: `trishul-smi --permissive` compiles **95.35%** of LibreNMS vs **83.95%** for `pysmi 2.0.1` — rescuing **+413 MIBs** over strict mode (`0` regressions) and compiling **625** unique MIBs that `pysmi` fails (vs **75** `pysmi`-only passes).
- **Failure reduction**: Cuts total failures from **774** (`pysmi`) to **224** (`trishul-smi --permissive`: 146 vendor syntax quirks, 76 missing transitive imports, and 2 >10 MB files).
- **Memory trade-off**: `pysmi` uses lower Peak RSS (**551.2 MB** API / **476.7 MB** CLI) because it drops parse trees after codegen, whereas `trishul-smi` holds active batch ASTs in memory (**2,366.6 MB** strict / **3,503.9 MB** permissive across 500-MIB chunks). For multi-thousand-MIB corpora on constrained hosts, chunk into 500-MIB batches with a shared cache directory.

See [docs/benchmarks.md](docs/benchmarks.md) for the pinned commit, 2×2 overlap matrices, failure breakdowns, and stage profiling.

---

## Rust Alternative (`trishul-smi-rust`) & Trishul Ecosystem

| Dimension | `trishul-smi` (Python) | [`trishul-smi-rust`](https://github.com/tosumitdhaka/trishul-smi-rust) (Rust) |
|---|---|---|
| **Runtime** | Pure Python (≥ 3.10), Lark LALR parser, `asyncio` + `orjson` | Pure Rust, `#![forbid(unsafe_code)]`, hand-written lexer/parser |
| **Install** | PyPI (`pip install trishul-smi`) | Rust source repo / crate, with optional PyO3 bindings |
| **JSON IR Contract** | JSON IR v1.1 + `manifest.json` + `oid_index.json` | Drop-in compatible JSON IR v1.1 + `manifest.json` + `oid_index.json` |
| **Best For** | Zero-build `pip install`, async Python API, PySNMP `.py` conversion, Python formatter plugins | Standalone native binary, `rayon` parallel parsing, `postcard` binary cache, pairing with `trishul-snmp-rust` |

### Trishul SNMP & MIB Ecosystem

- [trishul-smi-rust](https://github.com/tosumitdhaka/trishul-smi-rust) — pure-Rust SMIv1/SMIv2 MIB compiler, validator, and linter emitting drop-in JSON IR v1.1 bundles
- [trishul-smi-plugins](https://github.com/tosumitdhaka/trishul-smi-plugins) — community and reference formatter plugins for `trishul-smi`
- [trishul-snmp](https://github.com/tosumitdhaka/trishul-snmp) — async Python SNMP client consuming `trishul-smi` JSON MIB bundles
- [trishul-snmp-rust](https://github.com/tosumitdhaka/trishul-snmp-rust) — native Rust SNMP engine paired with `trishul-smi-rust` JSON IR v1.1
- [trishul-snmp-suite](https://github.com/tosumitdhaka/trishul-snmp-suite) — containerized SNMP & MIB web workbench across the Trishul ecosystem

---

## Security & Reliability Guarantees

- **Strict MIB name allowlist** — all readers and cache keys enforce `^[A-Za-z0-9][A-Za-z0-9._-]*$` (max 250 chars) to prevent path traversal and injection.
- **Symlink containment & bounded reads** — `FileReader` resolves symlinks against the configured root (`is_relative_to`) and enforces `max_mib_size` before reading full files.
- **SSRF & redirect protection** — `HttpReader` restricts schemes to `http`/`https`, blocks non-public and multicast IP targets, and validates every redirect hop.
- **Zip-bomb DoS budgets** — `ZipReader` caps per-entry decompressed size, nested-archive count, and aggregate nested-archive bytes in memory without temp files.
- **Atomic SHA-256 disk cache** — `MibCache` serializes exclusively with `orjson` (no `pickle`), keys entries by content fingerprint and strict/permissive mode, and commits via temp-file rename.

---

## Documentation

- [CLI Reference](docs/cli.md) — all commands, options, exit codes, and output format examples
- [Python API](docs/python-api.md) — embedding `trishul-smi` as a library
- [Configuration](docs/configuration.md) — `CompilerConfig` fields and defaults
- [JSON Bundle Contract](docs/json-bundles.md) — atomic module JSON, optional sidecars, and runtime guarantees
- [smilint Conformance Matrix](docs/smilint-conformance.md) — smilint levels 1–9 mapping, profiles, and SARIF
- [Architecture](docs/architecture.md) — package structure, data flow, and design principles
- [Benchmarks](docs/benchmarks.md) — historical real-world 4,822-MIB LibreNMS & synthetic PySMI comparisons, stage profiling, and optimization notes
- [v0.6.3 optimization validation](docs/v063-optimization-validation.md) — historical v0.6.3 corpus parity, paired timing and disclosed performance uncertainty
- [Roadmap](docs/roadmap.md) — planned features and known limitations
- [Changelog](docs/CHANGELOG.md) — version history

## Repository

- [Contributing](.github/CONTRIBUTING.md) — dev setup, quality gates, and repo conventions
- [Contributors](.github/CONTRIBUTORS.md) — maintainer and contributor credits
- [Security Policy](SECURITY.md) — vulnerability reporting and supported versions
- [Release Checklist](docs/release-checklist.md) — maintainer release process

---

## Commercial Support & Consulting

- **Vendor MIB corpus onboarding & conformance** — bulk compilation of proprietary vendor MIBs, custom `--permissive` / `--profile strict` validation profiles, and parse-diagnostic remediation
- **Custom formatter plugins & CI/CD lint pipelines** — bespoke `trishul_smi.formatters` output backends and automated `tsmi lint --format sarif` code-scanning gates
- **JSON MIB bundle integration** — wiring atomic module JSON, `manifest.json`, and `oid_index.json` sidecars into SNMP monitoring, polling, and telemetry platforms

Book a fixed-scope sprint or 48-hour fix at [trishul-dev.com/hire](https://www.trishul-dev.com/hire), or reach out directly at [sumit.dhaka@trishul-dev.com](mailto:sumit.dhaka@trishul-dev.com).

---

## License

MIT — see [LICENSE](LICENSE).

<div align="center">
<sub>Built by <a href="https://www.trishul-dev.com">Sumit Dhaka</a> · Part of the <a href="https://www.trishul-dev.com">Trishul Ecosystem</a></sub>
</div>
