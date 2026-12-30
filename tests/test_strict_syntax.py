"""Strict and permissive handling of vendor syntax in MIBs (#101)."""

from __future__ import annotations

from typing import Literal

import pytest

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
