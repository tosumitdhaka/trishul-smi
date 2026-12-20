"""Regression tests for issues #88-#98 (excluding deferred #87, #95.1, #95.3)."""

from __future__ import annotations

import asyncio
import json
import os
import pickle
import socket
import sys
import zipfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from typer.testing import CliRunner

from trishul_smi.cli.main import app
from trishul_smi.config import CompilerConfig
from trishul_smi.errors import NetworkError
from trishul_smi.lint import (
    CheckId,
    LintFinding,
    Severity,
    _attach_locations,
    _locate_local_source_path,
    _resolve_base_type,
    _run_reference_checks,
    _scan_source_tokens,
    _tokenize,
    run_lint,
)
from trishul_smi.lint import (
    _atomic_write as lint_atomic_write,
)
from trishul_smi.models.mib_module import MibModule
from trishul_smi.models.mib_object import MibObject
from trishul_smi.models.mib_type import MibType
from trishul_smi.models.result import CompileResult
from trishul_smi.output.json_fmt import JsonFormatter
from trishul_smi.output.json_ir import make_json_artifact_metadata
from trishul_smi.parser import SmiParser
from trishul_smi.parser.diagnostics import (
    _mask_quotes_and_comments as diagnostics_mask_quotes_and_comments,
)
from trishul_smi.parser.smi_parser import _mask_quotes_and_comments
from trishul_smi.reader.httpclient import HttpReader
from trishul_smi.reader.localfile import FileReader
from trishul_smi.reader.zipreader import ZipReader
from trishul_smi.resolver.dependency import topological_sort_with_cycles
from trishul_smi.validation import is_mib_source, validate_mib
from trishul_smi.watch import _imports_from_json

# ---------------------------------------------------------------------------
# #88: DNS rebinding / TOCTOU SSRF pinning in HttpReader
# ---------------------------------------------------------------------------


class TestHttpReaderDnsPinning:
    @pytest.mark.asyncio
    async def test_pins_validated_ip_and_preserves_host_and_sni(self) -> None:
        captured_requests: list[httpx.Request] = []

        async def handler(request: httpx.Request) -> httpx.Response:
            captured_requests.append(request)
            return httpx.Response(200, text="TEST-MIB DEFINITIONS ::= BEGIN END")

        transport = httpx.MockTransport(handler)
        reader = HttpReader("https://mibs.example.com/asn1/@mib@", transport=transport)
        fake_addrinfo = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

        async with reader:
            with (
                patch(
                    "trishul_smi.reader.httpclient._is_real_network_transport",
                    return_value=True,
                ),
                patch.object(
                    asyncio.get_running_loop(),
                    "getaddrinfo",
                    new=AsyncMock(return_value=fake_addrinfo),
                ) as mock_dns,
            ):
                body = await reader.fetch("TEST-MIB")

        assert "TEST-MIB" in body
        assert mock_dns.await_count == 1
        assert len(captured_requests) == 1
        req = captured_requests[0]
        assert req.url.host == "93.184.216.34"
        assert req.headers["host"] == "mibs.example.com"
        assert req.extensions.get("sni_hostname") == "mibs.example.com"

    @pytest.mark.asyncio
    async def test_rejects_private_ip_from_dns(self) -> None:
        transport = httpx.MockTransport(lambda _: httpx.Response(200, text="should not fetch"))
        reader = HttpReader("https://evil.example.com/@mib@", transport=transport, retries=0)
        fake_addrinfo = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]

        async with reader:
            with (
                patch(
                    "trishul_smi.reader.httpclient._is_real_network_transport",
                    return_value=True,
                ),
                patch.object(
                    asyncio.get_running_loop(),
                    "getaddrinfo",
                    new=AsyncMock(return_value=fake_addrinfo),
                ),
                pytest.raises(NetworkError),
            ):
                await reader.fetch("EVIL-MIB")


# ---------------------------------------------------------------------------
# #89: Paired ASN.1 inline comments (-- text --) across parser/validator/lint
# ---------------------------------------------------------------------------


