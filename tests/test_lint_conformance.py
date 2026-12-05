"""Tests for v0.6.0 SMIv2 lint conformance checks, profiles, locations, and SARIF (#46, #48)."""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from trishul_smi.cli.main import app
from trishul_smi.config import CompilerConfig
from trishul_smi.lint import (
    CORE_CHECKS,
    STRICT_CHECKS,
    VALID_CHECK_IDS,
    CheckId,
    LintFinding,
    LintReport,
    LintSummary,
    ParseDiagnostic,
    Severity,
    _to_sarif_uri,
    format_lint_report_sarif,
    format_lint_report_text,
    lint_modules,
    lint_report_to_dict,
    lint_report_to_sarif_dict,
    resolve_active_checks,
    run_lint,
)
from trishul_smi.parser.smi_parser import SmiParser

runner = CliRunner()


def _write_mib(directory: Path, name: str, text: str) -> Path:
    path = directory / f"{name}.mib"
    path.write_text(text.lstrip("\n"), encoding="utf-8")
    return path


def _offline_config(cache_dir: Path | None = None, *, permissive: bool = False) -> CompilerConfig:
    return CompilerConfig(cache_dir=cache_dir, permissive=permissive)


# ---------------------------------------------------------------------------
# Fixtures (inline MIB snippets)
# ---------------------------------------------------------------------------

CLEAN_SMIV2_MIB = """
CLEAN-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY, OBJECT-TYPE, enterprises
        FROM SNMPv2-SMI;

cleanMIB MODULE-IDENTITY
    LAST-UPDATED "202612050000Z"
    ORGANIZATION "Test Org"
    CONTACT-INFO "test@example.com"
    DESCRIPTION "Clean SMIv2 test module."
    ::= { enterprises 99999 }

cleanStatus OBJECT-TYPE
    SYNTAX INTEGER { up(1), down(2), testing(3) }
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Clean lowercase enum."
    ::= { cleanMIB 1 }

cleanFlags OBJECT-TYPE
    SYNTAX BITS { bitZero(0), bitOne(1) }
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Clean lowercase BITS."
    ::= { cleanMIB 2 }

END
"""

DUP_ENUM_LABEL_SMIV2_MIB = """
DUP-LABEL-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY, OBJECT-TYPE, enterprises
        FROM SNMPv2-SMI
    TEXTUAL-CONVENTION
        FROM SNMPv2-TC;

dupLabelMIB MODULE-IDENTITY
    LAST-UPDATED "202612050000Z"
    ORGANIZATION "Test Org"
    CONTACT-INFO "test@example.com"
    DESCRIPTION "Duplicate enum label test module."
    ::= { enterprises 99998 }

DupBitsTC ::= TEXTUAL-CONVENTION
    STATUS current
    DESCRIPTION "TC with duplicate BITS label."
    SYNTAX BITS {
        flagA(0),
        flagA(1)
    }

dupObj OBJECT-TYPE
    SYNTAX INTEGER {
        dupLabel(1),
        dupLabel(2)
    }
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Object with duplicate enum label."
    ::= { dupLabelMIB 1 }

END
"""

DUP_ENUM_LABEL_SMIV1_MIB = """
DUP-SMIV1-MIB DEFINITIONS ::= BEGIN
IMPORTS
    enterprises
        FROM RFC1155-SMI
    OBJECT-TYPE
        FROM RFC-1212;

dupV1Root OBJECT IDENTIFIER ::= { enterprises 99997 }

dupV1Obj OBJECT-TYPE
    SYNTAX INTEGER {
        link-up(1),
        link-up(2)
    }
    ACCESS read-only
    STATUS mandatory
    DESCRIPTION "SMIv1 duplicate label."
    ::= { dupV1Root 1 }

END
"""

HYPHEN_SMIV1_MIB = """
HYPHEN-V1-MIB DEFINITIONS ::= BEGIN
IMPORTS
    enterprises
        FROM RFC1155-SMI
    OBJECT-TYPE
        FROM RFC-1212;

v1Root OBJECT IDENTIFIER ::= { enterprises 99996 }

v1Status OBJECT-TYPE
    SYNTAX INTEGER { link-up(1), link-down(2) }
    ACCESS read-only
    STATUS mandatory
    DESCRIPTION "SMIv1 hyphenated enum is legal."
    ::= { v1Root 1 }

END
"""

