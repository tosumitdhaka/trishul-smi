"""Narrow vendor notification descriptor compatibility (#100, bucket 4)."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Literal

import pytest
from lark import UnexpectedInput

from tests.helpers import MockReader
from trishul_smi.errors import MibNotFoundError, ParseError
from trishul_smi.parser.smi_parser import SmiParser
from trishul_smi.resolver.cache import MibCache
from trishul_smi.resolver.resolver import MibResolver

NOTIFICATION_MIB = """NOTIF-MIB DEFINITIONS ::= BEGIN
SmartCabinetLockUnlocked NOTIFICATION-TYPE
    OBJECTS { first, second }
    STATUS current
    DESCRIPTION "Cabinet unlocked."
    ::= { 1 3 6 1 4 1 42 7 }
END"""


def _tracking_parser(
    monkeypatch: pytest.MonkeyPatch,
    force_earley: bool,
    *,
    dialect: Literal["smiv1", "smiv2"] = "smiv2",
) -> tuple[SmiParser, list[bool]]:
    parser = SmiParser(dialect=dialect)
    original = parser._get_parser
    calls: list[bool] = []

    class FailingLalr:
        def parse(self, _: str) -> None:
            raise UnexpectedInput()

    def get_parser(dialect: Literal["smiv1", "smiv2"], earley: bool = False):  # type: ignore[no-untyped-def]
        calls.append(earley)
        if force_earley and not earley:
            return FailingLalr()
        return original(dialect, earley)

    monkeypatch.setattr(parser, "_get_parser", get_parser)
    return parser, calls


@pytest.mark.parametrize("force_earley", [False, True], ids=["lalr", "earley"])
def test_uppercase_notification_descriptor(
    monkeypatch: pytest.MonkeyPatch, force_earley: bool
) -> None:
    parser, calls = _tracking_parser(monkeypatch, force_earley)
    module = parser.parse(NOTIFICATION_MIB, permissive=True)
    assert calls == ([False, True] if force_earley else [False])
    name = "SmartCabinetLockUnlocked"
    notification = module.notifications[name]
    assert notification.name == name
    assert notification.oid == "1.3.6.1.4.1.42.7"
    assert notification.oid_path == [1, 3, 6, 1, 4, 1, 42, 7]
    assert notification.members == ["first", "second"]
    assert notification.status == "current"
    assert notification.description == "Cabinet unlocked."
    assert len(module.warnings) == 1
    assert "line 2" in module.warnings[0] and name in module.warnings[0]

    with pytest.raises(ParseError) as exc:
        parser.parse(NOTIFICATION_MIB)
    assert exc.value.token == name
    assert exc.value.line == 2
    assert exc.value.column == 1
    assert "lowercase" in (exc.value.hint or "").lower()

    # Standard spelling remains warning-free in both modes. No descriptor
    # case normalization or other changes to notification fields.
    valid_text = NOTIFICATION_MIB.replace(name, "smartCabinetLockUnlocked")
    valid = parser.parse(valid_text)
    assert not valid.warnings
    assert parser.parse(valid_text, permissive=True) == valid
    assert valid.notifications == {
        "smartCabinetLockUnlocked": replace(notification, name="smartCabinetLockUnlocked")
    }


async def test_uppercase_notification_cache_mode_and_warning(tmp_path: Path) -> None:
    name = "NOTIF-MIB"
    cache = MibCache(tmp_path, ttl_days=0)
    reader = MockReader({name: NOTIFICATION_MIB})
    parser = SmiParser()
    cold = await MibResolver(reader, parser, cache=cache, permissive=True).resolve([name])
    assert cold.ok and not cold.cached
    module = cold.modules[0]
    assert module.deterministic_parser_warnings() == module.warnings
    assert len(module.warnings) == 1
    warm = await MibResolver(reader, parser, cache=cache, permissive=True).resolve([name])
    assert warm.ok and warm.cached == {name}
    assert warm.source_fingerprints == cold.source_fingerprints
    assert warm.modules[0] == module
    offline = await MibResolver(MockReader({}), parser, cache=cache, permissive=True).resolve(
        [name]
    )
    assert offline.ok and offline.cached == {name}
    assert not offline.source_fingerprints
    assert offline.modules[0].notifications == module.notifications
    assert offline.modules[0].deterministic_parser_warnings() == module.warnings
    assert any("source unavailable" in w for w in offline.modules[0].warnings)

    strict_offline = await MibResolver(MockReader({}), parser, cache=cache).resolve([name])
    assert not strict_offline.cached and not strict_offline.modules
    assert isinstance(strict_offline.errors[name], MibNotFoundError)
    strict_online = await MibResolver(reader, parser, cache=cache).resolve([name])
    assert not strict_online.cached and not strict_online.modules
    assert isinstance(strict_online.errors[name], ParseError)


# RFC 2578 section 3.7, plus the existing grammar's ASN.1 MACRO keyword.
# Verified independently so a missing production entry fails a parser test.
RESERVED_NAMES = """
ABSENT ACCESS AGENT-CAPABILITIES ANY APPLICATION AUGMENTS BEGIN BIT BITS BOOLEAN BY
CHOICE COMPONENT COMPONENTS CONTACT-INFO CREATION-REQUIRES Counter32 Counter64
DEFAULT DEFINED DEFINITIONS DEFVAL DESCRIPTION DISPLAY-HINT END ENUMERATED ENTERPRISE
EXPLICIT EXPORTS EXTERNAL FALSE FROM GROUP Gauge32 IDENTIFIER IMPLICIT IMPLIED
IMPORTS INCLUDES INDEX INTEGER Integer32 IpAddress LAST-UPDATED MANDATORY-GROUPS MAX
MAX-ACCESS MIN MIN-ACCESS MINUS-INFINITY MODULE MODULE-COMPLIANCE MODULE-IDENTITY
NOTIFICATION-GROUP NOTIFICATION-TYPE NOTIFICATIONS NULL OBJECT OBJECT-GROUP
OBJECT-IDENTITY OBJECT-TYPE OBJECTS OCTET OF OPTIONAL ORGANIZATION Opaque
PLUS-INFINITY PRESENT PRIVATE PRODUCT-RELEASE REAL REFERENCE REVISION SEQUENCE SET
SIZE STATUS STRING SUPPORTS SYNTAX TAGS TEXTUAL-CONVENTION TRAP-TYPE TRUE TimeTicks
UNITS UNIVERSAL Unsigned32 VARIABLES VARIATION WITH WRITE-SYNTAX MACRO
""".split()


@pytest.mark.parametrize("name", RESERVED_NAMES)
@pytest.mark.parametrize("permissive", [False, True], ids=["strict", "permissive"])
@pytest.mark.parametrize("force_earley", [False, True], ids=["normal", "earley"])
def test_reserved_notification_name_is_rejected(
    monkeypatch: pytest.MonkeyPatch, name: str, permissive: bool, force_earley: bool
) -> None:
    parser, _ = _tracking_parser(monkeypatch, force_earley)
    text = NOTIFICATION_MIB.replace("SmartCabinetLockUnlocked", name)
    with pytest.raises(ParseError):
        parser.parse(text, permissive=permissive)


@pytest.mark.parametrize(
    "name", ["BEGIN", "FROM", "OBJECT", "NOTIFICATION-TYPE", "Counter32", "MACRO"]
)
@pytest.mark.parametrize("permissive", [False, True], ids=["strict", "permissive"])
@pytest.mark.parametrize("force_earley", [False, True], ids=["lalr", "earley"])
def test_rejected_reserved_descriptor_has_source_location(
    monkeypatch: pytest.MonkeyPatch, name: str, permissive: bool, force_earley: bool
) -> None:
    parser, calls = _tracking_parser(monkeypatch, force_earley)
    text = NOTIFICATION_MIB.replace("SmartCabinetLockUnlocked", name)
    with pytest.raises(ParseError) as exc:
        parser.parse(text, permissive=permissive)
    assert calls == ([False, True] if force_earley else [False])
    assert exc.value.token == name
    assert exc.value.line == 2
    assert exc.value.column == 1
    assert "reserved" in (exc.value.hint or "").lower()
    assert name in (exc.value.excerpt or "")


@pytest.mark.parametrize("name", ["FROMAlarm", "UPS", "Counter32High", "COUNTER32", "BegIn"])
@pytest.mark.parametrize("force_earley", [False, True], ids=["lalr", "earley"])
def test_nonreserved_vendor_notification_names_remain_accepted(
    monkeypatch: pytest.MonkeyPatch, name: str, force_earley: bool
) -> None:
    parser, calls = _tracking_parser(monkeypatch, force_earley)
    text = NOTIFICATION_MIB.replace("SmartCabinetLockUnlocked", name)
    module = parser.parse(text, permissive=True)
    assert calls == ([False, True] if force_earley else [False])
    assert module.notifications[name].name == name
    assert len(module.warnings) == 1
    assert "line 2" in module.warnings[0] and name in module.warnings[0]
    with pytest.raises(ParseError) as exc:
        parser.parse(text)
    assert exc.value.token == name
    assert exc.value.line == 2
    assert exc.value.column == 1
    assert "lowercase" in (exc.value.hint or "").lower()
