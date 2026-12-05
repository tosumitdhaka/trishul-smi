"""Unit tests for SmiParser — uses fixture MIB strings."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest

from trishul_smi.errors import ParseError
from trishul_smi.models.mib_module import MibModule
from trishul_smi.parser.smi_parser import SmiParser

# ---------------------------------------------------------------------------
# Minimal fixture MIBs
# ---------------------------------------------------------------------------

MINIMAL_V2 = """
TEST-MIB DEFINITIONS ::= BEGIN

IMPORTS
    MODULE-IDENTITY, OBJECT-TYPE, Integer32
        FROM SNMPv2-SMI
    ;

testMIB MODULE-IDENTITY
    LAST-UPDATED "200001010000Z"
    ORGANIZATION "Test Org"
    CONTACT-INFO "test@example.com"
    DESCRIPTION  "A minimal test MIB."
    ::= { 1 3 }

END
"""

MINIMAL_V2_OBJECT = """
SIMPLE-MIB DEFINITIONS ::= BEGIN

IMPORTS
    OBJECT-TYPE, Integer32 FROM SNMPv2-SMI ;

simpleScalar OBJECT-TYPE
    SYNTAX      Integer32
    MAX-ACCESS  read-only
    STATUS      current
    DESCRIPTION "A simple scalar."
    ::= { 1 3 6 1 2 1 1 1 }

END
"""

MINIMAL_V1 = """
RFC1213-MIB DEFINITIONS ::= BEGIN

IMPORTS
    OBJECT-TYPE FROM RFC-1212
    mgmt, NetworkAddress, Counter, Gauge, TimeTicks
        FROM RFC1155-SMI
    ;

sysDescr OBJECT-TYPE
    SYNTAX  DisplayString
    ACCESS  read-only
    STATUS  mandatory
    ::= { 1 3 6 1 2 1 1 1 }

END
"""

IMPORT_FREE_SMIV2 = """
ROOT-MIB DEFINITIONS ::= BEGIN

root MODULE-IDENTITY
    LAST-UPDATED "200001010000Z"
    ORGANIZATION "Test Org"
    CONTACT-INFO "test@example.com"
    DESCRIPTION  "Import-free SMIv2 root module."
    ::= { iso 42 }

END
"""

IMPORT_FREE_SMIV1 = """
ROOT-V1-MIB DEFINITIONS ::= BEGIN

rootScalar OBJECT-TYPE
    SYNTAX  INTEGER
    ACCESS  read-only
    STATUS  mandatory
    DESCRIPTION "Import-free SMIv1 module."
    ::= { 1 42 }

END
"""

FORCED_DIALECT_MIB = """
FORCED-MIB DEFINITIONS ::= BEGIN

x OBJECT IDENTIFIER ::= { 1 3 6 1 4 1 99 }

END
"""

INVALID_MIB = "this is not a valid MIB"

TAGGED_TYPES_MIB = """
TAGGED-TYPES-MIB DEFINITIONS ::= BEGIN

IMPORTS
    MODULE-IDENTITY, OBJECT-TYPE
        FROM SNMPv2-SMI
    ;

taggedTypesMib MODULE-IDENTITY
    LAST-UPDATED "200001010000Z"
    ORGANIZATION "Test Org"
    CONTACT-INFO "test@example.com"
    DESCRIPTION  "Tagged type regression fixture."
    ::= { 1 4 }

IpAddress ::=
    [APPLICATION 0]
        IMPLICIT OCTET STRING (SIZE (4))

Counter32 ::=
    [APPLICATION 1]
        IMPLICIT INTEGER (0..4294967295)

addr OBJECT-TYPE
    SYNTAX      IpAddress
    MAX-ACCESS  read-only
    STATUS      current
    DESCRIPTION "Address."
    ::= { taggedTypesMib 1 }

counter OBJECT-TYPE
    SYNTAX      Counter32
    MAX-ACCESS  read-only
    STATUS      current
    DESCRIPTION "Counter."
    ::= { taggedTypesMib 2 }

END
"""

WRAPPED_COMMENT_MIB = """
COMMENT-WRAP-MIB DEFINITIONS ::= BEGIN

IMPORTS
    MODULE-IDENTITY, Integer32 FROM SNMPv2-SMI ;

commentWrapMIB MODULE-IDENTITY
    LAST-UPDATED "200001010000Z"
    ORGANIZATION "Test Org"
    CONTACT-INFO "test@example.com"
    DESCRIPTION  "Wrapped comment regression fixture."
    ::= { 1 5 }

