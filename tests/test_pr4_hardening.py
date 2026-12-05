"""Regression tests for PR 4: CLI/API polish, JSON IR/bundle/plugin hardening, and packaging."""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from importlib.metadata import EntryPoint
from pathlib import Path

import pytest
import typer
from click.testing import CliRunner

from tests.helpers import MockReader
from trishul_smi.cli.main import app
from trishul_smi.compiler import MibCompiler
from trishul_smi.config import CompilerConfig
from trishul_smi.errors import (
    CodeGenError,
    MibSizeLimitError,
    NetworkError,
    TrishulError,
    WriterError,
)
from trishul_smi.models.mib_module import MibModule
from trishul_smi.models.mib_object import MibObject
from trishul_smi.models.mib_type import MibType
from trishul_smi.output import (
    JSON_IR_SCHEMA_VERSION,
    FormatterProtocol,
    JsonArtifactMetadata,
    JsonFormatter,
    make_json_artifact_metadata,
)
from trishul_smi.output.json_bundle import JsonModuleArtifact, build_oid_index_bytes
from trishul_smi.output.json_contract import derive_nodetypes
from trishul_smi.output.json_fmt import _smi_date_to_iso
from trishul_smi.output.registry import (
    ENTRY_POINT_GROUP,
    available_formats,
    discover_plugins,
    resolve_formatter,
)

_cmd = typer.main.get_command(app)
runner = CliRunner()

_CLEAN_MIB = """\
PR4-CLEAN-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY, OBJECT-TYPE, Integer32 FROM SNMPv2-SMI ;

pr4CleanMIB MODULE-IDENTITY
    LAST-UPDATED "202601010000Z"
    ORGANIZATION "Test Org"
    CONTACT-INFO "test@example.com"
    DESCRIPTION  "Clean test MIB."
    ::= { 1 3 6 1 4 1 99991 }

pr4Scalar OBJECT-TYPE
    SYNTAX      Integer32
    MAX-ACCESS  read-only
    STATUS      current
    DESCRIPTION "A scalar."
    ::= { pr4CleanMIB 1 }
END
"""

_SAMPLE_PYSNMP_PY = """\
from pysnmp.smi.builder import MibBuilder
mibBuilder = MibBuilder()
(MibScalar, Integer32) = mibBuilder.importSymbols("SNMPv2-SMI", "MibScalar", "Integer32")
demoScalar = MibScalar((1, 3, 6, 1, 4, 1, 99992, 1), Integer32()).setMaxAccess("readonly")
if mibBuilder.loadTexts:
    demoScalar.setDescription("A demo scalar description.")
mibBuilder.exportSymbols("DEMO-CONV-MIB", demoScalar=demoScalar)
"""