HYPHEN_SMIV2_MIB = """
HYPHEN-V2-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY, OBJECT-TYPE, enterprises
        FROM SNMPv2-SMI;

hyphenV2MIB MODULE-IDENTITY
    LAST-UPDATED "202612050000Z"
    ORGANIZATION "Test Org"
    CONTACT-INFO "test@example.com"
    DESCRIPTION "SMIv2 hyphenated labels."
    ::= { enterprises 99995 }

v2Enum OBJECT-TYPE
    SYNTAX INTEGER {
        link-up(1),
        link-down(2)
    }
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Hyphenated INTEGER enum."
    ::= { hyphenV2MIB 1 }

v2Bits OBJECT-TYPE
    SYNTAX BITS {
        flag-alpha(0),
        flag-beta(1)
    }
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Hyphenated BITS."
    ::= { hyphenV2MIB 2 }

END
"""

UPPERCASE_ENUM_SMIV2_MIB = """
UPPER-ENUM-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY, OBJECT-TYPE, enterprises
        FROM SNMPv2-SMI;

upperEnumMIB MODULE-IDENTITY
    LAST-UPDATED "202612050000Z"
    ORGANIZATION "Test Org"
    CONTACT-INFO "test@example.com"
    DESCRIPTION "Uppercase enum labels parsed via permissive mode."
    ::= { enterprises 99994 }

upperObj OBJECT-TYPE
    SYNTAX INTEGER {
        LinkUp(1),
        Bad-Label(2)
    }
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Uppercase and uppercase-hyphen labels."
    ::= { upperEnumMIB 1 }

END
"""

OVERLENGTH_MIB = f"""
OVERLEN-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY, OBJECT-TYPE, Integer32, enterprises
        FROM SNMPv2-SMI
    TEXTUAL-CONVENTION
        FROM SNMPv2-TC;

overlenMIB MODULE-IDENTITY
    LAST-UPDATED "202612050000Z"
    ORGANIZATION "Test Org"
    CONTACT-INFO "test@example.com"
    DESCRIPTION "Identifier length test module."
    ::= {{ enterprises 99993 }}

{"T" + "a" * 64} ::= TEXTUAL-CONVENTION
    STATUS current
    DESCRIPTION "65-char TC name."
    SYNTAX Integer32

{"exact64" + "x" * 57} OBJECT-TYPE
    SYNTAX Integer32
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Exactly 64-char object name (valid)."
    ::= {{ overlenMIB 1 }}

{"o" + "b" * 64} OBJECT-TYPE
    SYNTAX INTEGER {{
        {"l" + "c" * 64}(1)
    }}
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "65-char object and 65-char enum label."
    ::= {{ overlenMIB 2 }}

END
"""

DUP_VALUE_MIB = """
DUP-VAL-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY, OBJECT-TYPE, enterprises
        FROM SNMPv2-SMI;

dupValMIB MODULE-IDENTITY
    LAST-UPDATED "202612050000Z"
    ORGANIZATION "Test Org"
    CONTACT-INFO "test@example.com"
    DESCRIPTION "Duplicate enum value test module."
    ::= { enterprises 99992 }

dupValObj OBJECT-TYPE
    SYNTAX INTEGER {
        valOne(1),
        valTwo(1)
    }
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Duplicate numeric value."
    ::= { dupValMIB 1 }

dupBitValObj OBJECT-TYPE
    SYNTAX BITS {
        bitFirst(0),
        bitSecond(0)
    }
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Duplicate bit position."
    ::= { dupValMIB 2 }

END
"""

INDEX_CHECK_MIB = """
INDEX-TEST-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY, OBJECT-TYPE, NOTIFICATION-TYPE, Integer32, enterprises
        FROM SNMPv2-SMI
    validRemoteCol, missingRemoteCol
        FROM INDEX-PROVIDER-MIB;

indexTestMIB MODULE-IDENTITY
    LAST-UPDATED "202612050000Z"
    ORGANIZATION "Test Org"
    CONTACT-INFO "test@example.com"
    DESCRIPTION "INDEX reference test module."
    ::= { enterprises 99991 }

notAColumn OBJECT IDENTIFIER ::= { indexTestMIB 99 }

someTrap NOTIFICATION-TYPE
    STATUS current
    DESCRIPTION "Notification is not a valid INDEX column."
    ::= { indexTestMIB 98 }

goodIndex OBJECT-TYPE
    SYNTAX Integer32
    MAX-ACCESS not-accessible
    STATUS current
    DESCRIPTION "Valid local column."
    ::= { indexTestMIB 1 }

goodEntry OBJECT-TYPE
    SYNTAX Integer32
    MAX-ACCESS not-accessible
    STATUS current
    DESCRIPTION "Valid local, imported, and IMPLIED index."
    INDEX { goodIndex, IMPLIED validRemoteCol }
    ::= { indexTestMIB 2 }

badEntry OBJECT-TYPE
    SYNTAX Integer32
    MAX-ACCESS not-accessible
    STATUS current
    DESCRIPTION "Invalid index references."
    INDEX { undefinedCol, notAColumn, someTrap, missingRemoteCol }
    ::= { indexTestMIB 3 }

END
"""

