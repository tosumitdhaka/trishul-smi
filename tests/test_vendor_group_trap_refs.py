"""Only evidenced group/trap positions recover exact-case local object references."""

from pathlib import Path

import pytest

from tests.helpers import MockReader
from tests.test_vendor_notification import _tracking_parser
from trishul_smi.errors import ParseError
from trishul_smi.parser.smi_parser import SmiParser
from trishul_smi.resolver.cache import MibCache
from trishul_smi.resolver.resolver import MibResolver


def mib(clause: str, definitions: str, imports: str = "") -> str:
    return f"REF-MIB DEFINITIONS ::= BEGIN\n{imports}\n{clause}\n{definitions}\nEND"


def metric(name: str, *, v1: bool = False) -> str:
    access = "ACCESS read-only STATUS mandatory" if v1 else "MAX-ACCESS read-only STATUS current"
    return (
        f'{name} OBJECT-TYPE SYNTAX INTEGER {access} DESCRIPTION "metric" '
        "::= { 1 3 6 1 4 1 99 3 }"
    )


GROUP = (
    "sample OBJECT-GROUP OBJECTS { localCount, FROMCounter, localCount, FROMCounter } "
    "STATUS current ::= { 1 3 6 1 4 1 99 5 }"
)
TRAP = (
    "UpperTrap TRAP-TYPE ENTERPRISE VendorRoot VARIABLES { localCount, FROMCounter, localCount } "
    'DESCRIPTION "test" ::= 17'
)
ROOT = "VendorRoot OBJECT IDENTIFIER ::= { 1 3 6 1 4 1 99 }"


@pytest.mark.parametrize("earley", [False, True])
def test_group_exact_local_forward_refs_and_order(monkeypatch, earley):
    parser, calls = _tracking_parser(monkeypatch, earley)
    source = mib(GROUP, metric("FROMCounter") + "\n" + metric("localCount"))
    mod = parser.parse(source, permissive=True)
    assert calls == ([False, True] if earley else [False])
    assert mod.objects["sample"].members == [
        "localCount",
        "FROMCounter",
        "localCount",
        "FROMCounter",
    ]
    assert mod.objects["sample"].oid == "1.3.6.1.4.1.99.5"
    assert sum("line 3" in w and "FROMCounter" in w and "member" in w for w in mod.warnings) == 2
    with pytest.raises(ParseError) as exc:
        parser.parse(source)
    assert (exc.value.line, exc.value.column, exc.value.token) == (
        3,
        GROUP.index("FROMCounter") + 1,
        "FROMCounter",
    )


@pytest.mark.parametrize("dialect", ["smiv1", "smiv2"])
@pytest.mark.parametrize("earley", [False, True])
def test_trap_refs_preserve_enterprise_number_and_members(monkeypatch, dialect, earley):
    parser, calls = _tracking_parser(monkeypatch, earley)
    parser._dialect = dialect
    source = mib(
        TRAP,
        "\n".join(
            (
                ROOT,
                metric("FROMCounter", v1=dialect == "smiv1"),
                metric("localCount", v1=dialect == "smiv1"),
            )
        ),
    )
    mod = parser.parse(source, permissive=True)
    assert calls == ([False, True] if earley else [False])
    trap = mod.objects["UpperTrap"]
    assert (trap.enterprise, trap.oid_parent, trap.trap_number, trap.oid_path) == (
        "VendorRoot",
        "VendorRoot",
        17,
        [0, 17],
    )
    assert trap.members == ["localCount", "FROMCounter", "localCount"]
    assert any("line 3" in w and "VendorRoot" in w and "ENTERPRISE" in w for w in mod.warnings)
    assert any("line 3" in w and "FROMCounter" in w and "VARIABLES" in w for w in mod.warnings)
    with pytest.raises(ParseError) as exc:
        parser.parse(source)
    assert (exc.value.line, exc.value.column, exc.value.token) == (
        3,
        TRAP.index("VendorRoot") + 1,
        "VendorRoot",
    )


@pytest.mark.parametrize("earley", [False, True])
@pytest.mark.parametrize("kind", ["group", "variables", "enterprise"])
def test_missing_ambiguous_or_wrong_kind_references_not_recovered(monkeypatch, earley, kind):
    parser, _ = _tracking_parser(monkeypatch, earley)
    if kind == "group":
        clause = "g OBJECT-GROUP OBJECTS { VendorName } STATUS current ::= { 1 3 6 8 }"
    elif kind == "enterprise":
        clause = "t TRAP-TYPE ENTERPRISE VendorName ::= 19"
    else:
        clause = "t TRAP-TYPE ENTERPRISE local VARIABLES { VendorName } ::= 19"
    definition = (
        ROOT.replace("VendorRoot", "VendorName") if kind == "enterprise" else metric("VendorName")
    )
    for defs, imports in (
        ("", ""),
        (definition.replace("VendorName", "vendorName"), ""),
        (definition + "\n" + definition, ""),
        ("VendorName ::= INTEGER", ""),
        (
            metric("VendorName")
            if kind == "enterprise"
            else ROOT.replace("VendorRoot", "VendorName"),
            "",
        ),
        (definition + "\nVendorName ::= INTEGER", ""),
        ("", "IMPORTS VendorName FROM OTHER-MIB;"),
        (definition, "IMPORTS VendorName FROM OTHER-MIB;"),
    ):
        with pytest.raises(ParseError):
            parser.parse(mib(clause, defs, imports), permissive=True)
    for reserved in ("FROM", "BOOLEAN", "NOTIFICATIONS", "Counter32", "STATUS"):
        with pytest.raises(ParseError):
            parser.parse(
                mib(
                    clause.replace("VendorName", reserved),
                    definition.replace("VendorName", reserved),
                ),
                permissive=True,
            )


