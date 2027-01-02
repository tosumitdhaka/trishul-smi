# JSON Bundle Contract

`trishul-smi` JSON output is designed so downstream runtimes can consume compiled module
JSON directly. Runtime correctness does not depend on raw MIB files, raw MIB directories,
or importing `trishul-smi`.

---

## Core Contract

- A single compiled module JSON file such as `IF-MIB.json` is a valid usable artifact.
- A bundle is a logical set of compiled module JSON files, not a requirement for
  `manifest.json` plus `oid_index.json`.
- Valid bundle shapes include a single JSON file, a directory of JSON files, a directory of
  JSON files plus `manifest.json`, and a directory of JSON files plus both sidecars.
- Module JSON is the source of truth. Sidecars are derived metadata.
- When sidecars are emitted, they describe the final authoritative module files
  for that `compile()` run, not supplemental representations.
- `oid_path` is the canonical runtime OID representation.
- `oid`, when emitted, is the matching numeric dotted string derived from `oid_path`.
- A single module JSON file is therefore a valid degenerate bundle.

---

## Plugin output and sidecars

For ordinary output, select a registered format name (`-f NAME` or
`CompilerConfig(formats=[NAME])`); a formatter that supplies its own renderer
remains usable. Requesting a manifest or OID index is a stronger contract:
each module needs one authoritative, discoverable file containing canonical IR.

- The built-in `json` takes precedence when selected. Otherwise select a
  registered alias for `JsonFormatter`, or a zero-argument subclass that
  inherits its unchanged `format` method and whose filename suffix ends in
  lowercase `.json` (for example, `.compact.json`). Compact formatting is
  supported. Overriding `format` makes the plugin ineligible as the
  authoritative writer, even if its filename ends in `.json`.
- Two names for the exact built-in class are equivalent if their suffix and
  compact setting match. Other writers sharing the authoritative writer's
  destination are rejected for sidecars, treating case and trailing dots
  conservatively for portable filenames. Multiple distinct canonical
  providers without the built-in to select the primary are also rejected.
  Unrelated supplemental writers retain their existing write order, including
  last-writer behavior when they share a supplemental destination.
- If each module also produces another discoverable JSON file, request
  `--emit-manifest` when requesting `--emit-oid-index`. The manifest names the
  authoritative file; an index alone would leave consumers guessing.
  Supplemental outputs are not listed as additional modules.
- An inherited formatter used for ordinary output or as a supplemental
  writer keeps its constructor's metadata and text settings. If it is the
  authoritative writer, request sidecars **before calling `compile()`**:
  the compiler then supplies this run's metadata, actual parse mode and
  resolved type context, keeps the plugin's compact setting, and omits text
  if either the plugin or the caller requested `no_texts`. Built-in writers,
  exact-class aliases and prepared inherited bundle writers read the caller's
  `no_texts` and `reproducible` settings after source resolution, before
  rendering. The parse mode remains the one used for resolution.
- Built-in `json` and its exact-class aliases read the sidecar flags after
  module writes; the manifest flag is checked again after the index write.
  An inherited primary formatter can enable sidecars **between** calls. If
  neither flag was set at the start of a call, enabling one during its
  module writes raises `ValueError` before either sidecar is written:
  the existing module files used the plugin's ordinary metadata.
- If a mixed-output index write starts with its required manifest enabled,
  clearing the flag during that write does not suppress the manifest.
  Files are published individually: a later `WriterError` does not roll
  back earlier writes. Use a fresh output directory and check for errors
  before publishing it.

Built-in-only workflows still use `-f json`; no portable schema change or
downstream plugin support is required to read canonical bundles.

---

## Shared Metadata

The authoritative module files and their sidecars in one bundle share the
following metadata values. Supplemental plugin files are outside this guarantee:

- `schema_version`
- `producer_version`
- `generated_by`
- `generated_at`

`producer_version` tracks the installed `trishul-smi` package version that produced the
artifacts.

Module JSON remains authoritative for object, type, notification, and module metadata.

---

## `manifest.json`

