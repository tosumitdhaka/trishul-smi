"""Tests for the trishul-smi CLI (trishul_smi.cli.main).

Strategy:
- Use click.testing.CliRunner with typer.main.get_command(app) — Click's
  CliRunner requires a Click Command object; a raw Typer app is not one.
  get_command() compiles the Typer app into the underlying Click command once
  at module level so the conversion cost is paid once per test session.
- Patch _compile_async to avoid real I/O.
- Verify exit codes, stdout content, and table structure.
"""

from __future__ import annotations

import asyncio
import importlib.metadata
import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import typer
from click.testing import CliRunner

from trishul_smi.cli.main import _compile_async, _watch_async, app
from trishul_smi.config import CompilerConfig
from trishul_smi.lint import (
    CheckId,
    FixedFinding,
    FixStatus,
    LintFinding,
    LintReport,
    LintSummary,
    Severity,
)
from trishul_smi.models import CompileResult
from trishul_smi.output.json_bundle import MANIFEST_FILENAME, OID_INDEX_FILENAME

# Compile the Typer app to a Click command ONCE. CliRunner.invoke() needs a
# Click Command, not a Typer app — passing app directly raises AttributeError.
_cmd = typer.main.get_command(app)

runner = CliRunner()

MINIMAL_V2 = """
TEST-MIB DEFINITIONS ::= BEGIN

IMPORTS
    MODULE-IDENTITY, Integer32 FROM SNMPv2-SMI ;

testMIB MODULE-IDENTITY
    LAST-UPDATED "200001010000Z"
    ORGANIZATION "Test Org"
    CONTACT-INFO "test@example.com"
    DESCRIPTION  "A minimal test MIB."
    ::= { 1 3 }

END
"""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_result(
    name: str = "IF-MIB",
    status: str = "compiled",
    output_paths: list[Path] | None = None,
    warnings: list[str] | None = None,
    error: str | None = None,
) -> CompileResult:
    return CompileResult(
        name=name,
        status=status,
        output_paths=output_paths or [],
        warnings=warnings or [],
        error=error or "",
    )


def _patch_run(results: list[CompileResult]):
    """Patch the async runner so no real I/O happens."""
    return patch(
        "trishul_smi.cli.main._compile_async",
        new=AsyncMock(return_value=results),
    )


def _invoke(args, **kwargs):
    """Invoke the compiled Click command via the test runner."""
    return runner.invoke(_cmd, args, **kwargs)


# ---------------------------------------------------------------------------
# version command
# ---------------------------------------------------------------------------


class TestVersionCommand:
    def test_prints_package_name(self):
        result = _invoke(["version"])
        assert result.exit_code == 0
        assert "trishul-smi" in result.output

    def test_dev_fallback_when_not_installed(self):
        with patch(
            "trishul_smi.cli.main.importlib.metadata.version",
            side_effect=importlib.metadata.PackageNotFoundError("trishul-smi"),
        ):
            result = _invoke(["version"])
        assert result.exit_code == 0
        from trishul_smi.version import VERSION

        assert VERSION in result.output


# ---------------------------------------------------------------------------
# compile — argument / option parsing
# ---------------------------------------------------------------------------


class TestCompileArgs:
    def test_no_args_shows_help(self):
        result = _invoke([])
        assert result.exit_code in (0, 2)
        assert "compile" in result.output.lower() or "Usage" in result.output

    def test_compile_no_mib_names_shows_usage(self):
        result = _invoke(["compile"])
        assert result.exit_code == 2

    def test_no_source_exits_2(self):
        """compile without --mib-dir and without --online must exit 2."""
        result = _invoke(["compile", "IF-MIB"])
        assert result.exit_code == 2
        assert "No MIB source" in result.output or "No MIB source" in (result.output + "")

    def test_compile_single_mib_with_online_exit_zero(self):
        with _patch_run([_make_result("IF-MIB")]):
            result = _invoke(["compile", "IF-MIB", "--online"])
        assert result.exit_code == 0

    def test_compile_single_mib_with_mib_dir_exit_zero(self, tmp_path: Path):
        with _patch_run([_make_result("IF-MIB")]):
            result = _invoke(["compile", "IF-MIB", "-d", str(tmp_path)])
        assert result.exit_code == 0

    def test_compile_multiple_mibs(self):
        results = [_make_result("IF-MIB"), _make_result("IP-MIB")]
        with _patch_run(results):
            result = _invoke(["compile", "IF-MIB", "IP-MIB", "--online"])
        assert result.exit_code == 0
        assert "IF-MIB" in result.output
        assert "IP-MIB" in result.output

    def test_unknown_format_exits_2(self):
        result = _invoke(["compile", "IF-MIB", "--online", "-f", "xml"])
        assert result.exit_code == 2

    def test_pysnmp_format_removed_exits_2(self):
        """-f pysnmp without a plugin is gone in v0.5.0 — exit 2 with the
        actionable message (raised at MibCompiler construction, mapped to the
        configuration-error path)."""
        result = _invoke(["compile", "IF-MIB", "--online", "-f", "pysnmp"])
        assert result.exit_code == 2
        assert "removed in v0.5.0" in result.output
        assert "--format json" in result.output
        assert "tsmi convert" in result.output
        assert "trishul-smi-pysnmp" in result.output

    def test_negative_retries_exits_2(self):
        result = _invoke(["compile", "IF-MIB", "--online", "--retries", "-1"])
        assert result.exit_code == 2

    def test_online_help_names_real_sources(self):
        """--online help must advertise the actual default sources."""
        result = _invoke(["compile", "--help"])
        assert result.exit_code == 0
        assert "mibs.pysnmp.com" in result.output
        assert "mibbrowser.online" in result.output
        assert "circitor" not in result.output

    def test_zero_timeout_exits_2(self):
        result = _invoke(["compile", "IF-MIB", "--online", "--timeout", "0"])
        assert result.exit_code == 2

    def test_sidecar_flags_flow_into_config(self):
        captured: list[CompilerConfig] = []

        def _capture_config(config, *_, **__):
            captured.append(config)
            return MagicMock()

        with (
            patch("trishul_smi.compiler.MibCompiler", side_effect=_capture_config),
            _patch_run([_make_result("IF-MIB")]),
        ):
            result = _invoke(
                ["compile", "IF-MIB", "--online", "--emit-manifest", "--emit-oid-index"]
            )

        assert result.exit_code == 0
        assert captured
        assert captured[0].emit_manifest is True
        assert captured[0].emit_oid_index is True

    def test_list_formats_builtin_only(self):
        result = _invoke(["compile", "--list-formats"])
        assert result.exit_code == 0
        assert "json (built-in)" in result.output

    def test_list_formats_with_plugin(self, monkeypatch):
        from trishul_smi.output import registry as output_registry

        class _FakePlugin:
            pass

        monkeypatch.setattr(output_registry, "discover_plugins", lambda: {"pysnmp": _FakePlugin})
        result = _invoke(["compile", "--list-formats"])
        assert result.exit_code == 0
        assert "json (built-in)" in result.output
        assert "pysnmp (plugin)" in result.output


