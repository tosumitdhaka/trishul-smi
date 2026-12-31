"""Bound repeated built-in JSON formatting work without changing emitted content."""

import json

import pytest

import trishul_smi.compiler as compiler_module
import trishul_smi.output.json_fmt as formats
from tests.helpers import MockReader
from tests.test_json_ir import ONE_MIB
from trishul_smi.compiler import MibCompiler
from trishul_smi.config import CompilerConfig
from trishul_smi.models.mib_module import MibModule
from trishul_smi.models.mib_object import MibObject
from trishul_smi.models.mib_type import MibType
from trishul_smi.output.json_contract import derive_nodetypes, object_class, runtime_oid
from trishul_smi.output.json_fmt import JsonFormatter


def test_object_class_normalizes_unknown_types_only():
    calls = []

    class Measured(str):
        def lower(self):
            calls.append(str(self))
            return super().lower()

    assert object_class(Measured("OBJECT-TYPE")) == "objecttype"
    assert object_class(Measured("NOTIFICATION-TYPE")) == "notificationtype"
    assert object_class(Measured("VENDOR-Thing X")) == "vendorthing x"
    assert calls == ["VENDOR-Thing X"]


def _module(name, syntaxes):
    m = MibModule(name=name, language="SMIv2")
    for i, syntax in enumerate(syntaxes, 1):
        key = f"object{i}"
        m.objects[key] = MibObject(key, f"1.3.{i}", [1, 3, i], "OBJECT-TYPE", syntax)
    return m


def _spy_tc(monkeypatch):
    calls = []
    original = formats._resolve_tc_enums

    def spy(syntax, module, *args):
        calls.append((module.name, syntax))
        return original(syntax, module, *args)

    monkeypatch.setattr(formats, "_resolve_tc_enums", spy)
    return calls


@pytest.mark.parametrize("modules,count,unique", [(1, 25, 2), (16, 25, 1), (8, 25, 1)])
def test_derive_shared_syntax_once_per_module(monkeypatch, modules, count, unique):
    calls = _spy_tc(monkeypatch)
    formatter = JsonFormatter()
    for i in range(modules):
        m = _module(f"MOD-{i}", [f"Type{j % unique}" for j in range(count)])
        for k in range(unique):
            m.types[f"Type{k}"] = MibType(f"Type{k}", "Integer32")
        data = json.loads(formatter.format(m))
        assert len(data["objects"]) == count
        assert all("enums" not in obj for obj in data["objects"].values())
    assert len(calls) == modules * unique


def _enum(label):
    return {"kind": "enum", "data": [[label, 1]]}


def test_memo_uses_scope_and_is_rebuilt_for_each_format_call(monkeypatch):
    calls = _spy_tc(monkeypatch)
    supplier = MibModule(
        name="PROVIDER", language="SMIv2", types={"State": MibType("State", "INTEGER", _enum("up"))}
    )
    a = _module("A-MIB", ["State", "State", "State", "Loop", "Loop"])
    a.imports = {"PROVIDER-FILE": ["State"]}
    a.objects["object3"].constraints = _enum("inline")
    a.types["Loop"] = MibType("Loop", "Loop")
    b = _module("B-MIB", ["State"] * 2)
    b.types["State"] = MibType("State", "INTEGER", _enum("local"))
    formatter = JsonFormatter(
        modules_by_name={m.name: m for m in (a, b, supplier)}, aliases={"PROVIDER-FILE": "PROVIDER"}
    )

    def emitted(module):
        return [o.get("enums") for o in json.loads(formatter.format(module))["objects"].values()]

    assert emitted(a) == [{"up": 1}, {"up": 1}, {"inline": 1}, None, None]
    assert emitted(b) == [{"local": 1}] * 2
    supplier.types["State"].constraints = _enum("changed")
    assert emitted(a) == [{"changed": 1}, {"changed": 1}, {"inline": 1}, None, None]
    assert calls == [
        ("A-MIB", "State"),
        ("A-MIB", "Loop"),
        ("B-MIB", "State"),
        ("A-MIB", "State"),
        ("A-MIB", "Loop"),
    ]


def test_many_unique_syntaxes_do_not_grow_memo_unbounded(monkeypatch):
    calls = _spy_tc(monkeypatch)
    names = [f"Unresolved{i}" for i in range(130)]
    m = _module("MANY", names + [names[0], names[-1]])
    fields = json.loads(JsonFormatter().format(m))["objects"]
    assert len(fields) == 132 and all("enums" not in v for v in fields.values())
    assert len(calls) == 131 and calls[-1] == ("MANY", names[-1])


