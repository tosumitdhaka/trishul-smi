"""Tests for contextual, actionable MIB parse failure diagnostics (issue #47)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from lark import Token, UnexpectedEOF, UnexpectedToken
from typer.testing import CliRunner

from trishul_smi.cli.main import app
from trishul_smi.errors import ParseError
from trishul_smi.parser.diagnostics import (
    HINT_MISSING_END,
    HINT_NOT_A_MIB,
    HINT_UNDERSCORE_IDENTIFIER,
    HINT_UPPERCASE_DESCRIPTOR,
    HINT_UPPERCASE_NAMED_NUMBER,
    build_parse_error,
)
from trishul_smi.parser.smi_parser import SmiParser

runner = CliRunner()


# ---------------------------------------------------------------------------
# Backwards compatibility
# ---------------------------------------------------------------------------


class TestParseErrorCompatibility:
    def test_plain_construction_preserves_defaults(self) -> None:
        err = ParseError("unexpected token at line 42")
        assert str(err) == "unexpected token at line 42"
        assert err.line is None
        assert err.column is None
        assert err.token is None
        assert err.expected == ()
        assert err.hint is None
        assert err.excerpt is None


# ---------------------------------------------------------------------------
# Pattern 1: Uppercase-initial named-number / BITS labels (MIMOSA case)
# ---------------------------------------------------------------------------


class TestUppercaseNamedNumberHint:
    def test_mimosa_integer_enum_uppercase_label(self) -> None:
        mib = """MIMOSA-MMP-ALARM-MIB DEFINITIONS ::= BEGIN
IMPORTS
    OBJECT-TYPE
        FROM SNMPv2-SMI;

mimosaAlarmSeverity OBJECT-TYPE
    SYNTAX INTEGER {
        cleared(1),
        Indeterminate(2),
        critical(3)
    }
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Alarm severity."
    ::= { iso 1 }
END
"""
        with pytest.raises(ParseError) as exc_info:
            SmiParser().parse(mib)

        err = exc_info.value
        assert err.hint == HINT_UPPERCASE_NAMED_NUMBER
        assert err.line == 9
        assert err.column == 9
        assert err.token == "Indeterminate"
        assert err.excerpt is not None
        assert "9 |         Indeterminate(2)," in err.excerpt
        assert "^" in err.excerpt
        # Caret aligns directly beneath the 'I' in Indeterminate
        caret_line = err.excerpt.splitlines()[-1]
        source_line = err.excerpt.splitlines()[-2]
        assert caret_line.index("^") == source_line.index("Indeterminate")
        assert HINT_UPPERCASE_NAMED_NUMBER in str(err)
        assert "Line 9, col 9" in str(err)

    def test_bits_uppercase_label(self) -> None:
        mib = """BITS-TEST-MIB DEFINITIONS ::= BEGIN
IMPORTS
    OBJECT-TYPE
        FROM SNMPv2-SMI;

statusFlags OBJECT-TYPE
    SYNTAX BITS {
        linkUp(0),
        LinkDown(1)
    }
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Status flags."
    ::= { iso 1 }
END
"""
        with pytest.raises(ParseError) as exc_info:
            SmiParser().parse(mib)

        err = exc_info.value
        assert err.hint == HINT_UPPERCASE_NAMED_NUMBER
        assert err.line == 9
        assert err.column == 9
        assert err.token == "LinkDown"
        assert err.excerpt is not None
        assert "LinkDown(1)" in err.excerpt
        assert "^" in err.excerpt

    def test_first_item_uppercase_label_in_integer_enum(self) -> None:
        mib = """FIRST-ENUM-MIB DEFINITIONS ::= BEGIN
IMPORTS OBJECT-TYPE FROM SNMPv2-SMI;
myObj OBJECT-TYPE
    SYNTAX INTEGER { Active(1), standby(2) }
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Test"
    ::= { iso 1 }
END
"""
        with pytest.raises(ParseError) as exc_info:
            SmiParser().parse(mib)

        err = exc_info.value
        assert err.hint == HINT_UPPERCASE_NAMED_NUMBER
        assert err.line == 4
        assert err.token == "Active"
        assert err.excerpt is not None
        assert "^" in err.excerpt

    def test_bit_string_uppercase_label(self) -> None:
        mib = """BITSTR-MIB DEFINITIONS ::= BEGIN
IMPORTS OBJECT-TYPE FROM SNMPv2-SMI;
myObj OBJECT-TYPE
    SYNTAX BIT STRING {
        ok(0),
        Fail(1)
    }
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Test"
    ::= { iso 1 }