WrappedEntry ::= SEQUENCE {
    first Integer32, -- wrapped
                     comment
    second Integer32
}

END
"""

SNMPV2_PDU_COMPAT_MIB = """
SNMPV2-PDU-COMPAT DEFINITIONS ::= BEGIN

IMPORTS
    MODULE-IDENTITY FROM SNMPv2-SMI ;

snmpv2PduCompat MODULE-IDENTITY
    LAST-UPDATED "202001010000Z"
    ORGANIZATION "Test Org"
    CONTACT-INFO "test@example.com"
    DESCRIPTION  "SNMPv2-PDU compatibility regression fixture."
    ::= { 1 6 }

max-bindings INTEGER ::= 2147483647

BoundedInt ::= INTEGER (0..max-bindings)

PDU ::= SEQUENCE {
    request-id INTEGER (-214783648..214783647),
    error-index INTEGER (0..max-bindings),
    variable-bindings VarBindList
}

VarBind ::= SEQUENCE {
    name ObjectName,
    CHOICE {
        value ObjectSyntax,
        unSpecified NULL,
        noSuchObject [0] IMPLICIT NULL
    }
}

VarBindList ::= SEQUENCE (SIZE (0..max-bindings)) OF VarBind

END
"""

INDENTED_COMMENT_COMPLIANCE_MIB = """
COMMENT-COMPLIANCE-MIB DEFINITIONS ::= BEGIN

IMPORTS
    MODULE-COMPLIANCE FROM SNMPv2-CONF ;

   -- Compliance Statements
   compSpec MODULE-COMPLIANCE
       STATUS current
       DESCRIPTION "Indented standalone comment must not swallow this assignment."
       ::= { 1 7 }

END
"""

INDENTED_COMMENT_CHOICE_MIB = """
COMMENT-CHOICE-MIB DEFINITIONS ::= BEGIN

IMPORTS
    MODULE-IDENTITY FROM SNMPv2-SMI ;

commentChoiceMib MODULE-IDENTITY
    LAST-UPDATED "200001010000Z"
    ORGANIZATION "Test Org"
    CONTACT-INFO "test@example.com"
    DESCRIPTION  "Indented comment regression fixture."
    ::= { 1 8 }

SimpleSyntax ::=
    CHOICE {
        integer-value
            INTEGER (-2147483648..2147483647),
        -- OCTET STRINGs with a more restrictive size
        -- may also be used
        string-value
            OCTET STRING (SIZE (0..65535)),
        objectID-value
            OBJECT IDENTIFIER
    }

END
"""

SNMPV2_TC_IMPORTS_VARIANT_MIB = """
SNMPv2-TC DEFINITIONS ::= BEGIN

IMPORTS
    INTEGER, OCTET STRING, OBJECT IDENTIFIER
        FROM SNMPv2-SMI;

TEXTUAL-CONVENTION MACRO ::=
BEGIN
    TYPE NOTATION ::=
                  DisplayPart
                  "STATUS" Status
                  "DESCRIPTION" Text
                  ReferPart
                  "SYNTAX" Syntax
END

DisplayString ::= TEXTUAL-CONVENTION
    STATUS       current
    DESCRIPTION  "String."
    SYNTAX       OCTET STRING (SIZE (0..255))

END
"""

# Issue #37: macro-definition bodies are stripped before parsing, but their
# identifier tokens must be harvested onto the model so the lint engine can
# count import-map-restricted symbols (e.g. ObjectName) as uses. Harvesting
# runs on the quote/comment-masked body, so quoted strings ("current") and
# comments (-- ... mentioning Token) never leak in.
MACRO_BODY_SYMBOLS_MIB = """
MACRO-BODY-MIB DEFINITIONS ::= BEGIN

IMPORTS
    ObjectName, NotificationName, ObjectSyntax FROM SNMPv2-SMI ;

MY-MACRO MACRO ::=
BEGIN
    TYPE NOTATION ::=
        "STATUS" Status
        "OBJECTS" "{" Objects "}"
    VALUE NOTATION ::=
        value(VALUE OBJECT IDENTIFIER)
    Objects ::=
        value(ObjectName)
    Notification ::=
        value(NotificationName)
    Syntax ::=
        value(ObjectSyntax)
    Status ::=
        "current"
    -- a comment mentioning Token
    Text ::= value(IA5String)
END

END
"""

AGENT_CAPS_NOT_IMPLEMENTED_ACCESS_MIB = """
JNX-IP-CAPABILITY DEFINITIONS ::= BEGIN

