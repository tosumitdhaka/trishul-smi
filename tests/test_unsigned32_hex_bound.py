"""D-Link's C-style upper bound is not an ASN.1 number in other contexts."""

from pathlib import Path

import pytest

from tests.helpers import MockReader
from tests.test_vendor_notification import _tracking_parser
from trishul_smi.errors import ParseError
from trishul_smi.parser.smi_parser import SmiParser
from trishul_smi.resolver.cache import MibCache
from trishul_smi.resolver.resolver import MibResolver


def _source(syntax: str, extra: str = "") -> str:
    return (
        "BOUND-MIB DEFINITIONS ::= BEGIN IMPORTS Unsigned32 FROM SNMPv2-SMI;\n"
        "x OBJECT-TYPE\n"
        f"    SYNTAX {syntax}\n"
        '    MAX-ACCESS read-only STATUS current DESCRIPTION "bound"\n'
        f"    {extra} ::= {{ 1 3 6 1 4 1 42 7 }}\nEND"
    )


@pytest.mark.parametrize("force_earley", [False, True], ids=["lalr", "earley"])
def test_unsigned32_upper_bound(monkeypatch, force_earley):
    parser, calls = _tracking_parser(monkeypatch, force_earley)
    for lo, token in ((0, "0xffffffff"), (1, "0x1"), (3, "0xAB")):
        source = _source(f"Unsigned32 ({lo} .. {token})")
        calls.clear()
        module = parser.parse(source, permissive=True)
        assert calls == ([False, True] if force_earley else [False])
        obj = module.objects["x"]
        assert (obj.syntax, obj.constraints, obj.oid) == (
            "Unsigned32",
            {"kind": "range", "data": [[lo, int(token, 16)]]},
            "1.3.6.1.4.1.42.7",
        )
        assert len(module.warnings) == 1
        assert "line 3" in module.warnings[0] and token in module.warnings[0]
        assert "permissive" in module.warnings[0]
        with pytest.raises(ParseError) as exc:
            parser.parse(source)
        assert (exc.value.line, exc.value.column, exc.value.token) == (
            3,
            source.splitlines()[2].index(token) + 2,
            token[1:],
        )
        for permissive in (False, True):
            ordinary = parser.parse(
                source.replace(token, str(int(token, 16))), permissive=permissive
            )
            assert not ordinary.warnings and ordinary.objects["x"] == obj


@pytest.mark.parametrize("force_earley", [False, True], ids=["lalr", "earley"])
def test_recovery_is_not_a_new_general_numeric_literal(monkeypatch, force_earley):
    parser, _ = _tracking_parser(monkeypatch, force_earley)
    for syntax in (
        "Unsigned32 (0..0x)",
        "Unsigned32 (0..0x100000000)",
        "Unsigned32 (0..0x000000001)",
        "Unsigned32 (0..0Xff)",
        "Unsigned32 (0..0x1z)",
        "Unsigned32 (0..-0xff)",
        "Unsigned32 (-1..0xff)",
        "Unsigned32 (4294967296..0xffffffff)",
        "Unsigned32 (2..0x1)",
        "Unsigned32 (missing..0xff)",
        "Unsigned32 (0x0..255)",
        "Unsigned32 (0x1)",
        "Unsigned32 (0..0xff | 1024)",
        "Unsigned32 (SIZE (0..0xff))",
        "Integer32 (0..0xff)",
        "Counter32 (0..0xff)",
        "DisplayString (0..0xff)",
        "OCTET STRING (SIZE (0..0xff))",
    ):
        with pytest.raises(ParseError):
            parser.parse(_source(syntax), permissive=True)
    with pytest.raises(ParseError):
        parser.parse(_source("Unsigned32", "DEFVAL { 0xff }"), permissive=True)


async def test_unsigned32_bound_cache_mode_isolation(tmp_path: Path) -> None:
    name = "BOUND-MIB"
    source = _source("Unsigned32 (0..0xffffffff)")
    cache = MibCache(tmp_path, ttl_days=0)

    async def resolve(texts, mode):
        resolver = MibResolver(MockReader(texts), SmiParser(), cache=cache, permissive=mode)
        return await resolver.resolve([name])

    cold = await resolve({name: source}, True)
    assert cold.ok and not cold.cached
    for texts in ({name: source}, {}):
        warm = await resolve(texts, True)
        assert warm.ok and warm.cached == {name}
        assert warm.modules[0].objects["x"] == cold.modules[0].objects["x"]
        assert warm.modules[0].parser_warnings == cold.modules[0].parser_warnings
    assert not (await resolve({}, False)).ok
    assert not (await resolve({name: source}, False)).ok


