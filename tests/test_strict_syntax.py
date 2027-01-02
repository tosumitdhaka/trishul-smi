"""Strict and permissive handling of vendor syntax in MIBs (#101)."""

from __future__ import annotations

from typing import Literal

import pytest

from tests.test_vendor_notification import _tracking_parser
from trishul_smi.errors import ParseError
from trishul_smi.parser.smi_parser import SmiParser


@pytest.mark.parametrize("dialect", ["smiv1", "smiv2"])
@pytest.mark.parametrize("syntax", ["INTEGER", "BITS"])
def test_trailing_hyphen_in_enum_label(dialect: Literal["smiv1", "smiv2"], syntax: str) -> None:
    parser = SmiParser(dialect=dialect)
    low, high = (0, 1) if syntax == "BITS" else (1, 16)
    mib = f"""STATUS-MIB DEFINITIONS ::= BEGIN
Status ::= {syntax} {{ low({low}), veryHigh-({high}) }}
END"""
    with pytest.raises(ParseError) as exc:
        parser.parse(mib)
    assert exc.value.token == "veryHigh-"
    assert exc.value.line == 2
    assert "trailing hyphen" in (exc.value.hint or "")

    module = parser.parse(mib, permissive=True)
    assert any("line 2" in w and "veryHigh-" in w for w in module.warnings)
    assert module.types["Status"].constraints == {
        "kind": "enum" if syntax == "INTEGER" else "bits",
        "data": [["low", low], ["veryHigh-", high]],
    }
    assert not parser.parse(mib.replace("veryHigh-", "veryHigh")).warnings


@pytest.mark.parametrize("macro", ["NOTIFICATION-TYPE", "OBJECT-GROUP"])
def test_trailing_comma_in_objects(macro: str) -> None:
    parser = SmiParser(dialect="smiv2")
    mib = f"""GROUP-MIB DEFINITIONS ::= BEGIN
group {macro}
    OBJECTS {{ first, second, }}
    STATUS current
    DESCRIPTION "Objects."
    ::= {{ iso 2 }}
END"""
    with pytest.raises(ParseError) as exc:
        parser.parse(mib)
    assert exc.value.token == ","
    assert exc.value.line == 3
    assert "OBJECTS" in (exc.value.hint or "")
    assert "second," in (exc.value.excerpt or "")

    module = parser.parse(mib, permissive=True)
    objects = module.notifications if macro == "NOTIFICATION-TYPE" else module.objects
    assert objects["group"].members == ["first", "second"]
    assert any("line 3" in w and "trailing comma in OBJECTS" in w for w in module.warnings)
    valid = parser.parse(mib.replace("second,", "second"))
    assert not valid.warnings


def test_trailing_comma_in_smiv1_index() -> None:
    parser = SmiParser(dialect="smiv1")
    mib = """LEGACY-MIB DEFINITIONS ::= BEGIN
row OBJECT-TYPE
    SYNTAX INTEGER
    ACCESS read-only
    STATUS mandatory
    INDEX { myIndex, }
    ::= { iso 1 }
END"""
    with pytest.raises(ParseError) as exc:
        parser.parse(mib)
    assert exc.value.token == ","
    assert exc.value.line == 6
    assert "INDEX" in (exc.value.hint or "")
    module = parser.parse(mib, permissive=True)
    assert module.objects["row"].index == ["myIndex"]
    assert any("line 6" in w and "trailing comma in INDEX" in w for w in module.warnings)


@pytest.mark.parametrize("literal", ["''H", "''h", "''B", "''b"])
@pytest.mark.parametrize("permissive", [False, True])
def test_empty_octet_string_defaults(literal: str, permissive: bool) -> None:
    # RFC 2578 §§3.1.1 and 7.9 allow zero digits in an OCTET STRING default.
    mib = f"""OCTETS-MIB DEFINITIONS ::= BEGIN
value OBJECT-TYPE
    SYNTAX OCTET STRING
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "An empty default."
    DEFVAL {{ {literal} }}
    ::= {{ iso 1 }}
END"""
    module = SmiParser(dialect="smiv2").parse(mib, permissive=permissive)
    assert "value" in module.objects
    assert not module.warnings


