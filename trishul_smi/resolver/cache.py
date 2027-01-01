"""MibModule-level compiled cache.

Stores fully-parsed MibModule objects as orjson on disk so the parse step can
be skipped on repeated runs.

Cache layout:
    {cache_dir}/compiled-python/{mib_name}.json

Invalidation:
    File mtime vs CompilerConfig.cache_ttl_days. When cache_ttl_days=0
    entries never expire. Under the fetch-first fingerprint design
    (issue #12) the source is always fetched first so its fingerprint
    can be checked. When the source is merely not-found
    (MibNotFoundError), the resolver falls back to a fingerprint-less
    cache lookup so offline compiles still work (with a "source
    unavailable" warning); transport failures never fall back.

Fingerprint invalidation (issue #12):
    Each entry additionally records ``source_fingerprint`` — the sha256 hex
    digest of the raw ASN.1 source text the module was parsed from.
    ``MibResolver`` always fetches the source first and passes the fingerprint
    to ``get()``; a mismatch is a miss, so an updated source file can never
    serve a stale entry.

    Trade-off: the cache cannot avoid fetches — it saves parsing only.
    Fetch-avoidance on cache hits was abandoned so the content fingerprint is
    always available; local reads are cheap, and the HTTP freshness machinery
    that previously justified the old name-keyed design was deleted in v0.4.8
    as dead code.
"""

from __future__ import annotations

import contextlib
import os
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar

import orjson

from trishul_smi._disk_io import namespace_guard
from trishul_smi.config import validate_mib_name
from trishul_smi.errors import MibCacheError
from trishul_smi.models.mib_module import MibModule
from trishul_smi.models.mib_object import MibObject
from trishul_smi.models.mib_type import MibType

_T = TypeVar("_T")

# Bump for incompatible payload changes or changes to parse results,
# acceptance rules, or warnings. Cache hits do not re-run the parser.
CACHE_SCHEMA_VERSION = 4

# Retry parameters for Windows WinError 5 (Access is denied) on concurrent replace().
_REPLACE_MAX_ATTEMPTS = 5
_REPLACE_BASE_DELAY_S = 0.005


def _replace_with_retry(src: Path, dst: Path) -> None:
    """Atomically replace *dst* with *src*, retrying transient Windows PermissionError.

    On Windows, concurrent ``Path.replace()`` calls targeting the same file
    can raise ``PermissionError`` (WinError 5: Access is denied) while another
    thread briefly holds a handle on the destination. Retrying with short
    exponential backoff resolves the transient contention without masking real
    permission failures.
    """
    for attempt in range(_REPLACE_MAX_ATTEMPTS):
        try:
            src.replace(dst)
            return
        except PermissionError:
            if attempt == _REPLACE_MAX_ATTEMPTS - 1:
                raise
            time.sleep(_REPLACE_BASE_DELAY_S * (2**attempt))


# ---------------------------------------------------------------------------
# Serialization helpers
# ---------------------------------------------------------------------------


def _module_to_bytes(module: MibModule, source_fingerprint: str | None = None) -> bytes:
    """Serialise MibModule to orjson bytes for the disk cache.

    Only the parsed model fields below are stored — raw ASN.1 source text is
    never cached (the MibModule no longer carries it).
    """

    def _obj(o: MibObject) -> dict[str, Any]:
        return {
            "name": o.name,
            "oid": o.oid,
            "oid_path": o.oid_path,
            "oid_parent": o.oid_parent,
            "object_type": o.object_type,
            "syntax": o.syntax,
            "max_access": o.max_access,
            "status": o.status,
            "description": o.description,
            "index": o.index,
            "augments": o.augments,
            "constraints": o.constraints,
            "units": o.units,
            "members": o.members,
            "enterprise": o.enterprise,
            "trap_number": o.trap_number,
        }

    def _typ(t: MibType) -> dict[str, Any]:
        return {
            "name": t.name,
            "base_type": t.base_type,
            "constraints": t.constraints,
            "description": t.description,
            "display_hint": t.display_hint,
            "status": t.status,
            "is_textual_convention": t.is_textual_convention,
        }

    payload: dict[str, Any] = {
        "cache_schema_version": CACHE_SCHEMA_VERSION,
        "name": module.name,
        "language": module.language,
        "imports": module.imports,
        "objects": {k: _obj(v) for k, v in module.objects.items()},
        "types": {k: _typ(v) for k, v in module.types.items()},
        "notifications": {k: _obj(v) for k, v in module.notifications.items()},
        "organization": module.organization,
        "contactinfo": module.contactinfo,
        "lastupdated": module.lastupdated,
        "revisions": module.revisions,
        "description": module.description,
        "warnings": module.warnings,
        "parser_warnings": module.deterministic_parser_warnings(),
        "aliases": module.aliases,
        "macro_body_symbols": module.macro_body_symbols,
        "referenced_symbols": module.referenced_symbols,
    }
    if source_fingerprint is not None:
        payload["source_fingerprint"] = source_fingerprint
    return orjson.dumps(payload)


