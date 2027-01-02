# Changelog

All notable changes to `trishul-smi` are documented here.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
Versioning follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---

## [Unreleased]

## [0.6.4] — 2027-01-01

### Fixed

- [#87](https://github.com/tosumitdhaka/trishul-smi/issues/87): strict parsing
  points to the terminal comma in an INTEGER named-number or BITS list and
  rejects it. Permissive parsing keeps the ordered values and reports a warning.
- [#95](https://github.com/tosumitdhaka/trishul-smi/issues/95): strict parsing
  rejects an uppercase-initial SMIv1 `TRAP-TYPE` descriptor. Permissive mode
  retains its spelling and warns; enterprise, variable order and numeric trap
  mapping are unchanged.

- [#95](https://github.com/tosumitdhaka/trishul-smi/issues/95): registered
  names for the canonical JSON formatter and eligible subclasses that inherit
  its renderer can produce bundle sidecars. Collisions with the authoritative
  output path and ambiguous writer selections are rejected; an OID index
  needs a manifest when there is more than one discoverable JSON path per
  module. Ordinary and supplemental plugins keep their own output settings
  and supplemental write order; an inherited bundle writer honors text
  redaction requested by either the plugin or the caller. Custom renderers
  remain usable for ordinary output. See the [bundle contract](json-bundles.md#plugin-output-and-sidecars).

### Changed

- The Python native cache uses schema 6 in `<cache_dir>/compiled-python-v6/`.
  Old results cannot bypass strict parsing. No old or foreign cache files are
  read, migrated or deleted. Recompile from source in the intended mode before
  going offline. The emitted portable JSON schema remains 1.1; the producer
  version is 0.6.4.
- Package metadata lists Python 3.14 and 3.15. The minimum remains Python
  3.10; the [installation guide](../README.md#installation) lists the tested
  operating-system/interpreter combinations.

### Known limitations

- This patch does not implement the closed [LibreNMS parity experiments](plans/v0.6.4_plan.md),
  change ambiguous OID ownership or address async filesystem performance. The
  [v0.6.3 timing report](v063-optimization-validation.md) describes that
  revision only, including its incomplete full comparison.

## [0.6.3] — 2026-12-31

Patch release notes. The maintainer elected to proceed with the release with the
separate full performance gate still HOLD; the measured uncertainty, missing
workloads and prior adverse evidence remain documented below.

### Added

- Add a [hosted release-comparison workflow](../benchmarks/README.md) for reviewed
  Python revisions. It checks equal outputs and resource qualification before timing;
  a skipped or inconclusive comparison does not certify a release.

### Fixed

- **Strict/permissive parser edge cases** ([#105], [#101]; thanks to [@bbckfy]):
  strict parsing rejects trailing hyphens in INTEGER enumeration and BITS labels
  and a comma immediately before the closing brace of an INDEX or OBJECTS list
  (both NOTIFICATION-TYPE and OBJECT-GROUP), with source-located errors.
  Permissive mode preserves the labels and members and emits line-numbered warnings.
  Regression tests retain acceptance of empty binary and hexadecimal OCTET STRING
  defaults (`''B`, `''b`, `''H`, `''h`) in both modes; Python already accepted
  these valid literals.
- **Resolver cache status matches surviving collision content** ([#84], [#82];
  thanks to [@Beehtrix]): when two sources declare the same module name, cache
  provenance now follows the surviving module, so a fresh winner reports
  `compiled` and a cached winner reports `cached`.
- **Qualified OIDs across circular imports** ([#80]): retry unresolved local
  and explicitly imported OID parents within each actual strongly connected
  import component before resolving downstream dependents. Resolvable chains
  now receive their absolute OIDs; missing parents and genuinely cyclic OIDs
  remain unresolved. Ordinary acyclic lookup and the unqualified lookup
  policy are unchanged.
- **Uppercase SMIv2 NOTIFICATION-TYPE descriptors** ([#100], notification
  bucket only): strict mode rejects them with a source-located error;
  `--permissive` retains non-reserved names with their original case,
  notification contents and line-numbered warnings. Reserved ASN.1/SMI
  keywords remain rejected in both modes. The same opt-in handling applies to
  member references in NOTIFICATION-TYPE OBJECTS and NOTIFICATION-GROUP
  NOTIFICATIONS: original spelling, order and duplicates are preserved. It
  does not change the existing trailing-comma rules in either context.

### Changed

- **Python native cache migration** ([#105]): the v0.6.2 schema was 2;
  v0.6.3 uses 4. Within the same default or explicit cache root,
  Python reads/writes only `compiled-python/`. The old `compiled/` folder is
  retained unchanged, not converted. Re-prime with source in the intended
  mode before going offline, even with TTL zero. Stale fingerprints now miss
  before rebuilding the in-memory model. Cached declared names must be valid,
  but may differ from source filenames. The portable JSON IR stays v1.1.
- JSON formatting reuses repeated textual-convention enum lookups within a
  single module format call and avoids normalizing known object classes.
  Byte-equality and operation counts were checked; these are not wall-time
  or memory benchmarks.
- Release workflow pins `softprops/action-gh-release` v3.1.1 ([#103]).
- README adds the XERJ Corpus Hub contributor badge.

### Performance

- Reduce repeated OBJECT-TYPE traversal, bounded dialect masking and numeric
  OID fanout work; avoid oversized temporary local-read allocations and
  unnecessary OID JSON formatting work. Keep existing parser diagnostics,
  size guard, resolver/IR/cache contracts and emitted bytes.
- [Optimization validation](v063-optimization-validation.md): the pinned
  9,640-outcome corpus matches the previous candidate in both modes.
  Incremental real16 cold strict native latency improved 2.93% from
  `affc0fe` to `ca1ed3d3`, with all four preregistered metric gates passing.
  The v0.6.2-to-optimized-runtime hosted
  comparison completed only 90/108 triplets (23/24 completed primary metrics
  passed; one baseline-noise HOLD). The full release performance gate
  remains on HOLD after an invalid baseline host-pressure observation;
  two panels lack completed measurements. No overall non-regression claim.

### Known Limitations

- Rust parser parity for supported empty binary/hexadecimal defaults and scoped
  notification grammar is a separate unreleased
  [Rust SMI PR #27](https://github.com/tosumitdhaka/trishul-smi-rust/pull/27)
  ([#101]); the Python change does not imply full cross-language parity.
- [#100] remains open: trailing commas before `FROM` in IMPORTS are not
  included, and the other vendor syntax buckets are deferred. The broader
  vendor/parser work in [#78] and strict enum/BITS trailing commas (#87)
  remain deferred.
- The [optimized runtime corpus and performance report](v063-optimization-validation.md)
  records 4,177 strict successes and 4,602 permissive successes among 4,820
  eligible direct targets per mode. Relative to v0.6.2, strict rejects four
  malformed inputs and blocks two dependents; permissive accepts six more
  targets. All 9,640 outcomes match the prior reviewed v0.6.3 runtime.
  PBN's unresolved member names remain unresolved.
  The [Dec 30 candidate report](v063-final-candidate-validation.md) and
  [earlier timing evidence](benchmarks.md) remain historical observations.
  Earlier CI cancellation and zero-candidate timing are not reclassified:
  optimized runtime CI and the evidence-only documentation checkpoint passed
  9/9 jobs, while full performance remains HOLD. The maintainer's release
  decision accepts that disclosed uncertainty, not a performance PASS.

---

## [0.6.2] — 2026-12-21

### Security

- **DNS rebinding / TOCTOU SSRF pinning in `HttpReader`** (#88): Resolve DNS once per URL/redirect hop, validate every returned IP against blocked/private ranges, and pin the validated IP on the outbound connection while preserving the `Host` header and TLS `sni_hostname`.
- **Single-open TOCTOU-free size check in `validate_mib()`** (#92): Open files once with `os.open(..., os.O_RDONLY | O_NONBLOCK)`, verify `stat.S_ISREG(os.fstat(fd).st_mode)`, wrap with `os.fdopen(fd, "rb")`, handle `IsADirectoryError`, and read at most `max_mib_size + 1` bytes.
- **Symlink containment in `_locate_local_source_path()` fallback loop** (#93): Verify `_is_within_local_dirs(candidate, (directory,))` before accepting fallback matches.

### Fixed

- **Paired ASN.1 inline comment (`-- text --`) handling** (#89): Unified comment regex `--[^-\r\n]*(?:-(?!-)[^-\r\n]*)*(?:--)?` across `smiv1.lark`, `smiv2.lark`, `smi_parser.py`, `diagnostics.py`, and `lint._FIX_TOKEN_RE` to match `validation.py` and `lint._LOC_TOKEN_RE`.
- **Bounded forward scan in `_find_finding_location()`** (#90): Constrained enum/BITS and `INDEX` scans to the current definition block boundary, falling back to the owner header when absent.
- **Iterative Tarjan SCC & condensation DAG ordering** (#91): Replaced recursive Tarjan SCC with an iterative implementation (preventing `RecursionError` on >1,000-node cycles) and topologically sorted chained cycles in `topological_sort_with_cycles()`.
- **Low-severity CLI & lint write hardening** (#95): Added Windows `PermissionError` retry in `lint._atomic_write()` (using `os.replace`) and offloaded it via `asyncio.to_thread`; guarded `iterdir()` with `OSError` handling in CLI `compile` discovery and `check`; switched CLI `convert` to atomic writes.

### Performance

- **Indexed token lookup & cached sources in `lint.py`** (#94): Added `_ModuleTokenIndex` in `_attach_locations()` (4.75× faster on 500 findings) and threaded `cached_sources` through `run_lint(fix=True)` to eliminate redundant disk reads.
- **Cached `import_reverse_map()` & memoized `_resolve_base_type()`** (#96): Shared per-module reverse import maps across `_run_reference_checks()`, `_iter_references()`, `_check_missing_imports()`, `_check_unused_imports()`, and `_check_undefined_types()`, and memoized `_resolve_base_type()` with in-place backtracking.
- **Queue-based blocking propagation, pre-resolved `FileReader` roots, single-open `ZipReader`** (#97): Replaced the fixed-point blocking loop in `compiler.py` with a `deque`-based reverse-dependency worklist; pre-resolved `FileReader` roots in `__init__`; avoided double-opening archives on cache miss in `ZipReader._search_zip()`.
- **Incremental throughput & memory optimizations** (#98): Used `orjson.loads` with stdlib `json` fallback in `watch._imports_from_json()`; added `compact: bool = False` option to `JsonFormatter` (27.8% smaller output on 500-object MIB); added `slots=True` to `MibModule`, `MibObject`, `MibType`, and `CompileResult` (11.9% less memory for 10,000 `MibObject` instances).

### Documentation

- Reworked the README and documented the v0.6.1 LibreNMS and PySMI benchmarks
  ([#77]); adopted the uniform centered Trishul header and aligned Rust package
  naming ([#79]).
- Added an import-free offline quickstart and clarified vendor compilation
  outcomes ([#83]); added the v0.6.1 workflow GIF and downloadable MP4 ([#85]).

### Deferred

- **Strict-mode trailing commas in INTEGER enums / BITS lists** (#87): Existing tests explicitly assert strict-mode backwards compatibility (`test_strict_lowercase_trailing_comma_remains_backwards_compatible`, `test_bits_trailing_comma_smiv2`).
- **`CompilerConfig.__post_init__` `JsonFormatter` subclass check** (#95.1): `CompilerConfig.formats` holds string format names rather than formatter classes; validating plugin subclasses belongs in the formatter registry.
- **`trap_type_assignment` calling `_validate_descriptor`** (#95.3): Existing strict-mode SMIv1 tests (`TestTrapType.test_trap_type_parsed`, `TestOptionalClauses.test_trap_with_variables_parsed`) use uppercase `TRAP-TYPE` descriptors (`LINK-DOWN`, `LINK-UP`).

---

## [0.6.1] — 2026-12-08

### Added

- **Fast input MIB file validation & `tsmi check` CLI** (#71, #74):
  - Added zero-Lark structural sniffers `is_mib_source()` and `is_mib_file()`, frozen
    `ValidationResult`, and parse-only `validate_mib()` API lazily exported from `trishul_smi`.
  - Added `tsmi check PATH... [--fast] [--permissive] [--format text|json]` for fast
    pre-flight MIB validation without dependency resolution or disk writes.
  - Added `HINT_NOT_A_MIB` diagnostic in `trishul_smi.parser.diagnostics` for explicit
    non-MIB inputs while preserving `HINT_MISSING_END` and `HINT_UNDERSCORE_IDENTIFIER`.
- **Permissive compile provenance in JSON IR & `manifest.json`** (#72, #76):
  - Emits additive `"compile_mode": "permissive"` and full deterministic parser
    `"warnings"` on `<Module>.json` (and `"compile_mode"` + `"warning_count"` per module
    in `manifest.json`) when compiled with `--permissive` (`CompilerConfig.permissive=True`).
  - Strict compiles omit all provenance fields so strict JSON output stays byte-identical
    to `v0.6.0`; transient resolver notices (e.g. offline-cache fallback) never leak into
    `<Module>.json` or `manifest.json`.

### Changed

- **Smart `--mib-dir` non-MIB skipping** (#71, #74): `tsmi compile -d`, `tsmi lint -d`,
  and watch-mode adoption now skip non-MIB files (`README.txt`, `LICENSE.txt`, HTML error
  pages, binary files) during directory auto-discovery while explicit non-MIB requests still
  fail loudly with `HINT_NOT_A_MIB`.

---

## [0.6.0] — 2026-12-06

### Added

- **Contextual parse failure diagnostics** (#47, #66): `ParseError` now reports source
  line/column coordinates, a formatted source excerpt with caret indicator, and actionable
  RFC 2578 hints (e.g. for uppercase-initial enum/BITS labels and malformed ASN.1 syntax).
- **Opt-in permissive SMIv2 mode** (#65, #67, #70): added `--permissive` on `tsmi compile` and
  `tsmi lint` (and `CompilerConfig.permissive`) to accept non-strict vendor SMI constructs —
  uppercase-initial enumeration/BITS labels, uppercase `OBJECT-TYPE`/`OBJECT IDENTIFIER`/
  `MODULE-IDENTITY`/`OBJECT-IDENTITY` descriptors and OID arc references, and trailing
  commas in `SEQUENCE` definitions — with non-fatal line-numbered warnings instead of parse
  errors, plus strict/permissive cache-key isolation in `MibCache` and enriched strict-mode
  diagnostics (`HINT_UPPERCASE_DESCRIPTOR`, `HINT_SEQUENCE_TRAILING_COMMA`).
- **Reproducible LibreNMS vendor corpus script** (#70): added `scripts/test_vendor_corpus.py`
  (shallow sparse checkout across standard + 9 vendor MIB corpora with strict vs permissive
  comparison and rescued counts).
- **SMIv2 lint conformance checks, profiles & SARIF 2.1.0 output** (#46, #48, #68):
  - Added `duplicate-enum-label` (`error`) to the default `core` profile.
  - Added the opt-in `--profile strict` SMIv2 conformance profile with
    `invalid-named-number-label`, `identifier-length`, `duplicate-enum-value`, and
    `invalid-index-reference`.
  - Added `--profile core|strict`, `--select`, and `--ignore` rule filtering on `tsmi lint`.
  - Added optional `line` and `column` location metadata on `LintFinding`.
  - Added `--format sarif` emitting SARIF 2.1.0 output for GitHub Code Scanning and CI tools.
  - Added [`docs/smilint-conformance.md`](smilint-conformance.md) documenting the `smilint`
    levels 1–9 conformance matrix and profile rationale, plus the approved issue #48 label
    validation PDR (#63).

### Changed

- **Zero-framework `--version` / `-V` / `version` CLI fast path** (#69): routed `trishul-smi`,
  `tsmi`, and `python -m trishul_smi` through `trishul_smi.cli.entrypoint:main` (with lazy
  `trishul_smi.cli` exports), printing `trishul-smi <version>` directly from
  `trishul_smi.version.VERSION` without importing `typer`, `click`, `rich`, `asyncio`, `ssl`,
  or `importlib.metadata`.

### Fixed

- **Hidden-dotfile skipping in `--mib-dir` auto-discovery** (#70): `tsmi compile` and `tsmi lint`
  now skip hidden dotfiles (such as `.gitkeep` and `.DS_Store`) when discovering MIBs from
  `--mib-dir`, matching `watch.py`.

---

## [0.5.5] — 2026-12-05

### Added

- **TC-derived `enums` on JSON IR `OBJECT-TYPE` nodes** (#44, #59): `_resolve_tc_enums()`
  threads `enum`/`bits` constraints from referenced `TEXTUAL-CONVENTION` and derived types
  (local or imported) onto all emitted `OBJECT-TYPE` nodes (both scalars and table columns)
  in JSON IR.
- **Graceful circular-import handling** (#45, #59): added `topological_sort_with_cycles()`
  to condense cycles via Tarjan strongly connected components (SCCs) instead of aborting on
  cyclic MIB imports, emitting deterministic order alongside non-fatal cycle warnings in
  `MibResolver` (`topological_sort()` remains strict and backwards-compatible).
- **Public `source_fingerprint()` helper** (#42, #59): exposed `source_fingerprint` as a
  public helper in `trishul_smi.resolver.resolver` and reused it in `trishul_smi.lint`.

### Changed

- **Parser, resolver & JSON formatter performance** (#61):
  - Replaced multi-pass character scanning in `SmiParser` preprocessing with single-pass
    regex masking (`_mask_quotes_and_comments`).
  - Switched Lark grammars (`smiv1.lark`, `smiv2.lark`) to inline LALR transformation
    (`transformer=` on `Lark` with `reset()` in `finally`), eliminating intermediate parse
    tree construction and `@v_args(meta=True)` overhead.
  - Added a Python-, Lark-version-, and grammar-hash-keyed LALR parser disk cache with
    thread-locked reads/writes (`_LARK_CACHE_LOCK`) and corrupt-cache self-healing.
  - Dispatched wave parsing as a single batch per wave (`_parse_wave_batch`) off-loop on
    `_PARSE_EXECUTOR` in `MibResolver` to cut per-module thread-pool dispatch overhead.
  - Cached cross-module import maps in `JsonFormatter` and streamlined
    `_compact_int_arrays`.
- **CLI startup latency & RSS optimization** (#62):
  - Deferred `rich.console.Console` behind a lightweight `_LazyConsole` proxy in
    `trishul_smi/cli/main.py`, disabled `typer` rich help markup (`rich_markup_mode=None`),
    and deferred `asyncio`, `signal`, and `importlib.metadata` imports.
  - Extended PEP 562 lazy exports in `trishul_smi/__init__.py` to `CompilerConfig`,
    `CompileResult`, `FileReader`, and `ZipReader` so `--version`, `version`, and `--help`
    avoid loading `rich`, `asyncio`, and `ssl`, while `lint --format json` avoids loading
    `rich` on the happy path (it still uses `asyncio.run`).

### Fixed

- **Watch mode `Ctrl-C` exit contract** (#42, #59): preserved the exit-1 contract when a
  `KeyboardInterrupt` escapes `stop_event` while tracked modules are still `failed`,
  `missing`, or `stale`.

---

## [0.5.4] — 2026-12-05

### Added

- **CLI `--version` / `-V` flag** on the root `trishul-smi` / `tsmi` command, with
  single-source fallback to `trishul_smi.version.VERSION`.
- **`tsmi convert --no-texts --reproducible`**: parity with `tsmi compile` for lean and
  byte-identical JSON conversion output.
- **Structured `WriterError` metadata**: optional `module` and `path` keyword attributes on
  `WriterError`, passed by `MibCompiler` and consumed directly by watch mode.
- **Public package exports**: `MibSizeLimitError`, `NetworkError`, and `CodeGenError` are
  now exported from `trishul_smi.__all__` (with cached lazy `HttpReader` and `__dir__`);
  `FormatterProtocol`, `JSON_IR_SCHEMA_VERSION`, `JsonArtifactMetadata`, and
  `make_json_artifact_metadata` are exported from `trishul_smi.output`; `FormatterProtocol`
  is `@runtime_checkable`.
- **Type-level `enums` and `class` distinction in JSON IR**: `TEXTUAL-CONVENTION` and
  derived types now emit `enums` when constrained by `enum`/`bits`, and distinguish
  `"textualconvention"` vs `"typeassignment"`.
- **Offline release gate**: `scripts/run_release_gate.py --offline` runs the wheel smoke
  test against a local fixture MIB without network access.
- **Security policy & CI hardening**: added `SECURITY.md`, `.github/dependabot.yml`,
  SHA-pinned GitHub Actions, job-scoped `permissions`, `bandit` security check, and
  Windows/macOS CI matrix coverage.

### Changed

- **Performance & concurrency hardening**: persistent bounded `_PARSE_EXECUTOR` for
  parallel wave parsing, deferred CLI/package imports for faster cold-start latency, lazy
  entry-point loading in `resolve_formatter()`, $O(N)$ adjacency-list BFS `resolve_oids()`,
  compact schema-v2 `MibCache`, atomic `fetch_with_source()` reader attribution, locked
  ZIP central-directory indexing, deterministic plugin sorting, and Hatchling dynamic
  versioning from `trishul_smi/version.py`.
- **Packaging & coverage**: removed unused `jinja2` runtime dependency, added `build>=1.0`
  to `dev` extras, and included `trishul_smi/cli/*` in the 95% coverage gate.

### Fixed

- **Security, parser, linter, cache, Windows & CLI hardening**:
  - Enforced `validate_mib_name()` (250-char cap) and resolved-path symlink containment
    across `FileReader`, `MibCache`, `HttpReader`, and `MibResolver`.
  - Added SSRF protection (IPv4/IPv6/NAT64/6to4/Teredo + DNS + `https -> http` downgrade
    blocking), manual redirect cap, per-attempt deadline, and retry/encoding fixes in
    `HttpReader`; directory-entry skipping, entry/nested-archive caps, and in-memory
    `BytesIO` nested reads in `ZipReader`; bounded reads and AST recursion guards in
    `PySNMPReader`.
  - Hardened parser preprocessor (`_normalize_wrapped_comments` fallback-only, ASN.1 `""`
    string handling, `_strip_macro_bodies` ASN.1 boundaries, SMIv2 dialect detection),
    `smiv1.lark` `MIN`/`MAX` range terminals, RFC 2576/3584 `TRAP-TYPE` `<enterprise>.0.<n>`
    OIDs, and `lint --fix` comment-preserving `IMPORTS` edits, alias resolution, and
    `SEQUENCE`/`CHOICE`/compliance/capabilities/`DEFVAL` reference preservation.
  - Fixed `watch.py` mid-compile edit drops and dotfile adoption; fixed Windows cp1252 CLI
    output (`_ensure_utf8_streams`) and concurrent `WinError 5` atomic replace retries.
  - `lint --format json` writes UTF-8 JSON bytes directly to `sys.stdout.buffer` (bypassing
    Rich) so `FORCE_COLOR=1` or TTY settings never inject ANSI escapes into JSON.
  - All-invalid `--mib-dir` paths without `--online` now exit `2` with a clear error instead
    of crashing later with `No readers registered`.
  - Unresolved `table` (`SEQUENCE OF`) and `row` (`SEQUENCE`) objects are no longer
    misclassified as `"scalar"` in `derive_nodetypes()`.
  - `oid_index.json` logs a warning listing colliding OIDs and modules when duplicate OIDs
    are omitted; plugin `FILE_SUFFIX` values are validated against path-traversal characters.
  - Revision descriptions in `module_metadata` are normalized consistently via `_norm_desc`;
    SMIv2 date regex accepts strictly 2- or 4-digit years.

---

## [0.5.3] — 2026-09-29

### Added

- **Watch dependency recovery** (#38): a module that failed on an unresolved import is
  recompiled (with its dependents) when the missing dependency's file later appears in
  `--mib-dir`. Deleting a watched source invalidates the module and its dependents, marks
  affected outputs stale and prints their paths — the offline compiled-module cache
  fallback can no longer mask a confirmed local deletion — and existing outputs are never
  deleted. Restoring the file recovers on the next cycle.
- **Watch actual-source tracking** (local review C2): the watched set is keyed by the
  actual local file that supplied each module (`CompileResult.source_path`, plumbed from a
  new `local_path()` reader method through `ResolveResult.source_paths`), so misnamed
  files (stem ≠ declared module name) are polled and editing them recompiles the module
  and its dependents.
- **Watch exit contract** (#40): `tsmi compile --watch` exits 1 when stopped if any
  watched module is still failed, missing, or stale; a successful recovery clears the
  state. The contract (state at stop, not history) is documented in `docs/cli.md`.
- **Source-identity guard for `lint --fix`** (#36): before editing a local file, the fixer
  compares its decoded source fingerprint with the fingerprint of the source that produced
  the resolved module (recorded per module in `ResolveResult.source_fingerprints`);
  mismatches and offline-cache-fallback modules are refused. A caller-supplied reader with
  a same-named, different local file is never edited.
- **Module-scoped OID resolution** (#39): symbolic OID parents resolve in the importing
  module's namespace — own module first, then the explicitly imported provider (mapped
  through the requested-name alias map), then well-known roots, then a unique provider in
  the resolved closure for legal unimported references; ambiguous names stay unresolved.
  Dependency ordering and cycle detection map import edges through the alias map, so a
  misnamed provider file can no longer sort after its importer.

### Fixed

- **Repeated `FROM`-clause merging** (#37): clauses importing from the same module now
  merge union-style in source order (previously last-wins, blinding lint and `--fix` on
  the legal multi-clause form).
- **Macro/TC use counting in lint** (#37): an imported `TEXTUAL-CONVENTION` macro counts
  as used when the module defines TCs, and symbols used only inside macro-definition
  bodies (e.g. `SNMPv2-CONF`'s `ObjectName`/`ObjectSyntax`/`NotificationName` in its
  `MODULE-COMPLIANCE`/`AGENT-CAPABILITIES` bodies) count as uses. Corpus false-positive
  `unused-import` warnings drop 650 → 450; `IPV6-TC` and `SNMPv2-CONF` are at zero.
- **Import-free SMIv2 root modules mislabeled `SMIv1`** (#41): the dialect selected by
  auto-detection is carried into `MibModule.language`; a module with `MODULE-IDENTITY`
  but no `IMPORTS` is emitted as `language: "SMIv2"`.
- **Module-level `missing-description` rescope**: "object-bearing" now requires actual
  `OBJECT-TYPE` assignments or notifications; OID-registry/root modules (`SNMPv2-SMI`,
  `JUNIPER-EXPERIMENT-MIB`) are no longer false-flagged. Zero module-level findings on
  the 412-module corpus.
- **Output write failures are failures** (#40): a module file write error (e.g. a
  directory at the output path) raises `WriterError` and the compile CLI exits 1 instead
  of reporting the module as compiled with a warning. Formatter plugin errors remain
  non-fatal warnings (plugin contract unchanged).
- **`lint --fix` hardening** (#36): an edit-overlap invariant failure now degrades to
  per-module `left` findings instead of aborting the whole run, and removing a sole-line
  import clause retains its trailing comment as a standalone comment line.
- **`tsmi convert` output-path validation** (local review C1): the module name parsed
  from `exportSymbols()` is validated with `validate_mib_name()` before constructing the
  output path — crafted names such as `../outside` fail without writing anything outside
  `--output-dir`.

---

## [0.5.2] — 2026-09-28

### Added

- **`tsmi lint --fix`**: mechanical auto-remediation for the two fixable check kinds —
  type-role `missing-import` (adds the missing `FROM` import when the symbol resolves
  to exactly one provider module in the closure; ambiguous/unresolvable symbols are
  reported, not fixed) and `unused-import` (removes the symbol; drops the clause or
  the whole IMPORTS block when it empties). Local `--mib-dir` files only; HTTP/ZIP
  sources are report-only. Safety rules, each pinned by a dedicated test: idempotency,
  byte-preservation of untouched lines (span edits confined to the IMPORTS block),
  rollback-on-unparseable (re-parse after edit), and atomic temp-file-rename writes.
  SMIv1 modules with `EXPORTS … ;` before `IMPORTS` are handled (#31).
- **`tsmi lint --fix --diff`**: unified diffs of what would change; writes nothing.
  Dry-run exit codes reflect the hypothetical outcome (the working tree is
  unchanged) — CI gating must use plain `tsmi lint` or `--fail-level error`
  (#31).
- **Object-level `enums` in the JSON IR**: ordered label→number mappings for
  INTEGER/BITS inline constraints (e.g. `ifOperStatus` → `{"up": 1, "down": 2, …}`),
  enabling value-level rendering in consumers (#35).
- **Object-level `units` in the JSON IR**: the UNITS clause (e.g. `"bits/second"`,
  `"octets"`), threaded from the grammar through the transformer and the MibCache
  round-trip into the emitted JSON. SMIv1 has no UNITS clause (#35).
- **Object-level `constraints` in the JSON IR**: numeric ranges and size limits are
  now contract-pinned and documented in `docs/json-bundles.md` (the field itself
  predates this release; DISMAN-PING-MIB `pingCtlDataSize` carries
  `units: "octets"`, range `0..65507`) (#35).
- **Lint/IR additions are additive**: `schema_version` stays `1.1` per the bundle
  compatibility policy; older consumers load the enriched JSON unchanged (verified
  against trishul-snmp 0.5.1) (#35).

### Fixed

- **`missing-description` scoping**: the module-level check fires only on
  object-bearing modules; legal TC-only modules without MODULE-IDENTITY
  (`SNMPv2-TC`, `SNMPv2-CONF`, `IPV6-TC`) are no longer false-flagged. The 412-module
  corpus re-lint shows zero module-level findings on TC-only modules; genuine
  module-level findings on object-bearing modules still fire (#34).
- **BITS inline constraints no longer dropped**: the transformer now threads
  `named_bits` into `MibObject.constraints`, so BITS objects gain
  `constraints`/`enums` like INTEGER enums (#35).
- **Release-gate coverage detection**: the gate's coverage step now fails when
  pytest-cov prints a `FAIL Required test coverage` marker, not only on a non-zero
  exit code. coverage.py's fail-under exit check rounds to default precision, so a
  total in [94.5, 95.0) previously printed FAIL but exited 0 — silently passing the
  gate (observed at 94.93% during this release's preparation).

---

## [0.5.1] — 2026-09-24

### Added

- **`tsmi lint` no-name mode**: lint the whole `--mib-dir` discovery set when no MIB
  names are given, mirroring compile's discovery semantics (stem dedup, first
  `--mib-dir` wins). The discovery notice is routed to stderr so `-f json` stdout
  stays a single clean machine-readable document (#26).
- **`tsmi lint --fail-level {error,all}`**: CI gating — `error` exits 1 only on
  error-severity findings (warnings report but exit 0 when error-free); default
  `all` preserves existing behavior. JSON output is byte-stable across levels (#27).
- **`tsmi compile --list-formats`**: list built-in and discovered plugin output
  formats; exits 0 with no MIB names or `--mib-dir` required (#28).
- **Watch mode auto-adopt**: new files appearing in `--mib-dir` mid-watch join the
  watch set and get an initial compile folded into the next debounced cycle; a new
  file that fails to parse surfaces as a `failed` result row without stopping the
  watcher. Removed files remain notice-only (#29).
- **Two additive lint checks**: `missing-status` and `missing-description`
  (warning severity; type-level checks scoped to TC-shaped types to avoid
  false positives on plain type assignments) (#30).

### Fixed

- **Plugin-provided `pysnmp` unblock**: `CompilerConfig` no longer hard-rejects the
  `pysnmp` format name before the formatter registry is consulted — a plugin
  registered under the `trishul_smi.formatters` entry-point group can now provide
  it end-to-end via the CLI. Without a plugin, the actionable removal guidance
  (JSON bundle output, `tsmi convert` unaffected, the `trishul-smi-pysnmp`
  package) surfaces at formatter resolution with exit 2 (#32).
- **Python 3.13 CI**: the `_flaky_stat` test shim now forwards stdlib kwargs
  (`follow_symlinks` on 3.13+), fixing the `CI` workflow's 3.13 matrix leg that
  had been failing on every push since v0.4.9. The release checklist now requires
  verifying all workflows green on the pushed commit (#33).

---

## [0.5.0] — 2026-09-23

### Removed

- **pysnmp `.py` output format** (breaking; follow-up to the v0.4.10 deprecation, #24) —
  `PysnmpFormatter` and `-f pysnmp` are removed. Selecting the format now raises an
  actionable error pointing at the JSON bundle output. `tsmi convert` (reading existing
  pysnmp `.py` files) is unaffected.

### Added

- **`tsmi lint`** — MIB validation over the existing resolve pipeline (no new parse path).
  Five checks: `missing-import` (severity is reference-role dependent: type-role references
  are errors, member/OID-role references are warnings), `undefined-type`,
  `unresolvable-oid` (errors); `unused-import`, `duplicate-oid-arc` (warnings). Text and
  JSON output (`--format`), exit codes 0 (clean) / 1 (findings or unresolved modules) /
  2 (usage/config errors).
- **Watch mode (`tsmi compile --watch`)** — debounced mtime polling with no new runtime
  dependencies. On change, recompiles only the changed module and its transitive
  dependents (invalidation set derived from the dependency graph); the watch set is
  cumulative across cycles, so no module ever silently stops being polled. Clean Ctrl-C
  exit with a run summary.
- **Plugin formatters** — third-party output formats via the `trishul_smi.formatters`
  entry-point group. Resolution is built-ins-first (a plugin cannot shadow `json`);
  unknown format names raise an error listing built-in and discovered formats; broken
  plugins are skipped with a warning. Doubles as the escape hatch for the pysnmp `.py`
  removal.

### Fixed

- **Offline-fallback staleness (v0.4.10 review M1)** — a cached misnamed alias served by
  the offline fallback no longer beats a genuinely fetchable source arriving in the same
  wave: the fresh fetch now wins, with the module-name collision warning. A fresh fetch
  that fails to parse keeps the fallback entry (with a warning) instead of emitting a
  contradictory cached-and-failed result pair for the same module.

---

## [0.4.10] — 2026-09-22

### Deprecated

- **pysnmp `.py` output format** (#24; resolves the posture question in #14) — constructing
  `PysnmpFormatter` emits a `DeprecationWarning` and `--format pysnmp` prints a CLI
  deprecation notice. The format is frozen (no behavior fixes; known escaping/`_pyid`
  gaps accepted as-is); use the JSON bundle output (`--format json`, optionally
  `--emit-manifest` / `--emit-oid-index`). Removal is targeted at **v0.5.0**. `tsmi
  convert` (reading existing pysnmp `.py` files) is unaffected.

### Added

- **Offline cache fallback** — when a source is merely not-found (`MibNotFoundError`),
  the resolver serves a warm, non-expired cache entry with a "source unavailable"
  warning, restoring offline/air-gapped compiles lost to v0.4.9's fetch-first
  fingerprinting. Transport failures (`NetworkError`) never fall back.
- **`--reproducible`** — new `CompilerConfig.reproducible` flag + CLI option pins
  `generated_at` to a fixed epoch, making module JSON, `manifest.json`, and
  `oid_index.json` byte-identical across runs.
- **Bundle compatibility policy (#16)** — documented in architecture.md: `schema_version`
  bumps only on breaking IR changes; `producer_version` always equals the package
  version; consumers accept `schema_version` ≤ their highest supported version and must
  reject higher. Contract tests pin the metadata block and the 1.1 ↔ ≥ 0.4.0 pairing.

### Fixed

- **Alias skip-path discard is now warned** — a successfully-fetched file whose declared
  name was already claimed by an earlier file in the wave emits a collision warning on
  the surviving module (was silent first-wins).
- **Nested-zip aggregate cap is recoverable** — budget exhaustion logs a warning and
  yields `MibNotFoundError` (the reader chain falls through to the next source) instead
  of aborting the whole compile; per-entry `max_mib_size` overruns remain fatal.
- **Non-UTF-8 MIB files** — local files that are not valid UTF-8 are decoded losslessly
  as latin-1 with a logged warning (was silent `errors="replace"` corruption).
- **`ReaderChain`** no longer relies on an `assert` that vanishes under `python -O`.
- **Failed `compile()` no longer poisons the compiler** — a `compile()` rejected before
  any work (no readers registered) leaves `add_reader()` usable; the documented
  `RuntimeError` guard applies only after a real compile.

### Removed

- **`MibModule.source_text`** (never populated; Python-API removal).
- **`JsonFormatter.set_artifact_metadata()`** (dead API since v0.4.9's per-run formatters).
- **`parser/grammar/common.lark`** (imported by neither grammar; terminals triplicated).

### Changed

- **Lazy `HttpReader` imports** — `import trishul_smi` no longer pulls httpx into the
  process (PEP 562 lazy attribute in both `trishul_smi` and `trishul_smi.reader`);
  `from trishul_smi import HttpReader` still works.
- **`add_reader()` now actually raises `RuntimeError`** after `compile()` has been
  invoked (was documented but unimplemented).
- `_compact_int_arrays` safety invariant documented + adversarial regression tests
  (emitted bytes unchanged).

### Known Limitations

- **Offline-fallback staleness edge case**: if a cached misnamed alias is served offline
  in the same wave in which the genuine module's source becomes fetchable, the stale
  cached entry wins and the fresh fetch is discarded (with warnings). Narrow, disclosed
  by three explicit warnings, tracked for v0.5.0.
- FileReader (latin-1 decode) and HttpReader (UTF-8 decode) produce different
  fingerprints for the same non-UTF-8 bytes — a cache entry written via one misses via
  the other.

---

## [0.4.9] — 2026-09-22

### Fixed

- **Off-loop parsing (#19)** — `MibResolver` now runs `SmiParser.parse` via
  `asyncio.to_thread`, so CPU-bound Lark parsing no longer stalls the event loop (and all
  concurrent coroutines) in embedded async services. CLAUDE.md / AGENTS.md /
  architecture.md now describe the thread-pool offload as reality (#23, item 1).
- **Concurrent-compile safety (#20)** — `MibCompiler.compile()` no longer mutates shared
  formatter state (per-run `JsonFormatter` instances carry each run's artifact metadata);
  `MibCache` writes use `tempfile.mkstemp` (a predictable `.tmp` name could interleave
  bytes from two processes sharing a cache dir and corrupt an entry through the atomic
  rename); cache reads treat any `OSError` as a miss instead of crashing the compile.
- **Cache staleness (#12)** — compiled-module cache entries record a sha256 fingerprint
  of the source text; the resolver fetches the source first and parses only on a
  fingerprint miss, so an updated MIB file can never serve a stale entry.
- **Alias edge cases (#25)** — two requested files declaring the same module name now emit
  a collision warning on the surviving module; requesting both a misnamed file and its
  declared name no longer produces a contradictory `compiled` + `missing` pair (single
  consistent result, exit 0).

### Added

- **`cached` compile status (#15)** — modules served from the compiled-module cache
  report `status="cached"` (CLI renders ♻ and an `N cached` summary segment); a success
  state — the exit-code contract is unchanged.
- **Nested-zip aggregate scan cap** — nested-archive extraction per top-level fetch is
  capped at 4 × `max_mib_size` (v0.4.8 review residue: per-entry bounds alone left
  unbounded time/churn for many-small-nested-zip archives).

### Changed

- **HttpReader: raw-body cache removed (breaking Python-API change)** — the `cache_dir`
  constructor parameter is removed (the raw cache had been write-only since the v0.4.8
  ETag removal); `cache_ttl_days` is accepted but deprecated (`DeprecationWarning`; use
  `CompilerConfig.cache_ttl_days`, which drives the compiled-module cache).
- **Cache-hit behavior (#12 trade-off)** — a warm cache no longer avoids the source fetch
  (the cache saves parsing only), and a warm cache can no longer serve a compile when the
  source is unreachable. Both are consequences of fetch-first fingerprint checking.

### Known Limitations

- Offline/air-gapped recompiles from a warm cache are no longer possible (fetch-first
  fingerprint design); a fallback that serves the cached module with a warning when the
  source fetch fails is tracked in the v0.4.10 plan.
- Aggregate nested-zip exhaustion raises `MibSizeLimitError` for the whole run; a
  legitimate bundle of many small nested zips can trip the 4× heuristic (tracked in the
  v0.4.10 plan).

---

## [0.4.8] — 2026-09-22

### Fixed

- **ZipReader nested-archive size enforcement** — nested archive reads are bounded by
  `max_mib_size` at every depth; a nested zip bomb raises `MibSizeLimitError` before
  extraction instead of exhausting memory (#17).
- **HttpReader fetch semantics** — responses are consumed as a stream and aborted as soon
  as the byte count exceeds `max_mib_size` (previously the full body was buffered before
  the check, so a chunked or lying server defeated the limit); a 404/410 on the GET is
  authoritative for `MibNotFoundError` — the HEAD pre-check that misreported
  HEAD-challenged servers as "not found" is gone (#18).
- **`--online` help text** — now names the actual default sources (`mibs.pysnmp.com` +
  `mibbrowser.online`) (#23, item 2).

### Changed

- **HttpReader ETag/304 machinery removed** — the in-memory ETag cache could never fire
  across runs (the reader lives for one compile); dead code deleted. The compiled-module
  `MibCache` remains the effective cross-run cache (#18).
- **HTTP redirects are followed** (`follow_redirects=True`): a 301/302 to an existing MIB
  resolves instead of surfacing as `NetworkError` (review follow-up to #18).

### Security

- **MIB-name validation at the CLI boundary** — explicit and discovered names are
  validated against `^[A-Za-z0-9][A-Za-z0-9._-]*$`; path traversal
  (`trishul-smi compile ../../etc/passwd -d .`) and URL-steering names are rejected with
  exit code 2 before any fetch (#22). First catch in the wild: a junk-named `$.mib` in the
  local corpus (real content: UUID-TC-MIB), since renamed.

### Known Limitations

- The raw-body disk cache under `cache_dir/raw/` is write-only (nothing reads it back);
  removal is planned for v0.4.9.
- Nested-zip scanning is bounded per entry but not in aggregate — an archive with many
  small nested zips can still cause bounded-memory time/disk churn (tracked for v0.4.9).

---

## [0.4.7] — 2026-09-22

### Fixed

- **Quote/comment-aware macro stripping** — the words `MACRO`/`END` inside `DESCRIPTION`
  strings or `--` comments can no longer trigger macro-body stripping, which previously
  swallowed module content or injected a bare `END` token. The tightened
  `MACRO ::= BEGIN` anchor also stops module names containing `MACRO` (e.g. `X-MACRO-MIB`)
  from being mistaken for macro assignments (#11).
- **SMIv1 TRAP-TYPE completeness** — `TRAP-TYPE` definitions now retain `ENTERPRISE`
  (symbolic or numeric), the full resolved OID (enterprise chain + trap number),
  `DESCRIPTION`, and the `VARIABLES` list in compiled JSON output; all fields round-trip
  through the compiled-module cache (#13).
- **Declared-name reconciliation for misnamed files** — a module whose declared name
  differs from the name it was requested under is re-keyed by its declared name, recorded
  as an alias, and surfaced with a pysmi-style warning. Fixes phantom fetches,
  falsely-blocked dependents (importing either the requested or the declared name),
  inconsistent `CompileResult` naming / `is_dependency`, and cache misses on later runs
  (#21).

### Changed

- **Imports-driven dialect detection** — dialect is decided from `FROM` import targets on
  a quote/comment-masked copy of the source, so a comment or `DESCRIPTION` mentioning
  `SNMPv2-SMI` can no longer force the SMIv2 grammar onto an SMIv1 module. Root SMIv2
  modules without any imports (e.g. `SNMPv2-SMI` itself) fall back to SMIv2-only
  construct keywords (part of #24; remaining #24 items planned for v0.4.10).

### Added

- `MibObject.enterprise` and `MibObject.trap_number` model fields, serialised through
  the compiled-module cache.

### Known Limitations

- Two requested files declaring the same module name compile once under that name; the
  earlier-fetched duplicate is silently dropped (warning/alias surfacing is planned for
  the v0.4.9 robustness release).
- Requesting both a misnamed file and its declared name in one call can yield a
  contradictory `compiled` + `missing` result pair for the same module.

---

## [0.4.6] — 2026-08-05

### Fixed

- **Vendor MIB compatibility** — two non-standard but common ASN.1 shorthand forms that
  strict validators (libsmi, `smilint`) reject are now accepted leniently instead of
  failing to parse. These appear in Ericsson and other vendor MIBs:
  - `OCTET STRING (0..30)` — a bare range written without the `SIZE` keyword (standard SMIv2
    requires `OCTET STRING (SIZE (0..30))`). Reinterpreted as a size constraint, the only
    sensible reading for an octet string's length. Same leniency applies to `Opaque`.
  - `BIT STRING { start(1), ... }` — the ASN.1 singular form, accepted as an alias for the
    SMIv2 `BITS { ... }` construct.

### Added

- **`MibModule.warnings`** — new `list[str]` field (default `[]`) carrying non-fatal parser
  warnings. Populated when non-standard vendor syntax is accepted leniently; each warning
  includes the source line number (e.g. `line 129: OCTET STRING range written without SIZE
  keyword — treated as size constraint (non-standard)`).
- **Warning pipeline** — warnings now flow transformer → `MibModule.warnings` → `MibCache`
  (serialised so cached and fresh compiles are consistent) → `CompileResult.warnings` → CLI.
  The CLI shows a per-module warning count in the result table and lists full details below
  it; the summary line reports `N with warnings`.

### Changed

- `SmiParser` now builds Lark parsers with `propagate_positions=True` so transformer methods
  can attach accurate source line numbers to warnings.

---

## [0.4.5] — 2026-05-15

### Added

- **`CompileResult.missing_dependencies`** — new `list[str]` field (default `[]`) that names
  the missing modules directly on the result, eliminating the need for callers to parse
  `error` strings. For `status="failed"` (blocked) results it lists the unresolved non-base
  imports; for `status="missing"` results it contains the module name itself.
- **`CompilerConfig.dry_run`** — new `bool` flag (default `False`). When `True`, the compiler
  resolves and parses all modules normally (so `missing_dependencies` detection is accurate)
  but skips all file writes: no module JSON, no `manifest.json`, no `oid_index.json`,
  and no output-directory creation. `output_paths` is empty on every result.
- **Public Python API exports from `trishul_smi`** — `MibCompiler`, `CompilerConfig`,
  `CompileResult`, `FileReader`, `HttpReader`, `ZipReader`, and the full error hierarchy
  (`TrishulError`, `MibNotFoundError`, `ParseError`, `CircularDependencyError`,
  `WriterError`, `MibCacheError`) are now importable directly from `trishul_smi` without
  reaching into internal submodules.

---

## [0.4.4] — 2026-05-13

### Fixed

- **`AGENT-CAPABILITIES` `ACCESS not-implemented` compatibility** — SMIv2 `VARIATION`
  clauses now accept `ACCESS not-implemented`, fixing Juniper capability modules such as
  `JNX-IP-CAPABILITY`, `JNX-SNMPv2-CAPABILITY`, `IPMCAST-MIB-CAPABILITY`, and
  `MPLS-LSR-STD-CAPABILITY`.
- **Lowercase local type-reference compatibility** — SMIv2 now accepts lowercase local
  type names in type assignments and references such as `SYNTAX SEQUENCE OF
  pgwApnSaccRatingGroupStats` and `SYNTAX pgwApnSaccRatingGroupStats`, fixing
  `GGSN-MIB` and the remaining StandardMibs local-corpus parser blocker.

## [0.4.3] — 2026-05-08

### Added

- **CLI sidecar emission flags** — `tsmi compile` now exposes `--emit-manifest` and
  `--emit-oid-index`, bringing CLI parity to the existing optional JSON bundle sidecars.
  Both flags remain additive, both still require JSON output, and both describe the final
  emitted JSON file set for the compile run.

### Fixed

- **`SNMPv2-TC` preserved-source import compatibility** — the parser now accepts
  built-in ASN.1 symbol names in `IMPORTS` clauses, including multi-token forms such
  as `OCTET STRING` and `OBJECT IDENTIFIER`, fixing bundled `SNMPv2-TC` variants that
  still carry the `TEXTUAL-CONVENTION MACRO` source text.

### Known Limitations

- **Full MACRO-body parsing remains out of scope** — `trishul-smi` still handles
  `MACRO ... END` blocks through preprocessing rather than grammar-level ASN.1 macro
  parsing. This release fixes the real `SNMPv2-TC` import failure ahead of that
  preprocessing step; it does not add general support for preserving and parsing
  arbitrary MACRO notation bodies.

## [0.4.2] — 2026-05-07

### Changed

- **PyPI maturity classifier** — package metadata now publishes
  `Development Status :: 4 - Beta` instead of `3 - Alpha`, reflecting the
  stabilized `0.4.x` runtime contract, real-corpus validation, and clean
  release path through `0.4.1`.

## [0.4.1] — 2026-05-07

### Changed

- **JSON IR schema version `1.1`** — the runtime JSON contract now reflects the `0.4.1`
  hotfix shape for canonical `oid` emission and object-valued `oid_index.json` entries.
- **Final emitted file set semantics for sidecars** — `manifest.json` and `oid_index.json`
  are now derived from the final emitted module file set for a compile run, so overlapping
  alias inputs no longer create duplicate manifest entries or self-colliding OID-index data.

### Fixed

- **Same-module forward OID references** — `resolve_oids()` now revisits unresolved objects
  within a module, so definitions such as `MODULE-IDENTITY ::= { laterDefinedNode 1 }`
  resolve before JSON emission.
- **Canonical runtime OIDs in module JSON** — `oid_path` remains the authoritative runtime
  representation, and `oid` is now emitted only when a fully resolved numeric dotted string
  can be derived from it. Symbolic-relative values such as `hrMIBAdminInfo.1` are no
  longer emitted in runtime JSON.
- **`oid_index.json` runtime contract** — sidecar entries are now object-valued rather than
  singleton arrays, keyed only by canonical numeric OIDs. Ambiguous duplicate OIDs are
  omitted from the sidecar instead of forcing consumers to pick an arbitrary winner.
- **Wrapped inline comment continuations in real IETF MIBs** — the parser now normalizes
  narrow wrapped comment-text continuations before grammar parsing without letting indented
  standalone `-- ...` comment lines swallow the next assignment or `CHOICE` member,
  fixing `HPR-MIB`, the dependent `HPR-IP-MIB`, and the remaining `SNMPv2-*` /
  `HOST-RESOURCES-MIB` parser blockers seen in the local corpus.
- **`SNMPv2-PDU` compatibility grammar** — symbolic range bounds, anonymous `CHOICE`
  members inside `SEQUENCE`, and constrained `SEQUENCE (SIZE (...)) OF ...` forms now parse
  and preserve their runtime constraints in emitted JSON.

## [0.4.0] — 2026-05-07

### Added

- **Versioned JSON IR metadata** — module JSON now carries `schema_version`,
  `producer_version`, `generated_by`, and `generated_at`, with one shared `generated_at`
  value reused across every JSON artifact emitted in a single compile run.
- **Optional JSON bundle sidecars** — `CompilerConfig` now exposes `emit_manifest` and
  `emit_oid_index` flags, both defaulting to `False` and both requiring `"json"` in
  `formats`.
- **`manifest.json` bundle inventory** — optional deterministic sidecar listing only
  successfully emitted JSON modules and referencing companion sidecars by filename.
- **`oid_index.json` reverse lookup artifact** — optional OID-to-entry accelerator derived
  from emitted module JSON, with list-valued entries from day one so duplicate OIDs remain
  representable without changing the format.

### Changed

- **Documentation layout and API docs** — package/runtime docs now live under `docs/`,
  GitHub community files live under `.github/`, and the new `docs/python-api.md` documents
  library embedding and optional JSON sidecars.

### Fixed

- **Tagged ASN.1 type assignments** — both grammars now accept application-tagged type
  definitions such as `IpAddress ::= [APPLICATION 0] IMPLICIT OCTET STRING (SIZE (4))`,
  explicit `SNMPv2-SMI` compiles now succeed, and the transformer preserves the
  underlying base-type constraints on the emitted `MibType`.
- **Resolver parse-wave deadlock on real MIB corpora** — resolver waves still fetch
  concurrently, but now parse fetched modules deterministically after the fetch phase
  instead of offloading parse through `asyncio.to_thread`, fixing hangs seen in the CLI
  `asyncio.run()` path on explicit base-MIB and local-corpus compiles.

## [0.3.1] — 2026-05-06

### Fixed

- **CLI failure semantics for `missing` results** — `trishul-smi compile` now exits with code
  `1` when any module result is `missing` or `failed`, so automation no longer treats
  incomplete compile runs as success.
- **CLI reader option wiring** — the async compile path now passes configured
  `max_mib_size`, HTTP timeout, retry count, cache directory, and cache TTL into the
  `FileReader` and `HttpReader` instances it constructs.
- **HTTP failure classification** — `HttpReader` now keeps genuine all-source misses as
  `MibNotFoundError`, while transport failures and non-404 HTTP exhaustion surface as
  `NetworkError` instead of being collapsed into `"missing"`.
- **Blocked dependent emission** — modules whose non-base imports fail to resolve are no
  longer emitted as `compiled`; they are marked `failed`, their output files are skipped,
  and the underlying missing dependency remains reported separately.
- **Warm-cache dependency discovery** — resolver cache hits now continue to expand transitive
  imports, so repeated compiles do not strand cached top-level modules with unresolved
  uncached dependencies.

### Known Limitations

- Bundle sidecars and explicit JSON IR versioning are not part of `0.3.1`; `manifest.json`,
  `oid_index.json`, and schema-version metadata remain planned for `0.4.0`.

---

## [0.3.0] — 2026-05-06

### Added

- **`class` field on all JSON objects and types** — pysmi-compatible lowercase class string
  (e.g. `"objecttype"`, `"textualconvention"`, `"notificationtype"`) on every entry in
  `objects`, `types`, and `notifications`.
- **`nodetype` field on OBJECT-TYPE** — two-pass OID-tree walk classifies each object as
  `"table"`, `"row"`, `"column"`, or `"scalar"`.
- **`members` list on conformance objects** — `OBJECT-GROUP`, `NOTIFICATION-GROUP`,
  `MODULE-COMPLIANCE`, and `NOTIFICATION-TYPE` entries carry their `OBJECTS`/`NOTIFICATIONS`
  member list, resolved to `{"module": "...", "object": "..."}` dicts.
- **TC `display_hint` and `status` in JSON** — both fields now emitted in the `types` section.
- **`module_metadata` block always emitted** — `lastupdated` (ISO 8601), `revisions`,
  `organization`, `contactinfo`, `description` in JSON output. Text fields suppressed by
  `--no-texts`; structural fields (`lastupdated`, `revisions[].date`) always present.
- **`--no-texts` for JSON** — `JsonFormatter` now honours the flag; suppresses `description`,
  `organization`, `contactinfo`, and per-revision descriptions.
- **`"missing"` compile status** — `MibNotFoundError` produces `status="missing"` instead of
  `"failed"`, distinguishing unfindable transitive dependencies from parse/format errors. CLI
  shows them as dimmed `–` rows and excludes them from the failure exit code.
- **Standard `mibBuilder` guard in pysnmp output** — compiled modules use
  `if 'mibBuilder' not in globals(): ...` instead of instantiating `MibBuilder()`.
- **`.setObjects()` on NOTIFICATION-TYPE in pysnmp output** — `OBJECTS` clause wired through
  transformer → `MibObject.members` → Jinja2 template.
- **MACRO body preprocessing** (`_strip_macro_bodies`) — `MACRO...END` blocks stripped before
  grammar parsing, eliminating the Earley parser fallback that caused ~10× slower cold parse
  on MIBs importing MACRO definitions from `SNMPv2-SMI`.
- **Grammar: SMIv1 EXPORTS clause** — `EXPORTS foo, bar ;` now parsed correctly.
- **Grammar: CHOICE type in syntax** — `SYNTAX CHOICE { ... }` handled in both grammars.
- **Grammar: BITS in SEQUENCE fields** — bare `BITS` as a SEQUENCE member type now accepted.
- **Grammar: DEFVAL variants** — negative integers (`DEFVAL { -1 }`), multi-name BITS sets
  (`DEFVAL { { bit1, bit2 } }`), and OID-style values (`DEFVAL { 0 6 }`) now parse correctly.
- **Grammar: INTEGER range in type assignments** — `INTEGER (0..65535)` in `TYPE ::= INTEGER
  (range)` now parses in both grammars.
- **`BASE_MIBS` explicit-request bypass** — `SNMPv2-SMI`, `RFC1213-MIB`, and friends compile
  normally when explicitly requested; the filter now applies only to transitive dependencies.
- **`import_reverse_map()` on `MibModule`** — shared utility (inverts the imports dict to
  `symbol → source_module`) replacing duplicate inline loops in both formatters.

### Performance

- Cold compile of a 380-MIB IETF/IANA corpus: ~9.8 s mean (pysmi 2.0.0: ~87 s, ~9× faster).
  Warm (cache-hit) compile: ~1.4 s mean (~62× faster than pysmi cold).
- Root cause of previous slow path eliminated: MACRO preprocessing keeps Lark in LALR(1) mode
  for all tested real-world MIBs.

### Fixed

- 35 → 6 corpus parse failures on 380-MIB IETF/IANA corpus. The remaining 6 also fail in
  pysmi 2.0.0.

[0.3.0]: https://github.com/tosumitdhaka/trishul-smi/releases/tag/v0.3.0
[0.3.1]: https://github.com/tosumitdhaka/trishul-smi/releases/tag/v0.3.1
[0.4.0]: https://github.com/tosumitdhaka/trishul-smi/releases/tag/v0.4.0
[0.4.1]: https://github.com/tosumitdhaka/trishul-smi/releases/tag/v0.4.1
[0.4.2]: https://github.com/tosumitdhaka/trishul-smi/releases/tag/v0.4.2
[0.4.3]: https://github.com/tosumitdhaka/trishul-smi/releases/tag/v0.4.3
[0.4.5]: https://github.com/tosumitdhaka/trishul-smi/releases/tag/v0.4.5
[0.4.4]: https://github.com/tosumitdhaka/trishul-smi/releases/tag/v0.4.4

---

## [0.2.0] — 2026-05-01

### Added

- **Full OID resolution** (`resolver/oid_resolver.py`): all `MibObject.oid` / `oid_path`
  fields are rewritten to absolute numeric paths after the dependency graph is resolved.
  Seeds well-known SNMP roots (`mib-2`, `enterprises`, `snmpTraps`, etc.).
- **`MibTableColumn` detection**: two-pass OID tree walk in `PysnmpFormatter` correctly
  classifies table columns as `MibTableColumn` instead of `MibScalar`.
- **`setIndexNames` / AUGMENTS**: `INDEX { ... }` emits `setIndexNames()`; `AUGMENTS { row }`
  emits `setIndexNames(*row.getIndexNames())`.
- **`ModuleIdentity.setRevisions()`**: revision dates extracted from the transformer and
  emitted in pysnmp output.
- **`setOrganization` / `setDescription` on MODULE-IDENTITY**: previously omitted.
- **`setDescription` on OBJECT-GROUP, NOTIFICATION-GROUP, MODULE-COMPLIANCE,
  AGENT-CAPABILITIES**: `_simple_oid_object` now extracts status and description.
- **`setDescription` on NOTIFICATION-TYPE**: emitted in pysnmp output.
- **Full TEXTUAL-CONVENTION class generation**: proper Python subclasses with
  `subtypeSpec`, `displayHint`, `status`, `description`. Constraint expressions for
  `size`, `range`, `enum`, `bits`, and `union` kinds including multi-range
  `ConstraintsUnion`.
- **Per-OBJECT-TYPE inline constraint wrappers**: objects with inline SYNTAX constraints
  (e.g. `Integer32 (0..65535)`, `DisplayString (SIZE (0..255))`) emit a
  `class _Name_Type(Base): subtypeSpec = ...` wrapper, matching pysmi output exactly.
- **Constraints on all constrainable builtin types**: `Counter32`, `Counter64`, `Gauge32`,
  `Unsigned32`, `TimeTicks`, `Opaque`, `Integer32` now carry their constraint through
  the parser alongside `INTEGER` and `OCTET STRING`.
- **`exportSymbols` single-dict format**: one `exportSymbols()` call with all objects,
  notifications, and TCs merged into a single `**{...}` dict.
- **`--no-texts` flag**: suppresses `setDescription`, `setOrganization`, `setRevisions`,
  and TC `description =` for leaner output modules.
- **`is_dependency` flag on `CompileResult`**: requested MIBs vs transitive deps are now
  distinguished; dependency rows shown dimmed in CLI output.
- **`tsmi convert FILE.py`**: reverse-converts a compiled pysmi `.py` module to JSON
  using Python `ast` — no SMI grammar required.
- **Directory compile mode**: `tsmi compile -d /path/to/mibs` without explicit MIB names
  auto-discovers and compiles every MIB file in the directory.
- **SNMPv2-CONF symbol name mapping**: `OBJECT-GROUP` → `ObjectGroup`,
  `MODULE-COMPLIANCE` → `ModuleCompliance`, etc. — correctly maps SMI macro keyword
  names to the Python class names exported by pysnmp's `SNMPv2-CONF`. Scoped to
  `SNMPv2-CONF` imports only; all other modules pass through unchanged.

### Fixed

- **Union constraint sub-items** stored as `_ConstraintInfo` objects instead of dicts
  caused `AttributeError: '_ConstraintInfo' object has no attribute 'get'` when
  rendering TCs with multi-range constraints (e.g. `DateAndTime` in `SNMPv2-TC`).
  Fixed via `_ConstraintInfo.to_dict()` which recursively serialises nested constraints.
- **Lowercase hex range bounds** (`'ffffffff'h`): grammar regex only accepted uppercase
  `H`; now accepts `[Hh]`. Fixes `UDP-MIB` parse failure.
- **`BASE_MIBS` not skipped on direct request**: `SNMPv2-SMI` and friends were already
  skipped as transitive dependencies but failed with a parse error when explicitly
  requested (e.g. auto-discovered from a directory). Now filtered at the start of
  `resolve()`.
- **`SNMPv2-SMI-v1` / `SNMPv2-TC-v1`** added to `BASE_MIBS`; these V1SMI shim names
  appeared as unresolvable dependencies in vendor MIBs.
- **OID resolution idempotency**: `oid_parent` is cleared after successful resolution so
  warm-cache re-runs do not double-prepend the parent path.
- **`snmpTraps` OID** added to `WELL_KNOWN_OIDS` so `linkDown`/`linkUp`
  NOTIFICATION-TYPEs resolve correctly without `SNMPv2-MIB` in the compile set.

### Changed

- `tests/tmp/` excluded from ruff linting (generated output files).
- `trishul_smi/output/pysnmp_fmt.py` excluded from ruff E501 (Jinja2 template strings
  cannot be wrapped).

[0.2.0]: https://github.com/tosumitdhaka/trishul-smi/releases/tag/v0.2.0

---

## [0.1.2] — 2026-05-01

### Added

- `tsmi` command alias — shorter alternative to `trishul-smi` installed alongside it.

[0.1.2]: https://github.com/tosumitdhaka/trishul-smi/releases/tag/v0.1.2

---

## [0.1.1] — 2026-05-01

### Changed

- Default HTTP fallback source replaced: `circitor.fr` → `mibbrowser.online`
  (`https://mibbrowser.online/mibs/@mib@.mib`). circitor.fr issued 301 redirects
  that the HTTP client did not follow reliably.
- HTTP fetching is now **opt-in**. `trishul-smi compile` no longer contacts the
  network by default. Pass `--online` to enable HTTP sources, or `--source URL`
  to use a custom source. Running without either and without `--mib-dir` now
  exits with code 2 and a clear error message.

### Fixed

- Grammar now parses `named_type` with SIZE constraints (e.g., `DisplayString (SIZE (0..255))`).
  This was blocking `IF-MIB` from compiling on the first `pip install` run.
- Grammar now parses range constraints on all numeric builtin types (`Unsigned32`, `Gauge32`,
  `Counter32`, `Counter64`, `TimeTicks`), not just `INTEGER` and `Integer32`.
  This was blocking `IP-MIB` (`Unsigned32 (0..65535)`).
- Grammar now accepts negative values in `INTEGER` enumeration items and range bounds
  (e.g., `INTEGER { reserved(-2), low(-1), medium(0) }`).
  This was blocking `IP-MIB` on the pysnmp.com source.
- Dialect detection no longer false-positives on `SNMPv2-TC-v1` (was matching
  `SNMPv2-TC` as a substring, causing V1SMI files to be parsed as SMIv2).
- `TRAP-TYPE` now accepts lowercase identifiers as the trap name (e.g.,
  `ciscoEpmNotificationAlarm TRAP-TYPE ...`), matching real Cisco MIBs.

[0.1.1]: https://github.com/tosumitdhaka/trishul-smi/releases/tag/v0.1.1

---

## [0.1.0] — 2026-05-01

First public release.

### Added

#### Core models (`trishul_smi/models/`)
- `MibModule` — parsed MIB representation with `objects`, `types`, `notifications`, `imports`
- `MibObject` — per-object metadata (OID, syntax, access, status, description, index)
- `MibType` — TEXTUAL-CONVENTION and derived type definitions
- `CompileResult` — per-module result with `status`, `output_paths`, `warnings`, `error`

#### Configuration (`trishul_smi/config.py`)
- `CompilerConfig` dataclass with `__post_init__` validation for all numeric fields
- Defaults: HTTP sources (pysnmp.com + circitor.fr), `~/.cache/trishul-smi`, 7-day TTL, 10 MB size limit

#### Error hierarchy (`trishul_smi/errors.py`)
- `TrishulError` base; flat subclasses: `MibNotFoundError`, `MibSizeLimitError`, `ParseError`,
  `CircularDependencyError`, `NetworkError`, `CodeGenError`, `WriterError`, `MibCacheError`

#### Readers (`trishul_smi/reader/`)
- `AbstractReader` / `FetchProtocol` — structural protocol for type-safe reader composition
- `FileReader` (`localfile.py`) — resolves MIBs from local filesystem directories
- `HttpReader` (`httpclient.py`) — async context manager; httpx + tenacity retries; `time.monotonic()` TTL for in-memory cache
- `ZipReader` (`zipreader.py`) — reads MIBs from in-memory ZIP archives
- `ReaderChain` — fallback chain; only `MibNotFoundError` triggers fallback; all other exceptions propagate
- `trishul_smi.reader` re-exports all four classes for clean top-level imports

#### Parser (`trishul_smi/parser/`)
- Lark grammars: `smiv1.lark` (SMIv1), `smiv2.lark` (SMIv2), `common.lark` (shared tokens)
- `MibTransformer` — Lark tree → `MibModule`; external imports silently skipped
- `SmiParser` — grammar singleton (compiled once), thread-safe `parse()` for `asyncio.to_thread`

#### Resolver (`trishul_smi/resolver/`)
- `MibCache` — orjson serialisation; atomic `put()` via `rename(2)`; mtime-based TTL; corrupted file self-heals on next miss
- `build_dependency_graph` + `topological_sort` — Kahn’s algorithm with `sorted()` for deterministic output; `CircularDependencyError` includes cycle members
- `MibResolver` — BFS import closure; `asyncio.gather(return_exceptions=True)` + `asyncio.to_thread` for concurrent fetch+parse; `MibSizeLimitError` propagates immediately; per-module errors collected in `ResolveResult.errors`

#### Output formatters (`trishul_smi/output/`)
- `JsonFormatter` — structured orjson output; `FILE_SUFFIX = ".json"`
- `PysnmpFormatter` — Jinja2 template; `_pysnmp_obj_class` detects MibTable / MibTableRow / MibScalar; hyphens replaced in Python identifiers; known limitations annotated with `# TODO`

#### Compiler (`trishul_smi/compiler.py`)
- `MibCompiler` — fluent `add_reader()` chain; unknown formats raise `ValueError` at `__init__`; formatter errors are non-fatal (captured in `warnings`, logged at WARNING)

#### CLI (`trishul_smi/cli/`)
- `trishul-smi compile MIB [MIB ...]` — full option set; Rich table output; exit codes 0/1/2
- `trishul-smi version`
- `python -m trishul_smi` entry point
- `--cache-dir ""` to disable cache; `--format` / `--source` / `--mib-dir` all repeatable

#### CI (`/.github/workflows/`)
- `ci.yml` — lint (ruff) + typecheck (mypy) + test matrix (Python 3.10–3.13) with coverage upload
- `release.yml` — test → build → PyPI OIDC trusted publish → GitHub Release on `v*.*.*` tags

### Fixed

- Removed dead `with patch(...) / pytest.raises(AttributeError): pass` block in
  `tests/test_compiler.py` that would have caused CI failure on the formatter-error test.
- Corrected CLI reader import paths (`reader.localfile`, `reader.httpclient`) which were
  written as `reader.file` / `reader.http` — non-existent modules that would have raised
  `ImportError` on first `trishul-smi compile` invocation.
- Lark 1.3.1 grammar compatibility: flattened multi-line rule bodies to single lines;
  replaced `rule?` with `[rule]`; added `!` prefix to `status_value` and `access_value`
  so anonymous string tokens are kept as transformer children.
- `object_identity_assignment` grammar rule now uses `description_clause` (was inline
  `"DESCRIPTION" QUOTED_STRING`), fixing a bug where `description` was always `None` for
  OBJECT-IDENTITY objects.
- Resolver now skips fetching well-known SNMP base MIBs (`SNMPv2-SMI`, `SNMPv2-TC`,
  `RFC1213-MIB`, etc.) which are built into pysnmp and not available as standalone files.
- `MibCache.put()` now wraps `OSError` in `MibCacheError` instead of leaking the raw exception.
- `VALID_FORMATS` is now a single source of truth in `config.py`; `compiler.py` imports it
  rather than defining its own copy. Error message aligned to `"Unknown output format(s):"`.
- `HttpReader` 304-without-cache fallback now routes through `_fetch_url_with_retry()`
  instead of a bare `client.get()` call, ensuring retry policy applies on the fallback.
- CLI mib-dir non-existence warning is now emitted before `_compile_async()` so it is
  visible when `_compile_async` is patched in tests.
- `KeyboardInterrupt`/`SystemExit` returned by `asyncio.gather(return_exceptions=True)` are
  now re-raised immediately instead of being silently collected in `ResolveResult.errors`.
- `PysnmpFormatter` now includes `NOTIFICATION-TYPE` objects in `exportSymbols`.
- CI test job now enforces `--cov-fail-under=95`.

### Known Limitations

See [roadmap.md](roadmap.md) for the full list of planned v0.2.0 improvements.

[0.1.0]: https://github.com/tosumitdhaka/trishul-smi/releases/tag/v0.1.0
[0.4.6]: https://github.com/tosumitdhaka/trishul-smi/releases/tag/v0.4.6
[0.4.7]: https://github.com/tosumitdhaka/trishul-smi/releases/tag/v0.4.7
[0.4.8]: https://github.com/tosumitdhaka/trishul-smi/releases/tag/v0.4.8
[0.4.9]: https://github.com/tosumitdhaka/trishul-smi/releases/tag/v0.4.9
[0.4.10]: https://github.com/tosumitdhaka/trishul-smi/releases/tag/v0.4.10
[0.5.0]: https://github.com/tosumitdhaka/trishul-smi/releases/tag/v0.5.0
[0.5.1]: https://github.com/tosumitdhaka/trishul-smi/releases/tag/v0.5.1
[0.5.2]: https://github.com/tosumitdhaka/trishul-smi/releases/tag/v0.5.2
[0.5.3]: https://github.com/tosumitdhaka/trishul-smi/releases/tag/v0.5.3
[0.5.4]: https://github.com/tosumitdhaka/trishul-smi/releases/tag/v0.5.4
[0.5.5]: https://github.com/tosumitdhaka/trishul-smi/releases/tag/v0.5.5
[0.6.0]: https://github.com/tosumitdhaka/trishul-smi/releases/tag/v0.6.0
[0.6.1]: https://github.com/tosumitdhaka/trishul-smi/releases/tag/v0.6.1
[0.6.2]: https://github.com/tosumitdhaka/trishul-smi/releases/tag/v0.6.2
[0.6.4]: https://github.com/tosumitdhaka/trishul-smi/releases/tag/v0.6.4
[0.6.3]: https://github.com/tosumitdhaka/trishul-smi/releases/tag/v0.6.3
[#77]: https://github.com/tosumitdhaka/trishul-smi/pull/77
[#78]: https://github.com/tosumitdhaka/trishul-smi/issues/78
[#79]: https://github.com/tosumitdhaka/trishul-smi/pull/79
[#80]: https://github.com/tosumitdhaka/trishul-smi/issues/80
[#82]: https://github.com/tosumitdhaka/trishul-smi/issues/82
[#83]: https://github.com/tosumitdhaka/trishul-smi/pull/83
[#84]: https://github.com/tosumitdhaka/trishul-smi/pull/84
[#85]: https://github.com/tosumitdhaka/trishul-smi/pull/85
[#100]: https://github.com/tosumitdhaka/trishul-smi/issues/100
[#101]: https://github.com/tosumitdhaka/trishul-smi/issues/101
[#103]: https://github.com/tosumitdhaka/trishul-smi/pull/103
[#105]: https://github.com/tosumitdhaka/trishul-smi/pull/105
[@bbckfy]: https://github.com/bbckfy
[@Beehtrix]: https://github.com/Beehtrix
