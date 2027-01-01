"""Security and release hardening regression tests (PR 1).

Covers:
- MIB name length cap (255) and CompilerConfig source URL validation
- FileReader MIB name validation and symlink/path containment
- MibCache MIB name validation, symlink containment, safe unlink, non-dict JSON
- MibResolver entry-point MIB name validation
- HttpReader MIB name validation, SSRF/redirect blocking, deadline, retries, latin-1 fallback
- ZipReader directory-entry skipping, max_entries/max_nested_archives caps, latin-1 fallback
- PySNMPReader max_size guard, RecursionError/ValueError handling, bool/negative OIDs,
  and source-order AST walking with uniform chained setters
"""

from __future__ import annotations

import asyncio
import io
import logging
import os
import socket
import zipfile
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from pytest_httpx import HTTPXMock

from tests.helpers import MockReader
from trishul_smi.config import MAX_MIB_NAME_LENGTH, CompilerConfig, validate_mib_name
from trishul_smi.convert.pysnmp_reader import PySNMPReader
from trishul_smi.errors import MibNotFoundError, MibSizeLimitError, NetworkError, ParseError
from trishul_smi.models.mib_module import MibModule
from trishul_smi.parser.smi_parser import SmiParser
from trishul_smi.reader.httpclient import HttpReader, _is_public_ip
from trishul_smi.reader.localfile import FileReader
from trishul_smi.reader.zipreader import ZipReader
from trishul_smi.resolver.cache import MibCache
from trishul_smi.resolver.resolver import MibResolver

_MINIMAL_MIB = "TEST-MIB DEFINITIONS ::= BEGIN\nEND\n"


def _zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in entries.items():
            zf.writestr(name, content)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 1. Config & validate_mib_name
# ---------------------------------------------------------------------------


class TestConfigSecurityHardening:
    def test_max_length_mib_name_accepted(self) -> None:
        validate_mib_name("A" * MAX_MIB_NAME_LENGTH)

    def test_over_max_length_mib_name_rejected(self) -> None:
        with pytest.raises(ValueError, match="exceeds maximum"):
            validate_mib_name("A" * (MAX_MIB_NAME_LENGTH + 1))

    @pytest.mark.parametrize(
        "bad_url",
        [
            "ftp://example.com/@mib@",
            "file:///etc/@mib@",
            "javascript:alert(1)//@mib@",
            "https://example.com/no-placeholder",
            "https:///missing-host/@mib@",
            "not-a-url/@mib@",
        ],
    )
    def test_invalid_source_urls_rejected(self, bad_url: str) -> None:
        with pytest.raises(ValueError, match="Invalid source URL"):
            CompilerConfig(sources=[bad_url])

    @pytest.mark.parametrize(
        "good_url",
        [
            "https://mibs.example.com/@mib@",
            "http://mibs.example.com:8080/asn1/@mib@.mib",
        ],
    )
    def test_valid_source_urls_accepted(self, good_url: str) -> None:
        cfg = CompilerConfig(sources=[good_url])
        assert cfg.sources == [good_url]


# ---------------------------------------------------------------------------
# 2. FileReader path validation & symlink containment
# ---------------------------------------------------------------------------


