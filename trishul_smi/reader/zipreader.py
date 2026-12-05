from __future__ import annotations

import asyncio
import io
import logging
import zipfile
from dataclasses import dataclass
from pathlib import Path

from trishul_smi.errors import MibNotFoundError, MibSizeLimitError
from trishul_smi.reader.base import AbstractReader

_logger = logging.getLogger(__name__)

# Extensions tried when looking for a MIB entry inside a ZIP.
_MIB_SUFFIXES = {"", ".mib", ".txt", ".my"}

# Aggregate cap on nested-archive extraction per top-level fetch(): the sum of
# nested-archive bytes examined must not exceed this multiple of max_size.
# Per-entry reads are already bounded by max_size, but an archive holding
# arbitrarily many small nested zips would otherwise cause unbounded
# time/memory churn (bounded memory, unbounded work). MIB-entry (leaf)
# reads are deliberately excluded from the aggregate — only nested-archive
# extraction bytes count.
_NESTED_AGGREGATE_MULTIPLIER = 4


class _NestedScanBudgetError(Exception):
    """Internal sentinel: the aggregate nested-archive cap was reached.

    Raised by ``_NestedScanBudget.charge()`` in place of MibSizeLimitError:
    the 4x aggregate cap is a per-fetch heuristic, not a config error, so an
    archive of many small nested zips must degrade to a recoverable
    ``MibNotFoundError`` (the ReaderChain falls through to the next
    reader/source) rather than kill the entire compile. Per-entry
    ``max_mib_size`` overruns and hard entry/archive count caps remain
    MibSizeLimitError — those are real config/safety errors.
    """


class _NestedScanBudget:
    """Tracks nested-archive bytes and nested-archive count in one fetch() call.

    Threaded through ``_search_zipfile`` recursion rather than stored on the
    reader: ``fetch()`` may be invoked concurrently for different MIB names
    (resolver uses asyncio.gather), so the budget must be per-call.
    """

    __slots__ = ("_limit", "_used", "_max_nested_archives", "_nested_opened")

    def __init__(self, max_size: int, max_nested_archives: int) -> None:
        self._limit = _NESTED_AGGREGATE_MULTIPLIER * max_size
        self._used = 0
        self._max_nested_archives = max_nested_archives
        self._nested_opened = 0

    def charge(self, size: int) -> None:
        """Account for *size* nested-archive bytes; raise past the cap.

        Raises ``_NestedScanBudgetError`` (recoverable miss), NOT
        ``MibSizeLimitError`` (fatal config error) — see that class.
        """
        self._used += size
        if self._used > self._limit:
            raise _NestedScanBudgetError(
                f"nested-archive scan exceeds aggregate limit "
                f"{self._limit} bytes "
                f"({_NESTED_AGGREGATE_MULTIPLIER} x max_size)"
            )

    def record_nested_open(self, entry: str, source_label: str) -> None:
        """Increment the nested-archive counter and raise MibSizeLimitError if capped."""
        self._nested_opened += 1
        if self._nested_opened > self._max_nested_archives:
            raise MibSizeLimitError(
                f"nested archive count exceeds limit of {self._max_nested_archives} "
                f"at {entry} in {source_label}"
            )


@dataclass(frozen=True, slots=True)
class _ZipIndex:
    """Cached central-directory summary for a top-level ZIP archive."""

    entry_count: int
    mib_entries: dict[str, str]
    nested_zips: tuple[str, ...]


