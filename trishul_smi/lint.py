"""MIB lint engine — validation mode plus ``--fix`` remediation (v0.5.2, #31/#34).

This module is the library core of ``tsmi lint``. It reuses the existing
resolve pipeline (fetch → parse → cache → topological sort → ``resolve_oids``)
and inspects the resulting module closure for a small, bounded set of
defects. There is deliberately no new parse path and no grammar change.

Wiring a CLI command is a single call::

    report = asyncio.run(run_lint(names, config, mib_dirs=[...]))

then render :class:`LintReport`. Two stable renderings live here so the CLI
stays a thin wrapper: :func:`lint_report_to_dict` (the machine-readable JSON
document, stable across versions for CI consumers) and
:func:`format_lint_report_text` (the human-readable text mode). This module
carries no terminal/presentation concern beyond those two string/dict
renderings.

Remediation (``--fix``, v0.5.2 plan item 1)
-------------------------------------------
When ``run_lint(..., fix=True)`` is used, the two fixable check kinds are
applied to local ``--mib-dir`` source files:

- ``missing-import`` (TYPE-role only): the missing ``symbol FROM provider``
  import is added when the symbol resolves to exactly one provider module in
  the loaded closure. Ambiguous or unresolvable symbols are reported, not
  fixed.
- ``unused-import``: the unused symbol is removed from the IMPORTS clause;
  the clause is removed entirely when it empties.

Member/OID-role ``missing-import`` findings are NOT fixable (they are legal
unimported OID references). All other checks are report-only. Fixes edit only
the IMPORTS block of the raw source text (other lines are preserved
byte-for-byte), are validated by a re-parse (rollback on failure), and are
restricted to local ``--mib-dir`` files — HTTP/ZIP-sourced modules are
report-only. With ``diff=True`` nothing is written; the caller receives
unified diffs in ``LintReport.diffs`` instead.

Checks (v1 set plus the two v0.5.1 additions; all check ids stable)
------------------------------------------------------------------
``missing-import`` (error/warning)  A symbol is referenced structurally but
                                    is neither imported by the module nor
                                    defined in-module, and is not a built-in
                                    base type or well-known OID root.
                                    Severity is role-dependent: a reference
                                    in a TYPE position (SYNTAX / base type)
                                    is an ``error``; a reference in a
                                    MEMBER/OID position (notification OBJECTS
                                    members, INDEX, AUGMENTS, OID parent,
                                    TRAP-TYPE ENTERPRISE) is a ``warning``.
``undefined-type`` (error)      A SYNTAX / TEXTUAL-CONVENTION / type
                                assignment reference is imported or defined
                                in-module, but walking the type chain finds
                                no concrete base type anywhere in the
                                closure (the provider module does not define
                                it, the chain cycles, or it bottoms out in a
                                non-type).
``unresolvable-oid`` (error)    An object/notification's OID parent chain
                                dead-ends: after ``resolve_oids`` the parent
                                name is still unresolved (it is not a
                                well-known root, not an OID-bearing object
                                in the closure, and not an absolute numeric
                                value such as a numeric TRAP-TYPE enterprise).
``unused-import`` (warning)     An IMPORTS symbol is never referenced by
                                the module.
``duplicate-oid-arc`` (warning) Two or more objects in the closure resolve
                                to the exact same absolute OID (same
                                sub-identifier under the same parent).
``missing-status`` (warning)    A construct whose SMI macro mandates a
                                STATUS clause lacks one. Applies to the
                                SMIv2 macros that carry STATUS (OBJECT-TYPE,
                                OBJECT-IDENTITY, NOTIFICATION-TYPE,
                                OBJECT-GROUP, NOTIFICATION-GROUP,
                                MODULE-COMPLIANCE, AGENT-CAPABILITIES) and
                                to TEXTUAL-CONVENTION definitions.
``missing-description`` (warning)
                                A construct whose SMI macro carries a
                                DESCRIPTION clause lacks one. Applies to the
                                same SMIv2 macros plus TRAP-TYPE, and to the
                                module-level description of an *object-bearing*
                                SMIv2 module — a module that declares objects
                                or notifications but has no MODULE-IDENTITY
                                DESCRIPTION. TC-only modules (``SNMPv2-TC``,
                                ``SNMPv2-CONF``, ``IPV6-TC``) conventionally
                                carry no MODULE-IDENTITY and are not flagged
                                (issue #34).

Severity rationale
------------------
``undefined-type`` and ``unresolvable-oid`` are ``error``: each produces a
module whose compiled output is unusable (an undefined type produces no
meaningful SYNTAX; an unresolvable OID produces no absolute path for the OID
index). ``missing-import`` severity is role-dependent: a reference in a TYPE
position (SYNTAX / base type) is an ``error`` — the module's output is
unusable without the type — while a reference in a MEMBER/OID position
(notification OBJECTS members, INDEX, AUGMENTS, OID parent, TRAP-TYPE
ENTERPRISE) is a ``warning``: those are OID references that resolve by name
across the closure rather than by import, so failing to import them is legal
SMI and common in real vendor trap MIBs. ``unused-import``,
``duplicate-oid-arc``, ``missing-status``, and ``missing-description`` are
``warning``: they never block parsing or output. A missing STATUS/DESCRIPTION
clause is common in older vendor MIBs and does not break compilation — the
field is simply null in the model and the compiled output — so these two
checks are advisory, not blocking.

Scoping notes
-------------
- Macro/keyword usage (the ``OBJECT-TYPE`` in ``foo OBJECT-TYPE ...``) is not
  treated as a reference for ``missing-import``: the grammar guarantees the
  macro exists, so a missing macro import would be noise. It *is* counted as
  a "use" for ``unused-import`` so normal modules are not flagged.
- Built-in SMI/ASN.1 base types (``Integer32``, ``OCTET STRING``, ``Counter``,
  ...) and well-known OID roots (``iso``, ``mib-2``, ``enterprises``, ...)
  are always available without an import.
- Symbols imported FROM ``BASE_MIBS`` modules (e.g. ``DisplayString`` from
  SNMPv2-TC) are trusted as defined types: those infrastructure modules are
  never fetched into the closure, so their definitions cannot be inspected.
- ``undefined-type`` only fires when the immediate symbol is imported or
  defined in-module. A reference that is neither is reported by
  ``missing-import`` instead, so the two checks never double-report the same
  reference.
- ``missing-status`` only fires on constructs whose SMI macro actually
  defines a STATUS clause. MODULE-IDENTITY (no STATUS per RFC 2578),
  TRAP-TYPE (no STATUS per RFC 1215), and OBJECT IDENTIFIER value
  assignments are never flagged. The module-level ``missing-description``
  check applies only to SMIv2 modules (SMIv1 has no module-level DESCRIPTION
  clause) that declare objects or notifications: a TC-only module without a
  MODULE-IDENTITY is legal SMI and is not flagged (issue #34).
- The model does not distinguish a TEXTUAL-CONVENTION from a plain type
  assignment (``Foo ::= OCTET STRING``). Per RFC 2578 a type assignment
  legitimately carries no STATUS/DESCRIPTION, so to avoid false positives the
  type-level checks fire only on definitions carrying TC-only markers — a
  DISPLAY-HINT or a DESCRIPTION (the plain type assignments in the v0.5.0
  corpus carry neither).
- The five v1 checks are otherwise independent: a genuinely broken module can
  legitimately trigger several (e.g. an OID parent that is neither imported
  nor defined fires both ``missing-import`` and ``unresolvable-oid``).
"""

from __future__ import annotations

import asyncio
import bisect
import difflib
import os
import re
import tempfile
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

import orjson

from trishul_smi.config import CompilerConfig
from trishul_smi.errors import ParseError
from trishul_smi.models.mib_module import MibModule
from trishul_smi.parser._constants import BASE_MIBS
from trishul_smi.parser.smi_parser import SmiParser
from trishul_smi.reader.base import FetchProtocol
from trishul_smi.reader.chain import ReaderChain
from trishul_smi.reader.localfile import _EXTENSIONS
from trishul_smi.resolver.cache import MibCache
from trishul_smi.resolver.oid_resolver import WELL_KNOWN_OIDS, resolve_oids
from trishul_smi.resolver.resolver import MibResolver, source_fingerprint
from trishul_smi.version import get_producer_version

# ---------------------------------------------------------------------------
# Public types
# ---------------------------------------------------------------------------


class Severity(str, Enum):
    """Finding severity. Values are stable strings (safe for JSON output)."""

    ERROR = "error"
    WARNING = "warning"


class CheckId(str, Enum):
    """Stable identifiers for the lint check set."""

    MISSING_IMPORT = "missing-import"
    UNDEFINED_TYPE = "undefined-type"
    UNRESOLVABLE_OID = "unresolvable-oid"
    UNUSED_IMPORT = "unused-import"
    DUPLICATE_OID_ARC = "duplicate-oid-arc"
    MISSING_STATUS = "missing-status"
    MISSING_DESCRIPTION = "missing-description"
    DUPLICATE_ENUM_LABEL = "duplicate-enum-label"
    INVALID_NAMED_NUMBER_LABEL = "invalid-named-number-label"
    IDENTIFIER_LENGTH = "identifier-length"
    DUPLICATE_ENUM_VALUE = "duplicate-enum-value"
    INVALID_INDEX_REFERENCE = "invalid-index-reference"


LintProfile = Literal["core", "strict"]

CORE_CHECKS: frozenset[CheckId] = frozenset(
    {
        CheckId.MISSING_IMPORT,
        CheckId.UNDEFINED_TYPE,
        CheckId.UNRESOLVABLE_OID,
        CheckId.UNUSED_IMPORT,
        CheckId.DUPLICATE_OID_ARC,
        CheckId.MISSING_STATUS,
        CheckId.MISSING_DESCRIPTION,
        CheckId.DUPLICATE_ENUM_LABEL,
    }
)

STRICT_ONLY_CHECKS: frozenset[CheckId] = frozenset(
    {
        CheckId.INVALID_NAMED_NUMBER_LABEL,
        CheckId.IDENTIFIER_LENGTH,
        CheckId.DUPLICATE_ENUM_VALUE,
        CheckId.INVALID_INDEX_REFERENCE,
    }
)

STRICT_CHECKS: frozenset[CheckId] = CORE_CHECKS | STRICT_ONLY_CHECKS

PROFILE_CHECKS: dict[LintProfile, frozenset[CheckId]] = {
    "core": CORE_CHECKS,
    "strict": STRICT_CHECKS,
}

VALID_CHECK_IDS: frozenset[str] = frozenset(c.value for c in CheckId)


def resolve_active_checks(
    profile: LintProfile = "core",
    select: set[CheckId] | None = None,
    ignore: set[CheckId] | None = None,
) -> frozenset[CheckId]:
    """Compute the active set of checks from *profile*, *select*, and *ignore*."""
    if profile not in PROFILE_CHECKS:
        valid = ", ".join(sorted(PROFILE_CHECKS))
        raise ValueError(f"Unknown lint profile {profile!r}; expected one of: {valid}")
    base = frozenset(select) if select is not None else PROFILE_CHECKS[profile]
    return base - frozenset(ignore or ())


@dataclass(frozen=True)
class LintFinding:
    """A single defect reported by the lint engine.

    Attributes:
        check: Stable check id (see :class:`CheckId`).
        severity: ``error`` or ``warning``.
        module: Declared name of the module the finding belongs to.
        symbol: The symbol/object most directly involved (imported symbol,
            type reference, object name), or None when not applicable.
        message: Human-readable description.
        line: 1-based line number in the module source when available.
        column: 1-based column number in the module source when available.
    """

    check: CheckId
    severity: Severity
    module: str
    symbol: str | None
    message: str
    line: int | None = None
    column: int | None = None


class FixStatus(str, Enum):
    """Outcome of a fixable finding under ``--fix`` (stable strings for JSON)."""

    FIXED = "fixed"
    LEFT = "left"


@dataclass(frozen=True)
class FixedFinding:
    """One fixable finding's outcome under ``--fix``.

    Attributes:
        module: Declared name of the module the finding belongs to.
        check: The fixable check id (``missing-import`` type-role or
            ``unused-import``).
        severity: The original finding's severity.
        symbol: The symbol involved, or None when not applicable.
        file: Local source file path when a local source exists; None when
            the module was not sourced from a local ``--mib-dir`` file.
        status: ``fixed`` or ``left``.
        message: Human description of the fix applied, or the reason the
            finding was left unfixed.
    """

    module: str
    check: CheckId
    severity: Severity
    symbol: str | None
    file: str | None
    status: FixStatus
    message: str


@dataclass(frozen=True)
class LintSummary:
    """Aggregate counts for a lint run."""

    modules_checked: int
    """Number of modules in the resolved closure that were inspected."""
    errors: int
    """Number of findings with severity ``error``."""
    warnings: int
    """Number of findings with severity ``warning``."""


@dataclass(frozen=True)
class ParseDiagnostic:
    """Structured diagnostic metadata for a MIB that failed to parse."""

    line: int | None
    col: int | None
    token: str | None
    hint: str | None
    excerpt: str | None
    expected: tuple[str, ...] = ()


@dataclass(frozen=True)
class LintReport:
    """Result of a lint run.

    Attributes:
        findings: All findings that remain after any ``--fix`` pass,
            deterministically ordered (errors before warnings, then by
            module, check, symbol). Fixed findings are moved out of here into
            ``fixed``.
        summary: Aggregate counts derived from ``findings``.
        resolve_errors: Modules that failed to fetch or parse
            (``{requested name: error message}``). These modules could not
            be inspected and are not included in ``summary.modules_checked``;
            the CLI should surface them separately from findings.
        fixed: Per-finding outcomes of the ``--fix`` pass (only populated
            when ``run_lint(..., fix=True)``): one entry per fixable
            finding, marked ``fixed`` or ``left`` with a reason.
        diffs: ``{file path: unified diff}`` for modules the fixer would
            change. Only populated in dry-run mode (``run_lint(...,
            diff=True)``), which writes nothing.
    """

    findings: list[LintFinding]
    summary: LintSummary
    resolve_errors: dict[str, str]
    fixed: list[FixedFinding] = field(default_factory=list)
    diffs: dict[str, str] = field(default_factory=dict)
    parse_diagnostics: dict[str, ParseDiagnostic] = field(default_factory=dict)
    source_paths: dict[str, str] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Built-in reference vocabulary
