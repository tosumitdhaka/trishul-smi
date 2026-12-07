# trishul-smi

> A clean, modern SNMP MIB compiler written in Python.

[![CI](https://github.com/tosumitdhaka/trishul-smi/actions/workflows/ci.yml/badge.svg)](https://github.com/tosumitdhaka/trishul-smi/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/trishul-smi)](https://pypi.org/project/trishul-smi/)
[![Python](https://img.shields.io/pypi/pyversions/trishul-smi)](https://pypi.org/project/trishul-smi/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![GitHub Stars](https://img.shields.io/github/stars/tosumitdhaka/trishul-smi?style=flat)](https://github.com/tosumitdhaka/trishul-smi/stargazers)
[![GitHub Forks](https://img.shields.io/github/forks/tosumitdhaka/trishul-smi?style=flat)](https://github.com/tosumitdhaka/trishul-smi/forks)
[![GitHub Issues](https://img.shields.io/github/issues/tosumitdhaka/trishul-smi)](https://github.com/tosumitdhaka/trishul-smi/issues)

`trishul-smi` fetches, parses, and compiles SNMP MIB definitions (SMIv1 and SMIv2)
into portable JSON (module files plus optional bundle sidecars).
It resolves transitive imports automatically, caches compiled modules on disk,
and ships a CLI that works out-of-the-box with no SNMP toolchain required.

> **Need custom integration, MIB/telemetry workflows, or production deployment support?** I offer fixed-scope engineering sprints and 48-hour fixes: [trishul-dev.com/hire](https://www.trishul-dev.com/hire)

---

## Features

### Fast Compiler & Versioned JSON Bundles

- **SMIv1 + SMIv2 auto-detection** — separate Lark grammars with full transitive import closure, Tarjan SCC cycle-tolerant ordering, and absolute numeric OID resolution
- **Atomic JSON modules + deterministic sidecars** — versioned JSON IR (`schema_version`, `producer_version`, `generated_by`, `generated_at`) with optional `--emit-manifest` (`manifest.json`) and `--emit-oid-index` (`oid_index.json`)
- **Fingerprinted disk cache & reproducibility** — SHA-256 content-fingerprinted cache with atomic writes, `--reproducible` byte-identical artifacts, and `tsmi convert FILE.py` reverse conversion (PySNMP `.py` → JSON)

### Real-World Vendor Compatibility

- **Contextual RFC 2578 parse diagnostics** — failed parses emit exact line/column coordinates, a formatted source excerpt with caret indicator, and actionable RFC 2578 hints
- **Opt-in `--permissive` mode (`CompilerConfig(permissive=True)`)** — accepts uppercase-initial enum/BITS labels, uppercase `OBJECT-TYPE`/`OBJECT IDENTIFIER`/`MODULE-IDENTITY`/`OBJECT-IDENTITY` descriptors and OID references, and trailing commas in `SEQUENCE` blocks with line-numbered warnings and strict/permissive cache isolation
- **Real-world vendor grammar coverage** — handles wrapped inline comment continuations, `SNMPv2-PDU` forms, tagged ASN.1 base types, Juniper `ACCESS not-implemented` variations, and lowercase local type references

### SMIv2 Linting, Auto-Fix & SARIF 2.1.0

- **12 checks across two profiles** — `--profile core` (default, 8 checks including `duplicate-enum-label`) and `--profile strict` (+4 SMIv2 conformance checks: `invalid-named-number-label`, `identifier-length`, `duplicate-enum-value`, `invalid-index-reference`), with `--select` / `--ignore` rule filtering
- **Mechanical auto-remediation** — `--fix` repairs uniquely resolvable type-role `missing-import` and `unused-import` findings in local `--mib-dir` files; `--fix --diff` previews unified diffs without writing
- **CI & Code Scanning native** — additive `line`/`column` locations on `LintFinding` and `--format sarif` emitting SARIF 2.1.0 for GitHub Code Scanning

### Lean CLI, Watch Mode & Extensibility

- **Zero-framework `--version` fast path** — `tsmi --version` / `-V` completes in **17.9 ms / 9.7 MB RSS** without importing `typer`, `click`, or `rich`
- **Incremental watch mode** — `tsmi compile --watch` debounces edits, recompiles only the changed module and its transitive dependents, and auto-adopts new files in `--mib-dir`
- **Pluggable readers & formatters** — composable `FileReader`, `HttpReader`, `ZipReader`, and `ReaderChain` alongside custom output plugins via the `trishul_smi.formatters` entry-point group

---

## Benchmarks & PySMI Comparison

`trishul-smi v0.6.0` outperforms `pysmi 2.0.0` across every apples-to-apples metric — CLI startup & memory footprint, Python API (cold, warm, and disk-cached), and end-to-end CLI compilation under offline `texts=ON` parity.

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

On real-world vendor MIBs (`scripts/test_vendor_corpus.py`), `--permissive` rescues **+233** LibreNMS vendor MIBs (`629 → 862 / 878`).

See [Benchmarks](docs/benchmarks.md) for the full `v0.5.5` vs `v0.5.4` vs `pysmi 2.0.0` tables, methodology, stage profiling baseline, and optimization architecture.

---

## Installation

```bash
pip install trishul-smi
```

Requires Python ≥ 3.10.

---

## Quick Start

```bash
# Compile from a local MIB directory
tsmi compile IF-MIB --mib-dir /usr/share/snmp/mibs

# Fetch from the internet and compile to JSON
tsmi compile IF-MIB IP-MIB -f json --online -o ./out

# Emit optional bundle sidecars for downstream JSON consumers
tsmi compile IF-MIB --online --emit-manifest --emit-oid-index -o ./out

# Compile non-strict vendor MIBs with warnings instead of parse errors
tsmi compile VENDOR-MIB --mib-dir /usr/share/snmp/mibs --permissive

# Run strict SMIv2 conformance lint and emit SARIF 2.1.0 for GitHub Code Scanning
tsmi lint --mib-dir /usr/share/snmp/mibs --profile strict --format sarif > trishul-smi.sarif
```

Contextual RFC 2578 parse diagnostic (strict default):

```text
Failed to parse MIB (smiv2). Line 9, col 9 (token 'Indeterminate').
Hint: Named-number label must start with a lowercase letter (RFC 2578 §7.1.4).
9 |         Indeterminate(2),
  |         ^
```

Python API:

```python
import asyncio
from pathlib import Path
from trishul_smi.compiler import MibCompiler
from trishul_smi.config import CompilerConfig
from trishul_smi.reader import FileReader, HttpReader

async def main():
    config = CompilerConfig(output_dir=Path("./out"))
    compiler = MibCompiler(config).add_reader(FileReader("/usr/share/snmp/mibs"))
    # optionally add HTTP: async with HttpReader(*config.sources) as http: compiler.add_reader(http)
    results = await compiler.compile("IF-MIB", "IP-MIB")
    for r in results:
        print(r.name, r.status, r.output_paths)

asyncio.run(main())
```

Each emitted `MODULE.json` is a valid standalone artifact. For downstream bundle metadata,
set `emit_manifest=True` and/or `emit_oid_index=True` on `CompilerConfig`, or use the CLI
flags `--emit-manifest` and `--emit-oid-index`. When enabled, sidecars describe the final
emitted JSON file set for that compile run.

---

## Documentation

- [CLI Reference](docs/cli.md) — all commands, options, and output format examples
- [Python API](docs/python-api.md) — embedding `trishul-smi` as a library
- [Configuration](docs/configuration.md) — `CompilerConfig` fields and defaults
- [JSON Bundle Contract](docs/json-bundles.md) — atomic module JSON, optional sidecars, and runtime guarantees
- [smilint Conformance Matrix](docs/smilint-conformance.md) — smilint levels 1–9 mapping, profiles, and SARIF
- [Architecture](docs/architecture.md) — package structure, data flow, design principles
- [Benchmarks](docs/benchmarks.md) — apples-to-apples PySMI comparison, stage profiling baseline, and optimization notes
- [Roadmap](docs/roadmap.md) — planned features and known limitations
- [Changelog](docs/CHANGELOG.md) — version history

## Repository

- [Contributing](.github/CONTRIBUTING.md) — dev setup, quality gates, and repo conventions
- [Contributors](.github/CONTRIBUTORS.md) — maintainer and contributor credits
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