class TestInlineAsn1Comments:
    def test_paired_inline_comment_in_smiv2_and_helpers(self) -> None:
        mib = """\
INLINE-MIB -- inline comment -- DEFINITIONS ::= BEGIN
IMPORTS
    Integer32 -- comment -- FROM SNMPv2-SMI;
scalarObj OBJECT-TYPE
    SYNTAX Integer32
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Test inline comment handling."
    ::= { 1 2 }
END
"""
        assert is_mib_source(mib) is True
        masked = _mask_quotes_and_comments(mib)
        assert "DEFINITIONS" in masked
        assert "inline comment" not in masked

        diag_masked = diagnostics_mask_quotes_and_comments(mib)
        assert "DEFINITIONS" in diag_masked
        assert "inline comment" not in diag_masked
        assert diag_masked == masked

        mod = SmiParser().parse(mib)
        assert mod.name == "INLINE-MIB"
        assert "scalarObj" in mod.objects

        scan_vals = [v for v, _, _ in _scan_source_tokens(mib)]
        fix_vals = [v for v, _, _ in _tokenize(mib)]
        assert "DEFINITIONS" in scan_vals
        assert "DEFINITIONS" in fix_vals
        assert "FROM" in fix_vals


# ---------------------------------------------------------------------------
# #90: Bounded forward scan in _find_finding_location
# ---------------------------------------------------------------------------


class TestBoundedFindingLocationScan:
    def test_enum_lookup_does_not_bleed_into_next_definition(self) -> None:
        src = """\
BOUND-MIB DEFINITIONS ::= BEGIN
IMPORTS
    OBJECT-TYPE, Integer32 FROM SNMPv2-SMI;
firstObj OBJECT-TYPE
    SYNTAX INTEGER { alpha(1) }
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "First."
    ::= { 1 1 }
secondObj OBJECT-TYPE
    SYNTAX INTEGER { targetLabel(1) }
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Second."
    ::= { 1 2 }
END
"""
        _scan_source_tokens(src)
        finding = LintFinding(
            check=CheckId.DUPLICATE_ENUM_VALUE,
            severity=Severity.ERROR,
            module="BOUND-MIB",
            symbol="firstObj.targetLabel",
            message="Duplicate enum value",
        )
        located = _attach_locations([finding], {"BOUND-MIB": src})
        # Should fall back to firstObj's header line (4), NOT secondObj's targetLabel (line 11).
        assert located[0].line == 4


# ---------------------------------------------------------------------------
# #91: Iterative Tarjan SCC + chained cycles ordering
# ---------------------------------------------------------------------------


class TestTopologicalSortChainedCycles:
    def test_chained_cycles_ordered_before_downstream_cycle_and_leaf(self) -> None:
        # Cycle 1: A <-> B
        # Cycle 2: C <-> D (depends on A)
        # Leaf: E (depends on C)
        mods = {
            "A": MibModule(name="A", language="SMIv2", imports={"B": ["x"]}),
            "B": MibModule(name="B", language="SMIv2", imports={"A": ["x"]}),
            "C": MibModule(name="C", language="SMIv2", imports={"D": ["x"], "A": ["x"]}),
            "D": MibModule(name="D", language="SMIv2", imports={"C": ["x"]}),
            "E": MibModule(name="E", language="SMIv2", imports={"C": ["x"]}),
        }
        ordered, cycles = topological_sort_with_cycles(mods)
        assert cycles == ["A", "B", "C", "D"]
        pos = {name: i for i, name in enumerate(ordered)}
        assert max(pos["A"], pos["B"]) < min(pos["C"], pos["D"])
        assert max(pos["C"], pos["D"]) < pos["E"]

    def test_deep_chain_no_recursion_error(self) -> None:
        n = 1200
        mods: dict[str, MibModule] = {}
        for i in range(n):
            nxt = (i + 1) % n
            mods[f"M{i:04d}"] = MibModule(
                name=f"M{i:04d}", language="SMIv2", imports={f"M{nxt:04d}": ["x"]}
            )
        ordered, cycles = topological_sort_with_cycles(mods)
        assert len(ordered) == n
        assert len(cycles) == n


# ---------------------------------------------------------------------------
# #92: validate_mib single-open TOCTOU-free size check
# ---------------------------------------------------------------------------