# ---------------------------------------------------------------------------

# Base ASN.1 / SMI types that are valid SYNTAX / base_type terminals and need
# no import. A type reference not in this set must be imported or defined
# in-module.
_BASE_TYPES: frozenset[str] = frozenset(
    {
        # ASN.1 built-ins
        "INTEGER",
        "OCTET STRING",
        "OBJECT IDENTIFIER",
        "NULL",
        "SEQUENCE",
        "CHOICE",
        "BIT STRING",
        "BOOLEAN",
        # SMIv2 application types (RFC 2578)
        "Integer32",
        "Counter32",
        "Counter64",
        "Gauge32",
        "Unsigned32",
        "TimeTicks",
        "Opaque",
        "IpAddress",
        "BITS",
        # SMIv1 application types (RFC 1155)
        "Counter",
        "Gauge",
        "NetworkAddress",
    }
)

# Well-known OID roots are usable as OID parents without an import.
_WELL_KNOWN_NAMES: frozenset[str] = frozenset(WELL_KNOWN_OIDS)

# A purely numeric parent (e.g. a TRAP-TYPE ENTERPRISE written as a number)
# is an absolute value, not a symbol reference.
_NUMERIC_PARENT_RE = re.compile(r"^\d+(?:\.\d+)*$")

# Human labels for each reference role, used in finding messages.
_ROLE_LABELS: dict[str, str] = {
    "type": "as a SYNTAX/base type",
    "oid-parent": "as an OID parent",
    "index": "in an INDEX clause",
    "augments": "in an AUGMENTS clause",
    "member": "as a group/notification member",
    "enterprise": "in an ENTERPRISE clause",
    "macro": "as an assignment macro",
    "macro-body": "inside a MACRO definition body",
    "reference": "in a type or clause reference",
}

# Roles that are OID references, not symbol imports: referencing a symbol in
# these positions without importing it is legal SMI (the name resolves across
# the closure, not via an import), so an unresolved-by-import reference here
# is suspicious but not broken — a warning, not an error.
_MEMBER_OID_ROLES: frozenset[str] = frozenset(
    {"oid-parent", "index", "augments", "member", "enterprise"}
)

# Macros whose SMI definition mandates a STATUS clause (RFC 2578 / 2580).
# MODULE-IDENTITY (no STATUS), TRAP-TYPE (RFC 1215, no STATUS), and OBJECT
# IDENTIFIER value assignments are deliberately absent.
_STATUS_MACROS: frozenset[str] = frozenset(
    {
        "OBJECT-TYPE",
        "OBJECT-IDENTITY",
        "NOTIFICATION-TYPE",
        "OBJECT-GROUP",
        "NOTIFICATION-GROUP",
        "MODULE-COMPLIANCE",
        "AGENT-CAPABILITIES",
    }
)

# Macros whose SMI definition carries a DESCRIPTION clause. Adds TRAP-TYPE
# (RFC 1215 DESCRIPTION is optional but applicable); MODULE-IDENTITY is
# covered by the module-level check (MibModule.description), not here, so a
# module is never double-reported.
_DESCRIPTION_MACROS: frozenset[str] = frozenset(
    {
        "OBJECT-TYPE",
        "OBJECT-IDENTITY",
        "NOTIFICATION-TYPE",
        "OBJECT-GROUP",
        "NOTIFICATION-GROUP",
        "MODULE-COMPLIANCE",
        "AGENT-CAPABILITIES",
        "TRAP-TYPE",
    }
)


def _syntax_symbols(syntax: str | None) -> list[str]:
    """Extract the symbol reference(s) from a SYNTAX/base-type string.

    Base types are returned as-is (callers decide whether a base type counts
    as "needs importing"). ``SEQUENCE OF X`` yields the member type ``X``.
    """
    if not syntax:
        return []
    stripped = syntax.strip()
    if stripped.startswith("SEQUENCE OF "):
        member = stripped[len("SEQUENCE OF ") :].strip()
        return [member] if member else []
    return [stripped]


def _iter_references(
    module: MibModule,
    import_map: dict[str, str] | None = None,
) -> Iterator[tuple[str, str]]:
    """Yield every structural symbol reference in *module* as ``(symbol, role)``.

    Roles: ``type``, ``oid-parent``, ``index``, ``augments``, ``member``,
    ``enterprise``, ``macro``, ``macro-body``. Base-type references are
    included (a module that imports ``Integer32`` and uses ``SYNTAX
    Integer32`` has used it).

    Macro-definition body tokens (issue #37) are counted as uses restricted
    to symbols already in the module's import map: a symbol that appears only
    inside a MACRO body (e.g. ``ObjectName`` in SNMPv2-CONF's
    MODULE-COMPLIANCE body) has genuinely been used by the module, while an
    unrelated token inside the body must not count — otherwise it could mask
    a genuinely unused import. Restricting the yield also keeps the
    ``missing-import`` check blind to macro-body tokens (they are all
    imported by construction).
    """
    imported_symbols = set(import_map if import_map is not None else module.import_reverse_map())
    for symbol in module.macro_body_symbols:
        if symbol in imported_symbols:
            yield symbol, "macro-body"
    for symbol in module.referenced_symbols:
        if symbol in imported_symbols:
            yield symbol, "reference"
    for obj in (*module.objects.values(), *module.notifications.values()):
        for symbol in _syntax_symbols(obj.syntax):
            yield symbol, "type"
        if obj.oid_parent is not None:
            yield obj.oid_parent, "oid-parent"
        for name in obj.index or []:
            yield name, "index"
        if obj.augments is not None:
            yield obj.augments, "augments"
        for name in obj.members or []:
            yield name, "member"
        if obj.enterprise is not None:
            yield obj.enterprise, "enterprise"
        if obj.object_type:
            yield obj.object_type, "macro"
    for typ in module.types.values():
        for symbol in _syntax_symbols(typ.base_type):
            yield symbol, "type"


def _defined_in_module(symbol: str, module: MibModule) -> bool:
    """True if *symbol* names an object, type, or notification in *module*."""
    return symbol in module.objects or symbol in module.types or symbol in module.notifications


# ---------------------------------------------------------------------------
# Individual checks
# ---------------------------------------------------------------------------


def _check_missing_imports(
    module: MibModule,
    findings: list[LintFinding],
    import_map: dict[str, str] | None = None,
) -> None:
    """Check (a): symbol referenced but never imported and not defined in-module.

    Severity is role-dependent: a TYPE-position reference (SYNTAX / base
    type) is an ``error`` — the module's output is unusable without the type.
    A MEMBER/OID-position reference (notification OBJECTS member, INDEX,
    AUGMENTS, OID parent, TRAP-TYPE ENTERPRISE) is a ``warning`` — those are
    OID references, legal in SMI without an import.
    """
    resolved_map = import_map if import_map is not None else module.import_reverse_map()
    imported = set(resolved_map)
    missing_roles: dict[str, list[str]] = {}
    refs = (
        _iter_references(module, import_map=resolved_map)
        if import_map is not None
        else _iter_references(module)
    )
    for symbol, role in refs:
        if role in ("macro", "macro-body", "reference"):
            continue  # grammar-validated keyword or already-imported reference
        if _defined_in_module(symbol, module) or symbol in imported:
            continue
        if symbol in _BASE_TYPES or symbol in _WELL_KNOWN_NAMES:
            continue
        if _NUMERIC_PARENT_RE.fullmatch(symbol):
            continue  # absolute numeric value, not a name
        roles = missing_roles.setdefault(symbol, [])
        if role not in roles:
            roles.append(role)

    for symbol, roles in missing_roles.items():
        error_roles = [r for r in roles if r not in _MEMBER_OID_ROLES]
        primary_role = (
            "type" if "type" in error_roles else (error_roles[0] if error_roles else roles[0])
        )
        severity = Severity.ERROR if error_roles else Severity.WARNING
        findings.append(
            LintFinding(
                check=CheckId.MISSING_IMPORT,
                severity=severity,
                module=module.name,
                symbol=symbol,
                message=(
                    f"{symbol!r} is referenced {_ROLE_LABELS[primary_role]} but is neither "
                    f"imported nor defined in module {module.name!r}"
                ),
            )
        )


def _resolve_base_type(
    symbol: str,
    ctx: MibModule,
    modules_by_name: dict[str, MibModule],
    visited: set[tuple[str, str]],
    aliases: dict[str, str] | None = None,
    *,
    memo: dict[tuple[str, str], bool] | None = None,
    import_maps: dict[str, dict[str, str]] | None = None,
) -> bool:
    """True if *symbol* (referenced from module *ctx*) bottoms out in a base type.

    Walks TEXTUAL-CONVENTION / type-assignment chains through the closure.
    A symbol imported from a BASE_MIBS module is trusted as defined (those
    modules are never fetched into the closure). A cycle or a dead-end
    (provider module absent, provider lacking the symbol, or a non-type
    definition) yields False.
    """
    if symbol in _BASE_TYPES or symbol in _WELL_KNOWN_NAMES:
        return True
    key = (ctx.name, symbol)
    if memo is not None and key in memo:
        return memo[key]
    if key in visited:
        return False  # circular chain — no base type anywhere
    visited.add(key)
    try:
        defining = ctx.types.get(symbol)
        if defining is None:
            if import_maps is not None:
                rev = import_maps.get(ctx.name)
                if rev is None:
                    rev = ctx.import_reverse_map()
                    import_maps[ctx.name] = rev
            else:
                rev = ctx.import_reverse_map()
            provider = rev.get(symbol)
            if provider is None:
                return False  # neither imported nor defined — missing-import owns this
            if aliases:
                provider = aliases.get(provider, provider)
            if provider in BASE_MIBS:
                result = True  # trusted infrastructure module
                if memo is not None:
                    memo[key] = result
                return result
            source = modules_by_name.get(provider)
            if source is None:
                return False  # provider failed to resolve — no definition in the closure
            defining = source.types.get(symbol)
            if defining is None:
                return False  # imported from a provider that does not define it
            ctx = source

        base_symbols = _syntax_symbols(defining.base_type)
        if not base_symbols:
            result = False  # empty base_type — no base at all
        else:
            result = all(
                _resolve_base_type(
                    b,
                    ctx,
                    modules_by_name,
                    visited,
                    aliases,
                    memo=memo,
                    import_maps=import_maps,
                )
                for b in base_symbols
            )
        if memo is not None:
            memo[key] = result
        return result
    finally:
        visited.discard(key)


def _check_undefined_type_ref(
    module: MibModule,
    kind: str,
    referent: str,
    symbol: str,
    modules_by_name: dict[str, MibModule],
    findings: list[LintFinding],
    aliases: dict[str, str] | None = None,
    *,
    memo: dict[tuple[str, str], bool] | None = None,
    import_maps: dict[str, dict[str, str]] | None = None,
) -> None:
    """Report one SYNTAX/base-type reference if its closure walk dead-ends."""
    if symbol in _BASE_TYPES or symbol in _WELL_KNOWN_NAMES:
        return
    if import_maps is not None:
        rev = import_maps.get(module.name)
        if rev is None:
            rev = module.import_reverse_map()
            import_maps[module.name] = rev
    else:
        rev = module.import_reverse_map()
    # A reference that is neither imported nor defined in-module is
    # reported by missing-import, not here (see module docstring).
    if not (_defined_in_module(symbol, module) or symbol in rev):
        return
    if _resolve_base_type(
        symbol,
        module,
        modules_by_name,
        set(),
        aliases,
        memo=memo,
        import_maps=import_maps,
    ):
        return
    findings.append(
        LintFinding(
            check=CheckId.UNDEFINED_TYPE,
            severity=Severity.ERROR,
            module=module.name,
            symbol=symbol,
            message=(
                f"type reference {symbol!r} (used by {kind} {referent!r}) resolves to "
                f"no TEXTUAL-CONVENTION or base type anywhere in the module closure"
            ),
        )
    )


def _check_undefined_types(
    modules: list[MibModule],
    modules_by_name: dict[str, MibModule],
    findings: list[LintFinding],
    aliases: dict[str, str] | None = None,
    *,
    import_maps: dict[str, dict[str, str]] | None = None,
) -> None:
    """Check (b): a SYNTAX/import reference with no TC or base type in the closure."""
    effective_aliases: dict[str, str] = {}
    for mod in modules:
        effective_aliases.update(mod.aliases)
    if aliases:
        effective_aliases.update(aliases)
    if import_maps is None:
        import_maps = {}
    memo: dict[tuple[str, str], bool] = {}
    for module in modules:
        reported: set[str] = set()
        for obj in (*module.objects.values(), *module.notifications.values()):
            for symbol in _syntax_symbols(obj.syntax):
                if symbol not in reported:
                    reported.add(symbol)
                    _check_undefined_type_ref(
                        module,
                        "object",
                        obj.name,
                        symbol,
                        modules_by_name,
                        findings,
                        effective_aliases,
                        memo=memo,
                        import_maps=import_maps,
                    )
        for typ in module.types.values():
            for symbol in _syntax_symbols(typ.base_type):
                if symbol not in reported:
                    reported.add(symbol)
                    _check_undefined_type_ref(
                        module,
                        "type",
                        typ.name,
                        symbol,
                        modules_by_name,
                        findings,
                        effective_aliases,
                        memo=memo,
                        import_maps=import_maps,
                    )


