"""Regression tests for PR 3: Performance, Concurrency, Cache & Watch."""

from __future__ import annotations

import asyncio
import json
import os
import time
import zipfile
from pathlib import Path
from unittest.mock import patch

import orjson
import pytest

from tests.helpers import MockReader
from trishul_smi.compiler import MibCompiler, _atomic_write
from trishul_smi.config import CompilerConfig
from trishul_smi.errors import MibNotFoundError, MibSizeLimitError
from trishul_smi.models import CompileResult
from trishul_smi.models.mib_module import MibModule
from trishul_smi.models.mib_object import MibObject
from trishul_smi.output.json_bundle import _oid_sort_key
from trishul_smi.output.json_fmt import _compact_int_arrays
from trishul_smi.parser.smi_parser import SmiParser
from trishul_smi.reader.chain import ReaderChain
from trishul_smi.reader.localfile import FileReader
from trishul_smi.reader.zipreader import ZipReader
from trishul_smi.resolver.cache import CACHE_SCHEMA_VERSION, MibCache
from trishul_smi.resolver.dependency import build_dependency_graph, topological_sort
from trishul_smi.resolver.oid_resolver import resolve_oids
from trishul_smi.resolver.resolver import MibResolver
from trishul_smi.watch import _notice_new_files, run_watch

MINIMAL_A = """
A-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY FROM SNMPv2-SMI ;
aMib MODULE-IDENTITY
    LAST-UPDATED "202001010000Z"
    ORGANIZATION "Test"
    CONTACT-INFO "test@example.com"
    DESCRIPTION  "A."
    ::= { 1 3 6 1 4 1 99999 }
END
"""

MINIMAL_B = """
B-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY FROM SNMPv2-SMI ;
bMib MODULE-IDENTITY
    LAST-UPDATED "202001010000Z"
    ORGANIZATION "Test"
    CONTACT-INFO "test@example.com"
    DESCRIPTION  "B."
    ::= { 1 3 6 1 4 1 99998 }
END
"""


class TestCacheSchemaAndCompactStorage:
    def test_schema_version_mismatch_is_cache_miss_and_not_consumed(self, tmp_path: Path):
        cache = MibCache(tmp_path, ttl_days=7)
        mod = MibModule(name="A-MIB", language="SMIv2")
        cache.put("A-MIB", mod, source_fingerprint="fp1")

        cache_file = tmp_path / "compiled-python-v5" / "A-MIB.json"
        raw = cache_file.read_bytes()
        # Compact storage: no pretty-printing newlines.
        assert b"\n" not in raw
        payload = orjson.loads(raw)
        assert payload["cache_schema_version"] == CACHE_SCHEMA_VERSION

        # A different epoch is not consumed or removed by lookup.
        payload["cache_schema_version"] = CACHE_SCHEMA_VERSION - 1
        other_epoch = orjson.dumps(payload)
        cache_file.write_bytes(other_epoch)
        assert cache.get("A-MIB", "fp1") is None
        assert cache_file.read_bytes() == other_epoch

    def test_missing_schema_version_is_cache_miss(self, tmp_path: Path):
        cache = MibCache(tmp_path, ttl_days=7)
        mod = MibModule(name="A-MIB", language="SMIv2")
        cache.put("A-MIB", mod, source_fingerprint="fp1")

        cache_file = tmp_path / "compiled-python-v5" / "A-MIB.json"
        payload = orjson.loads(cache_file.read_bytes())
        payload.pop("cache_schema_version")
        cache_file.write_bytes(orjson.dumps(payload))

        assert cache.get("A-MIB", "fp1") is None
        assert not cache_file.exists()