# ---------------------------------------------------------------------------
# compile — output formatting
# ---------------------------------------------------------------------------


class TestCompileOutput:
    def test_compiled_module_shown_in_table(self):
        with _patch_run([_make_result("IF-MIB")]):
            result = _invoke(["compile", "IF-MIB", "--online"])
        assert "IF-MIB" in result.output

    def test_failed_module_shown_in_table(self):
        failed = _make_result("MISSING-MIB", status="failed", error="Not found")
        with _patch_run([failed]):
            result = _invoke(["compile", "MISSING-MIB", "--online"])
        assert result.exit_code == 1
        assert "MISSING-MIB" in result.output

    def test_exit_1_when_any_failure(self):
        results = [_make_result("IF-MIB"), _make_result("BAD", status="failed")]
        with _patch_run(results):
            result = _invoke(["compile", "IF-MIB", "BAD", "--online"])
        assert result.exit_code == 1

    def test_exit_1_when_any_missing(self):
        results = [_make_result("IF-MIB"), _make_result("MISSING", status="missing")]
        with _patch_run(results):
            result = _invoke(["compile", "IF-MIB", "MISSING", "--online"])
        assert result.exit_code == 1

    def test_exit_0_when_all_compiled(self):
        results = [_make_result("IF-MIB"), _make_result("IP-MIB")]
        with _patch_run(results):
            result = _invoke(["compile", "IF-MIB", "IP-MIB", "--online"])
        assert result.exit_code == 0

    def test_warnings_appear_in_output(self):
        r = _make_result("IF-MIB", warnings=["[json] formatter error for IF-MIB: boom"])
        with _patch_run([r]):
            result = _invoke(["compile", "IF-MIB", "--online"])
        assert "formatter error" in result.output

    def test_summary_line_compiled_count(self):
        results = [_make_result("IF-MIB"), _make_result("IP-MIB")]
        with _patch_run(results):
            result = _invoke(["compile", "IF-MIB", "IP-MIB", "--online"])
        assert "2 compiled" in result.output

    def test_summary_line_failed_count(self):
        results = [
            _make_result("IF-MIB"),
            _make_result("BAD", status="failed", error="err"),
        ]
        with _patch_run(results):
            result = _invoke(["compile", "IF-MIB", "BAD", "--online"])
        assert "1 failed" in result.output

    def test_verbose_shows_output_paths(self):
        r = _make_result("IF-MIB", output_paths=[Path("IF-MIB.json")])
        with _patch_run([r]):
            result = _invoke(["compile", "IF-MIB", "--online", "-v"])
        assert "IF-MIB.json" in result.output

    def test_real_cli_compile_completes_under_asyncio_run(self, tmp_path: Path):
        mib_dir = tmp_path / "mibs"
        out_dir = tmp_path / "out"
        mib_dir.mkdir()
        (mib_dir / "TEST-MIB").write_text(MINIMAL_V2, encoding="utf-8")

        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "trishul_smi",
                "compile",
                "TEST-MIB",
                "-d",
                str(mib_dir),
                "-o",
                str(out_dir),
                "--cache-dir",
                "",
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )

        assert result.returncode == 0, result.stdout + result.stderr
        assert (out_dir / "TEST-MIB.json").is_file()

    def test_real_cli_compile_emits_requested_sidecars(self, tmp_path: Path):
        mib_dir = tmp_path / "mibs"
        out_dir = tmp_path / "out"
        mib_dir.mkdir()
        (mib_dir / "TEST-MIB").write_text(MINIMAL_V2, encoding="utf-8")

        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "trishul_smi",
                "compile",
                "TEST-MIB",
                "-d",
                str(mib_dir),
                "-o",
                str(out_dir),
                "--cache-dir",
                "",
                "--emit-manifest",
                "--emit-oid-index",
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )

        assert result.returncode == 0, result.stdout + result.stderr
        manifest = json.loads((out_dir / MANIFEST_FILENAME).read_text(encoding="utf-8"))
        oid_index = json.loads((out_dir / OID_INDEX_FILENAME).read_text(encoding="utf-8"))
        assert manifest["modules"] == [{"module": "TEST-MIB", "file": "TEST-MIB.json"}]
        assert manifest["sidecars"] == {"oid_index": OID_INDEX_FILENAME}
        assert oid_index["oids"]["1.3"] == {
            "module": "TEST-MIB",
            "object": "testMIB",
            "class": "moduleidentity",
            "object_type": "MODULE-IDENTITY",
        }

    def test_real_cli_compile_exits_1_when_module_path_is_directory(self, tmp_path: Path):
        """A directory at <output_dir>/<module>.json is a module-file write
        failure: the compile CLI must exit 1 with a clear error, not 0 with a
        warning (issue #40)."""
        mib_dir = tmp_path / "mibs"
        out_dir = tmp_path / "out"
        mib_dir.mkdir()
        (mib_dir / "TEST-MIB").write_text(MINIMAL_V2, encoding="utf-8")
        (out_dir / "TEST-MIB.json").mkdir(parents=True)

        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "trishul_smi",
                "compile",
                "TEST-MIB",
                "-d",
                str(mib_dir),
                "-o",
                str(out_dir),
                "--cache-dir",
                "",
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )

        assert result.returncode == 1, result.stdout + result.stderr
        assert "Cannot write json output for TEST-MIB" in result.stderr
        assert "Traceback" not in result.stderr