def _module_from_dict(d: dict[str, Any]) -> MibModule:
    """Reconstruct a MibModule from a deserialised dict."""

    def _obj(o: dict[str, Any]) -> MibObject:
        return MibObject(
            name=o["name"],
            oid=o["oid"],
            oid_path=o.get("oid_path") or [],
            oid_parent=o.get("oid_parent"),
            object_type=o.get("object_type", ""),
            syntax=o.get("syntax"),
            max_access=o.get("max_access"),
            status=o.get("status"),
            description=o.get("description"),
            index=o.get("index"),
            augments=o.get("augments"),
            constraints=o.get("constraints"),
            units=o.get("units"),
            members=o.get("members"),
            enterprise=o.get("enterprise"),
            trap_number=o.get("trap_number"),
        )

    def _typ(t: dict[str, Any]) -> MibType:
        return MibType(
            name=t["name"],
            base_type=t.get("base_type", ""),
            constraints=t.get("constraints"),
            description=t.get("description"),
            display_hint=t.get("display_hint"),
            status=t.get("status"),
            is_textual_convention=bool(t.get("is_textual_convention", False)),
        )

    return MibModule(
        name=d["name"],
        language=d["language"],
        imports=d.get("imports", {}),
        objects={k: _obj(v) for k, v in d.get("objects", {}).items()},
        types={k: _typ(v) for k, v in d.get("types", {}).items()},
        notifications={k: _obj(v) for k, v in d.get("notifications", {}).items()},
        organization=d.get("organization"),
        contactinfo=d.get("contactinfo"),
        lastupdated=d.get("lastupdated"),
        revisions=d.get("revisions") or [],
        description=d.get("description"),
        warnings=d.get("warnings") or [],
        parser_warnings=(
            list(d["parser_warnings"])
            if "parser_warnings" in d and d["parser_warnings"] is not None
            else list(d.get("warnings") or [])
        ),
        aliases=d.get("aliases") or {},
        macro_body_symbols=d.get("macro_body_symbols") or [],
        referenced_symbols=d.get("referenced_symbols") or [],
    )


# ---------------------------------------------------------------------------
# MibCache
# ---------------------------------------------------------------------------


