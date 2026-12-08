"""Tests for fast MIB validation, smart --mib-dir discovery, and tsmi check (issue #71)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from trishul_smi.cli.main import app
from trishul_smi.errors import ParseError
from trishul_smi.parser import SmiParser
from trishul_smi.parser.diagnostics import (
    HINT_MISSING_END,
    HINT_NOT_A_MIB,
    HINT_UNDERSCORE_IDENTIFIER,
)
from trishul_smi.validation import (
    ValidationResult,
    is_mib_file,
    is_mib_source,
    validate_mib,
)

runner = CliRunner()

VALID_SMIV2 = """\
DEMO-MIB DEFINITIONS ::= BEGIN
IMPORTS
    OBJECT-TYPE, Integer32, enterprises
        FROM SNMPv2-SMI;

demoRoot OBJECT IDENTIFIER ::= { enterprises 99999 }

demoScalar OBJECT-TYPE
    SYNTAX      Integer32
    MAX-ACCESS  read-only
    STATUS      current
    DESCRIPTION "A valid scalar."
    ::= { demoRoot 1 }
END
"""

VALID_SMIV1 = """\
LEGACY-MIB DEFINITIONS ::= BEGIN
IMPORTS
    OBJECT-TYPE, enterprises
        FROM RFC1155-SMI;

legacyRoot OBJECT IDENTIFIER ::= { enterprises 99998 }

legacyScalar OBJECT-TYPE
    SYNTAX      INTEGER
    ACCESS      read-only
    STATUS      mandatory
    DESCRIPTION "A valid SMIv1 scalar."
    ::= { legacyRoot 1 }
END
"""

PERMISSIVE_ONLY_MIB = """\
VENDOR-MIB DEFINITIONS ::= BEGIN
IMPORTS
    OBJECT-TYPE, enterprises
        FROM SNMPv2-SMI;

vendorRoot OBJECT IDENTIFIER ::= { enterprises 99997 }

vendorStatus OBJECT-TYPE
    SYNTAX      INTEGER { Up(1), Down(2) }
    MAX-ACCESS  read-only
    STATUS      current
    DESCRIPTION "Uppercase enum labels."
    ::= { vendorRoot 1 }