@pytest.mark.parametrize("earley", [False, True])
def test_ordinary_trap_enterprise_and_descriptor_contract(monkeypatch, earley):
    parser, _ = _tracking_parser(monkeypatch, earley)
    parser._dialect = "smiv1"
    for enterprise in ("7", "lower", "snmpTraps"):
        for mode in (False, True):
            mod = parser.parse(
                mib(f"UpperTrap TRAP-TYPE ENTERPRISE {enterprise} ::= 17", ""), permissive=mode
            )
            trap = mod.objects["UpperTrap"]
            assert (trap.enterprise, trap.trap_number, trap.oid_path) == (
                enterprise,
                17,
                [17] if enterprise == "snmpTraps" else [0, 17],
            )
            assert not mod.warnings


@pytest.mark.parametrize("earley", [False, True])
def test_group_and_trap_comma_empty_contract(monkeypatch, earley):
    parser, _ = _tracking_parser(monkeypatch, earley)
    for clauses in [
        "g OBJECT-GROUP OBJECTS { } STATUS current ::= { 1 3 6 8 }",
        "t TRAP-TYPE ENTERPRISE local VARIABLES { } ::= 17",
    ]:
        for mode in (False, True):
            with pytest.raises(ParseError):
                parser.parse(mib(clauses, ""), permissive=mode)
    group = mib("g OBJECT-GROUP OBJECTS { metric, } STATUS current ::= { 1 3 6 8 }", "")
    with pytest.raises(ParseError):
        parser.parse(group)
    assert any("trailing comma" in w for w in parser.parse(group, permissive=True).warnings)
    for mode in (False, True):
        t = parser.parse(
            mib("t TRAP-TYPE ENTERPRISE root VARIABLES { metric, } ::= 17", ""), permissive=mode
        )
        assert t.objects["t"].members == ["metric"] and not t.warnings


@pytest.mark.parametrize("earley", [False, True])
def test_vendor_paths_require_complete_tokens(monkeypatch, earley):
    parser, _ = _tracking_parser(monkeypatch, earley)
    definitions = "\n".join((ROOT, metric("FROMCounter"), metric("localCount")))
    for clause in (
        GROUP.replace("OBJECT-GROUP OBJECTS", "OBJECT-GROUPOBJECTS"),
        TRAP.replace("TRAP-TYPE ENTERPRISE", "TRAP-TYPEENTERPRISE"),
        TRAP.replace("ENTERPRISE VendorRoot", "ENTERPRISEVendorRoot"),
        TRAP.replace("VendorRoot VARIABLES", "VendorRootVARIABLES"),
        TRAP.replace("VendorRoot VARIABLES", "lowerRootVARIABLES"),
        GROUP.replace("FROMCounter", "FROMCounter-"),
        TRAP.replace("VendorRoot", "VendorRoot-"),
    ):
        with pytest.raises(ParseError):
            parser.parse(mib(clause, definitions), permissive=True)
    for clause in (
        GROUP.replace("OBJECT-GROUP OBJECTS", "OBJECT-GROUP-- gap --OBJECTS"),
        TRAP.replace("ENTERPRISE VendorRoot", "ENTERPRISE-- gap --VendorRoot"),
        TRAP.replace("VendorRoot VARIABLES", "lowerRoot-- gap --VARIABLES"),
        "t TRAP-TYPE ENTERPRISE VendorRoot::=5",
    ):
        assert parser.parse(mib(clause, definitions), permissive=True).objects


async def test_native_cache_preserves_group_and_trap_refs(tmp_path: Path) -> None:
    source = mib(
        GROUP + "\n" + TRAP, "\n".join((ROOT, metric("FROMCounter"), metric("localCount")))
    )
    cache = MibCache(tmp_path, ttl_days=0)
    name = "REF-MIB"

    async def resolve(texts, mode):
        return await MibResolver(
            MockReader(texts), SmiParser(), cache=cache, permissive=mode
        ).resolve([name])

    cold = await resolve({name: source}, True)
    assert cold.ok and not cold.cached
    for result in (await resolve({name: source}, True), await resolve({}, True)):
        assert result.cached == {name}
        assert (
            result.modules[0].objects["sample"].members == cold.modules[0].objects["sample"].members
        )
        assert result.modules[0].objects["UpperTrap"] == cold.modules[0].objects["UpperTrap"]
        assert (
            result.modules[0].deterministic_parser_warnings()
            == cold.modules[0].deterministic_parser_warnings()
        )
    assert not (await resolve({}, False)).ok
    assert not (await resolve({name: source}, False)).ok
