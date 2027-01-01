"""Focused unit tests for Windows compatibility fixes."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from trishul_smi.cli.main import _ensure_utf8_streams
from trishul_smi.errors import MibCacheError
from trishul_smi.models.mib_module import MibModule
from trishul_smi.resolver.cache import MibCache


class TestEnsureUtf8Streams:
    def test_reconfigures_non_utf8_streams_and_ignores_utf8_or_errors(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        reconfigured: list[tuple[str, str]] = []

        class LegacyStream:
            encoding = "cp1252"

            def reconfigure(self, *, encoding: str, errors: str) -> None:
                reconfigured.append((encoding, errors))

        class FailingStream:
            encoding = "cp1252"

            def reconfigure(self, *, encoding: str, errors: str) -> None:
                raise OSError("not supported")

        class Utf8Stream:
            encoding = "utf-8"

            def reconfigure(self, *, encoding: str, errors: str) -> None:
                raise AssertionError("UTF-8 stream should not be reconfigured")

        monkeypatch.setattr(sys, "stdout", LegacyStream())
        monkeypatch.setattr(sys, "stderr", FailingStream())
        _ensure_utf8_streams()
        assert reconfigured == [("utf-8", "replace")]

        monkeypatch.setattr(sys, "stdout", Utf8Stream())
        monkeypatch.setattr(sys, "stderr", object())
        _ensure_utf8_streams()


class TestMibCacheReplaceRetry:
    def test_put_retries_transient_permission_error_on_replace(self, tmp_path: Path) -> None:
        cache = MibCache(tmp_path)
        mod = MibModule(name="RETRY-MIB", language="SMIv2")
        real_replace = Path.replace
        calls = 0

        def flaky_replace(self_path: Path, target: Path) -> Path:
            nonlocal calls
            calls += 1
            if calls < 3:
                raise PermissionError("WinError 5: Access is denied")
            return real_replace(self_path, target)

        with (
            patch.object(Path, "replace", flaky_replace),
            patch("trishul_smi.resolver.cache.time.sleep") as mock_sleep,
        ):
            cache.put("RETRY-MIB", mod)

        assert calls == 3
        assert mock_sleep.call_count == 2
        assert cache.get("RETRY-MIB") is not None

        with (
            patch.object(Path, "replace", side_effect=PermissionError("WinError 5")),
            patch("trishul_smi.resolver.cache.time.sleep") as mock_sleep_fail,
            pytest.raises(MibCacheError, match="Cannot write cache for FAIL-MIB"),
        ):
            cache.put("FAIL-MIB", mod)
        assert mock_sleep_fail.call_count == 4
        assert list((tmp_path / "compiled-python-v5").glob("*.tmp")) == []