class TestResolverConcurrencyAndCorrectness:
    @pytest.mark.asyncio
    async def test_clean_module_caching_no_poisoned_collision_or_alias_warnings(
        self, tmp_path: Path
    ):
        """Run-specific collision / alias-mismatch warnings must not poison the disk cache."""
        cache = MibCache(tmp_path, ttl_days=7)
        parser = SmiParser()

        # Run 1: request both ALIAS-1 and ALIAS-2 which both declare A-MIB.
        reader1 = MockReader({"ALIAS-1": MINIMAL_A, "ALIAS-2": MINIMAL_A})
        res1 = await MibResolver(reader1, parser, cache).resolve(["ALIAS-1", "ALIAS-2"])
        assert res1.ok
        assert len(res1.modules) == 1
        assert any("collision" in w.lower() for w in res1.modules[0].warnings)

        # Run 2: request A-MIB cleanly under its real name -> cache hit must have 0 warnings.
        reader2 = MockReader({"A-MIB": MINIMAL_A})
        res2 = await MibResolver(reader2, parser, cache).resolve(["A-MIB"])
        assert res2.ok
        assert "A-MIB" in res2.cached
        assert res2.modules[0].warnings == []
        assert res2.modules[0].aliases == {}

    @pytest.mark.asyncio
    async def test_same_wave_alias_clears_earlier_not_found_error(self):
        """When B-MIB fails fetch and Z-FILE declares B-MIB in the same wave,
        B-MIB must appear only in modules, never in errors."""
        reader = MockReader({"Z-FILE": MINIMAL_B})
        resolver = MibResolver(reader, SmiParser())
        res = await resolver.resolve(["B-MIB", "Z-FILE"])

        assert res.ok
        assert "B-MIB" not in res.errors
        assert [m.name for m in res.modules] == ["B-MIB"]
        assert res.aliases == {"Z-FILE": "B-MIB"}

    @pytest.mark.asyncio
    async def test_bounded_fetch_concurrency_enforced(self):
        in_flight = 0
        peak_in_flight = 0

        class SlowReader:
            async def fetch(self, mib_name: str) -> str:
                nonlocal in_flight, peak_in_flight
                in_flight += 1
                peak_in_flight = max(peak_in_flight, in_flight)
                await asyncio.sleep(0.01)
                in_flight -= 1
                return MINIMAL_A.replace("A-MIB", mib_name)

            def local_path(self, mib_name: str) -> Path | None:
                return None

        names = [f"M{i}-MIB" for i in range(10)]
        resolver = MibResolver(SlowReader(), SmiParser(), max_fetch_concurrency=3)
        res = await resolver.resolve(names)
        assert res.ok
        assert len(res.modules) == 10
        assert peak_in_flight <= 3

    def test_invalid_max_fetch_concurrency_raises(self):
        with pytest.raises(ValueError, match="max_fetch_concurrency"):
            MibResolver(MockReader({}), SmiParser(), max_fetch_concurrency=0)


class TestOidResolverAndDependency:
    def test_import_scoping_does_not_fall_through_to_unrelated_module(self):
        """Explicitly importing `sharedRoot` from PROV-A (which does NOT define
        it) must return None instead of leaking PROV-B's `sharedRoot`."""
        prov_a = MibModule(name="PROV-A", language="SMIv2")
        prov_b = MibModule(
            name="PROV-B",
            language="SMIv2",
            objects={
                "sharedRoot": MibObject(
                    name="sharedRoot",
                    oid="1.3.6.1.4.1.777",
                    oid_path=[1, 3, 6, 1, 4, 1, 777],
                    oid_parent=None,
                    object_type="OBJECT IDENTIFIER",
                )
            },
        )
        consumer = MibModule(
            name="CONSUMER-MIB",
            language="SMIv2",
            imports={"PROV-A": ["sharedRoot"]},
            objects={
                "child": MibObject(
                    name="child",
                    oid="1",
                    oid_path=[1],
                    oid_parent="sharedRoot",
                    object_type="OBJECT-TYPE",
                )
            },
        )

        resolve_oids([prov_a, prov_b, consumer])
        # Must remain unresolved rather than resolving to PROV-B's 1.3.6.1.4.1.777.1
        assert consumer.objects["child"].oid_parent == "sharedRoot"
        assert consumer.objects["child"].oid_path == [1]

    def test_deep_reverse_ordered_chain_resolves_in_linear_time(self):
        """A 2,000-node reverse-ordered chain must resolve quickly in O(N)."""
        n = 2000
        objs: dict[str, MibObject] = {}
        # Insert in reverse order (worst case for O(N^2) fixpoint loops).
        for i in range(n - 1, 0, -1):
            objs[f"node{i}"] = MibObject(
                name=f"node{i}",
                oid="1",
                oid_path=[1],
                oid_parent=f"node{i - 1}",
                object_type="OBJECT IDENTIFIER",
            )
        objs["node0"] = MibObject(
            name="node0",
            oid="1.3",
            oid_path=[1, 3],
            oid_parent=None,
            object_type="OBJECT IDENTIFIER",
        )
        mod = MibModule(name="DEEP-MIB", language="SMIv2", objects=objs)

        t0 = time.perf_counter()
        resolve_oids([mod])
        elapsed = time.perf_counter() - t0

        assert mod.objects[f"node{n - 1}"].oid_parent is None
        assert len(mod.objects[f"node{n - 1}"].oid_path) == n + 1
        # Generous ceiling for coverage-instrumented Python 3.10 CI runners;
        # an O(N^2) fixpoint loop on 2,000 reverse-ordered nodes takes >20s.
        assert elapsed < 5.0

    def test_dependency_deduplicates_aliased_imports_and_sorts_lexicographically(self):
        dep_mod = MibModule(name="DEP-MIB", language="SMIv2")
        # Both raw "DEP-ALIAS" and "DEP-MIB" map to "DEP-MIB".
        app_mod = MibModule(
            name="APP-MIB",
            language="SMIv2",
            imports={"DEP-ALIAS": ["x"], "DEP-MIB": ["y"]},
        )
        z_mod = MibModule(name="Z-MIB", language="SMIv2")
        a_mod = MibModule(name="A-MIB", language="SMIv2")

        modules = {
            "Z-MIB": z_mod,
            "APP-MIB": app_mod,
            "DEP-MIB": dep_mod,
            "A-MIB": a_mod,
        }
        order = topological_sort(modules, aliases={"DEP-ALIAS": "DEP-MIB"})
        assert order == ["A-MIB", "DEP-MIB", "APP-MIB", "Z-MIB"]

        graph = build_dependency_graph(modules, aliases={"DEP-ALIAS": "DEP-MIB"})
        assert graph["DEP-MIB"] == ["APP-MIB"]