class TestCliPolish:
    def test_lint_json_bypasses_rich_under_force_color(self, tmp_path: Path):
        """lint --format json emits pure UTF-8 JSON with no ANSI escapes under FORCE_COLOR=1."""
        mib_dir = tmp_path / "mibs"
        mib_dir.mkdir()
        (mib_dir / "PR4-CLEAN-MIB.mib").write_text(_CLEAN_MIB, encoding="utf-8")

        env = os.environ.copy()
        env["FORCE_COLOR"] = "1"
        env["CLICOLOR_FORCE"] = "1"
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "trishul_smi",
                "lint",
                "PR4-CLEAN-MIB",
                "-d",
                str(mib_dir),
                "--format",
                "json",
                "--cache-dir",
                "",
            ],
            capture_output=True,
            text=True,
            env=env,
        )
        assert proc.returncode == 0, proc.stderr
        assert "\x1b[" not in proc.stdout
        parsed = json.loads(proc.stdout)
        assert parsed["summary"]["modules_checked"] == 1
        assert parsed["findings"] == []

    def test_compile_all_invalid_mib_dirs_without_online_exits_2(self, tmp_path: Path):
        missing = tmp_path / "no-such-dir"
        result = runner.invoke(_cmd, ["compile", "IF-MIB", "-d", str(missing)])
        assert result.exit_code == 2
        assert "valid directory" in result.output

    def test_lint_all_invalid_mib_dirs_without_online_exits_2(self, tmp_path: Path):
        missing = tmp_path / "no-such-dir"
        result = runner.invoke(_cmd, ["lint", "IF-MIB", "-d", str(missing)])
        assert result.exit_code == 2
        assert "valid directory" in result.output

    def test_version_option_long_and_short(self):
        from trishul_smi.version import VERSION

        for flag in ("--version", "-V"):
            result = runner.invoke(_cmd, [flag])
            assert result.exit_code == 0
            assert f"trishul-smi {VERSION}" in result.output

    def test_convert_reproducible_and_no_texts(self, tmp_path: Path):
        py_file = tmp_path / "DEMO_CONV_MIB.py"
        py_file.write_text(_SAMPLE_PYSNMP_PY, encoding="utf-8")
        out1 = tmp_path / "out1"
        out2 = tmp_path / "out2"

        r1 = runner.invoke(
            _cmd, ["convert", str(py_file), "-o", str(out1), "--no-texts", "--reproducible"]
        )
        r2 = runner.invoke(
            _cmd, ["convert", str(py_file), "-o", str(out2), "--no-texts", "--reproducible"]
        )
        assert r1.exit_code == 0, r1.output
        assert r2.exit_code == 0, r2.output

        b1 = (out1 / "DEMO-CONV-MIB.json").read_bytes()
        b2 = (out2 / "DEMO-CONV-MIB.json").read_bytes()
        assert b1 == b2
        data = json.loads(b1)
        assert data["generated_at"] == "1970-01-01T00:00:00Z"
        assert "description" not in data["objects"]["demoScalar"]


class TestStructuredWriterError:
    def test_writer_error_attributes(self, tmp_path: Path):
        target = tmp_path / "TEST.json"
        err = WriterError("disk full", module="TEST-MIB", path=target)
        assert str(err) == "disk full"
        assert err.module == "TEST-MIB"
        assert err.path == target

        plain = WriterError("dir failed")
        assert plain.module is None
        assert plain.path is None

    @pytest.mark.asyncio
    async def test_compiler_sets_module_and_path_on_writer_error(self, tmp_path: Path):
        out_dir = tmp_path / "out"
        out_dir.mkdir()
        # Place a directory where the JSON file should go to trigger OSError on write.
        blocking_path = out_dir / "PR4-CLEAN-MIB.json"
        blocking_path.mkdir()

        config = CompilerConfig(output_dir=out_dir, formats=["json"], cache_dir=None)
        compiler = MibCompiler(config).add_reader(MockReader({"PR4-CLEAN-MIB": _CLEAN_MIB}))
        with pytest.raises(WriterError) as exc_info:
            await compiler.compile("PR4-CLEAN-MIB")
        assert exc_info.value.module == "PR4-CLEAN-MIB"
        assert exc_info.value.path == blocking_path


