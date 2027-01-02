# Roadmap

Tracks planned features, known limitations, and deferred work.
Status: `planned` | `in progress` | `done` | `deferred`

---

## v0.2.0

| # | Item | Status | Notes |
|---|------|--------|-------|
| 1 | Full OID resolution to absolute numeric paths | done | `oid_resolver.py` walks the full chain across all loaded modules in topological order. |
| 2 | `MibTableColumn` detection in `PysnmpFormatter` | done | Two-pass OID tree walk; parent OID → row class lookup. |
| 3 | `setIndexNames` / `setAugmentation` in pysnmp output | done | `INDEX` → `setIndexNames`; `AUGMENTS` → `getIndexNames()`. |
| 4 | `ModuleIdentity.setRevisions()` in pysnmp output | done | Revision date + description extracted from transformer and stored on `MibModule`. |
| 5 | Full TEXTUAL-CONVENTION class generation | done | Proper subclasses with `subtypeSpec`, `displayHint`, `status`, `description`. Constraint expressions for size/range/enum/bits/union. |
| 6 | Write all compiled dependencies to disk | done | All transitively compiled modules written to output directory. |
| 7 | `exportSymbols` single-dict format | done | Single `exportSymbols()` call with all symbols in one merged dict. |
| 8 | TC description as class attribute in pysnmp output | done | `description = """..."""` inside TC class body. |
| 9 | `setOrganization` on MODULE-IDENTITY in pysnmp output | done | `setOrganization` and `setDescription` emitted for MODULE-IDENTITY. |
| 10 | `--no-texts` flag to suppress descriptions | done | Suppresses `setDescription`/`setOrganization`/`setRevisions` and TC description. |
| 11 | Vendor dialect quirks (Cisco, HP, NET-SNMP) | done | Hex range bounds case-insensitive (`'ff'h`); GROUP/COMPLIANCE status+description; SNMPv2-CONF symbol name mapping. |
| 12 | PySNMP `.py` → JSON reverse conversion | done | `tsmi convert FILE.py` — ast-based reader, no grammar required. |

---

## v0.3.0 — shipped 2026-05-06

JSON output completeness, pysnmp correctness, grammar coverage.

### JSON output

| # | Item | Status | Notes |
|---|------|--------|-------|
| 1 | NOTIFICATION-TYPE `members` list in JSON | done | `OBJECTS` clause wired through transformer; resolved to `{module, object}` dicts. |
| 2 | `--no-texts` flag for JSON | done | `JsonFormatter` honours the flag; suppresses description/organization/contactinfo/revision descriptions. |
| 3 | Module-identity metadata in JSON | done | `module_metadata` block always emitted; `lastupdated` (ISO 8601), `revisions`, text fields conditional on `--no-texts`. |
| 4 | TC `display_hint` and `status` in JSON | done | Both fields now emitted in the `types` section. |
| 5 | Conformance group member lists in JSON | done | `OBJECT-GROUP`, `NOTIFICATION-GROUP`, `MODULE-COMPLIANCE` carry `members` as `{module, object}` dicts. |
| 6 | `BASE_MIBS` explicit-request bypass | done | `pending = set(mib_names)` — explicit requests compile normally; filter only applies to transitive deps. |

### pysnmp output

| # | Item | Status | Notes |
|---|------|--------|-------|
| 7 | Standard `mibBuilder` injection | done | Jinja2 template uses `if 'mibBuilder' not in globals()` guard. |
| 8 | `.setObjects()` on notifications | done | `OBJECTS` clause wired through transformer → `MibObject.members` → template. |

### Grammar and parser (bonus)

| # | Item | Status | Notes |
|---|------|--------|-------|
| 9 | MACRO body preprocessing | done | `_strip_macro_bodies()` keeps Lark in LALR for all tested MIBs; eliminates ~10× cold-parse slowdown. |
| 10 | SMIv1 grammar gaps | done | EXPORTS clause, CHOICE type, BITS-in-SEQUENCE, DEFVAL variants, INTEGER range in type assignments. 35 → 6 corpus failures. |
| 11 | `"missing"` compile status | done | `MibNotFoundError` → `status="missing"`, separate from `"failed"`. |

