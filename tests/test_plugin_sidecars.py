"""Bundle sidecars describe one canonical on-disk JSON artifact per module."""

import asyncio
import json

import pytest
from typer.testing import CliRunner

import trishul_smi.compiler as compiler_module
from tests.helpers import MockReader
from tests.test_json_bundle import ONE_MIB, TWO_MIB
from trishul_smi.cli.main import app
from trishul_smi.compiler import MibCompiler
from trishul_smi.config import CompilerConfig
from trishul_smi.errors import WriterError
from trishul_smi.output.json_fmt import JsonFormatter
from trishul_smi.output.json_ir import REPRODUCIBLE_GENERATED_AT, make_json_artifact_metadata


class Compact(JsonFormatter):
    FILE_SUFFIX = ".compact.json"

    def __init__(self):
        super().__init__(compact=True)


class Redacted(JsonFormatter):
    FILE_SUFFIX = ".redacted.json"

    def __init__(self):
        super().__init__(
            no_texts=True,
            compact=True,
            artifact_metadata=make_json_artifact_metadata(
                generated_by="redaction-plugin",
                generated_at="2001-01-01T00:00:00Z",
            ),
            permissive=True,
        )


class Second(Compact):
    FILE_SUFFIX = ".second.json"


class Wrong(JsonFormatter):
    def format(self, module):
        return b'{"module":"NOT-THE-MODULE"}'


class InstanceOverride(JsonFormatter):
    def __init__(self):
        super().__init__()
        self.format = Wrong().format


class ForeignBound(JsonFormatter):
    def __init__(self):
        super().__init__()
        self.format = JsonFormatter().format


class BrokenInit(JsonFormatter):
    def __init__(self):
        pass


class OtherSuffix(JsonFormatter):
    FILE_SUFFIX = ".foo"


class Upper(Wrong):
    FILE_SUFFIX = ".UPPER.JSON"


class MixedCase(Wrong):
    FILE_SUFFIX = ".JsOn"


class TextA:
    FILE_SUFFIX = ".txt"

    def format(self, module):
        return "first"


class TextB(TextA):
    def format(self, module):
        return "last"


class JsonA(TextA):
    FILE_SUFFIX = ".custom.json"


class JsonB(TextB):
    FILE_SUFFIX = ".custom.json"


class TrailingDot(Wrong):
    FILE_SUFFIX = ".JSON."


class ExtraDot(Wrong):
    FILE_SUFFIX = ".extra.JSON."


@pytest.fixture
def registered(tmp_path, monkeypatch):
    # Exercise the installed-distribution entry-point lookup, not a mocked registry.
    metadata = tmp_path / "sidecar_test_plugins-1.0.dist-info"
    metadata.mkdir()
    (metadata / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: sidecar-test-plugins\nVersion: 1.0\n"
    )
    names = {
        "alias": "JsonFormatter",
        "alias2": "JsonFormatter",
        "compact": "Compact",
        "second": "Second",
        "redacted": "Redacted",
        "wrong": "Wrong",
        "instance": "InstanceOverride",
        "foreign": "ForeignBound",
        "broken": "BrokenInit",
        "upper": "Upper",
        "mixed": "MixedCase",
        "other": "OtherSuffix",
        "texta": "TextA",
        "textb": "TextB",
        "jsona": "JsonA",
        "jsonb": "JsonB",
        "dot": "TrailingDot",
        "extra_dot": "ExtraDot",
    }
    (metadata / "entry_points.txt").write_text(
        "[trishul_smi.formatters]\n"
        + "".join(f"{name} = {__name__}:{attr}\n" for name, attr in names.items())
    )
    monkeypatch.syspath_prepend(tmp_path)


def compiler(cfg):
    return MibCompiler(cfg).add_reader(MockReader({"ONE-MIB": ONE_MIB, "TWO-MIB": TWO_MIB}))


