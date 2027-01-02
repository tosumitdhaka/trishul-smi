"""Comprehensive regression tests for PR 2: Parser, Transformer & Linter Correctness."""

from __future__ import annotations

import logging
from pathlib import Path
from unittest.mock import patch

import pytest

from tests.helpers import MockReader
from trishul_smi.config import CompilerConfig
from trishul_smi.lint import (
    CheckId,
    FixStatus,
    LintFinding,
    Severity,
    _block_span,
    _check_missing_imports,
    _fix_imports_text,
    _parse_imports_block,
    _resolve_base_type,
    run_lint,
)
from trishul_smi.models.mib_module import MibModule
from trishul_smi.models.mib_object import MibObject
from trishul_smi.models.mib_type import MibType
from trishul_smi.parser.smi_parser import (
    SmiParser,
    _detect_dialect,
    _find_comment_start,
    _mask_quotes_and_comments,
    _normalize_wrapped_comments,
    _strip_macro_bodies,
)
from trishul_smi.resolver.cache import MibCache
from trishul_smi.resolver.oid_resolver import resolve_oids

# ---------------------------------------------------------------------------
# 1. Preprocessor, Macro Stripping & Dialect Detection
# ---------------------------------------------------------------------------


class TestPreprocessorAndDialect:
    def test_normalize_wrapped_comments_is_fallback_only(self) -> None:
        valid_mib = """
VALID-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY, Integer32 FROM SNMPv2-SMI ;
validMIB MODULE-IDENTITY
    LAST-UPDATED "202001010000Z"
    ORGANIZATION "Test"
    CONTACT-INFO "test@example.com"
    DESCRIPTION  "Valid MIB."
    ::= { 1 3 }
END
"""
        with patch(
            "trishul_smi.parser.smi_parser._normalize_wrapped_comments",
            wraps=_normalize_wrapped_comments,
        ) as spy:
            mod = SmiParser().parse(valid_mib)
            assert mod.name == "VALID-MIB"
            spy.assert_not_called()

    def test_normalize_wrapped_comments_tab_expansion_and_keyword_exclusion(self) -> None:
        # '\tfirst Integer32,\t' has raw len 18, but visual width 32 after expandtabs().
        # A 20-space indent (< 32) must NOT match, while a 32-space indent (>= 32) MUST.
        text_under = "\tfirst Integer32,\t-- wrapped\n" + (" " * 20) + "notwrapped\n"
        assert "-- notwrapped" not in _normalize_wrapped_comments(text_under)
        text_tab = "\tfirst Integer32,\t-- wrapped\n" + (" " * 32) + "continuation\n"
        norm_tab = _normalize_wrapped_comments(text_tab)
        assert "-- continuation" in norm_tab

        text_kw = (
            "    first Integer32, -- inline comment\n"
            "                     second INTEGER\n"
            "                     sym FROM OTHER-MIB\n"
            "                     myObj OBJECT-TYPE\n"
        )
        norm_kw = _normalize_wrapped_comments(text_kw)
        assert "-- second INTEGER" not in norm_kw
        assert "-- sym FROM OTHER-MIB" not in norm_kw
        assert "-- myObj OBJECT-TYPE" not in norm_kw

    def test_find_comment_start_backslash_parity_and_asn1_quotes(self) -> None:
        # Even backslashes before quote closes the string -> comment detected.
        col, in_q = _find_comment_start('    DESCRIPTION "foo\\\\" -- trailing', False)
        assert col == 24
        assert in_q is False

        # Literal trailing backslash in ASN.1 string -> closes before comment.
        col2, in_q2 = _find_comment_start('    DESCRIPTION "C:\\" -- trailing', False)
        assert col2 == 22
        assert in_q2 is False

        # ASN.1 "" escaped quote stays inside string -> -- inside is NOT a comment.
        col3, in_q3 = _find_comment_start('    DESCRIPTION "say ""--not"" ok" -- real', False)
        assert col3 == 35
        assert in_q3 is False

    def test_quoted_string_asn1_double_quotes_and_trailing_backslash(self) -> None:
        mib = """
QUOTE-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY, OBJECT-TYPE, Integer32 FROM SNMPv2-SMI ;
quoteMIB MODULE-IDENTITY
    LAST-UPDATED "202001010000Z"
    ORGANIZATION "Test ""Quoted"" Org"
    CONTACT-INFO "C:\\path\\"
    DESCRIPTION  "Has ""embedded"" quotes and trailing backslash \\"
    ::= { 1 3 }
END
"""
        masked = _mask_quotes_and_comments(mib)
        assert len(masked) == len(mib)
        assert "embedded" not in masked

        mod = SmiParser().parse(mib)
        assert mod.organization == 'Test "Quoted" Org'
        assert mod.contactinfo == "C:\\path\\"
        assert mod.description == 'Has "embedded" quotes and trailing backslash \\'

    def test_unquote_preserves_literal_backslash_before_escaped_quote(self) -> None:
        mib = """
BS-QUOTE-MIB DEFINITIONS ::= BEGIN
IMPORTS MODULE-IDENTITY FROM SNMPv2-SMI ;
bsMIB MODULE-IDENTITY
    LAST-UPDATED "202001010000Z"
    ORGANIZATION "Test"
    CONTACT-INFO "test@example.com"
    DESCRIPTION  "path\\""quoted"
    ::= { 1 3 }
END
"""
        mod = SmiParser().parse(mib)
        assert mod.description == 'path\\"quoted'

    def test_strip_macro_bodies_boundaries_and_single_line_macro(self) -> None:
        # Hyphenated identifiers like MY-END must not terminate MACRO stripping early,
        # and a single-line macro must emit "MACRO ::= BEGIN END" (not "BEGINEND").
        src = (
            "SINGLE-MACRO-MIB DEFINITIONS ::= BEGIN\n"
            "FOO-MACRO MACRO ::= BEGIN TYPE NOTATION ::= MY-END VALUE NOTATION ::= empty END\n"
            "END\n"
        )
        stripped, syms = _strip_macro_bodies(src)
        assert "MACRO ::= BEGIN END" in stripped
        assert "BEGINEND" not in stripped
        assert "MY-END" in syms
        mod = SmiParser(dialect="smiv2").parse(src)
        assert mod.name == "SINGLE-MACRO-MIB"

    def test_detect_dialect_recognizes_smiv2_constructs_with_non_marker_imports(self) -> None:
        # Imports only from CUSTOM-MIB (not in SMIv2_MARKERS), but uses TEXTUAL-CONVENTION,
        # OBJECT-GROUP, or NOTIFICATION-GROUP.
        for construct_body in (
            'MyTc ::= TEXTUAL-CONVENTION STATUS current DESCRIPTION "tc" SYNTAX Integer32',
            'myGrp OBJECT-GROUP OBJECTS { x } STATUS current DESCRIPTION "g" ::= { 1 2 }',
            (
                "myNGrp NOTIFICATION-GROUP NOTIFICATIONS { n } "
                'STATUS current DESCRIPTION "ng" ::= { 1 3 }'
            ),
        ):
            mib = (
                "DIALECT-MIB DEFINITIONS ::= BEGIN\n"
                "IMPORTS mySym FROM CUSTOM-MIB ;\n"
                f"{construct_body}\n"
                "END\n"
            )
            assert _detect_dialect(mib) == "smiv2"

    def test_earley_fallback_logs_debug_message(self, caplog: pytest.LogCaptureFixture) -> None:
        from lark import UnexpectedInput

        mib = """
EARLEY-LOG-MIB DEFINITIONS ::= BEGIN
IMPORTS MODULE-IDENTITY FROM SNMPv2-SMI ;
eMIB MODULE-IDENTITY
    LAST-UPDATED "202001010000Z"
    ORGANIZATION "Test"
    CONTACT-INFO "test@example.com"
    DESCRIPTION  "Earley fallback log test."
    ::= { 1 3 }
END
"""
        parser = SmiParser()
        orig_get_parser = parser._get_parser

        class _FailingLALR:
            def parse(self, text: str) -> None:
                raise UnexpectedInput()

        def _fake_get_parser(dialect: str, earley: bool = False):  # type: ignore[no-untyped-def]
            if not earley:
                return _FailingLALR()
            return orig_get_parser(dialect, earley=True)  # type: ignore[arg-type]

        with (
            patch.object(parser, "_get_parser", side_effect=_fake_get_parser),
            caplog.at_level(logging.DEBUG, logger="trishul_smi.parser.smi_parser"),
        ):
            mod = parser.parse(mib)
        assert mod.name == "EARLEY-LOG-MIB"
        assert any("Earley" in rec.message for rec in caplog.records)