def _check_unresolvable_oids(modules: list[MibModule], findings: list[LintFinding]) -> None:
    """Check (c): OID parent chain dead-ends (run after ``resolve_oids``)."""
    for module in modules:
        for obj in (*module.objects.values(), *module.notifications.values()):
            if obj.oid_parent is None:
                continue
            if _NUMERIC_PARENT_RE.fullmatch(obj.oid_parent):
                continue  # numeric enterprise (TRAP-TYPE) — absolute, not a name
            findings.append(
                LintFinding(
                    check=CheckId.UNRESOLVABLE_OID,
                    severity=Severity.ERROR,
                    module=module.name,
                    symbol=obj.name,
                    message=(
                        f"OID parent {obj.oid_parent!r} of {obj.name!r} does not resolve "
                        f"to a known OID (parent chain dead-ends)"
                    ),
                )
            )


def _check_unused_imports(
    module: MibModule,
    findings: list[LintFinding],
    import_map: dict[str, str] | None = None,
) -> None:
    """Check (d): IMPORTS declared but never referenced by the module.

    Two issue-#37 use-counting extensions:
    - ``TEXTUAL-CONVENTION`` (an imported macro) counts as used whenever the
      module defines at least one TEXTUAL-CONVENTION — the macro keyword in
      ``Foo ::= TEXTUAL-CONVENTION`` is the reference, but the model does not
      record it. A module with only *plain* type assignments (``Foo ::=
      INTEGER``) has not used the macro and is still flagged (issue #37).
    - Macro-definition body tokens harvested by the parser are yielded by
      ``_iter_references`` restricted to import-map symbols (the
      ``macro-body`` role).
    """
    used: set[str] = {symbol for symbol, _ in _iter_references(module, import_map=import_map)}
    if any(typ.is_textual_convention for typ in module.types.values()):
        used.add("TEXTUAL-CONVENTION")
    for source_module, symbols in module.imports.items():
        for symbol in symbols:
            if symbol in used:
                continue
            findings.append(
                LintFinding(
                    check=CheckId.UNUSED_IMPORT,
                    severity=Severity.WARNING,
                    module=module.name,
                    symbol=symbol,
                    message=(
                        f"imported symbol {symbol!r} from {source_module!r} is never "
                        f"referenced by module {module.name!r}"
                    ),
                )
            )


def _check_missing_status(module: MibModule, findings: list[LintFinding]) -> None:
    """Check (f): a STATUS-bearing construct has no STATUS clause."""
    for obj in (*module.objects.values(), *module.notifications.values()):
        if obj.object_type not in _STATUS_MACROS:
            continue
        if obj.status is not None:
            continue
        findings.append(
            LintFinding(
                check=CheckId.MISSING_STATUS,
                severity=Severity.WARNING,
                module=module.name,
                symbol=obj.name,
                message=(
                    f"{obj.object_type} {obj.name!r} has no STATUS clause "
                    f"(required by SMI for {obj.object_type})"
                ),
            )
        )
    for typ in module.types.values():
        if typ.status is not None or not typ.is_textual_convention:
            continue
        findings.append(
            LintFinding(
                check=CheckId.MISSING_STATUS,
                severity=Severity.WARNING,
                module=module.name,
                symbol=typ.name,
                message=(
                    f"TEXTUAL-CONVENTION {typ.name!r} has no STATUS clause "
                    f"(required by SMI for TEXTUAL-CONVENTION)"
                ),
            )
        )


def _check_missing_description(module: MibModule, findings: list[LintFinding]) -> None:
    """Check (g): a DESCRIPTION-bearing construct has no DESCRIPTION clause."""
    for obj in (*module.objects.values(), *module.notifications.values()):
        if obj.object_type not in _DESCRIPTION_MACROS:
            continue
        if obj.description is not None:
            continue
        findings.append(
            LintFinding(
                check=CheckId.MISSING_DESCRIPTION,
                severity=Severity.WARNING,
                module=module.name,
                symbol=obj.name,
                message=f"{obj.object_type} {obj.name!r} has no DESCRIPTION clause",
            )
        )
    for typ in module.types.values():
        if typ.description is not None or not typ.is_textual_convention:
            continue
        findings.append(
            LintFinding(
                check=CheckId.MISSING_DESCRIPTION,
                severity=Severity.WARNING,
                module=module.name,
                symbol=typ.name,
                message=f"TEXTUAL-CONVENTION {typ.name!r} has no DESCRIPTION clause",
            )
        )
    # Module-level check (issue #34): fires only on OBJECT-BEARING SMIv2
    # modules — those that declare actual object instances (an OBJECT-TYPE
    # assignment or a notification) — that have no MODULE-IDENTITY
    # DESCRIPTION. Bare OBJECT IDENTIFIER assignments do not count: a
    # root/infrastructure module (SNMPv2-SMI, an OID-registry module, or a
    # TC-only module like SNMPv2-TC / IPV6-TC) conventionally carries no
    # MODULE-IDENTITY at all, and is legal SMI, so it is never flagged.
    has_object_instances = any(obj.object_type == "OBJECT-TYPE" for obj in module.objects.values())
    if (
        module.language == "SMIv2"
        and module.description is None
        and (has_object_instances or module.notifications)
    ):
        findings.append(
            LintFinding(
                check=CheckId.MISSING_DESCRIPTION,
                severity=Severity.WARNING,
                module=module.name,
                symbol=None,
                message=(
                    f"module {module.name!r} has no module-level DESCRIPTION "
                    f"(no MODULE-IDENTITY with a DESCRIPTION clause)"
                ),
            )
        )


def _check_duplicate_oid_arcs(modules: list[MibModule], findings: list[LintFinding]) -> None:
    """Check (e): same absolute OID claimed by more than one object.

    Only objects whose parent chain fully resolved are considered; objects
    with a dead-end parent are already reported by ``unresolvable-oid``.
    The first holder (deterministic: module then name) is treated as the
    canonical claim; each later holder is reported as a duplicate.
    """
    by_path: dict[tuple[int, ...], list[tuple[str, str]]] = {}
    for module in modules:
        for obj in (*module.objects.values(), *module.notifications.values()):
            if obj.oid_parent is None and obj.oid_path:
                by_path.setdefault(tuple(obj.oid_path), []).append((module.name, obj.name))

    for path, holders in by_path.items():
        if len(holders) < 2:
            continue
        holders_sorted = sorted(holders)
        canonical_module, canonical_name = holders_sorted[0]
        parent = ".".join(str(n) for n in path[:-1])
        for holder_module, name in holders_sorted[1:]:
            findings.append(
                LintFinding(
                    check=CheckId.DUPLICATE_OID_ARC,
                    severity=Severity.WARNING,
                    module=holder_module,
                    symbol=name,
                    message=(
                        f"duplicate OID arc {path[-1]} under parent {parent!r}: "
                        f"{'.'.join(str(n) for n in path)} is also claimed by "
                        f"{canonical_name!r} in module {canonical_module!r}"
                    ),
                )
            )


def _run_reference_checks(
    modules: list[MibModule],
    modules_by_name: dict[str, MibModule],
    aliases: dict[str, str] | None = None,
) -> list[LintFinding]:
    """Run the reference-based checks (a), (b), (d) over the closure.

    MUST run before ``resolve_oids``: that pass mutates objects in place and
    clears ``oid_parent`` on every resolved object, which would otherwise
    erase OID-parent references before the missing-import and unused-import
    checks could see them.
    """
    findings: list[LintFinding] = []
    import_maps: dict[str, dict[str, str]] = {}
    for module in modules:
        rev = module.import_reverse_map()
        import_maps[module.name] = rev
        _check_missing_imports(module, findings, import_map=rev)
        _check_unused_imports(module, findings, import_map=rev)
    _check_undefined_types(
        modules, modules_by_name, findings, aliases, import_maps=import_maps
    )
    return findings


def _run_oid_checks(modules: list[MibModule]) -> list[LintFinding]:
    """Run the OID-state checks (c), (e) over the closure.

    MUST run after ``resolve_oids``: both need the resolved absolute paths
    (resolved parents are marked by ``oid_parent`` becoming None).
    """
    findings: list[LintFinding] = []
    _check_unresolvable_oids(modules, findings)
    _check_duplicate_oid_arcs(modules, findings)
    return findings


def _run_clause_checks(modules: list[MibModule]) -> list[LintFinding]:
    """Run the STATUS/DESCRIPTION clause-presence checks (f), (g).

    Reads model fields only (``status`` / ``description`` / module-level
    ``description``) and is independent of both the reference-based and the
    OID-state checks; it may run in any position relative to
    ``resolve_oids``.
    """
    findings: list[LintFinding] = []
    for module in modules:
        _check_missing_status(module, findings)
        _check_missing_description(module, findings)
    return findings


_MAX_IDENTIFIER_LENGTH = 64


def _iter_enum_constraints(
    constraints: dict[str, Any] | None,
) -> Iterator[tuple[str, list[tuple[str, int]]]]:
    """Yield ``(kind, [(label, value), ...])`` for enum/bits constraints."""
    if not constraints:
        return
    kind = constraints.get("kind")
    if kind in ("enum", "bits"):
        pairs: list[tuple[str, int]] = []
        for item in constraints.get("data") or []:
            if (
                isinstance(item, (list, tuple))
                and len(item) == 2
                and isinstance(item[0], str)
                and isinstance(item[1], int)
            ):
                pairs.append((item[0], item[1]))
        if pairs:
            yield kind, pairs
    elif kind == "union":
        for sub in constraints.get("data") or []:
            if isinstance(sub, dict):
                yield from _iter_enum_constraints(sub)


def _iter_module_enum_containers(
    module: MibModule,
) -> Iterator[tuple[str, str, str, list[tuple[str, int]]]]:
    """Yield ``(owner_kind, owner_name, enum_kind, pairs)`` across objects and types."""
    for obj in (*module.objects.values(), *module.notifications.values()):
        owner_kind = obj.object_type or "OBJECT-TYPE"
        for enum_kind, pairs in _iter_enum_constraints(obj.constraints):
            yield owner_kind, obj.name, enum_kind, pairs
    for typ in module.types.values():
        owner_kind = "TEXTUAL-CONVENTION" if typ.is_textual_convention else "type"
        for enum_kind, pairs in _iter_enum_constraints(typ.constraints):
            yield owner_kind, typ.name, enum_kind, pairs


def _check_duplicate_enum_labels(module: MibModule, findings: list[LintFinding]) -> None:
    """Flag duplicate labels within an INTEGER enum or BITS definition (SMIv1 & SMIv2)."""
    for owner_kind, owner_name, enum_kind, pairs in _iter_module_enum_containers(module):
        kind_label = "BITS" if enum_kind == "bits" else "INTEGER enum"
        seen: dict[str, int] = {}
        for label, val in pairs:
            if label in seen:
                findings.append(
                    LintFinding(
                        check=CheckId.DUPLICATE_ENUM_LABEL,
                        severity=Severity.ERROR,
                        module=module.name,
                        symbol=f"{owner_name}.{label}",
                        message=(
                            f"duplicate {kind_label} label {label!r} in {owner_kind} "
                            f"{owner_name!r} (values {seen[label]} and {val}); duplicate "
                            f"labels are invalid in SMIv1/SMIv2 and overwrite JSON enums"
                        ),
                    )
                )
            else:
                seen[label] = val


def _check_duplicate_enum_values(module: MibModule, findings: list[LintFinding]) -> None:
    """Flag duplicate numeric values within an INTEGER enum or BITS definition."""
    for owner_kind, owner_name, enum_kind, pairs in _iter_module_enum_containers(module):
        kind_label = "BITS" if enum_kind == "bits" else "INTEGER enum"
        seen_vals: dict[int, str] = {}
        for label, val in pairs:
            if val in seen_vals:
                findings.append(
                    LintFinding(
                        check=CheckId.DUPLICATE_ENUM_VALUE,
                        severity=Severity.WARNING,
                        module=module.name,
                        symbol=f"{owner_name}.{label}",
                        message=(
                            f"duplicate {kind_label} value {val} for label {label!r} in "
                            f"{owner_kind} {owner_name!r} (already assigned to "
                            f"{seen_vals[val]!r})"
                        ),
                    )
                )
            else:
                seen_vals[val] = label


def _check_invalid_named_number_labels(module: MibModule, findings: list[LintFinding]) -> None:
    """Flag SMIv2 named-number / BITS labels violating RFC 2578 §7.1.1 / §7.1.4."""
    if module.language == "SMIv1":
        return
    for owner_kind, owner_name, enum_kind, pairs in _iter_module_enum_containers(module):
        is_bits = enum_kind == "bits"
        kind_label = "BITS" if is_bits else "INTEGER enum"
        rfc = "RFC 2578 §7.1.4" if is_bits else "RFC 2578 §7.1.1"
        for label, _val in pairs:
            starts_upper = bool(label) and label[0].isupper()
            has_hyphen = "-" in label
            if not starts_upper and not has_hyphen:
                continue
            if starts_upper and has_hyphen:
                detail = (
                    f"starts with an uppercase letter and contains a hyphen (forbidden by {rfc})"
                )
            elif starts_upper:
                detail = (
                    f"starts with an uppercase letter ({rfc} requires a lowercase initial letter)"
                )
            elif is_bits:
                detail = f"contains a hyphen (forbidden by {rfc})"
            else:
                detail = (
                    f"contains a hyphen (forbidden by {rfc} except in modules "
                    f"converted from SMIv1; suppress with --ignore "
                    f"invalid-named-number-label if converted)"
                )
            findings.append(
                LintFinding(
                    check=CheckId.INVALID_NAMED_NUMBER_LABEL,
                    severity=Severity.WARNING,
                    module=module.name,
                    symbol=f"{owner_name}.{label}",
                    message=f"{kind_label} label {label!r} in {owner_kind} {owner_name!r} {detail}",
                )
            )


