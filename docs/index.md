# trishul-smi — Documentation

> A clean, modern SNMP MIB compiler written in Python.

---

## Contents

| Document | Description |
|---|---|
| [CLI Reference](cli.md) | All commands, options, exit codes, and output format examples |
| [Python API](python-api.md) | Library usage, compiler orchestration, readers, and result semantics |
| [Configuration](configuration.md) | `CompilerConfig` fields, defaults, and usage patterns |
| [JSON Bundle Contract](json-bundles.md) | Atomic module JSON, optional sidecars, and runtime guarantees |
| [smilint Conformance](smilint-conformance.md) | Lint profiles (`core`/`strict`), `smilint` levels 1–9 matrix, and SARIF usage |
| [Architecture](architecture.md) | Package structure, module contracts, data flow, and design principles |
| [Hosted release benchmark](https://github.com/tosumitdhaka/trishul-smi/blob/main/benchmarks/README.md) | Same-VM previous-release comparisons, host qualification and reading HOLD results |
| [Benchmarks](benchmarks.md) | v0.6.4 release validation, historical PySMI comparisons and profiling notes |
| [v0.6.3 Dec 30 candidate validation](v063-final-candidate-validation.md) | Historical exact-revision corpus correctness, cache interoperability, and then-outstanding performance/CI gates |
| [v0.6.3 optimization validation](v063-optimization-validation.md) | Historical v0.6.3 corpus parity, measured incremental improvement, full performance HOLD and release decision |
| [LibreNMS Python/Rust permissive parity](librenms-permissive-parity-v063-v012.md) | Full 4,820-target released-version correctness comparison and semantic limitations |
| [Roadmap](roadmap.md) | Planned features, known limitations, and shipped status |
| [Release Checklist](release-checklist.md) | Step-by-step process for cutting a release |
| [Design Notes](design-notes.md) | Goals, motivation, and design decisions (DD-1 through DD-9) — historical, updated through v0.4.3 |
| [Changelog](CHANGELOG.md) | Version history and release notes |

---

## Quick links

- **Install:** `pip install trishul-smi`
- **Python requirements and CI-tested platforms:** [Installation](https://github.com/tosumitdhaka/trishul-smi/blob/main/README.md#installation)
- **Repository:** https://github.com/tosumitdhaka/trishul-smi
- **PyPI:** https://pypi.org/project/trishul-smi/
- **Issues:** https://github.com/tosumitdhaka/trishul-smi/issues
