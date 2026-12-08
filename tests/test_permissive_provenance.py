"""Tests for permissive compile provenance metadata in JSON IR and manifest.json (issue #72)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.helpers import MockReader
from trishul_smi.compiler import MibCompiler
from trishul_smi.config import CompilerConfig
from trishul_smi.output.json_bundle import MANIFEST_FILENAME

CLEAN_MIB = """\
CLEAN-MIB DEFINITIONS ::= BEGIN
IMPORTS
    OBJECT-TYPE, Integer32, enterprises
        FROM SNMPv2-SMI;

cleanRoot OBJECT IDENTIFIER ::= { enterprises 99901 }

cleanScalar OBJECT-TYPE
    SYNTAX      Integer32
    MAX-ACCESS  read-only
    STATUS      current
    DESCRIPTION "A clean strict MIB."
    ::= { cleanRoot 1 }
END
"""

PERMISSIVE_MIB = """\
VENDOR-PROV-MIB DEFINITIONS ::= BEGIN
IMPORTS
    OBJECT-TYPE, enterprises
        FROM SNMPv2-SMI;

vendorRoot OBJECT IDENTIFIER ::= { enterprises 99902 }

vendorState OBJECT-TYPE
    SYNTAX      INTEGER { Active(1), Standby(2) }
    MAX-ACCESS  read-only
    STATUS      current
    DESCRIPTION "Uppercase enum labels accepted only in permissive mode."
    ::= { vendorRoot 1 }
