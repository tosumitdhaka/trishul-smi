"""Shared JSON output semantics.

These helpers define the runtime-visible JSON meaning of object classes and
nodetypes so that module JSON and sidecars stay aligned.
"""

from __future__ import annotations

from trishul_smi.models.mib_module import MibModule
from trishul_smi.models.mib_object import MibObject

OBJECT_TYPE_TO_CLASS: dict[str, str] = {
    "MODULE-IDENTITY": "moduleidentity",
    "OBJECT-IDENTITY": "objectidentity",
    "OBJECT-TYPE": "objecttype",
    "NOTIFICATION-TYPE": "notificationtype",
    "OBJECT IDENTIFIER": "objectidentifier",
    "OBJECT-GROUP": "objectgroup",
    "NOTIFICATION-GROUP": "notificationgroup",
    "MODULE-COMPLIANCE": "modulecompliance",
    "AGENT-CAPABILITIES": "agentcapabilities",
    "TRAP-TYPE": "traptype",
}


def object_class(object_type: str) -> str:
    """Return the JSON `class` value for an ASN.1 object type."""
    known = OBJECT_TYPE_TO_CLASS.get(object_type)
    return known if known is not None else object_type.lower().replace("-", "")


def runtime_oid(obj: MibObject) -> str | None:
    """Return the canonical runtime OID for *obj*, or ``None`` if unresolved.

    Runtime JSON treats ``oid_path`` as the authoritative OID representation.
    ``oid`` is emitted only when a fully resolved numeric dotted string can be
    derived from that path.
    """
    if obj.oid_parent is not None or not obj.oid_path:
        return None
    return ".".join(map(str, obj.oid_path))


def derive_nodetypes(module: MibModule) -> dict[str, str]:
    """Compute structural nodetype for every OBJECT-TYPE in the module."""
    name_to_role: dict[str, str] = {}
    oid_to_role: dict[tuple[int, ...], str] = {}

    for obj in module.objects.values():
        if obj.object_type != "OBJECT-TYPE":
            continue
        syntax = (obj.syntax or "").strip()
        role: str | None = None
        if syntax.upper().startswith("SEQUENCE OF"):
            role = "table"
        elif syntax and syntax in module.types:
            base = (module.types[syntax].base_type or "").upper()
            if base.startswith("SEQUENCE"):
                role = "row"
        if role is None:
            continue
        name_to_role[obj.name] = role
        if obj.oid_parent is None and obj.oid_path:
            oid_to_role[tuple(obj.oid_path)] = role

    if oid_to_role:
        for obj in module.objects.values():
            if obj.object_type != "OBJECT-TYPE" or obj.oid_parent is not None or not obj.oid_path:
                continue
            if obj.name not in name_to_role and oid_to_role.get(tuple(obj.oid_path[:-1])) == "row":
                name_to_role[obj.name] = "column"

    result: dict[str, str] = {}
    for name, obj in module.objects.items():
        if obj.object_type != "OBJECT-TYPE":
            continue
        result[name] = name_to_role.get(name, "scalar")
    return result
