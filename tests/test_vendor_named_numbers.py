"""A permissive spelling exception for named numbers, not for identifiers (#78)."""

from typing import Literal

import pytest
from lark import UnexpectedInput

from trishul_smi.errors import ParseError
from trishul_smi.parser.diagnostics import HINT_UNDERSCORE_IDENTIFIER
from trishul_smi.parser.smi_parser import SmiParser


@pytest.fixture(params=["smiv1", "smiv2"])
def dialect(request):
    return request.param


@pytest.fixture(params=["lalr", "earley"])
def parser(request, monkeypatch, dialect):
    parser = SmiParser(dialect=dialect)
    real = parser._get_parser

    class Fail:
        def parse(self, _: str):
            raise UnexpectedInput()

    def choose(dialect: Literal["smiv1", "smiv2"], earley: bool = False):
        if request.param == "earley" and not earley:
            return Fail()
        return real(dialect, earley)

    monkeypatch.setattr(parser, "_get_parser", choose)
    return parser


def mib(declaration: str) -> str:
    return f"LABEL-MIB DEFINITIONS ::= BEGIN\n{declaration}\nEND"


@pytest.mark.parametrize(
    ("syntax", "kind", "number"), [("INTEGER", "enum", -2), ("BITS", "bits", 2)]
)
def test_internal_underscore_in_named_label_preserves_source(parser, syntax, kind, number):
    source = mib(
        f"State ::= {syntax} {{ up(0),\n bcast_probe_response({number}),\n"
        " IOP_TK(3),\n bcast_probe_response(4) }"
    )
    with pytest.raises(ParseError) as exc:
        parser.parse(source)
    assert (exc.value.line, exc.value.column, exc.value.token) == (3, 7, "_")
    assert exc.value.hint == HINT_UNDERSCORE_IDENTIFIER
    module = parser.parse(source, permissive=True)
    assert module.types["State"].constraints == {
        "kind": kind,
        "data": [
            ["up", 0],
            ["bcast_probe_response", number],
            ["IOP_TK", 3],
            ["bcast_probe_response", 4],
        ],
    }
    warnings = [w for w in module.warnings if "internal underscore" in w]
    assert len(warnings) == 3
    assert "line 3" in warnings[0] and "bcast_probe_response" in warnings[0]
    assert "line 4" in warnings[1] and "IOP_TK" in warnings[1]
    assert "line 5" in warnings[2] and "bcast_probe_response" in warnings[2]
    assert any("uppercase" in w and "IOP_TK" in w for w in module.warnings)
    assert module.parser_warnings == module.warnings


@pytest.mark.parametrize(
    "declaration",
    [
        "State ::= INTEGER { _first(1) }",
        "State ::= BITS { last_(1) }",
        "State ::= INTEGER { double__sep(2) }",
        "State ::= BITS { bad_pos(-1) }",
        'State ::= INTEGER { "bad_name"(2) }',
        "State ::= INTEGER { 1_bad(2) }",
        "State ::= INTEGER { not _one(1) }",
        "bad_oid OBJECT IDENTIFIER ::= { 1 3 }",
        "State ::= SEQUENCE { bad_field INTEGER }",
        "State ::= OCTET STRING { not_an_integer(2) }",
        "State ::= Opaque { not_an_integer(2) }",
        "State ::= Alias { not_a_proven_integer(2) }",
    ],
)
def test_internal_underscore_remains_scoped(parser, declaration):
    for permissive in (False, True):
        with pytest.raises(ParseError):
            parser.parse(mib(declaration), permissive=permissive)


def test_comment_still_delimits_label(parser):
    source = mib("State ::= BITS { ssl3_0-- note --(0), tls1_2(1) }")
    got = parser.parse(source, permissive=True)
    assert got.types["State"].constraints == {
        "kind": "bits",
        "data": [["ssl3_0", 0], ["tls1_2", 1]],
    }
    assert len(got.warnings) == 2


def test_standard_labels_and_constraints_are_unchanged(parser):
    source = mib("State ::= INTEGER { up(1), down(2) }\nLimit ::= INTEGER (-2..7)")
    strict = parser.parse(source)
    assert strict == parser.parse(source, permissive=True)
    assert not strict.warnings
    assert strict.types["Limit"].constraints == {"kind": "range", "data": [[-2, 7]]}
