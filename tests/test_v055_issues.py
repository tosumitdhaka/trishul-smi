"""Regression tests for v0.5.5 PR 1 — Issues #44, #45, and #42."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from trishul_smi.cli.main import _watch_async, app
from trishul_smi.compiler import MibCompiler
from trishul_smi.config import CompilerConfig
from trishul_smi.errors import CircularDependencyError, MibNotFoundError
from trishul_smi.models import CompileResult, MibModule, MibObject, MibType
from trishul_smi.output.json_bundle import OID_INDEX_FILENAME
from trishul_smi.output.json_fmt import JsonFormatter
from trishul_smi.parser.smi_parser import SmiParser
from trishul_smi.reader.base import AbstractReader
from trishul_smi.resolver.cache import MibCache
from trishul_smi.resolver.dependency import topological_sort, topological_sort_with_cycles
from trishul_smi.resolver.resolver import MibResolver, _source_fingerprint, source_fingerprint

runner = CliRunner()


class _DictReader(AbstractReader):
    """In-memory reader keyed by requested MIB name."""

    def __init__(self, mibs: dict[str, str]) -> None:
        self._mibs = mibs

    async def fetch(self, mib_name: str) -> str:
        if mib_name not in self._mibs:
            raise MibNotFoundError(mib_name)
        return self._mibs[mib_name]


# ---------------------------------------------------------------------------
# Issue #44 — Thread TC enums onto TC-typed OBJECT-TYPEs in JSON IR
# ---------------------------------------------------------------------------

IANA_IF_TYPE_MIB = """
IANAifType-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY
        FROM SNMPv2-SMI
    TEXTUAL-CONVENTION
        FROM SNMPv2-TC;

ianaifType MODULE-IDENTITY
    LAST-UPDATED "202001010000Z"
    ORGANIZATION "IANA"
    CONTACT-INFO "iana@iana.org"
    DESCRIPTION "IANA ifType TC."
    ::= { mib-2 30 }

IANAifType ::= TEXTUAL-CONVENTION
    STATUS current
    DESCRIPTION "Interface type."
    SYNTAX INTEGER {
        other(1),
        ethernetCsmacd(6),
        softwareLoopback(24)
    }
END
"""

MINI_IF_MIB = """
MINI-IF-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY, OBJECT-TYPE, Integer32
        FROM SNMPv2-SMI
    TEXTUAL-CONVENTION
        FROM SNMPv2-TC
    IANAifType
        FROM IANAifType-MIB;

miniIfMIB MODULE-IDENTITY
    LAST-UPDATED "202001010000Z"
    ORGANIZATION "Test"
    CONTACT-INFO "test@example.com"
    DESCRIPTION "Mini IF-MIB."
    ::= { mib-2 999 }

LocalAdminState ::= TEXTUAL-CONVENTION
    STATUS current
    DESCRIPTION "Local TC with enums."
    SYNTAX INTEGER {
        enabled(1),
        disabled(2)
    }

ChainedState ::= TEXTUAL-CONVENTION
    STATUS current
    DESCRIPTION "Chained TC pointing to LocalAdminState."
    SYNTAX LocalAdminState

NonEnumText ::= TEXTUAL-CONVENTION
    STATUS current
    DESCRIPTION "Non-enum TC."
    SYNTAX OCTET STRING (SIZE (0..64))

ifType OBJECT-TYPE
    SYNTAX IANAifType
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Interface type column."
    ::= { miniIfMIB 1 }

ifLocalState OBJECT-TYPE
    SYNTAX LocalAdminState
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Same-module TC column."
    ::= { miniIfMIB 2 }

ifChainedState OBJECT-TYPE
    SYNTAX ChainedState
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Chained TC column."
    ::= { miniIfMIB 3 }

ifOperStatus OBJECT-TYPE
    SYNTAX INTEGER {
        up(1),
        down(2)
    }
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Inline enum column."
    ::= { miniIfMIB 4 }

ifDescr OBJECT-TYPE
    SYNTAX NonEnumText
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Non-enum TC column."
    ::= { miniIfMIB 5 }