INDEX_PROVIDER_MIB = """
INDEX-PROVIDER-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY, OBJECT-TYPE, Integer32, enterprises
        FROM SNMPv2-SMI;

indexProviderMIB MODULE-IDENTITY
    LAST-UPDATED "202612050000Z"
    ORGANIZATION "Test Org"
    CONTACT-INFO "test@example.com"
    DESCRIPTION "Provider defining validRemoteCol but not missingRemoteCol."
    ::= { enterprises 99990 }

validRemoteCol OBJECT-TYPE
    SYNTAX Integer32
    MAX-ACCESS not-accessible
    STATUS current
    DESCRIPTION "Valid remote column."
    ::= { indexProviderMIB 1 }

END
"""

MIMOSA_PATTERN_MIB = """
MIMOSA-MMP-ALARM-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY, OBJECT-TYPE, enterprises
        FROM SNMPv2-SMI;

mimosaAlarmMIB MODULE-IDENTITY
    LAST-UPDATED "202612050000Z"
    ORGANIZATION "Mimosa Networks"
    CONTACT-INFO "support@example.com"
    DESCRIPTION "Representative MIMOSA-MMP-ALARM-MIB hyphenated label fixture."
    ::= { enterprises 43356 }

mimosaAlarmType OBJECT-TYPE
    SYNTAX INTEGER {
        rf-link-down(1),
        gps-sync-lost(2),
        temp-high-warning(3),
        power-supply-fail(4)
    }
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Alarm type with hyphenated enum labels."
    ::= { mimosaAlarmMIB 1 }

END
"""

MIXED_FIX_MIB = """
MIXED-FIX-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY, OBJECT-TYPE, enterprises
        FROM SNMPv2-SMI
    DisplayString
        FROM SNMPv2-TC;

mixedFixMIB MODULE-IDENTITY
    LAST-UPDATED "202612050000Z"
    ORGANIZATION "Test Org"
    CONTACT-INFO "test@example.com"
    DESCRIPTION "Mixed unused-import + hyphenated label."
    ::= { enterprises 99989 }

mixedStatus OBJECT-TYPE
    SYNTAX INTEGER {
        link-up(1),
        link-down(2)
    }
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Hyphenated label must never be rewritten by --fix."
    ::= { mixedFixMIB 1 }

END
"""


# ---------------------------------------------------------------------------
# Unit tests: duplicate-enum-label (core) & cache round-trip
# ---------------------------------------------------------------------------


class TestDuplicateEnumLabel:
    def test_flagged_in_core_profile_smiv2_object_and_tc(self, tmp_path: Path) -> None:
        _write_mib(tmp_path, "DUP-LABEL-MIB", DUP_ENUM_LABEL_SMIV2_MIB)
        report = asyncio.run(run_lint(["DUP-LABEL-MIB"], _offline_config(), mib_dirs=[tmp_path]))
        dup_findings = [f for f in report.findings if f.check is CheckId.DUPLICATE_ENUM_LABEL]
        assert len(dup_findings) == 2
        assert all(f.severity is Severity.ERROR for f in dup_findings)
        symbols = {f.symbol for f in dup_findings}
        assert symbols == {"dupObj.dupLabel", "DupBitsTC.flagA"}
        # Points to the duplicate (second) occurrence, not the first
        by_sym = {f.symbol: f for f in dup_findings}
        assert by_sym["DupBitsTC.flagA"].line == 20
        assert by_sym["dupObj.dupLabel"].line == 26

    def test_flagged_in_smiv1_core_profile(self, tmp_path: Path) -> None:
        _write_mib(tmp_path, "DUP-SMIV1-MIB", DUP_ENUM_LABEL_SMIV1_MIB)
        report = asyncio.run(run_lint(["DUP-SMIV1-MIB"], _offline_config(), mib_dirs=[tmp_path]))
        dup_findings = [f for f in report.findings if f.check is CheckId.DUPLICATE_ENUM_LABEL]
        assert len(dup_findings) == 1
        assert dup_findings[0].severity is Severity.ERROR
        assert dup_findings[0].symbol == "dupV1Obj.link-up"

    def test_cache_round_trip_preserves_duplicate_enum_labels(self, tmp_path: Path) -> None:
        mib_dir = tmp_path / "mibs"
        mib_dir.mkdir()
        cache_dir = tmp_path / "cache"
        _write_mib(mib_dir, "DUP-LABEL-MIB", DUP_ENUM_LABEL_SMIV2_MIB)

        cold = asyncio.run(
            run_lint(["DUP-LABEL-MIB"], _offline_config(cache_dir), mib_dirs=[mib_dir])
        )
        warm = asyncio.run(
            run_lint(["DUP-LABEL-MIB"], _offline_config(cache_dir), mib_dirs=[mib_dir])
        )
        assert cold.findings == warm.findings
        assert len([f for f in warm.findings if f.check is CheckId.DUPLICATE_ENUM_LABEL]) == 2


