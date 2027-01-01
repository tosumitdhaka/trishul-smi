"""Bounded SMIv1 OBJECT-TYPE compatibility for vendor STATUS and UNITS clauses."""

from pathlib import Path

import pytest

from tests.helpers import MockReader
from trishul_smi.errors import MibNotFoundError, ParseError
from trishul_smi.parser.smi_parser import SmiParser
from trishul_smi.resolver.cache import MibCache
from trishul_smi.resolver.resolver import MibResolver


def _source(clauses: str, *, syntax: str = "INTEGER (-1..600)") -> str:
    return (
        "HYBRID-MIB DEFINITIONS ::= BEGIN\n"
        f"delay OBJECT-TYPE\n    SYNTAX {syntax}\n{clauses}\n"
        '    DESCRIPTION "STATUS current and UNITS are only text here."\n'
        "    ::= { 1 3 6 1 4 1 9876 1 }\nEND"
    )


@pytest.fixture(params=["lalr", "earley"])
def parser(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> SmiParser:
    # Exercise the actual inline LALR transformer and the post-parse Earley
    # transformer independently. Never allow a broken LALR path to pass by fallback.
    p = SmiParser()
    real = p._get_parser

    def get_parser(dialect, earley=False):
        if request.param == "lalr" and earley:
            # Ordinary malformed-input diagnostics rely on Earley; retained in
            # the separately tested default parser below.
            raise AssertionError("unexpected Earley fallback")
        return real(dialect, earley=request.param == "earley")

    monkeypatch.setattr(p, "_get_parser", get_parser)
    return p


@pytest.mark.parametrize(
    ("units", "status", "expected_warnings"),
    [
        (None, "current", ["STATUS current"]),
        ("seconds", "mandatory", ["UNITS"]),
        ('counts ""per"" second', "current", ["UNITS", "STATUS current"]),
        ("", "optional", ["UNITS"]),
        (None, "obsolete", []),
    ],
)
def test_preserves_hybrid_fields(parser, units, status, expected_warnings):
    units_line = f'    UNITS "{units}"\n' if units is not None else ""
    source = _source(f"{units_line}    ACCESS read-write\n    STATUS {status}")
    module = parser.parse(source, permissive=True)
    obj = module.objects["delay"]
    assert module.language == "SMIv1"
    assert obj.max_access == "read-write" and obj.status == status
    assert obj.units == (units.replace('""', '"') if units is not None else None)
    assert obj.constraints == {"kind": "range", "data": [[-1, 600]]}
    assert obj.oid == "1.3.6.1.4.1.9876.1"
    warnings = module.deterministic_parser_warnings()
    assert len(warnings) == len(expected_warnings)
    for phrase, warning in zip(expected_warnings, warnings, strict=True):
        index = source.index(phrase) if phrase == "UNITS" else source.index("current")
        assert f"line {source.count(chr(10), 0, index) + 1}" in warning
        assert phrase in warning and "SMIv1" in warning

    if expected_warnings:
        with pytest.raises(ParseError) as exc:
            parser.parse(source)
        assert exc.value.token == ("UNITS" if units is not None else "current")
        assert exc.value.line == (4 if units is not None else 5)
    else:
        assert parser.parse(source) == module


@pytest.mark.parametrize(
    "clauses",
    [
        '    ACCESS read-only UNITS "seconds" STATUS mandatory',
        '    UNITS "first" UNITS "second" ACCESS read-only STATUS mandatory',
        "    UNITS seconds ACCESS read-only STATUS mandatory",
        '    UNITS "seconds" ACCESS read-only STATUS bogus',
        '    UNITS "seconds" ACCESS read-create STATUS current',
        "    ACCESS read-only STATUS Current",
        "    ACCESS read-only STATUS current-extra",
        "    ACCESS read-only STATUS currentDESCRIPTION",
    ],
)
def test_rejects_other_invalid_clauses(clauses):
    for permissive in (True, False):
        with pytest.raises(ParseError):
            SmiParser().parse(_source(clauses), permissive=permissive)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("STATUS current", "STATUScurrent"),
        ("current\n    DESCRIPTION", "currentDESCRIPTION"),
        ("INTEGER\n    UNITS", "INTEGERUNITS"),
        ("INTEGER\n    UNITS", "VendorType-UNITS"),
    ],
)
def test_no_identifier_splitting(old, new):
    source = _source(
        '    UNITS "seconds"\n    ACCESS read-only\n    STATUS current', syntax="INTEGER"
    )
    for permissive in (False, True):
        with pytest.raises(ParseError):
            SmiParser().parse(source.replace(old, new, 1), permissive=permissive)