---

## v0.3.1 — shipped 2026-05-06

Correctness, status semantics, and CLI/runtime contract fixes.

| # | Item | Status | Notes |
|---|------|--------|-------|
| 1 | CLI exits non-zero when modules are `missing` | done | GitHub `#1`. CLI now exits `1` when any result is `missing` or `failed`. |
| 2 | CLI compile path applies configured reader options | done | GitHub `#2`. `_compile_async()` now passes size, timeout, retry, cache dir, and cache TTL settings into `FileReader` / `HttpReader`. |
| 3 | Block compilation when non-base imports fail to resolve | done | GitHub `#3`. Blocked dependents are marked `failed`, skipped from output emission, and preserve the unresolved dependency result separately. |
| 4 | Distinguish HTTP/network failure from true not-found | done | GitHub `#4`. True miss outcomes stay `missing`; transport/server failures now surface via `NetworkError` and become `failed`. |

---

## v0.4.0 — shipped 2026-05-07

Runtime bundle contract and JSON sidecars.

| # | Item | Status | Notes |
|---|------|--------|-------|
| 1 | Define runtime bundle contract: module JSON is atomic, sidecars optional | done | GitHub `#8`. A bundle is one or more module JSON artifacts; `manifest.json` and `oid_index.json` stay additive. |
| 2 | Version the JSON IR for downstream consumers | done | GitHub `#7`. Module JSON and sidecars now carry `schema_version`, `producer_version`, `generated_by`, and `generated_at`. |
| 3 | Emit a bundle manifest for compiled JSON output | done | GitHub `#6`. `manifest.json` is optional, deterministic, filename-based, and emitted only when requested via config. |
| 4 | Generate `oid_index.json` for fast reverse OID lookup | done | GitHub `#5`. `oid_index.json` is optional, derived from emitted module JSON, and emitted only when requested via config. |
| 5 | Stabilize explicit base-MIB and real-corpus compile paths | done | Tagged ASN.1 application types now parse correctly and resolver parse waves no longer hang on explicit `SNMPv2-SMI` or local corpus compiles. |

---

## v0.4.1 — shipped 2026-05-07

Runtime contract hotfixes for downstream bundle consumers.

| # | Item | Status | Notes |
|---|------|--------|-------|
| 1 | Canonical runtime OID emission in JSON | done | Same-module forward references now resolve before JSON emission. Runtime `oid` is emitted only when a numeric dotted value can be derived from `oid_path`. |
| 2 | tsnmp-compatible `oid_index.json` entry shape | done | `oid_index.json` now maps each unique runtime OID to a single object entry. Ambiguous duplicate OIDs are omitted rather than serialized as arrays. |
| 3 | Sidecars describe the final emitted file set | done | Overlapping alias inputs now collapse to the final `MODULE.json` file set before `manifest.json` and `oid_index.json` are derived, preventing duplicate manifest rows and false duplicate-OID collisions. |
| 4 | Wrapped inline comment continuation compatibility | done | Narrow pre-parse normalization handles real IETF wrapped inline comments, fixing `HPR-MIB` and the dependent `HPR-IP-MIB`. |
| 5 | `SNMPv2-PDU` grammar compatibility | done | Symbolic range bounds, anonymous `CHOICE` members inside `SEQUENCE`, and constrained `SEQUENCE (SIZE (...)) OF ...` forms now parse and preserve constraints. |
| 6 | Runtime bundle regression coverage | done | Tests now cover forward-reference modules, canonical runtime OIDs, duplicate-OID omission, final emitted file set semantics, and standalone module JSON / optional sidecar behavior. |

`TCPIPX-MIB` remains out of scope for `0.4.1`; the upstream source is malformed and would
require repair logic rather than standards-compatible parsing.

---

## v0.4.2 — shipped 2026-05-07

Package maturity metadata update.