class TestValidateMibBoundedRead:
    def test_rejects_oversized_and_directory_paths(self, tmp_path: Path) -> None:
        big = tmp_path / "BIG.mib"
        big.write_text("BIG-MIB DEFINITIONS ::= BEGIN\n" + ("-- pad\n" * 50) + "END\n")
        res = validate_mib(big, max_mib_size=64)
        assert res.valid is False
        assert res.error is not None and "exceeds maximum MIB size" in res.error

        subdir = tmp_path / "dir"
        subdir.mkdir()
        res_dir = validate_mib(subdir)
        assert res_dir.valid is False
        assert res_dir.error is not None and "Not a regular file" in res_dir.error


# ---------------------------------------------------------------------------
# #93: Symlink containment check in _locate_local_source_path fallback loop
# ---------------------------------------------------------------------------


class TestLocateLocalSourceSymlinkContainment:
    def test_rejects_symlink_escaping_local_dir(self, tmp_path: Path) -> None:
        outside = tmp_path / "outside"
        outside.mkdir()
        secret = outside / "ESC.mib"
        secret.write_text("ESC-MIB DEFINITIONS ::= BEGIN END\n")

        mib_dir = tmp_path / "mibs"
        mib_dir.mkdir()
        link = mib_dir / "ESC.mib"
        link.symlink_to(secret)

        assert _locate_local_source_path("ESC", [mib_dir], source_paths=None) is None


# ---------------------------------------------------------------------------
# #94: Cached sources in run_lint --fix & token index
# ---------------------------------------------------------------------------


class TestLintCachedSourcesAndIndex:
    @pytest.mark.asyncio
    async def test_run_lint_fix_reads_local_file_once(self, tmp_path: Path) -> None:
        mib_file = tmp_path / "FIX-TEST-MIB.mib"
        mib_file.write_text(
            """\
FIX-TEST-MIB DEFINITIONS ::= BEGIN
IMPORTS
    Integer32, Unsigned32 FROM SNMPv2-SMI;
myVal OBJECT-TYPE
    SYNTAX Integer32
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Test."
    ::= { 1 1 }
END
""",
            encoding="utf-8",
        )
        cfg = CompilerConfig(cache_dir=tmp_path / "cache", output_dir=tmp_path / "out")
        read_counts: dict[Path, int] = {}
        from trishul_smi import lint as lint_mod

        orig_read = lint_mod._read_local_source

        def counting_read(p: Path) -> tuple[str, str]:
            rp = p.resolve()
            read_counts[rp] = read_counts.get(rp, 0) + 1
            return orig_read(p)

        with patch.object(lint_mod, "_read_local_source", side_effect=counting_read):
            report = await run_lint(["FIX-TEST-MIB"], cfg, mib_dirs=[tmp_path], fix=True)

        assert any(f.symbol == "Unsigned32" for f in report.fixed)
        assert read_counts.get(mib_file.resolve(), 0) == 1


# ---------------------------------------------------------------------------
# #95: Windows retry in _atomic_write & CLI error guard
# ---------------------------------------------------------------------------


class TestLowSeverityHardening:
    def test_atomic_write_retries_permission_error_on_windows(self, tmp_path: Path) -> None:
        target = tmp_path / "out.mib"
        attempts = 0
        orig_replace = os.replace

        def flaky_replace(src: str | os.PathLike[str], dest: str | os.PathLike[str]) -> None:
            nonlocal attempts
            attempts += 1
            if attempts < 3:
                raise PermissionError("locked by AV")
            orig_replace(src, dest)

        with (
            patch("trishul_smi.lint.os.name", "nt"),
            patch("time.sleep"),
            patch("trishul_smi.lint.os.replace", flaky_replace),
        ):
            lint_atomic_write(target, "hello", "utf-8")

        assert attempts == 3
        assert target.read_text(encoding="utf-8") == "hello"

    def test_cli_check_handles_unreadable_dir(self, tmp_path: Path) -> None:
        d = tmp_path / "mibs"
        d.mkdir()
        runner = CliRunner()
        with patch.object(Path, "iterdir", side_effect=PermissionError("denied")):
            result = runner.invoke(app, ["check", str(d)])
        assert result.exit_code == 2
        assert "Cannot read directory" in result.output


