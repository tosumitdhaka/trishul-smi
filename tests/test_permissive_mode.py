"""Tests for opt-in permissive SMIv2 mode (issue #65)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from trishul_smi.cli.main import app
from trishul_smi.compiler import MibCompiler
from trishul_smi.config import CompilerConfig
from trishul_smi.errors import ParseError
from trishul_smi.lint import run_lint
from trishul_smi.parser.diagnostics import (
    HINT_SEQUENCE_TRAILING_COMMA,
    HINT_UPPERCASE_DESCRIPTOR,
    HINT_UPPERCASE_NAMED_NUMBER,
)
from trishul_smi.parser.smi_parser import SmiParser
from trishul_smi.reader.localfile import FileReader
from trishul_smi.resolver.resolver import source_fingerprint

runner = CliRunner()

# Exact trishul-snmp-suite#44 reproduction MIB
SUITE44_INTEGER_MIB = """WIFI-SEC-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY, OBJECT-TYPE, enterprises
        FROM SNMPv2-SMI;

wifiSecMib MODULE-IDENTITY
    LAST-UPDATED "202601010000Z"
    ORGANIZATION "Test Org"
    CONTACT-INFO "test@example.com"
    DESCRIPTION "Test MIB with uppercase enum labels and trailing comma."
    ::= { enterprises 99999 }

wifiAuthMode OBJECT-TYPE
    SYNTAX INTEGER {
        WPA2Personal(1),
        WPA3Personal(3),
    }
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Active Wi-Fi authentication mode."
    ::= { wifiSecMib 1 }
END
"""

BITS_PERMISSIVE_MIB = """ENV-SENSOR-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY, OBJECT-TYPE, enterprises
        FROM SNMPv2-SMI;

envSensorMib MODULE-IDENTITY
    LAST-UPDATED "202601010000Z"
    ORGANIZATION "Test Org"
    CONTACT-INFO "test@example.com"
    DESCRIPTION "Test MIB with uppercase BITS labels and trailing comma."
    ::= { enterprises 99998 }

tempAlarmFlags OBJECT-TYPE
    SYNTAX BITS {
        HighTemp(0),
        LowTemp(1),
    }
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Temperature alarm flag bits."
    ::= { envSensorMib 1 }
END
"""

LOWERCASE_TRAILING_COMMA_MIB = """LOWER-TRAILING-MIB DEFINITIONS ::= BEGIN
IMPORTS
    OBJECT-TYPE
        FROM SNMPv2-SMI;

wifiAuthMode OBJECT-TYPE
    SYNTAX INTEGER {
        wpa2Personal(1),
        wpa3Personal(3),
    }
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Lowercase labels with trailing comma."
    ::= { iso 1 }