END
"""


class TestIssue44TcEnums:
    """Issue #44: TC-typed OBJECT-TYPEs inherit their TC's enum map in JSON IR."""

    def test_same_module_tc_enum_standalone_formatter(self) -> None:
        """Standalone JsonFormatter().format(module) resolves same-module and chained TCs."""
        mod = SmiParser().parse(MINI_IF_MIB)
        data = json.loads(JsonFormatter().format(mod))

        assert data["objects"]["ifLocalState"]["enums"] == {"enabled": 1, "disabled": 2}
        assert data["objects"]["ifChainedState"]["enums"] == {"enabled": 1, "disabled": 2}
        assert data["objects"]["ifOperStatus"]["enums"] == {"up": 1, "down": 2}
        assert "enums" not in data["objects"]["ifDescr"]
        # Cross-module TC without closure stays gracefully omitted in standalone mode.
        assert "enums" not in data["objects"]["ifType"]

    @pytest.mark.asyncio
    async def test_cross_module_tc_enum_via_compiler_and_oid_index(self, tmp_path: Path) -> None:
        """MibCompiler.compile() threads imported TC enums and keeps oid_index intact."""
        config = CompilerConfig(
            output_dir=tmp_path / "out",
            cache_dir=None,
            formats=["json"],
            emit_oid_index=True,
        )
        compiler = MibCompiler(config).add_reader(
            _DictReader({"MINI-IF-MIB": MINI_IF_MIB, "IANAifType-MIB": IANA_IF_TYPE_MIB})
        )
        results = await compiler.compile("MINI-IF-MIB")
        assert all(r.status == "compiled" for r in results)

        if_json = json.loads((tmp_path / "out" / "MINI-IF-MIB.json").read_bytes())
        assert if_json["objects"]["ifType"]["enums"] == {
            "other": 1,
            "ethernetCsmacd": 6,
            "softwareLoopback": 24,
        }
        assert if_json["objects"]["ifLocalState"]["enums"] == {"enabled": 1, "disabled": 2}
        assert if_json["objects"]["ifChainedState"]["enums"] == {"enabled": 1, "disabled": 2}
        assert if_json["objects"]["ifOperStatus"]["enums"] == {"up": 1, "down": 2}
        assert "enums" not in if_json["objects"]["ifDescr"]

        oid_index = json.loads((tmp_path / "out" / OID_INDEX_FILENAME).read_bytes())
        assert "1.3.6.1.2.1.999.1" in oid_index["oids"]
        assert oid_index["oids"]["1.3.6.1.2.1.999.1"]["object"] == "ifType"

    def test_inline_enum_takes_precedence_over_tc_enum(self) -> None:
        """If an OBJECT-TYPE defines its own inline enums, do not overwrite them with TC enums."""
        mod = MibModule(
            name="PRECEDENCE-MIB",
            language="SMIv2",
            types={
                "StatusTC": MibType(
                    name="StatusTC",
                    base_type="INTEGER",
                    constraints={"kind": "enum", "data": [["tcUp", 1], ["tcDown", 2]]},
                    is_textual_convention=True,
                )
            },
            objects={
                "statusObj": MibObject(
                    name="statusObj",
                    object_type="OBJECT-TYPE",
                    syntax="StatusTC",
                    constraints={"kind": "enum", "data": [["inlineOnly", 9]]},
                    oid="1.3.6.1.99.1",
                    oid_path=[1, 3, 6, 1, 99, 1],
                )
            },
        )
        data = json.loads(JsonFormatter().format(mod))
        assert data["objects"]["statusObj"]["enums"] == {"inlineOnly": 9}

    def test_chained_cross_module_tc_and_cycle_safety(self) -> None:
        """Chained cross-module TCs resolve enums, while cyclic TCs terminate safely."""
        mod_c = MibModule(
            name="MOD-C",
            language="SMIv2",
            types={
                "LeafEnum": MibType(
                    name="LeafEnum",
                    base_type="INTEGER",
                    constraints={"kind": "enum", "data": [["alpha", 1], ["beta", 2]]},
                    is_textual_convention=True,
                ),
            },
        )
        mod_b = MibModule(
            name="MOD-B",
            language="SMIv2",
            imports={"MOD-C": ["LeafEnum"]},
            types={
                "MidTC": MibType(
                    name="MidTC",
                    base_type="LeafEnum",
                    is_textual_convention=True,
                ),
                "CycleB": MibType(
                    name="CycleB",
                    base_type="CycleA",
                    is_textual_convention=True,
                ),
            },
        )
        mod_b.imports["MOD-A"] = ["CycleA"]
        mod_a = MibModule(
            name="MOD-A",
            language="SMIv2",
            imports={"MOD-B": ["MidTC", "CycleB"]},
            types={
                "TopTC": MibType(
                    name="TopTC",
                    base_type="MidTC",
                    is_textual_convention=True,
                ),
                "CycleA": MibType(
                    name="CycleA",
                    base_type="CycleB",
                    is_textual_convention=True,
                ),
            },
            objects={
                "chainedObj": MibObject(
                    name="chainedObj",
                    object_type="OBJECT-TYPE",
                    syntax="TopTC",
                    oid="1.3.6.1.50.1",
                    oid_path=[1, 3, 6, 1, 50, 1],
                ),
                "cyclicObj": MibObject(
                    name="cyclicObj",
                    object_type="OBJECT-TYPE",
                    syntax="CycleA",
                    oid="1.3.6.1.50.2",
                    oid_path=[1, 3, 6, 1, 50, 2],
                ),
                "tableObj": MibObject(
                    name="tableObj",
                    object_type="OBJECT-TYPE",
                    syntax="SEQUENCE OF SomeEntry",
                    oid="1.3.6.1.50.3",
                    oid_path=[1, 3, 6, 1, 50, 3],
                ),
            },
        )
        modules_by_name = {"MOD-A": mod_a, "MOD-B": mod_b, "MOD-C": mod_c}
        data = json.loads(JsonFormatter(modules_by_name=modules_by_name).format(mod_a))
        assert data["objects"]["chainedObj"]["enums"] == {"alpha": 1, "beta": 2}
        assert "enums" not in data["objects"]["cyclicObj"]
        assert "enums" not in data["objects"]["tableObj"]

    @pytest.mark.asyncio
    async def test_aliased_tc_provider_module_resolves_enums(self, tmp_path: Path) -> None:
        """Misnamed TC provider file (requested != declared) still threads TC enums."""
        aliased_consumer = MINI_IF_MIB.replace("FROM IANAifType-MIB", "FROM IANA-ALIAS")
        config = CompilerConfig(output_dir=tmp_path / "out", cache_dir=None, formats=["json"])
        compiler = MibCompiler(config).add_reader(
            _DictReader({"MINI-IF-MIB": aliased_consumer, "IANA-ALIAS": IANA_IF_TYPE_MIB})
        )
        results = await compiler.compile("MINI-IF-MIB")
        assert all(r.status == "compiled" for r in results)

        if_json = json.loads((tmp_path / "out" / "MINI-IF-MIB.json").read_bytes())
        assert if_json["objects"]["ifType"]["enums"] == {
            "other": 1,
            "ethernetCsmacd": 6,
            "softwareLoopback": 24,
        }