END
"""
        with pytest.raises(ParseError) as exc_info:
            SmiParser().parse(mib)

        err = exc_info.value
        assert err.hint == HINT_UPPERCASE_NAMED_NUMBER
        assert err.token == "Fail"
        assert err.line == 6


# ---------------------------------------------------------------------------
# Pattern 2: Underscore in identifier / label
# ---------------------------------------------------------------------------


class TestUnderscoreIdentifierHint:
    def test_underscore_in_enum_label(self) -> None:
        mib = """UNDERSCORE-ENUM-MIB DEFINITIONS ::= BEGIN
IMPORTS OBJECT-TYPE FROM SNMPv2-SMI;
linkState OBJECT-TYPE
    SYNTAX INTEGER {
        link_up(1),
        linkDown(2)
    }
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Link state"
    ::= { iso 1 }
END
"""
        with pytest.raises(ParseError) as exc_info:
            SmiParser().parse(mib)

        err = exc_info.value
        assert err.hint == HINT_UNDERSCORE_IDENTIFIER
        assert err.line == 5
        assert err.column == 13
        assert err.token == "_"
        assert err.excerpt is not None
        assert "link_up(1)," in err.excerpt
        assert HINT_UNDERSCORE_IDENTIFIER in str(err)

    def test_underscore_in_object_name(self) -> None:
        mib = """UNDERSCORE-OBJ-MIB DEFINITIONS ::= BEGIN
IMPORTS OBJECT-TYPE, Integer32 FROM SNMPv2-SMI;
my_obj OBJECT-TYPE
    SYNTAX Integer32
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Test"
    ::= { iso 1 }
END
"""
        with pytest.raises(ParseError) as exc_info:
            SmiParser().parse(mib)

        err = exc_info.value
        assert err.hint == HINT_UNDERSCORE_IDENTIFIER
        assert err.line == 3
        assert err.column == 3
        assert err.token == "_"
        assert err.excerpt is not None
        assert "my_obj OBJECT-TYPE" in err.excerpt

    def test_leading_underscore_identifier(self) -> None:
        mib = """LEAD-UNDERSCORE-MIB DEFINITIONS ::= BEGIN
IMPORTS OBJECT-TYPE, Integer32 FROM SNMPv2-SMI;
_badObj OBJECT-TYPE
    SYNTAX Integer32
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Test"
    ::= { iso 1 }
END
"""
        with pytest.raises(ParseError) as exc_info:
            SmiParser().parse(mib)

        err = exc_info.value
        assert err.hint == HINT_UNDERSCORE_IDENTIFIER
        assert err.line == 3
        assert err.column == 1
        assert err.token == "_"


# ---------------------------------------------------------------------------
# Pattern 3: Missing END on EOF
# ---------------------------------------------------------------------------


class TestMissingEndHint:
    def test_missing_end_at_eof(self) -> None:
        mib = """UNCLOSED-MIB DEFINITIONS ::= BEGIN
IMPORTS OBJECT-TYPE, Integer32 FROM SNMPv2-SMI;
myObj OBJECT-TYPE
    SYNTAX Integer32
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Test"
    ::= { iso 1 }
"""
        with pytest.raises(ParseError) as exc_info:
            SmiParser().parse(mib)

        err = exc_info.value
        assert err.hint == HINT_MISSING_END
        assert err.token == "<EOF>"
        assert err.line == 8
        assert err.excerpt is not None
        assert "::= { iso 1 }" in err.excerpt
        assert HINT_MISSING_END in str(err)

    def test_missing_end_after_macro_block(self) -> None:
        mib = """MACRO-UNCLOSED-MIB DEFINITIONS ::= BEGIN
IMPORTS OBJECT-TYPE, Integer32 FROM SNMPv2-SMI;
MY-MACRO MACRO ::= BEGIN
    TYPE NOTATION ::= empty
    VALUE NOTATION ::= value(VALUE INTEGER)
END
myObj OBJECT-TYPE
    SYNTAX Integer32
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Test"
    ::= { iso 1 }
"""
        with pytest.raises(ParseError) as exc_info:
            SmiParser().parse(mib)

        err = exc_info.value
        assert err.hint == HINT_MISSING_END
        assert err.token == "<EOF>"


# ---------------------------------------------------------------------------
# Misleading-token edge cases (must NOT misclassify)
# ---------------------------------------------------------------------------


class TestMisleadingTokenEdgeCases:
    def test_uppercase_object_name_outside_enum_not_misclassified(self) -> None:
        mib = """OUTSIDE-ENUM-MIB DEFINITIONS ::= BEGIN