# ---------------------------------------------------------------------------
# compile — cache-dir option
# ---------------------------------------------------------------------------


class TestCacheDirOption:
    def test_empty_string_disables_cache(self):
        captured: list = []

        def _capture_config(config, *_, **__):
            captured.append(config)
            return MagicMock()

        with (
            patch("trishul_smi.compiler.MibCompiler", side_effect=_capture_config),
            _patch_run([_make_result()]),
        ):
            _invoke(["compile", "IF-MIB", "--online", "--cache-dir", ""])

        if captured:
            assert captured[0].cache_dir is None

    def test_explicit_cache_dir_used(self, tmp_path: Path):
        captured: list = []

        def _capture_config(config, *_, **__):
            captured.append(config)
            return MagicMock()

        with (
            patch("trishul_smi.compiler.MibCompiler", side_effect=_capture_config),
            _patch_run([_make_result()]),
        ):
            _invoke(["compile", "IF-MIB", "--online", "--cache-dir", str(tmp_path)])

        if captured:
            assert captured[0].cache_dir == tmp_path


# ---------------------------------------------------------------------------
# compile — --mib-dir
# ---------------------------------------------------------------------------


class TestMibDir:
    def test_nonexistent_mib_dir_warns_not_crashes(self, tmp_path: Path):
        """A --mib-dir path that doesn't exist emits a warning but does not
        crash or exit non-zero; the compile run continues.
        """
        fake_dir = tmp_path / "does-not-exist"
        with _patch_run([_make_result("IF-MIB")]):
            result = _invoke(["compile", "IF-MIB", "-d", str(fake_dir), "--online"])
        assert result.exit_code == 0
        assert "not a directory" in result.output or "Warning" in result.output


# ---------------------------------------------------------------------------
# compile — MIB name validation (#22)
# ---------------------------------------------------------------------------


class TestMibNameValidation:
    def test_path_traversal_name_rejected(self):
        """compile ../../etc/passwd -d . must exit 2 and never run a reader."""
        with patch("trishul_smi.cli.main._compile_async") as compile_run:
            result = _invoke(["compile", "../../etc/passwd", "-d", "."])
        assert result.exit_code == 2
        assert "../../etc/passwd" in result.output
        assert "Invalid MIB name" in result.output
        compile_run.assert_not_called()

    @pytest.mark.parametrize("bad_name", ["foo/bar", "foo?x=1", "@evil", ":"])
    def test_invalid_names_rejected(self, bad_name: str):
        result = _invoke(["compile", bad_name, "--online"])
        assert result.exit_code == 2
        assert "Invalid MIB name" in result.output
        assert bad_name in result.output

    @pytest.mark.parametrize("valid_name", ["mib-802.1ap", "SNMPv2-SMI", "lower-case.name"])
    def test_odd_but_valid_names_accepted(self, valid_name: str):
        """Validation must not be the failure point for legal odd names."""
        with _patch_run([_make_result(valid_name)]):
            result = _invoke(["compile", valid_name, "--online"])
        assert result.exit_code == 0

    def test_discovered_bad_stem_reports_per_name_error(self, tmp_path: Path):
        """A --mib-dir stem outside the allowlist is a clear error, not a crash."""
        mib_dir = tmp_path / "mibs"
        mib_dir.mkdir()
        (mib_dir / "weird name.my").write_text(
            "WEIRD DEFINITIONS ::= BEGIN\nEND\n", encoding="utf-8"
        )

        result = _invoke(["compile", "-d", str(mib_dir)])

        assert result.exit_code == 2
        assert "Invalid MIB name" in result.output
        assert "'weird name'" in result.output
        assert "Traceback" not in result.output


# ---------------------------------------------------------------------------
# _compile_async wiring
# ---------------------------------------------------------------------------


class TestCompileAsyncWiring:
    def test_reader_options_flow_into_file_and_http_readers(self, tmp_path: Path):
        mib_dir = tmp_path / "mibs"
        mib_dir.mkdir()
        compiler = MagicMock()
        compiler.add_reader.return_value = compiler
        compiler.compile = AsyncMock(return_value=[])
        config = CompilerConfig(
            cache_dir=tmp_path / "cache",
            cache_ttl_days=11,
            http_timeout=12.5,
            http_retries=4,
            max_mib_size=4096,
            sources=["https://example.test/@mib@"],
        )

        seen: dict[str, object] = {}
        file_reader_instance = object()
        http_reader_instance = object()

        def _build_file_reader(*dirs, max_size):
            seen["file_args"] = dirs
            seen["file_max_size"] = max_size
            return file_reader_instance

        class FakeHttpReader:
            def __init__(self, *templates, **kwargs):
                seen["http_templates"] = templates
                seen["http_kwargs"] = kwargs

            async def __aenter__(self):
                return http_reader_instance

            async def __aexit__(self, *_):
                return None

        with (
            patch("trishul_smi.reader.localfile.FileReader", side_effect=_build_file_reader),
            patch("trishul_smi.reader.httpclient.HttpReader", FakeHttpReader),
        ):
            asyncio.run(
                _compile_async(
                    compiler,
                    config,
                    [mib_dir],
                    ["IF-MIB"],
                    use_http=True,
                )
            )

        assert seen["file_args"] == (mib_dir,)
        assert seen["file_max_size"] == 4096
        assert seen["http_templates"] == ("https://example.test/@mib@",)
        assert seen["http_kwargs"] == {
            "timeout": 12.5,
            "retries": 4,
            "max_size": 4096,
        }
        assert compiler.add_reader.call_args_list[0].args == (file_reader_instance,)
        assert compiler.add_reader.call_args_list[1].args == (http_reader_instance,)
        compiler.compile.assert_awaited_once_with("IF-MIB")


