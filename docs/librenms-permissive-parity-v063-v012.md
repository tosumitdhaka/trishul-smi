# LibreNMS permissive compilation: Python and Rust, where the 185-target gap really is

**Correctness study, 1 January 2027.** We compared the released Python and Rust Trishul SMI compilers against the same 4,820 size-eligible, explicitly requested LibreNMS MIBs. Python v0.6.3 compiles **4,602 (95.48%)**; Rust v0.1.2 compiles **4,785 (99.27%)** with verified request identity. Rust has 185 successes that Python does not. But 108 of those 185 have at least one missing dependency, numeric OID or object-reference witness in the emitted data. Permissive parity therefore requires more than making the Python parser accept the same number of files.

This report records observed behavior, not a conformance certificate, a speed comparison, or a release promise. The [implementation plan](plans/v0.6.4_plan.md) proposes bounded recoveries and tracks all nine then-open Python issues.

For the later, unreleased Python candidate, see the [ambiguity follow-up](plans/v0.6.4_ambiguity_followup.md). This report remains the released-runtime baseline.

## 1. The complete comparison

The denominator is **4,820 explicit roots**, not the number of emitted files or transitive dependency results. A successful result must be compiled or cached for the **exact requested source**, with matching declared module, source fingerprint and artifact/manifest identity.

| Explicit root outcome in permissive mode | Count | Share of 4,820 |
|---|---:|---:|
| Both compiled | 4,600 | 95.44% |
| Rust compiled, Python failed | 185 | 3.84% |
| Python compiled, Rust explicitly rejected | 0 | 0.00% |
| Both rejected | 33 | 0.68% |
| Python compiled, Rust result identity HOLD | 2 | 0.04% |
| **Total** | **4,820** | **100.00%** |

The complete [target ledger](data/librenms-permissive-parity-v063-v012.csv) includes every requested name, source-relative path and raw SHA-256, batch, per-arm status and failure group. The identity HOLD rows must remain in the denominator. Rust's aggregate verified-success count is 183 higher than Python's, because two Python successes have no comparable Rust result. It is not a list of 183 fixes.

| Measured outcome | Python v0.6.3 | Rust v0.1.2 |
|---|---:|---:|
| Strict compiled or cached | 4,177 (86.66%) | Not measured |
| Permissive compiled or cached, verified | 4,602 (95.48%) | 4,785 (99.27%) |
| Permissive compiled, not cache hit | 4,370 | 4,539 |
| Permissive cached | 232 | 246 |
| Permissive failed/rejected | 218 | 33 |
| Permissive compile identity HOLD | 0 | 2 |

Direct parsing is a different operation from source-verified name-based compilation. Rust's source-only parser accepted **4,787** and rejected **33**; neither of the two compiled-result identity HOLDs is a parser failure. Specifically:

- `Juniper-LICENSE-MIB`: the exact selected source parsed, but no corresponding explicit compile result was present.
- `Juniper-SUBSCRIBER-MIB`: the exact selected source parsed, but the compilation result mapped to the other, uppercase source.