IMPORTS
    MODULE-IDENTITY FROM SNMPv2-SMI
    AGENT-CAPABILITIES FROM SNMPv2-CONF ;

jnxIpCapability MODULE-IDENTITY
    LAST-UPDATED "200001010000Z"
    ORGANIZATION "Juniper"
    CONTACT-INFO "test@example.com"
    DESCRIPTION  "Juniper-style AGENT-CAPABILITIES regression fixture."
    ::= { 1 9 }

jnxIpCaps AGENT-CAPABILITIES
    PRODUCT-RELEASE "Junos"
    STATUS          current
    DESCRIPTION     "Capability statement."
    SUPPORTS        IP-MIB
    INCLUDES        { ipGroup }
    VARIATION       ipSystemStatsInBcastPkts
        ACCESS          not-implemented
        DESCRIPTION     "This object is not implemented."
    ::= { jnxIpCapability 1 }

END
"""

LOWERCASE_TYPE_REFERENCE_MIB = """
GGSN-STYLE-TYPE-MIB DEFINITIONS ::= BEGIN

IMPORTS
    MODULE-IDENTITY, OBJECT-TYPE, Counter64, Unsigned32 FROM SNMPv2-SMI ;

ggsnStyleTypeMib MODULE-IDENTITY
    LAST-UPDATED "200001010000Z"
    ORGANIZATION "Test"
    CONTACT-INFO "test@example.com"
    DESCRIPTION  "Lowercase type reference regression fixture."
    ::= { 1 10 }

pgwApnSaccRatingGroupStatsTable OBJECT-TYPE
    SYNTAX      SEQUENCE OF pgwApnSaccRatingGroupStats
    MAX-ACCESS  not-accessible
    STATUS      current
    DESCRIPTION "Table."
    ::= { ggsnStyleTypeMib 1 }

pgwApnSaccRatingGroupStatsEntry OBJECT-TYPE
    SYNTAX      pgwApnSaccRatingGroupStats
    MAX-ACCESS  not-accessible
    STATUS      current
    DESCRIPTION "Entry."
    ::= { pgwApnSaccRatingGroupStatsTable 1 }

pgwApnSaccRatingGroupStats ::= SEQUENCE {
    pgwRatingGroupIndex Unsigned32,
    pgwApnSaccRatingGroupUplinkBytes Counter64
}

