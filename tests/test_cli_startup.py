"""Tests for CLI startup laziness (deferring rich and heavy subpackage imports)."""

from __future__ import annotations

import subprocess
import sys

import pytest

from trishul_smi.version import VERSION


class TestCliStartupLaziness:
    """CLI startup avoids eagerly importing rich/asyncio/ssl on lightweight invocations."""

    @pytest.mark.parametrize("args", [["--version"], ["-V"], ["version"]])
    def test_entrypoint_version_fast_path_zero_framework_imports(self, args: list[str]) -> None:
        code = (
            "import sys\n"
            f"sys.argv = ['trishul-smi', *{args!r}]\n"
            "from trishul_smi.cli.entrypoint import main\n"
            "main()\n"
            "forbidden = ('typer', 'click', 'rich', 'asyncio', 'ssl', 'importlib.metadata')\n"
            "loaded = [\n"
            "    m for m in sys.modules\n"
            "    if any(m == pkg or m.startswith(f'{pkg}.') for pkg in forbidden)\n"
            "]\n"
            "assert not loaded, f'framework/heavy modules imported eagerly: {loaded}'\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert proc.stdout == f"trishul-smi {VERSION}\n"

    @pytest.mark.parametrize(
        ("args", "expected_snippet"),
        [
            (["--help"], "Compile SNMP MIB definitions to portable JSON."),
            (["version", "--help"], "Print the installed trishul-smi version."),
        ],
    )
    def test_entrypoint_delegates_non_version_invocations(
        self, args: list[str], expected_snippet: str
    ) -> None:
        code = (
            "import sys\n"
            f"sys.argv = ['trishul-smi', *{args!r}]\n"
            "from trishul_smi.cli.entrypoint import main\n"
            "try:\n"
            "    main()\n"
            "except SystemExit as exc:\n"
            "    assert exc.code == 0, exc.code\n"
            "assert 'typer' in sys.modules\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert expected_snippet in proc.stdout

    def test_entrypoint_in_process_fast_path_and_delegation(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        from trishul_smi.cli import entrypoint

        for flag in ("--version", "-V", "version"):
            monkeypatch.setattr(sys, "argv", ["trishul-smi", flag])
            entrypoint.main()
            assert capsys.readouterr().out == f"trishul-smi {VERSION}\n"

        called: list[bool] = []
        monkeypatch.setattr(sys, "argv", ["trishul-smi", "--help"])
        monkeypatch.setattr("trishul_smi.cli.main.app", lambda: called.append(True))
        entrypoint.main()
        assert called == [True]

    def test_cli_package_lazy_app_export(self) -> None:
        code = (
            "import sys\n"
            "import trishul_smi.cli as cli_pkg\n"
            "assert 'app' in dir(cli_pkg)\n"
            "assert 'typer' not in sys.modules\n"
            "from trishul_smi.cli.main import app as main_app\n"
            "assert cli_pkg.app is main_app\n"
            "print('ok')\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert proc.stdout.strip().splitlines()[-1] == "ok"

        import trishul_smi.cli as cli_pkg
        from trishul_smi.cli.main import app as main_app

        assert "app" in dir(cli_pkg)
        assert cli_pkg.app is main_app
        missing = "does_not_exist_attr"
        with pytest.raises(AttributeError):
            getattr(cli_pkg, missing)

    @pytest.mark.parametrize("args", [["--version"], ["--help"]])
    def test_lightweight_invocations_do_not_import_heavy_modules(self, args: list[str]) -> None:
        code = (
            "import sys; "
            f"sys.argv = ['trishul-smi', *{args!r}]; "
            "from trishul_smi.cli.main import app\n"
            "try:\n"
            "    app()\n"
            "except SystemExit as exc:\n"
            "    assert exc.code == 0, exc.code\n"
            "forbidden = ('rich', 'asyncio', 'ssl')\n"
            "loaded = [\n"
            "    m for m in sys.modules\n"
            "    if any(m == pkg or m.startswith(f'{pkg}.') for pkg in forbidden)\n"
            "]\n"
            "assert not loaded, f'heavy modules imported eagerly: {loaded}'\n"
            "print('ok')\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert proc.stdout.strip().splitlines()[-1] == "ok"

    def test_package_lazy_exports_resolve_and_stay_lazy(self) -> None:
        code = (
            "import sys\n"
            "import trishul_smi\n"
            "for pkg in ('asyncio', 'ssl', 'httpx'):\n"
            "    assert pkg not in sys.modules, f'{pkg} imported eagerly on import trishul_smi'\n"
            "from trishul_smi import CompilerConfig, CompileResult, FileReader, ZipReader\n"
            "from trishul_smi.config import CompilerConfig as _Cfg\n"
            "from trishul_smi.models import CompileResult as _Res\n"
            "from trishul_smi.reader.localfile import FileReader as _FR\n"
            "from trishul_smi.reader.zipreader import ZipReader as _ZR\n"
            "assert CompilerConfig is _Cfg\n"
            "assert CompileResult is _Res\n"
            "assert FileReader is _FR\n"
            "assert ZipReader is _ZR\n"
            "print('ok')\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert proc.stdout.strip().splitlines()[-1] == "ok"

    def test_package_getattr_unknown_raises(self) -> None:
        import trishul_smi

        missing = "DoesNotExistExport"
        with pytest.raises(AttributeError):
            getattr(trishul_smi, missing)

    def test_lazy_console_plain_and_rich_delegation(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        from trishul_smi.cli.main import _LazyConsole

        proxy = _LazyConsole()
        assert proxy._console is None
        assert isinstance(proxy.is_terminal, bool)

        # Plain-text print stays lazy without instantiating rich.Console
        proxy.print("hello plain")
        proxy.print()
        assert proxy._console is None
        out = capsys.readouterr().out
        assert "hello plain" in out

        # Styled markup instantiates rich.Console and delegates
        proxy.print("[bold]styled[/bold]")
        assert proxy._console is not None
        assert isinstance(proxy.is_terminal, bool)
        assert proxy.stderr is False

    def test_cli_main_getattr_unknown_raises(self) -> None:
        import trishul_smi.cli.main as cli_main

        missing = "does_not_exist_attr"
        with pytest.raises(AttributeError):
            getattr(cli_main, missing)