class TestReaderChainAttributionAndZipCache:
    @pytest.mark.asyncio
    async def test_reader_chain_zip_shadows_file_reader_no_misattribution(self, tmp_path: Path):
        """When ZipReader serves a MIB that also exists in a later FileReader,
        fetch_with_source() must return None as the local path."""
        mib_dir = tmp_path / "mibs"
        mib_dir.mkdir()
        (mib_dir / "A-MIB.mib").write_text(MINIMAL_A, encoding="utf-8")

        zip_path = tmp_path / "bundle.zip"
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("A-MIB.mib", MINIMAL_A)

        chain = ReaderChain(ZipReader(zip_path), FileReader(mib_dir))
        text, src_path = await chain.fetch_with_source("A-MIB")
        assert "A-MIB DEFINITIONS" in text
        assert src_path is None

        # And through MibResolver: source_paths must NOT point to mib_dir/A-MIB.mib
        res = await MibResolver(chain, SmiParser()).resolve(["A-MIB"])
        assert res.ok
        assert "A-MIB" not in res.source_paths

    @pytest.mark.asyncio
    async def test_reader_chain_mock_shadows_file_reader_no_misattribution(self, tmp_path: Path):
        """A custom reader implementing only fetch() + local_path() (no fetch_with_source)
        shadowing a FileReader must still attribute local_path to the winning reader."""
        mib_dir = tmp_path / "mibs"
        mib_dir.mkdir()
        (mib_dir / "A-MIB.mib").write_text(MINIMAL_A, encoding="utf-8")

        chain = ReaderChain(MockReader({"A-MIB": MINIMAL_A}), FileReader(mib_dir))
        text, src_path = await chain.fetch_with_source("A-MIB")
        assert "A-MIB DEFINITIONS" in text
        assert src_path is None

    @pytest.mark.asyncio
    async def test_zip_reader_caches_toc_and_skips_reopen_on_miss(self, tmp_path: Path):
        zip_path = tmp_path / "mibs.zip"
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("A-MIB.mib", MINIMAL_A)

        reader = ZipReader(zip_path)
        assert "A-MIB DEFINITIONS" in await reader.fetch("A-MIB")
        assert zip_path in reader._index_cache

        # Missing MIB with no nested zips should not even re-open ZipFile.
        with patch("zipfile.ZipFile", side_effect=AssertionError("should not reopen")):
            with pytest.raises(MibNotFoundError):
                await reader.fetch("NO-SUCH-MIB")

    @pytest.mark.asyncio
    async def test_oversized_zip_raises_without_polluting_index_cache(self, tmp_path: Path):
        zip_path = tmp_path / "too_many.zip"
        with zipfile.ZipFile(zip_path, "w") as zf:
            for i in range(5):
                zf.writestr(f"M{i}-MIB.mib", MINIMAL_A)

        reader = ZipReader(zip_path, max_entries=3)
        with pytest.raises(MibSizeLimitError, match="exceeding limit of 3"):
            await reader.fetch("M0-MIB")
        assert zip_path not in reader._index_cache