# ---------------------------------------------------------------------------
# 2. Grammar Fixes (smiv1.lark & smiv2.lark)
# ---------------------------------------------------------------------------


class TestGrammarFixes:
    def test_smiv1_min_max_range_and_builtin_constraints_and_bare_type_index(self) -> None:
        mib = """
V1-GRAMMAR-MIB DEFINITIONS ::= BEGIN
IMPORTS
    OBJECT-TYPE FROM RFC-1212
    Counter, Gauge, TimeTicks, Opaque, IpAddress FROM RFC1155-SMI ;

v1Int OBJECT-TYPE
    SYNTAX INTEGER (MIN..MAX)
    ACCESS read-only
    STATUS mandatory
    DESCRIPTION "MIN..MAX range in SMIv1."
    ::= { 1 3 6 1 4 1 999 1 }

v1Counter OBJECT-TYPE
    SYNTAX Counter (0..1000)
    ACCESS read-only
    STATUS mandatory
    ::= { 1 3 6 1 4 1 999 2 }

v1Gauge OBJECT-TYPE
    SYNTAX Gauge (0..500)
    ACCESS read-only
    STATUS mandatory
    ::= { 1 3 6 1 4 1 999 3 }

v1Ticks OBJECT-TYPE
    SYNTAX TimeTicks (0..9999)
    ACCESS read-only
    STATUS mandatory
    ::= { 1 3 6 1 4 1 999 4 }

v1Opaque OBJECT-TYPE
    SYNTAX Opaque (SIZE (0..64))
    ACCESS read-only
    STATUS mandatory
    ::= { 1 3 6 1 4 1 999 5 }

v1Row OBJECT-TYPE
    SYNTAX INTEGER { up(1), down(2) }
    ACCESS not-accessible
    STATUS mandatory
    INDEX { INTEGER, IpAddress, OCTET STRING }
    ::= { 1 3 6 1 4 1 999 6 }

v1Trap TRAP-TYPE
    ENTERPRISE v1Int
    VARIABLES { v1Counter, v1Gauge, }
    ::= 1

END
"""
        mod = SmiParser(dialect="smiv1").parse(mib)
        assert mod.objects["v1Int"].constraints == {"kind": "range", "data": [["MIN", "MAX"]]}
        assert mod.objects["v1Counter"].constraints == {"kind": "range", "data": [[0, 1000]]}
        assert mod.objects["v1Gauge"].constraints == {"kind": "range", "data": [[0, 500]]}
        assert mod.objects["v1Ticks"].constraints == {"kind": "range", "data": [[0, 9999]]}
        assert mod.objects["v1Opaque"].constraints == {"kind": "size", "data": [[0, 64]]}
        assert mod.objects["v1Row"].index == ["INTEGER", "IpAddress", "OCTET STRING"]
        assert mod.objects["v1Row"].constraints == {
            "kind": "enum",
            "data": [["up", 1], ["down", 2]],
        }
        assert mod.objects["v1Trap"].members == ["v1Counter", "v1Gauge"]

    def test_optional_status_and_description_trigger_lint_warnings(self) -> None:
        mib = """
OPT-CLAUSE-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY, OBJECT-TYPE, OBJECT-IDENTITY, NOTIFICATION-TYPE, Integer32
        FROM SNMPv2-SMI
    TEXTUAL-CONVENTION
        FROM SNMPv2-TC
    OBJECT-GROUP, NOTIFICATION-GROUP, MODULE-COMPLIANCE, AGENT-CAPABILITIES
        FROM SNMPv2-CONF ;

optMIB MODULE-IDENTITY
    LAST-UPDATED "202001010000Z"
    ORGANIZATION "Test"
    CONTACT-INFO "test@example.com"
    DESCRIPTION  "Optional STATUS/DESCRIPTION fixture."
    ::= { 1 3 6 1 4 1 9999 }

BareTc ::= TEXTUAL-CONVENTION
    SYNTAX Integer32

noStatusObj OBJECT-TYPE
    SYNTAX      BareTc
    MAX-ACCESS  read-only
    ::= { optMIB 1 }

noStatusId OBJECT-IDENTITY
    ::= { optMIB 2 }

noStatusNotif NOTIFICATION-TYPE
    ::= { optMIB 3 }

noStatusGrp OBJECT-GROUP
    OBJECTS { noStatusObj }
    ::= { optMIB 4 }

noStatusNGrp NOTIFICATION-GROUP
    NOTIFICATIONS { noStatusNotif }
    ::= { optMIB 5 }

noStatusComp MODULE-COMPLIANCE
    ::= { optMIB 6 }

noStatusCap AGENT-CAPABILITIES
    PRODUCT-RELEASE "1.0"
    ::= { optMIB 7 }

END
"""
        mod = SmiParser().parse(mib)
        assert mod.types["BareTc"].is_textual_convention is True
        assert mod.types["BareTc"].status is None
        assert mod.types["BareTc"].description is None
        assert mod.objects["noStatusObj"].status is None
        assert mod.objects["noStatusObj"].description is None

        import asyncio

        report = asyncio.run(
            run_lint(
                ["OPT-CLAUSE-MIB"], CompilerConfig(), readers=[MockReader({"OPT-CLAUSE-MIB": mib})]
            )
        )
        missing_status_syms = {
            f.symbol for f in report.findings if f.check is CheckId.MISSING_STATUS
        }
        missing_desc_syms = {
            f.symbol for f in report.findings if f.check is CheckId.MISSING_DESCRIPTION
        }
        expected = {
            "BareTc",
            "noStatusObj",
            "noStatusId",
            "noStatusNotif",
            "noStatusGrp",
            "noStatusNGrp",
            "noStatusComp",
            "noStatusCap",
        }
        assert expected.issubset(missing_status_syms)
        assert expected.issubset(missing_desc_syms)
        # TEXTUAL-CONVENTION import counts as used even with no STATUS/DESC/HINT.
        unused_syms = {f.symbol for f in report.findings if f.check is CheckId.UNUSED_IMPORT}
        assert "TEXTUAL-CONVENTION" not in unused_syms

    def test_identifiers_adjacent_to_double_dash_comments_and_signed_numbers(self) -> None:
        mib = """
ADJ-COMMENT-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY, OBJECT-TYPE, Integer32 FROM SNMPv2-SMI ;

adjMIB--comment right after LOWER_ID
    MODULE-IDENTITY
    LAST-UPDATED "202001010000Z"
    ORGANIZATION "Test"
    CONTACT-INFO "test@example.com"
    DESCRIPTION  "Adjacent comment and negative number test."
    ::= { 1 3 }

negObj OBJECT-TYPE
    SYNTAX      Integer32--comment right after UPPER_ID
                (-10..10)
    MAX-ACCESS  read-only
    STATUS      current
    DESCRIPTION "Negative range and DEFVAL."
    DEFVAL      { -5 }
    ::= { adjMIB 1 }

enumObj OBJECT-TYPE
    SYNTAX      INTEGER { neg(-1), pos(1) }
    MAX-ACCESS  read-only
    STATUS      current
    DESCRIPTION "Negative enum alongside an adjacent comment."
    ::= { adjMIB 2 }

END
"""
        mod = SmiParser().parse(mib)
        assert "adjMIB" in mod.objects
        assert mod.objects["negObj"].constraints == {"kind": "range", "data": [[-10, 10]]}
        assert mod.objects["enumObj"].constraints == {
            "kind": "enum",
            "data": [["neg", -1], ["pos", 1]],
        }

    def test_compliance_and_capabilities_optional_module_id_and_trailing_comma(self) -> None:
        mib = """
COMP-CAP-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY, OBJECT-TYPE, Integer32 FROM SNMPv2-SMI
    MODULE-COMPLIANCE, AGENT-CAPABILITIES, OBJECT-GROUP FROM SNMPv2-CONF ;

ccMIB MODULE-IDENTITY
    LAST-UPDATED "202001010000Z"
    ORGANIZATION "Test"
    CONTACT-INFO "test@example.com"
    DESCRIPTION  "Compliance and capabilities module-id fixture."
    ::= { 1 3 }

ccObj OBJECT-TYPE
    SYNTAX      Integer32
    MAX-ACCESS  read-only
    STATUS      current
    DESCRIPTION "Sample object."
    ::= { ccMIB 1 }

ccGrp OBJECT-GROUP
    OBJECTS { ccObj }
    STATUS      current
    DESCRIPTION "Sample group."
    ::= { ccMIB 2 }

ccComp MODULE-COMPLIANCE
    STATUS      current
    DESCRIPTION "Compliance with module identifier."
    MODULE OTHER-MIB otherMibId
        MANDATORY-GROUPS { ccGrp, }
        GROUP optGrp
            DESCRIPTION "Optional group."
    ::= { ccMIB 3 }

ccCap AGENT-CAPABILITIES
    PRODUCT-RELEASE "1.0"
    STATUS      current
    DESCRIPTION "Capabilities with module identifier."
    SUPPORTS OTHER-MIB otherMibId
        INCLUDES { ccGrp, }
    ::= { ccMIB 4 }

END
"""
        mod = SmiParser().parse(mib)
        # OTHER-MIB (module_ref) must NOT leak into ccComp.members!
        assert mod.objects["ccComp"].members == ["ccGrp", "optGrp"]
        assert "OTHER-MIB" not in (mod.objects["ccComp"].members or [])
        assert "otherMibId" in mod.referenced_symbols
        assert "ccGrp" in mod.referenced_symbols