# ---------------------------------------------------------------------------
# watch — WriterError containment in compile_cycle + exit contract
# ---------------------------------------------------------------------------


class TestWatchCompileCycle:
    def test_writer_error_marks_module_failed_and_session_survives(self, tmp_path: Path):
        """A WriterError raised by the compile pipeline inside a watch cycle
        must be contained by cli/main.py's compile_cycle (run_watch() only
        catches KeyboardInterrupt) and must MARK the affected module failed —
        not vanish (issue #40). The session survives, and the engine's exit
        contract reports the failure at stop."""
        from trishul_smi.errors import WriterError
        from trishul_smi.watch import WatchSummary

        captured: dict[str, object] = {}

        async def _fake_run_watch(compile_cycle, **_kwargs):
            captured["compile_cycle"] = compile_cycle
            # A WriterError in a cycle marks the module failed, which the
            # engine tracks; a later successful cycle clears it.
            results = await compile_cycle(["TEST-MIB"])
            assert len(results) == 1
            assert results[0].name == "TEST-MIB"
            assert results[0].status == "failed"
            assert "Cannot write json output for TEST-MIB" in results[0].error
            # A clean stop after the failure reports exit-1 state.
            return WatchSummary(cycles_run=2, modules_recompiled=1, failed=True)

        compiler = MagicMock()
        compiler.add_reader.return_value = compiler
        compiler.compile = AsyncMock(
            side_effect=WriterError(
                "Cannot write json output for TEST-MIB to /out/TEST-MIB.json: boom",
                module="TEST-MIB",
                path=Path("/out/TEST-MIB.json"),
            )
        )

        config = CompilerConfig(cache_dir=tmp_path / "cache", output_dir=tmp_path / "out")

        with patch("trishul_smi.watch.run_watch", new=_fake_run_watch):
            summary = asyncio.run(
                _watch_async(
                    compiler,
                    config,
                    [tmp_path / "mibs"],
                    ["TEST-MIB"],
                    use_http=False,
                    verbose=False,
                )
            )

        assert summary.cycles_run == 2
        assert summary.failed is True
        compile_cycle = captured["compile_cycle"]
        assert callable(compile_cycle)
        compiler.compile.assert_awaited_with("TEST-MIB")

    def test_writer_error_for_bundle_level_returns_empty_results(self, tmp_path: Path):
        """A WriterError that does not name a module (output-dir creation, OID
        index, manifest) keeps the session alive with no module-level failure:
        last-known-good module outputs still stand."""
        from trishul_smi.errors import WriterError
        from trishul_smi.watch import WatchSummary

        captured: dict[str, object] = {}

        async def _fake_run_watch(compile_cycle, **_kwargs):
            captured["compile_cycle"] = compile_cycle
            return WatchSummary(cycles_run=1, modules_recompiled=0)

        compiler = MagicMock()
        compiler.add_reader.return_value = compiler
        compiler.compile = AsyncMock(
            side_effect=WriterError("Cannot create output directory /out: permission denied")
        )

        config = CompilerConfig(cache_dir=tmp_path / "cache", output_dir=tmp_path / "out")

        with patch("trishul_smi.watch.run_watch", new=_fake_run_watch):
            asyncio.run(
                _watch_async(
                    compiler,
                    config,
                    [tmp_path / "mibs"],
                    ["TEST-MIB"],
                    use_http=False,
                    verbose=False,
                )
            )

        compile_cycle = captured["compile_cycle"]
        results = asyncio.run(compile_cycle(["TEST-MIB"]))
        assert results == []
        compiler.compile.assert_awaited_with("TEST-MIB")

    def test_watch_cli_exits_1_on_failed_summary(self, tmp_path: Path):
        """The --watch exit contract (issue #40): a clean stop with any module
        still failed/missing/stale exits 1; a clean stop exits 0."""
        from trishul_smi.watch import WatchSummary

        with patch(
            "trishul_smi.cli.main._watch_async",
            new=AsyncMock(
                return_value=WatchSummary(cycles_run=3, modules_recompiled=2, failed=True)
            ),
        ):
            result = _invoke(["compile", "IF-MIB", "-d", str(tmp_path), "--watch"])
        assert result.exit_code == 1
        assert "outstanding failures" in result.output

        with patch(
            "trishul_smi.cli.main._watch_async",
            new=AsyncMock(return_value=WatchSummary(cycles_run=3, modules_recompiled=2)),
        ):
            result = _invoke(["compile", "IF-MIB", "-d", str(tmp_path), "--watch"])
        assert result.exit_code == 0


# ---------------------------------------------------------------------------
# Package integrity
# ---------------------------------------------------------------------------


class TestPackageIntegrity:
    def test_grammar_file_importable(self):
        from importlib.resources import files

        grammar = files("trishul_smi.parser.grammar").joinpath("smiv2.lark")
        assert grammar.is_file(), "smiv2.lark missing from installed package"


# ---------------------------------------------------------------------------
# convert command
# ---------------------------------------------------------------------------