class TestJsonHotspots:
    def test_compact_int_arrays_handles_negative_integers(self):
        payload = {"range": [-2147483648, 0, 2147483647], "oid_path": [1, 3, 6]}
        raw = orjson.dumps(payload, option=orjson.OPT_INDENT_2)
        compacted = _compact_int_arrays(raw)
        assert b"[-2147483648, 0, 2147483647]" in compacted
        assert b"[1, 3, 6]" in compacted
        assert json.loads(compacted) == payload

    def test_oid_sort_key_numeric_and_non_numeric_fallback(self):
        keys = [_oid_sort_key("1.3.10"), _oid_sort_key("1.3.2"), _oid_sort_key("1.3.abc")]
        assert sorted(keys) == [
            _oid_sort_key("1.3.2"),
            _oid_sort_key("1.3.10"),
            _oid_sort_key("1.3.abc"),
        ]


class TestCompilerRobustness:
    def test_init_validates_bundle_flags_without_json_formatter(self, tmp_path: Path):
        class DummyFmt:
            FILE_SUFFIX = ".dummy"

            def format(self, module: MibModule) -> str:
                return ""

        cfg_idx = CompilerConfig(output_dir=tmp_path, formats=["json"], emit_oid_index=True)
        with patch("trishul_smi.compiler.resolve_formatter", return_value=DummyFmt):
            with pytest.raises(ValueError, match="emit_oid_index requires an active JSON"):
                MibCompiler(cfg_idx)

        cfg_man = CompilerConfig(output_dir=tmp_path, formats=["json"], emit_manifest=True)
        with patch("trishul_smi.compiler.resolve_formatter", return_value=DummyFmt):
            with pytest.raises(ValueError, match="emit_manifest requires an active JSON"):
                MibCompiler(cfg_man)

    @pytest.mark.asyncio
    async def test_blocked_module_preserves_warnings(self, tmp_path: Path):
        blocked_mib = """
BLOCKED-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY FROM SNMPv2-SMI
    missingSym FROM GHOST-MIB ;
blockedMib MODULE-IDENTITY
    LAST-UPDATED "202001010000Z"
    ORGANIZATION "Test"
    CONTACT-INFO "test@example.com"
    DESCRIPTION  "Blocked."
    ::= { 1 3 6 1 4 1 99997 }
END
"""
        # Request under a mismatched name so _reconcile_name adds a warning on BLOCKED-MIB.
        config = CompilerConfig(output_dir=tmp_path, cache_dir=None, formats=["json"])
        compiler = MibCompiler(config).add_reader(MockReader({"WRONG-NAME": blocked_mib}))
        results = await compiler.compile("WRONG-NAME")
        r = next(x for x in results if x.name == "BLOCKED-MIB")
        assert r.status == "failed"
        assert any("WRONG-NAME" in w for w in r.warnings)

    def test_atomic_write_cleans_temp_file_on_replace_failure(self, tmp_path: Path):
        target = tmp_path / "out.json"
        with patch.object(Path, "replace", side_effect=OSError("boom")):
            with pytest.raises(OSError, match="boom"):
                _atomic_write(target, b"{}")
        assert list(tmp_path.glob("*.tmp")) == []