class TestJsonIrAndContractPolish:
    def test_derive_nodetypes_detects_unresolved_table_and_row(self):
        module = MibModule(
            name="UNRES-MIB",
            language="SMIv2",
            types={
                "DemoEntry": MibType(name="DemoEntry", base_type="SEQUENCE"),
            },
            objects={
                "demoTable": MibObject(
                    name="demoTable",
                    oid="unresolvedParent.1",
                    oid_path=[1],
                    oid_parent="unresolvedParent",
                    object_type="OBJECT-TYPE",
                    syntax="SEQUENCE OF DemoEntry",
                ),
                "demoEntry": MibObject(
                    name="demoEntry",
                    oid="demoTable.1",
                    oid_path=[1],
                    oid_parent="demoTable",
                    object_type="OBJECT-TYPE",
                    syntax="DemoEntry",
                ),
                "demoScalar": MibObject(
                    name="demoScalar",
                    oid="unresolvedParent.2",
                    oid_path=[2],
                    oid_parent="unresolvedParent",
                    object_type="OBJECT-TYPE",
                    syntax="Integer32",
                ),
            },
        )
        nodetypes = derive_nodetypes(module)
        assert nodetypes["demoTable"] == "table"
        assert nodetypes["demoEntry"] == "row"
        assert nodetypes["demoScalar"] == "scalar"

    def test_type_dict_enums_class_and_revision_description_norm(self):
        module = MibModule(
            name="TYPE-MIB",
            language="SMIv2",
            types={
                "AdminState": MibType(
                    name="AdminState",
                    base_type="INTEGER",
                    constraints={"kind": "enum", "data": [["up", 1], ["down", 2]]},
                    is_textual_convention=True,
                    status="current",
                    description="  Line one\n   line two  ",
                ),
                "PlainAlias": MibType(
                    name="PlainAlias",
                    base_type="OCTET STRING",
                    is_textual_convention=False,
                ),
            },
            revisions=[
                {"date": "202601010000Z", "description": "  Initial\n    revision.  "},
            ],
        )
        data = json.loads(JsonFormatter().format(module))
        assert data["types"]["AdminState"]["class"] == "textualconvention"
        assert data["types"]["AdminState"]["enums"] == {"up": 1, "down": 2}
        assert data["types"]["AdminState"]["description"] == "Line one line two"
        assert data["types"]["PlainAlias"]["class"] == "typeassignment"
        assert "enums" not in data["types"]["PlainAlias"]
        assert data["module_metadata"]["revisions"] == [
            {"date": "2026-01-01", "description": "Initial revision."}
        ]

    def test_smi_date_regex_rejects_three_digit_year(self):
        assert _smi_date_to_iso("202601010000Z") == "2026-01-01"
        assert _smi_date_to_iso("9912160000Z") == "1999-12-16"
        assert _smi_date_to_iso("12301010000Z") == "12301010000Z"

    def test_oid_index_logs_warning_on_duplicate_oids(self, caplog: pytest.LogCaptureFixture):
        m1 = MibModule(
            name="MOD-A",
            language="SMIv2",
            objects={
                "objA": MibObject(
                    name="objA",
                    oid="1.3.6.1.4.1.1",
                    oid_path=[1, 3, 6, 1, 4, 1, 1],
                    object_type="OBJECT-TYPE",
                    syntax="Integer32",
                )
            },
        )
        m2 = MibModule(
            name="MOD-B",
            language="SMIv2",
            objects={
                "objB": MibObject(
                    name="objB",
                    oid="1.3.6.1.4.1.1",
                    oid_path=[1, 3, 6, 1, 4, 1, 1],
                    object_type="OBJECT-TYPE",
                    syntax="Integer32",
                )
            },
        )
        m3 = MibModule(
            name="MOD-C",
            language="SMIv2",
            objects={
                "objC": MibObject(
                    name="objC",
                    oid="1.3.6.1.4.1.1",
                    oid_path=[1, 3, 6, 1, 4, 1, 1],
                    object_type="OBJECT-TYPE",
                    syntax="Integer32",
                )
            },
        )
        meta = make_json_artifact_metadata(reproducible=True)
        artifacts = [
            JsonModuleArtifact(module="MOD-A", file="MOD-A.json", module_data=m1),
            JsonModuleArtifact(module="MOD-B", file="MOD-B.json", module_data=m2),
            JsonModuleArtifact(module="MOD-C", file="MOD-C.json", module_data=m3),
        ]
        with caplog.at_level(logging.WARNING, logger="trishul_smi.output.json_bundle"):
            raw = build_oid_index_bytes(meta, artifacts)
        data = json.loads(raw)
        assert data["oids"] == {}
        assert any(
            "1.3.6.1.4.1.1" in r.getMessage()
            and "MOD-A" in r.getMessage()
            and "MOD-B" in r.getMessage()
            and "MOD-C" in r.getMessage()
            for r in caplog.records
        )


class _BadTraversalFormatter:
    FILE_SUFFIX = "../evil"

    def format(self, module: MibModule) -> str:
        return ""


class _BadSlashFormatter:
    FILE_SUFFIX = ".json/x"

    def format(self, module: MibModule) -> str:
        return ""


class _BadNoDotFormatter:
    FILE_SUFFIX = "yaml"

    def format(self, module: MibModule) -> str:
        return ""


class _BadDoubleDotFormatter:
    FILE_SUFFIX = ".a..b"

    def format(self, module: MibModule) -> str:
        return ""


class _ValidAlphaFormatter:
    FILE_SUFFIX = ".alpha"

    def format(self, module: MibModule) -> str:
        return module.name