END
"""


class TestIsMibSource:
    """Unit tests for zero-Lark structural MIB source sniffing."""

    def test_valid_smiv2_and_smiv1(self) -> None:
        assert is_mib_source(VALID_SMIV2) is True
        assert is_mib_source(VALID_SMIV1) is True
        assert is_mib_source("\ufeff" + VALID_SMIV2) is True

    def test_long_200_line_license_header(self) -> None:
        header = "\n".join(f"-- License line {i}: Copyright (c) Vendor Corp." for i in range(200))
        src = f"{header}\n{VALID_SMIV2}"
        assert is_mib_source(src) is True

    def test_inline_asn1_comments_before_header(self) -> None:
        src = "-- inline comment -- MY-MIB -- another -- DEFINITIONS ::= BEGIN\nEND\n"
        assert is_mib_source(src) is True

    def test_header_inside_comment_is_rejected(self) -> None:
        src = "-- FAKE-MIB DEFINITIONS ::= BEGIN\n-- just a comment file\n"
        assert is_mib_source(src) is False

    @pytest.mark.parametrize(
        "payload",
        [
            "",
            "   \n\t\n",
            "README\nThis directory contains vendor SNMP MIBs.\n",
            "MIT License\n\nCopyright (c) 2026 Example Corp.\n",
            "<!DOCTYPE html><html><head><title>404 Not Found</title></head></html>",
            '{"name": "DEMO-MIB", "objects": {}}',
            "<?xml version='1.0'?><mib><name>DEMO-MIB</name></mib>",
            "DEMO-MIB DEFINITIONS ::= BEGIN\x00END\n",
            '{"example": "FOO-MIB DEFINITIONS ::= BEGIN"}',
            '"FOO-MIB DEFINITIONS ::= BEGIN"',
            "README: Example MIB header\nFOO-MIB DEFINITIONS ::= BEGIN\nEND\n",
        ],
    )
    def test_rejects_non_mib_and_nul_payloads(self, payload: str) -> None:
        assert is_mib_source(payload) is False

    def test_max_scan_chars_bounds_scan(self) -> None:
        padded = ("-- " + "x" * 70 + "\n") * 20 + VALID_SMIV2
        assert is_mib_source(padded, max_scan_chars=100) is False
        assert is_mib_source(padded, max_scan_chars=0) is False
        assert is_mib_source(padded, max_scan_chars=65536) is True

    def test_zero_lark_import_on_sniff(self) -> None:
        code = (
            "import sys\n"
            "from trishul_smi import is_mib_source, is_mib_file, validate_mib, ValidationResult\n"
            "assert is_mib_source('FOO-MIB DEFINITIONS ::= BEGIN\\nEND\\n') is True\n"
            "assert is_mib_source('README text') is False\n"
            "res = validate_mib('README text')\n"
            "assert res.valid is False and res.is_mib is False\n"
            "assert 'lark' not in sys.modules, 'lark was imported for non-MIB sniff!'\n"
            "print('ok')\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert proc.stdout.strip().splitlines()[-1] == "ok"


class TestIsMibFile:
    """Unit tests for file-level structural sniffing."""

    def test_valid_file_and_latin1_fallback(self, tmp_path: Path) -> None:
        mib = tmp_path / "DEMO-MIB.mib"
        mib.write_text(VALID_SMIV2, encoding="utf-8")
        assert is_mib_file(mib) is True
        assert is_mib_file(str(mib)) is True

        latin1_mib = tmp_path / "LATIN1-MIB.txt"
        latin1_mib.write_bytes(b"-- Caf\xe9 vendor MIB\n" + VALID_SMIV2.encode("ascii"))
        assert is_mib_file(latin1_mib) is True

    def test_rejects_readme_license_html_binary_empty_dir_missing(self, tmp_path: Path) -> None:
        readme = tmp_path / "README.txt"
        readme.write_text("Vendor MIB package readme.\n", encoding="utf-8")
        license_file = tmp_path / "LICENSE.txt"
        license_file.write_text("Apache License 2.0\n", encoding="utf-8")
        html_404 = tmp_path / "404.txt"
        html_404.write_text("<html><body>404 Not Found</body></html>", encoding="utf-8")
        binary = tmp_path / "blob.mib"
        binary.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
        empty = tmp_path / "empty.mib"
        empty.write_bytes(b"")
        subdir = tmp_path / "subdir"
        subdir.mkdir()

        for candidate in (readme, license_file, html_404, binary, empty, subdir):
            assert is_mib_file(candidate) is False
        assert is_mib_file(tmp_path / "does-not-exist.mib") is False
        assert is_mib_file(readme, max_bytes=0) is False


class TestValidateMib:
    """Unit tests for parse-only validate_mib() API."""

    def test_valid_source_and_path(self, tmp_path: Path) -> None:
        res_src = validate_mib(VALID_SMIV2)
        assert isinstance(res_src, ValidationResult)
        assert res_src.valid is True
        assert res_src.is_mib is True
        assert res_src.path is None
        assert res_src.module_name == "DEMO-MIB"
        assert res_src.dialect == "SMIv2"
        assert res_src.warnings == ()
        assert res_src.error is None
        d = res_src.to_dict()
        assert d["valid"] is True
        assert d["path"] is None
        assert d["module_name"] == "DEMO-MIB"

        mib_file = tmp_path / "LEGACY-MIB.mib"
        mib_file.write_text(VALID_SMIV1, encoding="utf-8")
        res_file = validate_mib(mib_file)
        assert res_file.valid is True
        assert res_file.is_mib is True
        assert res_file.path == mib_file
        assert res_file.module_name == "LEGACY-MIB"
        assert res_file.dialect == "SMIv1"
        assert res_file.to_dict()["path"] == str(mib_file)

        # Explicit is_path=True with string path
        res_str_path = validate_mib(str(mib_file), is_path=True)
        assert res_str_path.valid is True
        assert res_str_path.path == mib_file

    def test_strict_vs_permissive(self) -> None:
        strict = validate_mib(PERMISSIVE_ONLY_MIB, permissive=False)
        assert strict.valid is False
        assert strict.is_mib is True
        assert strict.error is not None
        assert strict.line is not None
        assert strict.hint is not None

        perm = validate_mib(PERMISSIVE_ONLY_MIB, permissive=True)
        assert perm.valid is True
        assert perm.is_mib is True
        assert perm.module_name == "VENDOR-MIB"
        assert len(perm.warnings) >= 1

    def test_non_mib_and_binary_and_error_paths(self, tmp_path: Path) -> None:
        res = validate_mib("<html><body>404 Not Found</body></html>")
        assert res.valid is False
        assert res.is_mib is False
        assert res.hint == HINT_NOT_A_MIB
        assert res.error == HINT_NOT_A_MIB

        binary = tmp_path / "bin.mib"
        binary.write_bytes(b"DEMO-MIB DEFINITIONS ::= BEGIN\x00END")
        res_bin = validate_mib(binary)
        assert res_bin.valid is False
        assert res_bin.is_mib is False
        assert res_bin.hint == HINT_NOT_A_MIB

        missing = tmp_path / "missing.mib"
        res_missing = validate_mib(missing)
        assert res_missing.valid is False
        assert res_missing.is_mib is False
        assert res_missing.error is not None and "Cannot read file" in res_missing.error

        subdir = tmp_path / "adir"
        subdir.mkdir()
        res_dir = validate_mib(subdir)
        assert res_dir.valid is False
        assert res_dir.is_mib is False
        assert res_dir.error is not None and "Not a regular file" in res_dir.error

        big = tmp_path / "big.mib"
        big.write_text(VALID_SMIV2, encoding="utf-8")
        res_big = validate_mib(big, max_mib_size=10)
        assert res_big.valid is False
        assert res_big.is_mib is False
        assert res_big.error is not None and "exceeds maximum MIB size" in res_big.error

        res_big_str = validate_mib(VALID_SMIV2, max_mib_size=10)
        assert res_big_str.valid is False
        assert res_big_str.is_mib is False
        assert res_big_str.error is not None and "exceeds maximum MIB size" in res_big_str.error


class TestNotAMibDiagnostics:
    """Verify HINT_NOT_A_MIB vs HINT_MISSING_END in parser diagnostics."""

    def test_parser_emits_not_a_mib_hint_on_readme(self) -> None:
        with pytest.raises(ParseError) as exc_info:
            SmiParser().parse("README: vendor_notes and setup guide\n")
        assert exc_info.value.hint == HINT_NOT_A_MIB

    def test_truncated_real_mib_still_gets_missing_end_hint(self) -> None:
        truncated = "TRUNC-MIB DEFINITIONS ::= BEGIN\nmyRoot OBJECT IDENTIFIER ::= { iso 1 }\n"
        with pytest.raises(ParseError) as exc_info:
            SmiParser().parse(truncated)
        assert exc_info.value.hint == HINT_MISSING_END

    def test_underscored_module_name_gets_underscore_hint_not_not_a_mib(self) -> None:
        with pytest.raises(ParseError) as exc_info:
            SmiParser().parse("MY_MIB DEFINITIONS ::= BEGIN\nEND\n")
        assert exc_info.value.hint == HINT_UNDERSCORE_IDENTIFIER


class TestMibDirSmartDiscovery:
    """Verify --mib-dir auto-discovery skips non-MIB files while explicit names fail loudly."""

    def test_compile_and_lint_auto_discovery_skip_non_mibs(self, tmp_path: Path) -> None:
        mib_dir = tmp_path / "mibs"
        mib_dir.mkdir()
        out_dir = tmp_path / "out"

        (mib_dir / "DEMO-MIB.mib").write_text(
            "DEMO-MIB DEFINITIONS ::= BEGIN\n"
            "demoRoot OBJECT IDENTIFIER ::= { iso 3 6 1 4 1 99999 }\n"
            "END\n",
            encoding="utf-8",
        )
        (mib_dir / "README.txt").write_text("Vendor MIB readme\n", encoding="utf-8")
        (mib_dir / "LICENSE.txt").write_text("MIT License\n", encoding="utf-8")
        (mib_dir / "CHANGELOG").write_text("v1.0 initial release\n", encoding="utf-8")
        (mib_dir / "binary.mib").write_bytes(b"\x00\x01\x02\x03not a mib")

        res_compile = runner.invoke(
            app,
            ["compile", "-d", str(mib_dir), "-o", str(out_dir), "--cache-dir", ""],
        )
        assert res_compile.exit_code == 0, res_compile.output
        assert (out_dir / "DEMO-MIB.json").is_file()
        assert not (out_dir / "README.json").exists()

        res_lint = runner.invoke(
            app,
            ["lint", "-d", str(mib_dir), "--cache-dir", "", "--format", "json"],
        )
        assert res_lint.exit_code == 0, res_lint.output
        data = json.loads(res_lint.stdout)
        assert data["summary"]["modules_checked"] == 1
        assert data["resolve_errors"] == {}

    def test_explicit_non_mib_name_fails_loudly_with_hint(self, tmp_path: Path) -> None:
        mib_dir = tmp_path / "mibs"
        mib_dir.mkdir()
        out_dir = tmp_path / "out"
        (mib_dir / "README.txt").write_text("Not a MIB file at all.\n", encoding="utf-8")

        res = runner.invoke(
            app,
            ["compile", "README", "-d", str(mib_dir), "-o", str(out_dir), "--cache-dir", ""],
        )
        assert res.exit_code == 1, res.output
        assert "does not appear to be an SMI MIB module" in res.output


class TestTsmiCheckCli:
    """CLI tests for `tsmi check` subcommand."""

    def test_check_valid_files_and_directory(self, tmp_path: Path) -> None:
        mib_dir = tmp_path / "mibs"
        mib_dir.mkdir()
        f1 = mib_dir / "DEMO-MIB.mib"
        f2 = mib_dir / "LEGACY-MIB.mib"
        f1.write_text(VALID_SMIV2, encoding="utf-8")
        f2.write_text(VALID_SMIV1, encoding="utf-8")
        # Hidden dotfile in directory should be ignored during directory expansion
        (mib_dir / ".DS_Store").write_bytes(b"\x00\x01")

        res_text = runner.invoke(app, ["check", str(mib_dir)])
        assert res_text.exit_code == 0, res_text.output
        assert "DEMO-MIB" in res_text.output
        assert "LEGACY-MIB" in res_text.output
        assert "2 valid, 0 invalid" in res_text.output

        res_json = runner.invoke(app, ["check", str(f1), str(f2), "--format", "json"])
        assert res_json.exit_code == 0, res_json.output
        payload = json.loads(res_json.stdout)
        assert payload["valid"] is True
        assert payload["checked"] == 2
        assert payload["passed"] == 2
        assert payload["failed"] == 0
        assert [r["module_name"] for r in payload["results"]] == ["DEMO-MIB", "LEGACY-MIB"]

    def test_check_fast_mode_and_non_mib_failure(self, tmp_path: Path) -> None:
        good = tmp_path / "GOOD-MIB.mib"
        good.write_text(
            "GOOD-MIB DEFINITIONS ::= BEGIN\n  broken syntax !!!\nEND\n", encoding="utf-8"
        )
        readme = tmp_path / "README.txt"
        readme.write_text("Just a readme\n", encoding="utf-8")

        # --fast only checks header: good passes even with broken body, readme fails
        res_fast_ok = runner.invoke(app, ["check", "--fast", str(good)])
        assert res_fast_ok.exit_code == 0, res_fast_ok.output
        assert "MIB header detected" in res_fast_ok.output

        res_fast_fail = runner.invoke(
            app, ["check", "--fast", "--format", "json", str(good), str(readme)]
        )
        assert res_fast_fail.exit_code == 1
        payload = json.loads(res_fast_fail.stdout)
        assert payload["valid"] is False
        assert payload["fast"] is True
        assert payload["passed"] == 1
        assert payload["failed"] == 1
        assert payload["results"][1]["is_mib"] is False
        assert payload["results"][1]["hint"] == HINT_NOT_A_MIB

    def test_check_permissive_flag(self, tmp_path: Path) -> None:
        vendor = tmp_path / "VENDOR-MIB.mib"
        vendor.write_text(PERMISSIVE_ONLY_MIB, encoding="utf-8")

        res_strict = runner.invoke(app, ["check", str(vendor)])
        assert res_strict.exit_code == 1
        assert "FAIL" in res_strict.output

        res_perm = runner.invoke(app, ["check", "--permissive", str(vendor)])
        assert res_perm.exit_code == 0, res_perm.output
        assert "warning(s)" in res_perm.output

    def test_check_exit_code_2_errors(self, tmp_path: Path) -> None:
        # Missing path -> exit 2
        res_missing = runner.invoke(app, ["check", str(tmp_path / "nope.mib")])
        assert res_missing.exit_code == 2

        # Empty directory -> exit 2
        empty_dir = tmp_path / "empty"
        empty_dir.mkdir()
        res_empty = runner.invoke(app, ["check", str(empty_dir)])
        assert res_empty.exit_code == 2

        # Invalid --format -> exit 2
        f = tmp_path / "DEMO-MIB.mib"
        f.write_text(VALID_SMIV2, encoding="utf-8")
        res_fmt = runner.invoke(app, ["check", str(f), "--format", "xml"])
        assert res_fmt.exit_code == 2

    def test_check_json_happy_path_does_not_import_rich(self, tmp_path: Path) -> None:
        mib = tmp_path / "DEMO-MIB.mib"
        mib.write_text(VALID_SMIV2, encoding="utf-8")
        code = (
            "import sys\n"
            f"sys.argv = ['trishul-smi', 'check', '--fast', '--format', 'json', {str(mib)!r}]\n"
            "from trishul_smi.cli.main import app\n"
            "try:\n"
            "    app()\n"
            "except SystemExit as exc:\n"
            "    assert exc.code == 0, exc.code\n"
            "assert 'rich' not in sys.modules, 'rich imported on check --fast --format json'\n"
            "assert 'lark' not in sys.modules, 'lark imported on check --fast'\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        payload = json.loads(proc.stdout)
        assert payload["valid"] is True