class TestConvertCommand:
    _PYSNMP_SRC = (
        "ifMIB = ModuleIdentity((1, 3, 6, 1, 2, 1, 31,))\n"
        "ifDescr = MibScalar((1, 3, 6, 1, 2, 1, 2, 2, 1, 2,), DisplayString())\n"
        "mibBuilder.exportSymbols('IF-MIB', **{'ifMIB': ifMIB, 'ifDescr': ifDescr})\n"
    )

    def test_convert_produces_json(self, tmp_path: Path):
        import json

        py_file = tmp_path / "IF_MIB.py"
        py_file.write_text(self._PYSNMP_SRC, encoding="utf-8")
        out_dir = tmp_path / "out"
        result = _invoke(["convert", str(py_file), "-o", str(out_dir)])
        assert result.exit_code == 0, result.output
        json_file = out_dir / "IF-MIB.json"
        assert json_file.exists()
        data = json.loads(json_file.read_text())
        assert data["module"] == "IF-MIB"
        assert "ifDescr" in data["objects"]

    def test_convert_exit_0_on_success(self, tmp_path: Path):
        py_file = tmp_path / "test.py"
        py_file.write_text(
            "foo = MibScalar((1,), Integer32())\n"
            "mibBuilder.exportSymbols('TEST-MIB', **{'foo': foo})\n",
            encoding="utf-8",
        )
        result = _invoke(["convert", str(py_file), "-o", str(tmp_path / "out")])
        assert result.exit_code == 0

    def test_convert_nonexistent_file_exits_2(self, tmp_path: Path):
        result = _invoke(["convert", str(tmp_path / "no-such-file.py")])
        assert result.exit_code == 2

    def test_convert_bad_python_exits_1(self, tmp_path: Path):
        py_file = tmp_path / "bad.py"
        py_file.write_text("def (broken\n", encoding="utf-8")
        result = _invoke(["convert", str(py_file)])
        assert result.exit_code == 1

    def test_convert_output_path_shown_in_stdout(self, tmp_path: Path):
        py_file = tmp_path / "IF_MIB.py"
        py_file.write_text(self._PYSNMP_SRC, encoding="utf-8")
        out_dir = tmp_path / "out"
        result = _invoke(["convert", str(py_file), "-o", str(out_dir)])
        assert "IF-MIB" in result.output

    def test_convert_invalid_module_name_rejected(self, tmp_path: Path):
        """A crafted exportSymbols('../outside', ...) must fail with a clear
        error and write nothing outside --output-dir (C1)."""
        py_file = tmp_path / "evil.py"
        py_file.write_text(
            "foo = MibScalar((1,), Integer32())\n"
            "mibBuilder.exportSymbols('../outside', **{'foo': foo})\n",
            encoding="utf-8",
        )
        out_dir = tmp_path / "out"
        result = _invoke(["convert", str(py_file), "-o", str(out_dir)])
        assert result.exit_code == 1
        assert "Invalid module name" in result.output
        assert "Invalid MIB name" in result.output
        assert "../outside" in result.output
        assert "Traceback" not in result.output
        # Nothing written — not even the output directory.
        assert not out_dir.exists()
        assert not (tmp_path / "outside.json").exists()

    @pytest.mark.parametrize(
        "bad_name",
        ["../outside", "foo/bar", "..", "a?b", "@evil", "x y"],
    )
    def test_convert_invalid_module_names_fail_without_output(self, tmp_path: Path, bad_name: str):
        py_file = tmp_path / "bad.py"
        py_file.write_text(
            f"foo = MibScalar((1,), Integer32())\n"
            f"mibBuilder.exportSymbols({bad_name!r}, **{{'foo': foo}})\n",
            encoding="utf-8",
        )
        out_dir = tmp_path / "out"
        result = _invoke(["convert", str(py_file), "-o", str(out_dir)])
        assert result.exit_code == 1, result.output
        assert "Invalid module name" in result.output
        assert not out_dir.exists()

    def test_convert_valid_legacy_module_name_still_converts(self, tmp_path: Path):
        """Dots, underscores, and hyphens in a module name (legacy pysnmp
        output) are valid and must still convert (C1)."""
        py_file = tmp_path / "legacy.py"
        py_file.write_text(
            "foo = MibScalar((1,), Integer32())\n"
            "mibBuilder.exportSymbols('MY_VENDOR-MIB.v2', **{'foo': foo})\n",
            encoding="utf-8",
        )
        out_dir = tmp_path / "out"
        result = _invoke(["convert", str(py_file), "-o", str(out_dir)])
        assert result.exit_code == 0, result.output
        assert (out_dir / "MY_VENDOR-MIB.v2.json").is_file()


# ---------------------------------------------------------------------------
# lint command
# ---------------------------------------------------------------------------

# Real MIB texts for --mib-dir reader-assembly tests (lint writes no output).
LINT_CLEAN_MIB = """
CLEAN-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY FROM SNMPv2-SMI ;
cleanMIB MODULE-IDENTITY
    LAST-UPDATED "200001010000Z"
    ORGANIZATION "Lint Test"
    CONTACT-INFO "lint@example.com"
    DESCRIPTION  "Clean lint fixture."
    ::= { 1 3 }
END
"""

LINT_BAD_MIB = """
BAD-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY, OBJECT-TYPE FROM SNMPv2-SMI ;
badMIB MODULE-IDENTITY
    LAST-UPDATED "200001010000Z"
    ORGANIZATION "Lint Test"
    CONTACT-INFO "lint@example.com"
    DESCRIPTION  "Bad lint fixture."
    ::= { 1 4 }
ghostObj OBJECT-TYPE
    SYNTAX      MysteryType
    MAX-ACCESS  read-only
    STATUS      current
    DESCRIPTION "Missing import."
    ::= { badMIB 1 }
END
"""


def _lint_finding(
    check: CheckId = CheckId.MISSING_IMPORT,
    severity: Severity = Severity.ERROR,
    module: str = "A-MIB",
    symbol: str = "MysteryType",
    message: str = "boom",
) -> LintFinding:
    return LintFinding(
        check=check, severity=severity, module=module, symbol=symbol, message=message
    )


