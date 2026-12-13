<div align="center">

# trishul-smi

**Compile vendor SNMP MIBs into JSON your monitoring tools can load.**

[![PyPI version](https://img.shields.io/pypi/v/trishul-smi?style=flat&color=E8792A)](https://pypi.org/project/trishul-smi/)
[![Python versions](https://img.shields.io/pypi/pyversions/trishul-smi?style=flat&color=2563EB)](https://pypi.org/project/trishul-smi/)
[![CI](https://img.shields.io/github/actions/workflow/status/tosumitdhaka/trishul-smi/ci.yml?branch=main&style=flat&label=CI)](https://github.com/tosumitdhaka/trishul-smi/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/github/license/tosumitdhaka/trishul-smi?style=flat&color=16A34A)](LICENSE)

[![PyPI monthly downloads](https://img.shields.io/pypi/dm/trishul-smi?style=flat&label=monthly%20downloads&color=0EA5E9)](https://pypistats.org/packages/trishul-smi)
[![GitHub Stars](https://img.shields.io/github/stars/tosumitdhaka/trishul-smi?style=flat&logo=github&color=F59E0B)](https://github.com/tosumitdhaka/trishul-smi/stargazers)

**[4,822 LibreNMS targets](docs/benchmarks.md)** · **86.79%** strict · **95.35%** permissive (v0.6.1)

[Quick start](#quick-start) · [Python API](#python-api) · [Benchmarks](#benchmarks--pysmi-comparison) · [Docs](#documentation)

<sub>Part of the <a href="https://www.trishul-dev.com/">Trishul Ecosystem</a></sub>

</div>

Use the `tsmi` CLI or the async Python API to resolve SMIv1 and SMIv2 imports, map object names to numeric OIDs and write JSON IR v1.1 bundles. Check a file locally or export lint findings as SARIF for CI. You don't need a running SNMP agent.

## Installation

In a Python 3.10+ virtual environment:

```sh
python -m pip install trishul-smi
tsmi --version
```

You can also run the CLI as `trishul-smi` or `python -m trishul_smi`.

## Quick Start

In an empty directory, save these three lines as **`DEMO-MIB.mib`**. This example has no imports, so it works offline without a vendor MIB collection.

```asn1
DEMO-MIB DEFINITIONS ::= BEGIN
demoRoot OBJECT IDENTIFIER ::= { iso 3 6 1 4 1 99999 }
END
```

```sh
tsmi check DEMO-MIB.mib
tsmi compile -d . -o out
```

Open **`out/DEMO-MIB.json`** and look for `demoRoot`. The first command checks syntax without resolving imports. The second discovers MIBs in the current directory, resolves their dependencies and writes one JSON file per compiled module.

For a vendor MIB, put its imports in the same directory or repeat `-d` to add more search paths. If the parser rejects a vendor syntax variation, try `--permissive` and review the warnings in the generated JSON. A missing import still needs a source file.

## CLI Commands

| Task | Command |
|---|---|
| Check syntax without compiling | `tsmi check DEMO-MIB.mib --format json` |
| Build a bundle with a manifest and reverse OID index | `tsmi compile DEMO-MIB -d . -o out --emit-manifest --emit-oid-index` |
| Recompile on local changes | `tsmi compile -d . -o out --watch` |
| Export SMIv2 lint findings for CI | `tsmi lint -d . --profile strict --format sarif > report.sarif` |
| Preview import fixes without editing files | `tsmi lint -d . --fix --diff` |
| Convert an existing PySNMP module | `tsmi convert IF_MIB.py -o out` |

`check --fast` only inspects headers. Use plain `check` for a full parse. The lint profile `--profile strict` adds conformance checks; it is separate from the parser's default strict mode.

See the [CLI reference](docs/cli.md) for online sources, flags, exit codes and output examples.

## Python API

Run this in the directory containing `DEMO-MIB.mib` to compile the same module from Python:

```python
import asyncio
from pathlib import Path

from trishul_smi import CompilerConfig, FileReader, MibCompiler


async def main() -> None:
    config = CompilerConfig(output_dir=Path("out"), emit_manifest=True)
    compiler = MibCompiler(config).add_reader(FileReader("."))
    for result in await compiler.compile("DEMO-MIB"):
        print(result.name, result.status, result.output_paths)


asyncio.run(main())
```

For a syntax check without writing files, use [`validate_mib`](docs/python-api.md). The example also writes `manifest.json` for module discovery. Set `emit_oid_index=True` to include a [reverse OID index](docs/json-bundles.md).

## Features

- **Local and remote sources:** combine file, ZIP and HTTP readers. The compiler follows transitive imports and caches compiled modules by content and parsing mode.
- **Vendor compatibility:** opt into permissive parsing for selected syntax variations, such as uppercase enum labels. Compiled JSON records the mode and parser warnings.
- **Repeatable builds:** use `--reproducible` to pin output timestamps and `--watch` to rebuild changed modules and their dependents.
- **CI and integrations:** choose the core or strict lint profile, export SARIF 2.1.0, or register a formatter through the `trishul_smi.formatters` entry point.

## Benchmarks & PySMI Comparison

**How many vendor MIBs compiled?** The offline Python API benchmark used 4,822 unique targets from the December 11, 2026 LibreNMS snapshot. Each run started with an empty cache and reused it across batches. All compilers emitted JSON with descriptions enabled.

| Compiler and mode | Compiled targets | Wall time | Peak RSS |
|---|---:|---:|---:|
| trishul-smi 0.6.1, strict (default) | 4,185 (86.79%) | 502.09 s | 2,366.6 MB |
| trishul-smi 0.6.1, permissive (opt-in) | 4,598 (95.35%) | 654.21 s | 3,503.9 MB |
| PySMI 2.0.1 | 4,048 (83.95%) | 627.52 s | 551.2 MB |

Permissive mode compiled **413 more targets** than strict mode, at the cost of about **152 extra seconds** and **1,137 MB more peak memory**. Strict mode finished fastest on this corpus. PySMI used the least memory. The percentages measure compilation success on this snapshot, not standards conformance or test coverage.

See the [benchmark report](docs/benchmarks.md) for the pinned corpus, environment, failure breakdown, separate 1,000-target CLI run and synthetic workloads.

## Rust Alternative (`trishul-smi-rust`) & Trishul Ecosystem

Choose this Python package for async integration, PySNMP conversion or Python formatter plugins. For a standalone native compiler, see [trishul-smi-rust](https://github.com/tosumitdhaka/trishul-smi-rust).

Other projects in the [Trishul ecosystem](https://www.trishul-dev.com):

- [trishul-snmp](https://github.com/tosumitdhaka/trishul-snmp): async Python SNMP client that loads compiled JSON bundles
- [trishul-snmp-rust](https://github.com/tosumitdhaka/trishul-snmp-rust): native Rust SNMP engine
- [trishul-snmp-suite](https://github.com/tosumitdhaka/trishul-snmp-suite): web tools for working with SNMP and MIBs

## Security & Reliability

See [configuration](docs/configuration.md) for input limits and cache settings. For supported releases and private reporting instructions, read the [security policy](SECURITY.md).

## Documentation

- [CLI Reference](docs/cli.md): all commands, options, exit codes, and output format examples
- [Python API](docs/python-api.md): embedding `trishul-smi` as a library
- [Configuration](docs/configuration.md): `CompilerConfig` fields and defaults
- [JSON Bundle Contract](docs/json-bundles.md): atomic module JSON, optional sidecars, and runtime guarantees
- [smilint Conformance Matrix](docs/smilint-conformance.md): smilint levels 1–9 mapping, profiles, and SARIF
- [Architecture](docs/architecture.md): package structure, data flow, and design principles
- [Benchmarks](docs/benchmarks.md): real-world 4,822-MIB LibreNMS & synthetic PySMI comparisons, stage profiling, and optimization notes
- [Roadmap](docs/roadmap.md): planned features and known limitations
- [Changelog](docs/CHANGELOG.md): version history

## Repository

- [Contributing](.github/CONTRIBUTING.md): dev setup, quality gates, and repo conventions
- [Contributors](.github/CONTRIBUTORS.md): maintainer and contributor credits
- [Security Policy](SECURITY.md): vulnerability reporting and supported versions
- [Release Checklist](docs/release-checklist.md): maintainer release process

---

## Commercial Support & Custom Work

- **Vendor MIB corpus onboarding & conformance**: bulk compilation of proprietary vendor MIBs, custom `--permissive` / `--profile strict` validation profiles, and parse-diagnostic remediation
- **Custom formatter plugins & CI/CD lint pipelines**: bespoke `trishul_smi.formatters` output backends and automated `tsmi lint --format sarif` code-scanning gates
- **JSON MIB bundle integration**: wiring atomic module JSON, `manifest.json`, and `oid_index.json` sidecars into SNMP monitoring, polling, and telemetry platforms

Book a fixed-scope sprint or 48-hour fix at [trishul-dev.com/hire](https://www.trishul-dev.com/hire), or reach out directly at [sumit.dhaka@trishul-dev.com](mailto:sumit.dhaka@trishul-dev.com).

---

## License

[MIT](LICENSE).