def test_comments_are_separators_and_current_is_still_a_valid_identifier(parser):
    source = _source(
        '    UNITS "ticks"\n    ACCESS read-only\n    STATUS-- note --current',
        syntax="INTEGER { current(1), currentValue(2) }",
    )
    module = parser.parse(source, permissive=True)
    assert module.objects["delay"].constraints == {
        "kind": "enum",
        "data": [["current", 1], ["currentValue", 2]],
    }
    assert module.objects["delay"].status == "current"
    assert len(module.warnings) == 2


def test_standard_v2_units_and_current_are_not_recoveries():
    text = _source('    UNITS "seconds"\n    MAX-ACCESS read-only\n    STATUS current')
    module = SmiParser().parse(text)
    assert module.language == "SMIv2"
    assert module.objects["delay"].units == "seconds"
    assert not module.warnings and SmiParser().parse(text, permissive=True) == module


async def test_hybrid_module_cache_mode_and_offline(tmp_path: Path) -> None:
    name = "HYBRID-MIB"
    source = _source('    UNITS "seconds"\n    ACCESS read-only\n    STATUS current')
    reader = MockReader({name: source})
    offline_reader = MockReader({})
    cache = MibCache(tmp_path, ttl_days=0)
    parser = SmiParser()
    cold = await MibResolver(reader, parser, cache=cache, permissive=True).resolve([name])
    assert cold.ok and not cold.cached
    module = cold.modules[0]
    assert len(module.deterministic_parser_warnings()) == 2
    for r in (reader, offline_reader):
        warm = await MibResolver(r, parser, cache=cache, permissive=True).resolve([name])
        assert warm.ok and warm.cached == {name}
        assert warm.modules[0].objects == module.objects
        assert (
            warm.modules[0].deterministic_parser_warnings()
            == module.deterministic_parser_warnings()
        )
    strict = await MibResolver(reader, parser, cache=cache).resolve([name])
    assert not strict.ok and isinstance(strict.errors[name], ParseError)
    strict_offline = await MibResolver(offline_reader, parser, cache=cache).resolve([name])
    assert not strict_offline.ok and isinstance(strict_offline.errors[name], MibNotFoundError)


@pytest.mark.parametrize("access", ["read-only", "read-write", "write-only", "not-accessible"])
def test_vendor_current_requires_separator_before_status(parser, access):
    # ACCESS and STATUS must not be recovered from a glued identifier.
    source = _source(f"    ACCESS {access}STATUS current")
    for permissive in (False, True):
        with pytest.raises(ParseError) as exc:
            parser.parse(source, permissive=permissive)
        assert exc.value.token == ("STATUS" if permissive else "current")
        assert exc.value.line == 4


@pytest.mark.parametrize("separator", [" ", "\t", "\n    ", "-- note --", "-- note\n    "])
def test_vendor_current_accepts_real_status_separators(parser, separator):
    source = _source(f"    ACCESS read-only{separator}STATUS current")
    module = parser.parse(source, permissive=True)
    assert module.objects["delay"].status == "current"
    assert len(module.warnings) == 1 and "STATUS current" in module.warnings[0]
    with pytest.raises(ParseError) as exc:
        parser.parse(source)
    assert exc.value.token == "current"


@pytest.mark.parametrize("status", ["mandatory", "optional", "obsolete", "deprecated"])
def test_legacy_standard_status_gluing_remains_unchanged(parser, status):
    # Existing standard-clause behavior is intentionally outside this extension.
    source = _source(f"    ACCESS read-onlySTATUS {status}")
    for permissive in (False, True):
        module = parser.parse(source, permissive=permissive)
        assert module.objects["delay"].status == status
        assert not module.warnings