def _make_lint_report(
    findings: list[LintFinding] | None = None,
    resolve_errors: dict[str, str] | None = None,
    modules_checked: int = 1,
) -> LintReport:
    findings = findings or []
    summary = LintSummary(
        modules_checked=modules_checked,
        errors=sum(1 for f in findings if f.severity is Severity.ERROR),
        warnings=sum(1 for f in findings if f.severity is Severity.WARNING),
    )
    return LintReport(findings=findings, summary=summary, resolve_errors=resolve_errors or {})


def _patch_lint(report: LintReport):
    """Patch the lint engine so no real resolution happens."""
    return patch("trishul_smi.lint.run_lint", new=AsyncMock(return_value=report))


class TestLint:
    def test_text_output_with_findings(self):
        report = _make_lint_report(
            findings=[
                _lint_finding(),
                _lint_finding(
                    check=CheckId.UNUSED_IMPORT,
                    severity=Severity.WARNING,
                    module="D-MIB",
                    symbol="Integer32",
                    message="never referenced",
                ),
            ]
        )
        with _patch_lint(report):
            result = _invoke(["lint", "A-MIB", "--online"])
        assert result.exit_code == 1
        assert "Errors:" in result.output
        assert "Warnings:" in result.output
        assert "A-MIB" in result.output
        assert "MysteryType" in result.output
        assert "missing-import" in result.output
        assert "Summary: 1 module checked, 1 error, 1 warning" in result.output

    def test_json_output_is_valid_and_stable(self):
        report = _make_lint_report(findings=[_lint_finding()])
        with _patch_lint(report):
            result = _invoke(["lint", "A-MIB", "--online", "-f", "json"])
        assert result.exit_code == 1
        data = json.loads(result.output)
        assert data["findings"] == [
            {
                "check": "missing-import",
                "severity": "error",
                "module": "A-MIB",
                "symbol": "MysteryType",
                "message": "boom",
            }
        ]
        assert data["summary"] == {"modules_checked": 1, "errors": 1, "warnings": 0}
        assert data["resolve_errors"] == {}

    def test_clean_module_exits_zero(self):
        with _patch_lint(_make_lint_report()):
            result = _invoke(["lint", "CLEAN-MIB", "--online"])
        assert result.exit_code == 0
        assert "Summary: 1 module checked, 0 errors, 0 warnings" in result.output

    def test_findings_exit_one(self):
        with _patch_lint(_make_lint_report(findings=[_lint_finding()])):
            result = _invoke(["lint", "A-MIB", "--online"])
        assert result.exit_code == 1

    def test_resolve_errors_count_toward_exit_one(self):
        report = _make_lint_report(resolve_errors={"NO-SUCH-MIB": "MIB 'NO-SUCH-MIB' not found"})
        with _patch_lint(report):
            result = _invoke(["lint", "NO-SUCH-MIB", "--online"])
        assert result.exit_code == 1
        assert "Unresolved modules:" in result.output
        assert "NO-SUCH-MIB" in result.output

    def test_no_names_exits_2(self):
        result = _invoke(["lint", "--online"])
        assert result.exit_code == 2

    def test_no_source_exits_2(self):
        result = _invoke(["lint", "IF-MIB"])
        assert result.exit_code == 2
        assert "No MIB source" in result.output

    def test_invalid_name_exits_2(self):
        with patch("trishul_smi.lint.run_lint") as lint_run:
            result = _invoke(["lint", "../../etc/passwd", "-d", "."])
        assert result.exit_code == 2
        assert "Invalid MIB name" in result.output
        lint_run.assert_not_called()

    def test_unknown_format_exits_2(self):
        result = _invoke(["lint", "IF-MIB", "--online", "-f", "xml"])
        assert result.exit_code == 2

    def test_negative_retries_exits_2(self):
        result = _invoke(["lint", "IF-MIB", "--online", "--retries", "-1"])
        assert result.exit_code == 2

    def test_mib_dir_reader_assembly_clean(self, tmp_path: Path):
        mib_dir = tmp_path / "mibs"
        mib_dir.mkdir()
        (mib_dir / "CLEAN-MIB").write_text(LINT_CLEAN_MIB, encoding="utf-8")
        result = _invoke(["lint", "CLEAN-MIB", "-d", str(mib_dir), "--cache-dir", ""])
        assert result.exit_code == 0
        assert "Summary: 1 module checked, 0 errors, 0 warnings" in result.output

    def test_mib_dir_reader_assembly_finds_issue(self, tmp_path: Path):
        mib_dir = tmp_path / "mibs"
        mib_dir.mkdir()
        (mib_dir / "BAD-MIB").write_text(LINT_BAD_MIB, encoding="utf-8")
        result = _invoke(["lint", "BAD-MIB", "-d", str(mib_dir), "--cache-dir", ""])
        assert result.exit_code == 1
        assert "missing-import" in result.output
        assert "MysteryType" in result.output


