# trishul-smi

> A clean, modern SNMP MIB compiler written in Python.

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

- **Full import closure** — resolves every transitive dependency automatically
- **Full OID resolution** — all objects carry absolute numeric OID paths after compile
- **Atomic JSON modules + optional sidecars** — each module JSON is usable on its own; `manifest.json` and `oid_index.json` are additive when enabled via `CompilerConfig` or the CLI flags `--emit-manifest` / `--emit-oid-index`
- **Versioned JSON IR metadata** — module JSON and optional sidecars carry `schema_version`, `producer_version`, `generated_by`, and `generated_at`
- **Deterministic sidecars** — optional `manifest.json` and `oid_index.json` describe the final emitted JSON file set, so overlapping alias inputs do not duplicate or self-poison bundle metadata
- **Real-world parser compatibility** — wrapped inline comment continuations, `SNMPv2-PDU` compatibility forms, preserved-source `SNMPv2-TC` variants that import built-in ASN.1 symbols such as `OCTET STRING` and `OBJECT IDENTIFIER`, Juniper `AGENT-CAPABILITIES` clauses with `ACCESS not-implemented`, and vendor MIBs that use lowercase local type references now compile cleanly through the standard parser path
- **Tagged ASN.1 type support** — explicit base MIBs such as `SNMPv2-SMI` compile correctly, including application-tagged types like `IpAddress` and `Counter32`
- **Reverse conversion** — `tsmi convert FILE.py` converts a compiled PySNMP module back to JSON
- **MIB linting with auto-fix** — `tsmi lint` runs a 7-check set over the resolved closure; `--fix` mechanically repairs the two fixable kinds (type-role missing imports, unused imports) in local `--mib-dir` source files; `--fix --diff` previews the changes
- **Watch mode** — `tsmi compile --watch` recompiles only the changed module and its transitive dependents (debounced); new files in `--mib-dir` are adopted mid-watch
- **Reproducible output** — `--reproducible` emits byte-identical artifacts across repeated runs
- **Pluggable formatters** — custom output formats via the `trishul_smi.formatters` entry-point group
- **Directory compile mode** — `tsmi compile -d /path/to/mibs` auto-discovers and compiles every MIB file
- **Concurrent fetching** — parallel async HTTP with retry and timeout; parse waves stay deterministic on real MIB corpora
- **Pluggable readers** — `FileReader`, `HttpReader`, `ZipReader`, composable via `ReaderChain`
- **Disk cache** — compiled modules cached with mtime-based TTL; atomic writes
- **Cycle detection** — Tarjan SCC cycle-tolerant ordering in `MibResolver` alongside strict Kahn's algorithm
- **SMIv1 + SMIv2** — separate Lark grammars, auto-detected per MIB

---

## Benchmarks & PySMI Comparison

`trishul-smi v0.5.5` outperforms `pysmi 2.0.0` across every apples-to-apples metric — CLI startup & memory footprint, Python API (cold, warm, and disk-cached), and end-to-end CLI compilation (cold, warm-cache, and incremental) under both `texts=ON` and `texts=OFF` parity.

| Workload (5-run median, offline, `texts=ON`) | `trishul-smi v0.5.5` | `pysmi 2.0.0` | Speedup vs PySMI |
|---|---:|---:|---:|
| CLI `--help` (latency / peak RSS) | **60.3 ms** / **16.0 MB** | 135.2 ms / 30.9 MB | **2.24×** (-48% RSS) |
| CLI `--version` (latency / peak RSS) | **77.3 ms** / **18.3 MB** | 135.8 ms / 31.1 MB | **1.76×** (-41% RSS) |
| Python API — Cold Small (1 MIB) | **30.7 ms** | 215.3 ms | **7.02×** |
| Python API — Cold Medium (10 MIBs) | **51.9 ms** | 267.3 ms | **5.15×** |
| Python API — Cold Large (50 MIBs, 2,500 objs) | **263.7 ms** | 618.3 ms | **2.34×** |
| Python API — Warm Large (50 MIBs) | **244.8 ms** | 403.6 ms | **1.65×** |
| Python API — Warm Disk Cache Large (50 MIBs) | **42.7 ms** | 294.1 ms | **6.89×** |
| Python API — Cold Heavy Single (500 objs) | **68.6 ms** | 288.0 ms | **4.20×** |
| CLI — Cold Large (50 MIBs) | **510.1 ms** | 806.3 ms | **1.58×** |
| CLI — Warm-Cache Large (50 MIBs) | **265.0 ms** | 660.7 ms | **2.49×** |
| CLI — Incremental 1-File Edit (50 MIBs) | **339.9 ms** | 697.8 ms | **2.05×** |

With `texts=OFF`, `trishul-smi v0.5.5` is **1.44×–7.36× faster** than `pysmi 2.0.0` on the Python API and **1.26×–2.30× faster** on the CLI.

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

Book a fixed-scope sprint or 48-hour fix at [trishul-dev.com/hire](https://www.trishul-dev.com/hire), or reach out directly at [sumitdhaka@trishul-dev.com](mailto:sumitdhaka@trishul-dev.com).

---

## License

MIT — see [LICENSE](LICENSE).