- Optional bundle metadata requested by `CompilerConfig.emit_manifest=True`.
  An index that requires a manifest keeps that requirement once the write
  starts (see [plugin output and sidecars](#plugin-output-and-sidecars)).
- Lists only successfully emitted module JSON files.
- Lists each final emitted module file at most once, even when multiple requested or
  discovered source names compile to the same `MODULE.json`.
- Uses filenames rather than absolute paths so a bundle stays relocatable.
- References `oid_index.json` in `sidecars` when both sidecars are emitted.
- Emitted only when at least one JSON module artifact was successfully written.
- When compiled with `CompilerConfig.permissive=True` (`--permissive`), each module entry
  carries additive `"compile_mode": "permissive"` and `"warning_count"` (counting only the
  deterministic per-module parser warnings emitted on `<Module>.json`). On strict compiles
  both fields are omitted so strict `manifest.json` stays byte-identical.

`manifest.json` improves deterministic discovery, but it is not required for correctness.

---

## Permissive Compile Provenance

When a module is compiled in permissive mode (`CompilerConfig.permissive=True` /
`--permissive`), `trishul-smi` records additive, optional provenance metadata on the
emitted JSON artifacts while keeping `schema_version` backwards-compatible:

- **Module JSON (`<Module>.json`)**:
  - `"compile_mode": "permissive"` is always emitted.
  - `"warnings": [...]` is emitted when the module produced one or more deterministic
    per-module parser warnings (full, untruncated list from `MibModule.parser_warnings`,
    preserved across `MibCache` hits and deterministic under `--reproducible`).
  - Transient run-time/resolver notices (such as offline-cache fallback or alias-mismatch
    notices) remain on `CompileResult.warnings` for that run and are never written into
    `<Module>.json` or counted in `manifest.json`.
- **Bundle Manifest (`manifest.json`)**:
  - Each module entry includes `"compile_mode": "permissive"` and `"warning_count": <int>`
    so downstream consumers can filter or flag permissively compiled modules without opening
    every `<Module>.json`.
- **Strict Compiles (`permissive=False`, default)**:
  - All provenance fields (`compile_mode`, `warnings`, `warning_count`) are omitted so
    strict JSON output stays byte-identical to `v0.6.0`.

---

## Object-Level Value Metadata

Module JSON objects may carry additive, optional fields that let consumers render
SNMP values without re-reading raw MIB files. All three are absent when the
source module does not provide the data, so older consumers keep parsing the
JSON unchanged (the fields were introduced in v0.5.2 with `schema_version` still
`1.1`).

- `constraints` — the raw inline SYNTAX constraint, if any, as
  `{"kind": ..., "data": [...]}`. `kind` is `range`, `size`, `enum`, `bits`, or
  `union`. For `enum`/`bits`, `data` is an ordered list of `[label, number]`
  pairs; for `range`/`size`, an ordered list of `[low, high]` bounds (a single
  value like `(42)` is stored as `[42, 42]`; bounds may be the strings `MIN` /
  `MAX`).
- `enums` — an ordered `label → number` mapping derived from `enum`/`bits`
  constraints, e.g. `ifOperStatus` → `{"up": 1, "down": 2, "testing": 3, ...}`. Omitted
  for range/size/unions and for objects without constraints.
- `units` — the SMIv2 `UNITS` clause string, e.g. `igmpInterfaceQueryInterval` →
  `"seconds"`. SMIv1 has no UNITS clause, so this field never appears in SMIv1 output.

Examples — `ifOperStatus` from IF-MIB and `igmpInterfaceQueryInterval` from
IGMP-STD-MIB:

```json
"ifOperStatus": {
  "syntax": "INTEGER",
  "constraints": {"kind": "enum", "data": [["up", 1], ["down", 2], ["testing", 3], ["unknown", 4], ["dormant", 5], ["notPresent", 6], ["lowerLayerDown", 7]]},
  "enums": {"up": 1, "down": 2, "testing": 3, "unknown": 4, "dormant": 5, "notPresent": 6, "lowerLayerDown": 7}
}
```

```json
"igmpInterfaceQueryInterval": {
  "syntax": "Integer32",
  "units": "seconds"
}
```

The same data is available on TEXTUAL-CONVENTION type entries via `constraints`
(and `display_hint`); the `enums`/`units` convenience fields are object-level
only.

---

## `oid_index.json`

- Optional reverse-lookup accelerator emitted only when
  `CompilerConfig.emit_oid_index=True`.
- Derived from the emitted module JSON files, not an independent source of truth.
- Derived from the same final emitted module file set described by `manifest.json`.
- Uses the canonical numeric dotted runtime OID as each lookup key.
- Maps each unique OID to one object entry containing runtime-visible lookup data such as
  `module`, `object`, `class`, `object_type`, and `nodetype` for `OBJECT-TYPE` entries.
- Alias or duplicate source inputs must not create self-collisions that drop otherwise valid
  OID entries from the sidecar.
- Omits ambiguous duplicate OIDs rather than forcing consumers to pick an arbitrary winner.
- Emitted only when at least one JSON module artifact was successfully written.

`oid_index.json` improves lookup speed, but it is not required for correctness.

---

## Python API Example

```python
import asyncio
from pathlib import Path

from trishul_smi.compiler import MibCompiler
from trishul_smi.config import CompilerConfig
from trishul_smi.reader import FileReader

async def main() -> None:
    config = CompilerConfig(
        output_dir=Path("./out"),
        formats=["json"],
        emit_manifest=True,
        emit_oid_index=True,
    )
    compiler = MibCompiler(config).add_reader(FileReader("/usr/share/snmp/mibs"))
    results = await compiler.compile("IF-MIB")

asyncio.run(main())
```

If both flags are left at their defaults, `trishul-smi` emits only per-module JSON files.
These sidecars may be enabled either through `CompilerConfig` or through the CLI flags
`--emit-manifest` and `--emit-oid-index`.

## CLI Example

```bash
tsmi compile IF-MIB --mib-dir /usr/share/snmp/mibs --emit-manifest --emit-oid-index
```
