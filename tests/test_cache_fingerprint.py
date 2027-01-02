"""Content-fingerprint cache tests (issue #12).

The compiled-module cache is name-keyed; without a content fingerprint an
updated MIB file would serve stale entries. The resolver now always fetches
first and fingerprints the source; a fingerprint mismatch is a miss. The
mtime TTL remains an additional staleness layer.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

import pytest

from tests.helpers import MockReader
from trishul_smi.errors import MibNotFoundError, ParseError
from trishul_smi.models.mib_module import MibModule
from trishul_smi.models.mib_object import MibObject
from trishul_smi.parser.smi_parser import SmiParser
from trishul_smi.resolver.cache import MibCache
from trishul_smi.resolver.resolver import MibResolver

MINIMAL_V2 = """
TEST-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY, Integer32 FROM SNMPv2-SMI ;
testMIB MODULE-IDENTITY
    LAST-UPDATED "200001010000Z"
    ORGANIZATION "Test Org"
    CONTACT-INFO "test@example.com"
    DESCRIPTION  "Minimal."
    ::= { 1 3 }
END
"""

MULTI_IMPORT_V2 = """
MULTI-IMPORT-MIB DEFINITIONS ::= BEGIN
IMPORTS
    MODULE-IDENTITY FROM SNMPv2-SMI
    OBJECT-TYPE FROM SNMPv2-SMI
    TEXTUAL-CONVENTION FROM SNMPv2-TC ;
multiImportMIB MODULE-IDENTITY
    LAST-UPDATED "200001010000Z"
    ORGANIZATION "Test Org"
    CONTACT-INFO "test@example.com"
    DESCRIPTION  "Repeated FROM clauses for the same provider."
    ::= { 1 45 }
END
"""

MACRO_BODY_MIB = """
MACRO-BODY-MIB DEFINITIONS ::= BEGIN
IMPORTS
    ObjectName, NotificationName FROM SNMPv2-SMI ;
MY-MACRO MACRO ::=
BEGIN
    TYPE NOTATION ::=
        "STATUS" Status
        "OBJECTS" "{" Objects "}"
    VALUE NOTATION ::=
        value(VALUE OBJECT IDENTIFIER)
    Objects ::=
        value(ObjectName)
    Notification ::=
        value(NotificationName)
    Status ::=
        "current"
    Text ::= value(IA5String)
