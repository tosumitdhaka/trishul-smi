"""Lark Transformer: converts a parsed Tree into a MibModule dataclass.

Design: every grammar rule method receives already-transformed children.
Syntax types (integer_type, octet_string_type, …) return _SyntaxInfo objects
directly, so assignment methods use typed extractors — no string sniffing.
Description/status/access fields use typed wrappers for the same reason.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal, cast

from lark import Token, Transformer, Tree

from trishul_smi.models.mib_module import MibModule
from trishul_smi.models.mib_object import MibObject
from trishul_smi.models.mib_type import MibType

# RFC 2578 section 3.7 (https://www.rfc-editor.org/rfc/rfc2578#section-3.7)
# and the ASN.1 MACRO keyword already recognized by this grammar. This exact,
# case-sensitive set bounds the scoped vendor descriptor/reference extensions.
_RESERVED_VENDOR_DESCRIPTORS = frozenset(
    """
    ABSENT ACCESS AGENT-CAPABILITIES ANY APPLICATION AUGMENTS BEGIN BIT BITS BOOLEAN BY
    CHOICE COMPONENT COMPONENTS CONTACT-INFO Counter32 Counter64 CREATION-REQUIRES DEFAULT
    DEFINED DEFINITIONS DEFVAL DESCRIPTION DISPLAY-HINT END ENTERPRISE ENUMERATED EXPLICIT
    EXPORTS EXTERNAL FALSE FROM Gauge32 GROUP IDENTIFIER IMPLICIT IMPLIED IMPORTS INCLUDES
    INDEX INTEGER Integer32 IpAddress LAST-UPDATED MACRO MANDATORY-GROUPS MAX MAX-ACCESS MIN
    MIN-ACCESS MINUS-INFINITY MODULE MODULE-COMPLIANCE MODULE-IDENTITY NOTIFICATION-GROUP
    NOTIFICATION-TYPE NOTIFICATIONS NULL OBJECT OBJECT-GROUP OBJECT-IDENTITY OBJECT-TYPE
    OBJECTS OCTET OF Opaque OPTIONAL ORGANIZATION PLUS-INFINITY PRESENT PRIVATE
    PRODUCT-RELEASE REAL REFERENCE REVISION SEQUENCE SET SIZE STATUS STRING SUPPORTS SYNTAX
    TAGS TEXTUAL-CONVENTION TimeTicks TRAP-TYPE TRUE UNITS UNIVERSAL Unsigned32 VARIABLES
    VARIATION WITH WRITE-SYNTAX
    """.split()
)

# ---------------------------------------------------------------------------
# Internal typed wrapper dataclasses
# ---------------------------------------------------------------------------


@dataclass
class _SyntaxInfo:
    value: str
    constraint: _ConstraintInfo | None = None


@dataclass
class _DescriptionInfo:
    value: str


@dataclass
class _StatusInfo:
    value: str


@dataclass
class _AccessInfo:
    value: str


@dataclass
class _IndexInfo:
    columns: list[str]


@dataclass
class _AugmentsInfo:
    row: str


@dataclass
class _OrganizationInfo:
    value: str


@dataclass
class _ContactInfo:
    value: str


@dataclass
class _LastUpdatedInfo:
    value: str


@dataclass
class _MembersInfo:
    names: list[str]


@dataclass
class _RevisionInfo:
    date: str
    description: str


@dataclass
class _ConstraintInfo:
    kind: str  # "size" | "range" | "enum" | "bits" | "union"
    data: Any  # list of [low,high] pairs, list of [name,int] pairs, or list of _ConstraintInfo

    def to_dict(self) -> dict[str, Any]:
        if self.kind == "union":
            return {
                "kind": "union",
                "data": [m.to_dict() if isinstance(m, _ConstraintInfo) else m for m in self.data],
            }
        return {"kind": self.kind, "data": self.data}


def _as_size(c: _ConstraintInfo | None) -> _ConstraintInfo | None:
    """Reinterpret a bare range constraint as a size constraint.

    Vendor MIBs sometimes write ``OCTET STRING (0..30)`` instead of the
    standard ``OCTET STRING (SIZE (0..30))``. For an octet string the only
    sensible reading of a bare range is a length (size) constraint, so a
    ``range`` becomes ``size`` and a ``union`` of ranges becomes a union of
    sizes. ``size``/``enum``/``bits`` constraints are returned unchanged.
    """
    if c is None:
        return None
    if c.kind == "range":
        return _ConstraintInfo(kind="size", data=c.data)
    if c.kind == "union":
        return _ConstraintInfo(
            kind="union",
            data=[_as_size(m) if isinstance(m, _ConstraintInfo) else m for m in c.data],
        )
    return c


def _is_bare_range(c: _ConstraintInfo | None) -> bool:
    """True if ``c`` came from a bare ``(0..30)`` constraint rather than a
    proper ``(SIZE (0..30))``. ``size_constraint`` only ever produces ``size``
    or a union of ``size`` members; ``constraint`` produces ``range`` or a
    union of ``range`` members. So a bare range is: kind ``range``, or a
    ``union`` containing any ``range`` member."""
    if c is None:
        return False
    if c.kind == "range":
        return True
    if c.kind == "union":
        return any(isinstance(m, _ConstraintInfo) and m.kind == "range" for m in c.data)
    return False


@dataclass
class _DisplayHintInfo:
    value: str


@dataclass
class _UnitsInfo:
    value: str


@dataclass
class _ComplianceGroupInfo:
    name: str


@dataclass
class _TrailingCommaInfo:
    line: int | str
    column: int | None = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _unquote(token: Token | str) -> str:
    s = str(token)
    if s.startswith('"') and s.endswith('"'):
        return s[1:-1].replace('""', '"')
    return s


def _token_line(children: list[Any]) -> int | str:
    """Return the source line number of the first Token child, or '?'."""
    for child in children:
        if isinstance(child, Token) and child.line is not None:
            return child.line
    return "?"


def _resolve_oid(
    components: list[Any], warnings: list[str] | None = None
) -> tuple[str, list[int], str | None]:
    """Convert oid_component list → (dotted_string, local_int_arcs, parent_name).

    Only a ``name_arc`` at index 0 (e.g. ``mib-2`` in ``{ mib-2 1 }``) sets
    ``parent_name`` — used by ``oid_resolver.py`` to look up the absolute prefix
    from already-resolved modules. A ``named_arc`` (e.g. ``iso(1)``) is
    self-contained and has no separate parent. A symbolic ``name_arc`` appearing
    after index 0 cannot be resolved safely; it emits a warning and clears
    ``parts_int`` so numeric arcs are never misaligned.
    """
    parts_str: list[str] = []
    parts_int: list[int] = []
    parent_name: str | None = None
    has_mid_path_symbol = False
    arc_idx = 0
    for comp in components:
        if not isinstance(comp, Tree):
            continue
        if comp.data == "named_arc":
            num = int(str(comp.children[1]))
            parts_str.append(str(num))
            if not has_mid_path_symbol:
                parts_int.append(num)
        elif comp.data == "name_arc":
            name = str(comp.children[0])
            parts_str.append(name)
            if arc_idx == 0:
                parent_name = name
            else:
                has_mid_path_symbol = True
                parent_name = None
                parts_int = []
                if warnings is not None:
                    warnings.append(f"unresolvable mid-path symbolic OID arc {name!r}")
        elif comp.data == "number_arc":
            num = int(str(comp.children[0]))
            parts_str.append(str(num))
            if not has_mid_path_symbol:
                parts_int.append(num)
        arc_idx += 1
    return ".".join(parts_str), parts_int, parent_name


# ---------------------------------------------------------------------------
# Transformer
# ---------------------------------------------------------------------------


class MibTransformer(Transformer[Token, MibModule]):
    """Walks the Lark parse tree and builds a MibModule.

    Args:
        dialect: The grammar dialect actually used to parse the source
            (``"smiv2"`` or ``"smiv1"``). Recorded as ``MibModule.language``
            so an import-free SMIv2 root module (parsed with the SMIv2
            grammar via the construct-keyword fallback) is no longer
            mislabelled SMIv1 because it has no SMIv2 import markers
            (issue #41).
    """

    def __init__(
        self,
        dialect: Literal["smiv2", "smiv1"] = "smiv2",
        *,
        permissive: bool = False,
        source: str = "",
    ) -> None:
        super().__init__()
        self._dialect = dialect
        self._permissive = permissive
        self._source = source
        # Non-fatal warnings collected while transforming (e.g. non-standard
        # vendor syntax accepted leniently). Attached to the MibModule at the
        # end of module_definition (which runs last, bottom-up).
        self.warnings: list[str] = []
        self._referenced_symbols: list[str] = []
        self._referenced_symbols_seen: set[str] = set()
        # For newly admitted references only, retain the first location per exact
        # spelling and required declaration kind; forward declarations are valid.
        self._vendor_local_refs: dict[tuple[str, str], Token] = {}
        self._first_vendor_ref: Token | None = None

    def reset(self, *, permissive: bool = False, source: str = "") -> None:
        """Clear per-module mutable state before reusing this transformer inline."""
        self._permissive = permissive
        self._source = source
        self.warnings.clear()
        self._referenced_symbols.clear()
        self._referenced_symbols_seen.clear()
        self._vendor_local_refs.clear()
        self._first_vendor_ref = None

    def _record_ref(self, symbol: str) -> None:
        if symbol and symbol not in self._referenced_symbols_seen:
            self._referenced_symbols_seen.add(symbol)
            self._referenced_symbols.append(symbol)

    def _record_syntax_ref(self, info: _SyntaxInfo | None) -> None:
        if info is None or not info.value:
            return
        val = info.value.strip()
        if val.startswith("SEQUENCE OF "):
            member = val[len("SEQUENCE OF ") :].strip()
            if member:
                self._record_ref(member)
        else:
            self._record_ref(val)

    def start(self, children: list[Any]) -> MibModule:
        return cast(MibModule, children[0])

    def module_definition(self, children: list[Any]) -> MibModule:
        module_name: str = ""
        imports: dict[str, list[str]] = {}
        objects: dict[str, MibObject] = {}
        types: dict[str, MibType] = {}
        notifications: dict[str, MibObject] = {}
        organization: str | None = None
        contactinfo: str | None = None
        lastupdated: str | None = None
        revisions: list[dict[str, str]] = []
        description: str | None = None

        duplicate_objects: set[str] | None = set() if self._vendor_local_refs else None

        def _process_child(child: Any) -> None:
            nonlocal module_name, imports, organization, contactinfo, lastupdated, description
            if isinstance(child, list):
                for item in child:
                    _process_child(item)
            elif isinstance(child, str):
                module_name = child
            elif isinstance(child, dict) and "__imports__" in child:
                imports = child["__imports__"]
            elif isinstance(child, MibObject):
                if child.name in objects or child.name in notifications:
                    if duplicate_objects is not None:
                        duplicate_objects.add(child.name)
                    self.warnings.append(
                        f"duplicate definition of {child.name!r} in module {module_name!r}"
                    )
                if child.object_type == "NOTIFICATION-TYPE":
                    notifications[child.name] = child
                else:
                    objects[child.name] = child
                if child.object_type == "MODULE-IDENTITY" and child.description is not None:
                    description = child.description
            elif isinstance(child, MibType):
                if child.name in types:
                    self.warnings.append(
                        f"duplicate type definition of {child.name!r} in module {module_name!r}"
                    )
                types[child.name] = child
            elif isinstance(child, _OrganizationInfo):
                organization = child.value
            elif isinstance(child, _ContactInfo):
                contactinfo = child.value
            elif isinstance(child, _LastUpdatedInfo):
                lastupdated = child.value
            elif isinstance(child, _RevisionInfo):
                revisions.append({"date": child.date, "description": child.description})

        for child in children:
            _process_child(child)

        if duplicate_objects is not None:
            # Do not invent a binding or silently use the last colliding object,
            # a type, or an unverified imported name. This guard covers *only*
            # the new uppercase group/trap positions, not legacy references.
            imported = {symbol for symbols in imports.values() for symbol in symbols}
            for (name, definition), token in self._vendor_local_refs.items():
                obj = objects.get(name)
                if (
                    obj is None
                    or obj.object_type != definition
                    or name in types
                    or name in imported
                    or name in duplicate_objects
                ):
                    from trishul_smi.parser.diagnostics import build_token_error

                    raise build_token_error(
                        name,
                        line=token.line,
                        column=token.column,
                        source=self._source,
                        dialect=self._dialect,
                        expected=(f"unique local {definition} reference",),
                        hint=f"This reference requires one exact local {definition} declaration.",
                    )

        # The language is the grammar dialect actually used to parse the
        # source (issue #41). SmiParser._detect_dialect already recognises
        # SMIv2-only construct keywords for import-free root modules, so the
        # old import-marker-only inference would mislabel them as SMIv1.
        language = "SMIv2" if self._dialect == "smiv2" else "SMIv1"

        return MibModule(
            name=module_name,
            language=language,  # type: ignore[arg-type]
            imports=imports,
            objects=objects,
            types=types,
            notifications=notifications,
            organization=organization,
            contactinfo=contactinfo,
            lastupdated=lastupdated,
            revisions=revisions,
            description=description,
            warnings=list(self.warnings),
            referenced_symbols=list(self._referenced_symbols),
        )

    def module_name(self, children: list[Any]) -> str:
        return str(children[0])

    # ------------------------------------------------------------------
    # Imports
    # ------------------------------------------------------------------

    def imports(self, children: list[Any]) -> dict[str, Any]:
        """Merge repeated ``IMPORTS ... FROM P`` clauses union-style.

        ASN.1 permits the same provider module in several clauses:

            IMPORTS
                A FROM P
                B FROM P
                ;

        The old ``dict.update`` merge was last-wins and silently dropped
        ``A``, blinding the linter and the ``--fix`` machinery (issue #37).
        Symbols are now appended in source order, deduplicated per provider,
        with one entry per provider module.
        """
        result: dict[str, list[str]] = {}
        for clause in children:
            if not isinstance(clause, dict):
                continue
            for module, symbols in clause.items():
                merged = result.setdefault(module, [])
                for symbol in symbols:
                    if symbol not in merged:
                        merged.append(symbol)
        return {"__imports__": result}

    def import_clause(self, children: list[Any]) -> dict[str, list[str]]:
        return {str(children[1]): children[0]}

    def symbol_list(self, children: list[Any]) -> list[str]:
        return [str(c) for c in children]

    def symbol(self, children: list[Any]) -> str:
        return str(children[0])

    def import_symbol(self, children: list[Any]) -> str:
        return str(children[0])

    def integer_import_symbol(self, _: list[Any]) -> str:
        return "INTEGER"

    def octet_string_import_symbol(self, _: list[Any]) -> str:
        return "OCTET STRING"

    def object_identifier_import_symbol(self, _: list[Any]) -> str:
        return "OBJECT IDENTIFIER"

    def bits_import_symbol(self, _: list[Any]) -> str:
        return "BITS"

    def null_import_symbol(self, _: list[Any]) -> str:
        return "NULL"

    def module_ref(self, children: list[Any]) -> str:
        return str(children[0])

    # ------------------------------------------------------------------
    # MODULE-IDENTITY
    # ------------------------------------------------------------------

    def module_identity_assignment(self, children: list[Any]) -> list[Any]:
        name = self._validate_descriptor(children[0], kind="MODULE-IDENTITY descriptor")
        oid_str, oid_path, oid_parent = _resolve_oid(self._oid(children), self.warnings)
        # QUOTED_STRING positional order: LAST-UPDATED[0], ORGANIZATION[1],
        # CONTACT-INFO[2], DESCRIPTION[3]
        quoted = [c for c in children if isinstance(c, Token) and c.type == "QUOTED_STRING"]
        description = _unquote(quoted[3]) if len(quoted) > 3 else None
        obj = MibObject(
            name=name,
            oid=oid_str,
            oid_path=oid_path,
            object_type="MODULE-IDENTITY",
            oid_parent=oid_parent,
            description=description,
        )
        result: list[Any] = [obj]
        if len(quoted) > 0:
            result.append(_LastUpdatedInfo(_unquote(quoted[0])))
        if len(quoted) > 1:
            result.append(_OrganizationInfo(_unquote(quoted[1])))
        if len(quoted) > 2:
            result.append(_ContactInfo(_unquote(quoted[2])))
        result.extend(c for c in children if isinstance(c, _RevisionInfo))
        return result

    # ------------------------------------------------------------------
    # OBJECT-IDENTITY
    # ------------------------------------------------------------------

    def object_identity_assignment(self, children: list[Any]) -> MibObject:
        name = self._validate_descriptor(children[0], kind="OBJECT-IDENTITY descriptor")
        oid_str, oid_path, oid_parent = _resolve_oid(self._oid(children), self.warnings)
        return MibObject(
            name=name,
            oid=oid_str,
            oid_path=oid_path,
            object_type="OBJECT-IDENTITY",
            status=self._status(children),
            description=self._description(children),
            oid_parent=oid_parent,
        )

    # ------------------------------------------------------------------
    # OBJECT-TYPE
    # ------------------------------------------------------------------

    def object_type_assignment(self, children: list[Any]) -> MibObject:
        name = self._validate_descriptor(children[0], kind="OBJECT-TYPE descriptor")
        oid = syntax = access = status = description = index = augments = units = None
        # Keep the first wrapper itself, not its (possibly empty) payload.
        # OBJECT-TYPE is common and the optional clauses need only one scan.
        for child in children:
            if child is None:  # Lark placeholder for an absent optional clause.
                continue
            if syntax is None and isinstance(child, _SyntaxInfo):
                syntax = child
            if access is None and isinstance(child, _AccessInfo):
                access = child
            if status is None and isinstance(child, _StatusInfo):
                status = child
            if description is None and isinstance(child, _DescriptionInfo):
                description = child
            if index is None and isinstance(child, _IndexInfo):
                index = child
            if augments is None and isinstance(child, _AugmentsInfo):
                augments = child
            if units is None and isinstance(child, _UnitsInfo):
                units = child
            if oid is None and isinstance(child, list) and child and isinstance(child[0], Tree):
                oid = child
        oid_str, oid_path, oid_parent = _resolve_oid(oid or [], self.warnings)
        constraint = syntax.constraint if syntax is not None else None
        return MibObject(
            name=name,
            oid=oid_str,
            oid_path=oid_path,
            object_type="OBJECT-TYPE",
            syntax=syntax.value if syntax is not None else None,
            max_access=access.value if access is not None else None,
            status=status.value if status is not None else None,
            description=description.value if description is not None else None,
            index=index.columns if index is not None else None,
            augments=augments.row if augments is not None else None,
            oid_parent=oid_parent,
            constraints=constraint.to_dict() if constraint else None,
            units=units.value if units is not None else None,
        )

    # ------------------------------------------------------------------
    # NOTIFICATION-TYPE
    # ------------------------------------------------------------------

    def _vendor_descriptor(
        self, tok: Any, *, kind: str, subject: str = "notification descriptor"
    ) -> str:
        if (
            isinstance(tok, Token)
            and tok.type == "UPPER_ID"
            and str(tok) in _RESERVED_VENDOR_DESCRIPTORS
        ):
            from trishul_smi.parser.diagnostics import build_token_error

            raise build_token_error(
                str(tok),
                line=tok.line,
                column=tok.column,
                source=self._source,
                dialect=self._dialect,
                expected=(f"non-reserved {subject}",),
                hint=f"Use a non-reserved {subject} (ASN.1 / RFC 2578 section 3.7).",
            )
        return self._validate_descriptor(tok, kind=kind)

    def uppercase_notification_member(self, children: list[Any]) -> str:
        return self._vendor_descriptor(children[0], kind="notification member reference")

    def _local_vendor_ref(self, token: Token, *, kind: str, definition: str) -> str:
        name = self._vendor_descriptor(token, kind=kind, subject=kind)
        if name.endswith("-"):
            self._invalid_vendor_token(token)
        if self._first_vendor_ref is None:
            self._first_vendor_ref = token
        self._vendor_local_refs.setdefault((name, definition), token)
        return name

    def _invalid_vendor_token(self, token: Token) -> None:
        from trishul_smi.parser.diagnostics import build_token_error

        raise build_token_error(
            str(token),
            line=token.line,
            column=token.column,
            source=self._source,
            dialect=self._dialect,
            expected=("complete separated vendor reference",),
            hint="Separate keywords from references; remove any terminal hyphen.",
        )

    def _check_vendor_clause(self, descriptor: Token, *, trap_enterprise: Token | None) -> None:
        """The Earley lexer can otherwise split adjoining keywords into valid literals."""
        token = self._first_vendor_ref
        if token is None:
            return
        self._first_vendor_ref = None
        # Only inspect the statement head up to the first newly accepted reference,
        # once per affected statement. ASN.1 comments also separate tokens.
        from trishul_smi.parser.smi_parser import _mask_quotes_and_comments

        prefix = _mask_quotes_and_comments(self._source[descriptor.end_pos : token.start_pos])
        if trap_enterprise is None:
            if not re.match(r"\s+OBJECT-GROUP\s+OBJECTS\s*\{", prefix):
                self._invalid_vendor_token(token)
        else:
            head = re.match(r"\s+TRAP-TYPE\s+ENTERPRISE\s+", prefix)
            if head is None:
                self._invalid_vendor_token(token)
            elif token.start_pos != trap_enterprise.start_pos:
                # The first uppercase token is in VARIABLES, after a lower/numeric
                # enterprise. Do not reinterpret a glued name as two tokens.
                rest = prefix[head.end() :]
                after = rest[len(trap_enterprise) :]
                if not rest.startswith(trap_enterprise) or not re.match(
                    r"\s+VARIABLES\s*\{", after
                ):
                    self._invalid_vendor_token(token)
            # When the enterprise itself is uppercase, the following keyword (if
            # any) must also be separated. A punctuation-only ::= needs no gap.
            elif trap_enterprise.end_pos is not None:
                end = trap_enterprise.end_pos
                if not (
                    self._source[end : end + 1].isspace()
                    or self._source.startswith(("--", "::="), end)
                ):
                    self._invalid_vendor_token(token)

    def vendor_group_member(self, children: list[Any]) -> str:
        return self._local_vendor_ref(
            children[0], kind="OBJECT-GROUP member reference", definition="OBJECT-TYPE"
        )

    def vendor_trap_member(self, children: list[Any]) -> str:
        return self._local_vendor_ref(
            children[0], kind="TRAP VARIABLES member reference", definition="OBJECT-TYPE"
        )

    def vendor_trap_enterprise(self, children: list[Any]) -> Token:
        token: Token = children[0]
        self._local_vendor_ref(
            token, kind="TRAP ENTERPRISE reference", definition="OBJECT IDENTIFIER"
        )
        return token

    def notification_type_assignment(self, children: list[Any]) -> MibObject:
        name = self._vendor_descriptor(children[0], kind="NOTIFICATION-TYPE descriptor")
        oid_str, oid_path, oid_parent = _resolve_oid(self._oid(children), self.warnings)
        return MibObject(
            name=name,
            oid=oid_str,
            oid_path=oid_path,
            object_type="NOTIFICATION-TYPE",
            status=self._status(children),
            description=self._description(children),
            oid_parent=oid_parent,
            members=self._members(children),
        )

    # ------------------------------------------------------------------
    # TEXTUAL-CONVENTION
    # ------------------------------------------------------------------

    def textual_convention_assignment(self, children: list[Any]) -> MibType:
        name = str(children[0])
        display_hint = next((c.value for c in children if isinstance(c, _DisplayHintInfo)), None)
        # Constraint may be a direct child (integer_enum via constraint rule) or
        # embedded in _SyntaxInfo (size_constraint on OCTET STRING / named_type).
        constraint: _ConstraintInfo | None = next(
            (c for c in children if isinstance(c, _ConstraintInfo)), None
        )
        if constraint is None:
            syntax_node = next((c for c in children if isinstance(c, _SyntaxInfo)), None)
            if syntax_node is not None:
                constraint = syntax_node.constraint
        return MibType(
            name=name,
            base_type=self._syntax(children) or "",
            description=self._description(children),
            display_hint=display_hint,
            status=self._status(children),
            constraints=constraint.to_dict() if constraint else None,
            is_textual_convention=True,
        )

    # ------------------------------------------------------------------
    # Type / Value assignments
    # ------------------------------------------------------------------

    def type_assignment(self, children: list[Any]) -> MibType:
        name = str(children[0])
        syntax_node = next((c for c in children if isinstance(c, _SyntaxInfo)), None)
        return MibType(
            name=name,
            base_type=syntax_node.value if syntax_node is not None else "",
            constraints=syntax_node.constraint.to_dict()
            if syntax_node is not None and syntax_node.constraint is not None
            else None,
        )

    def value_assignment(self, children: list[Any]) -> MibObject | None:
        oid_list = self._oid(children)
        if oid_list:
            name = self._validate_descriptor(children[0], kind="OBJECT IDENTIFIER descriptor")
            oid_str, oid_path, oid_parent = _resolve_oid(oid_list, self.warnings)
            return MibObject(
                name=name,
                oid=oid_str,
                oid_path=oid_path,
                object_type="OBJECT IDENTIFIER",
                oid_parent=oid_parent,
            )
        return None

    # ------------------------------------------------------------------
    # GROUP / COMPLIANCE / CAPABILITIES
    # ------------------------------------------------------------------

    def object_group_assignment(self, children: list[Any]) -> MibObject:
        self._check_vendor_clause(children[0], trap_enterprise=None)
        obj = self._simple_oid_object(children, "OBJECT-GROUP")
        obj.members = self._members(children)
        return obj

    def notification_group_assignment(self, children: list[Any]) -> MibObject:
        obj = self._simple_oid_object(children, "NOTIFICATION-GROUP")
        obj.members = self._members(children)
        return obj

    def module_compliance_assignment(self, children: list[Any]) -> MibObject:
        obj = self._simple_oid_object(children, "MODULE-COMPLIANCE")
        # Flatten items from compliance_module lists into a single sequence.
        flat: list[Any] = []
        for c in children:
            if isinstance(c, list):
                flat.extend(c)
            else:
                flat.append(c)
        seen: set[str] = {obj.name}  # exclude the object's own name
        groups: list[str] = []
        for c in flat:
            if isinstance(c, _MembersInfo):
                for name in c.names:
                    if name not in seen:
                        seen.add(name)
                        groups.append(name)
            elif isinstance(c, _ComplianceGroupInfo) and c.name not in seen:
                seen.add(c.name)
                groups.append(c.name)
        obj.members = groups or None
        return obj

    def agent_capabilities_assignment(self, children: list[Any]) -> MibObject:
        return self._simple_oid_object(children, "AGENT-CAPABILITIES")

    def trap_type_assignment(self, children: list[Any]) -> MibObject:
        name = str(children[0])
        # Child order is fixed by the grammar rule: [name, enterprise,
        # optional VARIABLES/DESCRIPTION/REFERENCE clauses..., trap number].
        # Read the two required positions, never search for the next NUMBER:
        # a distinct uppercase enterprise is not the trailing trap number.
        self._check_vendor_clause(children[0], trap_enterprise=children[1])
        enterprise = str(children[1])
        number = str(children[-1])
        trap_num = int(number)
        # RFC 2576 §3.1 / RFC 3584 §3.1: enterprise-specific SMIv1 traps map
        # to <enterprise>.0.<trap_number>; standard traps under snmpTraps do
        # not insert the 0 sub-identifier.
        if enterprise == "snmpTraps":
            oid_str = number
            oid_path = [trap_num]
        else:
            oid_str = f"0.{number}"
            oid_path = [0, trap_num]
        return MibObject(
            name=name,
            oid=oid_str,
            oid_path=oid_path,
            object_type="TRAP-TYPE",
            enterprise=enterprise,
            trap_number=trap_num,
            oid_parent=enterprise,
            description=self._description(children),
            members=self._members(children),
        )

    def assignment(self, children: list[Any]) -> Any:
        return children[0] if children else None

    # ------------------------------------------------------------------
    # Clause wrappers — typed info objects
    # ------------------------------------------------------------------

    def description_clause(self, children: list[Any]) -> _DescriptionInfo:
        return _DescriptionInfo(_unquote(children[0]))

    def max_access_clause(self, children: list[Any]) -> _AccessInfo:
        info = next((c for c in children if isinstance(c, _AccessInfo)), None)
        return info if info is not None else _AccessInfo(str(children[0]))

    def index_clause(self, children: list[Any]) -> Any:
        return children[0] if children else None

    def index_part(self, children: list[Any]) -> _IndexInfo:
        info = next((c for c in children if isinstance(c, _IndexInfo)), None)
        return info if info is not None else _IndexInfo([])

    def index_list(self, children: list[Any]) -> _IndexInfo:
        return _IndexInfo(self._clause_names(children, clause="INDEX"))

    def index_item(self, children: list[Any]) -> str:
        last = children[-1]
        return last.value if isinstance(last, _SyntaxInfo) else str(last)

    def augments_part(self, children: list[Any]) -> _AugmentsInfo:
        return _AugmentsInfo(str(children[0]))

    def revision(self, children: list[Any]) -> _RevisionInfo:
        quoted = [c for c in children if isinstance(c, Token) and c.type == "QUOTED_STRING"]
        date = _unquote(quoted[0]) if quoted else ""
        desc = _unquote(quoted[1]) if len(quoted) > 1 else ""
        return _RevisionInfo(date=date, description=desc)

    def compliance_module(self, children: list[Any]) -> list[Any]:
        for c in children:
            if isinstance(c, Token) and c.type == "LOWER_ID":
                self._record_ref(str(c))
        # Pass through _MembersInfo (from mandatory_groups) and _ComplianceGroupInfo
        # (from compliance_group) — never raw str (which includes module_ref).
        return [c for c in children if isinstance(c, (_MembersInfo, _ComplianceGroupInfo))]

    def mandatory_groups(self, children: list[Any]) -> _MembersInfo:
        names = next((c for c in children if isinstance(c, list)), [])
        return _MembersInfo(names)

    def compliance_item(self, children: list[Any]) -> Any:
        return children[0] if children else None

    def compliance_group(self, children: list[Any]) -> _ComplianceGroupInfo:
        return _ComplianceGroupInfo(str(children[0]))

    def compliance_object(self, children: list[Any]) -> None:
        if children:
            self._record_ref(str(children[0]))
        for c in children[1:]:
            if isinstance(c, _SyntaxInfo):
                self._record_syntax_ref(c)
        return None

    def capabilities_module(self, children: list[Any]) -> None:
        for c in children:
            if isinstance(c, str):
                self._record_ref(c)
            elif isinstance(c, list):
                for name in c:
                    if isinstance(name, str):
                        self._record_ref(name)
        return None

    def variation(self, children: list[Any]) -> None:
        if children:
            self._record_ref(str(children[0]))
        for c in children[1:]:
            if isinstance(c, _SyntaxInfo):
                self._record_syntax_ref(c)
        return None

    def trap_variables_clause(self, children: list[Any]) -> _MembersInfo:
        return _MembersInfo(children[0] if children else [])

    def units_clause(self, children: list[Any]) -> _UnitsInfo:
        return _UnitsInfo(_unquote(children[0]))

    def reference_clause(self, _: list[Any]) -> None:
        return None

    def display_hint_clause(self, children: list[Any]) -> _DisplayHintInfo:
        return _DisplayHintInfo(_unquote(children[0]))

    def defval_clause(self, _: list[Any]) -> None:
        return None

    def defval_value(self, children: list[Any]) -> None:
        if len(children) == 1 and isinstance(children[0], Token) and children[0].type == "LOWER_ID":
            self._record_ref(str(children[0]))
        return None

    def bits_value(self, children: list[Any]) -> None:
        if children:
            self._record_ref(str(children[0]))
        return None

    def objects_clause(self, children: list[Any]) -> _MembersInfo:
        return _MembersInfo(self._clause_names(children, clause="OBJECTS"))

    def _clause_names(self, children: list[Any], *, clause: str) -> list[str]:
        comma = next((c for c in children if isinstance(c, _TrailingCommaInfo)), None)
        if comma is not None:
            if not self._permissive:
                from trishul_smi.parser.diagnostics import build_token_error

                raise build_token_error(
                    ",",
                    line=comma.line if isinstance(comma.line, int) else None,
                    column=comma.column,
                    source=self._source,
                    dialect=self._dialect,
                    expected=("'}'",),
                    hint=f"Remove the trailing comma in {clause}.",
                )
            self.warnings.append(
                f"line {comma.line}: trailing comma in {clause} — accepted in permissive mode"
            )
        return [str(c) for c in children if isinstance(c, str)]

    def scalar_value(self, _: list[Any]) -> None:
        return None

    def write_syntax_clause(self, children: list[Any]) -> _SyntaxInfo | None:
        return next((c for c in children if isinstance(c, _SyntaxInfo)), None)

    def min_access_clause(self, _: list[Any]) -> None:
        return None

    def access_clause(self, _: list[Any]) -> None:
        return None

    def creation_requires_clause(self, children: list[Any]) -> None:
        for c in children:
            if isinstance(c, list):
                for name in c:
                    if isinstance(name, str):
                        self._record_ref(name)
        return None

    def object_list(self, children: list[Any]) -> list[str]:
        return [str(c) for c in children]

    # ------------------------------------------------------------------
    # OID passthrough
    # ------------------------------------------------------------------

    def oid_value(self, children: list[Any]) -> list[Any]:
        return children

    def named_arc(self, children: list[Any]) -> Tree[Any]:
        self._validate_descriptor(children[0], kind="OID arc label")
        return Tree("named_arc", children)

    def name_arc(self, children: list[Any]) -> Tree[Any]:
        self._validate_descriptor(children[0], kind="OID reference")
        return Tree("name_arc", children)

    def number_arc(self, children: list[Any]) -> Tree[Any]:
        return Tree("number_arc", children)

    # ------------------------------------------------------------------
    # Syntax type rules — each returns _SyntaxInfo
    # ------------------------------------------------------------------

    def syntax_type(self, children: list[Any]) -> _SyntaxInfo:
        val = children[0] if children else ""
        return val if isinstance(val, _SyntaxInfo) else _SyntaxInfo(str(val))

    def integer_type(self, children: list[Any]) -> _SyntaxInfo:
        c = next((x for x in children if isinstance(x, _ConstraintInfo)), None)
        return _SyntaxInfo("INTEGER", constraint=c)

    def octet_string_type(self, children: list[Any]) -> _SyntaxInfo:
        c = next((x for x in children if isinstance(x, _ConstraintInfo)), None)
        # Lenient: a bare range like "OCTET STRING (0..30)" (non-standard but
        # common in vendor MIBs) is treated as a size constraint.
        if _is_bare_range(c):
            line = _token_line(children)
            self.warnings.append(
                f"line {line}: OCTET STRING range written without SIZE keyword "
                f"— treated as size constraint (non-standard)"
            )
        return _SyntaxInfo("OCTET STRING", constraint=_as_size(c))

    def oid_type(self, _: list[Any]) -> _SyntaxInfo:
        return _SyntaxInfo("OBJECT IDENTIFIER")

    def null_type(self, _: list[Any]) -> _SyntaxInfo:
        return _SyntaxInfo("NULL")

    def ip_address_type(self, _: list[Any]) -> _SyntaxInfo:
        return _SyntaxInfo("IpAddress")

    def counter32_type(self, children: list[Any]) -> _SyntaxInfo:
        c = next((x for x in children if isinstance(x, _ConstraintInfo)), None)
        return _SyntaxInfo("Counter32", constraint=c)

    def counter64_type(self, children: list[Any]) -> _SyntaxInfo:
        c = next((x for x in children if isinstance(x, _ConstraintInfo)), None)
        return _SyntaxInfo("Counter64", constraint=c)

    def gauge32_type(self, children: list[Any]) -> _SyntaxInfo:
        c = next((x for x in children if isinstance(x, _ConstraintInfo)), None)
        return _SyntaxInfo("Gauge32", constraint=c)

    def unsigned32_type(self, children: list[Any]) -> _SyntaxInfo:
        c = next((x for x in children if isinstance(x, _ConstraintInfo)), None)
        return _SyntaxInfo("Unsigned32", constraint=c)

    def timeticks_type(self, children: list[Any]) -> _SyntaxInfo:
        c = next((x for x in children if isinstance(x, _ConstraintInfo)), None)
        return _SyntaxInfo("TimeTicks", constraint=c)

    def opaque_type(self, children: list[Any]) -> _SyntaxInfo:
        c = next((x for x in children if isinstance(x, _ConstraintInfo)), None)
        # Lenient: a bare range like "Opaque (0..30)" is treated as a size
        # constraint, matching OCTET STRING handling.
        if _is_bare_range(c):
            line = _token_line(children)
            self.warnings.append(
                f"line {line}: Opaque range written without SIZE keyword "
                f"— treated as size constraint (non-standard)"
            )
        return _SyntaxInfo("Opaque", constraint=_as_size(c))

    def integer32_type(self, children: list[Any]) -> _SyntaxInfo:
        c = next((x for x in children if isinstance(x, _ConstraintInfo)), None)
        return _SyntaxInfo("Integer32", constraint=c)

    def network_address_type(self, _: list[Any]) -> _SyntaxInfo:
        return _SyntaxInfo("NetworkAddress")

    def counter_type(self, children: list[Any]) -> _SyntaxInfo:
        c = next((x for x in children if isinstance(x, _ConstraintInfo)), None)
        return _SyntaxInfo("Counter", constraint=c)

    def gauge_type(self, children: list[Any]) -> _SyntaxInfo:
        c = next((x for x in children if isinstance(x, _ConstraintInfo)), None)
        return _SyntaxInfo("Gauge", constraint=c)

    def bits_type(self, children: list[Any]) -> _SyntaxInfo:
        c = next((x for x in children if isinstance(x, _ConstraintInfo)), None)
        return _SyntaxInfo("BITS", constraint=c)

    def bit_string_type(self, children: list[Any]) -> _SyntaxInfo:
        # Non-standard ASN.1 spelling "BIT STRING { ... }" used in place of the
        # SMIv2 "BITS { ... }". Accepted leniently as an alias.
        line = _token_line(children)
        self.warnings.append(
            f"line {line}: 'BIT STRING {{ ... }}' used instead of "
            f"'BITS {{ ... }}' — accepted as alias (non-standard)"
        )
        c = next((x for x in children if isinstance(x, _ConstraintInfo)), None)
        return _SyntaxInfo("BITS", constraint=c)

    def sequence_type(self, children: list[Any]) -> _SyntaxInfo:
        tc = next((c for c in children if isinstance(c, _TrailingCommaInfo)), None)
        if tc is not None:
            if not self._permissive:
                from trishul_smi.parser.diagnostics import build_sequence_trailing_comma_error

                raise build_sequence_trailing_comma_error(
                    line=tc.line if isinstance(tc.line, int) else None,
                    column=tc.column,
                    source=self._source,
                    dialect=self._dialect,
                )
            self.warnings.append(
                f"line {tc.line}: trailing comma in SEQUENCE definition "
                f"— accepted in permissive mode"
            )
        return _SyntaxInfo("SEQUENCE")

    def sequence_field(self, children: list[Any]) -> None:
        info = next((c for c in children if isinstance(c, _SyntaxInfo)), None)
        self._record_syntax_ref(info)
        return None

    def sequence_field_bits(self, _: list[Any]) -> None:
        self._record_ref("BITS")
        return None

    def anonymous_sequence_field(self, children: list[Any]) -> None:
        info = next((c for c in children if isinstance(c, _SyntaxInfo)), None)
        self._record_syntax_ref(info)
        return None

    def choice_type(self, _: list[Any]) -> _SyntaxInfo:
        return _SyntaxInfo("CHOICE")

    def choice_field(self, children: list[Any]) -> None:
        info = next((c for c in children if isinstance(c, _SyntaxInfo)), None)
        self._record_syntax_ref(info)
        return None

    def named_type(self, children: list[Any]) -> _SyntaxInfo:
        c = next((x for x in children if isinstance(x, _ConstraintInfo)), None)
        return _SyntaxInfo(str(children[0]), constraint=c)

    def sequence_of_type(self, children: list[Any]) -> _SyntaxInfo:
        constraint = next((x for x in children if isinstance(x, _ConstraintInfo)), None)
        member_type = next(
            (
                str(child)
                for child in children
                if child is not None and not isinstance(child, _ConstraintInfo)
            ),
            "",
        )
        return _SyntaxInfo(f"SEQUENCE OF {member_type}", constraint=constraint)

    def tagged_type(self, children: list[Any]) -> _SyntaxInfo:
        info = next((child for child in children if isinstance(child, _SyntaxInfo)), None)
        return info if info is not None else _SyntaxInfo("")

    def tag(self, _: list[Any]) -> None:
        return None

    def tag_class(self, _: list[Any]) -> None:
        return None

    def tag_mode(self, _: list[Any]) -> None:
        return None

    def status_value(self, children: list[Any]) -> _StatusInfo:
        return _StatusInfo(str(children[0]))

    def smiv1_status_value(self, children: list[Any]) -> _StatusInfo:
        return _StatusInfo(str(children[0]))

    def access_value(self, children: list[Any]) -> _AccessInfo:
        return _AccessInfo(str(children[0]))

    def syntax_clause(self, children: list[Any]) -> _SyntaxInfo | None:
        return next((c for c in children if isinstance(c, _SyntaxInfo)), None)

    # ------------------------------------------------------------------
    # Constraint handlers
    # ------------------------------------------------------------------

    def constraint(self, children: list[Any]) -> _ConstraintInfo:
        # child is either a list-of-ranges (from range_items) or _ConstraintInfo (from integer_enum)
        for child in children:
            if isinstance(child, _ConstraintInfo):
                return child
            if isinstance(child, list):
                # list of [low, high] pairs from range_items
                if len(child) == 1:
                    return _ConstraintInfo(kind="range", data=child)
                return _ConstraintInfo(
                    kind="union", data=[_ConstraintInfo(kind="range", data=[r]) for r in child]
                )
        return _ConstraintInfo(kind="range", data=[])

    def size_constraint(self, children: list[Any]) -> _ConstraintInfo:
        for child in children:
            if isinstance(child, list):
                if len(child) == 1:
                    return _ConstraintInfo(kind="size", data=child)
                return _ConstraintInfo(
                    kind="union", data=[_ConstraintInfo(kind="size", data=[r]) for r in child]
                )
        return _ConstraintInfo(kind="size", data=[])

    def range_items(self, children: list[Any]) -> list[list[int | str]]:
        return [c for c in children if isinstance(c, list)]

    def range(self, children: list[Any]) -> list[int | str]:
        # range_bound ".." range_bound → [low, high]
        return [children[0], children[1]]

    def single_value(self, children: list[Any]) -> list[int | str]:
        # single range_bound → [val, val]
        return [children[0], children[0]]

    def signed_number(self, children: list[Any]) -> str:
        return str(children[0])

    def range_bound(self, children: list[Any]) -> int | str:
        val = str(children[0])
        if val in ("MIN", "MAX"):
            return val
        if val.startswith("'") and val[-1:].upper() == "H":
            hex_digits = val[1:-2]
            if not hex_digits:
                self.warnings.append("empty hex literal ''H in range bound")
                return val
            return int(hex_digits, 16)
        try:
            return int(val)
        except ValueError:
            return val

    def _validate_descriptor(self, tok: Any, *, kind: str) -> str:
        name = str(tok)
        if isinstance(tok, Token) and tok.type == "UPPER_ID":
            if not self._permissive:
                from trishul_smi.parser.diagnostics import build_uppercase_descriptor_error

                raise build_uppercase_descriptor_error(
                    name,
                    line=tok.line,
                    column=tok.column,
                    source=self._source,
                    dialect=self._dialect,
                )
            line = tok.line if tok.line is not None else "?"
            self.warnings.append(
                f"line {line}: {kind} {name!r} starts with an uppercase "
                f"letter (RFC 2578 §3.1) — accepted in permissive mode"
            )
        return name

    def _validate_enum_label(self, label_tok: Any, *, kind: str) -> str:
        label = str(label_tok)
        if isinstance(label_tok, Token) and label_tok.type == "UPPER_ID":
            if not self._permissive:
                from trishul_smi.parser.diagnostics import build_uppercase_label_error

                raise build_uppercase_label_error(
                    label,
                    line=label_tok.line,
                    column=label_tok.column,
                    source=self._source,
                    dialect=self._dialect,
                )
            line = label_tok.line if label_tok.line is not None else "?"
            self.warnings.append(
                f"line {line}: {kind} label {label!r} starts with an uppercase "
                f"letter (RFC 2578 §7.1.4) — accepted in permissive mode"
            )
        if isinstance(label_tok, Token) and label.endswith("-"):
            if not self._permissive:
                from trishul_smi.parser.diagnostics import build_token_error

                raise build_token_error(
                    label,
                    line=label_tok.line,
                    column=label_tok.column,
                    source=self._source,
                    dialect=self._dialect,
                    expected=("identifier ending in a letter or digit",),
                    hint=f"Remove the trailing hyphen from {kind} label {label!r}.",
                )
            line = label_tok.line if label_tok.line is not None else "?"
            self.warnings.append(
                f"line {line}: {kind} label {label!r} has a trailing hyphen "
                "— accepted in permissive mode"
            )
        return label

    def trailing_comma(self, children: list[Any]) -> _TrailingCommaInfo:
        tok = children[0] if children and isinstance(children[0], Token) else None
        return _TrailingCommaInfo(
            line=tok.line if tok is not None and tok.line is not None else "?",
            column=tok.column if tok is not None else None,
        )

    def integer_enum(self, children: list[Any]) -> _ConstraintInfo:
        items = next((c for c in children if isinstance(c, list)), [])
        return _ConstraintInfo(kind="enum", data=items)

    def enum_items(self, children: list[Any]) -> list[list[Any]]:
        if self._permissive:
            tc = next((c for c in children if isinstance(c, _TrailingCommaInfo)), None)
            if tc is not None:
                self.warnings.append(
                    f"line {tc.line}: trailing comma in INTEGER enumeration "
                    f"— accepted in permissive mode"
                )
        return [c for c in children if isinstance(c, list)]

    def enum_item(self, children: list[Any]) -> list[Any]:
        label = self._validate_enum_label(children[0], kind="named-number")
        return [label, int(str(children[1]))]

    def named_bits(self, children: list[Any]) -> _ConstraintInfo:
        if self._permissive:
            tc = next((c for c in children if isinstance(c, _TrailingCommaInfo)), None)
            if tc is not None:
                self.warnings.append(
                    f"line {tc.line}: trailing comma in BITS enumeration "
                    f"— accepted in permissive mode"
                )
        items = [c for c in children if isinstance(c, list)]
        return _ConstraintInfo(kind="bits", data=items)

    def named_bit(self, children: list[Any]) -> list[Any]:
        label = self._validate_enum_label(children[0], kind="named-bit")
        return [label, int(str(children[1]))]

    # ------------------------------------------------------------------
    # Private typed extractors
    # ------------------------------------------------------------------

    def _oid(self, children: list[Any]) -> list[Any]:
        for child in children:
            if isinstance(child, list) and child and isinstance(child[0], Tree):
                return child
        return []

    def _syntax(self, children: list[Any]) -> str | None:
        info = next((c for c in children if isinstance(c, _SyntaxInfo)), None)
        return info.value if info else None

    def _description(self, children: list[Any]) -> str | None:
        info = next((c for c in children if isinstance(c, _DescriptionInfo)), None)
        return info.value if info else None

    def _status(self, children: list[Any]) -> str | None:
        info = next((c for c in children if isinstance(c, _StatusInfo)), None)
        return info.value if info else None

    def _access(self, children: list[Any]) -> str | None:
        info = next((c for c in children if isinstance(c, _AccessInfo)), None)
        return info.value if info else None

    def _members(self, children: list[Any]) -> list[str] | None:
        """Extract member list from children: _MembersInfo (from objects_clause /
        trap_variables_clause) or a plain list[str] (from inline object_list in
        the NOTIFICATION-GROUP grammar rule)."""
        mi = next((c for c in children if isinstance(c, _MembersInfo)), None)
        if mi is not None:
            return mi.names or None
        # object_list returns list[str]; OID components are non-str — check first element
        plain = next(
            (c for c in children if isinstance(c, list) and (not c or isinstance(c[0], str))),
            None,
        )
        return plain or None

    def _simple_oid_object(self, children: list[Any], object_type: str) -> MibObject:
        name = str(children[0])
        oid_str, oid_path, oid_parent = _resolve_oid(self._oid(children), self.warnings)
        return MibObject(
            name=name,
            oid=oid_str,
            oid_path=oid_path,
            object_type=object_type,
            oid_parent=oid_parent,
            status=self._status(children),
            description=self._description(children),
        )