def _check_identifier_length(module: MibModule, findings: list[LintFinding]) -> None:
    """Flag object descriptors, type names, and enum/BITS labels exceeding 64 chars."""
    for obj in (*module.objects.values(), *module.notifications.values()):
        if len(obj.name) > _MAX_IDENTIFIER_LENGTH:
            findings.append(
                LintFinding(
                    check=CheckId.IDENTIFIER_LENGTH,
                    severity=Severity.WARNING,
                    module=module.name,
                    symbol=obj.name,
                    message=(
                        f"object descriptor {obj.name!r} is {len(obj.name)} characters long "
                        f"(exceeds {_MAX_IDENTIFIER_LENGTH}-character limit in RFC 2578 §3.1)"
                    ),
                )
            )
    for typ in module.types.values():
        if len(typ.name) > _MAX_IDENTIFIER_LENGTH:
            findings.append(
                LintFinding(
                    check=CheckId.IDENTIFIER_LENGTH,
                    severity=Severity.WARNING,
                    module=module.name,
                    symbol=typ.name,
                    message=(
                        f"type name {typ.name!r} is {len(typ.name)} characters long "
                        f"(exceeds {_MAX_IDENTIFIER_LENGTH}-character limit in RFC 2578 §3.1)"
                    ),
                )
            )
    for owner_kind, owner_name, enum_kind, pairs in _iter_module_enum_containers(module):
        kind_label = "BITS" if enum_kind == "bits" else "INTEGER enum"
        rfc = "RFC 2578 §7.1.4" if enum_kind == "bits" else "RFC 2578 §7.1.1"
        for label, _val in pairs:
            if len(label) > _MAX_IDENTIFIER_LENGTH:
                findings.append(
                    LintFinding(
                        check=CheckId.IDENTIFIER_LENGTH,
                        severity=Severity.WARNING,
                        module=module.name,
                        symbol=f"{owner_name}.{label}",
                        message=(
                            f"{kind_label} label {label!r} in {owner_kind} {owner_name!r} "
                            f"is {len(label)} characters long (exceeds "
                            f"{_MAX_IDENTIFIER_LENGTH}-character limit in {rfc})"
                        ),
                    )
                )


def _check_invalid_index_references(
    module: MibModule,
    modules_by_name: dict[str, MibModule],
    findings: list[LintFinding],
    aliases: dict[str, str] | None = None,
) -> None:
    """Flag INDEX entries referencing an undefined or non-column object."""
    import_map = module.import_reverse_map()
    effective_aliases: dict[str, str] = dict(module.aliases)
    if aliases:
        effective_aliases.update(aliases)

    for obj in module.objects.values():
        if not obj.index:
            continue
        for idx_name in obj.index:
            if idx_name in _BASE_TYPES:
                continue
            local_target = module.objects.get(idx_name) or module.notifications.get(idx_name)
            if local_target is not None:
                if local_target.object_type and local_target.object_type != "OBJECT-TYPE":
                    findings.append(
                        LintFinding(
                            check=CheckId.INVALID_INDEX_REFERENCE,
                            severity=Severity.ERROR,
                            module=module.name,
                            symbol=idx_name,
                            message=(
                                f"OBJECT-TYPE {obj.name!r} INDEX references {idx_name!r}, "
                                f"which is a {local_target.object_type} rather than a "
                                f"columnar OBJECT-TYPE"
                            ),
                        )
                    )
                continue
            if idx_name in import_map:
                provider = import_map[idx_name]
                provider = effective_aliases.get(provider, provider)
                if provider in BASE_MIBS:
                    continue
                source_mod = modules_by_name.get(provider)
                if source_mod is None:
                    continue
                remote_target = source_mod.objects.get(idx_name) or source_mod.notifications.get(
                    idx_name
                )
                if remote_target is None and idx_name not in source_mod.types:
                    findings.append(
                        LintFinding(
                            check=CheckId.INVALID_INDEX_REFERENCE,
                            severity=Severity.ERROR,
                            module=module.name,
                            symbol=idx_name,
                            message=(
                                f"OBJECT-TYPE {obj.name!r} INDEX references {idx_name!r} "
                                f"(imported from {provider!r}), which is not defined in "
                                f"{provider!r}"
                            ),
                        )
                    )
                elif (
                    remote_target is not None
                    and remote_target.object_type
                    and remote_target.object_type != "OBJECT-TYPE"
                ):
                    findings.append(
                        LintFinding(
                            check=CheckId.INVALID_INDEX_REFERENCE,
                            severity=Severity.ERROR,
                            module=module.name,
                            symbol=idx_name,
                            message=(
                                f"OBJECT-TYPE {obj.name!r} INDEX references {idx_name!r} "
                                f"(from {provider!r}), which is a {remote_target.object_type} "
                                f"rather than a columnar OBJECT-TYPE"
                            ),
                        )
                    )
                continue
            findings.append(
                LintFinding(
                    check=CheckId.INVALID_INDEX_REFERENCE,
                    severity=Severity.ERROR,
                    module=module.name,
                    symbol=idx_name,
                    message=(
                        f"OBJECT-TYPE {obj.name!r} INDEX references undefined object "
                        f"{idx_name!r} (neither defined in {module.name!r} nor imported)"
                    ),
                )
            )


def _run_conformance_checks(
    modules: list[MibModule],
    modules_by_name: dict[str, MibModule],
    active_checks: frozenset[CheckId],
    aliases: dict[str, str] | None = None,
) -> list[LintFinding]:
    """Run SMIv2 conformance checks gated by *active_checks*."""
    findings: list[LintFinding] = []
    for module in modules:
        if CheckId.DUPLICATE_ENUM_LABEL in active_checks:
            _check_duplicate_enum_labels(module, findings)
        if CheckId.DUPLICATE_ENUM_VALUE in active_checks:
            _check_duplicate_enum_values(module, findings)
        if CheckId.INVALID_NAMED_NUMBER_LABEL in active_checks:
            _check_invalid_named_number_labels(module, findings)
        if CheckId.IDENTIFIER_LENGTH in active_checks:
            _check_identifier_length(module, findings)
        if CheckId.INVALID_INDEX_REFERENCE in active_checks:
            _check_invalid_index_references(module, modules_by_name, findings, aliases)
    return findings


# ---------------------------------------------------------------------------
# On-demand lint-path source location resolver (zero compile-path overhead)
# ---------------------------------------------------------------------------

_LOC_TOKEN_RE = re.compile(
    r'--[^-\n]*(?:-(?!-)[^-\n]*)*(?:--)?|"(?:[^"]|"")*"|::=|[A-Za-z](?:[A-Za-z0-9]|-(?!-))*|[{}(),;]'
)

_DECL_FOLLOWERS: frozenset[str] = frozenset(
    {
        "OBJECT-TYPE",
        "OBJECT-IDENTITY",
        "NOTIFICATION-TYPE",
        "OBJECT-GROUP",
        "NOTIFICATION-GROUP",
        "MODULE-COMPLIANCE",
        "AGENT-CAPABILITIES",
        "MODULE-IDENTITY",
        "TRAP-TYPE",
        "OBJECT",
        "::=",
    }
)

_INDEX_OWNER_RE = re.compile(r"OBJECT-TYPE '([^']+)' INDEX")


def _scan_source_tokens(text: str) -> list[tuple[str, int, int]]:
    """Return ``(token, line, col)`` (1-based) skipping comments and quoted strings."""
    nl_offsets = [i for i, ch in enumerate(text) if ch == "\n"]
    tokens: list[tuple[str, int, int]] = []
    for match in _LOC_TOKEN_RE.finditer(text):
        value = match.group(0)
        if value.startswith("--") or value.startswith('"'):
            continue
        start = match.start()
        line_idx = bisect.bisect_right(nl_offsets, start)
        line = line_idx + 1
        line_start = nl_offsets[line_idx - 1] + 1 if line_idx > 0 else 0
        col = start - line_start + 1
        tokens.append((value, line, col))
    return tokens


def _imports_token_range(tokens: list[tuple[str, int, int]]) -> tuple[int, int]:
    """Return ``(start_idx, end_idx)`` of the IMPORTS clause in *tokens*, or ``(0, 0)``."""
    begin_idx = next((i for i, (val, _, _) in enumerate(tokens) if val == "BEGIN"), None)
    if begin_idx is None:
        return 0, 0
    idx = begin_idx + 1
    if idx < len(tokens) and tokens[idx][0] == "EXPORTS":
        while idx < len(tokens) and tokens[idx][0] != ";":
            idx += 1
        idx += 1
    if idx >= len(tokens) or tokens[idx][0] != "IMPORTS":
        return 0, idx
    start = idx
    idx += 1
    while idx < len(tokens) and tokens[idx][0] != ";":
        idx += 1
    return start, min(idx + 1, len(tokens))


@dataclass(slots=True)
class _ModuleTokenIndex:
    """Precomputed token index for O(1) declaration and symbol lookups."""

    decl_indices: dict[str, list[int]]
    decl_positions: list[int]
    import_symbol_loc: dict[str, tuple[int, int]]
    first_body_loc: dict[str, tuple[int, int]]
    definitions_loc: tuple[int, int] | None


def _build_token_index(
    tokens: list[tuple[str, int, int]],
    imports_range: tuple[int, int],
) -> _ModuleTokenIndex:
    imp_start, imp_end = imports_range
    decl_indices: dict[str, list[int]] = {}
    decl_positions: list[int] = []
    import_symbol_loc: dict[str, tuple[int, int]] = {}
    first_body_loc: dict[str, tuple[int, int]] = {}
    definitions_loc: tuple[int, int] | None = None

    for i in range(imp_start, imp_end):
        val, line, col = tokens[i]
        import_symbol_loc.setdefault(val, (line, col))

    limit = len(tokens) - 1
    for i, (val, line, col) in enumerate(tokens):
        if definitions_loc is None and val == "DEFINITIONS":
            definitions_loc = (line, col)
        if i >= imp_end:
            first_body_loc.setdefault(val, (line, col))
            if i < limit and tokens[i + 1][0] in _DECL_FOLLOWERS:
                decl_indices.setdefault(val, []).append(i)
                decl_positions.append(i)

    return _ModuleTokenIndex(
        decl_indices=decl_indices,
        decl_positions=decl_positions,
        import_symbol_loc=import_symbol_loc,
        first_body_loc=first_body_loc,
        definitions_loc=definitions_loc,
    )


def _next_decl_after(
    decl_positions: list[int],
    owner_idx: int,
    fallback_end: int,
) -> int:
    pos = bisect.bisect_right(decl_positions, owner_idx)
    if pos < len(decl_positions):
        return decl_positions[pos]
    return fallback_end


def _find_decl_index(
    tokens: list[tuple[str, int, int]],
    name: str,
    start: int = 0,
    index: _ModuleTokenIndex | None = None,
) -> int | None:
    """Find the token index where *name* is declared as an object or type."""
    if index is not None:
        positions = index.decl_indices.get(name)
        if not positions:
            return None
        pos = bisect.bisect_left(positions, start)
        return positions[pos] if pos < len(positions) else None
    limit = len(tokens) - 1
    for i in range(start, limit):
        if tokens[i][0] == name and tokens[i + 1][0] in _DECL_FOLLOWERS:
            return i
    return None


def _find_finding_location(
    tokens: list[tuple[str, int, int]],
    imports_range: tuple[int, int],
    finding: LintFinding,
    occurrence_index: int = 0,
    index: _ModuleTokenIndex | None = None,
) -> tuple[int | None, int | None]:
    """Locate ``(line, column)`` for *finding* in *tokens*."""
    if not tokens:
        return None, None
    imp_start, imp_end = imports_range
    sym = finding.symbol

    if finding.check is CheckId.UNUSED_IMPORT and sym:
        if index is not None:
            return index.import_symbol_loc.get(sym, (None, None))
        for i in range(imp_start, imp_end):
            if tokens[i][0] == sym:
                return tokens[i][1], tokens[i][2]
        return None, None

    if (
        sym
        and "." in sym
        and finding.check
        in {
            CheckId.DUPLICATE_ENUM_LABEL,
            CheckId.DUPLICATE_ENUM_VALUE,
            CheckId.INVALID_NAMED_NUMBER_LABEL,
            CheckId.IDENTIFIER_LENGTH,
        }
    ):
        owner, label = sym.split(".", 1)
        owner_idx = _find_decl_index(tokens, owner, imp_end, index=index)
        scan_start = owner_idx if owner_idx is not None else imp_end
        if owner_idx is not None:
            if index is not None:
                scan_end = _next_decl_after(index.decl_positions, owner_idx, len(tokens))
            else:
                scan_end = len(tokens)
                for k in range(owner_idx + 1, len(tokens) - 1):
                    if tokens[k + 1][0] in _DECL_FOLLOWERS:
                        scan_end = k
                        break
        else:
            scan_end = len(tokens)
        matches: list[tuple[int, int]] = []
        for i in range(scan_start, min(scan_end, len(tokens) - 1)):
            if tokens[i][0] == label and tokens[i + 1][0] == "(":
                matches.append((tokens[i][1], tokens[i][2]))
        if not matches:
            return (
                (tokens[owner_idx][1], tokens[owner_idx][2])
                if owner_idx is not None
                else (None, None)
            )
        target_idx = (
            (1 + occurrence_index)
            if finding.check is CheckId.DUPLICATE_ENUM_LABEL
            else occurrence_index
        )
        if target_idx < len(matches):
            return matches[target_idx]
        return matches[-1]

    if finding.check is CheckId.INVALID_INDEX_REFERENCE and sym:
        scan_start = imp_end
        scan_end = len(tokens)
        owner_match = _INDEX_OWNER_RE.search(finding.message)
        idx_owner_idx: int | None = None
        if owner_match:
            idx_owner_idx = _find_decl_index(tokens, owner_match.group(1), imp_end, index=index)
            if idx_owner_idx is not None:
                scan_start = idx_owner_idx
                if index is not None:
                    scan_end = _next_decl_after(index.decl_positions, idx_owner_idx, len(tokens))
                else:
                    for k in range(idx_owner_idx + 1, len(tokens) - 1):
                        if tokens[k + 1][0] in _DECL_FOLLOWERS:
                            scan_end = k
                            break
        i = scan_start
        while i < scan_end:
            if tokens[i][0] == "INDEX":
                j = i + 1
                while j < scan_end and tokens[j][0] != "{":
                    j += 1
                j += 1
                while j < scan_end and tokens[j][0] != "}":
                    if tokens[j][0] == sym:
                        return tokens[j][1], tokens[j][2]
                    j += 1
            i += 1
        return (
            (tokens[idx_owner_idx][1], tokens[idx_owner_idx][2])
            if idx_owner_idx is not None
            else (None, None)
        )

    if finding.check in {
        CheckId.UNRESOLVABLE_OID,
        CheckId.DUPLICATE_OID_ARC,
        CheckId.MISSING_STATUS,
        CheckId.MISSING_DESCRIPTION,
        CheckId.IDENTIFIER_LENGTH,
    }:
        if sym is None:
            if index is not None and index.definitions_loc is not None:
                return index.definitions_loc
            for val, line, col in tokens:
                if val == "DEFINITIONS":
                    return line, col
            return tokens[0][1], tokens[0][2]
        decl_idx = _find_decl_index(tokens, sym, imp_end, index=index)
        if decl_idx is not None:
            return tokens[decl_idx][1], tokens[decl_idx][2]
        if index is not None:
            return index.first_body_loc.get(sym, (None, None))
        for i in range(imp_end, len(tokens)):
            if tokens[i][0] == sym:
                return tokens[i][1], tokens[i][2]
        return None, None

    if finding.check in {CheckId.MISSING_IMPORT, CheckId.UNDEFINED_TYPE} and sym:
        if index is not None:
            return index.first_body_loc.get(sym, (None, None))
        for i in range(imp_end, len(tokens)):
            if tokens[i][0] == sym:
                return tokens[i][1], tokens[i][2]
        return None, None

    return None, None


