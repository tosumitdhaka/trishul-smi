from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class MibObject:
    """A single named object inside a MIB module (OBJECT-TYPE, MODULE-IDENTITY, etc.)."""

    name: str
    oid: str  # dotted-decimal string: "1.3.6.1.2.1.2.2.1.2"
    oid_path: list[int] = field(default_factory=list)
    object_type: str = ""  # "OBJECT-TYPE", "MODULE-IDENTITY", "NOTIFICATION-TYPE", ...
    syntax: str | None = None
    max_access: str | None = None
    status: str | None = None
    description: str | None = None
    index: list[str] | None = None  # columnar objects: INDEX { ... }
    augments: str | None = None  # columnar objects: AUGMENTS { <row> }
    oid_parent: str | None = None  # leading name arc before numeric arcs, e.g. "ifMIB"
    constraints: dict[str, Any] | None = None  # inline SYNTAX constraint (range/size/enum/bits)
    units: str | None = None  # SMIv2 UNITS clause (e.g. "bits/second"); SMIv1 has no equivalent
    members: list[str] | None = None  # OBJECTS/NOTIFICATIONS clause members (groups, notifications)
    enterprise: str | None = None  # TRAP-TYPE: ENTERPRISE ref (symbolic name or numeric value)
    trap_number: int | None = None  # TRAP-TYPE: assignment subidentifier (last OID arc)
