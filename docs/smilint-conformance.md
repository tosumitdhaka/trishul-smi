# `smilint` Conformance Matrix & SMIv2 Lint Guide

`trishul-smi` (`tsmi lint`) provides fast, deterministic MIB validation built on the same
resolve pipeline as `tsmi compile`. Rather than re-implementing every heuristic from
`libsmi`/`smilint` (levels 1–9), `trishul-smi` separates **syntax/grammar validation**
(`ParseError`) from **post-parse lint checks** grouped into two profiles (`core` and `strict`),
with per-check filtering (`--select` / `--ignore`) and SARIF 2.1.0 output (`--format sarif`).

## Lint Profiles

| Profile | Default? | Intended Use | Included Checks |
|---|---|---|---|
| `core` | **Yes** | Everyday CI gating and vendor MIB ingestion without false positives on legacy SMIv1-converted MIBs | `missing-import`, `undefined-type`, `unresolvable-oid`, `unused-import`, `duplicate-oid-arc`, `missing-status`, `missing-description`, `duplicate-enum-label` |
| `strict` | Opt-in (`--profile strict`) | Authoring clean RFC 2578/2580-compliant SMIv2 MIBs and auditing third-party MIB quality | All `core` checks **plus** `invalid-named-number-label`, `identifier-length`, `duplicate-enum-value`, `invalid-index-reference` |

### Why `duplicate-enum-label` is in `core`

Duplicate labels inside an `INTEGER { ... }` or `BITS { ... }` definition (for example,
`dupLabel(1), dupLabel(2)`) are invalid in both SMIv1 and SMIv2 with zero provenance ambiguity
and silently overwrite keys in the emitted JSON `enums` map. It is therefore an `error` in
`--profile core`.

### Why `invalid-named-number-label` is in `strict`

RFC 2578 §7.1.1 forbids hyphens in SMIv2 `INTEGER` named-number labels **except** in modules
converted from SMIv1, while RFC 2578 §7.1.4 forbids hyphens in `BITS` labels unconditionally.
Because SMIv2 has no machine-readable "converted from SMIv1" header, flagging hyphenated
`INTEGER` labels by default would cause false-positive CI failures on valid SMIv1-converted
MIBs under the default `--fail-level all`. `invalid-named-number-label` therefore lives in
`--profile strict` as a `warning`, is skipped for `SMIv1` modules, and can be suppressed per-run
with `--ignore invalid-named-number-label`.

---

## `smilint` Levels 1–9 Conformance Matrix

`smilint` classifies diagnostics from level `1` (fatal/internal errors) to level `6` (minor
warnings/style) and `7–9` (extended/pedantic checks). The table below maps key `smilint`
checks to their `trishul-smi` equivalents, profiles, and deliberate deviations.