@pytest.mark.parametrize("name,suffix", [("alias", ".json"), ("compact", ".compact.json")])
async def test_registered_provider_has_canonical_contents_and_sidecars(
    tmp_path, registered, name, suffix
):
    cfg = CompilerConfig(
        formats=[name],
        output_dir=tmp_path,
        cache_dir=None,
        emit_oid_index=True,
        emit_manifest=True,
        reproducible=True,
        permissive=True,
        no_texts=True,
    )
    rows = await compiler(cfg).compile("ONE-MIB")
    assert rows[0].status == "compiled"
    module_path = tmp_path / f"ONE-MIB{suffix}"
    assert rows[0].output_paths == [module_path]
    raw = module_path.read_bytes()
    if name == "compact":
        assert b"\n" not in raw
    module = json.loads(raw)
    manifest = json.loads((tmp_path / "manifest.json").read_bytes())
    index = json.loads((tmp_path / "oid_index.json").read_bytes())
    assert module["compile_mode"] == "permissive"
    assert "description" not in module["module_metadata"]
    assert (
        module["generated_at"]
        == manifest["generated_at"]
        == index["generated_at"]
        == REPRODUCIBLE_GENERATED_AT
    )
    assert manifest["modules"] == [
        {
            "module": "ONE-MIB",
            "file": module_path.name,
            "compile_mode": "permissive",
            "warning_count": 0,
        }
    ]
    assert index["oids"]["1.201"]["module"] == "ONE-MIB"


@pytest.mark.parametrize(
    "formats,idx,manifest",
    [
        (["wrong"], False, True),
        (["instance"], True, False),
        (["foreign"], False, True),
        (["broken"], True, True),
        (["other"], True, True),
        (["compact", "second"], True, True),
        (["json", "wrong"], False, True),
        (["wrong", "json"], True, False),
        (["instance", "json"], True, True),
        (["mixed", "json"], False, True),
        (["json", "compact"], True, False),
        (["upper", "json"], True, False),
    ],
)
def test_ineligible_or_ambiguous_writer_fails_before_cache_or_output(
    tmp_path, registered, formats, idx, manifest
):
    cfg = CompilerConfig(
        formats=formats,
        output_dir=tmp_path / "out",
        cache_dir=tmp_path / "cache",
        emit_oid_index=idx,
        emit_manifest=manifest,
    )
    with pytest.raises(ValueError, match="formatter|formatters|JSON output"):
        MibCompiler(cfg)
    assert not cfg.output_dir.exists() and not cfg.cache_dir.exists()


@pytest.mark.parametrize(
    "formats",
    [
        ["compact", "json"],
        ["json", "compact"],
        ["upper", "json"],
        ["json", "alias"],
        ["alias", "alias2"],
    ],
)
async def test_primary_only_in_manifest_and_equivalent_aliases(tmp_path, registered, formats):
    cfg = CompilerConfig(
        formats=formats,
        output_dir=tmp_path,
        cache_dir=None,
        emit_manifest=True,
        emit_oid_index=True,
    )
    rows = await compiler(cfg).compile("ONE-MIB")
    assert rows[0].status == "compiled" and len(rows[0].output_paths) == 2
    assert json.loads((tmp_path / "manifest.json").read_bytes())["modules"] == [
        {"module": "ONE-MIB", "file": "ONE-MIB.json"}
    ]
    assert (tmp_path / "oid_index.json").is_file()


@pytest.mark.parametrize(
    "formats,works",
    [
        (["alias"], True),
        (["json"], True),
        (["compact"], False),
        (["wrong"], False),
        (["json", "wrong"], False),
        (["json", "upper"], False),
    ],
)
async def test_enable_index_while_writing(tmp_path, registered, monkeypatch, formats, works):
    cfg = CompilerConfig(formats=formats, output_dir=tmp_path, cache_dir=None)
    c = compiler(cfg)
    write = compiler_module._atomic_write

    def enable(path, content):
        write(path, content)
        cfg.emit_oid_index = True

    monkeypatch.setattr(compiler_module, "_atomic_write", enable)
    if works:
        await c.compile("ONE-MIB")
        assert (
            json.loads((tmp_path / "oid_index.json").read_bytes())["oids"]["1.201"]["module"]
            == "ONE-MIB"
        )
    else:
        with pytest.raises(ValueError):
            await c.compile("ONE-MIB")
        assert (
            not (tmp_path / "manifest.json").exists() and not (tmp_path / "oid_index.json").exists()
        )


