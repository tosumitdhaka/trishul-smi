"""Bounded recovery of a vendor comma immediately before an IMPORTS FROM."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

import pytest
from lark import UnexpectedInput

from trishul_smi import CompilerConfig, FileReader, MibCompiler
from trishul_smi.errors import ParseError
from trishul_smi.output.json_bundle import OID_INDEX_FILENAME
from trishul_smi.parser.smi_parser import SmiParser

Dialect = Literal["smiv1", "smiv2"]


def _module(clauses: str) -> str:
    return (
        f"TEST-MIB DEFINITIONS ::= BEGIN\nIMPORTS {clauses};\n"
        "leaf OBJECT IDENTIFIER ::= { parent 42 }\nEND"
    )


def _tracked(monkeypatch: pytest.MonkeyPatch, dialect: Dialect, earley: bool):
    parser = SmiParser(dialect=dialect)
    get_parser = parser._get_parser
    calls = []

    class ForceFallback:
        def parse(self, _: str) -> None:
            raise UnexpectedInput()

    def get(dialect: Dialect, earley: bool = False):
        calls.append(earley)
        if force_earley and not earley:
            return ForceFallback()
        return get_parser(dialect, earley)

    force_earley = earley
    monkeypatch.setattr(parser, "_get_parser", get)
    return parser, calls


@pytest.mark.parametrize("dialect", ["smiv1", "smiv2"])
@pytest.mark.parametrize("earley", [False, True], ids=["lalr", "earley"])
def test_vendor_comma_keeps_symbol_list_and_provider(monkeypatch, dialect, earley):
    parser, calls = _tracked(monkeypatch, dialect, earley)
    text = _module("ParentType, parent, FROM P\r\n  OCTET STRING, FROM Q\n  third FROM P")
    module = parser.parse(text, permissive=True)
    assert calls == ([False, True] if earley else [False])
    assert list(module.imports.items()) == [
        ("P", ["ParentType", "parent", "third"]),
        ("Q", ["OCTET STRING"]),
    ]
    assert module.objects["leaf"].oid_parent == "parent"
    assert module.objects["leaf"].oid_path == [42]
    assert module.deterministic_parser_warnings() == [
        "line 2, column 27: trailing comma before IMPORTS FROM P — accepted in permissive mode",
        "line 3, column 15: trailing comma before IMPORTS FROM Q — accepted in permissive mode",
    ]
    with pytest.raises(ParseError):
        parser.parse(text)
    valid = parser.parse(
        text.replace("parent, FROM", "parent FROM").replace("STRING, FROM", "STRING FROM")
    )
    assert valid.imports == module.imports
    assert not valid.warnings


@pytest.mark.parametrize("dialect", ["smiv1", "smiv2"])
@pytest.mark.parametrize("earley", [False, True], ids=["lalr", "earley"])
def test_import_keyword_prefix_does_not_split(monkeypatch, dialect, earley):
    parser, _ = _tracked(monkeypatch, dialect, earley)
    source = _module("parent, FROM-MIB, FROMX FROM P")
    for mode in (False, True):
        assert parser.parse(source, permissive=mode).imports == {
            "P": ["parent", "FROM-MIB", "FROMX"]
        }
    assert parser.parse(_module("parent, FROM FOR-MIB"), permissive=True).imports == {
        "FOR-MIB": ["parent"]
    }


@pytest.mark.parametrize("dialect", ["smiv1", "smiv2"])
@pytest.mark.parametrize("earley", [False, True], ids=["lalr", "earley"])
@pytest.mark.parametrize(
    "clause",
    [
        ", FROM P",
        "parent,, FROM P",
        "parent, FROM",
        "parent, FROM FROM",
        "parent, FROM BEGIN",
        "parent, FROM P-",
        "parent, FROM FROM-MIB",
        "parent, FROM P BEGIN FROM Q",
        "parent, FROM P, FROM Q",
        "parent, FROMP",
        "parent, FROM-X",
        "parent, From P",
        "parent, FROM P other, FROM FROM Q",
        "parent, FROM P other FROM FROM",
    ],
)
def test_new_recovery_does_not_repair_ambiguous_clauses(monkeypatch, dialect, earley, clause):
    parser, _ = _tracked(monkeypatch, dialect, earley)
    with pytest.raises(ParseError):
        parser.parse(_module(clause), permissive=True)


@pytest.mark.parametrize("dialect", ["smiv1", "smiv2"])
@pytest.mark.parametrize("earley", [False, True], ids=["lalr", "earley"])
def test_legacy_keyword_binding_is_not_silently_rewritten(monkeypatch, dialect, earley):
    parser, _ = _tracked(monkeypatch, dialect, earley)
    # These malformed historical inputs already succeeded on the released
    # parser. Don't reinterpret them as the new comma recovery.
    for mode in (False, True):
        for source, expected in (
            ("parent, FROM FROM P", {"P": ["parent", "FROM"]}),
            ("parent, FROM FROMP", {"P": ["parent", "FROM"]}),
            ("parent, FROM FROMAX", {"AX": ["parent", "FROM"]}),
            ("parent FROM FROM", {"FROM": ["parent"]}),
        ):
            module = parser.parse(_module(source), permissive=mode)
            assert module.imports == expected
            assert not module.warnings


@pytest.mark.asyncio
async def test_recovered_import_keeps_provider_oid_sidecars_and_cache_modes(tmp_path: Path):
    source = tmp_path / "src"
    source.mkdir()
    for name, text in {
        "P": "P DEFINITIONS ::= BEGIN parent OBJECT IDENTIFIER ::= { enterprises 4444 } END",
        "Q": "Q DEFINITIONS ::= BEGIN parent OBJECT IDENTIFIER ::= { enterprises 5555 } END",
        "TEST-MIB": _module("parent, FROM P"),
    }.items():
        (source / (name + ".mib")).write_text(text, encoding="utf-8")

    async def compile_to(phase, *, permissive, initial=("TEST-MIB", "Q")):
        out = tmp_path / phase
        compiler = MibCompiler(
            CompilerConfig(
                output_dir=out,
                cache_dir=tmp_path / "cache",
                emit_manifest=True,
                emit_oid_index=True,
                reproducible=True,
                permissive=permissive,
            )
        )
        results = await compiler.add_reader(FileReader(str(source))).compile(*initial)
        return out, {r.name: r for r in results}

    cold_outputs = {}
    for phase in ("cold", "warm", "offline"):
        if phase == "offline":
            source.rename(tmp_path / "moved")
        out, rows = await compile_to(phase, permissive=True)
        assert set(rows) == {"TEST-MIB", "P", "Q"}
        assert {r.status for r in rows.values()} == {"compiled" if phase == "cold" else "cached"}
        assert (
            sum("trailing comma before IMPORTS FROM P" in w for w in rows["TEST-MIB"].warnings) == 1
        )
        actual = {p.name: p.read_bytes() for p in out.glob("*.json")}
        numeric = "1.3.6.1.4.1.4444.42"
        assert json.loads(actual["TEST-MIB.json"])["objects"]["leaf"]["oid"] == numeric
        index = json.loads(actual[OID_INDEX_FILENAME])["oids"]
        assert (index[numeric]["module"], index[numeric]["object"]) == ("TEST-MIB", "leaf")
        assert "1.3.6.1.4.1.5555.42" not in index
        if phase == "cold":
            cold_outputs = actual
        else:
            assert actual == cold_outputs
    # Check the permissive-only offline cache before restoring matching source.
    strict_out, strict = await compile_to("offline-strict", permissive=False, initial=("TEST-MIB",))
    assert strict["TEST-MIB"].status == "missing"
    assert not (strict_out / "TEST-MIB.json").exists()
    (tmp_path / "moved").rename(source)
    strict_out, strict = await compile_to("source-strict", permissive=False, initial=("TEST-MIB",))
    assert strict["TEST-MIB"].status == "failed"
    assert not (strict_out / "TEST-MIB.json").exists()

    # With a missing explicit provider, a different available module with the
    # same object name must not satisfy the repaired import.
    (source / "MISSING-MIB.mib").write_text(
        _module("parent, FROM ABSENT-P").replace("TEST-MIB", "MISSING-MIB"), encoding="utf-8"
    )
    out, result = await compile_to("missing", permissive=True, initial=("MISSING-MIB", "Q"))
    assert result["MISSING-MIB"].status == "failed"
    assert not (out / "MISSING-MIB.json").exists()


@pytest.mark.parametrize("dialect", ["smiv1", "smiv2"])
@pytest.mark.parametrize("earley", [False, True], ids=["lalr", "earley"])
@pytest.mark.parametrize(
    "clause,comma_column,providers",
    [
        ("parent, FROM P parent FROM Q", 15, ("P", "Q")),
        ("parent FROM Q parent, FROM P", 29, ("Q", "P")),
        ("parent, FROM Q parent FROM P", 15, ("Q", "P")),
        ("parent FROM P parent, FROM Q", 29, ("P", "Q")),
        ("parent, FROM P parent, FROM Q", 15, ("P", "Q")),
    ],
)
def test_conflicting_providers_fail_at_recovered_comma(
    monkeypatch, dialect, earley, clause, comma_column, providers
):
    parser, _ = _tracked(monkeypatch, dialect, earley)
    with pytest.raises(ParseError) as excinfo:
        parser.parse(_module(clause), permissive=True)
    error = excinfo.value
    assert (error.line, error.column, error.token) == (2, comma_column, ",")
    assert "parent" in error.hint
    assert all(provider in error.hint for provider in providers)


@pytest.mark.parametrize("dialect", ["smiv1", "smiv2"])
@pytest.mark.parametrize("earley", [False, True], ids=["lalr", "earley"])
@pytest.mark.parametrize(
    "clause,expected",
    [
        ("parent, FROM P parent FROM P", {"P": ["parent"]}),
        ("parent FROM P parent, FROM P", {"P": ["parent"]}),
        ("parent, FROM P parent, FROM P", {"P": ["parent"]}),
        ("parent FROM P parent FROM Q", {"P": ["parent"], "Q": ["parent"]}),
        (
            "other, FROM R parent FROM P parent FROM Q",
            {"R": ["other"], "P": ["parent"], "Q": ["parent"]},
        ),
        ("parent, FROM P Parent FROM Q", {"P": ["parent"], "Q": ["Parent"]}),
    ],
)
def test_new_recovery_checks_only_exact_recovered_symbols(
    monkeypatch, dialect, earley, clause, expected
):
    parser, _ = _tracked(monkeypatch, dialect, earley)
    assert parser.parse(_module(clause), permissive=True).imports == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "clauses,expected_oid",
    [
        ("parent, FROM P parent FROM Q", None),
        ("parent, FROM Q parent FROM P", None),
        ("parent, FROM P parent FROM P", "1.3.6.1.4.1.4444.42"),
        ("parent FROM P parent FROM Q", "1.3.6.1.4.1.5555.42"),
        ("other, FROM P parent FROM P parent FROM Q", "1.3.6.1.4.1.5555.42"),
        ("parent, FROM P Parent FROM Q", "1.3.6.1.4.1.4444.42"),
    ],
)
async def test_recovered_symbol_provider_ambiguity_has_no_output(
    tmp_path: Path, clauses, expected_oid
):
    source = tmp_path / "src"
    source.mkdir()
    for name, text in {
        "P": (
            "P DEFINITIONS ::= BEGIN parent OBJECT IDENTIFIER ::= { enterprises 4444 } "
            "other OBJECT IDENTIFIER ::= { enterprises 4445 } END"
        ),
        "Q": (
            "Q DEFINITIONS ::= BEGIN parent OBJECT IDENTIFIER ::= { enterprises 5555 } "
            "Parent OBJECT IDENTIFIER ::= { enterprises 5556 } END"
        ),
        "TEST-MIB": _module(clauses),
    }.items():
        (source / (name + ".mib")).write_text(text, encoding="utf-8")

    out = tmp_path / "out"
    compiler = MibCompiler(
        CompilerConfig(
            output_dir=out,
            cache_dir=tmp_path / "cache",
            emit_manifest=True,
            emit_oid_index=True,
            reproducible=True,
            permissive=True,
        )
    ).add_reader(FileReader(str(source)))
    rows = {r.name: r for r in await compiler.compile("TEST-MIB", "P", "Q")}
    output = out / "TEST-MIB.json"
    index = json.loads((out / OID_INDEX_FILENAME).read_bytes())["oids"]
    if expected_oid is None:
        assert rows["TEST-MIB"].status == "failed"
        assert "parent" in (rows["TEST-MIB"].error or "")
        assert not output.exists()
        assert all(entry["module"] != "TEST-MIB" for entry in index.values())
    else:
        assert rows["TEST-MIB"].status == "compiled"
        assert json.loads(output.read_bytes())["objects"]["leaf"]["oid"] == expected_oid
        assert index[expected_oid]["module"] == "TEST-MIB"
        assert index[expected_oid]["object"] == "leaf"