# ---------------------------------------------------------------------------
# Unit tests: strict SMIv2 conformance checks
# ---------------------------------------------------------------------------


class TestStrictConformanceChecks:
    def test_invalid_named_number_label_smiv2_vs_smiv1(self, tmp_path: Path) -> None:
        _write_mib(tmp_path, "HYPHEN-V2-MIB", HYPHEN_SMIV2_MIB)
        _write_mib(tmp_path, "HYPHEN-V1-MIB", HYPHEN_SMIV1_MIB)

        # Core profile stays clean on hyphenated labels
        core_report = asyncio.run(
            run_lint(
                ["HYPHEN-V2-MIB", "HYPHEN-V1-MIB"],
                _offline_config(),
                mib_dirs=[tmp_path],
                profile="core",
            )
        )
        assert core_report.findings == []

        # Strict profile flags SMIv2 INTEGER & BITS, skips SMIv1
        strict_report = asyncio.run(
            run_lint(
                ["HYPHEN-V2-MIB", "HYPHEN-V1-MIB"],
                _offline_config(),
                mib_dirs=[tmp_path],
                profile="strict",
            )
        )
        label_findings = [
            f for f in strict_report.findings if f.check is CheckId.INVALID_NAMED_NUMBER_LABEL
        ]
        assert len(label_findings) == 4
        assert all(f.module == "HYPHEN-V2-MIB" for f in label_findings)
        assert all(f.severity is Severity.WARNING for f in label_findings)
        by_sym = {f.symbol: f for f in label_findings}
        assert "RFC 2578 §7.1.1" in by_sym["v2Enum.link-up"].message
        assert "SMIv1" in by_sym["v2Enum.link-up"].message
        assert "RFC 2578 §7.1.4" in by_sym["v2Bits.flag-alpha"].message
        assert by_sym["v2Enum.link-up"].line is not None
        assert by_sym["v2Bits.flag-alpha"].line is not None

    def test_invalid_named_number_label_uppercase_via_permissive(self, tmp_path: Path) -> None:
        _write_mib(tmp_path, "UPPER-ENUM-MIB", UPPERCASE_ENUM_SMIV2_MIB)
        report = asyncio.run(
            run_lint(
                ["UPPER-ENUM-MIB"],
                _offline_config(),
                mib_dirs=[tmp_path],
                permissive=True,
                profile="strict",
            )
        )
        label_findings = [
            f for f in report.findings if f.check is CheckId.INVALID_NAMED_NUMBER_LABEL
        ]
        assert len(label_findings) == 2
        by_sym = {f.symbol: f for f in label_findings}
        assert "uppercase" in by_sym["upperObj.LinkUp"].message
        assert "uppercase" in by_sym["upperObj.Bad-Label"].message
        assert "hyphen" in by_sym["upperObj.Bad-Label"].message

    def test_identifier_length_over_64(self, tmp_path: Path) -> None:
        _write_mib(tmp_path, "OVERLEN-MIB", OVERLENGTH_MIB)
        report = asyncio.run(
            run_lint(["OVERLEN-MIB"], _offline_config(), mib_dirs=[tmp_path], profile="strict")
        )
        len_findings = [f for f in report.findings if f.check is CheckId.IDENTIFIER_LENGTH]
        assert len(len_findings) == 3
        assert all(f.severity is Severity.WARNING for f in len_findings)
        assert all(f.line is not None for f in len_findings)
        # Exactly 64-char identifier is not flagged
        assert not any("exact64" in (f.symbol or "") for f in len_findings)

    def test_duplicate_enum_value(self, tmp_path: Path) -> None:
        _write_mib(tmp_path, "DUP-VAL-MIB", DUP_VALUE_MIB)
        report = asyncio.run(
            run_lint(["DUP-VAL-MIB"], _offline_config(), mib_dirs=[tmp_path], profile="strict")
        )
        val_findings = [f for f in report.findings if f.check is CheckId.DUPLICATE_ENUM_VALUE]
        assert len(val_findings) == 2
        assert all(f.severity is Severity.WARNING for f in val_findings)
        assert {f.symbol for f in val_findings} == {"dupValObj.valTwo", "dupBitValObj.bitSecond"}
        assert all(f.line is not None for f in val_findings)

    def test_invalid_index_reference(self, tmp_path: Path) -> None:
        _write_mib(tmp_path, "INDEX-TEST-MIB", INDEX_CHECK_MIB)
        _write_mib(tmp_path, "INDEX-PROVIDER-MIB", INDEX_PROVIDER_MIB)
        report = asyncio.run(
            run_lint(
                ["INDEX-TEST-MIB"],
                _offline_config(),
                mib_dirs=[tmp_path],
                select={CheckId.INVALID_INDEX_REFERENCE},
            )
        )
        idx_findings = [f for f in report.findings if f.check is CheckId.INVALID_INDEX_REFERENCE]
        assert len(idx_findings) == 4
        assert all(f.severity is Severity.ERROR for f in idx_findings)
        by_sym = {f.symbol: f for f in idx_findings}
        assert set(by_sym) == {
            "undefinedCol",
            "notAColumn",
            "someTrap",
            "missingRemoteCol",
        }
        assert "NOTIFICATION-TYPE" in by_sym["someTrap"].message
        assert all(f.line is not None and f.column is not None for f in idx_findings)

        # Bare SMI base types (INTEGER, OCTET STRING) in legacy SMIv1 tables are skipped
        from trishul_smi.models.mib_module import MibModule
        from trishul_smi.models.mib_object import MibObject

        legacy_mod = MibModule(
            name="LEGACY-IDX-MIB",
            language="SMIv1",
            objects={
                "legacyEntry": MibObject(
                    name="legacyEntry",
                    oid="1.3.6.1.4.1.99980.1",
                    oid_path=[1, 3, 6, 1, 4, 1, 99980, 1],
                    object_type="OBJECT-TYPE",
                    index=["INTEGER", "OCTET STRING"],
                )
            },
        )
        assert lint_modules([legacy_mod], select={CheckId.INVALID_INDEX_REFERENCE}) == []

    def test_clean_smiv2_module_passes_strict(self, tmp_path: Path) -> None:
        _write_mib(tmp_path, "CLEAN-MIB", CLEAN_SMIV2_MIB)
        report = asyncio.run(
            run_lint(["CLEAN-MIB"], _offline_config(), mib_dirs=[tmp_path], profile="strict")
        )
        assert report.findings == []
        assert report.resolve_errors == {}