# ---------------------------------------------------------------------------
# Issue #45 — Graceful circular-import handling
# ---------------------------------------------------------------------------

CYCLE_A_MIB = """
CYCLE-A-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY, OBJECT-TYPE, Integer32
        FROM SNMPv2-SMI
    cycleBRoot
        FROM CYCLE-B-MIB;

cycleAMIB MODULE-IDENTITY
    LAST-UPDATED "202001010000Z"
    ORGANIZATION "Test"
    CONTACT-INFO "test@example.com"
    DESCRIPTION "Cycle A."
    ::= { mib-2 910 }

cycleAObj OBJECT-TYPE
    SYNTAX Integer32
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Object in A."
    ::= { cycleAMIB 1 }
END
"""

CYCLE_B_MIB = """
CYCLE-B-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY, OBJECT-TYPE, Integer32
        FROM SNMPv2-SMI
    cycleAMIB
        FROM CYCLE-A-MIB;

cycleBRoot MODULE-IDENTITY
    LAST-UPDATED "202001010000Z"
    ORGANIZATION "Test"
    CONTACT-INFO "test@example.com"
    DESCRIPTION "Cycle B."
    ::= { mib-2 911 }

cycleBObj OBJECT-TYPE
    SYNTAX Integer32
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Object in B."
    ::= { cycleBRoot 1 }
END
"""

CLEAN_MIB = """
CLEAN-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY, OBJECT-TYPE, Integer32
        FROM SNMPv2-SMI;

cleanMIB MODULE-IDENTITY
    LAST-UPDATED "202001010000Z"
    ORGANIZATION "Test"
    CONTACT-INFO "test@example.com"
    DESCRIPTION "Independent acyclic MIB."
    ::= { mib-2 912 }

cleanObj OBJECT-TYPE
    SYNTAX Integer32
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Clean object."
    ::= { cleanMIB 1 }
END
"""


