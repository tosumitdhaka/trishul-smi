"""Scope vendor member-reference support to the two notification clauses."""

from pathlib import Path

import pytest

from tests.helpers import MockReader
from tests.test_vendor_notification import RESERVED_NAMES, _tracking_parser
from trishul_smi.errors import ParseError
from trishul_smi.parser.smi_parser import SmiParser
from trishul_smi.resolver.cache import MibCache
from trishul_smi.resolver.resolver import MibResolver


def module_text(kind: str, members: str) -> str:
    clause = "NOTIFICATIONS" if kind == "NOTIFICATION-GROUP" else "OBJECTS"
    return (
        "MEMBER-MIB DEFINITIONS ::= BEGIN\n"
        f"event {kind}\n"
        f"    {clause} {{ {members} }}\n"
        '    STATUS current DESCRIPTION "Member contract."\n'
        "    ::= { 1 3 6 1 4 1 42 7 }\nEND"
    )


@pytest.mark.parametrize("kind", ["NOTIFICATION-TYPE", "NOTIFICATION-GROUP"])
@pytest.mark.parametrize("force_earley", [False, True], ids=["lalr", "earley"])
def test_vendor_member_refs(monkeypatch, kind, force_earley):
    parser, calls = _tracking_parser(monkeypatch, force_earley)
    source = module_text(kind, "local, FROMAlarm, local, PartNo")
    mod = parser.parse(source, permissive=True)
    assert calls == ([False, True] if force_earley else [False])
    obj = (mod.notifications if kind == "NOTIFICATION-TYPE" else mod.objects)["event"]
    assert obj.members == ["local", "FROMAlarm", "local", "PartNo"]
    assert len(mod.warnings) == 2
    assert all("line 3" in w and "member" in w for w in mod.warnings)
    assert "FROMAlarm" in mod.warnings[0] and "PartNo" in mod.warnings[1]
    calls.clear()
    with pytest.raises(ParseError) as exc:
        parser.parse(source)
    assert (exc.value.token, exc.value.line, exc.value.column) == (
        "FROMAlarm",
        3,
        source.splitlines()[2].index("FROMAlarm") + 1,
    )
    assert calls == ([False, True] if force_earley else [False])
    for mode in (False, True):
        calls.clear()
        ordinary = parser.parse(module_text(kind, "one, two, one"), permissive=mode)
        assert calls == ([False, True] if force_earley else [False])
        assert not ordinary.warnings


@pytest.mark.parametrize("kind", ["NOTIFICATION-TYPE", "NOTIFICATION-GROUP"])
@pytest.mark.parametrize("force_earley", [False, True], ids=["lalr", "earley"])
def test_reserved_or_malformed_member_rejected(monkeypatch, kind, force_earley):
    parser, _ = _tracking_parser(monkeypatch, force_earley)
    for bad in (*RESERVED_NAMES, "", ",one", "one,,two"):
        for mode in (False, True):
            with pytest.raises(ParseError):
                parser.parse(module_text(kind, bad), permissive=mode)


@pytest.mark.parametrize("force_earley", [False, True], ids=["lalr", "earley"])
def test_member_trailing_comma_contract_and_scope(monkeypatch, force_earley):
    parser, _ = _tracking_parser(monkeypatch, force_earley)
    # The two scopes historically have different comma policies.
    source = module_text("NOTIFICATION-TYPE", "PartNo,")
    perm = parser.parse(source, permissive=True)
    assert perm.notifications["event"].members == ["PartNo"]
    assert any("trailing comma in OBJECTS" in w for w in perm.warnings)
    with pytest.raises(ParseError):
        parser.parse(module_text("NOTIFICATION-TYPE", "local,"))
    for mode in (False, True):
        group = parser.parse(module_text("NOTIFICATION-GROUP", "local,"), permissive=mode)
        assert group.objects["event"].members == ["local"]
        assert not group.warnings
        with pytest.raises(ParseError):
            parser.parse(module_text("OBJECT-GROUP", "PartNo"), permissive=mode)


@pytest.mark.parametrize("kind", ["NOTIFICATION-TYPE", "NOTIFICATION-GROUP"])
async def test_vendor_members_from_native_cache(tmp_path: Path, kind: str) -> None:
    name = "MEMBER-MIB"
    source = module_text(kind, "PartNo, local, PartNo")
    cache = MibCache(tmp_path, ttl_days=0)
    parser = SmiParser()

    async def resolve(fixture, mode):
        return await MibResolver(MockReader(fixture), parser, cache=cache, permissive=mode).resolve(
            [name]
        )

    cold = await resolve({name: source}, True)
    warm = await resolve({name: source}, True)
    offline = await resolve({}, True)
    assert cold.ok and not cold.cached and warm.cached == offline.cached == {name}
    warnings = cold.modules[0].deterministic_parser_warnings()
    assert len(warnings) == 2 and all("PartNo" in w and "member" in w for w in warnings)
    for result in (warm, offline):
        mod = result.modules[0]
        assert (
            mod.deterministic_parser_warnings() == cold.modules[0].deterministic_parser_warnings()
        )
        obj = (mod.notifications if kind == "NOTIFICATION-TYPE" else mod.objects)["event"]
        assert obj.members == ["PartNo", "local", "PartNo"]
    assert not (await resolve({}, False)).ok
    assert not (await resolve({name: source}, False)).ok