class ZipReader(AbstractReader):
    """Reads MIB files from one or more ZIP archives.

    Handles nested ZIPs in memory via ``io.BytesIO`` (no temp files written to
    disk).

    Size guard (issue #17): every read — MIB entries and nested ZIP entries,
    at every recursion depth — is bounded to ``max_size + 1`` bytes, and
    oversized content raises MibSizeLimitError, so a highly-compressed nested
    archive cannot be fully decompressed into memory (zip-bomb DoS).

    Hard structural guards: each archive is capped at ``max_entries`` entries
    (default 10,000) and each ``fetch()`` is capped at ``max_nested_archives``
    nested ZIPs opened (default 64); exceeding either raises MibSizeLimitError.

    Aggregate guard (issue #17 follow-up): the *sum* of nested-archive bytes
    examined in one ``fetch()`` is additionally capped at
    ``4 x max_size`` (``_NESTED_AGGREGATE_MULTIPLIER``) — per-entry bounds
    alone leave unbounded work for archives holding many small nested zips.
    MIB-entry (leaf) reads do not count toward the aggregate.

    Aggregate-cap trip is a RECOVERABLE miss: the budget raises
    ``_NestedScanBudgetError`` (an internal sentinel) and ``fetch()``
    converts it into ``MibNotFoundError``, so the ReaderChain falls through to
    the next reader/source. Per-entry ``max_mib_size`` overruns and hard
    structural caps remain FATAL (``MibSizeLimitError``).
    """

    def __init__(
        self,
        *zip_paths: str | Path,
        max_size: int = 10 * 1024 * 1024,
        max_entries: int = 10_000,
        max_nested_archives: int = 64,
    ) -> None:
        self._zip_paths: list[Path] = [Path(p) for p in zip_paths]
        self._max_size = max_size
        self._max_entries = max_entries
        self._max_nested_archives = max_nested_archives
        # Top-level central directory cache: zip_path -> ((mtime_ns, size), _ZipIndex)
        self._index_cache: dict[Path, tuple[tuple[int, int], _ZipIndex]] = {}

    async def fetch(self, mib_name: str) -> str:
        budget = _NestedScanBudget(self._max_size, self._max_nested_archives)
        for zip_path in self._zip_paths:
            try:
                result = await asyncio.to_thread(self._search_zip, zip_path, mib_name, budget)
            except _NestedScanBudgetError:
                # Aggregate nested-archive cap tripped mid-search: stop
                # scanning for this fetch and treat it as a recoverable
                # not-found — the ReaderChain falls through to the next
                # reader/source. The warning naming the offending archive and
                # budget was already logged at the charge site. Per-entry
                # size-limit overruns and hard count caps (MibSizeLimitError)
                # are NOT caught here — they stay fatal.
                break
            if result is not None:
                return result
        raise MibNotFoundError(
            f"MIB '{mib_name}' not found in ZIP archives: "
            + ", ".join(str(p) for p in self._zip_paths)
        )

    def _build_index(self, zf: zipfile.ZipFile) -> _ZipIndex:
        infos = zf.infolist()
        mib_entries: dict[str, str] = {}
        nested_zips: list[str] = []
        for info in infos:
            entry = info.filename
            if entry.endswith("/") or info.is_dir():
                continue
            p = Path(entry)
            if p.suffix.lower() in _MIB_SUFFIXES and p.stem not in mib_entries:
                mib_entries[p.stem] = entry
            if entry.lower().endswith(".zip"):
                nested_zips.append(entry)
        return _ZipIndex(
            entry_count=len(infos),
            mib_entries=mib_entries,
            nested_zips=tuple(nested_zips),
        )

    def _read_mib_entry(self, zf: zipfile.ZipFile, entry: str, source_label: str) -> str:
        with zf.open(entry) as fh:
            data = fh.read(self._max_size + 1)
        if len(data) > self._max_size:
            raise MibSizeLimitError(f"{entry} in {source_label} exceeds limit {self._max_size}")
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            _logger.warning(
                "%s in %s is not valid UTF-8; falling back to latin-1 decode",
                entry,
                source_label,
            )
            return data.decode("latin-1")

    def _search_nested_entries(
        self,
        zf: zipfile.ZipFile,
        nested_zips: tuple[str, ...] | list[str],
        source_label: str,
        mib_name: str,
        budget: _NestedScanBudget,
        _depth: int,
    ) -> str | None:
        if _depth >= 4:
            return None
        for entry in nested_zips:
            budget.record_nested_open(entry, source_label)
            with zf.open(entry) as fh:
                data = fh.read(self._max_size + 1)
            if len(data) > self._max_size:
                raise MibSizeLimitError(f"{entry} in {source_label} exceeds limit {self._max_size}")
            # Nested-archive extraction bytes count toward the aggregate
            # cap (per-entry bound alone leaves many-small-zips churn).
            # A trip here is recoverable: log it and let fetch() turn
            # it into MibNotFoundError so the chain falls through.
            try:
                budget.charge(len(data))
            except _NestedScanBudgetError:
                _logger.warning(
                    "nested-archive aggregate scan budget exceeded "
                    "(%d bytes) while scanning %s in %s; aborting "
                    "fetch of %r",
                    budget._limit,
                    entry,
                    source_label,
                    mib_name,
                )
                raise
            try:
                with zipfile.ZipFile(io.BytesIO(data)) as nested_zf:
                    result = self._search_zipfile(
                        nested_zf,
                        f"{source_label}!{entry}",
                        mib_name,
                        budget,
                        _depth + 1,
                    )
                    if result is not None:
                        return result
            except zipfile.BadZipFile:
                continue
        return None

    def _search_zip(
        self,
        zip_path: Path,
        mib_name: str,
        budget: _NestedScanBudget,
        _depth: int = 0,
    ) -> str | None:
        if _depth > 4:
            return None
        try:
            if not zip_path.is_file():
                return None
            st = zip_path.stat()
        except OSError:
            return None

        sig = (st.st_mtime_ns, st.st_size)
        cached = self._index_cache.get(zip_path)
        source_label = str(zip_path)

        try:
            if cached is not None and cached[0] == sig:
                index = cached[1]
                if index.entry_count > self._max_entries:
                    raise MibSizeLimitError(
                        f"{source_label} has {index.entry_count} entries, "
                        f"exceeding limit of {self._max_entries}"
                    )
                entry = index.mib_entries.get(mib_name)
                if entry is None and not index.nested_zips:
                    return None
                with zipfile.ZipFile(zip_path) as zf:
                    if entry is not None:
                        return self._read_mib_entry(zf, entry, source_label)
                    return self._search_nested_entries(
                        zf, index.nested_zips, source_label, mib_name, budget, _depth
                    )

            with zipfile.ZipFile(zip_path) as zf:
                index = self._build_index(zf)
                self._index_cache[zip_path] = (sig, index)
                if index.entry_count > self._max_entries:
                    raise MibSizeLimitError(
                        f"{source_label} has {index.entry_count} entries, "
                        f"exceeding limit of {self._max_entries}"
                    )
                entry = index.mib_entries.get(mib_name)
                if entry is not None:
                    return self._read_mib_entry(zf, entry, source_label)
                if not index.nested_zips:
                    return None
                return self._search_nested_entries(
                    zf, index.nested_zips, source_label, mib_name, budget, _depth
                )
        except zipfile.BadZipFile:
            return None

    def _search_zipfile(
        self,
        zf: zipfile.ZipFile,
        source_label: str,
        mib_name: str,
        budget: _NestedScanBudget,
        _depth: int,
    ) -> str | None:
        index = self._build_index(zf)
        if index.entry_count > self._max_entries:
            raise MibSizeLimitError(
                f"{source_label} has {index.entry_count} entries, "
                f"exceeding limit of {self._max_entries}"
            )

        entry = index.mib_entries.get(mib_name)
        if entry is not None:
            return self._read_mib_entry(zf, entry, source_label)

        if not index.nested_zips:
            return None
        return self._search_nested_entries(
            zf, index.nested_zips, source_label, mib_name, budget, _depth
        )