# ---------------------------------------------------------------------------
# Profiles, --select / --ignore, --fix safety, and lint_modules API
# ---------------------------------------------------------------------------


class TestProfilesFilteringAndFix:
    def test_resolve_active_checks_precedence(self) -> None:
        assert resolve_active_checks("core") == CORE_CHECKS
        assert resolve_active_checks("strict") == STRICT_CHECKS
        assert resolve_active_checks("core", select={CheckId.IDENTIFIER_LENGTH}) == frozenset(
            {CheckId.IDENTIFIER_LENGTH}
        )
        assert resolve_active_checks(
            "strict",
            select={CheckId.IDENTIFIER_LENGTH, CheckId.DUPLICATE_ENUM_VALUE},
            ignore={CheckId.DUPLICATE_ENUM_VALUE},
        ) == frozenset({CheckId.IDENTIFIER_LENGTH})
        with pytest.raises(ValueError, match="Unknown lint profile"):
            resolve_active_checks("invalid")  # type: ignore[arg-type]

    def test_lint_modules_direct_api_with_sources(self) -> None:
        parser = SmiParser()
        mod = parser.parse(HYPHEN_SMIV2_MIB)
        findings = lint_modules(
            [mod],
            profile="strict",
            sources={"HYPHEN-V2-MIB": HYPHEN_SMIV2_MIB},
        )
        assert len(findings) == 4
        assert all(f.line is not None and f.column is not None for f in findings)

    def test_cli_profile_select_ignore_and_unknown_check_exit_2(self, tmp_path: Path) -> None:
        _write_mib(tmp_path, "HYPHEN-V2-MIB", HYPHEN_SMIV2_MIB)

        # Default core profile exits 0
        res_core = runner.invoke(
            app,
            ["lint", "HYPHEN-V2-MIB", "-d", str(tmp_path), "--cache-dir", ""],
        )
        assert res_core.exit_code == 0, res_core.output

        # Strict profile exits 1 with findings
        res_strict = runner.invoke(
            app,
            [
                "lint",
                "HYPHEN-V2-MIB",
                "-d",
                str(tmp_path),
                "--profile",
                "strict",
                "--cache-dir",
                "",
            ],
        )
        assert res_strict.exit_code == 1
        assert "invalid-named-number-label" in res_strict.output

        # Strict + --ignore invalid-named-number-label exits 0
        res_ignored = runner.invoke(
            app,
            [
                "lint",
                "HYPHEN-V2-MIB",
                "-d",
                str(tmp_path),
                "--profile",
                "strict",
                "--ignore",
                "invalid-named-number-label",
                "--cache-dir",
                "",
            ],
        )
        assert res_ignored.exit_code == 0

        # --select comma-separated works
        res_select = runner.invoke(
            app,
            [
                "lint",
                "HYPHEN-V2-MIB",
                "-d",
                str(tmp_path),
                "--select",
                "invalid-named-number-label,identifier-length",
                "--cache-dir",
                "",
            ],
        )
        assert res_select.exit_code == 1
        assert "invalid-named-number-label" in res_select.output

        # Unknown check ID exits 2
        res_bad = runner.invoke(
            app,
            [
                "lint",
                "HYPHEN-V2-MIB",
                "-d",
                str(tmp_path),
                "--select",
                "not-a-real-check",
                "--cache-dir",
                "",
            ],
        )
        assert res_bad.exit_code == 2
        assert "not-a-real-check" in res_bad.output
        assert "duplicate-enum-label" in res_bad.output

        # Empty --ignore exits 2
        res_empty = runner.invoke(
            app,
            [
                "lint",
                "HYPHEN-V2-MIB",
                "-d",
                str(tmp_path),
                "--ignore",
                " , ",
                "--cache-dir",
                "",
            ],
        )
        assert res_empty.exit_code == 2

    def test_fix_remains_import_only_on_mixed_module(self, tmp_path: Path) -> None:
        mib_file = _write_mib(tmp_path, "MIXED-FIX-MIB", MIXED_FIX_MIB)
        report = asyncio.run(
            run_lint(
                ["MIXED-FIX-MIB"],
                _offline_config(),
                mib_dirs=[tmp_path],
                profile="strict",
                fix=True,
            )
        )
        # unused-import (DisplayString) was fixed; hyphenated labels remain untouched
        assert any(e.check is CheckId.UNUSED_IMPORT for e in report.fixed)
        assert len(report.findings) == 2
        assert all(f.check is CheckId.INVALID_NAMED_NUMBER_LABEL for f in report.findings)
        rewritten = mib_file.read_text(encoding="utf-8")
        assert "DisplayString" not in rewritten
        assert "link-up(1)" in rewritten
        assert "link-down(2)" in rewritten
        # Post---fix line numbers must reflect the rewritten file (after import removal)
        rewritten_lines = rewritten.splitlines()
        by_sym = {f.symbol: f for f in report.findings}
        up_line = by_sym["mixedStatus.link-up"].line
        down_line = by_sym["mixedStatus.link-down"].line
        assert up_line is not None and "link-up(1)" in rewritten_lines[up_line - 1]
        assert down_line is not None and "link-down(2)" in rewritten_lines[down_line - 1]