class TestIssue45CircularImports:
    """Issue #45: Circular imports warn and compile instead of aborting the entire run."""

    def test_topological_sort_with_cycles_separates_acyclic_cyclic_and_downstream(self) -> None:
        modules = {
            "BASE": MibModule(name="BASE", language="SMIv2"),
            "CYC-A": MibModule(
                name="CYC-A", language="SMIv2", imports={"BASE": ["x"], "CYC-B": ["y"]}
            ),
            "CYC-B": MibModule(name="CYC-B", language="SMIv2", imports={"CYC-A": ["z"]}),
            "DOWN": MibModule(name="DOWN", language="SMIv2", imports={"CYC-B": ["w"]}),
            "DOWN-2": MibModule(name="DOWN-2", language="SMIv2", imports={"DOWN": ["v"]}),
        }
        ordered, cycle_members = topological_sort_with_cycles(modules)
        assert cycle_members == ["CYC-A", "CYC-B"]
        assert ordered == ["BASE", "CYC-A", "CYC-B", "DOWN", "DOWN-2"]

        # Backwards-compatible topological_sort() still raises CircularDependencyError.
        with pytest.raises(CircularDependencyError):
            topological_sort(modules)

    def test_topological_sort_with_cycles_self_import(self) -> None:
        modules = {
            "SELF-MIB": MibModule(
                name="SELF-MIB", language="SMIv2", imports={"SELF-MIB": ["foo"]}
            ),
        }
        ordered, cycle_members = topological_sort_with_cycles(modules)
        assert ordered == ["SELF-MIB"]
        assert cycle_members == ["SELF-MIB"]

    @pytest.mark.asyncio
    async def test_compiler_compiles_cyclic_and_clean_mibs_with_warnings_only_on_cycle(
        self, tmp_path: Path
    ) -> None:
        cache_dir = tmp_path / "cache"
        config = CompilerConfig(
            output_dir=tmp_path / "out",
            cache_dir=cache_dir,
            formats=["json"],
        )
        reader = _DictReader(
            {
                "CYCLE-A-MIB": CYCLE_A_MIB,
                "CYCLE-B-MIB": CYCLE_B_MIB,
                "CLEAN-MIB": CLEAN_MIB,
            }
        )
        compiler = MibCompiler(config).add_reader(reader)
        results = await compiler.compile("CYCLE-A-MIB", "CLEAN-MIB")
        by_name = {r.name: r for r in results}

        assert set(by_name) == {"CYCLE-A-MIB", "CYCLE-B-MIB", "CLEAN-MIB"}
        assert all(r.status == "compiled" for r in results)

        expected_warning = "Circular import dependency involving: CYCLE-A-MIB, CYCLE-B-MIB"
        assert expected_warning in by_name["CYCLE-A-MIB"].warnings
        assert expected_warning in by_name["CYCLE-B-MIB"].warnings
        assert not any("Circular import dependency" in w for w in by_name["CLEAN-MIB"].warnings)

        # Every module produced valid JSON with resolved OIDs.
        a_json = json.loads((tmp_path / "out" / "CYCLE-A-MIB.json").read_bytes())
        b_json = json.loads((tmp_path / "out" / "CYCLE-B-MIB.json").read_bytes())
        c_json = json.loads((tmp_path / "out" / "CLEAN-MIB.json").read_bytes())
        assert a_json["objects"]["cycleAObj"]["oid"] == "1.3.6.1.2.1.910.1"
        assert b_json["objects"]["cycleBObj"]["oid"] == "1.3.6.1.2.1.911.1"
        assert c_json["objects"]["cleanObj"]["oid"] == "1.3.6.1.2.1.912.1"

        # Pristine cached module is NOT poisoned by run-specific cycle warnings.
        cache = MibCache(cache_dir)
        cached_a = cache.get("CYCLE-A-MIB", source_fingerprint(CYCLE_A_MIB))
        assert cached_a is not None
        assert not any("Circular import dependency" in w for w in cached_a.warnings)

    @pytest.mark.asyncio
    async def test_resolver_records_cycle_members_without_raising(self) -> None:
        reader = _DictReader({"CYCLE-A-MIB": CYCLE_A_MIB, "CYCLE-B-MIB": CYCLE_B_MIB})
        result = await MibResolver(reader, SmiParser()).resolve(["CYCLE-A-MIB"])
        assert result.ok
        assert result.cycle_members == ["CYCLE-A-MIB", "CYCLE-B-MIB"]
        assert [m.name for m in result.modules] == ["CYCLE-A-MIB", "CYCLE-B-MIB"]


# ---------------------------------------------------------------------------
# Issue #42 — Remaining deferred v0.5.3 follow-ups (m2, n3, release-checklist)
# ---------------------------------------------------------------------------