| `smilint` Level | `smilint` Check / Category | `trishul-smi` Mapping | Profile / Stage | Severity | Notes & Deliberate Deviations |
|---|---|---|---|---|---|
| 1 | `syntax-error` / lexical errors (e.g. underscores in identifiers, malformed ASN.1) | `ParseError` (`parse-error` in SARIF) | Parse stage | `error` | Malformed syntax always fails parsing with line/column, source excerpt, caret, and RFC 2578 hints (`#47`). |
| 1–2 | Uppercase-initial enum / BITS label (`namenumber-initial-uppercase`) | `ParseError` (default) or `invalid-named-number-label` (with `--permissive`) | Parse stage / `strict` | `error` (strict parse) / `warning` (`--permissive` + `--profile strict`) | Rejected at parse time by default per RFC 2578 §7.1.1 / §7.1.4; accepted with warning under `--permissive` and also reported by `invalid-named-number-label` in `--profile strict`. |
| 2 | `import-not-found` / missing module | `resolve_errors` (`resolve-error` in SARIF) | Resolve stage | `error` | Surfaced in `resolve_errors`; causes exit code `1` under both `--fail-level all` and `--fail-level error`. |
| 2 | `identifier-not-imported` / unknown referenced symbol | `missing-import` | `core` | `error` (TYPE role) / `warning` (MEMBER/OID role) | TYPE-role missing imports are fixable with `--fix` when a unique provider exists in the closure. |
| 2 | `type-unknown` / unresolved TC or derived type | `undefined-type` | `core` | `error` | Walks transitive TC/type chains across the resolved module closure. |
| 2 | `oid-registered` / unresolvable parent OID | `unresolvable-oid` | `core` | `error` | Runs after `resolve_oids`; dead-end OID parent chains fail compilation usability. |
| 2 | `namenumber-redefined` / duplicate enum or BITS label | `duplicate-enum-label` | `core` | `error` | Applies to both `SMIv1` and `SMIv2` modules across `OBJECT-TYPE` and `TEXTUAL-CONVENTION` constraints. |
| 2–3 | `index-element-not-column` / undefined `INDEX` object | `invalid-index-reference` | `strict` | `error` | Flags `INDEX { ... }` entries not defined in-module or imported, or referencing non-`OBJECT-TYPE` constructs; skips bare SMIv1/SMIv2 base types (`INTEGER`, `OCTET STRING`, etc.). |
| 3 | `oid-duplicate` / duplicate OID registration | `duplicate-oid-arc` | `core` | `warning` | Reports duplicate absolute OID arcs across the resolved closure. |
| 3 | `missing-status` / absent mandatory `STATUS` clause | `missing-status` | `core` | `warning` | Applies to STATUS-bearing SMIv2 macros and `TEXTUAL-CONVENTION`s. |
| 3–4 | `missing-description` / absent `DESCRIPTION` clause | `missing-description` | `core` | `warning` | Applies to DESCRIPTION-bearing macros and object-bearing SMIv2 modules without `MODULE-IDENTITY` `DESCRIPTION`. |
| 4 | `import-unused` / unused `IMPORTS` symbol | `unused-import` | `core` | `warning` | Fixable with `--fix` (removes unused symbols or empties `IMPORTS` clause). |
| 4–5 | `namenumber-hyphen` / hyphenated enum or BITS label | `invalid-named-number-label` | `strict` | `warning` | Flags hyphenated `BITS` labels (RFC 2578 §7.1.4) and hyphenated `INTEGER` labels in `SMIv2` (noting RFC 2578 §7.1.1 SMIv1-conversion exception). Skipped for `SMIv1`. Never auto-rewritten by `--fix`. |
| 4–5 | `namenumber-value-redefined` / duplicate enum numeric value | `duplicate-enum-value` | `strict` | `warning` | Flags duplicate numeric values (e.g. `valOne(1), valTwo(1)`) that shadow reverse-lookup labels in downstream consumers. |
| 5 | `identifier-length-64` / identifier exceeds 64 chars | `identifier-length` | `strict` | `warning` | Checks object descriptors, type names, and enum/BITS labels against the 64-character limit (RFC 2578 §3.1 / §7.1.1 / §7.1.4). |
| 5–6 | `identifier-length-32` (32-char SHOULD recommendation) | Not implemented (deferred) | — | — | Advisory RFC 2578 SHOULD limit; intentionally omitted to keep `--profile strict` high-signal. |
| 5–6 | `index-exceeds-too-large` (128-subidentifier OID length), `rowstatus-access`, `counter-range`, `defval-basetype`, `group-membership` | Not implemented (deferred) | — | — | Tracked for incremental future releases; `trishul-smi` prioritizes reference integrity, JSON contract safety, and high-signal SMIv2 conformance checks first. |
| 6–9 | Pedantic naming conventions (`node-name-prefix`, `type-unref`, `revision-order`, `date-in-future`) | Not implemented (intentionally excluded) | — | — | Low-signal stylistic checks that generate high noise on real-world vendor MIB corpora. |

---

## CLI Usage Examples

### Run default `core` profile

```bash
tsmi lint MY-MIB -d ./mibs
```

### Run `strict` SMIv2 conformance profile

```bash
tsmi lint MY-MIB -d ./mibs --profile strict
```

### Fine-grained rule selection with `--select` and `--ignore`

```bash
# Run only label and length checks:
tsmi lint MY-MIB -d ./mibs --select invalid-named-number-label,identifier-length

# Run strict profile but suppress hyphenated-label warnings on SMIv1-converted MIBs:
tsmi lint IF-MIB -d ./mibs --profile strict --ignore invalid-named-number-label

# Repeatable flags are also supported:
tsmi lint MY-MIB -d ./mibs --profile strict --ignore missing-description --ignore unused-import
```

### Emit SARIF 2.1.0 for GitHub Code Scanning

```bash
tsmi lint -d ./mibs --profile strict --format sarif > trishul-smi.sarif
```

### Lint vendor MIBs with uppercase enum labels (`--permissive` + `--profile strict`)

```bash
tsmi lint MIMOSA-MMP-ALARM-MIB -d ./vendor-mibs --permissive --profile strict --format sarif
```

### Auto-fix remains strictly import-only

`tsmi lint --fix` only edits `IMPORTS` blocks for `unused-import` and TYPE-role
`missing-import`. Conformance checks (`duplicate-enum-label`, `invalid-named-number-label`,
`identifier-length`, `duplicate-enum-value`, `invalid-index-reference`) are always report-only
and never rewrite source labels or enum definitions.