async def test_ordinary_override_unchanged_without_sidecars(tmp_path, registered):
    cfg = CompilerConfig(formats=["instance"], output_dir=tmp_path, cache_dir=None)
    await compiler(cfg).compile("ONE-MIB")
    assert json.loads((tmp_path / "ONE-MIB.json").read_bytes()) == {"module": "NOT-THE-MODULE"}


async def test_dry_run_never_writes_sidecars(tmp_path, registered):
    cfg = CompilerConfig(
        formats=["compact"],
        output_dir=tmp_path / "out",
        cache_dir=None,
        emit_oid_index=True,
        emit_manifest=True,
        dry_run=True,
    )
    rows = await compiler(cfg).compile("ONE-MIB")
    assert rows[0].status == "compiled" and rows[0].output_paths == []
    assert not cfg.output_dir.exists()


async def test_registered_provider_has_private_metadata_and_context_per_call(
    tmp_path, registered, monkeypatch
):
    cfg = CompilerConfig(
        formats=["compact"], output_dir=tmp_path, cache_dir=None, emit_manifest=True
    )
    c = compiler(cfg)
    made = []
    original = compiler_module.make_json_artifact_metadata

    def stamped(*args, **kwargs):
        from dataclasses import replace

        value = replace(original(*args, **kwargs), generated_at=f"run-{len(made)}")
        made.append(value.generated_at)
        return value

    monkeypatch.setattr(compiler_module, "make_json_artifact_metadata", stamped)
    await asyncio.gather(c.compile("ONE-MIB"), c.compile("TWO-MIB"))
    seen = {json.loads(p.read_bytes())["generated_at"] for p in tmp_path.glob("*.compact.json")}
    assert seen == set(made) == {"run-0", "run-1"}


def test_registered_provider_cli(tmp_path, registered):
    source = tmp_path / "mibs"
    source.mkdir()
    (source / "ONE-MIB.mib").write_text(ONE_MIB)
    out = tmp_path / "out"
    result = CliRunner().invoke(
        app,
        [
            "compile",
            "ONE-MIB",
            "-d",
            str(source),
            "-o",
            str(out),
            "--format",
            "compact",
            "--emit-manifest",
            "--emit-oid-index",
            "--cache-dir",
            "",
            "--reproducible",
        ],
    )
    assert result.exit_code == 0, result.output
    assert json.loads((out / "manifest.json").read_bytes())["modules"] == [
        {"module": "ONE-MIB", "file": "ONE-MIB.compact.json"}
    ]


async def test_imported_enum_through_file_alias_in_canonical_subclass(tmp_path, registered):
    provider = """ACTUAL-TYPES DEFINITIONS ::= BEGIN
DeviceState ::= INTEGER { up(1), down(2) }
END"""
    consumer = """CONSUMER DEFINITIONS ::= BEGIN
IMPORTS OBJECT-TYPE FROM SNMPv2-SMI DeviceState FROM PROVIDER-FILE;
state OBJECT-TYPE
    SYNTAX DeviceState
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "State"
    ::= { 1 3 6 }
END"""
    cfg = CompilerConfig(
        formats=["compact"], output_dir=tmp_path, cache_dir=None, emit_manifest=True
    )
    rows = (
        await MibCompiler(cfg)
        .add_reader(MockReader({"CONSUMER": consumer, "PROVIDER-FILE": provider}))
        .compile("CONSUMER")
    )
    assert {r.name: r.status for r in rows} == {"CONSUMER": "compiled", "ACTUAL-TYPES": "compiled"}
    mod = json.loads((tmp_path / "CONSUMER.compact.json").read_bytes())
    assert mod["objects"]["state"]["enums"] == {"up": 1, "down": 2}


async def test_registered_broken_without_sidecars_remains_a_formatter_warning(tmp_path, registered):
    cfg = CompilerConfig(formats=["broken"], output_dir=tmp_path, cache_dir=None)
    (row,) = await compiler(cfg).compile("ONE-MIB")
    assert row.status == "compiled" and row.output_paths == []
    assert any("formatter error" in warning for warning in row.warnings)


