"""JSON output formatter.

Produces a single structured JSON file per MIB module containing all
parsed metadata: imports, objects, types, notifications.

Output file: {output_dir}/{ModuleName}.json
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

import orjson

from trishul_smi.models.mib_module import MibModule
from trishul_smi.models.mib_object import MibObject
from trishul_smi.models.mib_type import MibType
from trishul_smi.output.json_contract import derive_nodetypes, object_class, runtime_oid
from trishul_smi.output.json_ir import JsonArtifactMetadata, make_json_artifact_metadata

# Keep at most this many derived-type lookup results during one module emit.
# All-unique vendor type names must not add unbounded temporary memory.
_MAX_ENUM_LOOKUPS = 128

# Collapse multi-line integer arrays: [ \n  1,\n  3,\n  ... \n] → [1, 3, ...]
#
# SAFETY INVARIANT — this regex rewrites the SERIALIZED bytes, so it may only
# fire on structural JSON, never inside a string value. It is safe because:
#   * orjson (OPT_INDENT_2) escapes every control character inside string
#     values — a literal newline becomes the two bytes b"\\n" — so the byte
#     sequence b"[\n" (open bracket + LF) cannot appear inside a string.
#   * _norm_desc additionally collapses whitespace in MIB description text
#     before serialisation, so description content never carries a raw LF
#     next to a bracket.
#   * The pattern is anchored on b"[\n" and accepts only lines of bare digit
#     runs, so it matches exactly the arrays orjson indents for numeric
#     fields (oid_path, index, constraints, members, ...). Non-numeric arrays
#     (e.g. string members) never match and are left untouched.
# If orjson's string-escaping ever changed to emit raw newlines inside
# strings, this rewrite would corrupt description text — that invariant is
# pinned by tests/test_json_fmt.py::TestCompactIntArrays.
_INT_ARRAY_RE = re.compile(rb"\[\n(?:[ \t]+-?\d+,\n)*[ \t]+-?\d+\n[ \t]*\]")

# SMIv2 revision dates: "200003060000Z" or "9912160000Z" → ISO 8601.
# Format: YYYYMMDDHHmmZ (12 chars, century present) or YYMMDDHHmmZ (11 chars).
_SMI_DATE_RE = re.compile(r"^(\d{4}|\d{2})(\d{2})(\d{2})\d{4}Z$")


def _norm_desc(text: str | None) -> str | None:
    """Normalize MIB description text: collapse whitespace into single spaces."""
    if text is None:
        return None
    normalized = " ".join(text.split())
    return normalized or None


def _smi_date_to_iso(smi_date: str | None) -> str | None:
    """Convert SMIv2 date string to ISO 8601 date (YYYY-MM-DD), or return as-is."""
    if not smi_date:
        return smi_date
    m = _SMI_DATE_RE.match(smi_date.strip())
    if not m:
        return smi_date
    year_raw, month, day = m.group(1), m.group(2), m.group(3)
    # Two-digit year: 0–49 → 2000s, 50–99 → 1900s (RFC 2578 convention)
    if len(year_raw) == 2:
        y = int(year_raw)
        year = str(2000 + y if y < 50 else 1900 + y)
    else:
        year = year_raw
    return f"{year}-{month}-{day}"


def _collapse_int_array(match: re.Match[bytes]) -> bytes:
    return b"[" + b" ".join(match.group(0)[2:-1].split()) + b"]"


def _compact_int_arrays(data: bytes) -> bytes:
    if b"[\n" not in data:
        return data
    return _INT_ARRAY_RE.sub(_collapse_int_array, data)


def _resolve_member(name: str, this_module: str, name_to_mod: dict[str, str]) -> dict[str, str]:
    mod = name_to_mod.get(name, this_module)
    return {"module": mod, "object": name}


_ENUM_KINDS = ("enum", "bits")


def _enum_map(constraints: dict[str, Any] | None) -> dict[str, int] | None:
    """Derive an ordered label→number mapping from enum/bits constraints.

    Inline INTEGER/BITS constraints are stored in ``MibObject.constraints``
    (kind ``"enum"``/``"bits"``, data as ``[label, number]`` pairs). Emitted
    as a separate additive ``enums`` field so consumers can render
    ``ifOperStatus = 1`` as ``up(1)`` without interpreting the raw
    constraints structure. Returns ``None`` when the constraint is not an
    enum/bits mapping (range/size/unions), keeping the field optional.
    """
    if not constraints:
        return None
    if constraints.get("kind") not in _ENUM_KINDS:
        return None
    result: dict[str, int] = {}
    for item in constraints.get("data") or []:
        if (
            isinstance(item, list)
            and len(item) == 2
            and isinstance(item[0], str)
            and isinstance(item[1], int)
        ):
            result[item[0]] = item[1]
    return result or None


def _resolve_tc_enums(
    syntax: str | None,
    module: MibModule,
    modules_by_name: Mapping[str, MibModule] | None = None,
    aliases: Mapping[str, str] | None = None,
    import_maps: dict[str, dict[str, str]] | None = None,
) -> dict[str, int] | None:
    """Resolve enum/bits constraints from a referenced TC or derived type (issue #44).

    Walks ``syntax`` through ``module.types`` and imported modules in
    ``modules_by_name`` (following chained type aliases and requested->declared
    module aliases with cycle protection). Returns the first non-empty enum
    mapping found, or ``None`` if the chain does not carry an enum/bits constraint.
    """
    if not syntax:
        return None
    sym = syntax.strip()
    if not sym or sym.upper().startswith("SEQUENCE OF "):
        return None

    visited: set[tuple[str, str]] = set()
    ctx: MibModule = module
    while sym:
        key = (ctx.name, sym)
        if key in visited:
            return None
        visited.add(key)

        typ = ctx.types.get(sym)
        if typ is None:
            if import_maps is not None:
                imp_map = import_maps.get(ctx.name)
                if imp_map is None:
                    imp_map = ctx.import_reverse_map()
                    import_maps[ctx.name] = imp_map
            else:
                imp_map = ctx.import_reverse_map()
            provider = imp_map.get(sym)
            if provider is None:
                return None
            if aliases:
                provider = aliases.get(provider, provider)
            provider = ctx.aliases.get(provider, provider)
            if modules_by_name is None:
                return None
            source = modules_by_name.get(provider)
            if source is None:
                return None
            ctx = source
            continue

        enums = _enum_map(typ.constraints)
        if enums is not None:
            return enums

        base = (typ.base_type or "").strip()
        if not base or base.upper().startswith("SEQUENCE OF "):
            return None
        sym = base

    return None


def _enterprise_ref(
    enterprise: str,
    this_module: str,
    name_to_mod: dict[str, str],
) -> dict[str, Any]:
    """Encode a TRAP-TYPE ENTERPRISE reference in the ``{module, object}`` shape.

    Symbolic enterprises are attributed to the module that defines them via
    the import reverse map (same convention as members). Numeric enterprises
    have no owning module, so ``module`` is ``None`` and ``object`` holds the
    numeric value.
    """
    if enterprise.isdigit():
        return {"module": None, "object": enterprise}
    return _resolve_member(enterprise, this_module, name_to_mod)


def _obj_dict(
    o: MibObject,
    no_texts: bool,
    nodetypes: dict[str, str] | None,
    name_to_mod: dict[str, str],
    module: MibModule,
    modules_by_name: Mapping[str, MibModule] | None = None,
    aliases: Mapping[str, str] | None = None,
    import_maps: dict[str, dict[str, str]] | None = None,
    enum_lookups: dict[str, dict[str, int] | None] | None = None,
) -> dict[str, Any]:
    module_name = module.name
    d: dict[str, Any] = {
        "oid_path": o.oid_path,
        "object_type": o.object_type,
        "class": object_class(o.object_type),
        "syntax": o.syntax,
        "max_access": o.max_access,
        "status": o.status,
        "index": o.index,
        "augments": o.augments,
    }
    oid = runtime_oid(o)
    if oid is not None:
        d["oid"] = oid
    if nodetypes is not None and o.object_type == "OBJECT-TYPE":
        d["nodetype"] = nodetypes.get(o.name, "scalar")
    if o.constraints is not None:
        d["constraints"] = o.constraints
    enums = _enum_map(o.constraints)
    if enums is None and o.object_type == "OBJECT-TYPE" and o.syntax:
        if enum_lookups is not None and o.syntax in enum_lookups:
            enums = enum_lookups[o.syntax]
        else:
            enums = _resolve_tc_enums(o.syntax, module, modules_by_name, aliases, import_maps)
            if enum_lookups is not None and len(enum_lookups) < _MAX_ENUM_LOOKUPS:
                enum_lookups[o.syntax] = enums
    if enums is not None:
        d["enums"] = enums
    if o.units is not None:
        d["units"] = o.units
    if o.members is not None:
        d["members"] = [_resolve_member(m, module_name, name_to_mod) for m in o.members]
    if o.enterprise is not None:
        d["enterprise"] = _enterprise_ref(o.enterprise, module_name, name_to_mod)
    if o.trap_number is not None:
        d["trap_number"] = o.trap_number
    if not no_texts:
        d["description"] = _norm_desc(o.description)
    return d


def _type_dict(t: MibType, no_texts: bool = False) -> dict[str, Any]:
    d: dict[str, Any] = {
        "class": "textualconvention" if t.is_textual_convention else "typeassignment",
        "base_type": t.base_type,
        "constraints": t.constraints,
        "display_hint": t.display_hint,
        "status": t.status,
    }
    enums = _enum_map(t.constraints)
    if enums is not None:
        d["enums"] = enums
    if not no_texts:
        d["description"] = _norm_desc(t.description)
    return d


class JsonFormatter:
    """Serialises a MibModule to indented JSON bytes."""

    FILE_SUFFIX = ".json"

    def __init__(
        self,
        no_texts: bool = False,
        artifact_metadata: JsonArtifactMetadata | None = None,
        *,
        modules_by_name: Mapping[str, MibModule] | None = None,
        aliases: Mapping[str, str] | None = None,
        permissive: bool = False,
        compact: bool = False,
    ) -> None:
        self._no_texts = no_texts
        self._artifact_metadata = artifact_metadata or make_json_artifact_metadata()
        self._modules_by_name = modules_by_name
        self._aliases = aliases
        self._permissive = permissive
        self._compact = compact
        self._import_maps: dict[str, dict[str, str]] = {}

    def format(self, module: MibModule) -> bytes:
        """Return UTF-8 JSON bytes for *module*."""
        no_texts = self._no_texts
        nodetypes = derive_nodetypes(module)
        artifact_metadata = self._artifact_metadata
        if self._modules_by_name is not None and self._modules_by_name.get(module.name) is module:
            import_maps = self._import_maps
            name_to_mod = import_maps.get(module.name)
            if name_to_mod is None:
                name_to_mod = module.import_reverse_map()
                import_maps[module.name] = name_to_mod
        else:
            name_to_mod = module.import_reverse_map()
            import_maps = {module.name: name_to_mod}

        # A TC may be local or imported; its owner is implicit in this single
        # synchronous format() call. Do not share mutable models across calls.
        enum_lookups: dict[str, dict[str, int] | None] = {}
        payload: dict[str, Any] = {
            "module": module.name,
            "language": module.language,
            "schema_version": artifact_metadata.schema_version,
            "producer_version": artifact_metadata.producer_version,
            "generated_by": artifact_metadata.generated_by,
            "generated_at": artifact_metadata.generated_at,
            "imports": module.imports,
            "objects": {
                k: _obj_dict(
                    v,
                    no_texts,
                    nodetypes,
                    name_to_mod,
                    module,
                    self._modules_by_name,
                    self._aliases,
                    import_maps,
                    enum_lookups,
                )
                for k, v in module.objects.items()
            },
            "types": {k: _type_dict(v, no_texts) for k, v in module.types.items()},
            "notifications": {
                k: _obj_dict(v, no_texts, None, name_to_mod, module)
                for k, v in module.notifications.items()
            },
        }

        meta: dict[str, Any] = {
            "lastupdated": _smi_date_to_iso(module.lastupdated),
            "revisions": [{"date": _smi_date_to_iso(r.get("date"))} for r in module.revisions],
        }
        if not no_texts:
            meta["organization"] = module.organization
            meta["contactinfo"] = module.contactinfo
            meta["description"] = _norm_desc(module.description)
            for rev_out, rev_in in zip(meta["revisions"], module.revisions, strict=True):
                rev_out["description"] = _norm_desc(rev_in.get("description"))
        payload["module_metadata"] = meta

        if self._permissive:
            payload["compile_mode"] = "permissive"
            parser_warnings = module.deterministic_parser_warnings()
            if parser_warnings:
                payload["warnings"] = parser_warnings

        if self._compact:
            return orjson.dumps(payload)
        data = orjson.dumps(payload, option=orjson.OPT_INDENT_2)
        # Compaction only needs the serialized bytes, not the per-object dictionaries.
        del payload
        return _compact_int_arrays(data)
