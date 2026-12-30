"""The parsed Python AST cache owns exactly one producer directory."""

import os
from pathlib import Path

import pytest

import trishul_smi.resolver.cache as cache_impl
from trishul_smi.errors import MibCacheError
from trishul_smi.models.mib_module import MibModule
from trishul_smi.resolver.cache import MibCache


def simple():
    return MibModule(name="TEST-MIB", language="SMIv2", parser_warnings=[])


def snapshot(file: Path):
    return file.read_bytes(), file.stat().st_mtime_ns


def test_legacy_and_other_runtime_cache_are_not_python_entries(tmp_path):
    sentinels = {}
    for sub in ("compiled", "compiled-rust"):
        (tmp_path / sub).mkdir()
        for name, data in (
            ("TEST-MIB.json", b'{"cache_schema_version":2,"module":{}}'),
            ("TEST-MIB.bin", b"foreign"),
            ("UNRELATED.json", b"{}"),
        ):
            p = tmp_path / sub / name
            p.write_bytes(data)
            os.utime(p, ns=(1000000000, 1000000000))
            sentinels[p] = snapshot(p)
    cache = MibCache(tmp_path, ttl_days=1)
    assert cache.get("TEST-MIB") is None
    cache.put("TEST-MIB", simple(), "same")
    native = tmp_path / "compiled-python" / "TEST-MIB.json"
    assert native.is_file() and cache.get("TEST-MIB", "same") == simple()
    cache.invalidate("TEST-MIB")
    assert not native.exists()
    cache.put("TEST-MIB", simple())
    cache.clear()
    assert not native.exists() and {p: snapshot(p) for p in sentinels} == sentinels


def symlink(target: Path, link: Path):
    try:
        link.symlink_to(target, target_is_directory=True)
    except (NotImplementedError, OSError) as exc:
        pytest.skip(f"directory symlink unsupported: {exc}")


def test_reject_producer_link_but_allow_linked_root(tmp_path):
    root = tmp_path / "real"
    root.mkdir()
    symlink(root, tmp_path / "root-link")
    cache = MibCache(tmp_path / "root-link")
    cache.put("TEST-MIB", simple())
    assert (root / "compiled-python" / "TEST-MIB.json").is_file()
    rust = tmp_path / "other" / "compiled-rust"
    rust.mkdir(parents=True)
    other = rust / "TEST-MIB.json"
    other.write_bytes(b"foreign")
    before = snapshot(other)
    symlink(rust, rust.parent / "compiled-python")
    with pytest.raises(MibCacheError):
        MibCache(rust.parent)
    assert snapshot(other) == before


def test_clear_refuses_replaced_producer_directory(tmp_path):
    cache = MibCache(tmp_path)
    old = tmp_path / "compiled-python"
    old.rename(tmp_path / "previous")
    rust = tmp_path / "compiled-rust"
    rust.mkdir()
    sentinel = rust / "keep.json"
    sentinel.write_bytes(b"keep")
    symlink(rust, old)
    with pytest.raises(MibCacheError):
        cache.clear()
    assert sentinel.read_bytes() == b"keep"


@pytest.mark.parametrize("old_fp", [None, "different", "same:permissive"])
def test_source_mismatch_skips_model_hydration(tmp_path, monkeypatch, old_fp):
    cache = MibCache(tmp_path)
    cache.put("TEST-MIB", simple(), old_fp)
    calls = []
    original = cache_impl._module_from_dict

    def spy(data):
        calls.append(data["name"])
        return original(data)

    monkeypatch.setattr(cache_impl, "_module_from_dict", spy)
    assert cache.get("TEST-MIB", "same") is None
    assert calls == []
    cache.put("TEST-MIB", simple(), "same")
    assert cache.get("TEST-MIB", "same") == simple()
    assert calls == ["TEST-MIB"]