# ---------------------------------------------------------------------------
# Additive line/column in JSON & text output
# ---------------------------------------------------------------------------


class TestLocationsAndRendering:
    def test_json_line_column_additive_only_when_present(self) -> None:
        f_no_loc = LintFinding(
            check=CheckId.UNUSED_IMPORT,
            severity=Severity.WARNING,
            module="A-MIB",
            symbol="Integer32",
            message="unused",
        )
        f_with_loc = LintFinding(
            check=CheckId.DUPLICATE_ENUM_LABEL,
            severity=Severity.ERROR,
            module="A-MIB",
            symbol="obj.dup",
            message="dup",
            line=14,
            column=9,
        )
        report = LintReport(
            findings=[f_with_loc, f_no_loc],
            summary=LintSummary(modules_checked=1, errors=1, warnings=1),
            resolve_errors={},
        )
        doc = lint_report_to_dict(report)
        assert doc["findings"][0]["line"] == 14
        assert doc["findings"][0]["column"] == 9
        assert "line" not in doc["findings"][1]
        assert "column" not in doc["findings"][1]

        text = format_lint_report_text(report)
        assert "[A-MIB:14:9] obj.dup (duplicate-enum-label): dup" in text
        assert "[A-MIB] Integer32 (unused-import): unused" in text

    def test_comments_and_strings_do_not_mislead_locator(self, tmp_path: Path) -> None:
        mib_text = """
COMMENT-LOC-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY, OBJECT-TYPE, enterprises
        FROM SNMPv2-SMI;

commentLocMIB MODULE-IDENTITY
    LAST-UPDATED "202612050000Z"
    ORGANIZATION "Test Org"
    CONTACT-INFO "test@example.com"
    DESCRIPTION "Mentions link-up(1) inside a description string."
    ::= { enterprises 99988 }

-- link-up(1) in a comment must be skipped
realObj OBJECT-TYPE
    SYNTAX INTEGER {
        link-up(1)
    }
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Real enum."
    ::= { commentLocMIB 1 }

END
"""
        _write_mib(tmp_path, "COMMENT-LOC-MIB", mib_text)
        report = asyncio.run(
            run_lint(
                ["COMMENT-LOC-MIB"],
                _offline_config(),
                mib_dirs=[tmp_path],
                profile="strict",
            )
        )
        assert len(report.findings) == 1
        assert report.findings[0].line == 16
        assert report.findings[0].column == 9

    def test_inline_closed_asn1_comment_preserves_trailing_tokens(self) -> None:
        from trishul_smi.models.mib_module import MibModule
        from trishul_smi.models.mib_object import MibObject

        mib_text = """INLINE-COMMENT-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY, OBJECT-TYPE, enterprises
        FROM SNMPv2-SMI;

inlineObj OBJECT-TYPE -- inline - note -- SYNTAX INTEGER { link-up(1) }
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Enum follows inline closed comment on same line."
    ::= { enterprises 99987 }

END
"""
        mod = MibModule(
            name="INLINE-COMMENT-MIB",
            language="SMIv2",
            objects={
                "inlineObj": MibObject(
                    name="inlineObj",
                    oid="1.3.6.1.4.1.99987",
                    oid_path=[1, 3, 6, 1, 4, 1, 99987],
                    object_type="OBJECT-TYPE",
                    syntax="INTEGER",
                    status="current",
                    description="Enum follows inline closed comment on same line.",
                    constraints={"kind": "enum", "data": [["link-up", 1]]},
                )
            },
        )
        findings = lint_modules(
            [mod],
            select={CheckId.INVALID_NAMED_NUMBER_LABEL},
            sources={"INLINE-COMMENT-MIB": mib_text},
        )
        assert len(findings) == 1
        assert findings[0].line == 6
        expected_col = mib_text.splitlines()[5].index("link-up") + 1
        assert findings[0].column == expected_col