class MibCache:
    """Disk-backed cache for compiled MibModule objects.

    Args:
        cache_dir: Root directory for cached files.
            Compiled modules go in ``{cache_dir}/compiled-python/``.
        ttl_days: Entries older than this many days are treated as stale
            and re-fetched. ``0`` means never expire.

    Fingerprinting (issue #12):
        ``put()`` records the ``source_fingerprint`` (sha256 hex of the raw
        source text) passed by the caller; ``get()`` treats a supplied
        fingerprint that differs from the recorded one as a miss. Because the
        fingerprint can only be computed from the fetched source, the cache
        saves parsing only — it never avoids the fetch.

    Raises:
        MibCacheError: if the cache directory cannot be created (e.g.
            permission denied). Raised at construction time so the caller
            learns immediately rather than on the first cache write.
    """

    # Native ASTs are not portable across producers. Never migrate or clear
    # the old shared "compiled" directory (another runtime may still own it).
    _SUBDIR = "compiled-python"

    def __init__(self, cache_dir: Path, ttl_days: int = 7) -> None:
        self._dir = Path(os.path.realpath(cache_dir)) / self._SUBDIR
        self._ttl_seconds = ttl_days * 86_400  # 0 → never expire
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise MibCacheError(f"Cannot create cache directory {self._dir}: {exc}") from exc
        self._resolved_dir = self._dir
        self._check_namespace()

    def _check_namespace(self) -> None:
        if Path(os.path.realpath(self._dir)) != self._resolved_dir:
            raise MibCacheError(f"Cache producer directory is redirected: {self._dir}")

    def _path(self, mib_name: str) -> Path:
        validate_mib_name(mib_name)
        candidate = Path(os.path.realpath(self._dir / f"{mib_name}.json"))
        if not candidate.is_relative_to(self._resolved_dir):
            raise ValueError(
                f"Cache path for {mib_name!r} escapes cache directory {self._resolved_dir}"
            )
        return candidate

    def _is_stale(self, path: Path) -> bool:
        if self._ttl_seconds == 0:
            return False
        # st_mtime is a wall-clock timestamp, so time.time() is correct here —
        # unlike in-memory TTL checks (httpclient.py) where monotonic is safer
        # because monotonic is immune to NTP slew and VM clock jumps.
        try:
            age = time.time() - path.stat().st_mtime
        except OSError:
            # stat() failed (TOCTOU removal between is_file() and the TTL
            # check, or unreadable metadata) — treat as stale so get()
            # surfaces a miss rather than propagating.
            return True
        return age > self._ttl_seconds

    def get(
        self,
        mib_name: str,
        fingerprint: str | None = None,
        *,
        allow_permissive: bool = True,
    ) -> MibModule | None:
        """Return cached MibModule or None if absent / stale / fingerprint-mismatched."""
        with namespace_guard(self._resolved_dir):
            return self._get(mib_name, fingerprint, allow_permissive)

    def _get(
        self, mib_name: str, fingerprint: str | None, allow_permissive: bool
    ) -> MibModule | None:
        path = self._path(mib_name)
        if not path.is_file():
            return None
        if self._is_stale(path):
            with contextlib.suppress(OSError):
                path.unlink(missing_ok=True)
            return None
        try:
            data = orjson.loads(path.read_bytes())
            if not isinstance(data, dict):
                raise TypeError(f"Expected JSON object in cache, got {type(data).__name__}")
            if data.get("cache_schema_version") != CACHE_SCHEMA_VERSION:
                with contextlib.suppress(OSError):
                    path.unlink(missing_ok=True)
                return None
            recorded_fp = data.get("source_fingerprint")
            if fingerprint is not None and recorded_fp != fingerprint:
                # The raw source this entry was parsed from has changed since it
                # was cached — treat as miss (issue #12). Entries written before
                # fingerprinting (no recorded fingerprint) also miss.
                with contextlib.suppress(OSError):
                    path.unlink(missing_ok=True)
                return None
            module = _module_from_dict(data)
            # A source filename can be an alias. Its independently cached
            # declared name must still be usable as a safe output component.
            if not isinstance(module.name, str):
                raise TypeError("Cached module name must be a string")
            validate_mib_name(module.name)
        except (OSError, orjson.JSONDecodeError, KeyError, TypeError, AttributeError, ValueError):
            # Unreadable or corrupted cache file — delete and signal miss.
            # OSError covers TOCTOU (the file vanished between is_file() and
            # read_bytes()) and permission errors: a cache is an optimization,
            # so one unreadable entry must never kill a compile.
            with contextlib.suppress(OSError):
                path.unlink(missing_ok=True)
            return None
        if (
            fingerprint is None
            and not allow_permissive
            and isinstance(recorded_fp, str)
            and recorded_fp.endswith(":permissive")
        ):
            # Offline fallback in strict mode must never serve a permissive-only
            # cache entry, while preserving the valid permissive entry on disk.
            return None
        return module

    def put(self, mib_name: str, module: MibModule, source_fingerprint: str | None = None) -> None:
        """Persist a compiled MibModule to disk atomically.

        Writes to a uniquely-named temp file first (``tempfile.mkstemp``),
        then renames to the final path. ``Path.replace()`` is atomic on POSIX
        (rename(2) syscall) and best-effort on Windows. This prevents
        partially-written files if the process is killed mid-write — and
        ``mkstemp`` (unlike a predictable ``{name}.tmp`` sibling path) keeps
        two concurrent processes writing the same entry from interleaving
        bytes in one temp file before the rename (issue #20).

        ``source_fingerprint`` (sha256 hex of the raw source text, issue #12)
        is recorded in the payload so a later ``get()`` can refuse the entry
        once the source changes.
        """
        with namespace_guard(self._resolved_dir):
            self._put(mib_name, module, source_fingerprint)

    def _put(self, mib_name: str, module: MibModule, source_fingerprint: str | None) -> None:
        path = self._path(mib_name)
        fd: int | None = None
        tmp_name: str | None = None
        try:
            fd, tmp_name = tempfile.mkstemp(dir=self._dir, prefix=f"{mib_name}.", suffix=".tmp")
            with os.fdopen(fd, "wb") as fh:
                fd = None  # fd is now owned by the buffered writer
                fh.write(_module_to_bytes(module, source_fingerprint))
            _replace_with_retry(Path(tmp_name), path)  # atomic on POSIX; retry on Windows
        except OSError as exc:
            if fd is not None:
                os.close(fd)
            if tmp_name is not None:
                Path(tmp_name).unlink(missing_ok=True)
            raise MibCacheError(f"Cannot write cache for {mib_name}: {exc}") from exc

    def _transaction(self, operation: Callable[[], _T]) -> _T:
        """Hold ownership across an ordered lookup batch or declared/alias write pair."""
        with namespace_guard(self._resolved_dir):
            return operation()

    def invalidate(self, mib_name: str) -> None:
        """Remove a single cached entry."""
        with namespace_guard(self._resolved_dir):
            self._path(mib_name).unlink(missing_ok=True)

    def clear(self) -> None:
        """Delete all compiled cache files."""
        # _path checks resolved entry containment for single-entry operations;
        # do not glob a redirected producer directory in a bulk operation.
        with namespace_guard(self._resolved_dir):
            self._check_namespace()
            for f in self._dir.glob("*.json"):
                f.unlink(missing_ok=True)
