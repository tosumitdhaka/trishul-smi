"""Regression for issue #80: import cycles need not be numeric OID cycles."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from trishul_smi.compiler import MibCompiler
from trishul_smi.config import CompilerConfig
from trishul_smi.lint import CheckId, lint_modules
from trishul_smi.output.json_bundle import OID_INDEX_FILENAME
from trishul_smi.parser.smi_parser import SmiParser
from trishul_smi.reader.localfile import FileReader
from trishul_smi.resolver.cache import MibCache
from trishul_smi.resolver.resolver import MibResolver


@pytest.mark.parametrize(
    ("a_name", "b_name", "b_requested"),
    [
        ("A-MIB", "B-MIB", "B-MIB"),
        ("Z-MIB", "A-MIB", "A-MIB"),
        ("A-MIB", "Z-MIB", "B-ALIAS"),
    ],
)
@pytest.mark.parametrize("permissive", [False, True])
@pytest.mark.asyncio
async def test_resolvable_oid_chain_in_import_cycle(
    tmp_path: Path, a_name: str, b_name: str, b_requested: str, permissive: bool
):
    mibs = tmp_path / "mibs"
    mibs.mkdir()
    # The imports are circular but most OID arcs are not. Resolving the chain
    # needs propagation A -> B -> A -> B -> A before downstream compilation.
    texts = {
        a_name: f"""
{a_name} DEFINITIONS ::= BEGIN
IMPORTS bRoot, bMid, bLoop, absent FROM {b_requested} ;
aRoot OBJECT IDENTIFIER ::= {{ enterprises 5000 }}
aLeaf OBJECT IDENTIFIER ::= {{ bRoot 7 }}
aChild OBJECT IDENTIFIER ::= {{ aLeaf 9 }}
aTail OBJECT IDENTIFIER ::= {{ bMid 5 }}
aLoop OBJECT IDENTIFIER ::= {{ bLoop 4 }}
aMissing OBJECT IDENTIFIER ::= {{ absent 8 }}
END
""",
        b_requested: f"""
{b_name} DEFINITIONS ::= BEGIN
IMPORTS aRoot, aChild, aLoop FROM {a_name} ;
bRoot OBJECT IDENTIFIER ::= {{ aRoot 1 }}
bMid OBJECT IDENTIFIER ::= {{ aChild 2 }}
bLoop OBJECT IDENTIFIER ::= {{ aLoop 5 }}
END
""",
        # The unrelated module is compiled before both SCC members. Neither
        # its duplicate bRoot nor its absent symbol may satisfy A's import.
        "OTHER-MIB": """
OTHER-MIB DEFINITIONS ::= BEGIN
bRoot OBJECT IDENTIFIER ::= { enterprises 6000 }
absent OBJECT IDENTIFIER ::= { enterprises 6001 }
END
""",
        # A second, independent SCC sorted after DOWNSTREAM-MIB. Treating
        # all flat cycle_members as one component would repair A too late.
        "ZZ1-MIB": """
ZZ1-MIB DEFINITIONS ::= BEGIN
IMPORTS zzRoot FROM ZZ2-MIB ;
zzLeaf OBJECT IDENTIFIER ::= { zzRoot 11 }
END
""",
        "ZZ2-MIB": """
ZZ2-MIB DEFINITIONS ::= BEGIN
IMPORTS zzLeaf FROM ZZ1-MIB ;
zzRoot OBJECT IDENTIFIER ::= { enterprises 7000 }
END
""",
        "DOWNSTREAM-MIB": f"""