async def test_plugin_output_write_error_does_not_publish_sidecars(
    tmp_path, registered, monkeypatch
):
    cfg = CompilerConfig(
        formats=["compact"],
        output_dir=tmp_path,
        cache_dir=None,
        emit_oid_index=True,
        emit_manifest=True,
    )
    c = compiler(cfg)

    def cannot_write(path, content):
        assert path.name == "ONE-MIB.compact.json"
        raise OSError("test write failed")

    monkeypatch.setattr(compiler_module, "_atomic_write", cannot_write)
    with pytest.raises(WriterError, match="test write failed"):
        await c.compile("ONE-MIB")
    assert not (tmp_path / "manifest.json").exists() and not (tmp_path / "oid_index.json").exists()


@pytest.mark.parametrize(
    "formats,bundle,caller",
    [
        (["redacted"], False, False),
        (["redacted"], False, True),
        (["redacted"], True, False),
        (["redacted"], True, True),
        (["json", "redacted"], True, False),
        (["json", "redacted"], False, False),
    ],
)
async def test_redacted_subclass_does_not_leak_and_preserves_ordinary_metadata(
    tmp_path, registered, formats, bundle, caller
):
    cfg = CompilerConfig(
        formats=formats,
        output_dir=tmp_path,
        cache_dir=None,
        emit_manifest=bundle,
        emit_oid_index=bundle,
        reproducible=True,
        no_texts=caller,
    )
    await compiler(cfg).compile("ONE-MIB")
    data = (tmp_path / "ONE-MIB.redacted.json").read_bytes()
    assert b"\n" not in data
    mod = json.loads(data)
    for field in ("organization", "contactinfo", "description"):
        assert field not in mod["module_metadata"]
    if bundle and formats == ["redacted"]:
        assert mod["generated_at"] == REPRODUCIBLE_GENERATED_AT
        assert mod["generated_by"] == "trishul-smi"
        assert json.loads((tmp_path / "manifest.json").read_bytes())["modules"] == [
            {"module": "ONE-MIB", "file": "ONE-MIB.redacted.json"}
        ]
        assert "compile_mode" not in mod
    else:
        assert mod["generated_at"] == "2001-01-01T00:00:00Z"
        assert mod["generated_by"] == "redaction-plugin"
        assert mod["compile_mode"] == "permissive"


@pytest.mark.parametrize(
    "formats,before,after,expected",
    [
        (["json"], False, True, True),
        (["json"], True, False, False),
        (["alias"], False, True, True),
        (["alias"], True, False, False),
        (["json", "compact"], True, False, True),
    ],
)
async def test_live_manifest_flag_during_index_write(
    tmp_path, registered, monkeypatch, formats, before, after, expected
):
    cfg = CompilerConfig(
        formats=formats,
        output_dir=tmp_path,
        cache_dir=None,
        emit_manifest=before,
        emit_oid_index=True,
    )
    c = compiler(cfg)
    original = compiler_module._atomic_write

    def flip(path, content):
        original(path, content)
        if path.name == "oid_index.json":
            cfg.emit_manifest = after

    monkeypatch.setattr(compiler_module, "_atomic_write", flip)
    await c.compile("ONE-MIB")
    assert (tmp_path / "oid_index.json").is_file()
    assert (tmp_path / "manifest.json").is_file() is expected
    if expected:
        assert json.loads((tmp_path / "manifest.json").read_bytes())["sidecars"] == {
            "oid_index": "oid_index.json"
        }


async def test_late_subclass_manifest_errors_explicitly_without_leak(
    tmp_path, registered, monkeypatch
):
    cfg = CompilerConfig(formats=["redacted"], output_dir=tmp_path, cache_dir=None)
    c = compiler(cfg)
    original = compiler_module._atomic_write

    def enable(path, content):
        original(path, content)
        cfg.emit_manifest = True

    monkeypatch.setattr(compiler_module, "_atomic_write", enable)
    with pytest.raises(ValueError, match="before compile"):
        await c.compile("ONE-MIB")
    mod = json.loads((tmp_path / "ONE-MIB.redacted.json").read_bytes())
    assert "organization" not in mod["module_metadata"]
    assert mod["generated_by"] == "redaction-plugin"
    assert not (tmp_path / "manifest.json").exists()