See [Rust #25](https://github.com/tosumitdhaka/trishul-smi-rust/issues/25). Case-folding a name or assigning the output of the adjacent module to the request is not a valid recovery.

Python strict remains the default. Its 4,177 successes are all retained among the 4,602 permissive successes: permissive recovers 425. The existing six intentional strict losses compared with v0.6.2 are explained in the [v0.6.3 optimization evidence](v063-optimization-validation.md). Do not compare the Python strict count with an unmeasured Rust strict count.

## 2. Where compilation stops

The 218 Python permissive failures break into 141 direct parsing failures and 77 dependency-blocked requests. Of those 77, 54 depend on a present provider that failed parsing, and 23 are blocked by seven absent provider names.

| First failing stage | Both rejected | Rust-only | Python failures |
|---|---:|---:|---:|
| Direct parse | 33 | 108 | 141 |
| Present provider failed parsing | 0 | 54 | 54 |
| Provider absent from the pinned tree | 0 | 23 | 23 |
| **Total** | **33** | **185** | **218** |

The first observed failure is not the only possible fault. Repairing one originating module can unblock several dependents, or expose another syntax error. Recount direct targets after each change rather than adding historical projections.

### Small, testable first recoveries

| Observed first blocker | Current evidence and candidate scope |
|---|---|
| Underscores in INTEGER enumerations / BITS labels | 30 roots (27 INTEGER, 3 BITS), plus seven conditional dependents. Accept only in that label context in permissive mode; warn, keep exact spelling, order and numeric meaning. |
| SMIv1 OBJECT-TYPE status / UNITS | 15 STATUS current and four UNITS roots with verified Rust numeric output. The fifth, DeltaUPS-MIB, fails at UNITS in Python and later in the input in Rust. Preserve clauses and dialect, do not force autodetection. |
| Hexadecimal Unsigned32 range | DLINKSW-NETWORK-ACCESS-MIB has 79/79 numeric OIDs in Rust. The upper bound 0xffffffff is 4,294,967,295. Three dependent targets may follow; prove each separately. |
| Stray comma before IMPORTS FROM | 14 direct roots (13 Rust-only, one rejected by both) and five conditional dependents. Accept exactly one malformed trailing comma only on a nonempty symbol list, preserving provider ownership with both parser engines. |
| Group/trap references, INDEX and SEQUENCE | Investigate exact case-sensitive references and grammar contexts. Twelve INDEX failures are Rust-only, but only five first references have an exact local column witness. Thirteen SEQUENCE first failures need explicit lexical and field-representation tests. |

These are candidate changes, not already implemented recoveries or guaranteed additions to a future release. Fourteen additional underscore first blockers occur outside named numbers. Eight digit-initial and six quoted named-number first blockers fail in **both** compilers; accepting these is not needed to close the measured Rust-only gap.

## 3. Why a successful compile is not enough

We screened the released Rust artifacts for the 185 Rust-only requests, using the emitted transitive module closure, absolute numeric OIDs in the root, and exact object-reference witnesses.

| Necessary evidence missing | Roots flagged |
|---|---:|
| A literal IMPORTS provider absent from the reachable same-batch emitted closure | 60 (50 immediate, 10 transitive only) |
| An absolute numeric OID missing for at least one root descriptor | 32 (2,628 names) |
| At least one exact-object witness missing for INDEX, AUGMENTS or an ordered member | 59 |
| **At least one screen flags the root** | **108 (58.38%)** |
| **None of these three screens flags the root** | **77 (41.62%)** |

The first two screens overlap on 24 roots, for a union of 68; the third screen adds 40. This explains why the flags do not sum to 108. The 77 clear roots have **not** been certified as semantically correct. Some flagged references can be legitimate aliases, implicit base/macro providers or SMIv1 type-valued INDEX entries. Source-aware review must distinguish these from real unresolved dependencies and invalid references. The [semantic evidence](data/parity-semantic-summary.json) records the counts and caveats.

Three examples illustrate different remedies:

- **Recover a token without changing meaning.** A source label such as `ssl3_0` in DLINKSW-SSL-MIB or `bcast_probe_response` in a Cisco enum has a concrete original spelling and numeric assignment. Recover the defined name only in the offending grammar position and keep its diagnostic.
- **Prove the canonical provider.** [DNS-SERVER-MIB](https://github.com/librenms/librenms/blob/511b1b61a75a7b485be817f888434a9ac23a628b/mibs/DNS-SERVER-MIB) uses the historical RFC-1213 spelling. Check the original import and the canonical RFC1213-MIB export before accepting the witnessed numeric descendant `1.3.6.1.2.1.32`. Four sole-provider roots and six other conditional dependent targets need symbol-by-symbol proof; no blanket alias rule.
- **Do not invent a substitute provider.** CISCO-FRAME-RELAY-MIB emits output in Rust although its literal RFC1315-MIB provider is absent from the pinned input and its INDEX/AUGMENTS lack original witnesses. The later [Frame Relay DTE MIB](https://www.rfc-editor.org/rfc/rfc2115) is not automatically an equivalent provider. Treat this as unresolved until the exact dependency or an explicitly supported migration is established.

These screens should never become a reason to manufacture a numeric OID, omit an unresolved constraint, or silently choose the closest matching name.

## 4. Even common success is not full output parity

The 4,600 common explicit roots include 878,106 distinct module-qualified object/notification names and 66,558 type names in **each** arm. The name sets match. A narrower raw projection of same-section names and dotted OIDs matches for only **4,414/4,600 modules (95.96%)**. A matching projection does not establish equality of all semantics or byte-for-byte JSON.

| Additional comparison | Observation |
|---|---:|
| SMIv1 TRAP records relocated from Python objects to Rust notifications | 7,871 |
| Relocated TRAP records with equal dotted OID | 7,868 |
| Duplicate names with both TRAP and NOTIFICATION declarations in Python, one in Rust | 61 |
| Numeric OID conflicts for the jointly named notification in those duplicates | 24 |
| Same-section descriptors unresolved in both, Python suffix path vs Rust empty path | 3,553 |
| Raw object member-list differences | 3,559 across 1,467 roots |
| Raw object enum-map differences | 18,355 across 1,691 roots |
| Raw object node-type differences | 2,382 across 45 roots |

The raw field counts are not defect counts. Ordered members, type expansion, constraints, optional node type, and section layout have different possible explanations. For example, normal TRAP relocation preserves class, enterprise, trap number and ordered members; the optional Rust node-type field does not by itself make that relocation wrong. In contrast, `AATS-MIB::aatsBasicCompliance` has members in Python but loses them in Rust; investigate that semantic difference.

In [DELL-SHADOW-MIB](https://github.com/librenms/librenms/blob/511b1b61a75a7b485be817f888434a9ac23a628b/mibs/dell/DELL-SHADOW-MIB#L787-L896), `eventBrowserLogin` has both a NOTIFICATION-TYPE and a TRAP-TYPE declaration. The two distinct OIDs have suffixes `…4.11` and `…4.0.11`. Python retains both in separate sections; Rust retains the TRAP. Do not flatten the two records and claim a numeric match.

Two actionable examples on otherwise common roots:

| Target descriptor | Python | Rust |
|---|---|---|
| DISMAN-EVENT-MIB::sysUpTimeInstance | Unresolved suffix [0] | 1.3.6.1.2.1.1.3.0 |
| NETONIX-SWITCH-MIB::netonixSwitchGroup | Unresolved | 1.3.6.1.6.3.1.2.2.8 |

Both declare imports from SNMPv2-MIB, whose artifact is present in the Rust batch but absent from the corresponding Python batch. Reproduce the difference with the actual provider and same cache/process scope. Separately, three relocated DragonWave TRAPs have numeric Rust OIDs but unresolved Python OIDs; verify the ENTERPRISE parent and original inputs before accepting either as correct.

The ten permissive manifest/OID-index pairs in each arm are internally consistent with their own emitted outputs: no false owner or omitted unique owner was found. Python omits 21,080 ambiguous keys and Rust 22,934, summed across batches. These are not distinct corpus-wide OID counts, and internal consistency does not prove that the compilers chose the same providers or owners.

**Consumer compatibility:** the 3,553 jointly unresolved descriptors are represented differently (suffix-only Python paths vs empty Rust paths). Neither is a verified absolute OID. Some existing SNMP consumers can index a nonempty path as if it were absolute. Correct the consumer contract and tests first; then design any producer migration explicitly. Do not silently change the existing JSON IR v1.1 format to make the projections align.

## 5. What parity should mean

We recommend **bounded syntactic tolerance with warnings and exact unambiguous binding**, not global fail-open. A vendor naming or punctuation extension belongs in permissive mode only when the original label, order, value, range and references can be retained. Missing providers, conflicting declarations and contradictory constraints need diagnostics and a specific compatibility decision.

A future opt-in **partial compilation** contract could expose unresolved entities and missing dependency information separately from complete results. It is not an existing guarantee of this release; such work requires consumer-first compatibility, a defined IR/result representation, explicit status and warnings, and no index entries for unresolved or ambiguous OIDs. No unknown symbol should silently turn into a valid absolute numeric OID. Strict defaults, security/resource limits and all current valid inputs must remain intact.

The [stage plan and issue triage](plans/v0.6.4_plan.md) sequence the work:

1. Freeze input and semantic contracts; reproduce identity and numeric provider discrepancies.
2. Make scoped label, SMIv1 clause and bounded range recoveries, with negative controls and both parser engines.
3. Address import punctuation and group/reference grammar, then INDEX/SEQUENCE only with exact source and output witnesses.
4. Resolve proven historical provider aliases individually. Leave absent, ambiguous or invalid input exceptions explicit.
5. After each coherent change, recheck every 4,820 strict and 4,820 permissive Python input. Preserve the accepted baseline **sets**, not just their counts; validate semantic changes, cache namespaces/epoch and offline/upgrade behavior, sidecars, installed CLI/API and the [release checklist](release-checklist.md). Keep related Rust and downstream SNMP compatibility decisions separate until tested.

Success is supported inputs compiling to usable, verified output, with explicit exceptions and no unexplained regressions. **100% acceptance of malformed vendor inputs is not the objective.**

## 6. How the study was performed

| Input | Pinned value |
|---|---|
| Python release | [v0.6.3](https://github.com/tosumitdhaka/trishul-smi/releases/tag/v0.6.3), commit `dd82e3d6104f3a37abb65ecd673b860fecdd628f` |
| [Published Python wheel](https://pypi.org/project/trishul-smi/0.6.3/#files), SHA-256 | `9b29a03dcbafd3c2ba6e968a83bd6620abffaefff256b611eb75b33b56f8a8c4` |
| Rust release | [v0.1.2](https://github.com/tosumitdhaka/trishul-smi-rust/releases/tag/v0.1.2), commit `ebd7e975f9b5c1a30745dee707815c9571b47de1` |
| [Installed Rust Linux x86-64 cp310-abi3 wheel](https://pypi.org/project/trishul-smi-rust/0.1.2/#files), SHA-256 | `6233819d8ffcd88c4d0c47361dd5060fb43d64ef3579e81a14b6211fe01f9f86` |
| [LibreNMS source](https://github.com/librenms/librenms/tree/511b1b61a75a7b485be817f888434a9ac23a628b/mibs) | Commit `511b1b61a75a7b485be817f888434a9ac23a628b` |
| Source archive SHA-256 | `9cd6b8b9e24fec81396c8d857350b83b4185062d053f3426cbcafedd34415f68` |
| Input manifest SHA-256 | `e1cf72bf236d437afddcc8885e692c8eeca77e6baf2843ab376115931b1c2b45` |

There are 4,984 underlying files (433,878,906 source bytes), 418 ordered reader directories and 4,822 exact stems. The same two roots above the existing 10 MiB limit, AX-SMC-MIB and METASWITCH-MIB, are excluded. No absent provider was downloaded. Multiple files share 148 stems, 137 with nonidentical bytes; selecting the exact path matters. The ledger records raw source bytes by hash; do not confuse those hashes with the decoded text fingerprint. In 171 verified Rust successes a Latin-1-to-UTF-8 fingerprint was needed.

The Python arm reuses the verified 9,640-target archived run of installed runtime `ca1ed3d32e319476fc075bf24fa150e4d2836532`, all 45 runtime package files of which match the published wheel. The Rust arm is a fresh correctness run of the installed v0.1.2 Python binding on CPython 3.12.16, including separate source-only parsing. It does not include the unmerged [Rust PR #27](https://github.com/tosumitdhaka/trishul-smi-rust/pull/27).

Both compile arms use the ordered reader roots, suffix precedence (no suffix, .mib, .txt, .my), case-sensitive requested names in nine batches of 500 and one of 320, fresh process and output directory per batch, and a fresh mode-native cache shared across batches. Readers were offline and output included manifest and OID index. Distinguish direct root status, dependency status, name/hash identity, and artifact inspection. Full source and API configuration are in the [plan's reproduction contract](plans/v0.6.4_plan.md#what-was-compared).

### Performance is a different question

This correctness comparison contains **no timing measurements** and establishes neither a speed advantage nor cross-runtime throughput parity. Previous Python full-performance evidence remains HOLD: the published v0.6.2 comparison completed 90/108 triplets and stopped after the baseline full CPU-pressure guard failed; 23/24 completed primary metrics passed, one remained noisy. The later 12-triplet hosted smoke was descriptive. For the historical observations and limits, see [v0.6.3 optimization validation](v063-optimization-validation.md) and the [hosted comparison protocol](../benchmarks/README.md). Any subsequent frozen runtime candidate must receive a new preregistered, same-work comparison against v0.6.3 on the approved standard GitHub-hosted Linux runner, with all existing host, A/A and regression gates.

## Evidence and further reading

- [Full 4,820-root outcome CSV](data/librenms-permissive-parity-v063-v012.csv) (SHA-256 `d9bc25f3ea75aee417c874f60b63773879b967a254f623d686806030ea3238a7`)
- [Matrix provenance and definitions](data/librenms-permissive-parity-v063-v012-proof.json) (SHA-256 `b35571432b9e1d25ce2fd4fe02ebbb97a6b0090979288d03430f924c57305b58`)
- [Semantic and sidecar comparison summary](data/parity-semantic-summary.json) (SHA-256 `0e51c27f3bfbcb2d685df85d92a54f15b6beb1460f9e1e10e0b0c578e0ba6e01`)
- [Verify hashes and recount the ledger; planned acceptance gates](plans/v0.6.4_plan.md#evidence-files)
- [Roadmap](roadmap.md), [JSON bundle contract](json-bundles.md), [release checklist](release-checklist.md)

The public appendices contain derived names, counts, hashes and outcomes, not redistributed vendor source, full compiled MIBs or caches.