END
"""


# ---------------------------------------------------------------------------
# Parser strict vs permissive behavior
# ---------------------------------------------------------------------------


class TestSmiParserPermissiveMode:
    def test_strict_default_rejects_uppercase_integer_enum_with_rfc_hint(self) -> None:
        with pytest.raises(ParseError) as exc_info:
            SmiParser().parse(SUITE44_INTEGER_MIB)

        err = exc_info.value
        assert err.line == 15
        assert err.column == 9
        assert err.token == "WPA2Personal"
        assert err.hint == HINT_UPPERCASE_NAMED_NUMBER
        assert err.excerpt is not None
        assert "WPA2Personal(1)," in err.excerpt
        assert "^" in err.excerpt
        assert HINT_UPPERCASE_NAMED_NUMBER in str(err)

    def test_strict_default_rejects_uppercase_bits_with_rfc_hint(self) -> None:
        with pytest.raises(ParseError) as exc_info:
            SmiParser().parse(BITS_PERMISSIVE_MIB)

        err = exc_info.value
        assert err.line == 15
        assert err.column == 9
        assert err.token == "HighTemp"
        assert err.hint == HINT_UPPERCASE_NAMED_NUMBER
        assert err.excerpt is not None
        assert "HighTemp(0)," in err.excerpt
        assert "^" in err.excerpt

    def test_permissive_accepts_integer_enum_uppercase_labels_and_trailing_comma(self) -> None:
        module = SmiParser().parse(SUITE44_INTEGER_MIB, permissive=True)

        assert module.name == "WIFI-SEC-MIB"
        obj = module.objects["wifiAuthMode"]
        assert obj.constraints == {
            "kind": "enum",
            "data": [["WPA2Personal", 1], ["WPA3Personal", 3]],
        }
        # Expect two uppercase-label warnings and one trailing-comma warning
        assert any("WPA2Personal" in w and "line 15" in w for w in module.warnings)
        assert any("WPA3Personal" in w and "line 16" in w for w in module.warnings)
        assert any("trailing comma" in w.lower() and "line 16" in w for w in module.warnings)

    def test_permissive_accepts_bits_uppercase_labels_and_trailing_comma(self) -> None:
        module = SmiParser().parse(BITS_PERMISSIVE_MIB, permissive=True)

        assert module.name == "ENV-SENSOR-MIB"
        obj = module.objects["tempAlarmFlags"]
        assert obj.constraints == {
            "kind": "bits",
            "data": [["HighTemp", 0], ["LowTemp", 1]],
        }
        assert any("HighTemp" in w and "line 15" in w for w in module.warnings)
        assert any("LowTemp" in w and "line 16" in w for w in module.warnings)
        assert any("trailing comma" in w.lower() and "line 16" in w for w in module.warnings)

    def test_parser_reuse_resets_permissive_flag_between_calls(self) -> None:
        parser = SmiParser()
        # First call permissive=True succeeds
        mod = parser.parse(SUITE44_INTEGER_MIB, permissive=True)
        assert mod.name == "WIFI-SEC-MIB"
        # Next call on the same SmiParser instance with default strict must fail
        with pytest.raises(ParseError) as exc_info:
            parser.parse(SUITE44_INTEGER_MIB)
        assert exc_info.value.hint == HINT_UPPERCASE_NAMED_NUMBER
        assert exc_info.value.token == "WPA2Personal"

    def test_strict_lowercase_trailing_comma_points_to_comma(self) -> None:
        with pytest.raises(ParseError) as exc:
            SmiParser().parse(LOWERCASE_TRAILING_COMMA_MIB)
        assert exc.value.token == ","
        assert "wpa3Personal(3)," in (exc.value.excerpt or "")

    def test_permissive_smiv1_accepts_uppercase_enum_label(self) -> None:
        mib = """LEGACY-V1-MIB DEFINITIONS ::= BEGIN
IMPORTS
    OBJECT-TYPE
        FROM RFC-1212;

legacyStatus OBJECT-TYPE
    SYNTAX INTEGER {
        Active(1),
        Standby(2),
    }
    ACCESS read-only
    STATUS mandatory
    DESCRIPTION "Legacy SMIv1 status."
    ::= { iso 1 }
END
"""
        with pytest.raises(ParseError) as exc_info:
            SmiParser(dialect="smiv1").parse(mib)
        assert exc_info.value.hint == HINT_UPPERCASE_NAMED_NUMBER
        assert exc_info.value.token == "Active"

        module = SmiParser(dialect="smiv1").parse(mib, permissive=True)
        assert module.objects["legacyStatus"].constraints == {
            "kind": "enum",
            "data": [["Active", 1], ["Standby", 2]],
        }
        assert len(module.warnings) == 3

    def test_upper_id_lookahead_handles_hyphenated_names_and_adjacent_comments(self) -> None:
        # Hyphenated identifiers starting with reserved keywords (STATUS-MIB, END-MIB, etc.)
        # must still parse as valid UPPER_ID, while keyword--comment must not be lexed as UPPER_ID.
        valid_mib = """STATUS-MIB DEFINITIONS ::= BEGIN
IMPORTS
    OBJECT-TYPE
        FROM SNMPv2-SMI;

END-MIB ::= INTEGER {
    ok(1)
}

myObj OBJECT-TYPE
    SYNTAX END-MIB
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Hyphenated type and module names with adjacent comment on END."
    ::= { iso 1 }