END
"""


class TestPermissiveProvenance:
    """Verify strict byte-identity and permissive provenance in JSON IR + manifest.json."""

    @pytest.mark.asyncio
    async def test_strict_compile_omits_provenance_and_stays_byte_identical(
        self, tmp_path: Path
    ) -> None:
        out_dir = tmp_path / "strict_out"
        cfg = CompilerConfig(
            output_dir=out_dir,
            cache_dir=None,
            emit_manifest=True,
            reproducible=True,
            permissive=False,
        )
        compiler = MibCompiler(cfg).add_reader(MockReader({"CLEAN-MIB": CLEAN_MIB}))
        results = await compiler.compile("CLEAN-MIB")
        assert all(r.status == "compiled" for r in results)

        mod_json = json.loads((out_dir / "CLEAN-MIB.json").read_text(encoding="utf-8"))
        assert "compile_mode" not in mod_json
        assert "warnings" not in mod_json

        manifest = json.loads((out_dir / MANIFEST_FILENAME).read_text(encoding="utf-8"))
        assert manifest["modules"] == [{"module": "CLEAN-MIB", "file": "CLEAN-MIB.json"}]

    @pytest.mark.asyncio
    async def test_permissive_cold_and_warm_cache_and_reproducible_determinism(
        self, tmp_path: Path
    ) -> None:
        cache_dir = tmp_path / "cache"
        cold_out = tmp_path / "cold"
        warm_out = tmp_path / "warm"

        sources = {"CLEAN-MIB": CLEAN_MIB, "VENDOR-PROV-MIB": PERMISSIVE_MIB}

        # Cold permissive compile
        cfg_cold = CompilerConfig(
            output_dir=cold_out,
            cache_dir=cache_dir,
            emit_manifest=True,
            reproducible=True,
            permissive=True,
        )
        cold_results = await (
            MibCompiler(cfg_cold)
            .add_reader(MockReader(sources))
            .compile("CLEAN-MIB", "VENDOR-PROV-MIB")
        )
        assert {r.name: r.status for r in cold_results} == {
            "CLEAN-MIB": "compiled",
            "VENDOR-PROV-MIB": "compiled",
        }

        # Warm-cache permissive compile
        cfg_warm = CompilerConfig(
            output_dir=warm_out,
            cache_dir=cache_dir,
            emit_manifest=True,
            reproducible=True,
            permissive=True,
        )
        warm_results = await (
            MibCompiler(cfg_warm)
            .add_reader(MockReader(sources))
            .compile("CLEAN-MIB", "VENDOR-PROV-MIB")
        )
        assert {r.name: r.status for r in warm_results} == {
            "CLEAN-MIB": "cached",
            "VENDOR-PROV-MIB": "cached",
        }

        # Byte-identical across cold and warm-cache reproducible compiles
        for filename in ("CLEAN-MIB.json", "VENDOR-PROV-MIB.json", MANIFEST_FILENAME):
            assert (cold_out / filename).read_bytes() == (warm_out / filename).read_bytes()

        # Clean module in permissive mode: compile_mode present, empty warnings omitted
        clean_data = json.loads((cold_out / "CLEAN-MIB.json").read_text(encoding="utf-8"))
        assert clean_data["compile_mode"] == "permissive"
        assert "warnings" not in clean_data

        # Warned module in permissive mode: full untruncated parser warnings present
        vendor_data = json.loads((cold_out / "VENDOR-PROV-MIB.json").read_text(encoding="utf-8"))
        assert vendor_data["compile_mode"] == "permissive"
        assert isinstance(vendor_data["warnings"], list)
        assert len(vendor_data["warnings"]) == 2
        assert any("Active" in w for w in vendor_data["warnings"])
        assert any("Standby" in w for w in vendor_data["warnings"])

        # manifest.json carries lightweight compile_mode + warning_count summary
        manifest = json.loads((cold_out / MANIFEST_FILENAME).read_text(encoding="utf-8"))
        assert manifest["modules"] == [
            {
                "module": "CLEAN-MIB",
                "file": "CLEAN-MIB.json",
                "compile_mode": "permissive",
                "warning_count": 0,
            },
            {
                "module": "VENDOR-PROV-MIB",
                "file": "VENDOR-PROV-MIB.json",
                "compile_mode": "permissive",
                "warning_count": 2,
            },
        ]

    @pytest.mark.asyncio
    async def test_transient_resolver_warnings_do_not_leak_into_json_or_manifest(
        self, tmp_path: Path
    ) -> None:
        cache_dir = tmp_path / "cache"
        seed_out = tmp_path / "seed"
        offline_out = tmp_path / "offline"
        alias_out = tmp_path / "alias"

        # 1. Seed permissive cache for CLEAN-MIB (0 warnings) and VENDOR-PROV-MIB (2 warnings)
        cfg_seed = CompilerConfig(
            output_dir=seed_out,
            cache_dir=cache_dir,
            emit_manifest=True,
            reproducible=True,
            permissive=True,
        )
        await (
            MibCompiler(cfg_seed)
            .add_reader(MockReader({"CLEAN-MIB": CLEAN_MIB, "VENDOR-PROV-MIB": PERMISSIVE_MIB}))
            .compile("CLEAN-MIB", "VENDOR-PROV-MIB")
        )

        # 2. Offline-cache fallback (triggers "serving cached ...; source unavailable")
        cfg_offline = CompilerConfig(
            output_dir=offline_out,
            cache_dir=cache_dir,
            emit_manifest=True,
            reproducible=True,
            permissive=True,
        )
        offline_results = await (
            MibCompiler(cfg_offline)
            .add_reader(MockReader({}))
            .compile("CLEAN-MIB", "VENDOR-PROV-MIB")
        )
        by_name = {r.name: r for r in offline_results}
        # Transient offline-cache notice MUST still surface on CompileResult.warnings
        assert any("source unavailable" in w for w in by_name["CLEAN-MIB"].warnings)
        assert any("source unavailable" in w for w in by_name["VENDOR-PROV-MIB"].warnings)

        # But emitted JSON and manifest.json must NOT contain the transient notice
        clean_offline = json.loads((offline_out / "CLEAN-MIB.json").read_text(encoding="utf-8"))
        assert clean_offline["compile_mode"] == "permissive"
        assert "warnings" not in clean_offline

        vendor_offline = json.loads(
            (offline_out / "VENDOR-PROV-MIB.json").read_text(encoding="utf-8")
        )
        assert vendor_offline["compile_mode"] == "permissive"
        assert len(vendor_offline["warnings"]) == 2
        assert all("source unavailable" not in w for w in vendor_offline["warnings"])

        # Offline fallback JSON and manifest must remain byte-identical to seeded run
        assert (offline_out / "CLEAN-MIB.json").read_bytes() == (
            seed_out / "CLEAN-MIB.json"
        ).read_bytes()
        assert (offline_out / "VENDOR-PROV-MIB.json").read_bytes() == (
            seed_out / "VENDOR-PROV-MIB.json"
        ).read_bytes()
        assert (offline_out / MANIFEST_FILENAME).read_bytes() == (
            seed_out / MANIFEST_FILENAME
        ).read_bytes()

        # 3. Alias mismatch notice ("Module requested as ... declares itself as ...")
        cfg_alias = CompilerConfig(
            output_dir=alias_out,
            cache_dir=None,
            emit_manifest=True,
            reproducible=True,
            permissive=True,
        )
        alias_results = await (
            MibCompiler(cfg_alias)
            .add_reader(MockReader({"ALIAS-FILE": CLEAN_MIB}))
            .compile("ALIAS-FILE")
        )
        assert any("ALIAS-FILE" in w for w in alias_results[0].warnings)
        clean_alias = json.loads((alias_out / "CLEAN-MIB.json").read_text(encoding="utf-8"))
        assert clean_alias["compile_mode"] == "permissive"
        assert "warnings" not in clean_alias
        manifest_alias = json.loads((alias_out / MANIFEST_FILENAME).read_text(encoding="utf-8"))
        assert manifest_alias["modules"] == [
            {
                "module": "CLEAN-MIB",
                "file": "CLEAN-MIB.json",
                "compile_mode": "permissive",
                "warning_count": 0,
            }
        ]