class TestFileReaderSecurity:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("bad_name", ["../secret", "sub/MIB", ".hidden", "A" * 256])
    async def test_fetch_rejects_invalid_mib_name(self, tmp_path: Path, bad_name: str) -> None:
        reader = FileReader(tmp_path)
        with pytest.raises(ValueError, match="Invalid MIB name"):
            await reader.fetch(bad_name)

    @pytest.mark.parametrize("bad_name", ["../secret", "sub/MIB", ".hidden", "A" * 256])
    def test_local_path_rejects_invalid_mib_name(self, tmp_path: Path, bad_name: str) -> None:
        reader = FileReader(tmp_path)
        with pytest.raises(ValueError, match="Invalid MIB name"):
            reader.local_path(bad_name)

    @pytest.mark.asyncio
    async def test_symlink_escape_rejected_in_fetch_and_local_path(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        mib_dir = tmp_path / "mibs"
        mib_dir.mkdir()
        outside = tmp_path / "secret.mib"
        outside.write_bytes(_MINIMAL_MIB.encode("utf-8"))
        escape_link = mib_dir / "ESCAPE-MIB.mib"
        escape_link.symlink_to(outside)

        reader = FileReader(mib_dir)
        assert reader.local_path("ESCAPE-MIB") is None
        with caplog.at_level(logging.WARNING, logger="trishul_smi.reader"):
            with pytest.raises(MibNotFoundError):
                await reader.fetch("ESCAPE-MIB")
        assert any("escapes directory" in r.message for r in caplog.records)

    @pytest.mark.asyncio
    async def test_internal_symlink_within_dir_allowed(self, tmp_path: Path) -> None:
        mib_dir = tmp_path / "mibs"
        mib_dir.mkdir()
        real_file = mib_dir / "REAL-MIB.mib"
        real_file.write_bytes(_MINIMAL_MIB.encode("utf-8"))
        internal_link = mib_dir / "ALIAS-MIB.mib"
        internal_link.symlink_to(real_file)

        reader = FileReader(mib_dir)
        assert reader.local_path("ALIAS-MIB") == internal_link
        assert await reader.fetch("ALIAS-MIB") == _MINIMAL_MIB


# ---------------------------------------------------------------------------
# 3. MibCache path containment & error handling
# ---------------------------------------------------------------------------


class TestMibCacheSecurity:
    def test_invalid_mib_name_rejected(self, tmp_path: Path) -> None:
        cache = MibCache(tmp_path)
        with pytest.raises(ValueError, match="Invalid MIB name"):
            cache.get("../escape")
        with pytest.raises(ValueError, match="Invalid MIB name"):
            cache.put("../escape", MibModule(name="X", language="SMIv2"))
        with pytest.raises(ValueError, match="Invalid MIB name"):
            cache.invalidate("../escape")

    def test_symlink_escape_in_cache_rejected(self, tmp_path: Path) -> None:
        cache = MibCache(tmp_path)
        outside = tmp_path / "outside.json"
        outside.write_text("{}", encoding="utf-8")
        link = tmp_path / "compiled-python-v5" / "SYMLINK-MIB.json"
        link.symlink_to(outside)

        with pytest.raises(ValueError, match="escapes cache directory"):
            cache.get("SYMLINK-MIB")

    @pytest.mark.parametrize("payload", [b"[]", b'"hello"', b"123", b"null", b'{"name": 123}'])
    def test_non_dict_or_malformed_json_returns_none(self, tmp_path: Path, payload: bytes) -> None:
        cache = MibCache(tmp_path)
        entry = tmp_path / "compiled-python-v5" / "BAD-MIB.json"
        entry.write_bytes(payload)

        assert cache.get("BAD-MIB") is None
        assert not entry.exists()

    def test_unlink_oserror_suppressed_on_corrupt_and_stale_and_mismatch(
        self, tmp_path: Path
    ) -> None:
        cache = MibCache(tmp_path, ttl_days=1)
        mod = MibModule(name="TEST-MIB", language="SMIv2")

        # Corrupt entry with failing unlink
        corrupt = tmp_path / "compiled-python-v5" / "CORRUPT-MIB.json"
        corrupt.write_bytes(b"[]")
        with patch("pathlib.Path.unlink", side_effect=PermissionError("read-only")):
            assert cache.get("CORRUPT-MIB") is None

        # Fingerprint mismatch with failing unlink
        cache.put("FP-MIB", mod, source_fingerprint="aaa")
        with patch("pathlib.Path.unlink", side_effect=PermissionError("read-only")):
            assert cache.get("FP-MIB", fingerprint="bbb") is None

        # Stale entry with failing unlink
        stale_path = tmp_path / "compiled-python-v5" / "FP-MIB.json"
        os.utime(stale_path, (0, 0))
        with patch("pathlib.Path.unlink", side_effect=PermissionError("read-only")):
            assert cache.get("FP-MIB") is None


# ---------------------------------------------------------------------------
# 4. MibResolver entry validation
# ---------------------------------------------------------------------------


class TestMibResolverSecurity:
    @pytest.mark.asyncio
    async def test_invalid_mib_name_rejected_at_entry(self) -> None:
        resolver = MibResolver(MockReader({}), SmiParser())
        with pytest.raises(ValueError, match="Invalid MIB name"):
            await resolver.resolve(["../../etc/passwd"])


# ---------------------------------------------------------------------------
# 5. HttpReader SSRF, redirect, deadline, retries, encoding
# ---------------------------------------------------------------------------


class TestHttpReaderSecurity:
    @pytest.mark.asyncio
    async def test_invalid_mib_name_raises_value_error(self) -> None:
        async with HttpReader("https://mibs.example.com/@mib@") as reader:
            with pytest.raises(ValueError, match="Invalid MIB name"):
                await reader.fetch("../etc/passwd")

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "template",
        [
            "http://127.0.0.1/@mib@",
            "http://10.0.0.1/@mib@",
            "http://169.254.169.254/latest/meta-data/@mib@",
            "http://[::1]/@mib@",
            "http://[::ffff:127.0.0.1]/@mib@",
            "http://[64:ff9b::169.254.169.254]/@mib@",
            "http://[2002:7f00:0001::1]/@mib@",
            "http://[2001:0000:4136:e378:8000:63bf:f5ff:fffe]/@mib@",
            "http://localhost/@mib@",
            "http://sub.localhost/@mib@",
            "file:///etc/@mib@",
            "ftp://example.com/@mib@",
        ],
    )
    async def test_ssrf_and_bad_schemes_blocked(self, template: str) -> None:
        async with HttpReader(template, retries=0) as reader:
            with pytest.raises(NetworkError):
                await reader.fetch("IF-MIB")

    @pytest.mark.asyncio
    async def test_allow_private_hosts_permits_loopback(self, httpx_mock: HTTPXMock) -> None:
        httpx_mock.add_response(url="http://127.0.0.1:8080/IF-MIB", method="GET", text=_MINIMAL_MIB)
        async with HttpReader(
            "http://127.0.0.1:8080/@mib@", allow_private_hosts=True, retries=0
        ) as reader:
            assert await reader.fetch("IF-MIB") == _MINIMAL_MIB

    @pytest.mark.asyncio
    async def test_https_to_http_redirect_downgrade_blocked(self, httpx_mock: HTTPXMock) -> None:
        httpx_mock.add_response(
            url="https://mibs.example.com/IF-MIB",
            method="GET",
            status_code=302,
            headers={"Location": "http://mibs.example.com/IF-MIB"},
        )
        async with HttpReader("https://mibs.example.com/@mib@", retries=0) as reader:
            with pytest.raises(NetworkError, match="insecure redirect"):
                await reader.fetch("IF-MIB")

    @pytest.mark.asyncio
    async def test_redirect_to_private_ip_blocked(self, httpx_mock: HTTPXMock) -> None:
        httpx_mock.add_response(
            url="https://mibs.example.com/IF-MIB",
            method="GET",
            status_code=302,
            headers={"Location": "http://169.254.169.254/latest/meta-data/"},
        )
        async with HttpReader("https://mibs.example.com/@mib@", retries=0) as reader:
            with pytest.raises(NetworkError):
                await reader.fetch("IF-MIB")

    @pytest.mark.asyncio
    async def test_too_many_redirects_blocked(self, httpx_mock: HTTPXMock) -> None:
        httpx_mock.add_response(
            url="https://mibs.example.com/IF-MIB",
            method="GET",
            status_code=302,
            headers={"Location": "https://mibs.example.com/hop1"},
        )
        httpx_mock.add_response(
            url="https://mibs.example.com/hop1",
            method="GET",
            status_code=302,
            headers={"Location": "https://mibs.example.com/hop2"},
        )
        httpx_mock.add_response(
            url="https://mibs.example.com/hop2",
            method="GET",
            status_code=302,
            headers={"Location": "https://mibs.example.com/hop3"},
        )
        async with HttpReader(
            "https://mibs.example.com/@mib@", max_redirects=2, retries=0
        ) as reader:
            with pytest.raises(NetworkError, match="Too many redirects"):
                await reader.fetch("IF-MIB")

    @pytest.mark.asyncio
    async def test_redirect_without_location_header_raises(self, httpx_mock: HTTPXMock) -> None:
        httpx_mock.add_response(
            url="https://mibs.example.com/IF-MIB",
            method="GET",
            status_code=302,
        )
        async with HttpReader("https://mibs.example.com/@mib@", retries=0) as reader:
            with pytest.raises(NetworkError, match="missing Location"):
                await reader.fetch("IF-MIB")

    @pytest.mark.asyncio
    async def test_dns_check_rejects_private_resolution_and_accepts_public(self) -> None:
        reader = HttpReader("https://mibs.example.com/@mib@")
        loop = asyncio.get_running_loop()

        async def _fake_private_dns(*_args: object, **_kwargs: object) -> list[object]:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]

        with patch.object(loop, "getaddrinfo", side_effect=_fake_private_dns):
            with pytest.raises(NetworkError, match="non-public IP"):
                await reader._check_host_dns("evil.example.com", 443)

        async def _fake_public_dns(*_args: object, **_kwargs: object) -> list[object]:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

        with patch.object(loop, "getaddrinfo", side_effect=_fake_public_dns):
            await reader._check_host_dns("mibs.example.com", 443)

        assert _is_public_ip("93.184.216.34") is True
        assert _is_public_ip("127.0.0.1") is False
        assert _is_public_ip("::ffff:10.0.0.1") is False
        assert _is_public_ip("64:ff9b::169.254.169.254") is False
        assert _is_public_ip("2002:7f00:0001::1") is False
        # Teredo with loopback client (127.0.0.1 ^ 0xFFFFFFFF = 0x80fffffe)
        assert _is_public_ip("2001:0000:4136:e378:8000:63bf:80ff:fffe") is False

    @pytest.mark.asyncio
    async def test_dns_gaierror_is_retried_by_tenacity(self) -> None:
        """Transient socket.gaierror in _check_host_dns converts to ConnectError and retries."""
        reader = HttpReader("https://mibs.example.com/@mib@", retries=2)
        loop = asyncio.get_running_loop()
        calls = {"n": 0}

        async def _flaky_dns(*_args: object, **_kwargs: object) -> list[object]:
            calls["n"] += 1
            raise socket.gaierror("temporary DNS failure")

        async with reader:
            with (
                patch(
                    "trishul_smi.reader.httpclient._is_real_network_transport", return_value=True
                ),
                patch.object(loop, "getaddrinfo", side_effect=_flaky_dns),
                patch("asyncio.sleep", return_value=None),
            ):
                with pytest.raises(NetworkError, match="DNS resolution failed"):
                    await reader.fetch("IF-MIB")
        assert calls["n"] == 3  # 1 initial + 2 retries

    @pytest.mark.asyncio
    async def test_valid_https_and_relative_redirects_followed(self, httpx_mock: HTTPXMock) -> None:
        httpx_mock.add_response(
            url="https://mibs.example.com/IF-MIB",
            method="GET",
            status_code=302,
            headers={"Location": "https://cdn.example.com/v1/IF-MIB"},
        )
        httpx_mock.add_response(
            url="https://cdn.example.com/v1/IF-MIB",
            method="GET",
            status_code=301,
            headers={"Location": "../v2/IF-MIB"},
        )
        httpx_mock.add_response(
            url="https://cdn.example.com/v2/IF-MIB",
            method="GET",
            text=_MINIMAL_MIB,
        )
        async with HttpReader("https://mibs.example.com/@mib@", retries=0) as reader:
            assert await reader.fetch("IF-MIB") == _MINIMAL_MIB

    @pytest.mark.asyncio
    async def test_redirect_to_file_scheme_blocked(self, httpx_mock: HTTPXMock) -> None:
        httpx_mock.add_response(
            url="https://mibs.example.com/IF-MIB",
            method="GET",
            status_code=302,
            headers={"Location": "file:///etc/passwd"},
        )
        async with HttpReader("https://mibs.example.com/@mib@", retries=0) as reader:
            with pytest.raises(NetworkError, match="Disallowed URL scheme"):
                await reader.fetch("IF-MIB")

    @pytest.mark.asyncio
    async def test_retries_semantics_zero_and_two(self, httpx_mock: HTTPXMock) -> None:
        # retries=0 -> exactly 1 attempt
        httpx_mock.add_exception(
            httpx.ConnectError("boom"), url="https://mibs.example.com/IF-MIB", method="GET"
        )
        async with HttpReader("https://mibs.example.com/@mib@", retries=0) as reader:
            with pytest.raises(NetworkError):
                await reader.fetch("IF-MIB")
        assert len(httpx_mock.get_requests()) == 1

        # retries=2 -> 1 initial + 2 retries = 3 attempts
        httpx_mock.reset()
        httpx_mock.add_exception(
            httpx.ConnectError("fail 1"), url="https://mibs.example.com/IF-MIB", method="GET"
        )
        httpx_mock.add_exception(
            httpx.ConnectError("fail 2"), url="https://mibs.example.com/IF-MIB", method="GET"
        )
        httpx_mock.add_response(
            url="https://mibs.example.com/IF-MIB", method="GET", text=_MINIMAL_MIB
        )
        with patch("tenacity.nap.sleep", return_value=None):
            async with HttpReader("https://mibs.example.com/@mib@", retries=2) as reader:
                with patch("asyncio.sleep", return_value=None):
                    result = await reader.fetch("IF-MIB")
        assert result == _MINIMAL_MIB
        assert len(httpx_mock.get_requests()) == 3

    @pytest.mark.asyncio
    async def test_request_deadline_timeout_raises_network_error(self) -> None:
        def _fake_wait_for(coro: object, timeout: float) -> None:
            if hasattr(coro, "close"):
                coro.close()
            raise asyncio.TimeoutError()

        async with HttpReader("https://mibs.example.com/@mib@", timeout=1.0, retries=0) as reader:
            with patch("asyncio.wait_for", side_effect=_fake_wait_for):
                with pytest.raises(NetworkError, match="Request deadline"):
                    await reader.fetch("IF-MIB")

    @pytest.mark.asyncio
    async def test_invalid_utf8_and_unknown_charset_fall_back_to_latin1(
        self, httpx_mock: HTTPXMock
    ) -> None:
        raw = "IF-MIB définition".encode("latin-1")
        httpx_mock.add_response(
            url="https://mibs.example.com/IF-MIB",
            method="GET",
            content=raw,
            headers={"Content-Type": "text/plain; charset=utf-8"},
        )
        async with HttpReader("https://mibs.example.com/@mib@", retries=0) as reader:
            decoded = await reader.fetch("IF-MIB")
        assert decoded == "IF-MIB définition"

        httpx_mock.add_response(
            url="https://mibs.example.com/IF-MIB",
            method="GET",
            content=raw,
            headers={"Content-Type": "text/plain; charset=bogus-encoding-xyz"},
        )
        async with HttpReader("https://mibs.example.com/@mib@", retries=0) as reader:
            decoded2 = await reader.fetch("IF-MIB")
        assert decoded2 == "IF-MIB définition"


