"""Tests for CLI startup laziness (deferring rich and heavy subpackage imports)."""

from __future__ import annotations

import subprocess
import sys

import pytest


class TestCliStartupLaziness:
    """CLI startup avoids eagerly importing rich/asyncio/ssl on lightweight invocations."""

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
