# Python API

Use the Python API when `trishul-smi` is embedded as a library instead of driven
through the CLI.

See [Installation](../README.md#installation) for Python requirements and CI-tested versions.

---

## Top-Level Imports

All core types, readers, and exceptions are exported directly from `trishul_smi`:

```python
from trishul_smi import (
    CircularDependencyError,
    CodeGenError,
    CompilerConfig,
    CompileResult,
    FileReader,
    HttpReader,
    MibCacheError,
    MibCompiler,
    MibNotFoundError,
    MibSizeLimitError,
    NetworkError,
    ParseError,
    TrishulError,
    ValidationResult,
    WriterError,
    ZipReader,
    __version__,
    is_mib_file,
    is_mib_source,
    validate_mib,
)
```

`HttpReader` is resolved lazily via module `__getattr__` so `import trishul_smi` does
not pull `httpx` into memory unless HTTP fetching is used.

- `CompilerConfig` configures output formats, caching, HTTP behavior, text suppression,
  `dry_run`, `reproducible`, and optional JSON sidecars.
- `MibCompiler` orchestrates reading, parsing, resolving, and formatting.
- `FileReader`, `HttpReader`, and `ZipReader` provide MIB sources and can be combined on
  one compiler instance.
- `TrishulError` is the base class for the flat error hierarchy (`MibNotFoundError`,
  `MibSizeLimitError`, `ParseError`, `CircularDependencyError`, `NetworkError`,
  `CodeGenError`, `WriterError`, `MibCacheError`). `WriterError` carries optional
  structured `module: str | None` and `path: Path | None` attributes.

---

## Basic Usage

```python
import asyncio
from pathlib import Path

from trishul_smi import CompilerConfig, FileReader, HttpReader, MibCompiler


async def main() -> None:
    config = CompilerConfig(
        output_dir=Path("./out"),
        formats=["json"],
        dry_run=False,
        reproducible=True,
    )

    compiler = MibCompiler(config).add_reader(FileReader("/usr/share/snmp/mibs"))

    async with HttpReader(*config.sources) as http:
        compiler.add_reader(http)
        results = await compiler.compile("IF-MIB", "IP-MIB")

    for result in results:
        print(result.name, result.status, result.output_paths, result.source_path)


asyncio.run(main())
```

---

## Compile Results

`compile()` returns `list[CompileResult]`, including requested modules and resolved
dependencies.

- `compiled`: the module was parsed and any requested outputs were written.
- `cached`: the surviving module was served from the compiled-module cache (source-fingerprint match or compatible offline fallback); not re-parsed.
- `missing`: the module could not be found in any configured reader.
- `failed`: parsing, resolution, network, or output emission failed.

Each result also carries `output_paths`, `warnings`, `error`, `is_dependency`,
`missing_dependencies`, and `source_path` (the local `Path` that supplied the module, or
`None` for non-local sources).

v0.6.4 uses `cache_dir/compiled-python-v6/` (native schema 6). It does not
read, migrate or delete v0.6.3's schema-4 `compiled-python/`, earlier
`compiled/` entries, preview entries or Rust cache files. With no source and no new compatible entry,
the result is `missing`, even with `cache_ttl_days=0`. Before going offline,
compile with the source present in the desired mode and verify the results in
a fresh output directory. Downgrading to v0.6.3 uses its own preserved cache.
Pass the cache **root**, not the producer subdirectory, to `CompilerConfig`.
Setting `cache_dir=None` still disables this native cache. If you run both
older, unpatched producers, keep their cache roots separate.

---

## Dry Run and Reproducible Output

- `CompilerConfig(dry_run=True)` runs the full fetch, parse, and dependency-resolution
  pipeline without creating `output_dir` or writing any files (`output_paths` is always
  empty). Useful for pre-flight validation and `missing_dependencies` checks.
- `CompilerConfig(reproducible=True)` pins `generated_at` to a fixed epoch across module
  JSON and sidecars so repeated runs over the same source produce byte-identical files.

---

## Pre-Flight MIB Validation

For lightweight input validation (e.g. web uploads or filtering vendor directories without
resolving dependencies or writing output files), `trishul_smi` lazily exports four helpers:

```python
from pathlib import Path
from trishul_smi import ValidationResult, is_mib_file, is_mib_source, validate_mib

# Zero-Lark structural header sniffers (fast; reject binary/HTML/README/empty files)
assert is_mib_source("DEMO-MIB DEFINITIONS ::= BEGIN\nEND\n") is True
assert is_mib_file(Path("/usr/share/snmp/mibs/README.txt")) is False

# Parse-only validation (no dependency resolution or disk writes)
result: ValidationResult = validate_mib(Path("./VENDOR-MIB.mib"), permissive=True)
if result.valid:
    print(result.module_name, result.dialect, result.warnings)
else:
    print(result.is_mib, result.error, result.line, result.column, result.hint)

# JSON-serializable summary
payload = result.to_dict()
```

- `is_mib_source(text, *, max_scan_chars=65536) -> bool`: strips leading UTF-8 BOM and ASN.1
  `--` comments and checks for an anchored `<MODULE-NAME> DEFINITIONS ::= BEGIN` header
  without importing Lark.
- `is_mib_file(path, *, max_bytes=65536) -> bool`: checks that *path* is an existing non-empty
  regular file without NUL bytes, decodes UTF-8 (with Latin-1 fallback), and delegates to
  `is_mib_source()`.
- `validate_mib(source_or_path, *, permissive=False, is_path=None, max_mib_size=10485760) -> ValidationResult`:
  runs `is_mib_source()` first so non-MIB files fail fast with `is_mib=False` and
  `HINT_NOT_A_MIB`, then parses valid-header inputs with `SmiParser` and returns a frozen
  `ValidationResult`.

---

## JSON Sidecars

For library use, module JSON is the atomic artifact. Optional sidecars are enabled via
`CompilerConfig` flags:

```python
config = CompilerConfig(
    output_dir=Path("./out"),
    formats=["json"],
    emit_manifest=True,
    emit_oid_index=True,
)
```

- `emit_manifest=True` writes `manifest.json`.
- `emit_oid_index=True` writes `oid_index.json`.
- Both flags default to `False`.
- Both require one authoritative JSON writer. The built-in `json`, an installed
  entry-point alias for `JsonFormatter`, or an eligible subclass using its
  inherited renderer can supply it. For a subclass, set the flags before
  calling `compile()`, not during module writes. See [plugin output and sidecars](json-bundles.md#plugin-output-and-sidecars).
- Sidecars are emitted only after at least one JSON module is successfully written.
- Sidecars describe the final authoritative module files for the compile run, so overlapping
  source aliases do not create duplicate manifest rows or false duplicate-OID collisions.
- Authoritative module JSON and its sidecars share one `generated_at` value
  per `compile()` run. Supplemental plugin files can retain their own metadata.

See [JSON Bundle Contract](json-bundles.md) for the runtime guarantees around these files.