def _attach_locations(
    findings: list[LintFinding],
    sources: Mapping[str, str],
) -> list[LintFinding]:
    """Populate ``line`` and ``column`` on findings whose module source is available."""
    if not findings or not sources:
        return findings
    scanned: dict[
        str, tuple[list[tuple[str, int, int]], tuple[int, int], _ModuleTokenIndex]
    ] = {}
    counts: dict[tuple[str, CheckId, str | None], int] = {}
    located: list[LintFinding] = []
    for finding in findings:
        if finding.line is not None:
            located.append(finding)
            continue
        source = sources.get(finding.module)
        if source is None:
            located.append(finding)
            continue
        cached = scanned.get(finding.module)
        if cached is None:
            tokens = _scan_source_tokens(source)
            imp_range = _imports_token_range(tokens)
            cached = (tokens, imp_range, _build_token_index(tokens, imp_range))
            scanned[finding.module] = cached
        key = (finding.module, finding.check, finding.symbol)
        occ = counts.get(key, 0)
        counts[key] = occ + 1
        line, col = _find_finding_location(
            cached[0], cached[1], finding, occ, index=cached[2]
        )
        if line is not None:
            located.append(replace(finding, line=line, column=col))
        else:
            located.append(finding)
    return located


def lint_modules(
    modules: list[MibModule],
    *,
    aliases: dict[str, str] | None = None,
    profile: LintProfile = "core",
    select: set[CheckId] | None = None,
    ignore: set[CheckId] | None = None,
    sources: Mapping[str, str] | None = None,
) -> list[LintFinding]:
    """Run the active lint checks over already-parsed *modules*.

    Calls ``resolve_oids(modules)`` in place (matching ``run_lint``). When
    *sources* (``{module_name: raw_source_text}``) is provided, populates
    ``line`` and ``column`` on findings on demand.
    """
    active = resolve_active_checks(profile=profile, select=select, ignore=ignore)
    modules_by_name = {module.name: module for module in modules}

    findings: list[LintFinding] = []
    if active & {CheckId.MISSING_IMPORT, CheckId.UNUSED_IMPORT, CheckId.UNDEFINED_TYPE}:
        ref_findings = _run_reference_checks(modules, modules_by_name, aliases=aliases)
        findings.extend(f for f in ref_findings if f.check in active)
    if active & {CheckId.MISSING_STATUS, CheckId.MISSING_DESCRIPTION}:
        clause_findings = _run_clause_checks(modules)
        findings.extend(f for f in clause_findings if f.check in active)
    findings.extend(_run_conformance_checks(modules, modules_by_name, active, aliases=aliases))

    resolve_oids(modules)
    if active & {CheckId.UNRESOLVABLE_OID, CheckId.DUPLICATE_OID_ARC}:
        oid_findings = _run_oid_checks(modules)
        findings.extend(f for f in oid_findings if f.check in active)

    if sources:
        findings = _attach_locations(findings, sources)
    return _order_findings(findings)


def _order_findings(findings: list[LintFinding]) -> list[LintFinding]:
    """Order findings deterministically: errors first, then module/check/symbol/line."""
    findings.sort(
        key=lambda f: (
            0 if f.severity is Severity.ERROR else 1,
            f.module,
            f.check.value,
            f.symbol or "",
            f.line or 0,
            f.column or 0,
            f.message,
        )
    )
    return findings


# ---------------------------------------------------------------------------
# --fix remediation (v0.5.2, plan item 1)
# ---------------------------------------------------------------------------
#
# Only two check kinds are ever allowed to modify a file (plan safety rules):
#   - missing-import in the TYPE role  → add the missing FROM import.
#   - unused-import                    → remove the symbol from the IMPORTS
#                                        clause (dropping the clause entirely
#                                        when it empties).
# Everything else is report-only. Fixes edit ONLY the IMPORTS block of the
# raw source text (span edits on the affected clause lines), are re-parsed
# after editing (rollback on failure), and apply only to local --mib-dir
# files — HTTP/ZIP-sourced modules are report-only.
#
# Token regex for locating and parsing the IMPORTS clause. Comments (``--``
# ...) and quoted strings are consumed as single tokens so the words
# BEGIN/IMPORTS and ``;``/``,`` inside them can never be misread as syntax.
_FIX_TOKEN_RE = re.compile(
    r'--[^-\r\n]*(?:-(?!-)[^-\r\n]*)*(?:--)?|"(?:[^"]|"")*"|[A-Za-z](?:[A-Za-z0-9]|-(?!-))*|[,;]'
)


def _tokenize(text: str) -> list[tuple[str, int, int]]:
    """Yield ``(value, start, end)`` tokens, skipping whitespace/comments/strings."""
    tokens: list[tuple[str, int, int]] = []
    pos = 0
    length = len(text)
    while pos < length:
        match = _FIX_TOKEN_RE.match(text, pos)
        if match is None:
            pos += 1
            continue
        value = match.group(0)
        if value.startswith("--") or value.startswith('"'):
            pos = match.end()
            continue
        tokens.append((value, match.start(), match.end()))
        pos = match.end()
    return tokens


@dataclass
class _ImportClause:
    """One ``symbols FROM module`` clause inside the IMPORTS block."""

    module: str
    symbols: list[tuple[str, int, int]]  # (name, start offset, end offset)
    start: int  # offset of the first symbol
    end: int  # offset just past the last symbol / module reference


@dataclass
class _ImportsBlock:
    """Structural view of the module's IMPORTS clause in the raw source."""

    keyword_start: int
    semicolon: int | None
    clauses: list[_ImportClause]
    end: int  # offset just past the last clause (block content end)


def _parse_imports_block(text: str) -> _ImportsBlock | None:
    """Locate and structurally parse the module IMPORTS clause, if present."""
    tokens = _tokenize(text)
    begin_idx = next((i for i, (value, _, _) in enumerate(tokens) if value == "BEGIN"), None)
    if begin_idx is None or begin_idx + 1 >= len(tokens):
        return None
    index = begin_idx + 1
    if tokens[index][0] == "EXPORTS":
        # SMIv1 allows an ``EXPORTS ... ;`` section before the IMPORTS
        # clause (smiv1.lark module_definition); skip it so IMPORTS is
        # located wherever it sits after BEGIN.
        while index < len(tokens) and tokens[index][0] != ";":
            index += 1
        index += 1
    if index >= len(tokens) or tokens[index][0] != "IMPORTS":
        return None
    keyword_start = tokens[index][1]

    clauses: list[_ImportClause] = []
    current: _ImportClause | None = None
    semicolon: int | None = None
    last_was_comma = False
    index += 1
    while index < len(tokens):
        value, start, end = tokens[index]
        if value == ";":
            semicolon = start
            break
        if value == "FROM":
            if current is not None and index + 1 < len(tokens):
                current.module = tokens[index + 1][0]
                current.end = tokens[index + 1][2]
                clauses.append(current)
                current = None
            index += 2
            last_was_comma = False
            continue
        if value == ",":
            last_was_comma = True
            index += 1
            continue
        if current is None:
            current = _ImportClause(module="", symbols=[(value, start, end)], start=start, end=end)
        elif last_was_comma:
            current.symbols.append((value, start, end))
        else:
            # Multi-word symbol (e.g. "OCTET STRING", "OBJECT IDENTIFIER").
            name, symbol_start, _ = current.symbols[-1]
            current.symbols[-1] = (name + " " + value, symbol_start, end)
        last_was_comma = False
        index += 1

    block_end = clauses[-1].end if clauses else keyword_start
    return _ImportsBlock(
        keyword_start=keyword_start, semicolon=semicolon, clauses=clauses, end=block_end
    )


def _clause_line_span(text: str, clause: _ImportClause) -> tuple[int, int]:
    """Character span of the clause's line(s), including the trailing newline."""
    start = text.rfind("\n", 0, clause.start) + 1
    end = text.find("\n", clause.end)
    if end == -1:
        end = len(text)
    else:
        end += 1
    return start, end


def _clause_is_sole_on_line(text: str, block: _ImportsBlock, clause: _ImportClause) -> bool:
    """True if *clause* is the only token-run on its physical line.

    The grammar permits several import clauses (and even the ``IMPORTS``
    keyword or the terminating ``;``) to share one line, so deleting a
    clause's whole line is only safe when no sibling clause's tokens, the
    keyword, or the ``;`` overlap that line. Otherwise the drop must be a
    span edit over the clause's own tokens only.
    """
    line_start, line_end = _clause_line_span(text, clause)
    if line_start <= block.keyword_start < line_end:
        return False
    if block.semicolon is not None and line_start <= block.semicolon < line_end:
        return False
    for other in block.clauses:
        if other is clause:
            continue
        if other.start < line_end and other.end > line_start:
            return False
    return True


def _block_span(text: str, block: _ImportsBlock) -> tuple[int, int]:
    """Character span of the whole IMPORTS clause (keyword line through ``;``).

    Clamps to ``block.keyword_start`` when code (e.g. ``BEGIN``) precedes
    ``IMPORTS`` on the same line, and clamps to just past ``;`` (or
    ``block.end``) when a subsequent assignment or ``END`` shares the
    terminating line.
    """
    line_start = text.rfind("\n", 0, block.keyword_start) + 1
    start = block.keyword_start if text[line_start : block.keyword_start].strip() else line_start

    marker = block.semicolon if block.semicolon is not None else block.end
    after_marker = marker + 1 if block.semicolon is not None else marker
    nl = text.find("\n", after_marker)
    line_end_no_nl = len(text) if nl == -1 else nl
    trailing = text[after_marker:line_end_no_nl].strip()
    if trailing and not trailing.startswith("--"):
        end = after_marker
    else:
        end = len(text) if nl == -1 else nl + 1
    return start, end


def _block_indent(text: str, block: _ImportsBlock) -> str:
    """Leading whitespace of the first clause line (defaults to four spaces)."""
    if not block.clauses:
        return "    "
    line_start = text.rfind("\n", 0, block.clauses[0].start) + 1
    return text[line_start : block.clauses[0].start] or "    "


def _block_line_ending(text: str, block: _ImportsBlock) -> str:
    """Dominant line ending inside the IMPORTS block (``\\r\\n`` or ``\\n``)."""
    for clause in block.clauses:
        newline = text.find("\n", clause.end)
        if newline > 0 and text[newline - 1] == "\r":
            return "\r\n"
    return "\n"


def _apply_edits(text: str, edits: list[tuple[int, int, str]]) -> str:
    """Apply non-overlapping ``(start, end, replacement)`` edits back-to-front.

    Raises:
        ValueError: if any two edits overlap — an overlapping edit set would
            corrupt the text because offsets shift after the first splice.
    """
    ordered = sorted(edits, key=lambda edit: edit[0])
    for i in range(len(ordered) - 1):
        start, end, _ = ordered[i]
        next_start, next_end, _ = ordered[i + 1]
        if next_start < end:
            raise ValueError(
                f"overlapping fix edits: [{start}, {end}) and [{next_start}, {next_end})"
            )
    for start, end, replacement in reversed(ordered):
        text = text[:start] + replacement + text[end:]
    return text


def _is_fixable(finding: LintFinding, module: MibModule) -> bool:
    """True for the two fixable check kinds (plan safety rule 1).

    ``unused-import`` findings are always fixable. ``missing-import``
    findings are fixable only in the TYPE role (SYNTAX / base type): a
    MEMBER/OID-role reference is a legal unimported OID reference, not a
    defect, so those findings are report-only.
    """
    if finding.check is CheckId.UNUSED_IMPORT:
        return True
    if finding.check is CheckId.MISSING_IMPORT:
        return any(
            symbol == finding.symbol and role == "type" for symbol, role in _iter_references(module)
        )
    return False


def _resolve_import_provider(
    symbol: str, module: MibModule, modules_by_name: dict[str, MibModule]
) -> str | None:
    """The single closure module defining *symbol* as a type, or None.

    Only modules other than *module* count; a TYPE-position reference must
    resolve to exactly one provider module in the loaded closure for the
    missing-import fix to apply (plan item 1). Ambiguous (two or more
    providers) and unresolvable (none) symbols are reported, not fixed.
    """
    providers = [
        candidate.name
        for candidate in modules_by_name.values()
        if candidate.name != module.name and symbol in candidate.types
    ]
    return providers[0] if len(providers) == 1 else None


