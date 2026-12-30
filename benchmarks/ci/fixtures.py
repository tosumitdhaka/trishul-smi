"""Deterministically reconstruct the two byte-pinned synthetic MIB inputs."""

import hashlib
from pathlib import Path


def sources():
    base = """BENCHSMALL000-MIB DEFINITIONS ::= BEGIN
IMPORTS OBJECT-TYPE, NOTIFICATION-TYPE FROM SNMPv2-SMI TEXTUAL-CONVENTION FROM SNMPv2-TC;
benchRoot OBJECT IDENTIFIER ::= { iso 3 6 1 4 1 55555 1 }
"""
    for i in range(2):
        base += (
            f"BenchType{i} ::= TEXTUAL-CONVENTION\n STATUS current\n"
            ' DESCRIPTION "Fixture data."\n SYNTAX INTEGER (0..1000)\n'
        )
    enum = """ENUMBENCH-MIB DEFINITIONS ::= BEGIN
IMPORTS OBJECT-TYPE FROM SNMPv2-SMI TEXTUAL-CONVENTION FROM SNMPv2-TC;
enumRoot OBJECT IDENTIFIER ::= { iso 3 6 1 4 1 55558 1 }
PortState ::= TEXTUAL-CONVENTION
 STATUS current
 DESCRIPTION "Port state."
 SYNTAX INTEGER { up(1), down(2), testing(3) }
AdminState ::= TEXTUAL-CONVENTION
 STATUS current
 DESCRIPTION "Administrative state."
 SYNTAX INTEGER { enabled(1), disabled(2) }
"""

    def obj(name, syntax, desc, parent, value):
        # Historical fixture has one space before the description's newline.
        return (
            f"{name} OBJECT-TYPE\n SYNTAX {syntax}\n MAX-ACCESS read-only\n STATUS current\n"
            f' DESCRIPTION "{desc}" \n ::= {{ {parent} {value} }}\n'
        )

    for i in range(25):
        base += obj(
            f"benchObj{i}",
            f"BenchType{i % 2}",
            "Deterministic synthetic object, same source in both versions.",
            "benchRoot",
            i + 1,
        )
    base += (
        "benchNotify NOTIFICATION-TYPE\n OBJECTS { benchObj0 }\n STATUS current\n"
        ' DESCRIPTION "Deterministic synthetic notification."\n ::= { benchRoot 26 }\nEND\n'
    )
    for i in range(512):
        enum += obj(
            f"enumObj{i:03d}",
            ("PortState", "AdminState")[i % 2],
            "Deterministic enum-rich fixture; no external source.",
            "enumRoot",
            i + 1,
        )
    return {"tiny": base.encode(), "enum": (enum + "END\n").encode()}


def materialize(root: Path, lock):
    for key, raw in sources().items():
        spec = lock[key]
        if len(raw) != spec["bytes"] or hashlib.sha256(raw).hexdigest() != spec["sha256"]:
            raise ValueError("synthetic fixture hash mismatch")
        d = root / ("small" if key == "tiny" else "enum")
        d.mkdir(parents=True)
        (d / spec["path"]).write_bytes(raw)