# ---------------------------------------------------------------------------
# SARIF 2.1.0 output
# ---------------------------------------------------------------------------


class TestSarifOutput:
    def test_sarif_structure_findings_parse_and_resolve_errors(self, tmp_path: Path) -> None:
        mib_path = _write_mib(tmp_path, "HYPHEN-V2-MIB", HYPHEN_SMIV2_MIB)
        report = asyncio.run(
            run_lint(
                ["HYPHEN-V2-MIB", "MISSING-MOD"],
                _offline_config(),
                mib_dirs=[tmp_path],
                profile="strict",
            )
        )
        sarif = json.loads(format_lint_report_sarif(report))
        assert sarif["$schema"] == "https://json.schemastore.org/sarif-2.1.0.json"
        assert sarif["version"] == "2.1.0"
        assert len(sarif["runs"]) == 1

        run = sarif["runs"][0]
        driver = run["tool"]["driver"]
        assert driver["name"] == "trishul-smi"
        assert driver["version"]
        rule_ids = {r["id"] for r in driver["rules"]}
        assert VALID_CHECK_IDS.issubset(rule_ids)
        assert "resolve-error" in rule_ids
        for rule in driver["rules"]:
            assert rule["shortDescription"]["text"]
            assert rule["defaultConfiguration"]["level"] in {"error", "warning"}

        results = run["results"]
        assert len(results) == 5  # 4 hyphen warnings + 1 missing module resolve-error
        label_res = [r for r in results if r["ruleId"] == "invalid-named-number-label"]
        assert len(label_res) == 4
        assert all(r["level"] == "warning" for r in label_res)
        first_loc = label_res[0]["locations"][0]["physicalLocation"]
        assert first_loc["artifactLocation"]["uri"] == mib_path.as_uri()
        assert first_loc["region"]["startLine"] >= 1
        assert first_loc["region"]["startColumn"] >= 1

        resolve_res = [r for r in results if r["ruleId"] == "resolve-error"]
        assert len(resolve_res) == 1
        assert resolve_res[0]["level"] == "error"

    def test_sarif_parse_diagnostics_and_clean_run(self) -> None:
        diag_report = LintReport(
            findings=[],
            summary=LintSummary(modules_checked=0, errors=0, warnings=0),
            resolve_errors={"BROKEN-MIB": "Parse error at line 10, col 5"},
            parse_diagnostics={
                "BROKEN-MIB": ParseDiagnostic(
                    line=10,
                    col=5,
                    token="LinkUp",
                    hint="Use lowercase initial letter",
                    excerpt="LinkUp(1)",
                )
            },
            source_paths={"BROKEN-MIB": "/mibs/BROKEN-MIB.mib"},
        )
        sarif = lint_report_to_sarif_dict(diag_report)
        rules = {r["id"] for r in sarif["runs"][0]["tool"]["driver"]["rules"]}
        assert "parse-error" in rules
        results = sarif["runs"][0]["results"]
        assert len(results) == 1
        assert results[0]["ruleId"] == "parse-error"
        assert results[0]["level"] == "error"
        phys = results[0]["locations"][0]["physicalLocation"]
        assert phys["artifactLocation"]["uri"] == "file:///mibs/BROKEN-MIB.mib"
        assert phys["region"] == {"startLine": 10, "startColumn": 5}

        clean_report = LintReport(
            findings=[],
            summary=LintSummary(modules_checked=1, errors=0, warnings=0),
            resolve_errors={},
        )
        clean_sarif = json.loads(format_lint_report_sarif(clean_report))
        assert clean_sarif["runs"][0]["results"] == []

    def test_cli_format_sarif_emits_pure_json(self, tmp_path: Path) -> None:
        _write_mib(tmp_path, "HYPHEN-V2-MIB", HYPHEN_SMIV2_MIB)
        res = runner.invoke(
            app,
            [
                "lint",
                "HYPHEN-V2-MIB",
                "-d",
                str(tmp_path),
                "--profile",
                "strict",
                "--format",
                "sarif",
                "--cache-dir",
                "",
            ],
            env={"FORCE_COLOR": "1"},
        )
        assert res.exit_code == 1
        assert "\x1b[" not in res.stdout
        sarif = json.loads(res.stdout)
        assert sarif["version"] == "2.1.0"
        assert len(sarif["runs"][0]["results"]) == 4

    def test_to_sarif_uri_windows_posix_and_relative_paths(self) -> None:
        assert _to_sarif_uri(r"C:\mibs\MY MIB.mib") == "file:///C:/mibs/MY%20MIB.mib"
        assert _to_sarif_uri(r"\\server\share\MY MIB.mib") == "file://server/share/MY%20MIB.mib"
        assert _to_sarif_uri("/tmp/my mibs/TEST MIB.mib") == "file:///tmp/my%20mibs/TEST%20MIB.mib"
        assert _to_sarif_uri(r"mibs\MY MIB.mib") == "mibs/MY%20MIB.mib"
        assert _to_sarif_uri("IF-MIB") == "IF-MIB"