# ---------------------------------------------------------------------------
# 3. Transformer, Models & Cache Round-Trip
# ---------------------------------------------------------------------------


class TestTransformerModelsAndCache:
    def test_trap_type_snmp_traps_enterprise_does_not_insert_zero(self) -> None:
        mib = """
STD-TRAP-MIB DEFINITIONS ::= BEGIN
IMPORTS
    TRAP-TYPE FROM RFC-1215 ;

coldStart TRAP-TYPE
    ENTERPRISE snmpTraps
    DESCRIPTION "Standard trap under snmpTraps."
    ::= 1

END
"""
        mod = SmiParser(dialect="smiv1").parse(mib)
        trap = mod.objects["coldStart"]
        assert trap.oid == "1"
        assert trap.oid_path == [1]
        resolve_oids([mod])
        assert trap.oid == "1.3.6.1.6.3.1.1.5.1"
        assert trap.oid_path == [1, 3, 6, 1, 6, 3, 1, 1, 5, 1]

    def test_resolve_oid_mid_path_symbolic_arc_warns_without_corrupting_parts_int(self) -> None:
        mib = """
MID-ARC-MIB DEFINITIONS ::= BEGIN
IMPORTS MODULE-IDENTITY FROM SNMPv2-SMI ;
midMIB MODULE-IDENTITY
    LAST-UPDATED "202001010000Z"
    ORGANIZATION "Test"
    CONTACT-INFO "test@example.com"
    DESCRIPTION  "Mid-path symbolic arc test."
    ::= { iso(1) unknownMidArc 42 }
END
"""
        mod = SmiParser().parse(mib)
        obj = mod.objects["midMIB"]
        assert obj.oid_parent is None
        assert obj.oid_path == []
        assert any("unknownMidArc" in w for w in mod.warnings)

    def test_resolve_oid_mid_path_symbol_after_parent_resets_parent_name(self) -> None:
        mib = """
MID-PARENT-MIB DEFINITIONS ::= BEGIN
IMPORTS MODULE-IDENTITY, OBJECT-TYPE, Integer32 FROM SNMPv2-SMI ;
myParent MODULE-IDENTITY
    LAST-UPDATED "202001010000Z"
    ORGANIZATION "Test"
    CONTACT-INFO "test@example.com"
    DESCRIPTION  "Parent."
    ::= { 1 3 6 1 4 1 7777 }
badChild OBJECT-TYPE
    SYNTAX Integer32
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Has mid-path symbolic arc after myParent."
    ::= { myParent unknownMidArc 42 }
END
"""
        mod = SmiParser().parse(mib)
        obj = mod.objects["badChild"]
        assert obj.oid_parent is None
        assert obj.oid_path == []
        assert any("unknownMidArc" in w for w in mod.warnings)
        # resolve_oids must NOT collapse badChild onto myParent's OID.
        resolve_oids([mod])
        assert obj.oid_path == []

    def test_empty_hex_literal_in_range_bound_does_not_crash(self) -> None:
        mib = """
HEX-BOUND-MIB DEFINITIONS ::= BEGIN
IMPORTS MODULE-IDENTITY, OBJECT-TYPE, Integer32 FROM SNMPv2-SMI ;
hexMIB MODULE-IDENTITY
    LAST-UPDATED "202001010000Z"
    ORGANIZATION "Test"
    CONTACT-INFO "test@example.com"
    DESCRIPTION  "Empty hex literal bound test."
    ::= { 1 3 }
hexObj OBJECT-TYPE
    SYNTAX      Integer32 (''H..'FF'H)
    MAX-ACCESS  read-only
    STATUS      current
    DESCRIPTION "Empty hex literal."
    ::= { hexMIB 1 }
END
"""
        mod = SmiParser().parse(mib)
        assert mod.objects["hexObj"].constraints == {"kind": "range", "data": [["''H", 255]]}
        assert any("''H" in w for w in mod.warnings)

    def test_duplicate_definitions_warn_and_empty_module_identity_description_preserved(
        self,
    ) -> None:
        mib = """
DUP-MIB DEFINITIONS ::= BEGIN
IMPORTS MODULE-IDENTITY, OBJECT-TYPE, Integer32 FROM SNMPv2-SMI ;
dupMIB MODULE-IDENTITY
    LAST-UPDATED "202001010000Z"
    ORGANIZATION "Test"
    CONTACT-INFO "test@example.com"
    DESCRIPTION  ""
    ::= { 1 3 }
DupType ::= Integer32
DupType ::= OCTET STRING
dupObj OBJECT-TYPE
    SYNTAX Integer32
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "First."
    ::= { dupMIB 1 }
dupObj OBJECT-TYPE
    SYNTAX Integer32
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Second."
    ::= { dupMIB 2 }
END
"""
        mod = SmiParser().parse(mib)
        assert mod.description == ""
        assert any("duplicate definition of 'dupObj'" in w for w in mod.warnings)
        assert any("duplicate type definition of 'DupType'" in w for w in mod.warnings)

    def test_cache_round_trips_is_textual_convention_and_referenced_symbols(
        self, tmp_path: Path
    ) -> None:
        mib = """
CACHE-RT-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY, OBJECT-TYPE, Integer32 FROM SNMPv2-SMI
    TEXTUAL-CONVENTION, DisplayString FROM SNMPv2-TC ;
cacheMIB MODULE-IDENTITY
    LAST-UPDATED "202001010000Z"
    ORGANIZATION "Test"
    CONTACT-INFO "test@example.com"
    DESCRIPTION  "Cache round-trip fixture."
    ::= { 1 3 }
MyTc ::= TEXTUAL-CONVENTION
    STATUS current
    DESCRIPTION "A TC."
    SYNTAX Integer32
MyPlain ::= Integer32
MyEntry ::= SEQUENCE {
    myField DisplayString
}
END
"""
        mod = SmiParser().parse(mib)
        assert mod.types["MyTc"].is_textual_convention is True
        assert mod.types["MyPlain"].is_textual_convention is False
        assert "DisplayString" in mod.referenced_symbols

        cache = MibCache(tmp_path, ttl_days=0)
        cache.put("CACHE-RT-MIB", mod)
        loaded = cache.get("CACHE-RT-MIB")
        assert loaded is not None
        assert loaded.types["MyTc"].is_textual_convention is True
        assert loaded.types["MyPlain"].is_textual_convention is False
        assert loaded.referenced_symbols == mod.referenced_symbols