class TestLintNoNameDiscovery:
    """No-name mode: lint the whole --mib-dir discovery set (compile semantics)."""

    def test_no_name_lints_discovery_set(self, tmp_path: Path):
        mib_dir = tmp_path / "mibs"
        mib_dir.mkdir()
        (mib_dir / "CLEAN-MIB").write_text(LINT_CLEAN_MIB, encoding="utf-8")
        (mib_dir / "ALSO-CLEAN-MIB").write_text(
            LINT_CLEAN_MIB.replace("CLEAN-MIB DEFINITIONS", "ALSO-CLEAN-MIB DEFINITIONS")
            .replace("cleanMIB", "alsoCleanMIB")
            .replace("1 3", "2 3"),
            encoding="utf-8",
        )
        result = _invoke(["lint", "-d", str(mib_dir), "--cache-dir", ""])
        assert result.exit_code == 0
        assert "Discovered 2 MIBs from --mib-dir" in result.stderr
        assert "Summary: 2 modules checked, 0 errors, 0 warnings" in result.output

    def test_discovery_dedups_stems_first_dir_wins(self, tmp_path: Path):
        first = tmp_path / "first"
        second = tmp_path / "second"
        first.mkdir()
        second.mkdir()
        # Same stem in both dirs: dedup keeps one name; the first --mib-dir's
        # copy (clean) wins, so the bad copy is never linted.
        (first / "SHARED-MIB").write_text(LINT_CLEAN_MIB, encoding="utf-8")
        (second / "SHARED-MIB").write_text(LINT_BAD_MIB, encoding="utf-8")
        result = _invoke(["lint", "-d", str(first), "-d", str(second), "--cache-dir", ""])
        assert result.exit_code == 0
        assert "Discovered 1 MIBs from --mib-dir" in result.stderr
        assert "Summary: 1 module checked, 0 errors, 0 warnings" in result.output

    def test_discovery_empty_dir_exits_2(self, tmp_path: Path):
        mib_dir = tmp_path / "empty"
        mib_dir.mkdir()
        result = _invoke(["lint", "-d", str(mib_dir), "--cache-dir", ""])
        assert result.exit_code == 2
        assert "No MIB files found" in result.output

    def test_names_with_mib_dir_still_works(self, tmp_path: Path):
        mib_dir = tmp_path / "mibs"
        mib_dir.mkdir()
        (mib_dir / "CLEAN-MIB").write_text(LINT_CLEAN_MIB, encoding="utf-8")
        # An explicit name overrides discovery: only the named module is linted.
        (mib_dir / "ALSO-CLEAN-MIB").write_text(
            LINT_CLEAN_MIB.replace("CLEAN-MIB", "ALSO-CLEAN-MIB"), encoding="utf-8"
        )
        result = _invoke(["lint", "CLEAN-MIB", "-d", str(mib_dir), "--cache-dir", ""])
        assert result.exit_code == 0
        assert "Discovered" not in result.output
        assert "Summary: 1 module checked, 0 errors, 0 warnings" in result.output

    def test_no_name_json_stdout_is_pure_json(self, tmp_path: Path):
        """The discovery notice must not pollute lint's stdout in JSON mode:
        the whole stdout must parse as exactly one JSON document (CI contract,
        oracle review finding 1 for v0.5.1)."""
        mib_dir = tmp_path / "mibs"
        mib_dir.mkdir()
        (mib_dir / "CLEAN-MIB").write_text(LINT_CLEAN_MIB, encoding="utf-8")
        result = _invoke(["lint", "-d", str(mib_dir), "--cache-dir", "", "-f", "json"])
        assert result.exit_code == 0
        # click 8.2+: result.output is the combined stream; result.stdout is
        # the pure stdout a CI pipe would see.
        assert "Discovered" not in result.stdout
        parsed = json.loads(result.stdout)
        assert isinstance(parsed, dict)
        assert "Discovered" in result.stderr


class TestLintFailLevel:
    """--fail-level {error,all}: exit-code threshold, JSON contract untouched."""

    def _warnings_only_report(self) -> LintReport:
        return _make_lint_report(
            findings=[
                _lint_finding(
                    check=CheckId.UNUSED_IMPORT,
                    severity=Severity.WARNING,
                    module="D-MIB",
                    symbol="Integer32",
                    message="never referenced",
                )
            ]
        )

    def test_error_level_warnings_only_exits_zero(self):
        with _patch_lint(self._warnings_only_report()):
            result = _invoke(["lint", "D-MIB", "--online", "--fail-level", "error"])
        assert result.exit_code == 0
        assert "Warnings:" in result.output
        assert "Integer32" in result.output

    def test_error_level_any_error_exits_one(self):
        report = _make_lint_report(findings=[_lint_finding()])
        with _patch_lint(report):
            result = _invoke(["lint", "A-MIB", "--online", "--fail-level", "error"])
        assert result.exit_code == 1

    def test_default_all_preserves_behavior(self):
        # Default (all): any finding exits 1 — unchanged from v0.5.0.
        with _patch_lint(self._warnings_only_report()):
            result = _invoke(["lint", "D-MIB", "--online"])
        assert result.exit_code == 1
        assert "Warnings:" in result.output

    def test_error_level_resolve_errors_still_exit_one(self):
        report = _make_lint_report(resolve_errors={"NO-SUCH-MIB": "MIB 'NO-SUCH-MIB' not found"})
        with _patch_lint(report):
            result = _invoke(["lint", "NO-SUCH-MIB", "--online", "--fail-level", "error"])
        assert result.exit_code == 1

    def test_json_output_byte_stable_across_levels(self):
        report = self._warnings_only_report()
        with _patch_lint(report):
            default = _invoke(["lint", "D-MIB", "--online", "-f", "json"])
        with _patch_lint(report):
            error = _invoke(["lint", "D-MIB", "--online", "-f", "json", "--fail-level", "error"])
        assert default.exit_code == 1
        assert error.exit_code == 0
        # The JSON document is identical under both levels — fail-level is an
        # exit-code-only switch (plan item #27).
        assert default.output == error.output
        data = json.loads(error.output)
        assert data["findings"][0]["check"] == "unused-import"
        assert data["summary"] == {"modules_checked": 1, "errors": 0, "warnings": 1}

    def test_unknown_fail_level_exits_2(self):
        result = _invoke(["lint", "A-MIB", "--online", "--fail-level", "warn"])
        assert result.exit_code == 2


# ---------------------------------------------------------------------------
# lint --fix / --diff (v0.5.2, plan items 1–3)
# ---------------------------------------------------------------------------