END
END
"""


def _fp(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _make_module(name: str) -> MibModule:
    return MibModule(name=name, language="SMIv2")


class TestMibCacheFingerprint:
    def test_put_records_fingerprint_in_payload(self, tmp_path: Path):
        cache = MibCache(tmp_path, ttl_days=7)
        cache.put("IF-MIB", _make_module("IF-MIB"), _fp("raw v1"))
        data = json.loads((tmp_path / MibCache._SUBDIR / "IF-MIB.json").read_bytes())
        assert data["source_fingerprint"] == _fp("raw v1")

    def test_matching_fingerprint_hits(self, tmp_path: Path):
        cache = MibCache(tmp_path, ttl_days=7)
        cache.put("IF-MIB", _make_module("IF-MIB"), _fp("raw v1"))
        assert cache.get("IF-MIB", _fp("raw v1")) is not None

    def test_changed_fingerprint_is_miss(self, tmp_path: Path):
        cache = MibCache(tmp_path, ttl_days=7)
        cache.put("IF-MIB", _make_module("IF-MIB"), _fp("raw v1"))
        assert cache.get("IF-MIB", _fp("raw v2")) is None

    def test_changed_fingerprint_removes_entry(self, tmp_path: Path):
        cache = MibCache(tmp_path, ttl_days=7)
        cache.put("IF-MIB", _make_module("IF-MIB"), _fp("raw v1"))
        cache.get("IF-MIB", _fp("raw v2"))
        assert not (tmp_path / MibCache._SUBDIR / "IF-MIB.json").exists()

    def test_entry_without_fingerprint_misses_when_checked(self, tmp_path: Path):
        """Pre-fingerprint entries (no recorded fingerprint) miss on a
        fingerprinted lookup — the safe upgrade behaviour."""
        cache = MibCache(tmp_path, ttl_days=7)
        cache.put("IF-MIB", _make_module("IF-MIB"))
        # A fingerprintless lookup still hits (backward compatible).
        assert cache.get("IF-MIB") is not None
        # A fingerprinted lookup misses (and removes) the legacy entry.
        assert cache.get("IF-MIB", _fp("raw v1")) is None

    def test_ttl_still_applies_with_fingerprint(self, tmp_path: Path):
        cache = MibCache(tmp_path, ttl_days=1)
        cache.put("IF-MIB", _make_module("IF-MIB"), _fp("raw v1"))
        path = tmp_path / MibCache._SUBDIR / "IF-MIB.json"
        old = time.time() - 2 * 86_400
        os.utime(path, (old, old))
        assert cache.get("IF-MIB", _fp("raw v1")) is None

    def test_ttl_zero_never_expires_with_fingerprint(self, tmp_path: Path):
        cache = MibCache(tmp_path, ttl_days=0)
        cache.put("IF-MIB", _make_module("IF-MIB"), _fp("raw v1"))
        path = tmp_path / MibCache._SUBDIR / "IF-MIB.json"
        old = time.time() - 365 * 86_400
        os.utime(path, (old, old))
        assert cache.get("IF-MIB", _fp("raw v1")) is not None

    def test_units_round_trips_through_cache(self, tmp_path: Path):
        """The v0.5.2 ``units`` model field must survive the orjson cache
        round-trip — a cached compile must not lose it (issue #35)."""
        cache = MibCache(tmp_path, ttl_days=7)
        module = _make_module("IF-MIB")
        module.objects["ifSpeed"] = MibObject(
            name="ifSpeed",
            oid="1.3.6.1.2.1.2.2.1.5",
            oid_path=[1, 3, 6, 1, 2, 1, 2, 2, 1, 5],
            object_type="OBJECT-TYPE",
            syntax="Gauge32",
            units="bits/second",
        )
        cache.put("IF-MIB", module, _fp("raw v1"))

        restored = cache.get("IF-MIB", _fp("raw v1"))
        assert restored is not None
        assert restored.objects["ifSpeed"].units == "bits/second"
        # Objects without units stay None.
        assert restored.objects["ifSpeed"].max_access is None

    def test_enums_and_constraints_round_trip_through_cache(self, tmp_path: Path):
        """``constraints`` (and hence the derived ``enums``) survive the cache."""
        cache = MibCache(tmp_path, ttl_days=7)
        module = _make_module("IF-MIB")
        module.objects["ifOperStatus"] = MibObject(
            name="ifOperStatus",
            oid="1.3.6.1.2.1.2.2.1.8",
            oid_path=[1, 3, 6, 1, 2, 1, 2, 2, 1, 8],
            object_type="OBJECT-TYPE",
            syntax="INTEGER",
            constraints={"kind": "enum", "data": [["up", 1], ["down", 2]]},
        )
        cache.put("IF-MIB", module, _fp("raw v1"))

        restored = cache.get("IF-MIB", _fp("raw v1"))
        assert restored is not None
        assert restored.objects["ifOperStatus"].constraints == {
            "kind": "enum",
            "data": [["up", 1], ["down", 2]],
        }

    def test_union_merged_imports_round_trip_through_cache(self, tmp_path: Path):
        """Issue #37: union-merged repeated FROM clauses survive the cache
        round-trip — a cached compile must not lose the earlier clause's
        symbols."""
        cache = MibCache(tmp_path, ttl_days=7)
        module = SmiParser().parse(MULTI_IMPORT_V2)
        assert module.imports["SNMPv2-SMI"] == ["MODULE-IDENTITY", "OBJECT-TYPE"]
        cache.put("MULTI-IMPORT-MIB", module, _fp("raw v1"))

        restored = cache.get("MULTI-IMPORT-MIB", _fp("raw v1"))
        assert restored is not None
        assert restored.imports == {
            "SNMPv2-SMI": ["MODULE-IDENTITY", "OBJECT-TYPE"],
            "SNMPv2-TC": ["TEXTUAL-CONVENTION"],
        }

    def test_aliases_round_trip_through_cache(self, tmp_path: Path):
        """Issue #39: the requested→declared alias record survives the cache,
        so a cached misnamed provider still feeds OID resolution on later
        runs."""
        cache = MibCache(tmp_path, ttl_days=7)
        module = MibModule(name="Z-MIB", language="SMIv2", aliases={"ALIAS": "Z-MIB"})
        cache.put("Z-MIB", module, _fp("raw v1"))

        restored = cache.get("Z-MIB", _fp("raw v1"))
        assert restored is not None
        assert restored.aliases == {"ALIAS": "Z-MIB"}

    def test_macro_body_symbols_round_trip_through_cache(self, tmp_path: Path):
        """Issue #37: the macro-body token harvest survives the cache
        round-trip — a cached compile must not lose the imported symbols the
        lint engine counts as macro-body uses."""
        cache = MibCache(tmp_path, ttl_days=7)
        module = SmiParser().parse(MACRO_BODY_MIB)
        assert "ObjectName" in module.macro_body_symbols
        cache.put("MACRO-BODY-MIB", module, _fp("raw v1"))

        restored = cache.get("MACRO-BODY-MIB", _fp("raw v1"))
        assert restored is not None
        assert restored.macro_body_symbols == module.macro_body_symbols

    def test_macro_body_symbols_field_default_empty(self) -> None:
        assert _make_module("PLAIN-MIB").macro_body_symbols == []


class TestResolverFingerprintIntegration:
    @pytest.mark.asyncio
    async def test_source_change_invalidates_cache_and_reparses(self, tmp_path: Path):
        """Same module name, changed source content → cache miss + re-parse."""
        cache = MibCache(tmp_path, ttl_days=7)
        text_v2 = MINIMAL_V2.replace('LAST-UPDATED "200001010000Z"', 'LAST-UPDATED "200101010000Z"')
        reader = MockReader({"TEST-MIB": MINIMAL_V2})
        first = await MibResolver(reader, SmiParser(), cache=cache).resolve(["TEST-MIB"])
        assert first.ok
        assert first.modules[0].lastupdated == "200001010000Z"
        assert first.cached == set()

        reader = MockReader({"TEST-MIB": text_v2})
        second = await MibResolver(reader, SmiParser(), cache=cache).resolve(["TEST-MIB"])
        assert second.ok
        # Re-parsed from the updated source — not a cache hit.
        assert second.modules[0].lastupdated == "200101010000Z"
        assert second.cached == set()

    @pytest.mark.asyncio
    async def test_identical_source_is_cache_hit_without_reparse(self, tmp_path: Path):
        """Same name, identical content → cache hit, no re-parse."""
        cache = MibCache(tmp_path, ttl_days=7)
        reader = MockReader({"TEST-MIB": MINIMAL_V2})
        first = await MibResolver(reader, SmiParser(), cache=cache).resolve(["TEST-MIB"])
        assert first.ok
        assert first.cached == set()

        second = await MibResolver(reader, SmiParser(), cache=cache).resolve(["TEST-MIB"])
        assert second.ok
        assert second.modules[0].name == "TEST-MIB"
        assert second.cached == {"TEST-MIB"}


@pytest.mark.parametrize("permissive", [False, True], ids=["strict", "permissive"])
@pytest.mark.parametrize("source_available", [True, False], ids=["source", "offline"])
@pytest.mark.parametrize("old_schema", [2, 3, 4, 5])
async def test_old_cache_cannot_bypass_new_parser_rules(
    tmp_path: Path, permissive: bool, source_available: bool, old_schema: int
) -> None:
    name = "GROUP-MIB"
    source = """GROUP-MIB DEFINITIONS ::= BEGIN
group OBJECT-GROUP
    OBJECTS { first, second, }
    STATUS current
    DESCRIPTION "Objects."
    ::= { iso 2 }
END"""
    # The old grammar discarded the comma: this is the same AST, with no
    # trailing-comma warning, that it cached for the unchanged source bytes.
    parser = SmiParser()
    old_module = parser.parse(source.replace("second,", "second"))
    assert old_module.objects["group"].members == ["first", "second"]
    assert not old_module.warnings
    cache = MibCache(tmp_path, ttl_days=0)
    fingerprint = _fp(source) + (":permissive" if permissive else "")
    cache.put(name, old_module, fingerprint)
    path = tmp_path / MibCache._SUBDIR / f"{name}.json"
    payload = json.loads(path.read_bytes())
    payload["cache_schema_version"] = old_schema
    path.write_text(json.dumps(payload), encoding="utf-8")

    reader = MockReader({name: source} if source_available else {})
    resolver = MibResolver(reader, parser, cache=cache, permissive=permissive)
    result = await resolver.resolve([name])
    assert not result.cached
    if not source_available:
        assert isinstance(result.errors[name], MibNotFoundError)
        assert not result.modules
    elif not permissive:
        assert isinstance(result.errors[name], ParseError)
        assert "trailing comma in OBJECTS" in str(result.errors[name])
        assert not result.modules
    else:
        assert result.ok
        module = result.modules[0]
        assert module.objects["group"].members == ["first", "second"]
        assert any("trailing comma in OBJECTS" in warning for warning in module.warnings)
        # The replacement entry is reusable both with and without the source.
        warm = await resolver.resolve([name])
        assert warm.ok and warm.cached == {name}
        assert warm.modules[0].warnings == module.warnings
        offline = await MibResolver(MockReader({}), parser, cache=cache, permissive=True).resolve(
            [name]
        )
        assert offline.ok and offline.cached == {name}
        assert any("source unavailable" in warning for warning in offline.modules[0].warnings)
        assert all(warning in offline.modules[0].warnings for warning in module.warnings)


@pytest.mark.parametrize("permissive", [False, True], ids=["strict", "permissive"])
async def test_previous_epoch_is_offline_miss_and_reprime_preserves_it(tmp_path, permissive):
    """Do not revive unvalidated pre-upgrade ASTs, or destroy the rollback cache."""
    name = "MODE-MIB"
    source = """MODE-MIB DEFINITIONS ::= BEGIN
mode OBJECT-TYPE
    SYNTAX INTEGER { low(1), high(2), }
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "Mode."
    ::= { iso 3 }
END
"""
    fp = _fp(source) + (":permissive" if permissive else "")
    # v0.6.3 strict erased the trailing comma and cached the AST with no warning.
    # The closed experimental v5 branches were never published either.
    legacy = {}
    for schema, directory in [(4, "compiled-python"), (5, "compiled-python-v5")]:
        path = tmp_path / directory / f"{name}.json"
        path.parent.mkdir()
        path.write_text(
            json.dumps(
                {
                    "cache_schema_version": schema,
                    "name": name,
                    "language": "SMIv2",
                    "warnings": [],
                    "parser_warnings": [],
                    "source_fingerprint": fp,
                }
            ),
            encoding="utf-8",
        )
        legacy[path] = (path.read_bytes(), path.stat().st_mtime_ns)
    cache = MibCache(tmp_path, ttl_days=0)
    parser = SmiParser()

    async def resolve(text=None):
        reader = MockReader({} if text is None else {name: text})
        return await MibResolver(reader, parser, cache=cache, permissive=permissive).resolve([name])

    missing = await resolve()
    assert isinstance(missing.errors[name], MibNotFoundError)
    # Prime valid strict input or the tolerated vendor form (where we expect a warning).
    text = source if permissive else source.replace("high(2),", "high(2)")
    cold = await resolve(text)
    assert cold.ok and not cold.cached
    warm = await resolve(text)
    offline = await resolve()
    for hit in (warm, offline):
        assert hit.ok and hit.cached == {name}
        assert hit.modules[0].objects["mode"].constraints == {
            "kind": "enum",
            "data": [["low", 1], ["high", 2]],
        }
        assert bool([w for w in hit.modules[0].warnings if "trailing comma" in w]) == permissive
    if permissive:
        strict = await MibResolver(MockReader({}), parser, cache=cache).resolve([name])
        assert isinstance(strict.errors[name], MibNotFoundError)
        assert (await resolve()).cached == {name}
    native = tmp_path / "compiled-python-v6" / f"{name}.json"
    assert json.loads(native.read_bytes())["cache_schema_version"] == 6
    assert {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in legacy} == legacy