class TestIssue42Followups:
    """Issue #42: watch KeyboardInterrupt contract (m2), source_fingerprint (n3), checklist."""

    def test_watch_keyboard_interrupt_exits_1_when_tracked_module_failed(
        self, tmp_path: Path
    ) -> None:
        """m2: escaped KeyboardInterrupt with a failed tracked module must exit 1."""

        async def _fake_watch(*args: Any, **kwargs: Any) -> Any:
            latest = kwargs.get("latest_status")
            if isinstance(latest, dict):
                latest["BROKEN-MIB"] = "failed"
            raise KeyboardInterrupt

        with patch("trishul_smi.cli.main._watch_async", new=_fake_watch):
            result = runner.invoke(app, ["compile", "BROKEN-MIB", "-d", str(tmp_path), "--watch"])
        assert result.exit_code == 1
        assert "Interrupted" in result.output
        assert "outstanding failures" in result.output

    def test_watch_keyboard_interrupt_exits_1_when_tracked_module_stale(
        self, tmp_path: Path
    ) -> None:
        """m2: escaped KeyboardInterrupt with a stale tracked module must exit 1."""

        async def _fake_watch(*args: Any, **kwargs: Any) -> Any:
            latest = kwargs.get("latest_status")
            if isinstance(latest, dict):
                latest["DELETED-MIB"] = "stale"
            raise KeyboardInterrupt

        with patch("trishul_smi.cli.main._watch_async", new=_fake_watch):
            result = runner.invoke(app, ["compile", "DELETED-MIB", "-d", str(tmp_path), "--watch"])
        assert result.exit_code == 1
        assert "outstanding failures" in result.output

    def test_watch_keyboard_interrupt_exits_0_when_tracked_modules_healthy(
        self, tmp_path: Path
    ) -> None:
        """m2: escaped KeyboardInterrupt with all tracked modules healthy exits 0."""

        async def _fake_watch(*args: Any, **kwargs: Any) -> Any:
            latest = kwargs.get("latest_status")
            if isinstance(latest, dict):
                latest["CLEAN-MIB"] = "compiled"
            raise KeyboardInterrupt

        with patch("trishul_smi.cli.main._watch_async", new=_fake_watch):
            result = runner.invoke(app, ["compile", "CLEAN-MIB", "-d", str(tmp_path), "--watch"])
        assert result.exit_code == 0
        assert "Interrupted" in result.output

    @pytest.mark.asyncio
    async def test_watch_async_updates_latest_status_on_cycle_and_stale(
        self, tmp_path: Path
    ) -> None:
        """_watch_async wires latest_status into on_cycle and on_stale."""
        mib_dir = tmp_path / "mibs"
        mib_dir.mkdir()
        (mib_dir / "CLEAN-MIB.mib").write_text(CLEAN_MIB, encoding="utf-8")
        config = CompilerConfig(output_dir=tmp_path / "out", cache_dir=None, formats=["json"])
        compiler = MibCompiler(config)
        latest_status: dict[str, str] = {}

        async def _fake_run_watch(compile_cycle: Any, **kwargs: Any) -> Any:
            on_cycle = kwargs["on_cycle"]
            on_stale = kwargs["on_stale"]
            on_cycle(1, [CompileResult(name="CLEAN-MIB", status="compiled")])
            on_stale([tmp_path / "out" / "GONE-MIB.json"])
            raise KeyboardInterrupt

        with patch("trishul_smi.watch.run_watch", new=_fake_run_watch):
            with pytest.raises(KeyboardInterrupt):
                await _watch_async(
                    compiler,
                    config,
                    [mib_dir],
                    ["CLEAN-MIB"],
                    use_http=False,
                    verbose=False,
                    latest_status=latest_status,
                )

        assert latest_status == {"CLEAN-MIB": "compiled", "GONE-MIB": "stale"}

    def test_public_source_fingerprint_and_alias(self) -> None:
        """n3: source_fingerprint is public and _source_fingerprint remains a compatible alias."""
        import trishul_smi.lint as lint_mod

        assert _source_fingerprint is source_fingerprint
        assert lint_mod.source_fingerprint is source_fingerprint
        digest = source_fingerprint("hello")
        assert len(digest) == 64
        assert digest == _source_fingerprint("hello")

    def test_release_checklist_mentions_uv_pip_install(self) -> None:
        """Process gap: docs/release-checklist.md documents uv pip install alongside pip."""
        checklist = Path("docs/release-checklist.md").read_text(encoding="utf-8")
        assert 'uv pip install -e ".[dev]"' in checklist
        assert '.venv/bin/pip install -e ".[dev]"' in checklist