async def test_enabling_manifest_during_module_write_keeps_the_emitted_module(
    tmp_path, monkeypatch
):
    conf = CompilerConfig(
        output_dir=tmp_path, cache_dir=None, emit_manifest=False, reproducible=True
    )
    compiler = MibCompiler(conf).add_reader(MockReader({"ONE-MIB": ONE_MIB}))
    original = compiler_module._atomic_write

    def enable_manifest(path, content):
        original(path, content)
        if path.name == "ONE-MIB.json":
            conf.emit_manifest = True

    monkeypatch.setattr(compiler_module, "_atomic_write", enable_manifest)
    rows = await compiler.compile("ONE-MIB")
    assert all(r.status == "compiled" for r in rows)
    manifest = json.loads((tmp_path / "manifest.json").read_bytes())
    assert [m["module"] for m in manifest["modules"]] == ["ONE-MIB"]


def test_scalar_modules_need_no_parent_path_slices():
    slices = []

    class MeasuredPath(list):
        def __getitem__(self, key):
            if isinstance(key, slice):
                slices.append(key)
            return super().__getitem__(key)

    module = _module("SCALARS", ["Integer32"] * 25)
    for obj in module.objects.values():
        obj.oid_path = MeasuredPath(obj.oid_path)
    assert derive_nodetypes(module) == dict.fromkeys(module.objects, "scalar")
    assert slices == []


@pytest.mark.parametrize("row_last", [True, False])
def test_nodetypes_keep_duplicate_oid_precedence_and_mapping_keys(row_last):
    module = MibModule(name="MIXED", language="SMIv2")
    module.types["Entry"] = MibType("Entry", "SEQUENCE")
    row = MibObject("realRow", "", [1, 3], "OBJECT-TYPE", "Entry")
    table = MibObject("table", "", [1, 3], "OBJECT-TYPE", "SEQUENCE OF Entry")
    parents = [("table", table), ("manual-key", row)]
    for key, obj in parents if row_last else reversed(parents):
        module.objects[key] = obj
    module.objects["child"] = MibObject("child", "", [1, 3, 1], "OBJECT-TYPE", "Integer32")
    module.objects["unresolved"] = MibObject(
        "unresolved", "", [1, 3, 2], "OBJECT-TYPE", "Integer32", oid_parent="missing"
    )
    assert derive_nodetypes(module) == {
        "manual-key": "scalar",
        "table": "table",
        "child": "column" if row_last else "scalar",
        "unresolved": "scalar",
    }


@pytest.mark.parametrize(
    "arcs,parent,expected",
    [([1, 3, 0, 128], None, "1.3.0.128"), ([8], "missing", None), ([], None, None)],
)
def test_runtime_oid_uses_only_resolved_numeric_path(arcs, parent, expected):
    obj = MibObject("leaf", "9.9.9", arcs, "OBJECT-TYPE", oid_parent=parent)
    assert runtime_oid(obj) == expected
    module = MibModule(name="OID-MIB", objects={"leaf": obj}, language="SMIv2")
    emitted = json.loads(JsonFormatter().format(module))["objects"]["leaf"]
    assert emitted["oid_path"] == arcs
    if expected is None:
        assert "oid" not in emitted
    else:
        assert emitted["oid"] == expected


def test_pretty_format_releases_object_payload_before_compaction(monkeypatch):
    import gc
    import weakref

    refs = []
    original_obj_dict = formats._obj_dict
    original_compact = formats._compact_int_arrays

    class TrackedDict(dict):
        pass

    def track_object(*args, **kwargs):
        result = TrackedDict(original_obj_dict(*args, **kwargs))
        refs.append(weakref.ref(result))
        return result

    def compact(data):
        # Temporary per-object dictionaries are no longer needed once the
        # serializer has produced bytes, even on a non-refcounting runtime.
        gc.collect()
        assert refs and all(ref() is None for ref in refs)
        return original_compact(data)

    monkeypatch.setattr(formats, "_obj_dict", track_object)
    monkeypatch.setattr(formats, "_compact_int_arrays", compact)
    module = _module("FORMAT-MIB", ["Integer32"] * 3)
    emitted = json.loads(JsonFormatter().format(module))
    assert [x["oid_path"] for x in emitted["objects"].values()] == [[1, 3, n] for n in (1, 2, 3)]