# ---------------------------------------------------------------------------
# 6. ZipReader hardening
# ---------------------------------------------------------------------------


class TestZipReaderSecurity:
    @pytest.mark.asyncio
    async def test_directory_entry_with_mib_name_is_skipped(self, tmp_path: Path) -> None:
        zp = tmp_path / "dirs.zip"
        with zipfile.ZipFile(zp, "w") as zf:
            zf.writestr("IF-MIB/", "")
            zf.writestr("IF-MIB.mib/", "")
            zf.writestr("nested.zip/", "")
            zf.writestr("IF-MIB/IF-MIB.mib", _MINIMAL_MIB)

        reader = ZipReader(zp)
        assert await reader.fetch("IF-MIB") == _MINIMAL_MIB

    @pytest.mark.asyncio
    async def test_max_entries_cap_raises_size_limit(self, tmp_path: Path) -> None:
        zp = tmp_path / "many.zip"
        zp.write_bytes(_zip_bytes({f"MIB-{i}.mib": b"" for i in range(12)}))
        reader = ZipReader(zp, max_entries=10)
        with pytest.raises(MibSizeLimitError, match="entries, exceeding limit"):
            await reader.fetch("IF-MIB")

    @pytest.mark.asyncio
    async def test_max_nested_archives_cap_raises_size_limit(self, tmp_path: Path) -> None:
        inner = _zip_bytes({"OTHER.mib": b""})
        zp = tmp_path / "nested_many.zip"
        zp.write_bytes(_zip_bytes({f"n{i}.zip": inner for i in range(5)}))
        reader = ZipReader(zp, max_nested_archives=3)
        with pytest.raises(MibSizeLimitError, match="nested archive count exceeds limit"):
            await reader.fetch("IF-MIB")

    @pytest.mark.asyncio
    async def test_latin1_mib_in_zip_decodes_losslessly(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        text = "IF-MIB définition vérrouillé"
        raw = text.encode("latin-1")
        zp = tmp_path / "latin.zip"
        zp.write_bytes(_zip_bytes({"LATIN-MIB.mib": raw}))

        reader = ZipReader(zp)
        with caplog.at_level(logging.WARNING, logger="trishul_smi.reader.zipreader"):
            decoded = await reader.fetch("LATIN-MIB")
        assert decoded == text
        assert decoded.encode("latin-1") == raw
        assert any("latin-1" in r.message for r in caplog.records)


# ---------------------------------------------------------------------------
# 7. PySNMPReader safety & AST fixes
# ---------------------------------------------------------------------------


class TestPySNMPReaderSecurity:
    def test_non_positive_max_size_raises_value_error(self) -> None:
        with pytest.raises(ValueError, match="max_size"):
            PySNMPReader(max_size=0)

    def test_file_exceeding_max_size_raises_size_limit(self, tmp_path: Path) -> None:
        py_file = tmp_path / "big.py"
        py_file.write_text("x = 1\n" * 200, encoding="utf-8")
        reader = PySNMPReader(max_size=64)
        with pytest.raises(MibSizeLimitError, match="exceeds size limit"):
            reader.read(py_file)

    def test_read_text_exceeding_max_size_raises_size_limit(self) -> None:
        reader = PySNMPReader(max_size=16)
        with pytest.raises(MibSizeLimitError, match="exceeds size limit"):
            reader.read_text("x = '01234567890123456789'")

    def test_null_byte_and_recursion_error_raise_parse_error(self, tmp_path: Path) -> None:
        reader = PySNMPReader()
        with pytest.raises(ParseError, match="Cannot parse"):
            reader.read_text("x = 1\x00\n")

        py_file = tmp_path / "rec.py"
        py_file.write_text("x = 1\n", encoding="utf-8")
        with patch("ast.parse", side_effect=RecursionError("too deep")):
            with pytest.raises(ParseError, match="Cannot parse"):
                reader.read(py_file)
        with patch("ast.parse", side_effect=RecursionError("too deep")):
            with pytest.raises(ParseError, match="Cannot parse"):
                reader.read_text("x = 1\n")

    def test_bool_and_negative_oids_rejected(self) -> None:
        reader = PySNMPReader()
        src = (
            "badBool = MibScalar((1, True, 3,), Integer32())\n"
            "badNeg = MibScalar((1, -2, 3,), Integer32())\n"
            "goodObj = MibScalar((1, 0, 3,), Integer32())\n"
        )
        m = reader.read_text(src, "TEST-MIB")
        assert "badBool" not in m.objects
        assert "badNeg" not in m.objects
        assert "goodObj" in m.objects
        assert m.objects["goodObj"].oid_path == [1, 0, 3]

    def test_chained_setters_and_source_order_if_blocks(self) -> None:
        reader = PySNMPReader()
        src = (
            "ifDescr = MibScalar((1, 3, 6, 1, 2, 1, 2, 2, 1, 2,), DisplayString())"
            ".setMaxAccess('read-only')"
            ".setStatus('current')"
            ".setDescription('  Inline   description  ')\n"
            "ifAdmin = MibScalar((1, 3, 6, 1, 2, 1, 2, 2, 1, 7,), Integer32())\n"
            "if mibBuilder.loadTexts:\n"
            "    ifAdmin.setStatus('deprecated').setDescription('First desc')\n"
            "if mibBuilder.loadTexts:\n"
            "    ifAdmin.setStatus('current').setMaxAccess('read-write')\n"
        )
        m = reader.read_text(src, "IF-MIB")
        descr = m.objects["ifDescr"]
        assert descr.max_access == "read-only"
        assert descr.status == "current"
        assert descr.description == "Inline description"

        admin = m.objects["ifAdmin"]
        assert admin.status == "current"
        assert admin.max_access == "read-write"
        assert admin.description == "First desc"