END--comment
"""
        mod = SmiParser().parse(valid_mib)
        assert mod.name == "STATUS-MIB"
        assert "END-MIB" in mod.types

        unclosed_with_comment = """UNCLOSED-COMMENT-MIB DEFINITIONS ::= BEGIN
IMPORTS OBJECT-TYPE FROM SNMPv2-SMI;
myObj OBJECT-TYPE
    SYNTAX INTEGER {
        up(1),
    MAX-ACCESS--comment
    read-only
    STATUS current
    DESCRIPTION "Unclosed enum before comment-adjacent MAX-ACCESS"
    ::= { iso 1 }
END
"""
        with pytest.raises(ParseError) as exc_info:
            SmiParser().parse(unclosed_with_comment)
        assert exc_info.value.token == "MAX-ACCESS"
        assert exc_info.value.hint is None


# ---------------------------------------------------------------------------
# Compiler & JSON IR end-to-end
# ---------------------------------------------------------------------------


class TestCompilerPermissiveMode:
    @pytest.mark.asyncio
    async def test_compile_strict_fails_and_permissive_emits_exact_json_ir(
        self, tmp_path: Path
    ) -> None:
        mib_dir = tmp_path / "mibs"
        mib_dir.mkdir()
        (mib_dir / "WIFI-SEC-MIB.mib").write_text(SUITE44_INTEGER_MIB, encoding="utf-8")
        (mib_dir / "ENV-SENSOR-MIB.mib").write_text(BITS_PERMISSIVE_MIB, encoding="utf-8")

        # Strict default fails
        strict_out = tmp_path / "strict_out"
        strict_cfg = CompilerConfig(output_dir=strict_out, cache_dir=None)
        strict_results = (
            await MibCompiler(strict_cfg)
            .add_reader(FileReader(mib_dir))
            .compile("WIFI-SEC-MIB", "ENV-SENSOR-MIB")
        )
        assert len(strict_results) == 2
        for res in strict_results:
            assert res.status == "failed"
            assert res.error is not None
            assert HINT_UPPERCASE_NAMED_NUMBER in res.error

        # Permissive opt-in succeeds and emits exact labels in JSON IR
        perm_out = tmp_path / "perm_out"
        perm_cfg = CompilerConfig(output_dir=perm_out, cache_dir=None, permissive=True)
        perm_results = (
            await MibCompiler(perm_cfg)
            .add_reader(FileReader(mib_dir))
            .compile("WIFI-SEC-MIB", "ENV-SENSOR-MIB")
        )
        by_name = {r.name: r for r in perm_results}
        assert by_name["WIFI-SEC-MIB"].status == "compiled"
        assert by_name["ENV-SENSOR-MIB"].status == "compiled"
        assert len(by_name["WIFI-SEC-MIB"].warnings) == 3
        assert len(by_name["ENV-SENSOR-MIB"].warnings) == 3

        wifi_json = json.loads((perm_out / "WIFI-SEC-MIB.json").read_text(encoding="utf-8"))
        wifi_obj = wifi_json["objects"]["wifiAuthMode"]
        assert wifi_obj["enums"] == {"WPA2Personal": 1, "WPA3Personal": 3}
        assert wifi_obj["constraints"] == {
            "kind": "enum",
            "data": [["WPA2Personal", 1], ["WPA3Personal", 3]],
        }

        env_json = json.loads((perm_out / "ENV-SENSOR-MIB.json").read_text(encoding="utf-8"))
        env_obj = env_json["objects"]["tempAlarmFlags"]
        assert env_obj["enums"] == {"HighTemp": 0, "LowTemp": 1}
        assert env_obj["constraints"] == {
            "kind": "bits",
            "data": [["HighTemp", 0], ["LowTemp", 1]],
        }


# ---------------------------------------------------------------------------
# Cache key isolation
# ---------------------------------------------------------------------------


class TestPermissiveCacheIsolation:
    def test_source_fingerprint_public_signature_unchanged(self) -> None:
        fp = source_fingerprint(SUITE44_INTEGER_MIB)
        assert isinstance(fp, str)
        assert len(fp) == 64

    @pytest.mark.asyncio
    async def test_permissive_cache_does_not_leak_into_strict_compile(self, tmp_path: Path) -> None:
        mib_dir = tmp_path / "mibs"
        mib_dir.mkdir()
        (mib_dir / "WIFI-SEC-MIB.mib").write_text(SUITE44_INTEGER_MIB, encoding="utf-8")
        cache_dir = tmp_path / "cache"

        # 1. Compile in permissive mode -> populates cache
        cfg_perm_1 = CompilerConfig(
            output_dir=tmp_path / "out1", cache_dir=cache_dir, permissive=True
        )
        res1 = await MibCompiler(cfg_perm_1).add_reader(FileReader(mib_dir)).compile("WIFI-SEC-MIB")
        assert res1[0].status == "compiled"
        assert len(res1[0].warnings) == 3

        # 2. Warm-cache hit when compiling again in permissive mode -> warnings preserved
        cfg_perm_2 = CompilerConfig(
            output_dir=tmp_path / "out2", cache_dir=cache_dir, permissive=True
        )
        res2 = await MibCompiler(cfg_perm_2).add_reader(FileReader(mib_dir)).compile("WIFI-SEC-MIB")
        assert res2[0].status == "cached"
        assert res2[0].warnings == res1[0].warnings

        # 3. Compile same MIB in strict mode against SAME cache_dir -> must NOT hit cache; must fail
        cfg_strict = CompilerConfig(
            output_dir=tmp_path / "out3", cache_dir=cache_dir, permissive=False
        )
        res3 = await MibCompiler(cfg_strict).add_reader(FileReader(mib_dir)).compile("WIFI-SEC-MIB")
        assert res3[0].status == "failed"
        assert res3[0].error is not None
        assert HINT_UPPERCASE_NAMED_NUMBER in res3[0].error

    @pytest.mark.asyncio
    async def test_offline_fallback_does_not_leak_permissive_cache_into_strict_compile(
        self, tmp_path: Path
    ) -> None:
        mib_dir = tmp_path / "mibs"
        mib_dir.mkdir()
        mib_file = mib_dir / "WIFI-SEC-MIB.mib"
        mib_file.write_text(SUITE44_INTEGER_MIB, encoding="utf-8")
        cache_dir = tmp_path / "cache"

        # 1. Populate cache in permissive mode
        cfg_perm = CompilerConfig(
            output_dir=tmp_path / "out1", cache_dir=cache_dir, permissive=True
        )
        res1 = await MibCompiler(cfg_perm).add_reader(FileReader(mib_dir)).compile("WIFI-SEC-MIB")
        assert res1[0].status == "compiled"

        # 2. Remove source file so FileReader raises MibNotFoundError (offline fallback path)
        mib_file.unlink()

        # 3. Strict offline compile must NOT serve the permissive entry (nor delete it)
        cfg_strict = CompilerConfig(
            output_dir=tmp_path / "out2", cache_dir=cache_dir, permissive=False
        )
        res2 = await MibCompiler(cfg_strict).add_reader(FileReader(mib_dir)).compile("WIFI-SEC-MIB")
        assert res2[0].status == "missing"

        # 4. Permissive offline compile still hits the intact fallback cache
        cfg_perm_offline = CompilerConfig(
            output_dir=tmp_path / "out3", cache_dir=cache_dir, permissive=True
        )
        res3 = (
            await MibCompiler(cfg_perm_offline)
            .add_reader(FileReader(mib_dir))
            .compile("WIFI-SEC-MIB")
        )
        assert res3[0].status == "cached"
        assert any("source unavailable" in w for w in res3[0].warnings)


# ---------------------------------------------------------------------------
# Lint & CLI integration
# ---------------------------------------------------------------------------


class TestCliAndLintPermissiveMode:
    def test_cli_compile_strict_fails_and_permissive_succeeds_with_warnings(
        self, tmp_path: Path
    ) -> None:
        mib_dir = tmp_path / "mibs"
        mib_dir.mkdir()
        (mib_dir / "WIFI-SEC-MIB.mib").write_text(SUITE44_INTEGER_MIB, encoding="utf-8")

        # Strict fails with #47 hint
        strict_res = runner.invoke(
            app,
            [
                "compile",
                "WIFI-SEC-MIB",
                "--mib-dir",
                str(mib_dir),
                "--output-dir",
                str(tmp_path / "strict_out"),
                "--cache-dir",
                "",
            ],
        )
        assert strict_res.exit_code == 1
        assert HINT_UPPERCASE_NAMED_NUMBER in " ".join(strict_res.output.split())

        # Permissive succeeds and displays warnings
        perm_out = tmp_path / "perm_out"
        perm_res = runner.invoke(
            app,
            [
                "compile",
                "WIFI-SEC-MIB",
                "--mib-dir",
                str(mib_dir),
                "--output-dir",
                str(perm_out),
                "--cache-dir",
                "",
                "--permissive",
            ],
        )
        assert perm_res.exit_code == 0
        assert "WPA2Personal" in perm_res.output
        assert "warning(s)" in perm_res.output
        payload = json.loads((perm_out / "WIFI-SEC-MIB.json").read_text(encoding="utf-8"))
        assert payload["objects"]["wifiAuthMode"]["enums"] == {
            "WPA2Personal": 1,
            "WPA3Personal": 3,
        }

    def test_cli_lint_strict_fails_and_permissive_lints_module(self, tmp_path: Path) -> None:
        mib_dir = tmp_path / "mibs"
        mib_dir.mkdir()
        (mib_dir / "WIFI-SEC-MIB.mib").write_text(SUITE44_INTEGER_MIB, encoding="utf-8")

        # Strict lint fails parse
        strict_res = runner.invoke(
            app,
            [
                "lint",
                "WIFI-SEC-MIB",
                "--mib-dir",
                str(mib_dir),
                "--cache-dir",
                "",
            ],
        )
        assert strict_res.exit_code == 1
        assert "Unresolved modules:" in strict_res.output
        assert HINT_UPPERCASE_NAMED_NUMBER in strict_res.output

        # Permissive lint parses cleanly and inspects the module
        perm_res = runner.invoke(
            app,
            [
                "lint",
                "WIFI-SEC-MIB",
                "--mib-dir",
                str(mib_dir),
                "--cache-dir",
                "",
                "--permissive",
            ],
        )
        assert perm_res.exit_code == 0
        assert "1 module checked, 0 errors, 0 warnings" in perm_res.output

    @pytest.mark.asyncio
    async def test_run_lint_fix_permissive_reparses_in_permissive_mode(
        self, tmp_path: Path
    ) -> None:
        mib_dir = tmp_path / "mibs"
        mib_dir.mkdir()
        # Includes an unused import (Counter32) alongside uppercase enum labels
        mib_with_unused = SUITE44_INTEGER_MIB.replace(
            "MODULE-IDENTITY, OBJECT-TYPE, enterprises",
            "MODULE-IDENTITY, OBJECT-TYPE, Counter32, enterprises",
        )
        mib_file = mib_dir / "WIFI-SEC-MIB.mib"
        mib_file.write_text(mib_with_unused, encoding="utf-8")

        cfg = CompilerConfig(cache_dir=None)
        report = await run_lint(
            ["WIFI-SEC-MIB"],
            cfg,
            mib_dirs=[mib_dir],
            fix=True,
            permissive=True,
        )
        assert report.resolve_errors == {}
        assert report.summary.modules_checked == 1
        assert len(report.fixed) == 1
        assert report.fixed[0].status.value == "fixed"
        assert "Counter32" not in mib_file.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# PR 5: Uppercase descriptors, SEQUENCE trailing comma, and dotfile skipping
# ---------------------------------------------------------------------------

UPPERCASE_OBJECT_TYPE_MIB = """AP-RADIO-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY, OBJECT-TYPE, Integer32, enterprises
        FROM SNMPv2-SMI;

apRadioMib MODULE-IDENTITY
    LAST-UPDATED "202601010000Z"
    ORGANIZATION "Test Org"
    CONTACT-INFO "test@example.com"
    DESCRIPTION "Vendor MIB with uppercase OBJECT-TYPE descriptor."
    ::= { enterprises 99997 }

ApRadioInfoEntry OBJECT-TYPE
    SYNTAX Integer32
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Radio info entry with uppercase descriptor."
    ::= { apRadioMib 1 }
END
"""

UPPERCASE_OID_CHAIN_MIB = """HUAWEI-PRODUCT-MIB DEFINITIONS ::= BEGIN
IMPORTS
    OBJECT-TYPE, Integer32, enterprises
        FROM SNMPv2-SMI;

huaweiRoot OBJECT IDENTIFIER ::= { enterprises 2011 }
S6730-H28Y4C OBJECT IDENTIFIER ::= { huaweiRoot 2 }

switchTemp OBJECT-TYPE
    SYNTAX Integer32
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Switch temperature under uppercase OID parent."
    ::= { S6730-H28Y4C 1 }
END
"""

UPPERCASE_IDENTITIES_AND_NAMED_ARC_MIB = """UPPER-ID-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY, OBJECT-IDENTITY, enterprises
        FROM SNMPv2-SMI;

UpperModIdentity MODULE-IDENTITY
    LAST-UPDATED "202601010000Z"
    ORGANIZATION "Test Org"
    CONTACT-INFO "test@example.com"
    DESCRIPTION "Uppercase MODULE-IDENTITY descriptor."
    ::= { iso(1) OrgArc(3) 6 1 4 1 99996 }

UpperObjIdentity OBJECT-IDENTITY
    STATUS current
    DESCRIPTION "Uppercase OBJECT-IDENTITY descriptor."
    ::= { UpperModIdentity 1 }
END
"""

SEQUENCE_TRAILING_COMMA_MIB = """SEQ-COMMA-MIB DEFINITIONS ::= BEGIN
IMPORTS
    OBJECT-TYPE, Integer32
        FROM SNMPv2-SMI;

SampleEntry ::= SEQUENCE {
    sampleIndex Integer32,
    sampleValue Integer32,
}

sampleIndex OBJECT-TYPE
    SYNTAX Integer32
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Index."
    ::= { iso 1 }
END
"""

SMIV1_SEQUENCE_TRAILING_COMMA_MIB = """SEQ-V1-MIB DEFINITIONS ::= BEGIN
IMPORTS
    OBJECT-TYPE
        FROM RFC-1212;

V1Entry ::= SEQUENCE {
    v1Index INTEGER,
}

v1Index OBJECT-TYPE
    SYNTAX INTEGER
    ACCESS read-only
    STATUS mandatory
    DESCRIPTION "Index."
    ::= { iso 1 }
END
"""


class TestExpandedPermissiveConstructs:
    def test_uppercase_object_type_strict_vs_permissive(self) -> None:
        with pytest.raises(ParseError) as exc_info:
            SmiParser().parse(UPPERCASE_OBJECT_TYPE_MIB)

        err = exc_info.value
        assert err.line == 13
        assert err.column == 1
        assert err.token == "ApRadioInfoEntry"
        assert err.hint == HINT_UPPERCASE_DESCRIPTOR
        assert err.expected == ("lowercase identifier",)
        assert err.excerpt is not None
        assert "ApRadioInfoEntry OBJECT-TYPE" in err.excerpt
        assert "^" in err.excerpt

        mod = SmiParser().parse(UPPERCASE_OBJECT_TYPE_MIB, permissive=True)
        assert "ApRadioInfoEntry" in mod.objects
        assert mod.objects["ApRadioInfoEntry"].name == "ApRadioInfoEntry"
        assert any("ApRadioInfoEntry" in w and "line 13" in w for w in mod.warnings)

    def test_uppercase_object_identifier_and_child_oid_resolution(self) -> None:
        from trishul_smi.resolver.oid_resolver import resolve_oids

        with pytest.raises(ParseError) as exc_info:
            SmiParser().parse(UPPERCASE_OID_CHAIN_MIB)

        err = exc_info.value
        assert err.line == 7
        assert err.column == 1
        assert err.token == "S6730-H28Y4C"
        assert err.hint == HINT_UPPERCASE_DESCRIPTOR

        mod = SmiParser().parse(UPPERCASE_OID_CHAIN_MIB, permissive=True)
        assert "S6730-H28Y4C" in mod.objects
        assert mod.objects["switchTemp"].oid_parent == "S6730-H28Y4C"
        assert any("S6730-H28Y4C" in w and "line 7" in w for w in mod.warnings)
        assert any("S6730-H28Y4C" in w and "line 14" in w for w in mod.warnings)

        resolve_oids([mod])
        assert mod.objects["S6730-H28Y4C"].oid == "1.3.6.1.4.1.2011.2"
        assert mod.objects["switchTemp"].oid == "1.3.6.1.4.1.2011.2.1"

    def test_uppercase_module_identity_object_identity_and_named_arc(self) -> None:
        with pytest.raises(ParseError) as exc_info:
            SmiParser().parse(UPPERCASE_IDENTITIES_AND_NAMED_ARC_MIB)
        assert exc_info.value.hint == HINT_UPPERCASE_DESCRIPTOR
        assert exc_info.value.token == "OrgArc"

        mod = SmiParser().parse(UPPERCASE_IDENTITIES_AND_NAMED_ARC_MIB, permissive=True)
        assert "UpperModIdentity" in mod.objects
        assert "UpperObjIdentity" in mod.objects
        assert any("OrgArc" in w for w in mod.warnings)
        assert any("UpperModIdentity" in w for w in mod.warnings)
        assert any("UpperObjIdentity" in w for w in mod.warnings)

    def test_sequence_trailing_comma_smiv2_and_smiv1(self) -> None:
        with pytest.raises(ParseError) as exc_info:
            SmiParser().parse(SEQUENCE_TRAILING_COMMA_MIB)

        err = exc_info.value
        assert err.line == 8
        assert err.column == 26
        assert err.token == ","
        assert err.expected == ("'}'",)
        assert err.hint == HINT_SEQUENCE_TRAILING_COMMA
        assert err.excerpt is not None
        assert "sampleValue Integer32," in err.excerpt

        mod_v2 = SmiParser().parse(SEQUENCE_TRAILING_COMMA_MIB, permissive=True)
        assert "SampleEntry" in mod_v2.types
        assert any("SEQUENCE" in w and "line 8" in w for w in mod_v2.warnings)

        with pytest.raises(ParseError) as exc_v1:
            SmiParser(dialect="smiv1").parse(SMIV1_SEQUENCE_TRAILING_COMMA_MIB)
        assert exc_v1.value.hint == HINT_SEQUENCE_TRAILING_COMMA
        assert exc_v1.value.token == ","

        mod_v1 = SmiParser(dialect="smiv1").parse(
            SMIV1_SEQUENCE_TRAILING_COMMA_MIB, permissive=True
        )
        assert "V1Entry" in mod_v1.types
        assert any("SEQUENCE" in w for w in mod_v1.warnings)

    @pytest.mark.asyncio
    async def test_cache_isolation_for_uppercase_descriptor_and_sequence_comma(
        self, tmp_path: Path
    ) -> None:
        mib_dir = tmp_path / "mibs"
        mib_dir.mkdir()
        (mib_dir / "HUAWEI-PRODUCT-MIB.mib").write_text(UPPERCASE_OID_CHAIN_MIB, encoding="utf-8")
        (mib_dir / "SEQ-COMMA-MIB.mib").write_text(SEQUENCE_TRAILING_COMMA_MIB, encoding="utf-8")
        cache_dir = tmp_path / "cache"

        perm_cfg = CompilerConfig(
            output_dir=tmp_path / "perm_out", cache_dir=cache_dir, permissive=True
        )
        perm_res = (
            await MibCompiler(perm_cfg)
            .add_reader(FileReader(mib_dir))
            .compile("HUAWEI-PRODUCT-MIB", "SEQ-COMMA-MIB")
        )
        assert all(r.status == "compiled" for r in perm_res)

        strict_cfg = CompilerConfig(
            output_dir=tmp_path / "strict_out", cache_dir=cache_dir, permissive=False
        )
        strict_res = (
            await MibCompiler(strict_cfg)
            .add_reader(FileReader(mib_dir))
            .compile("HUAWEI-PRODUCT-MIB", "SEQ-COMMA-MIB")
        )
        by_name = {r.name: r for r in strict_res}
        assert by_name["HUAWEI-PRODUCT-MIB"].status == "failed"
        assert HINT_UPPERCASE_DESCRIPTOR in (by_name["HUAWEI-PRODUCT-MIB"].error or "")
        assert by_name["SEQ-COMMA-MIB"].status == "failed"
        assert HINT_SEQUENCE_TRAILING_COMMA in (by_name["SEQ-COMMA-MIB"].error or "")


class TestDotfileSkippingInDiscovery:
    def test_compile_and_lint_skip_hidden_dotfiles_in_mib_dir(self, tmp_path: Path) -> None:
        mib_dir = tmp_path / "mibs"
        mib_dir.mkdir()
        (mib_dir / ".gitkeep").write_text("", encoding="utf-8")
        (mib_dir / ".DS_Store").write_text("binary-junk", encoding="utf-8")
        (mib_dir / "VALID-DOT-MIB.mib").write_text(
            """VALID-DOT-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY, OBJECT-TYPE, Integer32, enterprises
        FROM SNMPv2-SMI;

validDotMib MODULE-IDENTITY
    LAST-UPDATED "202601010000Z"
    ORGANIZATION "Test Org"
    CONTACT-INFO "test@example.com"
    DESCRIPTION "Valid MIB for dotfile discovery test."
    ::= { enterprises 99995 }

validScalar OBJECT-TYPE
    SYNTAX Integer32
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Valid scalar."
    ::= { validDotMib 1 }
END
""",
            encoding="utf-8",
        )

        out_dir = tmp_path / "out"
        compile_res = runner.invoke(
            app,
            [
                "compile",
                "--mib-dir",
                str(mib_dir),
                "--output-dir",
                str(out_dir),
                "--cache-dir",
                "",
            ],
        )
        assert compile_res.exit_code == 0, compile_res.output
        assert (out_dir / "VALID-DOT-MIB.json").is_file()

        lint_res = runner.invoke(
            app,
            [
                "lint",
                "--mib-dir",
                str(mib_dir),
                "--cache-dir",
                "",
            ],
        )
        assert lint_res.exit_code == 0, lint_res.output
        assert "1 module checked, 0 errors, 0 warnings" in lint_res.output


@pytest.mark.asyncio
async def test_json_provenance_is_stable_across_permissive_cache_hits(tmp_path: Path) -> None:
    mibs = tmp_path / "mibs"
    mibs.mkdir()
    (mibs / "WIFI-SEC-MIB").write_text(SUITE44_INTEGER_MIB, encoding="utf-8")
    cache = tmp_path / "cache"

    async def compile_to(out: Path) -> tuple[str, bytes, bytes]:
        compiler = MibCompiler(
            CompilerConfig(
                output_dir=out,
                cache_dir=cache,
                permissive=True,
                formats=["json"],
                emit_manifest=True,
                reproducible=True,
            ),
        ).add_reader(FileReader(mibs))
        results = await compiler.compile("WIFI-SEC-MIB")
        return (
            results[0].status,
            (out / "WIFI-SEC-MIB.json").read_bytes(),
            (out / "manifest.json").read_bytes(),
        )

    cold, module_bytes, manifest_bytes = await compile_to(tmp_path / "cold")
    warm, warm_module, warm_manifest = await compile_to(tmp_path / "warm")
    assert (cold, warm) == ("compiled", "cached")
    assert (module_bytes, manifest_bytes) == (warm_module, warm_manifest)

    module = json.loads(module_bytes)
    assert module["compile_mode"] == "permissive"
    assert module["warnings"]
    manifest = json.loads(manifest_bytes)
    assert manifest["modules"] == [
        {
            "module": "WIFI-SEC-MIB",
            "file": "WIFI-SEC-MIB.json",
            "compile_mode": "permissive",
            "warning_count": len(module["warnings"]),
        },
    ]