| # | Item | Status | Notes |
|---|------|--------|-------|
| 1 | Publish `trishul-smi` as Beta on PyPI | done | The package adopted `Development Status :: 4 - Beta` after the validated `0.4.x` release line, replacing the initial `3 - Alpha` launch marker. v0.6.4 changed the classifier to `5 - Production/Stable` ([#119](https://github.com/tosumitdhaka/trishul-smi/issues/119)); this does not resolve outstanding compiler limitations. |

---

## v0.4.3 — shipped 2026-05-08

Parser compatibility fix and CLI sidecar parity.

| # | Item | Status | Notes |
|---|------|--------|-------|
| 1 | Accept built-in ASN.1 symbols in `IMPORTS` clauses | done | Multi-token built-ins such as `OCTET STRING` and `OBJECT IDENTIFIER` now parse correctly in `IMPORTS`, fixing bundled `SNMPv2-TC` source variants that still include the `TEXTUAL-CONVENTION MACRO` block. |
| 2 | Expose JSON sidecar emission on the CLI compile path | done | GitHub `#9`. `tsmi compile` now exposes `--emit-manifest` and `--emit-oid-index`, matching the existing `CompilerConfig` capability while keeping sidecars optional and additive. |

Full MACRO-body parsing remains out of scope; `MACRO ... END` bodies are still handled
through preprocessing rather than general ASN.1 macro grammar support.

---

## v0.4.4 — shipped 2026-05-13

Vendor/parser hotfixes validated against real MIB corpora.

| # | Item | Status | Notes |
|---|------|--------|-------|
| 1 | Accept `ACCESS not-implemented` in `AGENT-CAPABILITIES` variations | done | Fixes Juniper capability modules that use `VARIATION ... ACCESS not-implemented`, including `JNX-IP-CAPABILITY`, `JNX-SNMPv2-CAPABILITY`, `IPMCAST-MIB-CAPABILITY`, and `MPLS-LSR-STD-CAPABILITY`. |
| 2 | Accept lowercase local type assignments and references in SMIv2 | done | Fixes vendor MIBs such as `GGSN-MIB` that use lowercase local sequence type names in both `::=` assignments and `SYNTAX` / `SEQUENCE OF` references. |
| 3 | Revalidate Standard and Juniper real-world corpora | done | `StandardMibs` now compiles locally at `106 compiled`; `JuniperMibs` compiles in online mode at `205 compiled`. |

---

## v0.4.5 — shipped 2026-05-15

Python API and dry-run improvements.

| # | Item | Status | Notes |
|---|------|--------|-------|
| 1 | `CompileResult.missing_dependencies` field | done | `list[str]` naming missing deps directly on the result; callers no longer need to parse `error` strings. |
| 2 | `CompilerConfig.dry_run` flag | done | Resolve and parse as normal but skip all file writes; `output_paths` is always empty. Enables pre-flight validation without output side-effects. |
| 3 | Public top-level API exports from `trishul_smi` | done | `MibCompiler`, `CompilerConfig`, `CompileResult`, `FileReader`, `HttpReader`, `ZipReader`, and full error hierarchy now importable from the package root. |

---

## v0.4.6 — shipped 2026-08-05

Vendor MIB compatibility and parser warnings.

| # | Item | Status | Notes |
|---|------|--------|-------|
| 1 | Lenient parsing of non-standard vendor `OCTET STRING` / `BIT STRING` syntax | done | `OCTET STRING (0..30)` (bare range, no `SIZE`) reinterpreted as size constraint; `BIT STRING { ... }` accepted as `BITS` alias. Fixes Ericsson and other vendor MIBs rejected by libsmi. |
| 2 | `MibModule.warnings` field + CLI surfacing | done | Non-fatal warnings for leniently-accepted non-standard syntax, with source line numbers. Round-trips through cache; CLI shows per-module count + full details. |

---

## v0.4.7 — shipped 2026-09-22

Real-world MIB correctness.

| # | Item | Status | Notes |
|---|------|--------|-------|
| 1 | Quote/comment-aware macro stripping | done | `MACRO` in DESCRIPTION strings or comments no longer destroys modules or injects bare `END`; `::= BEGIN` anchor stops `X-MACRO-MIB`-style names from matching. (#11) |
| 2 | SMIv1 TRAP-TYPE ENTERPRISE / OID / DESCRIPTION | done | Symbolic + numeric ENTERPRISE, full OID resolution (enterprise chain + trap number), VARIABLES, description; cache round-trip included. (#13) |
| 3 | Declared vs requested name reconciliation | done | Resolver re-keys by declared name + alias record + pysmi-style warning; compiler blocked-deps computation is alias-aware. (#21) |
| 4 | Imports-driven dialect detection | done | FROM-anchored on a quote/comment-masked copy; construct-keyword fallback for import-less root SMIv2 modules. (Part of #24; remainder → v0.4.10.) |

---

## v0.4.8 — shipped 2026-09-22

Fetch-layer limits & input hardening.

| # | Item | Status | Notes |
|---|------|--------|-------|
| 1 | ZipReader nested-archive size enforcement | done | Bounded reads at every depth; `MibSizeLimitError` before extraction. (#17) |
| 2 | HttpReader fetch semantics rework | done | Streaming consume with early abort; HEAD pre-check and dead ETag/304 machinery removed; GET authoritative for not-found; redirects followed. (#18) |
| 3 | CLI MIB-name validation | done | Allowlist `^[A-Za-z0-9][A-Za-z0-9._-]*$`, exit 2, covers explicit + discovered names; surfaced a junk-named `$.mib` (real content: UUID-TC-MIB) in the local corpus, since renamed. (#22) |
| 4 | `--online` help text fix | done | Names the real default sources (`mibs.pysnmp.com` + `mibbrowser.online`). (#23 item 2; remainder of #23 → v0.4.10) |

---

## v0.4.9 — shipped 2026-09-22

Runtime robustness & concurrency.

| # | Item | Status | Notes |
|---|------|--------|-------|
| 1 | Off-loop parsing | done | `asyncio.to_thread` + per-thread Lark cache; docs flipped to reality. (#19, #23 item 1) |
| 2 | Concurrent-compile safety | done | Per-run formatter instances; `mkstemp` cache writes; `OSError`-tolerant cache reads. (#20) |
| 3 | Cache content fingerprint | done | sha256 source fingerprint; fetch-first; never-stale. (#12) |
| 4 | `cached` compile status | done | `ResolveResult.cached` → `CompileResult.status="cached"`; CLI ♻ rendering. (#15) |
| 5 | Alias edge cases | done | Duplicate-declared-name collision warning; consistent explicit-alias results. (#25) |
| 6 | v0.4.8 review residue | done | Raw-body cache removed (breaking `HttpReader.cache_dir` removal); nested-zip aggregate cap (4×); `cache_ttl_days` deprecation. |

---

## v0.4.10 — shipped 2026-09-22

Output contracts, determinism & pysnmp deprecation.

| # | Item | Status | Notes |
|---|------|--------|-------|
| 1 | pysnmp `.py` deprecation | done | `DeprecationWarning` + CLI notice; frozen; removal targeted at v0.5.0; `tsmi convert` unaffected. (#24; answers #14) |
| 2 | JSON bundle compatibility policy | done | `schema_version`/`producer_version` contract documented (architecture.md) + contract tests. (#16) |
| 3 | `--reproducible` byte-identical outputs | done | Epoch-pinned `generated_at` across module JSON + sidecars. (#23 item 8) |
| 4 | Offline cache fallback | done | Serves warm non-expired entries on true not-found, with warning; transport failures never fall back. (v0.4.9 review residue) |
| 5 | Dead-code sweep | done | `source_text`, `set_artifact_metadata`, `common.lark` removed; `add_reader` guard implemented; lazy httpx imports. (#23 items 3/4/5/7) |
| 6 | Robustness nits | done | Alias skip-path warning; aggregate-cap recoverable; latin-1 decode; `chain.py` raise; `_compact_int_arrays` invariant + tests. (#24 nits) |

---

## v0.5.0 — shipped 2026-09-23

First minor bump (reserved for breaking scope, per the versioning convention): the pysnmp `.py` removal promised by the v0.4.10 deprecation, the last known correctness edge case, and the highest-value workflow features.

| # | Item | Status | Notes |
|---|------|--------|-------|
| 1 | pysnmp `.py` format removal (breaking) | done | `PysnmpFormatter` + `-f pysnmp` removed; actionable error points at JSON bundle output. `tsmi convert` unaffected. (#24) |
| 2 | Offline-fallback staleness fix | done | Fresh fetch beats a fallback-served stale alias in the same wave (M1); parse-failure on that path keeps the fallback entry with a warning (no cached+failed pair). |
| 3 | MIB validation / lint mode | done | `tsmi lint` — five checks over the existing resolver closure; role-dependent `missing-import` severity; `--format text\|json`; exit 0/1/2. Calibrated on the 412-module corpus: 12 genuine errors found (8 vendor modules). |
| 4 | Watch mode | done | `tsmi compile --watch` — debounced mtime polling, no new deps; invalidation-set recompiles; cumulative watch set (review blocker fixed pre-tag). |
| 5 | Plugin system for custom formatters | done | `trishul_smi.formatters` entry-point group; built-ins-first resolution; broken plugins skip with a warning; the pysnmp removal's escape hatch. |

---

## v0.5.1 — shipped 2026-09-24

Lint & watch ergonomics from first real usage of the v0.5.0 features (details: `docs/plans/v0.5.1_plan.md`).

| # | Item | Status | Notes |
|---|------|--------|-------|
| 1 | `tsmi lint` no-name mode | done | Lint the whole `--mib-dir` discovery set when no `NAME...` given, mirroring compile. Discovery notice routed to stderr so `-f json` stdout stays a clean single document. |
| 2 | `--fail-level {error,all}` on lint | done | CI gating: errors-only exit mode; default `all` preserves current behavior. JSON byte-stable across levels. |
| 3 | `tsmi compile --list-formats` | done | Prints built-ins then discovered plugins, exit 0, no names needed. |
| 4 | Watch mode: auto-adopt new files | done | New files in `--mib-dir` join the watch set + initial compile (debounced); unparseable new files → failed row, watcher survives. Known limits (review findings): a module that failed on an unresolved import is not recompiled when the missing dependency is later adopted (it recompiles on its own file change); pre-existing unwatched files in `--mib-dir` are adopted at first scan. Removal stays notice-only. |
| 5 | `missing-status` / `missing-description` lint checks | done | Two additive warning-severity checks; TC-shaped scoping for type-level. Module-level `missing-description` fires on legal TC-only modules (SNMPv2-TC etc.) — scoping refinement tracked as #34. |
| 6 | Plugin-provided `pysnmp` unblock | done | Config-level rejection moved to registry-resolution guidance — the v0.5.0 escape hatch works end-to-end (verified against `trishul-smi-pysnmp`). |
| 7 | Python 3.13 CI fix + checklist amendment | done | `_flaky_stat` shim forwards stdlib kwargs (3.13 `follow_symlinks`); release checklist requires ALL workflows green on the pushed commit. |

---

## v0.5.2 — shipped 2026-09-28

`tsmi lint --fix` auto-remediation, lint scoping fix, and JSON IR enrichment (details: `docs/plans/v0.5.2_plan.md`).

| # | Item | Status | Notes |
|---|------|--------|-------|
| 1 | `tsmi lint --fix` | done | Mechanical fixes for type-role `missing-import` (add import when uniquely resolvable) and `unused-import`; local files only; span-confined edits; SMIv1 `EXPORTS` handled. (#31) |
| 2 | `--diff` dry-run | done | Unified diffs, writes nothing; dry-run exit codes documented as hypothetical-outcome. |
| 3 | Safety rules | done | Idempotency, byte-preservation of untouched lines, rollback-on-unparseable, HTTP/ZIP sources report-only — each pinned by test; clause removal is span-granular (review blocker fixed pre-tag). |
| 4 | `missing-description` scoping fix | done | Module-level check fires only on object-bearing modules; TC-only modules without MODULE-IDENTITY (`SNMPv2-TC` et al.) no longer false-flagged — corpus re-lint confirms zero TC-only firings. (#34) |
| 5 | Object-level `enums` in JSON IR | done | INTEGER/BITS label→number mappings for value-level rendering (`ifOperStatus` → `up(1)`). Additive field; `schema_version` stays 1.1. (#35) |
| 6 | Object-level `units` in JSON IR | done | UNITS clause threaded from grammar through transformer to formatter; round-trips the MibCache; SMIv1 has none. (#35) |
| 7 | Object-level `constraints` in JSON IR | done | Numeric ranges and size limits when present; also fixed BITS `named_bits` being dropped at transform time. (#35) |
| 8 | IR schema policy + docs | done | New fields additive and optional; contract tests pin them; `docs/json-bundles.md` updated. Verified loadable by trishul-snmp 0.5.1 (the consumer rendering follow-up stays on the tsnmp roadmap). (#35) |

---

## v0.5.3 — shipped 2026-09-29

Open-issue closure and workflow hardening: watch dependency recovery and exit contract, alias-aware module-scoped OID resolution, lint detection-semantics fixes, `lint --fix` safety guards, and output write-failure handling (details: `docs/plans/v0.5.3_plan.md`).

| # | Item | Status | Notes |
|---|------|--------|-------|
| 1 | Verify + close stale issues | done | #31 and #34 verified as delivered in v0.5.2 (regression groups green, changelog records both) and closed. |
| 2 | Repeated `FROM` merge + macro/TC use counting | done | Union-style import merge in source order; TC macro and macro-body symbol uses counted (import-map-restricted token harvest). Corpus `unused-import` 650→450; `IPV6-TC`/`SNMPv2-CONF` at zero. (#37) |
| 3 | SMIv2 language for import-free roots | done | Parsed dialect carried into `MibModule.language`. (#41) |
| 4 | Alias-aware order + module-scoped OIDs | done | Import edges mapped through aliases before sort/cycle detection; OID parent lookup own module → imported provider → well-known → unique closure, ambiguous left unresolved. (#39) |
| 5 | `lint --fix` hardening | done | Source-identity fingerprint guard (offline-cache fallback refused), per-module overlap degradation, trailing-comment retention. (#36) |
| 6 | Write failures + watch exit contract | done | Module write failures raise `WriterError` → CLI exit 1; watch exits 1 on outstanding failed/missing/stale at stop, recovery clears. (#40) |
| 7 | `convert` path validation | done | `validate_mib_name()` on `exportSymbols()` names before path construction. (local review C1) |
| 8 | Watch recovery + actual-source tracking | done | Adoption recompiles failed dependents; deletion marks outputs stale (cache fallback cannot mask); watch keyed by actual source path, misnamed files polled. (#38, C2) |
| 9 | Module-level `missing-description` rescope | done | Follow-on from #41: object-bearing = actual OBJECT-TYPE/notification instances; registry/root modules cleared — zero module-level corpus findings. |
| 10 | Deferred review findings | filed | v0.5.3 review chain minors/nits and gate dev-deps gaps tracked in #42 for post-release triage. |

---

## v0.5.4 — shipped 2026-12-05

Security, concurrency, and compatibility hardening across fetch, cache, parser, linter, and CLI.

| # | Item | Status | Notes |
|---|------|--------|-------|
| 1 | CLI `--version` / `-V` & `convert` parity | done | Root `--version`/`-V` flag and `tsmi convert --no-texts --reproducible` parity. |
| 2 | Public exports & type-level JSON IR `enums` | done | `MibSizeLimitError`, `NetworkError`, `CodeGenError`, `FormatterProtocol`, and TC/derived-type `enums` + `class` distinction. |
| 3 | Security & fetch/cache hardening | done | SSRF protection, 250-char `validate_mib_name()` + symlink containment, ZipReader bounds, `SECURITY.md`, SHA-pinned Actions, and `bandit` CI check. |
| 4 | Parser, linter, watch & Windows fixes | done | Persistent `_PARSE_EXECUTOR`, schema-v2 `MibCache`, `O(N)` BFS `resolve_oids()`, `lint --format json` ANSI-free stdout, Windows cp1252 & atomic-replace retries, offline release gate. |

---

## v0.5.5 — shipped 2026-12-05

JSON IR enum threading, circular-import resilience, and parser/CLI performance overhaul.

| # | Item | Status | Notes |
|---|------|--------|-------|
| 1 | TC-derived `enums` on `OBJECT-TYPE` nodes | done | `_resolve_tc_enums()` threads local/imported TC `enum`/`bits` constraints onto scalars and table columns in JSON IR. (#44, #59) |
| 2 | Graceful circular-import handling | done | `topological_sort_with_cycles()` condenses import cycles via Tarjan SCCs with non-fatal warnings instead of aborting. (#45, #59) |
| 3 | Public `source_fingerprint()` & watch `Ctrl-C` fix | done | Exposed `source_fingerprint()` and preserved watch exit-1 contract on `KeyboardInterrupt`. (#42, #59) |
| 4 | Parser, LALR disk cache & formatter performance | done | Single-pass regex masking, inline LALR `MibTransformer`, keyed LALR disk cache, batched wave parsing, and `JsonFormatter` hot-path cleanup. (#61) |
| 5 | CLI startup latency & RSS optimization | done | `_LazyConsole` proxy, `rich_markup_mode=None`, deferred stdlib imports, and extended PEP 562 lazy package exports. (#62) |

---

## v0.6.0 — shipped 2026-12-06

SMIv2 diagnostics, opt-in permissive mode, `smilint` conformance profiles + SARIF 2.1.0, and zero-framework CLI version fast path (details: `docs/plans/v0.6.0_plan.md`).

| # | Item | Status | Notes |
|---|------|--------|-------|
| 1 | Release plan & issue #48 label validation PDR | done | Documented RFC 2578 §7.1.1/§7.1.4 validation boundaries and profile split. (#48, #63) |
| 2 | Contextual parse failure diagnostics | done | `ParseError` emits line/column, source excerpt with caret, and RFC 2578 remediation hints. (#47, #66) |
| 3 | Opt-in permissive SMIv2 mode (`--permissive`) | done | Accepts uppercase-initial enum/BITS labels with warnings on `compile` & `lint`, with isolated cache keys. (#65, #67) |
| 4 | SMIv2 lint conformance, profiles & SARIF 2.1.0 | done | `duplicate-enum-label` (`core`); `invalid-named-number-label`, `identifier-length`, `duplicate-enum-value`, `invalid-index-reference` (`strict`); `--profile`, `--select`, `--ignore`, `--format sarif`, and `docs/smilint-conformance.md`. (#46, #48, #68) |
| 5 | Zero-framework `--version` fast path & docs sync | done | `trishul_smi.cli.entrypoint:main` + lazy `trishul_smi.cli` avoid `typer`/`click`/`rich`/`asyncio`/`ssl` on `--version`/`-V`/`version`; docs synced and regression benchmark verified. (#69) |

---

## v0.6.1 — shipped 2026-12-08

Pre-flight MIB input validation, smart `--mib-dir` auto-discovery, and permissive JSON compile provenance.

| # | Item | Status | Notes |
|---|------|--------|-------|
| 1 | Fast MIB validation (`is_mib_file` / `validate_mib`), smart `--mib-dir` discovery & `tsmi check` | done | Zero-Lark structural sniffers, parse-only `validate_mib()`, `HINT_NOT_A_MIB`, non-MIB skipping in auto-discovery & watch mode, and `tsmi check` CLI. (#71, #74) |
| 2 | Permissive compile provenance in JSON IR & `manifest.json` | done | Additive `compile_mode` + deterministic parser `warnings` on `<Module>.json` and `compile_mode` + `warning_count` on `manifest.json`; strict output stays byte-identical to `v0.6.0`. (#72) |

---

## v0.6.2 — shipped 2026-12-21

| Item | Status | Notes |
|------|--------|-------|
| Security, correctness, and performance hardening | done | #88–94, remaining #95 fixes, #96–98; see the [changelog](CHANGELOG.md#062--2026-12-21). |
| README, benchmark documentation, and offline walkthrough | done | #77, #79, #83, #85. |

## v0.6.3 — patch release scope (2026-12-31)

| Item | Status | Notes |
|------|--------|-------|
| Python parser edge cases and Python-native schema 4 | done | #105: trailing label hyphens and INDEX/OBJECTS commas; strict errors and permissive warnings; empty OCTET STRING controls; mandatory source-backed recache. |
| Resolver collision cache provenance | done | #82, #84: the reported cache status follows surviving content. |
| Qualified OIDs across import cycles | done | #80: bounded local/explicit import parent resolution within each true SCC; unresolved cycles stay unresolved. |
| Vendor notification descriptors | done | #100 notification bucket only: uppercase-initial non-reserved SMIv2 NOTIFICATION-TYPE descriptors and references in notification OBJECTS / notification-group NOTIFICATIONS; permissive only, with source-located strict rejection. |
| Release-action pin and README contributor badge | done | #103; XERJ Corpus Hub badge. |
| Hot-path parser, reader, OID and formatter optimizations | done | Optimized runtime `ca1ed3d3` preserves prior output and reduces deterministic work/allocation; paired native real16 cold strict latency is 2.93% lower versus `affc0fe`. |
| Version bump, corpus and runtime CI | done | Version 0.6.3; 4,177 strict / 4,602 permissive successes of 4,820, all 9,640 outcomes equal prior candidate. Exact runtime CI and evidence-only checkpoint each passed 9/9. |
| Full release performance qualification | deferred | 90/108 paired triplets; 23/24 completed primary gates passed, one HOLD for baseline noise, two workloads unmeasured after host guard. Maintainer elected to proceed with disclosed uncertainty. See [optimization validation](v063-optimization-validation.md). |
| Publication | done | Published on [GitHub](https://github.com/tosumitdhaka/trishul-smi/releases/tag/v0.6.3) and [PyPI](https://pypi.org/project/trishul-smi/0.6.3/). The v0.6.3 full-performance HOLD remains part of that release’s record. |

## v0.6.4 — shipped 2027-01-02

Published the [#95 formatter-sidecar fix](https://github.com/tosumitdhaka/trishul-smi/issues/95), Python 3.14/3.15 classifiers and the [Production/Stable classifier](https://github.com/tosumitdhaka/trishul-smi/issues/119). See the [changelog](CHANGELOG.md#064--2027-01-02) and [release validation](benchmarks.md#v064-vs-v063-release-validation).

## Backlog

Items are promoted into per-release plans (see `docs/plans/`):

- **Deferred vendor syntax:** #100 IMPORTS commas before FROM and all other
  buckets beyond notification descriptors remain open; broader #78 vendor
  parser/resolution work remains deferred.
- **Deferred parser checks:** [#87](https://github.com/tosumitdhaka/trishul-smi/issues/87) and #95's SMIv1 uppercase `TRAP-TYPE` descriptor check stay deferred. See the [scope decision](plans/v0.6.4_plan.md); Rust parity remains separate.
- **Deferred `smilint` level 5–6 checks** (tracked in `docs/smilint-conformance.md`): `index-exceeds-too-large`, `rowstatus-access`, `counter-range`, `defval-basetype`, and `group-membership`.
- **Future `v0.6+` performance levers** (tracked in `docs/benchmarks.md`): optional compiled lexer/parser backend for 500+ MIB corpora and free-threaded Python (`3.13t+`) / multiprocessing wave scaling.
- **Dropped (2026-09-22):** MIB borrowing — its value is already covered by the curated local corpus, fingerprinted cache, offline fallback, and HTTP sources.