# ---------------------------------------------------------------------------
# #96: Cached import_reverse_map and memoized _resolve_base_type
# ---------------------------------------------------------------------------


class TestLintMemoization:
    def test_resolve_base_type_memoizes_and_caches_imports(self) -> None:
        mod = MibModule(
            name="M",
            language="SMIv2",
            imports={"SNMPv2-SMI": ["Integer32"]},
            types={"MyInt": MibType(name="MyInt", base_type="Integer32")},
        )
        memo: dict[tuple[str, str], bool] = {}
        import_maps: dict[str, dict[str, str]] = {}
        assert _resolve_base_type(
            "MyInt", mod, {"M": mod}, set(), memo=memo, import_maps=import_maps
        )
        assert memo.get(("M", "MyInt")) is True

        with patch.object(MibModule, "import_reverse_map", wraps=mod.import_reverse_map) as spy:
            _run_reference_checks([mod], {"M": mod})
            assert spy.call_count == 1


# ---------------------------------------------------------------------------
# #97: FileReader pre-resolved roots & ZipReader single-open
# ---------------------------------------------------------------------------


class TestReaderOptimizations:
    def test_filereader_preresolves_roots(self, tmp_path: Path) -> None:
        reader = FileReader(tmp_path)
        assert reader._resolved_dirs == [tmp_path.resolve()]

    def test_zipreader_single_open_on_cache_miss(self, tmp_path: Path) -> None:
        zp = tmp_path / "mibs.zip"
        with zipfile.ZipFile(zp, "w") as zf:
            zf.writestr("DEMO.mib", "DEMO-MIB DEFINITIONS ::= BEGIN END\n")

        open_count = 0
        real_zip = zipfile.ZipFile

        def counting_zip(*args, **kwargs):
            nonlocal open_count
            open_count += 1
            return real_zip(*args, **kwargs)

        reader = ZipReader(zp)
        with patch("trishul_smi.reader.zipreader.zipfile.ZipFile", side_effect=counting_zip):
            text = asyncio.run(reader.fetch("DEMO"))

        assert "DEMO-MIB" in text
        assert open_count == 1


# ---------------------------------------------------------------------------
# #98: orjson watch loader, compact JSON, dataclass slots=True
# ---------------------------------------------------------------------------


class TestPerfIncrementalOptimizations:
    def test_watch_imports_from_json_uses_orjson_and_fallback(self, tmp_path: Path) -> None:
        p = tmp_path / "A.json"
        p.write_text(json.dumps({"imports": {"SNMPv2-SMI": ["Integer32"]}}), encoding="utf-8")
        assert _imports_from_json(tmp_path, "A") == {"SNMPv2-SMI"}
        with patch.dict(sys.modules, {"orjson": None}):
            assert _imports_from_json(tmp_path, "A") == {"SNMPv2-SMI"}

    def test_json_formatter_compact_mode(self) -> None:
        mod = MibModule(
            name="COMPACT-MIB",
            language="SMIv2",
            objects={
                "obj": MibObject(
                    name="obj",
                    oid="1.3.6.1.2.1.1.1",
                    oid_path=[1, 3, 6, 1, 2, 1, 1, 1],
                )
            },
        )
        meta = make_json_artifact_metadata(reproducible=True)
        pretty = JsonFormatter(artifact_metadata=meta).format(mod)
        compact = JsonFormatter(artifact_metadata=meta, compact=True).format(mod)
        assert b"\n" not in compact
        assert len(compact) < len(pretty)
        assert json.loads(compact) == json.loads(pretty)

    def test_model_dataclasses_have_slots(self) -> None:
        for cls in (MibModule, MibObject, MibType, CompileResult):
            assert "__slots__" in cls.__dict__
        instances = (
            MibType(name="MyType", base_type="Integer32"),
            MibObject(name="myObj", oid="1.3.6.1", oid_path=[1, 3, 6, 1]),
            MibModule(name="MY-MIB", language="SMIv2"),
            CompileResult(name="MY-MIB", status="compiled", output_paths=[]),
        )
        for inst in instances:
            assert pickle.loads(pickle.dumps(inst)) == inst