DOWNSTREAM-MIB DEFINITIONS ::= BEGIN
IMPORTS aTail FROM {a_name} ;
downstream OBJECT IDENTIFIER ::= {{ aTail 3 }}
END
""",
    }
    for name, text in texts.items():
        (mibs / f"{name}.mib").write_text(text, encoding="utf-8")

    root = "1.3.6.1.4.1.5000"
    expected = {
        a_name: {
            "aRoot": root,
            "aLeaf": root + ".1.7",
            "aChild": root + ".1.7.9",
            "aTail": root + ".1.7.9.2.5",
        },
        b_name: {"bRoot": root + ".1", "bMid": root + ".1.7.9.2"},
        "DOWNSTREAM-MIB": {"downstream": root + ".1.7.9.2.5.3"},
        "ZZ1-MIB": {"zzLeaf": "1.3.6.1.4.1.7000.11"},
        "ZZ2-MIB": {"zzRoot": "1.3.6.1.4.1.7000"},
        "OTHER-MIB": {
            "bRoot": "1.3.6.1.4.1.6000",
            "absent": "1.3.6.1.4.1.6001",
        },
    }
    unresolved = {a_name: {"aLoop", "aMissing"}, b_name: {"bLoop"}}
    cold_artifacts: dict[str, bytes] = {}
    for phase in ("cold", "warm", "offline"):
        if phase == "offline":
            for file in mibs.iterdir():
                file.unlink()
        out = tmp_path / phase
        config = CompilerConfig(
            output_dir=out,
            cache_dir=tmp_path / "cache",
            emit_oid_index=True,
            reproducible=True,
            permissive=permissive,
        )
        compiler = MibCompiler(config).add_reader(FileReader(str(mibs)))
        results = await compiler.compile("DOWNSTREAM-MIB", "OTHER-MIB", "ZZ1-MIB")
        result_by_name = {result.name: result for result in results}
        assert set(result_by_name) == set(expected)
        assert all(
            result.status == ("compiled" if phase == "cold" else "cached") for result in results
        )
        for name in (a_name, b_name, "ZZ1-MIB", "ZZ2-MIB"):
            assert any(
                "Circular import dependency" in warning for warning in result_by_name[name].warnings
            )
        for name in ("DOWNSTREAM-MIB", "OTHER-MIB"):
            assert not any(
                "Circular import dependency" in warning for warning in result_by_name[name].warnings
            )
        # The disk cache must retain pristine parse state rather than the
        # resolved OID or transient circular-import/offline diagnostics.
        cached = MibCache(tmp_path / "cache", config.cache_ttl_days).get(
            a_name, allow_permissive=permissive
        )
        assert cached is not None
        assert cached.objects["aLeaf"].oid_parent == "bRoot"
        assert cached.objects["aLeaf"].oid_path == [7]
        assert not cached.warnings
        if phase == "offline":
            assert all(
                any("source unavailable" in warning for warning in result.warnings)
                for result in results
            )
        oid_index = json.loads((out / OID_INDEX_FILENAME).read_bytes())["oids"]
        for name, objects in expected.items():
            module_objects = json.loads((out / f"{name}.json").read_bytes())["objects"]
            for obj, oid in objects.items():
                assert module_objects[obj].get("oid") == oid, (phase, name, obj)
                assert module_objects[obj]["oid_path"] == [int(arc) for arc in oid.split(".")]
                assert (oid_index[oid]["module"], oid_index[oid]["object"]) == (name, obj)
            for obj in unresolved.get(name, ()):
                assert "oid" not in module_objects[obj]
                assert not any(
                    (entry["module"], entry["object"]) == (name, obj)
                    for entry in oid_index.values()
                )
        artifacts = {file.name: file.read_bytes() for file in out.iterdir()}
        if phase == "cold":
            cold_artifacts = artifacts
        else:
            assert artifacts == cold_artifacts


@pytest.mark.asyncio
async def test_lint_matches_compiler_on_resolvable_import_cycle(tmp_path: Path):
    (tmp_path / "A-MIB.mib").write_text(
        """
A-MIB DEFINITIONS ::= BEGIN
IMPORTS bRoot FROM B-MIB ;
aLeaf OBJECT IDENTIFIER ::= { bRoot 7 }
END
""",
        encoding="utf-8",
    )
    (tmp_path / "B-MIB.mib").write_text(
        """
B-MIB DEFINITIONS ::= BEGIN
IMPORTS aLeaf FROM A-MIB ;
bRoot OBJECT IDENTIFIER ::= { enterprises 5002 }
END
""",
        encoding="utf-8",
    )
    result = await MibResolver(FileReader(str(tmp_path)), SmiParser()).resolve(["A-MIB"])
    findings = lint_modules(result.modules, select={CheckId.UNRESOLVABLE_OID})
    assert not findings
    # A second pass over the same in-memory modules must be idempotent.
    assert not lint_modules(result.modules, select={CheckId.UNRESOLVABLE_OID})
    assert result.modules[0].objects["aLeaf"].oid_path == [1, 3, 6, 1, 4, 1, 5002, 7]


@pytest.mark.parametrize("conflicting_declared_alias", [False, True])
@pytest.mark.asyncio
async def test_cycle_uses_authoritative_alias_after_declared_name_collision(
    tmp_path: Path, conflicting_declared_alias: bool
):
    mibs = tmp_path / "mibs"
    mibs.mkdir()
    texts = {
        "A-MIB": """
A-MIB DEFINITIONS ::= BEGIN
IMPORTS bRoot FROM B1 ;
aLeaf OBJECT IDENTIFIER ::= { bRoot 7 }
END
""",
        # Both requested files declare B-MIB. B2 is fetched later in the
        # sorted wave and wins; the resolver still records B1 -> B-MIB.
        "B1": """
B-MIB DEFINITIONS ::= BEGIN
bRoot OBJECT IDENTIFIER ::= { enterprises 9000 }
END
""",
        "B2": """
B-MIB DEFINITIONS ::= BEGIN
IMPORTS aLeaf FROM A-MIB ;
bRoot OBJECT IDENTIFIER ::= { enterprises 9001 }
bLinked OBJECT IDENTIFIER ::= { aLeaf 8 }
END
""",
        "D-MIB": """
D-MIB DEFINITIONS ::= BEGIN
IMPORTS aLeaf FROM A-MIB ;
dLeaf OBJECT IDENTIFIER ::= { aLeaf 9 }
END
""",
    }
    if conflicting_declared_alias:
        # A different file declares the name of the discarded alias. Its
        # root must not override the authoritative B1 -> B-MIB import edge.
        texts["C-FILE"] = """