# ---------------------------------------------------------------------------
# MIMOSA-MMP-ALARM-MIB fixture & optional smilint differential test
# ---------------------------------------------------------------------------


class TestMimosaFixtureAndSmilintDiff:
    def test_mimosa_hyphenated_labels_flagged_in_strict(self, tmp_path: Path) -> None:
        _write_mib(tmp_path, "MIMOSA-MMP-ALARM-MIB", MIMOSA_PATTERN_MIB)
        core = asyncio.run(
            run_lint(["MIMOSA-MMP-ALARM-MIB"], _offline_config(), mib_dirs=[tmp_path])
        )
        assert core.findings == []

        strict = asyncio.run(
            run_lint(
                ["MIMOSA-MMP-ALARM-MIB"],
                _offline_config(),
                mib_dirs=[tmp_path],
                profile="strict",
            )
        )
        assert len(strict.findings) == 4
        assert all(f.check is CheckId.INVALID_NAMED_NUMBER_LABEL for f in strict.findings)
        assert all(f.line is not None for f in strict.findings)

    @pytest.mark.skipif(shutil.which("smilint") is None, reason="smilint not installed")
    def test_smilint_differential_mimosa_fixture(self, tmp_path: Path) -> None:
        mib_file = _write_mib(tmp_path, "MIMOSA-MMP-ALARM-MIB", MIMOSA_PATTERN_MIB)
        proc = subprocess.run(
            ["smilint", "-l", "6", str(mib_file)],
            capture_output=True,
            text=True,
            check=False,
        )
        strict = asyncio.run(
            run_lint(
                ["MIMOSA-MMP-ALARM-MIB"],
                _offline_config(),
                mib_dirs=[tmp_path],
                profile="strict",
            )
        )
        # Both smilint and trishul-smi --profile strict flag the hyphenated enum labels.
        assert len(strict.findings) == 4
        assert "hyphen" in (proc.stdout + proc.stderr).lower()