IMPORTS OBJECT-TYPE, Integer32 FROM SNMPv2-SMI;
MyObj OBJECT-TYPE
    SYNTAX Integer32
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Test"
    ::= { iso 1 }
END
"""
        with pytest.raises(ParseError) as exc_info:
            SmiParser().parse(mib)

        err = exc_info.value
        assert err.hint == HINT_UPPERCASE_DESCRIPTOR
        assert err.line == 3
        assert err.excerpt is not None

    def test_uppercase_in_oid_braces_not_misclassified(self) -> None:
        mib = """OID-BRACE-MIB DEFINITIONS ::= BEGIN
IMPORTS OBJECT-TYPE, Integer32 FROM SNMPv2-SMI;
myObj OBJECT-TYPE
    SYNTAX Integer32
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Test"
    ::= { UpperParent 1 }
END
"""
        with pytest.raises(ParseError) as exc_info:
            SmiParser().parse(mib)

        err = exc_info.value
        assert err.hint == HINT_UPPERCASE_DESCRIPTOR
        assert err.line == 8
        assert err.token == "UpperParent"

    def test_uppercase_enum_in_description_string_does_not_misclassify(self) -> None:
        mib = """DESC-FAKE-ENUM-MIB DEFINITIONS ::= BEGIN
IMPORTS OBJECT-TYPE, Integer32 FROM SNMPv2-SMI;
firstObj OBJECT-TYPE
    SYNTAX Integer32
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Example: SYNTAX INTEGER { Upper(1)"
    ::= { iso 1 }

BadName OBJECT-TYPE
    SYNTAX Integer32
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Unrelated error"
    ::= { iso 2 }
END
"""
        with pytest.raises(ParseError) as exc_info:
            SmiParser().parse(mib)

        err = exc_info.value
        assert err.hint == HINT_UPPERCASE_DESCRIPTOR
        assert err.line == 10

    def test_uppercase_enum_in_comment_does_not_misclassify(self) -> None:
        mib = """COMMENT-FAKE-ENUM-MIB DEFINITIONS ::= BEGIN
IMPORTS OBJECT-TYPE, Integer32 FROM SNMPv2-SMI;
-- SYNTAX INTEGER { Upper(1)
BadName OBJECT-TYPE
    SYNTAX Integer32
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Unrelated error"
    ::= { iso 1 }
END
"""
        with pytest.raises(ParseError) as exc_info:
            SmiParser().parse(mib)

        err = exc_info.value
        assert err.hint == HINT_UPPERCASE_DESCRIPTOR
        assert err.line == 4

    def test_missing_comma_before_uppercase_not_misclassified(self) -> None:
        mib = """MISSING-COMMA-MIB DEFINITIONS ::= BEGIN
IMPORTS OBJECT-TYPE FROM SNMPv2-SMI;
myObj OBJECT-TYPE
    SYNTAX INTEGER {
        normal(1)
        Critical(2)
    }
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Test"
    ::= { iso 1 }
END
"""
        with pytest.raises(ParseError) as exc_info:
            SmiParser().parse(mib)

        err = exc_info.value
        # Parser expects ',' or '}', not LOWER_ID — must not falsely emit uppercase-label hint.
        assert err.hint is None
        assert err.line == 6

    def test_unclosed_enum_followed_by_clause_keyword_not_misclassified(self) -> None:
        mib = """UNCLOSED-ENUM-MIB DEFINITIONS ::= BEGIN
IMPORTS OBJECT-TYPE FROM SNMPv2-SMI;
myObj OBJECT-TYPE
    SYNTAX INTEGER {
        up(1),
        down(2),
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Missing closing brace"
    ::= { iso 1 }
END
"""
        with pytest.raises(ParseError) as exc_info:
            SmiParser().parse(mib)

        err = exc_info.value
        assert err.hint is None
        assert err.line == 7
        assert err.token == "MAX-ACCESS"

    def test_truncated_mid_enum_eof_does_not_emit_missing_end_hint(self) -> None:
        mib = """TRUNCATED-ENUM-MIB DEFINITIONS ::= BEGIN
IMPORTS OBJECT-TYPE FROM SNMPv2-SMI;
myObj OBJECT-TYPE
    SYNTAX INTEGER {
        up(1),
"""
        with pytest.raises(ParseError) as exc_info:
            SmiParser().parse(mib)

        err = exc_info.value
        assert err.token == "<EOF>"
        assert err.hint is None


# ---------------------------------------------------------------------------
# Generic fallback & expected-token cleanup
# ---------------------------------------------------------------------------


class TestGenericFallback:
    def test_unrecognized_syntax_error_has_no_hint_and_accurate_excerpt(self) -> None:
        mib = """GENERIC-ERR-MIB DEFINITIONS ::= BEGIN
IMPORTS OBJECT-TYPE FROM SNMPv2-SMI;
myObj OBJECT-TYPE
    SYNTAX ::=
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Test"
    ::= { iso 1 }
END
"""
        with pytest.raises(ParseError) as exc_info:
            SmiParser().parse(mib)

        err = exc_info.value
        assert err.hint is None
        assert err.line == 4
        assert err.column == 12
        assert err.token == "::="
        assert 0 < len(err.expected) <= 6
        assert all(not tok.startswith("__ANON_") for tok in err.expected)
        assert err.excerpt is not None
        assert "4 |     SYNTAX ::=" in err.excerpt
        assert "^" in err.excerpt
        assert "Expected:" in str(err)


# ---------------------------------------------------------------------------
# Line-number preservation after _strip_macro_bodies()
# ---------------------------------------------------------------------------


class TestMacroBodyLinePreservation:
    def test_line_number_preserved_after_multiline_macro_body(self) -> None:
        mib = """MACRO-LINE-MIB DEFINITIONS ::= BEGIN
IMPORTS OBJECT-TYPE FROM SNMPv2-SMI;

CUSTOM-MACRO MACRO ::= BEGIN
    TYPE NOTATION ::=
        "SYNTAX" type(ObjectSyntax)
        "STATUS" Status
    VALUE NOTATION ::= value(VALUE ObjectName)
END

myObj OBJECT-TYPE
    SYNTAX INTEGER {
        ok(1),
        BadLabel(2)
    }
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "After macro"
    ::= { iso 1 }
END
"""
        with pytest.raises(ParseError) as exc_info:
            SmiParser().parse(mib)

        err = exc_info.value
        assert err.line == 14
        assert err.column == 9
        assert err.token == "BadLabel"
        assert err.hint == HINT_UPPERCASE_NAMED_NUMBER
        assert err.excerpt is not None
        assert "14 |         BadLabel(2)" in err.excerpt


# ---------------------------------------------------------------------------
# Direct unit tests for diagnostics edge cases
# ---------------------------------------------------------------------------


class TestDiagnosticsHelperEdgeCases:
    def test_unexpected_token_object(self) -> None:
        source = "TEST-MIB DEFINITIONS ::= BEGIN\nSYNTAX INTEGER { Bad(1) }\nEND\n"
        pos = source.index("Bad")
        exc = UnexpectedToken(
            Token("UPPER_ID", "Bad", start_pos=pos, line=2, column=18),
            expected={"LOWER_ID", "RBRACE", "__ANON_0"},
        )
        err = build_parse_error(exc, source, "smiv2")
        assert err.line == 2
        assert err.column == 18
        assert err.token == "Bad"
        assert err.hint == HINT_UPPERCASE_NAMED_NUMBER
        assert err.expected == ("'}'", "lowercase identifier")

    def test_tab_indented_excerpt_preserves_caret_alignment(self) -> None:
        mib = (
            "TAB-MIB DEFINITIONS ::= BEGIN\r\n"
            "IMPORTS OBJECT-TYPE FROM SNMPv2-SMI;\r\n"
            "myObj OBJECT-TYPE\r\n"
            "\tSYNTAX INTEGER {\r\n"
            "\t\tBadLabel(1)\r\n"
            "\t}\r\n"
            "\tMAX-ACCESS read-only\r\n"
            "\tSTATUS current\r\n"
            '\tDESCRIPTION "tabbed"\r\n'
            "\t::= { iso 1 }\r\n"
            "END\r\n"
        )
        with pytest.raises(ParseError) as exc_info:
            SmiParser().parse(mib)

        err = exc_info.value
        assert err.line == 5
        assert err.column == 3
        assert err.hint == HINT_UPPERCASE_NAMED_NUMBER
        assert err.excerpt is not None
        caret_line = err.excerpt.splitlines()[-1]
        assert "\t\t^" in caret_line

    def test_unexpected_eof_on_empty_source(self) -> None:
        exc = UnexpectedEOF(expected=["UPPER_ID"])
        err = build_parse_error(exc, "", "smiv1")
        assert err.token == "<EOF>"
        assert err.hint == HINT_NOT_A_MIB
        assert err.excerpt is None

    def test_unexpected_token_dollar_end_treated_as_eof(self) -> None:
        source = "EOF-TOK-MIB DEFINITIONS ::= BEGIN\nmyObj OBJECT IDENTIFIER ::= { iso 1 }\n"
        exc = UnexpectedToken(Token("$END", ""), expected={"END"})
        err = build_parse_error(exc, source, "smiv2")
        assert err.token == "<EOF>"
        assert err.line == 2
        assert err.hint == HINT_MISSING_END
        assert err.excerpt is not None


# ---------------------------------------------------------------------------
# CLI integration: tsmi compile & tsmi lint (text + JSON)
# ---------------------------------------------------------------------------


class TestCliParseDiagnostics:
    def _write_broken_mib(self, tmp_path: Path) -> Path:
        mib_dir = tmp_path / "mibs"
        mib_dir.mkdir()
        (mib_dir / "MIMOSA-TEST-MIB.mib").write_text(
            """MIMOSA-TEST-MIB DEFINITIONS ::= BEGIN
IMPORTS OBJECT-TYPE FROM SNMPv2-SMI;
alarmSeverity OBJECT-TYPE
    SYNTAX INTEGER {
        cleared(1),
        Critical(2)
    }
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Severity"
    ::= { iso 1 }
END
""",
            encoding="utf-8",
        )
        return mib_dir

    def test_cli_compile_surfaces_contextual_hint(self, tmp_path: Path) -> None:
        mib_dir = self._write_broken_mib(tmp_path)
        out_dir = tmp_path / "out"
        result = runner.invoke(
            app,
            [
                "compile",
                "MIMOSA-TEST-MIB",
                "--mib-dir",
                str(mib_dir),
                "--output-dir",
                str(out_dir),
                "--cache-dir",
                "",
            ],
        )
        assert result.exit_code == 1
        normalized = " ".join(result.output.split())
        assert HINT_UPPERCASE_NAMED_NUMBER in normalized
        assert "Critical" in result.output

    def test_cli_lint_text_surfaces_contextual_hint(self, tmp_path: Path) -> None:
        mib_dir = self._write_broken_mib(tmp_path)
        result = runner.invoke(
            app,
            [
                "lint",
                "MIMOSA-TEST-MIB",
                "--mib-dir",
                str(mib_dir),
                "--cache-dir",
                "",
            ],
        )
        assert result.exit_code == 1
        assert "Unresolved modules:" in result.output
        assert "MIMOSA-TEST-MIB" in result.output
        assert HINT_UPPERCASE_NAMED_NUMBER in result.output
        assert "Critical(2)" in result.output

    def test_cli_lint_json_includes_additive_parse_diagnostics(self, tmp_path: Path) -> None:
        mib_dir = self._write_broken_mib(tmp_path)
        result = runner.invoke(
            app,
            [
                "lint",
                "MIMOSA-TEST-MIB",
                "--mib-dir",
                str(mib_dir),
                "--cache-dir",
                "",
                "--format",
                "json",
            ],
        )
        assert result.exit_code == 1
        payload = json.loads(result.stdout)
        # Existing resolve_errors string contract preserved
        assert "MIMOSA-TEST-MIB" in payload["resolve_errors"]
        assert HINT_UPPERCASE_NAMED_NUMBER in payload["resolve_errors"]["MIMOSA-TEST-MIB"]
        # Additive structured parse_diagnostics populated
        assert "parse_diagnostics" in payload
        diag = payload["parse_diagnostics"]["MIMOSA-TEST-MIB"]
        assert diag["line"] == 6
        assert diag["col"] == 9
        assert diag["token"] == "Critical"
        assert diag["hint"] == HINT_UPPERCASE_NAMED_NUMBER
        assert diag["excerpt"] is not None
        assert "Critical(2)" in diag["excerpt"]
        assert isinstance(diag["expected"], list)

    def test_cli_compile_escapes_brackets_in_error_excerpt(self, tmp_path: Path) -> None:
        mib_dir = tmp_path / "mibs"
        mib_dir.mkdir()
        (mib_dir / "BRACKET-ERR-MIB.mib").write_text(
            """BRACKET-ERR-MIB DEFINITIONS ::= BEGIN
IMPORTS OBJECT-TYPE FROM SNMPv2-SMI;
myObj OBJECT-TYPE
    SYNTAX [APPLICATION 0] INTEGER { BadLabel(1) }
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Tagged enum with brackets"
    ::= { iso 1 }
END
""",
            encoding="utf-8",
        )
        out_dir = tmp_path / "out"
        result = runner.invoke(
            app,
            [
                "compile",
                "BRACKET-ERR-MIB",
                "--mib-dir",
                str(mib_dir),
                "--output-dir",
                str(out_dir),
                "--cache-dir",
                "",
            ],
        )
        assert result.exit_code == 1
        normalized = " ".join(result.output.split())
        assert "[APPLICATION 0]" in normalized
        assert HINT_UPPERCASE_NAMED_NUMBER in normalized