B1 DEFINITIONS ::= BEGIN
bRoot OBJECT IDENTIFIER ::= { enterprises 9002 }
END
"""
    for name, text in texts.items():
        (mibs / f"{name}.mib").write_text(text, encoding="utf-8")

    requests = list(texts)
    config = CompilerConfig(cache_dir=tmp_path / "cache", emit_oid_index=True, reproducible=True)
    reader = FileReader(str(mibs))
    resolver = MibResolver(reader, SmiParser())
    result = await resolver.resolve(requests)
    assert result.aliases["B1"] == result.aliases["B2"] == "B-MIB"
    assert result.cycle_members == ["A-MIB", "B-MIB"]
    by_name = {module.name: module for module in result.modules}
    assert by_name["B-MIB"].aliases == {"B2": "B-MIB"}
    cold_artifacts: dict[str, bytes] = {}
    root = "1.3.6.1.4.1.9001"
    for phase in ("cold", "warm", "offline"):
        if phase == "offline":
            for file in mibs.iterdir():
                file.unlink()
        config.output_dir = tmp_path / phase
        results = await MibCompiler(config).add_reader(reader).compile(*requests)
        assert all(
            result.status == ("compiled" if phase == "cold" else "cached") for result in results
        )
        assert any(
            "Module name collision" in warning
            for result in results
            if result.name == "B-MIB"
            for warning in result.warnings
        )
        index = json.loads((config.output_dir / OID_INDEX_FILENAME).read_bytes())["oids"]
        for name, obj, oid in (
            ("B-MIB", "bRoot", root),
            ("A-MIB", "aLeaf", root + ".7"),
            ("B-MIB", "bLinked", root + ".7.8"),
            ("D-MIB", "dLeaf", root + ".7.9"),
        ):
            objects = json.loads((config.output_dir / f"{name}.json").read_bytes())["objects"]
            assert objects[obj].get("oid") == oid
            assert (index[oid]["module"], index[oid]["object"]) == (name, obj)
        artifacts = {file.name: file.read_bytes() for file in config.output_dir.iterdir()}
        if phase == "cold":
            cold_artifacts = artifacts
        else:
            assert artifacts == cold_artifacts

    assert not lint_modules(
        result.modules, aliases=result.aliases, select={CheckId.UNRESOLVABLE_OID}
    )
    assert by_name["A-MIB"].objects["aLeaf"].oid == root + ".7"


@pytest.mark.asyncio
async def test_explicitly_fetched_base_provider_within_cycle(tmp_path: Path):
    texts = {
        "A-MIB": """
A-MIB DEFINITIONS ::= BEGIN
IMPORTS bRoot, bLoop, enterprises FROM SNMPv2-SMI ;
aLeaf OBJECT IDENTIFIER ::= { bRoot 7 }
aLoop OBJECT IDENTIFIER ::= { bLoop 2 }
aBaseFallback OBJECT IDENTIFIER ::= { enterprises 10 }
END
""",
        "SNMPv2-SMI": """
SNMPv2-SMI DEFINITIONS ::= BEGIN
IMPORTS aLeaf, aLoop FROM A-MIB ;
bRoot OBJECT IDENTIFIER ::= { enterprises 9003 }
bLinked OBJECT IDENTIFIER ::= { aLeaf 8 }
bLoop OBJECT IDENTIFIER ::= { aLoop 3 }
END
""",
        "OTHER-MIB": """
OTHER-MIB DEFINITIONS ::= BEGIN
bRoot OBJECT IDENTIFIER ::= { enterprises 9004 }
bLoop OBJECT IDENTIFIER ::= { enterprises 9005 }
END
""",
    }
    for name, text in texts.items():
        (tmp_path / f"{name}.mib").write_text(text, encoding="utf-8")

    config = CompilerConfig(output_dir=tmp_path / "out", cache_dir=None, emit_oid_index=True)
    reader = FileReader(str(tmp_path))
    results = await MibCompiler(config).add_reader(reader).compile(*texts)
    assert all(result.status == "compiled" for result in results)
    a_objects = json.loads((config.output_dir / "A-MIB.json").read_bytes())["objects"]
    b_objects = json.loads((config.output_dir / "SNMPv2-SMI.json").read_bytes())["objects"]
    index = json.loads((config.output_dir / OID_INDEX_FILENAME).read_bytes())["oids"]
    root = "1.3.6.1.4.1.9003"
    # Do not let a previously visited unrelated provider seed the explicitly
    # fetched SCC member's not-yet-resolved declaration.
    assert a_objects["aLeaf"].get("oid") == root + ".7"
    assert b_objects["bLinked"].get("oid") == root + ".7.8"
    assert index[root + ".7"]["module"] == "A-MIB"
    assert "oid" not in a_objects["aLoop"]
    assert "oid" not in b_objects["bLoop"]
    # A built-in base symbol absent from the fetched module retains the
    # ordinary fallback behavior.
    assert a_objects["aBaseFallback"]["oid"] == "1.3.6.1.4.1.10"
    result = await MibResolver(reader, SmiParser()).resolve(list(texts))
    findings = lint_modules(result.modules, select={CheckId.UNRESOLVABLE_OID})
    assert {finding.symbol for finding in findings} == {"aLoop", "bLoop"}