END
"""


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestSmiParserV2:
    def test_parse_minimal_module(self):
        parser = SmiParser()
        mib = parser.parse(MINIMAL_V2)
        assert isinstance(mib, MibModule)
        assert mib.name == "TEST-MIB"
        assert mib.language == "SMIv2"

    def test_imports_populated(self):
        parser = SmiParser()
        mib = parser.parse(MINIMAL_V2)
        assert "SNMPv2-SMI" in mib.imports
        assert "MODULE-IDENTITY" in mib.imports["SNMPv2-SMI"]

    def test_module_identity_in_objects(self):
        parser = SmiParser()
        mib = parser.parse(MINIMAL_V2)
        assert "testMIB" in mib.objects
        assert mib.objects["testMIB"].object_type == "MODULE-IDENTITY"

    def test_object_type_parsed(self):
        parser = SmiParser()
        mib = parser.parse(MINIMAL_V2_OBJECT)
        assert "simpleScalar" in mib.objects
        obj = mib.objects["simpleScalar"]
        assert obj.object_type == "OBJECT-TYPE"
        assert obj.syntax == "Integer32"
        assert obj.max_access == "read-only"
        assert obj.status == "current"
        assert obj.oid != ""

    def test_description_extracted(self):
        parser = SmiParser()
        mib = parser.parse(MINIMAL_V2_OBJECT)
        assert mib.objects["simpleScalar"].description == "A simple scalar."


class TestSmiParserV1:
    def test_parse_minimal_v1(self):
        parser = SmiParser(dialect="smiv1")
        mib = parser.parse(MINIMAL_V1)
        assert isinstance(mib, MibModule)
        assert mib.name == "RFC1213-MIB"

    def test_v1_object_parsed(self):
        parser = SmiParser(dialect="smiv1")
        mib = parser.parse(MINIMAL_V1)
        assert "sysDescr" in mib.objects


class TestParserCompatibilityFixes:
    def test_wrapped_inline_comment_continuation_parses(self):
        mib = SmiParser().parse(WRAPPED_COMMENT_MIB)

        assert mib.types["WrappedEntry"].base_type == "SEQUENCE"

    def test_snmpv2_pdu_compat_constructs_parse_and_preserve_constraints(self):
        mib = SmiParser().parse(SNMPV2_PDU_COMPAT_MIB)

        assert mib.types["BoundedInt"].constraints == {
            "kind": "range",
            "data": [[0, "max-bindings"]],
        }
        assert mib.types["VarBind"].base_type == "SEQUENCE"
        assert mib.types["VarBindList"].base_type == "SEQUENCE OF VarBind"
        assert mib.types["VarBindList"].constraints == {
            "kind": "size",
            "data": [[0, "max-bindings"]],
        }

    def test_indented_standalone_comment_does_not_swallow_module_compliance_assignment(self):
        mib = SmiParser().parse(INDENTED_COMMENT_COMPLIANCE_MIB)

        assert mib.objects["compSpec"].object_type == "MODULE-COMPLIANCE"
        assert mib.objects["compSpec"].description == (
            "Indented standalone comment must not swallow this assignment."
        )

    def test_indented_standalone_comment_does_not_swallow_choice_fields(self):
        mib = SmiParser().parse(INDENTED_COMMENT_CHOICE_MIB)

        assert mib.types["SimpleSyntax"].base_type == "CHOICE"

    def test_snmpv2_tc_variant_with_builtin_import_symbols_parses(self):
        mib = SmiParser().parse(SNMPV2_TC_IMPORTS_VARIANT_MIB)

        assert mib.name == "SNMPv2-TC"
        assert mib.imports["SNMPv2-SMI"] == [
            "INTEGER",
            "OCTET STRING",
            "OBJECT IDENTIFIER",
        ]
        assert mib.types["DisplayString"].base_type == "OCTET STRING"

    def test_macro_body_symbols_harvested_from_stripped_bodies(self):
        """Issue #37: identifier tokens from macro-definition bodies are
        harvested onto the model, excluding quoted strings and comments."""
        mib = SmiParser().parse(MACRO_BODY_SYMBOLS_MIB)

        symbols = mib.macro_body_symbols
        assert "ObjectName" in symbols
        assert "NotificationName" in symbols
        assert "ObjectSyntax" in symbols
        assert "IA5String" in symbols  # bare identifier inside the body
        # Quoted strings ("current") and comments (-- ... Token) are masked
        # before harvesting and must never leak in.
        assert "current" not in symbols
        assert "Token" not in symbols
        assert "comment" not in symbols
        # Deduplicated: ObjectName appears once despite two mentions.
        assert symbols.count("ObjectName") == 1

    def test_agent_capabilities_variation_access_not_implemented_parses(self):
        mib = SmiParser().parse(AGENT_CAPS_NOT_IMPLEMENTED_ACCESS_MIB)

        assert mib.name == "JNX-IP-CAPABILITY"
        assert mib.objects["jnxIpCaps"].object_type == "AGENT-CAPABILITIES"

    def test_lowercase_type_assignment_and_references_parse(self):
        mib = SmiParser().parse(LOWERCASE_TYPE_REFERENCE_MIB)

        assert mib.objects["pgwApnSaccRatingGroupStatsTable"].syntax == (
            "SEQUENCE OF pgwApnSaccRatingGroupStats"
        )
        assert mib.objects["pgwApnSaccRatingGroupStatsEntry"].syntax == (
            "pgwApnSaccRatingGroupStats"
        )
        assert mib.types["pgwApnSaccRatingGroupStats"].base_type == "SEQUENCE"


class TestSmiParserErrors:
    def test_invalid_mib_raises_parse_error(self):
        parser = SmiParser()
        with pytest.raises(ParseError):
            parser.parse(INVALID_MIB)

    def test_empty_string_raises_parse_error(self):
        parser = SmiParser()
        with pytest.raises(ParseError):
            parser.parse("")


class TestAutoDetect:
    def test_detects_smiv2_from_imports(self):
        from trishul_smi.parser.smi_parser import _detect_dialect

        assert _detect_dialect(MINIMAL_V2) == "smiv2"

    def test_detects_smiv1_without_markers(self):
        from trishul_smi.parser.smi_parser import _detect_dialect

        assert _detect_dialect(MINIMAL_V1) == "smiv1"


class TestImportFreeDialect:
    """Issue #41: the grammar dialect actually used to parse must reach
    ``MibModule.language``, so import-free SMIv2 root modules are not
    mislabelled SMIv1 (their only SMIv2 signal is a construct keyword)."""

    def test_import_free_smiv2_module_language(self):
        mib = SmiParser().parse(IMPORT_FREE_SMIV2)
        assert mib.name == "ROOT-MIB"
        assert mib.language == "SMIv2"

    def test_import_free_smiv1_module_language(self):
        mib = SmiParser().parse(IMPORT_FREE_SMIV1)
        assert mib.name == "ROOT-V1-MIB"
        assert mib.language == "SMIv1"

    def test_forced_smiv2_dialect_sets_smiv2_language(self):
        """A forced dialect wins over detection: the same source that auto-
        detects as SMIv1 is SMIv2 when the smiv2 grammar is forced."""
        mib = SmiParser(dialect="smiv2").parse(FORCED_DIALECT_MIB)
        assert mib.language == "SMIv2"

    def test_auto_detects_forced_dialect_fixture_as_smiv1(self):
        mib = SmiParser().parse(FORCED_DIALECT_MIB)
        assert mib.language == "SMIv1"

    def test_detect_dialect_recognises_import_free_smiv2(self):
        from trishul_smi.parser.smi_parser import _detect_dialect

        assert _detect_dialect(IMPORT_FREE_SMIV2) == "smiv2"
        assert _detect_dialect(IMPORT_FREE_SMIV1) == "smiv1"


class TestParserErrorPaths:
    def test_lalr_unexpected_error_raises_parse_error(self):
        """Non-UnexpectedInput exceptions from LALR must surface as ParseError."""
        from unittest.mock import patch

        from trishul_smi.errors import ParseError

        class _CrashingLALR:
            def parse(self, text: str) -> None:
                raise RuntimeError("unexpected transformer crash")

        parser = SmiParser()
        with patch.object(parser, "_get_parser", return_value=_CrashingLALR()):
            with pytest.raises(ParseError, match="Unexpected error in LALR parse"):
                parser.parse(MINIMAL_V2)

    def test_earley_unexpected_error_raises_parse_error(self):
        """Non-UnexpectedInput exceptions from Earley must surface as ParseError."""
        from unittest.mock import patch

        from lark import UnexpectedInput

        from trishul_smi.errors import ParseError

        class _FailingLALR:
            def parse(self, text: str) -> None:
                raise UnexpectedInput()

        class _CrashingEarley:
            def parse(self, text: str) -> None:
                raise RuntimeError("earley parser crash")

        parser = SmiParser()

        def _fake_get_parser(dialect: str, earley: bool = False):
            return _CrashingEarley() if earley else _FailingLALR()

        with patch.object(parser, "_get_parser", side_effect=_fake_get_parser):
            with pytest.raises(ParseError, match="Unexpected error in Earley parse"):
                parser.parse(MINIMAL_V2)


class TestTaggedTypeAssignments:
    def test_tagged_type_assignments_preserve_underlying_syntax_and_constraints(self):
        mib = SmiParser().parse(TAGGED_TYPES_MIB)

        assert mib.types["IpAddress"].base_type == "OCTET STRING"
        assert mib.types["IpAddress"].constraints == {"kind": "size", "data": [[4, 4]]}

        assert mib.types["Counter32"].base_type == "INTEGER"
        assert mib.types["Counter32"].constraints == {
            "kind": "range",
            "data": [[0, 4294967295]],
        }

    def test_objects_can_reference_tagged_type_assignments(self):
        mib = SmiParser().parse(TAGGED_TYPES_MIB)

        assert mib.objects["addr"].syntax == "IpAddress"
        assert mib.objects["counter"].syntax == "Counter32"


class TestParserCacheIsolation:
    def test_compiled_parser_is_reused_within_same_thread(self):
        parser = SmiParser()

        lalr = parser._get_parser("smiv2", earley=False)
        assert parser._get_parser("smiv2", earley=False) is lalr

    def test_compiled_parser_cache_is_thread_local(self):
        parser = SmiParser()
        main_thread_parser = parser._get_parser("smiv2", earley=False)

        with ThreadPoolExecutor(max_workers=1) as pool:
            worker_parser = pool.submit(parser._get_parser, "smiv2", False).result()
            worker_parser_again = pool.submit(parser._get_parser, "smiv2", False).result()

        assert worker_parser is worker_parser_again
        assert worker_parser is not main_thread_parser


class TestMainModule:
    def test_main_module_entrypoint(self):
        """python -m trishul_smi --help must exit 0 and print usage."""
        import subprocess
        import sys

        result = subprocess.run(
            [sys.executable, "-m", "trishul_smi", "--help"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        assert result.returncode == 0
        assert "compile" in result.stdout.lower() or "usage" in result.stdout.lower()