@dataclass
class _FixPlan:
    """Per-module fix plan derived from the fixable findings."""

    removed: dict[str, list[str]]  # provider module -> symbols to drop
    added: dict[str, list[str]]  # provider module -> symbols to add
    results: dict[LintFinding, str]  # finding -> human description
    failed: list[LintFinding]  # fixable findings that cannot be fixed


def _build_fix_plan(
    module: MibModule,
    findings: list[LintFinding],
    modules_by_name: dict[str, MibModule],
) -> _FixPlan:
    """Translate a module's fixable findings into concrete import edits."""
    removed: dict[str, list[str]] = {}
    added: dict[str, list[str]] = {}
    results: dict[LintFinding, str] = {}
    failed: list[LintFinding] = []
    for finding in findings:
        if finding.symbol is None:
            # A fixable finding without a symbol cannot be turned into an
            # import edit — defensive, never reached by the current checks.
            failed.append(finding)
            results[finding] = "finding has no symbol; cannot apply an import edit"
            continue
        if finding.check is CheckId.UNUSED_IMPORT:
            provider = module.import_reverse_map().get(finding.symbol)
            if provider is None:
                failed.append(finding)
                results[finding] = (
                    f"imported symbol {finding.symbol!r} has no recorded provider module"
                )
                continue
            removed.setdefault(provider, []).append(finding.symbol)
            results[finding] = f"removed unused import {finding.symbol!r} from IMPORTS"
        elif finding.check is CheckId.MISSING_IMPORT:
            provider = _resolve_import_provider(finding.symbol, module, modules_by_name)
            if provider is None:
                failed.append(finding)
                results[finding] = (
                    f"symbol {finding.symbol!r} does not resolve to exactly one "
                    f"provider module in the loaded closure"
                )
                continue
            added.setdefault(provider, []).append(finding.symbol)
            results[finding] = f"added import {finding.symbol!r} FROM {provider!r} to IMPORTS"
    return _FixPlan(removed=removed, added=added, results=results, failed=failed)


def _fix_imports_text(text: str, plan: _FixPlan) -> str:
    """Apply a module's fix plan to its raw source text."""
    block = _parse_imports_block(text)
    if block is None:
        if not plan.added:
            return text
        return _insert_new_imports_block(text, plan.added)
    return _edit_imports_block(text, block, plan)


def _clause_trailing_comment(text: str, block: _ImportsBlock, clause: _ImportClause) -> str:
    """The clause's trailing comment as a standalone comment line, or ``""``.

    When a sole-line clause carries a trailing comment (``Integer32 FROM
    OTHER-REF  -- note``), deleting the whole line would take the comment
    with it — the comment documents the removed import, so it is retained as
    a standalone comment line using the block's indentation and line ending
    (issue #36). Returns ``""`` when there is no trailing comment, so the
    plain whole-line removal is unchanged.
    """
    line_start, line_end = _clause_line_span(text, clause)
    if line_start >= line_end:
        return ""
    line = text[line_start:line_end]
    comment_col = line.find("--", clause.end - line_start)
    if comment_col == -1:
        return ""
    comment = line[comment_col:].rstrip("\r\n")
    return _block_indent(text, block) + comment + _block_line_ending(text, block)


def _find_comma_between(text: str, start: int, end: int) -> int:
    """Return offset of the first ``,`` between *start* and *end* outside ``--`` comments."""
    pos = start
    while pos < end:
        ch = text[pos]
        if ch == "-" and pos + 1 < end and text[pos + 1] == "-":
            nl = text.find("\n", pos, end)
            pos = end if nl == -1 else nl + 1
            continue
        if ch == ",":
            return pos
        pos += 1
    return -1


def _clause_symbol_edits(
    text: str,
    clause: _ImportClause,
    to_remove: set[str],
    to_add: Sequence[str],
) -> list[tuple[int, int, str]]:
    """Build non-overlapping per-symbol span edits for a surviving clause.

    Editing individual symbol spans instead of replacing
    ``(symbols[0][1], symbols[-1][2])`` preserves inline ``--`` comments
    between symbols in multi-line IMPORTS clauses.
    """
    symbols = clause.symbols
    n = len(symbols)
    kept_indices = [i for i, (name, _, _) in enumerate(symbols) if name not in to_remove]
    kept_names = {symbols[i][0] for i in kept_indices}
    new_adds = [name for name in to_add if name not in kept_names]

    if not kept_indices:
        return [(symbols[0][1], symbols[-1][2], ", ".join(new_adds))]

    edits: list[tuple[int, int, str]] = []
    last_kept = kept_indices[-1]
    kept_set = set(kept_indices)

    for i in range(n):
        if i in kept_set:
            continue
        _, sym_s, sym_e = symbols[i]
        if i < n - 1:
            comma_pos = _find_comma_between(text, sym_e, symbols[i + 1][1])
            del_end = comma_pos + 1 if comma_pos != -1 else sym_e
        else:
            del_end = sym_e

        line_start = text.rfind("\n", 0, sym_s) + 1
        line_end_nl = text.find("\n", del_end)
        line_end = len(text) if line_end_nl == -1 else line_end_nl + 1
        before = text[line_start:sym_s]
        after = text[del_end : (len(text) if line_end_nl == -1 else line_end_nl)]

        if not before.strip() and not after.strip():
            edits.append((line_start, line_end, ""))
        elif not before.strip() and after.lstrip().startswith("--"):
            after_ws = len(after) - len(after.lstrip(" \t"))
            edits.append((sym_s, del_end + after_ws, ""))
        elif i < last_kept:
            ws_end = del_end
            while ws_end < len(text) and text[ws_end] in " \t":
                ws_end += 1
            edits.append((sym_s, ws_end, ""))
        else:
            ws_start = sym_s
            while ws_start > line_start and text[ws_start - 1] in " \t":
                ws_start -= 1
            edits.append((ws_start, del_end, ""))

    _, _, last_e = symbols[last_kept]
    if last_kept < n - 1:
        trailing_comma = _find_comma_between(text, last_e, symbols[last_kept + 1][1])
        if new_adds:
            addition = ", " + ", ".join(new_adds)
            if trailing_comma == last_e:
                edits.append((last_e, trailing_comma + 1, addition))
            else:
                edits.append((last_e, last_e, addition))
                if trailing_comma != -1:
                    edits.append((trailing_comma, trailing_comma + 1, ""))
        elif trailing_comma != -1:
            edits.append((trailing_comma, trailing_comma + 1, ""))
    elif new_adds:
        edits.append((last_e, last_e, ", " + ", ".join(new_adds)))

    return edits


def _edit_imports_block(text: str, block: _ImportsBlock, plan: _FixPlan) -> str:
    """Edit the IMPORTS block for removed/added symbols.

    Only the affected clauses are rewritten (per-symbol span edits) or
    removed (whole-line removal); every other line of the block — and the
    entire rest of the file — keeps its exact bytes.
    """
    rewrite_edits: list[tuple[int, int, str]] = []
    # Drop edits carry their replacement text: a retained trailing comment
    # (issue #36) or "" (plain removal).
    drop_edits: list[tuple[int, int, str]] = []
    surviving: set[str] = set()
    added_providers: set[str] = set()
    for clause in block.clauses:
        to_remove = set(plan.removed.get(clause.module, ()))
        to_add = () if clause.module in added_providers else plan.added.get(clause.module, ())
        if not to_remove and not to_add:
            surviving.add(clause.module)
            continue
        current = [name for name, _, _ in clause.symbols]
        target = [name for name in current if name not in to_remove]
        for name in to_add:
            if name not in target:
                target.append(name)
        if not target:
            # Drop the clause's own token span; a whole-line removal is only
            # safe when the clause is the sole token-run on its line (the
            # grammar allows several clauses, the IMPORTS keyword, and the
            # `;` to share a line — deleting the line would silently destroy
            # that neighbouring content, and the re-parse cannot catch it
            # because the imports clause is grammar-optional). A trailing
            # comment on the dropped sole-line clause is retained as a
            # standalone comment line.
            if _clause_is_sole_on_line(text, block, clause):
                drop_edits.append(
                    (
                        *_clause_line_span(text, clause),
                        _clause_trailing_comment(text, block, clause),
                    )
                )
            else:
                drop_edits.append((clause.start, clause.end, ""))
        else:
            surviving.add(clause.module)
            if to_add:
                added_providers.add(clause.module)
            if target != current:
                rewrite_edits.extend(_clause_symbol_edits(text, clause, to_remove, to_add))

    if drop_edits and len(drop_edits) == len(block.clauses):
        # The whole clause empties: either drop the IMPORTS block entirely,
        # or rebuild it from scratch when new imports must be added. Retained
        # trailing comments (if any) survive as standalone comment lines.
        retained_comments = "".join(replacement for _, _, replacement in drop_edits)
        if not plan.added:
            start, end = _block_span(text, block)
            if retained_comments:
                return text[:start] + retained_comments + text[end:]
            return text[:start] + text[end:]
        return _rebuild_imports_block(text, block, plan.added, retained=retained_comments)

    if drop_edits or rewrite_edits:
        text = _apply_edits(text, rewrite_edits + drop_edits)

    new_clauses = [
        (provider, symbols) for provider, symbols in plan.added.items() if provider not in surviving
    ]
    if new_clauses:
        text = _insert_new_clauses(text, new_clauses)
    return text


def _insert_new_clauses(text: str, new_clauses: list[tuple[str, list[str]]]) -> str:
    """Insert ``symbols FROM module`` clauses before the IMPORTS terminator."""
    block = _parse_imports_block(text)
    if block is None:
        return text  # defensive: nothing to anchor on
    indent = _block_indent(text, block)
    line_ending = _block_line_ending(text, block)
    lines = [f"{indent}{', '.join(symbols)} FROM {provider}" for provider, symbols in new_clauses]
    insertion = line_ending.join(lines)

    if block.semicolon is not None:
        ws_start = block.semicolon
        while ws_start > 0 and text[ws_start - 1] in " \t":
            ws_start -= 1
        line_start = text.rfind("\n", 0, block.semicolon) + 1
        if ws_start == line_start:
            # ``;`` sits on its own line: add a full clause line above it.
            return text[:line_start] + insertion + line_ending + text[line_start:]
        # ``;`` trails the last clause on the same line: put the new clause
        # line right before it (the trailing space before ``;`` is consumed).
        return text[:ws_start] + line_ending + insertion + text[block.semicolon :]
    # No terminating ``;`` (grammar-optional): append after the last clause.
    end = text.find("\n", block.end)
    if end == -1:
        end = len(text)
    return text[:end] + line_ending + insertion + text[end:]


def _rebuild_imports_block(
    text: str,
    block: _ImportsBlock,
    added: dict[str, list[str]],
    retained: str = "",
) -> str:
    """Replace a fully-emptied IMPORTS block with a fresh one from *added*.

    ``retained`` is the concatenation of standalone comment lines kept from
    the dropped clauses' trailing comments (issue #36); it is placed before
    the rebuilt block so the comment survives the block replacement.
    """
    start, end = _block_span(text, block)
    indent = _block_indent(text, block)
    line_ending = _block_line_ending(text, block)
    lines = [f"{indent}{', '.join(symbols)} FROM {provider}" for provider, symbols in added.items()]
    new_block = (
        "IMPORTS" + line_ending + line_ending.join(lines) + line_ending + indent + ";" + line_ending
    )
    return text[:start] + retained + new_block + text[end:]


def _insert_new_imports_block(text: str, added: dict[str, list[str]]) -> str:
    """Add a fresh IMPORTS clause in the grammar-required position.

    SMIv2 places IMPORTS directly after BEGIN; SMIv1 allows an
    ``EXPORTS ... ;`` section first (smiv1.lark module_definition), so the
    new clause is inserted after that section when present.
    """
    tokens = _tokenize(text)
    begin_idx = next((i for i, (value, _, _) in enumerate(tokens) if value == "BEGIN"), None)
    if begin_idx is None:
        return text  # defensive: not a parseable module header
    anchor_end = tokens[begin_idx][2]
    index = begin_idx + 1
    if index < len(tokens) and tokens[index][0] == "EXPORTS":
        while index < len(tokens) and tokens[index][0] != ";":
            index += 1
        if index < len(tokens):
            anchor_end = tokens[index][2]  # insert after the EXPORTS terminator
    line_end = text.find("\n", anchor_end)
    line_ending = "\r\n" if line_end > 0 and text[line_end - 1] == "\r" else "\n"
    if line_end == -1:
        line_end = len(text)
    else:
        line_end += 1
    lines = [f"    {', '.join(symbols)} FROM {provider}" for provider, symbols in added.items()]
    block_text = (
        "IMPORTS" + line_ending + line_ending.join(lines) + line_ending + "    ;" + line_ending
    )
    return text[:line_end] + block_text + text[line_end:]


def _is_within_local_dirs(path: Path, local_dirs: Sequence[Path]) -> bool:
    """True if *path* resolves inside one of the configured *local_dirs*."""
    try:
        resolved = path.resolve()
    except OSError:
        return False
    for directory in local_dirs:
        try:
            if resolved.is_relative_to(directory.resolve()):
                return True
        except OSError:
            continue
    return False


def _locate_local_source_path(
    name: str,
    local_dirs: Sequence[Path],
    source_paths: dict[str, Path] | None = None,
) -> Path | None:
    """Find the local --mib-dir file for *name*, or None when not local.

    Checks *source_paths* (recorded by the resolver from the actual fetched
    file, supporting misnamed MIB files) first, verifying containment within
    *local_dirs*, before falling back to stem lookup.
    """
    if source_paths is not None:
        recorded = source_paths.get(name)
        if (
            recorded is not None
            and recorded.is_file()
            and _is_within_local_dirs(recorded, local_dirs)
        ):
            return recorded
    for directory in local_dirs:
        for ext in _EXTENSIONS:
            candidate = directory / f"{name}{ext}"
            if _is_within_local_dirs(candidate, (directory,)) and candidate.is_file():
                return candidate
    return None