async def test_late_subclass_flags_between_runs_bind_fresh_context(tmp_path, registered):
    cfg = CompilerConfig(
        formats=["redacted"], output_dir=tmp_path, cache_dir=None, reproducible=True
    )
    c = compiler(cfg)
    await c.compile("ONE-MIB")
    cfg.emit_manifest = True
    await c.compile("ONE-MIB")
    mod = json.loads((tmp_path / "ONE-MIB.redacted.json").read_bytes())
    assert mod["generated_at"] == REPRODUCIBLE_GENERATED_AT
    assert "organization" not in mod["module_metadata"]
    assert (tmp_path / "manifest.json").is_file()


@pytest.mark.parametrize(
    "fmt,bundle", [("json", False), ("json", True), ("alias", True), ("compact", True)]
)
@pytest.mark.parametrize("option", ["no_texts", "reproducible"])
async def test_render_options_changed_by_reader(tmp_path, registered, fmt, bundle, option):
    cfg = CompilerConfig(
        formats=[fmt],
        output_dir=tmp_path,
        cache_dir=None,
        emit_manifest=bundle,
        emit_oid_index=bundle,
    )

    class UpdateOnFetch(MockReader):
        async def fetch(self, name):
            setattr(cfg, option, True)
            return await super().fetch(name)

    (row,) = (
        await MibCompiler(cfg).add_reader(UpdateOnFetch({"ONE-MIB": ONE_MIB})).compile("ONE-MIB")
    )
    mod = json.loads(row.output_paths[0].read_bytes())
    assert row.status == "compiled"
    if option == "no_texts":
        assert {"organization", "contactinfo", "description"}.isdisjoint(mod["module_metadata"])
    else:
        assert mod["generated_at"] == REPRODUCIBLE_GENERATED_AT
        if bundle:
            for name in ("manifest.json", "oid_index.json"):
                assert (
                    json.loads((tmp_path / name).read_bytes())["generated_at"]
                    == mod["generated_at"]
                )


@pytest.mark.parametrize(
    "formats,manifest,suffix",
    [
        (["texta", "json", "textb"], False, ".txt"),
        (["json", "texta", "textb"], True, ".txt"),
        (["jsona", "jsonb", "json"], True, ".custom.json"),
    ],
)
async def test_shared_supplemental_destination_keeps_last_writer(
    tmp_path, registered, formats, manifest, suffix
):
    cfg = CompilerConfig(
        formats=formats,
        output_dir=tmp_path,
        cache_dir=None,
        emit_manifest=manifest,
        emit_oid_index=True,
    )
    (row,) = await compiler(cfg).compile("ONE-MIB")
    assert row.status == "compiled"
    assert (tmp_path / f"ONE-MIB{suffix}").read_text() == "last"
    assert json.loads((tmp_path / "ONE-MIB.json").read_bytes())["module"] == "ONE-MIB"
    assert (
        json.loads((tmp_path / "oid_index.json").read_bytes())["oids"]["1.201"]["module"]
        == "ONE-MIB"
    )
    if manifest:
        assert (
            json.loads((tmp_path / "manifest.json").read_bytes())["modules"][0]["file"]
            == "ONE-MIB.json"
        )


@pytest.mark.parametrize(
    "formats,manifest,reason",
    [
        (["json", "dot"], True, "conflicting output suffix"),
        (["dot", "alias"], False, "conflicting output suffix"),
        (["json", "extra_dot"], False, "require emit_manifest"),
        (["json", "jsona", "jsonb"], False, "require emit_manifest"),
    ],
)
def test_portable_primary_or_extra_json_requires_safe_bundle(
    tmp_path, registered, formats, manifest, reason
):
    cfg = CompilerConfig(
        formats=formats,
        output_dir=tmp_path / "out",
        cache_dir=tmp_path / "cache",
        emit_manifest=manifest,
        emit_oid_index=True,
    )
    with pytest.raises(ValueError, match=reason):
        MibCompiler(cfg)
    assert not cfg.output_dir.exists() and not cfg.cache_dir.exists()