@pytest.mark.parametrize("dialect", ["smiv1", "smiv2"])
@pytest.mark.parametrize("force_earley", [False, True], ids=["lalr", "earley"])
@pytest.mark.parametrize("syntax", ["INTEGER", "BITS", "BIT STRING"])
@pytest.mark.parametrize("typedef", [True, False], ids=["type", "object"])
def test_named_value_list_rejects_final_comma_only_in_strict(
    monkeypatch, dialect, force_earley, syntax, typedef
):
    parser, calls = _tracking_parser(monkeypatch, force_earley, dialect=dialect)
    items = f"{syntax} {{ alpha(1), beta(4), -- comment beside final comma\n    }}"
    if typedef:
        body = f"Probe ::= {items}"
    else:
        access = (
            "ACCESS read-only STATUS mandatory"
            if dialect == "smiv1"
            else "MAX-ACCESS read-only STATUS current"
        )
        body = f'probe OBJECT-TYPE SYNTAX {items} {access} DESCRIPTION "Probe." ::= {{ iso 9 }}'
    source = f"LIST-MIB DEFINITIONS ::= BEGIN\n{body}\nEND"
    valid = source.replace("beta(4),", "beta(4)")
    ordinary = parser.parse(valid)
    assert calls == ([False, True] if force_earley else [False])
    assert all("BIT STRING" in w and "non-standard" in w for w in ordinary.warnings)
    assert len(ordinary.warnings) == int(syntax == "BIT STRING")
    expected = (ordinary.types["Probe"] if typedef else ordinary.objects["probe"]).constraints
    assert expected["data"] == [["alpha", 1], ["beta", 4]]
    permissive = parser.parse(source, permissive=True)
    actual = (permissive.types["Probe"] if typedef else permissive.objects["probe"]).constraints
    assert actual == expected
    label = "BITS" if expected["kind"] == "bits" else "INTEGER"
    assert permissive.warnings == [
        f"line 2: trailing comma in {label} enumeration — accepted in permissive mode",
        *ordinary.warnings,
    ]

    with pytest.raises(ParseError) as exc:
        parser.parse(source)
    column = source.splitlines()[1].index("), --") + 2
    assert (exc.value.token, exc.value.line, exc.value.column) == (",", 2, column)
    assert "trailing comma" in (exc.value.hint or "")
    assert "beta(4)," in (exc.value.excerpt or "")


@pytest.mark.parametrize("dialect", ["smiv1", "smiv2"])
@pytest.mark.parametrize("force_earley", [False, True], ids=["lalr", "earley"])
def test_trap_type_descriptor_preserves_permissive_value_and_valid_names(
    monkeypatch, dialect, force_earley
):
    from trishul_smi.resolver.oid_resolver import resolve_oids

    parser, calls = _tracking_parser(monkeypatch, force_earley, dialect=dialect)
    source = """TRAP-MIB DEFINITIONS ::= BEGIN
enterpriseRoot OBJECT IDENTIFIER ::= { 1 3 6 1 4 1 424242 }
first OBJECT IDENTIFIER ::= { enterpriseRoot 1 }
second OBJECT IDENTIFIER ::= { enterpriseRoot 2 }
ProbeAlarm TRAP-TYPE ENTERPRISE enterpriseRoot VARIABLES { second, first } ::= 7
END"""
    with pytest.raises(ParseError) as exc:
        parser.parse(source)
    assert calls == ([False, True] if force_earley else [False])
    assert (exc.value.token, exc.value.line, exc.value.column) == ("ProbeAlarm", 5, 1)
    assert "RFC 1215" in (exc.value.hint or "")
    assert "ProbeAlarm TRAP-TYPE" in (exc.value.excerpt or "")
    for name in ("ProbeAlarm", "probeAlarm", "probe-alarm"):
        for mode in [True] if name == "ProbeAlarm" else [False, True]:
            module = parser.parse(source.replace("ProbeAlarm", name), permissive=mode)
            resolve_oids([module])
            trap = module.objects[name]
            assert trap.name == name
            assert trap.enterprise == "enterpriseRoot" and trap.trap_number == 7
            assert trap.members == ["second", "first"]
            assert trap.oid == "1.3.6.1.4.1.424242.0.7"
            if name == "ProbeAlarm":
                assert len(module.warnings) == 1
                assert "line 5" in module.warnings[0] and "ProbeAlarm" in module.warnings[0]
                assert "RFC 1215" in module.warnings[0]
            else:
                assert not module.warnings