def _read_local_source(path: Path) -> tuple[str, str]:
    """Read the file the way FileReader does; return ``(text, encoding)``.

    Files that are not valid UTF-8 are re-decoded as latin-1 (a 1:1 byte
    mapping) so the write-back round-trips the original bytes exactly
    (issue #24 convention).
    """
    data = path.read_bytes()
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return data.decode("latin-1"), "latin-1"


def _atomic_write(path: Path, text: str, encoding: str) -> None:
    """Write *text* to *path* atomically via temp-file rename (MibCache convention).

    Retries transient ``PermissionError`` on Windows where AV/indexer handles
    can briefly block ``os.replace``.
    """
    import time

    fd: int | None = None
    tmp_name: str | None = None
    try:
        fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f"{path.name}.", suffix=".tmp")
        with os.fdopen(fd, "wb") as fh:
            fd = None  # fd is now owned by the buffered writer
            fh.write(text.encode(encoding))
        for attempt in range(5):
            try:
                os.replace(tmp_name, path)  # atomic on POSIX
                break
            except PermissionError:
                if os.name != "nt" or attempt == 4:
                    raise
                time.sleep(0.05 * (attempt + 1))
    except OSError:
        if fd is not None:
            os.close(fd)
        if tmp_name is not None:
            Path(tmp_name).unlink(missing_ok=True)
        raise


def _split_newlines(text: str) -> list[str]:
    """Split on ``\\n`` only, keeping the newline attached to each line.

    ``str.splitlines()`` additionally splits on ``\\x0b \\x0c \\x1c-\\x1e
    \\x85 \\u2028 \\u2029``, which would segment latin-1 files containing
    form-feed or record-separator bytes differently than the fixer's own
    span math (all of which splits on ``\\n`` only). A trailing newline does
    not produce an extra empty line (matching ``splitlines(keepends=True)``).
    """
    if not text:
        return []
    parts = text.split("\n")
    lines = [part + "\n" for part in parts[:-1]]
    if parts[-1]:
        lines.append(parts[-1])
    return lines


def _unified_diff(path: Path, original: str, new: str) -> str:
    """Unified diff (default context) of *original* → *new* for *path*."""
    return "".join(
        difflib.unified_diff(
            _split_newlines(original),
            _split_newlines(new),
            fromfile=str(path),
            tofile=str(path),
        )
    )


def _fixed_finding(finding: LintFinding, file: str | None, message: str) -> FixedFinding:
    return FixedFinding(
        module=finding.module,
        check=finding.check,
        severity=finding.severity,
        symbol=finding.symbol,
        file=file,
        status=FixStatus.FIXED,
        message=message,
    )


def _left_finding(finding: LintFinding, message: str, file: str | None = None) -> FixedFinding:
    return FixedFinding(
        module=finding.module,
        check=finding.check,
        severity=finding.severity,
        symbol=finding.symbol,
        file=file,
        status=FixStatus.LEFT,
        message=message,
    )


async def _apply_fixes(
    findings: list[LintFinding],
    modules_by_name: dict[str, MibModule],
    local_dirs: Sequence[Path],
    parser: SmiParser,
    *,
    diff_only: bool,
    source_fingerprints: dict[str, str] | None = None,
    source_paths: dict[str, Path] | None = None,
    permissive: bool = False,
    cached_sources: dict[Path, tuple[str, str]] | None = None,
) -> tuple[list[LintFinding], list[FixedFinding], dict[str, str]]:
    """Run the ``--fix`` pass over the fixable findings.

    Returns ``(remaining_findings, fixed_entries, diffs_by_file)``. Fixable
    findings that are fixed are moved out of ``remaining`` into
    ``fixed_entries`` (status ``fixed``); fixable findings that cannot be
    fixed stay in ``remaining`` and get a ``left`` entry explaining why.

    ``source_fingerprints`` maps declared module name -> fingerprint of the
    live source that produced the resolved module (issue #36). When provided,
    a local file is only edited if its own decoded-content fingerprint
    matches — a same-named local file that differs from the resolved source
    (e.g. a caller-supplied reader serving foreign content) is left
    untouched, as is any module with no recorded fingerprint (served from the
    offline cache fallback). ``None`` disables the guard (direct API use
    without a resolver).
    """
    remaining: list[LintFinding] = []
    fixed: list[FixedFinding] = []
    diffs: dict[str, str] = {}

    fixable_by_module: dict[str, list[LintFinding]] = {}
    for finding in findings:
        module = modules_by_name.get(finding.module)
        if module is not None and _is_fixable(finding, module):
            fixable_by_module.setdefault(finding.module, []).append(finding)
        else:
            remaining.append(finding)

    for module_name, module_findings in fixable_by_module.items():
        module = modules_by_name[module_name]
        path = _locate_local_source_path(module_name, local_dirs, source_paths)
        if path is None:
            # Not a local --mib-dir file (HTTP/ZIP/caller-supplied source):
            # out-of-scope sources are report-only (plan safety rule).
            remaining.extend(module_findings)
            fixed.extend(
                _left_finding(
                    f,
                    "source is not a local --mib-dir file; out-of-scope sources are report-only",
                )
                for f in module_findings
            )
            continue

        plan = _build_fix_plan(module, module_findings, modules_by_name)
        if plan.failed:
            remaining.extend(plan.failed)
            fixed.extend(_left_finding(f, plan.results[f], str(path)) for f in plan.failed)
        editable = [f for f in module_findings if f not in set(plan.failed)]
        if not editable:
            continue

        resolved_path = path.resolve()
        cached_entry = cached_sources.get(resolved_path) if cached_sources is not None else None
        if cached_entry is not None:
            original, encoding = cached_entry
        else:
            try:
                original, encoding = _read_local_source(path)
                if cached_sources is not None:
                    cached_sources[resolved_path] = (original, encoding)
            except OSError as exc:
                remaining.extend(editable)
                fixed.extend(
                    _left_finding(f, f"cannot read local source {path}: {exc}", str(path))
                    for f in editable
                )
                continue

        # Source-identity guard (issue #36): only edit a local file whose
        # decoded content is the exact source that produced the resolved
        # module. A fingerprint mismatch means the resolved module came from a
        # different (caller-supplied / HTTP) source with the same name — a
        # caller-supplied reader serving a same-named, different local file
        # must leave that file untouched. A missing fingerprint means the
        # module was served from the offline cache fallback (no live source
        # was fetched) — also unfixable.
        if source_fingerprints is not None:
            expected_fp = source_fingerprints.get(module_name)
            if expected_fp is None:
                remaining.extend(editable)
                fixed.extend(
                    _left_finding(
                        f,
                        "no live-source fingerprint recorded for the resolved module "
                        "(offline cache fallback); refusing to edit",
                        str(path),
                    )
                    for f in editable
                )
                continue
            if source_fingerprint(original) != expected_fp:
                remaining.extend(editable)
                fixed.extend(
                    _left_finding(
                        f,
                        "local file content differs from the resolved source; refusing to edit",
                        str(path),
                    )
                    for f in editable
                )
                continue

        try:
            new_text = _fix_imports_text(original, plan)
        except ValueError as exc:
            # An overlapping-edit invariant failure must not abort the whole
            # run: degrade to per-finding `left` entries for this module and
            # keep fixing the others (issue #36).
            remaining.extend(editable)
            fixed.extend(
                _left_finding(
                    f, f"overlapping fix edits for this module; left unchanged ({exc})", str(path)
                )
                for f in editable
            )
            continue
        if new_text == original:
            remaining.extend(editable)
            fixed.extend(
                _left_finding(f, "no text change was produced", str(path)) for f in editable
            )
            continue

        # Safety rule: a fix that would leave the file unparseable is
        # detected (re-parse after edit) and rolled back with an error.
        try:
            if permissive:
                await asyncio.to_thread(parser.parse, new_text, permissive=True)
            else:
                await asyncio.to_thread(parser.parse, new_text)
        except Exception as exc:  # noqa: BLE001
            remaining.extend(editable)
            fixed.extend(
                _left_finding(
                    f, f"fix would leave the file unparseable; rolled back ({exc})", str(path)
                )
                for f in editable
            )
            continue

        if diff_only:
            diff_text = _unified_diff(path, original, new_text)
            if diff_text:
                diffs[str(path)] = diff_text
        else:
            try:
                await asyncio.to_thread(_atomic_write, path, new_text, encoding)
            except OSError as exc:
                remaining.extend(editable)
                fixed.extend(
                    _left_finding(f, f"failed to write {path}: {exc}", str(path)) for f in editable
                )
                continue
            if cached_sources is not None:
                cached_sources[resolved_path] = (new_text, encoding)

        fixed.extend(_fixed_finding(f, str(path), plan.results[f]) for f in editable)

    return remaining, fixed, diffs


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


async def run_lint(
    names: Sequence[str],
    config: CompilerConfig,
    readers: Sequence[FetchProtocol] | None = None,
    *,
    mib_dirs: Sequence[Path] = (),
    use_http: bool = False,
    fix: bool = False,
    diff: bool = False,
    permissive: bool = False,
    profile: LintProfile = "core",
    select: set[CheckId] | None = None,
    ignore: set[CheckId] | None = None,
) -> LintReport:
    """Lint *names* and their transitive import closure.

    Runs the same resolve pipeline as ``MibCompiler.compile`` (reader chain →
    fetch → parse → compiled-module cache → topological sort → ``resolve_oids``)
    and inspects the resulting closure for the v1 check set. No output files
    are written unless ``fix=True``.

    Reader assembly (each stage falls back to the next):
      1. ``readers`` — caller-supplied readers (e.g. a mock in tests).
      2. ``mib_dirs`` — one :class:`FileReader` per existing directory.
      3. ``use_http`` — an :class:`HttpReader` over ``config.sources``
         (imported lazily so httpx stays an optional import for library use).

    Fixing (``fix=True``):
      Applies the two fixable check kinds (type-role ``missing-import`` and
      ``unused-import``) to the local ``--mib-dir`` source files, writing them
      atomically (temp-file rename). Modules not sourced from a local
      ``--mib-dir`` file (HTTP/ZIP/caller-supplied readers) are report-only.
      Findings that were fixed are moved out of ``LintReport.findings`` into
      ``LintReport.fixed`` (status ``fixed``); fixable findings that could not
      be fixed stay in ``findings`` and are listed in ``fixed`` as ``left``
      with a reason. With ``diff=True`` nothing is written — the planned
      edits are returned as unified diffs in ``LintReport.diffs`` instead.

    Note that the compiled-module cache is used when ``config.cache_dir`` is
    set; ``resolve_oids`` mutates the resolved modules in memory, matching
    ``MibCompiler.compile`` behaviour.

    Returns:
        A :class:`LintReport` with findings (ordered, errors first) and a
        summary. Modules that could not be fetched or parsed are reported in
        ``LintReport.resolve_errors``, not as findings.

    Raises:
        MibSizeLimitError: if a source exceeds ``config.max_mib_size``
            (configuration error — propagates immediately, as in compile).
    """
    from trishul_smi.reader.localfile import FileReader

    chain_readers: list[FetchProtocol] = list(readers) if readers else []
    local_dirs: list[Path] = []
    for directory in mib_dirs:
        if directory.is_dir():
            local_dirs.append(directory)
            chain_readers.append(FileReader(directory, max_size=config.max_mib_size))

    if use_http:
        from trishul_smi.reader.httpclient import HttpReader

        async with HttpReader(
            *config.sources,
            timeout=config.http_timeout,
            retries=config.http_retries,
            max_size=config.max_mib_size,
        ) as http:
            chain_readers.append(http)
            return await _lint_async(
                names,
                config,
                chain_readers,
                local_dirs,
                fix=fix,
                diff=diff,
                permissive=permissive or config.permissive,
                profile=profile,
                select=select,
                ignore=ignore,
            )

    return await _lint_async(
        names,
        config,
        chain_readers,
        local_dirs,
        fix=fix,
        diff=diff,
        permissive=permissive or config.permissive,
        profile=profile,
        select=select,
        ignore=ignore,
    )