class TestWatchFixes:
    def test_notice_new_files_skips_dotfiles_and_invalid_stems(self, tmp_path: Path):
        mib_dir = tmp_path / "mibs"
        mib_dir.mkdir()
        (mib_dir / ".DS_Store").write_text("x", encoding="utf-8")
        (mib_dir / ".hidden.mib").write_text("x", encoding="utf-8")
        (mib_dir / "bad name.mib").write_text("x", encoding="utf-8")
        (mib_dir / "GOOD-MIB.mib").write_text(
            "GOOD-MIB DEFINITIONS ::= BEGIN\nEND\n", encoding="utf-8"
        )

        # Age directory mtime beyond the 2-second racy-mtime window.
        old_ns = time.time_ns() - 5_000_000_000
        os.utime(mib_dir, ns=(old_ns, old_ns))

        noticed: set[str] = set()
        dir_mtimes: dict[Path, int] = {}
        found = _notice_new_files([mib_dir], set(), noticed, None, dir_mtimes)
        assert found == ["GOOD-MIB"]

        # Second scan with unchanged aged directory mtime skips iterdir().
        with patch.object(Path, "iterdir", side_effect=AssertionError("should skip iterdir")):
            assert _notice_new_files([mib_dir], set(), noticed, None, dir_mtimes) == []

    def test_notice_new_files_does_not_skip_racy_mtime_or_after_transient_oserror(
        self, tmp_path: Path
    ):
        mib_dir = tmp_path / "mibs"
        mib_dir.mkdir()
        (mib_dir / "A-MIB.mib").write_text("A-MIB DEFINITIONS ::= BEGIN\nEND\n", encoding="utf-8")

        # 1. Fresh directory (within 2s racy window) must NOT be cached in dir_mtimes.
        noticed: set[str] = set()
        dir_mtimes: dict[Path, int] = {}
        assert _notice_new_files([mib_dir], set(), noticed, None, dir_mtimes) == ["A-MIB"]
        assert mib_dir not in dir_mtimes

        # A second file created in the same tick is still discovered.
        (mib_dir / "B-MIB.mib").write_text("B-MIB DEFINITIONS ::= BEGIN\nEND\n", encoding="utf-8")
        assert _notice_new_files([mib_dir], set(), noticed, None, dir_mtimes) == ["B-MIB"]

        # 2. Transient OSError on iterdir() must NOT cache dir_mtimes, so the next scan retries.
        old_ns = time.time_ns() - 5_000_000_000
        os.utime(mib_dir, ns=(old_ns, old_ns))
        (mib_dir / "C-MIB.mib").write_text("C-MIB DEFINITIONS ::= BEGIN\nEND\n", encoding="utf-8")
        os.utime(mib_dir, ns=(old_ns, old_ns))

        with patch.object(Path, "iterdir", side_effect=OSError("transient")):
            assert _notice_new_files([mib_dir], set(), noticed, None, dir_mtimes) == []
        assert mib_dir not in dir_mtimes

        # Retry succeeds and discovers C-MIB, then caches the aged mtime.
        assert _notice_new_files([mib_dir], set(), noticed, None, dir_mtimes) == ["C-MIB"]
        assert mib_dir in dir_mtimes

    @pytest.mark.asyncio
    async def test_mid_compile_edit_is_not_dropped(self, tmp_path: Path):
        mib_dir = tmp_path / "mibs"
        mib_dir.mkdir()
        out_dir = tmp_path / "out"
        mib_path = mib_dir / "A-MIB.mib"
        mib_path.write_text(MINIMAL_A, encoding="utf-8")

        seen_texts: list[str] = []
        cycle_events = {1: asyncio.Event(), 2: asyncio.Event(), 3: asyncio.Event()}
        stop = asyncio.Event()

        async def compile_cycle(names: list[str]) -> list[CompileResult]:
            seen_texts.append(mib_path.read_text(encoding="utf-8"))
            if len(seen_texts) == 2:
                # Edit the file while cycle 2 is running.
                st = mib_path.stat()
                mib_path.write_text(MINIMAL_A.replace('"A."', '"A-v3."'), encoding="utf-8")
                os.utime(mib_path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))
            return [CompileResult(name="A-MIB", status="compiled", source_path=mib_path)]

        def on_cycle(n: int, _results: list[CompileResult]) -> None:
            if n in cycle_events:
                cycle_events[n].set()

        task = asyncio.create_task(
            run_watch(
                compile_cycle,
                initial_names=["A-MIB"],
                mib_dirs=[mib_dir],
                output_dir=out_dir,
                debounce_seconds=0.05,
                poll_interval=0.005,
                stop_event=stop,
                on_cycle=on_cycle,
            )
        )
        await asyncio.wait_for(cycle_events[1].wait(), timeout=5)
        st = mib_path.stat()
        mib_path.write_text(MINIMAL_A.replace('"A."', '"A-v2."'), encoding="utf-8")
        os.utime(mib_path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))
        await asyncio.wait_for(cycle_events[3].wait(), timeout=5)
        stop.set()
        summary = await task

        assert summary.cycles_run == 3
        assert '"A-v3."' in seen_texts[-1]