@pytest.mark.parametrize("force_earley", [False, True], ids=["lalr", "earley"])
def test_extension_requires_unambiguous_unsigned32_binding(monkeypatch, force_earley):
    parser, _ = _tracking_parser(monkeypatch, force_earley)
    source = _source("Unsigned32 (0..0xff)")
    for candidate in (
        source.replace("IMPORTS Unsigned32 FROM SNMPv2-SMI;", ""),
        source.replace("FROM SNMPv2-SMI;", "FROM OTHER-MIB;"),
        source.replace("FROM SNMPv2-SMI;", "FROM SNMPv2-SMI Unsigned32 FROM OTHER-MIB;"),
        source.replace("END", "Unsigned32 ::= OCTET STRING\nEND"),
        source.replace("END", "Unsigned32 OBJECT IDENTIFIER ::= { 1 3 8 }\nEND"),
    ):
        with pytest.raises(ParseError, match="unambiguous"):
            parser.parse(candidate, permissive=True)
    # A reused transformer must not impose this extension's import policy on existing syntax.
    normal = source.replace("IMPORTS Unsigned32 FROM SNMPv2-SMI;", "").replace("0xff", "255")
    assert not parser.parse(normal, permissive=True).warnings


@pytest.mark.parametrize("force_earley", [False, True], ids=["lalr", "earley"])
def test_vendor_range_requires_lexically_unsigned_decimal_lower(monkeypatch, force_earley):
    parser, calls = _tracking_parser(monkeypatch, force_earley)
    for lower in ("'01'H", "'FF'H", "-0", "+0", "9" * 5000, "0" * 5000):
        for mode in (False, True):
            source = _source(f"Unsigned32 ({lower}..0xff)")
            with pytest.raises(ParseError) as exc:
                parser.parse(source, permissive=mode)
            if lower != "+0":
                assert (exc.value.line, exc.value.column, exc.value.token) == (
                    3,
                    source.splitlines()[2].index("0xff") + 2,
                    "xff",
                )
    with pytest.raises(ParseError):
        parser.parse(_source("Unsigned32 ('FF'H..0x1)"), permissive=True)
    for mode in (False, True):
        for bounds in ("'01'H..255", "1..255", "1..'FF'H"):
            calls.clear()
            ordinary = parser.parse(_source(f"Unsigned32 ({bounds})"), permissive=mode)
            assert calls == ([False, True] if force_earley else [False])
            assert ordinary.objects["x"].constraints == {"kind": "range", "data": [[1, 255]]}
            assert not ordinary.warnings
        for bounds, expected in (
            ("1", [[1, 1]]),
            ("-0..255", [[0, 255]]),
            ("MIN..MAX", [["MIN", "MAX"]]),
        ):
            calls.clear()
            ordinary = parser.parse(_source(f"Unsigned32 ({bounds})"), permissive=mode)
            assert calls == ([False, True] if force_earley else [False])
            assert ordinary.objects["x"].constraints == {"kind": "range", "data": expected}
            assert not ordinary.warnings
        calls.clear()
        ordinary = parser.parse(_source("Unsigned32 (1..255 | 300..500)"), permissive=mode)
        assert calls == ([False, True] if force_earley else [False])
        assert ordinary.objects["x"].constraints == {
            "kind": "union",
            "data": [
                {"kind": "range", "data": [[1, 255]]},
                {"kind": "range", "data": [[300, 500]]},
            ],
        }
        assert not ordinary.warnings
    for lower in ("1", "0000000001"):
        calls.clear()
        recovered = parser.parse(_source(f"Unsigned32 ({lower}..0xff)"), permissive=True)
        assert calls == ([False, True] if force_earley else [False])
        assert recovered.objects["x"].constraints == {"kind": "range", "data": [[1, 255]]}
        assert len(recovered.warnings) == 1


@pytest.mark.parametrize("force_earley", [False, True], ids=["lalr", "earley"])
@pytest.mark.parametrize("dialect", ["smiv1", "smiv2"])
def test_ordinary_range_decoding_and_warning_order(monkeypatch, force_earley, dialect):
    parser, calls = _tracking_parser(monkeypatch, force_earley)
    parser._dialect = dialect
    for mode in (False, True):
        for bounds, expected, warning_count in (
            ("'01'H..'FF'H", [[1, 255]], 0),
            ("''H", [["''H", "''H"]], 1),
            ("''H..''H", [["''H", "''H"]], 2),
        ):
            source = _source(f"INTEGER ({bounds})")
            if dialect == "smiv1":
                source = (
                    source.replace("Unsigned32 FROM SNMPv2-SMI", "OBJECT-TYPE FROM RFC-1212")
                    .replace("MAX-ACCESS", "ACCESS")
                    .replace("STATUS current", "STATUS mandatory")
                )
            calls.clear()
            result = parser.parse(source, permissive=mode)
            assert calls == ([False, True] if force_earley else [False])
            assert result.objects["x"].constraints == {"kind": "range", "data": expected}
            assert result.warnings == ["empty hex literal ''H in range bound"] * warning_count