# ---------------------------------------------------------------------------
# 4. Linter Fixes (lint.py)
# ---------------------------------------------------------------------------


class TestLinterFixes:
    @pytest.mark.asyncio
    async def test_referenced_symbols_prevent_unused_import_false_positives(self) -> None:
        provider = """
PROV-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY, OBJECT-TYPE, Integer32 FROM SNMPv2-SMI
    TEXTUAL-CONVENTION FROM SNMPv2-TC ;
provMIB MODULE-IDENTITY
    LAST-UPDATED "202001010000Z"
    ORGANIZATION "Test"
    CONTACT-INFO "test@example.com"
    DESCRIPTION  "Provider."
    ::= { 1 3 6 1 4 1 8888 }
SeqTc ::= TEXTUAL-CONVENTION
    STATUS current
    DESCRIPTION "Used in SEQUENCE."
    SYNTAX Integer32
ChoiceTc ::= TEXTUAL-CONVENTION
    STATUS current
    DESCRIPTION "Used in CHOICE."
    SYNTAX Integer32
CompSyntaxTc ::= TEXTUAL-CONVENTION
    STATUS current
    DESCRIPTION "Used in MODULE-COMPLIANCE SYNTAX."
    SYNTAX Integer32
WriteSyntaxTc ::= TEXTUAL-CONVENTION
    STATUS current
    DESCRIPTION "Used in MODULE-COMPLIANCE WRITE-SYNTAX."
    SYNTAX Integer32
VarSyntaxTc ::= TEXTUAL-CONVENTION
    STATUS current
    DESCRIPTION "Used in AGENT-CAPABILITIES VARIATION."
    SYNTAX Integer32
provObj OBJECT-TYPE
    SYNTAX Integer32
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Provider object."
    ::= { provMIB 1 }
END
"""
        consumer = """
CONS-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY, OBJECT-TYPE, Integer32 FROM SNMPv2-SMI
    MODULE-COMPLIANCE, AGENT-CAPABILITIES FROM SNMPv2-CONF
    SeqTc, ChoiceTc, CompSyntaxTc, WriteSyntaxTc, VarSyntaxTc, provObj
        FROM PROV-MIB ;
consMIB MODULE-IDENTITY
    LAST-UPDATED "202001010000Z"
    ORGANIZATION "Test"
    CONTACT-INFO "test@example.com"
    DESCRIPTION  "Consumer."
    ::= { 1 3 6 1 4 1 8889 }
ConsRow ::= SEQUENCE {
    f1 SeqTc
}
ConsChoice ::= CHOICE {
    c1 ChoiceTc
}
consObj OBJECT-TYPE
    SYNTAX      Integer32
    MAX-ACCESS  read-only
    STATUS      current
    DESCRIPTION "Uses provObj in DEFVAL."
    DEFVAL      { provObj }
    ::= { consMIB 1 }
consComp MODULE-COMPLIANCE
    STATUS      current
    DESCRIPTION "Compliance."
    MODULE
        OBJECT consObj
            SYNTAX CompSyntaxTc
            WRITE-SYNTAX WriteSyntaxTc
            DESCRIPTION "Refined."
    ::= { consMIB 2 }
consCap AGENT-CAPABILITIES
    PRODUCT-RELEASE "1.0"
    STATUS      current
    DESCRIPTION "Capabilities."
    SUPPORTS PROV-MIB
        INCLUDES { consObj }
        VARIATION consObj
            SYNTAX VarSyntaxTc
            CREATION-REQUIRES { provObj }
            DESCRIPTION "Variation."
    ::= { consMIB 3 }
END
"""
        report = await run_lint(
            ["CONS-MIB"],
            CompilerConfig(),
            readers=[MockReader({"CONS-MIB": consumer, "PROV-MIB": provider})],
        )
        unused = {
            f.symbol
            for f in report.findings
            if f.module == "CONS-MIB" and f.check is CheckId.UNUSED_IMPORT
        }
        assert unused == set()

    def test_resolve_base_type_with_aliases_and_module_scoped_visited(self) -> None:
        # ModA imports SharedType from ALIAS-MOD (aliased to REAL-B),
        # REAL-B defines SharedType ::= OtherType (imported from REAL-C),
        # REAL-C defines SharedType ::= Integer32.
        # Same symbol name across two modules must NOT falsely trigger cycle detection.
        mod_c = MibModule(
            name="REAL-C",
            language="SMIv2",
            types={"SharedType": MibType(name="SharedType", base_type="Integer32")},
        )
        mod_b = MibModule(
            name="REAL-B",
            language="SMIv2",
            imports={"REAL-C": ["OtherType"]},
            types={"SharedType": MibType(name="SharedType", base_type="OtherType")},
        )
        mod_c.types["OtherType"] = MibType(name="OtherType", base_type="SharedType")
        mod_a = MibModule(
            name="MOD-A",
            language="SMIv2",
            imports={"ALIAS-B": ["SharedType"]},
        )
        by_name = {"MOD-A": mod_a, "REAL-B": mod_b, "REAL-C": mod_c}
        aliases = {"ALIAS-B": "REAL-B"}

        assert _resolve_base_type("SharedType", mod_a, by_name, set(), aliases) is True
        # Without alias, ALIAS-B is not found -> False.
        assert _resolve_base_type("SharedType", mod_a, by_name, set(), None) is False

    @pytest.mark.asyncio
    async def test_apply_fixes_fixes_misnamed_local_mib_file(self, tmp_path: Path) -> None:
        # File is named "wrong_stem.mib" but declares "REAL-NAME-MIB" with an unused import.
        mib_file = tmp_path / "wrong_stem.mib"
        mib_file.write_text(
            """REAL-NAME-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY, OBJECT-TYPE, Integer32, Counter32 FROM SNMPv2-SMI ;
realMIB MODULE-IDENTITY
    LAST-UPDATED "202001010000Z"
    ORGANIZATION "Test"
    CONTACT-INFO "test@example.com"
    DESCRIPTION  "Misnamed local file."
    ::= { 1 3 }
realObj OBJECT-TYPE
    SYNTAX Integer32
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Object."
    ::= { realMIB 1 }
END
""",
            encoding="utf-8",
        )
        report = await run_lint(
            ["wrong_stem"],
            CompilerConfig(),
            mib_dirs=[tmp_path],
            fix=True,
        )
        assert any(
            e.status is FixStatus.FIXED and e.symbol == "Counter32" and e.file == str(mib_file)
            for e in report.fixed
        )
        updated = mib_file.read_text(encoding="utf-8")
        assert "Counter32" not in updated
        assert "Integer32" in updated

    def test_imports_fix_preserves_inline_comments_and_deduplicates_repeated_from(self) -> None:
        from trishul_smi.lint import _FixPlan

        text = (
            "COMMENT-IMP-MIB DEFINITIONS ::= BEGIN\n"
            "IMPORTS\n"
            "    Foo,       -- keep foo comment\n"
            "    Unused,    -- old symbol comment\n"
            "    Bar        -- keep bar comment\n"
            "        FROM PROV-MIB\n"
            "    Baz        -- second clause for same provider\n"
            "        FROM PROV-MIB ;\n"
            "END\n"
        )
        plan = _FixPlan(
            removed={"PROV-MIB": ["Unused"]},
            added={"PROV-MIB": ["AddedType"]},
            results={},
            failed=[],
        )
        updated = _fix_imports_text(text, plan)
        assert "-- keep foo comment" in updated
        assert "-- keep bar comment" in updated
        assert "-- second clause for same provider" in updated
        assert "Unused" not in updated
        # AddedType must appear ONCE, not duplicated in the second FROM PROV-MIB clause!
        assert updated.count("AddedType") == 1
        # Must remain parseable!
        mod = SmiParser(dialect="smiv2").parse(updated)
        assert set(mod.imports["PROV-MIB"]) == {"Foo", "Bar", "Baz", "AddedType"}

    def test_block_span_clamped_when_begin_or_assignment_shares_line(self) -> None:
        text = (
            "INLINE-MIB DEFINITIONS ::= BEGIN IMPORTS Unused FROM PROV-MIB ; "
            "myObj OBJECT IDENTIFIER ::= { 1 3 }\n"
            "END\n"
        )
        block = _parse_imports_block(text)
        assert block is not None
        start, end = _block_span(text, block)
        result = text[:start] + text[end:]
        assert "INLINE-MIB DEFINITIONS ::= BEGIN " in result
        assert "myObj OBJECT IDENTIFIER ::= { 1 3 }" in result
        assert "IMPORTS" not in result
        mod = SmiParser(dialect="smiv1").parse(result)
        assert "myObj" in mod.objects

    def test_missing_imports_order_independent_severity_prefers_error(self) -> None:
        # Symbol 'DualSym' appears first as an oid-parent (WARNING role)
        # and later as a SYNTAX type (ERROR role). Severity MUST be ERROR.
        module = MibModule(
            name="ORDER-MIB",
            language="SMIv2",
            objects={
                "firstObj": MibObject(
                    name="firstObj",
                    oid="1",
                    oid_path=[1],
                    oid_parent="DualSym",
                    object_type="OBJECT-TYPE",
                    syntax="Integer32",
                ),
                "secondObj": MibObject(
                    name="secondObj",
                    oid="2",
                    oid_path=[2],
                    oid_parent="firstObj",
                    object_type="OBJECT-TYPE",
                    syntax="DualSym",
                ),
            },
        )
        findings: list[LintFinding] = []
        _check_missing_imports(module, findings)
        dual = [f for f in findings if f.symbol == "DualSym"]
        assert len(dual) == 1
        assert dual[0].severity is Severity.ERROR
        assert "SYNTAX/base type" in dual[0].message

    def test_missing_imports_warning_role_followed_by_non_member_error_role(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        module = MibModule(name="ROLE-ORDER-MIB", language="SMIv2")
        # Simulate a symbol referenced first in a WARNING role ('member' / 'enterprise')
        # and later in a non-member ERROR role ('type' or another error role).
        monkeypatch.setattr(
            "trishul_smi.lint._iter_references",
            lambda _m: [
                ("WarnThenType", "member"),
                ("WarnThenType", "type"),
                ("WarnThenErr", "enterprise"),
                ("WarnThenErr", "custom-err"),
            ],
        )
        monkeypatch.setitem(
            __import__("trishul_smi.lint", fromlist=["_ROLE_LABELS"])._ROLE_LABELS,
            "custom-err",
            "in a custom error role",
        )
        findings: list[LintFinding] = []
        _check_missing_imports(module, findings)
        by_sym = {f.symbol: f for f in findings}
        assert by_sym["WarnThenType"].severity is Severity.ERROR
        assert "SYNTAX/base type" in by_sym["WarnThenType"].message
        assert by_sym["WarnThenErr"].severity is Severity.ERROR
        assert "custom error role" in by_sym["WarnThenErr"].message