FIX_CLI_JUNIPER_MIB = """
JUNIPER-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY, OBJECT-TYPE FROM SNMPv2-SMI
    ;
jnxMIB MODULE-IDENTITY
    LAST-UPDATED "200001010000Z"
    ORGANIZATION "Juniper Networks"
    CONTACT-INFO "jnx@example.com"
    DESCRIPTION  "Juniper-style DisplayString missing-import fixture."
    ::= { 1 3 }
jnxString OBJECT-TYPE
    SYNTAX      DisplayString
    MAX-ACCESS  read-only
    STATUS      current
    DESCRIPTION "References DisplayString without importing it."
    ::= { jnxMIB 1 }
END
"""

FIX_CLI_SNMPV2_TC_STUB = """
SNMPv2-TC DEFINITIONS ::= BEGIN
DisplayString ::= OCTET STRING
END
"""


def _write_fix_fixtures(mib_dir: Path) -> None:
    mib_dir.mkdir()
    (mib_dir / "JUNIPER-MIB").write_text(FIX_CLI_JUNIPER_MIB, encoding="utf-8")
    (mib_dir / "SNMPv2-TC").write_text(FIX_CLI_SNMPV2_TC_STUB, encoding="utf-8")


def _fixed_finding(
    check: CheckId = CheckId.UNUSED_IMPORT,
    status: str = "fixed",
    module: str = "D-MIB",
    symbol: str = "Integer32",
    message: str = "removed unused import 'Integer32' from IMPORTS",
) -> FixedFinding:
    return FixedFinding(
        module=module,
        check=check,
        severity=Severity.WARNING,
        symbol=symbol,
        file=f"/mibs/{module}",
        status=FixStatus(status),
        message=message,
    )


class TestLintFixCli:
    def test_diff_without_fix_exits_2(self):
        result = _invoke(["lint", "IF-MIB", "--online", "--diff"])
        assert result.exit_code == 2
        assert "--diff requires --fix" in result.output

    def test_fix_diff_dry_run_writes_nothing(self, tmp_path: Path):
        mib_dir = tmp_path / "mibs"
        _write_fix_fixtures(mib_dir)
        result = _invoke(
            [
                "lint",
                "JUNIPER-MIB",
                "SNMPv2-TC",
                "-d",
                str(mib_dir),
                "--cache-dir",
                "",
                "--fix",
                "--diff",
            ]
        )
        assert result.exit_code == 0, result.output
        # Dry-run: nothing written.
        assert "DisplayString FROM SNMPv2-TC" not in (mib_dir / "JUNIPER-MIB").read_text(
            encoding="utf-8"
        )
        # The planned diff and the Fixed section appear on stdout.
        assert "+    DisplayString FROM SNMPv2-TC" in result.output
        assert "Fixed:" in result.output
        assert "missing-import" in result.output

    def test_fix_writes_corrected_files(self, tmp_path: Path):
        mib_dir = tmp_path / "mibs"
        _write_fix_fixtures(mib_dir)
        result = _invoke(
            ["lint", "JUNIPER-MIB", "SNMPv2-TC", "-d", str(mib_dir), "--cache-dir", "", "--fix"]
        )
        assert result.exit_code == 0, result.output
        text = (mib_dir / "JUNIPER-MIB").read_text(encoding="utf-8")
        assert "    DisplayString FROM SNMPv2-TC" in text
        assert "Fixed:" in result.output

    def test_fix_exit_zero_when_all_fixed(self):
        report = LintReport(
            findings=[],
            summary=LintSummary(modules_checked=1, errors=0, warnings=0),
            resolve_errors={},
            fixed=[_fixed_finding()],
        )
        with _patch_lint(report):
            result = _invoke(["lint", "D-MIB", "--online", "--fix"])
        assert result.exit_code == 0
        assert "Fixed:" in result.output

    def test_fix_exit_one_when_findings_remain(self):
        report = LintReport(
            findings=[_lint_finding()],
            summary=LintSummary(modules_checked=1, errors=1, warnings=0),
            resolve_errors={},
            fixed=[_fixed_finding(status="left", message="not a local --mib-dir file")],
        )
        with _patch_lint(report):
            result = _invoke(["lint", "A-MIB", "--online", "--fix"])
        assert result.exit_code == 1
        assert "Left (not fixed):" in result.output
        assert "not a local --mib-dir file" in result.output

    def test_fix_json_output_includes_fixed_section(self):
        report = LintReport(
            findings=[],
            summary=LintSummary(modules_checked=1, errors=0, warnings=0),
            resolve_errors={},
            fixed=[_fixed_finding()],
            diffs={"/mibs/D-MIB": "@@ -1 +1 @@\n"},
        )
        with _patch_lint(report):
            result = _invoke(["lint", "D-MIB", "--online", "--fix", "-f", "json"])
        assert result.exit_code == 0
        data = json.loads(result.stdout)
        assert data["fixed"] == [
            {
                "check": "unused-import",
                "severity": "warning",
                "module": "D-MIB",
                "symbol": "Integer32",
                "file": "/mibs/D-MIB",
                "status": "fixed",
                "message": "removed unused import 'Integer32' from IMPORTS",
            }
        ]
        assert data["diffs"] == {"/mibs/D-MIB": "@@ -1 +1 @@\n"}
        assert data["findings"] == []

    def test_fix_fail_level_error_warnings_remain_exit_zero(self):
        # Under --fail-level error, remaining warning findings exit 0 even
        # with --fix (existing fail-level semantics preserved).
        report = LintReport(
            findings=[
                _lint_finding(
                    check=CheckId.MISSING_DESCRIPTION,
                    severity=Severity.WARNING,
                    module="R-MIB",
                    symbol=None,
                    message="module has no module-level DESCRIPTION",
                )
            ],
            summary=LintSummary(modules_checked=1, errors=0, warnings=1),
            resolve_errors={},
            fixed=[],
        )
        with _patch_lint(report):
            result = _invoke(["lint", "R-MIB", "--online", "--fix", "--fail-level", "error"])
        assert result.exit_code == 0
