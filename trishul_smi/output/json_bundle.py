"""Helpers for optional JSON bundle sidecars.

For v0.4.1, module JSON remains the source of truth. Sidecars such as
``manifest.json`` are additive metadata derived from the emitted module files.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import orjson

from trishul_smi.models.mib_module import MibModule
from trishul_smi.models.mib_object import MibObject
from trishul_smi.output.json_contract import derive_nodetypes, object_class, runtime_oid
from trishul_smi.output.json_ir import JsonArtifactMetadata

MANIFEST_FILENAME = "manifest.json"
OID_INDEX_FILENAME = "oid_index.json"


@dataclass(frozen=True, slots=True)
class JsonModuleArtifact:
    """A successfully emitted JSON module file inside a bundle directory."""

    module: str
    file: str
    module_data: MibModule


def _final_artifacts(modules: list[JsonModuleArtifact]) -> list[JsonModuleArtifact]:
    """Collapse duplicate artifact writes to the final on-disk file set.

    Alias inputs may compile the same module more than once, overwriting the
    same ``{module}.json`` output file. Sidecars must describe the final output
    directory contents, so the last artifact for each file wins.
    """
    final_by_file: dict[str, JsonModuleArtifact] = {}
    for artifact in modules:
        final_by_file[artifact.file] = artifact
    return sorted(final_by_file.values(), key=lambda artifact: (artifact.module, artifact.file))


def build_manifest_bytes(
    artifact_metadata: JsonArtifactMetadata,
    modules: list[JsonModuleArtifact],
    *,
    oid_index_filename: str | None = None,
) -> bytes:
    """Return the deterministic ``manifest.json`` payload."""
    artifacts = _final_artifacts(modules)
    sidecars: dict[str, str] = {}
    if oid_index_filename is not None:
        sidecars["oid_index"] = oid_index_filename

    payload: dict[str, Any] = {
        "schema_version": artifact_metadata.schema_version,
        "producer_version": artifact_metadata.producer_version,
        "generated_by": artifact_metadata.generated_by,
        "generated_at": artifact_metadata.generated_at,
        "modules": [{"module": artifact.module, "file": artifact.file} for artifact in artifacts],
    }
    if sidecars:
        payload["sidecars"] = sidecars
    return orjson.dumps(payload, option=orjson.OPT_INDENT_2)


def _oid_sort_key(
    oid: str,
) -> tuple[int, tuple[int, ...]] | tuple[int, tuple[tuple[int, int | str], ...]]:
    try:
        return (0, tuple(map(int, oid.split("."))))
    except ValueError:
        parts: list[tuple[int, int | str]] = []
        for part in oid.split("."):
            if part.isdigit():
                parts.append((0, int(part)))
            else:
                parts.append((1, part))
        return (1, tuple(parts))


def _oid_index_entry(
    module_name: str,
    obj: MibObject,
    nodetypes: dict[str, str],
) -> dict[str, str]:
    entry: dict[str, str] = {
        "module": module_name,
        "object": obj.name,
        "class": object_class(obj.object_type),
        "object_type": obj.object_type,
    }
    if obj.object_type == "OBJECT-TYPE":
        entry["nodetype"] = nodetypes.get(obj.name, "scalar")
    return entry


def build_oid_index_bytes(
    artifact_metadata: JsonArtifactMetadata,
    modules: list[JsonModuleArtifact],
) -> bytes:
    """Return the deterministic ``oid_index.json`` payload."""
    artifacts = _final_artifacts(modules)
    oid_map: dict[str, dict[str, str]] = {}
    duplicate_oids: set[str] = set()

    for artifact in artifacts:
        nodetypes = derive_nodetypes(artifact.module_data)
        for obj in artifact.module_data.objects.values():
            oid = runtime_oid(obj)
            if oid is None:
                continue
            _merge_oid_index_entry(
                oid_map,
                duplicate_oids,
                oid,
                _oid_index_entry(artifact.module, obj, nodetypes),
            )
        for notif in artifact.module_data.notifications.values():
            oid = runtime_oid(notif)
            if oid is None:
                continue
            _merge_oid_index_entry(
                oid_map,
                duplicate_oids,
                oid,
                _oid_index_entry(artifact.module, notif, nodetypes),
            )

    payload: dict[str, Any] = {
        "schema_version": artifact_metadata.schema_version,
        "producer_version": artifact_metadata.producer_version,
        "generated_by": artifact_metadata.generated_by,
        "generated_at": artifact_metadata.generated_at,
        "oids": {
            oid: entry
            for oid, entry in sorted(oid_map.items(), key=lambda item: _oid_sort_key(item[0]))
        },
    }
    return orjson.dumps(payload, option=orjson.OPT_INDENT_2)


def _merge_oid_index_entry(
    oid_map: dict[str, dict[str, str]],
    duplicate_oids: set[str],
    oid: str,
    entry: dict[str, str],
) -> None:
    """Store a unique runtime OID entry or drop ambiguous duplicates.

    ``oid_index.json`` is an optional accelerator, so ambiguous duplicate OIDs
    are omitted rather than forcing consumers to pick an arbitrary winner.
    """
    if oid in duplicate_oids:
        return

    if oid in oid_map:
        duplicate_oids.add(oid)
        oid_map.pop(oid, None)
        return

    oid_map[oid] = entry