async def _lint_async(
    names: Sequence[str],
    config: CompilerConfig,
    chain_readers: list[FetchProtocol],
    local_dirs: Sequence[Path],
    *,
    fix: bool = False,
    diff: bool = False,
    permissive: bool = False,
    profile: LintProfile = "core",
    select: set[CheckId] | None = None,
    ignore: set[CheckId] | None = None,
) -> LintReport:
    """Resolve, inspect, and build the report for an assembled reader chain."""
    # Validate profile before doing I/O.
    resolve_active_checks(profile=profile, select=select, ignore=ignore)

    chain = ReaderChain(*chain_readers)
    cache = (
        MibCache(config.cache_dir, config.cache_ttl_days) if config.cache_dir is not None else None
    )
    resolver = MibResolver(chain, SmiParser(), cache, permissive=permissive)
    resolve_result = await resolver.resolve(list(names))

    modules = resolve_result.modules
    modules_by_name = {module.name: module for module in modules}
    parser = SmiParser()

    findings = lint_modules(
        modules,
        aliases=resolve_result.aliases,
        profile=profile,
        select=select,
        ignore=ignore,
    )

    cached_sources: dict[Path, tuple[str, str]] = {}
    if findings:
        module_sources: dict[str, str] = {}
        for mod_name in {f.module for f in findings}:
            src_path = resolve_result.source_paths.get(mod_name)
            if src_path is None and local_dirs:
                src_path = _locate_local_source_path(
                    mod_name, local_dirs, resolve_result.source_paths
                )
            if src_path is not None and src_path.is_file():
                resolved = src_path.resolve()
                entry = cached_sources.get(resolved)
                if entry is not None:
                    module_sources[mod_name] = entry[0]
                else:
                    try:
                        text, enc = _read_local_source(src_path)
                        cached_sources[resolved] = (text, enc)
                        module_sources[mod_name] = text
                    except OSError:
                        pass
        if module_sources:
            findings = _attach_locations(findings, module_sources)
            findings = _order_findings(findings)

    fixed: list[FixedFinding] = []
    diffs: dict[str, str] = {}
    if fix or diff:
        findings, fixed, diffs = await _apply_fixes(
            findings,
            modules_by_name,
            local_dirs,
            parser,
            diff_only=diff,
            source_fingerprints=resolve_result.source_fingerprints,
            source_paths=resolve_result.source_paths,
            permissive=permissive,
            cached_sources=cached_sources,
        )
        if fix and not diff and findings:
            modified_modules = {e.module for e in fixed if e.status is FixStatus.FIXED}
            if modified_modules:
                updated_sources: dict[str, str] = {}
                for mod_name in modified_modules:
                    src_path = resolve_result.source_paths.get(mod_name)
                    if src_path is None and local_dirs:
                        src_path = _locate_local_source_path(
                            mod_name, local_dirs, resolve_result.source_paths
                        )
                    if src_path is not None and src_path.is_file():
                        resolved = src_path.resolve()
                        entry = cached_sources.get(resolved)
                        if entry is not None:
                            updated_sources[mod_name] = entry[0]
                        else:
                            try:
                                text, enc = _read_local_source(src_path)
                                cached_sources[resolved] = (text, enc)
                                updated_sources[mod_name] = text
                            except OSError:
                                pass
                if updated_sources:
                    findings = [
                        replace(f, line=None, column=None) if f.module in updated_sources else f
                        for f in findings
                    ]
                    findings = _attach_locations(findings, updated_sources)
        findings = _order_findings(findings)

    summary = LintSummary(
        modules_checked=len(modules),
        errors=sum(1 for f in findings if f.severity is Severity.ERROR),
        warnings=sum(1 for f in findings if f.severity is Severity.WARNING),
    )
    parse_diagnostics: dict[str, ParseDiagnostic] = {}
    for name, exc in resolve_result.errors.items():
        if isinstance(exc, ParseError) and (
            exc.line is not None or exc.hint is not None or exc.excerpt is not None
        ):
            parse_diagnostics[name] = ParseDiagnostic(
                line=exc.line,
                col=exc.column,
                token=exc.token,
                hint=exc.hint,
                excerpt=exc.excerpt,
                expected=exc.expected,
            )
    return LintReport(
        findings=findings,
        summary=summary,
        resolve_errors={name: str(exc) for name, exc in resolve_result.errors.items()},
        fixed=fixed,
        diffs=diffs,
        parse_diagnostics=parse_diagnostics,
        source_paths={name: str(p) for name, p in resolve_result.source_paths.items()},
    )


# ---------------------------------------------------------------------------
# Stable renderings (used by the CLI; safe for CI)
# ---------------------------------------------------------------------------


def lint_report_to_dict(report: LintReport) -> dict[str, Any]:
    """Serialize a :class:`LintReport` to a stable, JSON-ready document.

    Shape (keys are part of the public contract and stay stable)::

        {
          "findings": [
            {"check": "missing-import", "severity": "error",
             "module": "A-MIB", "symbol": "MysteryType",
             "message": "..."},
            ...
          ],
          "summary": {"modules_checked": 2, "errors": 1, "warnings": 1},
          "resolve_errors": {"NO-SUCH-MIB": "MIB 'NO-SUCH-MIB' not found ..."},
          "fixed": [
            {"check": "unused-import", "severity": "warning",
             "module": "D-MIB", "symbol": "Integer32", "file": "/path/D-MIB",
             "status": "fixed", "message": "removed unused import ..."},
            ...
          ],
          "diffs": {"/path/D-MIB": "--- /path/D-MIB\\n+++ /path/D-MIB\\n@@"}
        }

    ``severity`` and ``check`` are the stable string values of
    :class:`Severity` / :class:`CheckId`; ``symbol`` is null when a finding
    has no symbol; ``resolve_errors`` maps each module that could not be
    fetched or parsed to its error message. ``fixed`` lists the outcomes of
    the ``--fix`` pass (empty on plain lint runs) and ``diffs`` maps each
    local file the fixer would change to its unified diff (only populated in
    ``--diff`` dry-run mode).
    """

    def _finding_dict(finding: LintFinding) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "check": finding.check.value,
            "severity": finding.severity.value,
            "module": finding.module,
            "symbol": finding.symbol,
            "message": finding.message,
        }
        if finding.line is not None:
            entry["line"] = finding.line
        if finding.column is not None:
            entry["column"] = finding.column
        return entry

    doc: dict[str, Any] = {
        "findings": [_finding_dict(finding) for finding in report.findings],
        "summary": {
            "modules_checked": report.summary.modules_checked,
            "errors": report.summary.errors,
            "warnings": report.summary.warnings,
        },
        "resolve_errors": dict(report.resolve_errors),
        "fixed": [
            {
                "check": entry.check.value,
                "severity": entry.severity.value,
                "module": entry.module,
                "symbol": entry.symbol,
                "file": entry.file,
                "status": entry.status.value,
                "message": entry.message,
            }
            for entry in report.fixed
        ],
        "diffs": dict(report.diffs),
    }
    if report.parse_diagnostics:
        doc["parse_diagnostics"] = {
            name: {
                "line": diag.line,
                "col": diag.col,
                "token": diag.token,
                "hint": diag.hint,
                "excerpt": diag.excerpt,
                "expected": list(diag.expected),
            }
            for name, diag in report.parse_diagnostics.items()
        }
    return doc


def _format_finding_line(finding: LintFinding) -> str:
    """One text-mode line for a finding: ``[module(:line(:col))] symbol (check): message``."""
    symbol = finding.symbol if finding.symbol is not None else "-"
    loc = ""
    if finding.line is not None:
        loc = (
            f":{finding.line}:{finding.column}"
            if finding.column is not None
            else f":{finding.line}"
        )
    return f"[{finding.module}{loc}] {symbol} ({finding.check.value}): {finding.message}"


def _format_fix_line(entry: FixedFinding) -> str:
    """One text-mode line for a --fix outcome (same shape as a finding line)."""
    symbol = entry.symbol if entry.symbol is not None else "-"
    return f"[{entry.module}] {symbol} ({entry.check.value}): {entry.message}"


def format_lint_report_text(report: LintReport) -> str:
    """Render a :class:`LintReport` for ``tsmi lint`` text mode.

    Findings are grouped by severity (errors first), one line per finding;
    the ``--fix`` outcomes follow under ``Fixed:`` / ``Left (not fixed):``
    headings; modules that failed to fetch or parse are listed under an
    ``Unresolved modules`` heading; a single ``Summary:`` line closes the
    block. Sections that have nothing to report are omitted.
    """
    lines: list[str] = []
    errors = [f for f in report.findings if f.severity is Severity.ERROR]
    warnings = [f for f in report.findings if f.severity is Severity.WARNING]

    if errors:
        lines.append("Errors:")
        lines.extend(f"  {_format_finding_line(f)}" for f in errors)
    if warnings:
        lines.append("Warnings:")
        lines.extend(f"  {_format_finding_line(f)}" for f in warnings)

    fixed_entries = [f for f in report.fixed if f.status is FixStatus.FIXED]
    left_entries = [f for f in report.fixed if f.status is FixStatus.LEFT]
    if fixed_entries:
        lines.append("Fixed:")
        lines.extend(f"  {_format_fix_line(f)}" for f in fixed_entries)
    if left_entries:
        lines.append("Left (not fixed):")
        lines.extend(f"  {_format_fix_line(f)}" for f in left_entries)

    if report.resolve_errors:
        lines.append("Unresolved modules:")
        for name, message in sorted(report.resolve_errors.items()):
            msg_lines = message.splitlines()
            if len(msg_lines) <= 1:
                lines.append(f"  [{name}]: {message}")
            else:
                lines.append(f"  [{name}]: {msg_lines[0]}")
                lines.extend(f"    {cont}" for cont in msg_lines[1:])

    modules = report.summary.modules_checked
    summary_parts = [
        f"{modules} module{'s' if modules != 1 else ''} checked",
        f"{report.summary.errors} error{'s' if report.summary.errors != 1 else ''}",
        f"{report.summary.warnings} warning{'s' if report.summary.warnings != 1 else ''}",
    ]
    unresolved = len(report.resolve_errors)
    if unresolved:
        summary_parts.append(f"{unresolved} unresolved module{'s' if unresolved != 1 else ''}")
    lines.append("Summary: " + ", ".join(summary_parts))

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# SARIF 2.1.0 output
# ---------------------------------------------------------------------------

_SARIF_SCHEMA = "https://json.schemastore.org/sarif-2.1.0.json"

_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")


def _to_sarif_uri(raw: str) -> str:
    """Convert a filesystem path or module name to an RFC 3986 URI for SARIF."""
    if raw.startswith("\\\\"):
        posix = raw.lstrip("\\").replace("\\", "/")
        return "file://" + quote(posix, safe="/")
    if _WINDOWS_DRIVE_RE.match(raw):
        posix = raw.replace("\\", "/")
        return f"file:///{posix[:2]}{quote(posix[2:], safe='/')}"
    if raw.startswith("/"):
        return "file://" + quote(raw, safe="/")
    return quote(raw.replace("\\", "/"), safe="/")


_SARIF_RULE_METADATA: dict[str, tuple[str, str]] = {
    CheckId.MISSING_IMPORT.value: (
        "Symbol referenced without import or local definition",
        "error",
    ),
    CheckId.UNDEFINED_TYPE.value: (
        "Type reference does not resolve to a TEXTUAL-CONVENTION or base type",
        "error",
    ),
    CheckId.UNRESOLVABLE_OID.value: (
        "OID parent chain does not resolve to a known OID",
        "error",
    ),
    CheckId.UNUSED_IMPORT.value: (
        "Imported symbol is never referenced by the module",
        "warning",
    ),
    CheckId.DUPLICATE_OID_ARC.value: (
        "Multiple objects claim the same absolute OID",
        "warning",
    ),
    CheckId.MISSING_STATUS.value: (
        "SMI macro construct is missing a required STATUS clause",
        "warning",
    ),
    CheckId.MISSING_DESCRIPTION.value: (
        "SMI macro construct or module is missing a DESCRIPTION clause",
        "warning",
    ),
    CheckId.DUPLICATE_ENUM_LABEL.value: (
        "Duplicate label in INTEGER enumeration or BITS definition",
        "error",
    ),
    CheckId.INVALID_NAMED_NUMBER_LABEL.value: (
        "SMIv2 named-number or BITS label violates RFC 2578 naming rules",
        "warning",
    ),
    CheckId.IDENTIFIER_LENGTH.value: (
        "Identifier or label exceeds the 64-character RFC 2578 limit",
        "warning",
    ),
    CheckId.DUPLICATE_ENUM_VALUE.value: (
        "Duplicate numeric value in INTEGER enumeration or BITS definition",
        "warning",
    ),
    CheckId.INVALID_INDEX_REFERENCE.value: (
        "INDEX clause references an undefined or non-column object",
        "error",
    ),
    "parse-error": ("MIB source failed to parse", "error"),
    "resolve-error": ("MIB module could not be fetched or resolved", "error"),
}


def lint_report_to_sarif_dict(report: LintReport) -> dict[str, Any]:
    """Serialize a :class:`LintReport` to a SARIF 2.1.0 document dict."""
    results: list[dict[str, Any]] = []
    extra_rule_ids: set[str] = set()

    for finding in report.findings:
        level = "error" if finding.severity is Severity.ERROR else "warning"
        res: dict[str, Any] = {
            "ruleId": finding.check.value,
            "level": level,
            "message": {"text": finding.message},
        }
        uri = report.source_paths.get(finding.module)
        if uri is not None or finding.line is not None:
            phys: dict[str, Any] = {
                "artifactLocation": {
                    "uri": _to_sarif_uri(uri if uri is not None else finding.module)
                }
            }
            if finding.line is not None:
                region: dict[str, Any] = {"startLine": finding.line}
                if finding.column is not None:
                    region["startColumn"] = finding.column
                phys["region"] = region
            res["locations"] = [{"physicalLocation": phys}]
        results.append(res)

    for name, err_msg in sorted(report.resolve_errors.items()):
        diag = report.parse_diagnostics.get(name)
        uri = report.source_paths.get(name)
        if diag is not None:
            rule_id = "parse-error"
            extra_rule_ids.add(rule_id)
            res = {
                "ruleId": rule_id,
                "level": "error",
                "message": {"text": err_msg},
            }
            if uri is not None or diag.line is not None:
                phys = {
                    "artifactLocation": {"uri": _to_sarif_uri(uri if uri is not None else name)}
                }
                if diag.line is not None:
                    region = {"startLine": diag.line}
                    if diag.col is not None:
                        region["startColumn"] = diag.col
                    phys["region"] = region
                res["locations"] = [{"physicalLocation": phys}]
            results.append(res)
        else:
            rule_id = "resolve-error"
            extra_rule_ids.add(rule_id)
            res = {
                "ruleId": rule_id,
                "level": "error",
                "message": {"text": err_msg},
            }
            if uri is not None:
                res["locations"] = [
                    {"physicalLocation": {"artifactLocation": {"uri": _to_sarif_uri(uri)}}}
                ]
            results.append(res)

    rule_ids = [c.value for c in CheckId] + sorted(extra_rule_ids)
    rules = [
        {
            "id": rule_id,
            "shortDescription": {"text": _SARIF_RULE_METADATA[rule_id][0]},
            "defaultConfiguration": {"level": _SARIF_RULE_METADATA[rule_id][1]},
        }
        for rule_id in rule_ids
    ]

    return {
        "$schema": _SARIF_SCHEMA,
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "trishul-smi",
                        "version": get_producer_version(),
                        "rules": rules,
                    }
                },
                "results": results,
            }
        ],
    }


def format_lint_report_sarif(report: LintReport) -> str:
    """Render a :class:`LintReport` as a SARIF 2.1.0 JSON string."""
    return orjson.dumps(
        lint_report_to_sarif_dict(report),
        option=orjson.OPT_INDENT_2 | orjson.OPT_APPEND_NEWLINE,
    ).decode("utf-8")