class _ValidBetaFormatter:
    FILE_SUFFIX = ".beta"

    def format(self, module: MibModule) -> str:
        return module.name


class TestPluginHardeningAndExports:
    @pytest.mark.parametrize(
        "attr",
        [
            "_BadTraversalFormatter",
            "_BadSlashFormatter",
            "_BadNoDotFormatter",
            "_BadDoubleDotFormatter",
        ],
    )
    def test_invalid_file_suffix_rejected(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, attr: str
    ):
        import importlib.metadata

        ep = EntryPoint(
            name="evil", value=f"tests.test_pr4_hardening:{attr}", group=ENTRY_POINT_GROUP
        )

        def _fake(group=None, name=None):
            return (ep,) if (name is None or name == ep.name) else ()

        monkeypatch.setattr(importlib.metadata, "entry_points", _fake)
        with caplog.at_level(logging.WARNING, logger="trishul_smi.output.registry"):
            assert available_formats() == ["json"]
        assert any("not a formatter class" in r.getMessage() for r in caplog.records)

    def test_builtin_shadow_and_duplicate_plugin_warnings_and_deterministic_order(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ):
        import importlib.metadata

        eps = [
            EntryPoint(
                name="json",
                value="tests.test_pr4_hardening:_ValidAlphaFormatter",
                group=ENTRY_POINT_GROUP,
            ),
            EntryPoint(
                name="dup",
                value="tests.test_pr4_hardening:_ValidBetaFormatter",
                group=ENTRY_POINT_GROUP,
            ),
            EntryPoint(
                name="dup",
                value="tests.test_pr4_hardening:_ValidAlphaFormatter",
                group=ENTRY_POINT_GROUP,
            ),
        ]

        def _fake(group=None, name=None):
            return tuple(ep for ep in eps if name is None or ep.name == name)

        monkeypatch.setattr(importlib.metadata, "entry_points", _fake)
        with caplog.at_level(logging.WARNING, logger="trishul_smi.output.registry"):
            plugins = discover_plugins()
        # Deterministic sort by (ep.name, ep.value): Alpha sorts before Beta.
        assert plugins["dup"] is _ValidAlphaFormatter
        assert any("shadow built-in" in r.getMessage() for r in caplog.records)
        assert any("duplicate formatter plugin" in r.getMessage() for r in caplog.records)

        # resolve_formatter also sorts deterministically and warns on duplicates.
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="trishul_smi.output.registry"):
            assert resolve_formatter("dup") is _ValidAlphaFormatter
        assert any("duplicate formatter plugin" in r.getMessage() for r in caplog.records)

    def test_formatter_protocol_runtime_checkable_and_output_exports(self):
        assert isinstance(JsonFormatter(), FormatterProtocol)
        assert isinstance(JSON_IR_SCHEMA_VERSION, str)
        meta = make_json_artifact_metadata(reproducible=True)
        assert isinstance(meta, JsonArtifactMetadata)

    def test_package_root_exports_all_errors_caches_http_reader_and_dir(self):
        import trishul_smi

        for name in ("MibSizeLimitError", "NetworkError", "CodeGenError"):
            assert name in trishul_smi.__all__
            assert issubclass(getattr(trishul_smi, name), TrishulError)
        assert trishul_smi.MibSizeLimitError is MibSizeLimitError
        assert trishul_smi.NetworkError is NetworkError
        assert trishul_smi.CodeGenError is CodeGenError

        # Accessing HttpReader caches it in module globals
        _ = trishul_smi.HttpReader
        assert "HttpReader" in trishul_smi.__dict__
        assert "HttpReader" in dir(trishul_smi)
        assert "MibSizeLimitError" in dir(trishul_smi)


class TestReleaseGateHelpers:
    def test_read_project_version_from_version_py(self):
        from scripts.run_release_gate import REPO_ROOT, _read_project_version
        from trishul_smi.version import VERSION

        assert _read_project_version(REPO_ROOT) == VERSION

    def test_parser_supports_offline_flag(self):
        from scripts.run_release_gate import build_parser

        args = build_parser().parse_args(["--offline"])
        assert args.offline is True
        assert args.smoke_mibs is None
