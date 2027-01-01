"""MibResolver: fetch, parse, and order MIB modules by dependency.

Architecture
------------
The resolver performs a BFS over the MIB import graph:

    1. Start with the requested MIB name(s).
    2. Fetch the raw text for every pending MIB *concurrently* via
       asyncio.gather (gated by a bounded asyncio.Semaphore).
    3. Check the compiled cache (MibCache) with the sha256 fingerprint of the
       fetched text — a hit skips parsing. The source is always fetched so an
       updated file can never serve a stale entry; the cache saves parsing
       only (issue #12).
    4. Parse all cache-missing texts in the wave as a single batched
       off-loop worker call via the persistent module-level ThreadPoolExecutor
       (``_PARSE_EXECUTOR``), avoiding Python GIL contention and collapsing
       N asyncio wakeups into 1 while keeping the event loop responsive.
    5. Collect imports from every module resolved in the current wave
       (cache hits and newly fetched modules); add unseen names to the next
       wave.
    6. Repeat until the import closure is complete.
    7. Topological-sort (Kahn's) the full set and return in order.

Error handling
--------------
- Fetch/parse failures are collected per-module and reported together
  as .errors on ResolveResult rather than aborting mid-run.
- MibSizeLimitError propagates immediately (it is a configuration error).
- Circular import dependencies do not abort resolution (issue #45):
  acyclic modules sort first, cyclic modules are appended in deterministic
  sorted order with a per-module warning, and ``ResolveResult.cycle_members``
  records the cycle participants.
- Failed modules' transitive dependencies are not explored: if module A
  fails to fetch or parse, A's imports are never queued. Callers should
  not assume all reachable dependencies will appear in ResolveResult.errors.
- A true source not-found (MibNotFoundError) first checks the disk cache:
  a warm (non-expired) entry is served with a "source unavailable" warning,
  so offline/air-gapped compiles keep working (L1). Only genuine not-found
  gets this fallback — transport failures (NetworkError and friends) always
  surface as per-module errors and never mask stale cache behind a
  reachable-but-broken source.
- A fallback-served entry is a last resort, so it never blocks a genuine
  fresh fetch: if the real source for a fallback-served declared name is
  fetchable in the same wave, the fresh content replaces the stale entry
  (with a collision warning) instead of being silently discarded (M1). If
  that fresh source fails to parse, the fallback-served entry is kept and
  the parse failure is reported as a warning on it — the module still
  appears exactly once, as served/cached.
"""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import TypeVar

from trishul_smi._disk_io import run_disk_io
from trishul_smi.config import validate_mib_name
from trishul_smi.errors import MibNotFoundError, MibSizeLimitError
from trishul_smi.models.mib_module import MibModule
from trishul_smi.parser._constants import BASE_MIBS
from trishul_smi.parser.smi_parser import _PARSE_EXECUTOR, SmiParser
from trishul_smi.reader.base import FetchProtocol
from trishul_smi.resolver.cache import MibCache
from trishul_smi.resolver.dependency import topological_sort_with_cycles

_DEFAULT_MAX_FETCH_CONCURRENCY = 16


def source_fingerprint(text: str) -> str:
    """sha256 hex digest of the raw source text (issue #12 / #42).

    The digest is the cache's second key factor: entries are name-keyed but
    additionally record the fingerprint of the text they were parsed from, so
    an updated MIB file can never be served stale content. Also shared with
    ``trishul_smi.lint`` as the ``--fix`` source-identity guard (issue #36).
    """
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# Backwards-compatible alias for callers that imported the pre-v0.5.5 private name.
_source_fingerprint = source_fingerprint


def _cache_fingerprint(fingerprint: str, permissive: bool) -> str:
    """Namespace the disk-cache fingerprint when permissive mode is enabled.

    Keeps the public 1-arg ``source_fingerprint(text)`` unchanged while
    preventing a module parsed under ``permissive=True`` from leaking into a
    strict (``permissive=False``) compile sharing the same ``cache_dir``.
    """
    return f"{fingerprint}:permissive" if permissive else fingerprint


_T = TypeVar("_T")


async def _cache_io(cache: MibCache, operation: Callable[[], _T]) -> _T:
    if type(cache) is MibCache:
        return await run_disk_io(cache._transaction, operation)
    # Public MibResolver accepts caller-supplied cache implementations. Do not
    # move their callbacks, possibly loop-affine, to another thread.
    return operation()


def _lookup_sources(
    cache: MibCache, fingerprints: dict[str, str], permissive: bool
) -> dict[str, MibModule]:
    return {
        name: module
        for name, fingerprint in fingerprints.items()
        if (module := cache.get(name, _cache_fingerprint(fingerprint, permissive))) is not None
    }


def _put_requested(cache: MibCache, name: str, module: MibModule, fingerprint: str) -> None:
    cache.put(module.name, module, fingerprint)
    if module.name != name:
        cache.put(name, module, fingerprint)


def _parse_wave_batch(
    parser: SmiParser,
    items: list[tuple[str, str]],
    permissive: bool = False,
) -> dict[str, MibModule | Exception]:
    """Parse a wave's cache-missing MIBs sequentially on one worker thread.

    Lark parsing is 100% CPU-bound Python, so dispatching N separate worker
    tasks per wave causes GIL thrashing across threads plus N event-loop
    wakeups. Batching the wave into one off-loop executor call eliminates both
    while keeping embedded async servers completely responsive.
    """
    results: dict[str, MibModule | Exception] = {}
    for name, text in items:
        try:
            results[name] = (
                parser.parse(text, permissive=True) if permissive else parser.parse(text)
            )
        except Exception as exc:  # noqa: BLE001
            results[name] = exc
    return results


@dataclass
class ResolveResult:
    """Returned by MibResolver.resolve()."""

    modules: list[MibModule] = field(default_factory=list)
    """All successfully resolved modules in dependency order."""
    errors: dict[str, Exception] = field(default_factory=dict)
    """Modules that failed to fetch or parse: {mib_name: exception}."""
    aliases: dict[str, str] = field(default_factory=dict)
    """Requested name -> declared name for misnamed MIB files (issue #21).

    ``modules`` is keyed (conceptually) by declared name; entries here map a
    name the caller/reader used to the declared name the module actually
    carries, so callers can tell explicit requests from transitive deps even
    when the requested name and declared name differ.
    """
    cached: set[str] = field(default_factory=set)
    """Declared names served from the disk cache this run (issue #15).

    These modules were loaded from ``MibCache`` rather than re-parsed, so
    callers can surface a distinct ``cached`` status instead of ``compiled``.
    Includes modules served by the offline fallback (a warm cache entry used
    because the source was unreachable — L1).
    """
    source_fingerprints: dict[str, str] = field(default_factory=dict)
    """Declared module name -> sha256 fingerprint of the source that produced it.

    Recorded whenever a live source was fetched (fresh parse, cache hit, or
    the v0.5.0 M1 fallback-replacement). Modules served from the OFFLINE
    cache fallback (source unreachable) have no entry — the lint ``--fix``
    source-identity guard treats a missing fingerprint as unfixable (issue
    #36): a local file that differs from the resolved source must never be
    edited.
    """
    source_paths: dict[str, Path] = field(default_factory=dict)
    """Declared module name -> local filesystem path of the source file that
    supplied it (issue C2).

    Recorded whenever a LIVE LOCAL source was fetched (fresh parse, cache
    hit, or the M1 fallback-replacement): the path is returned atomically
    alongside the fetched text by the winning reader (or via ``local_path()``
    for custom readers implementing only ``fetch()``), so a misnamed file
    (stem != declared module name) is mapped to its real file.
    HTTP/ZIP-sourced modules and modules served by the offline cache
    fallback have no entry. A module that FAILED to parse is recorded under
    its requested name so the watch engine can keep polling the broken file.
    """
    cycle_members: list[str] = field(default_factory=list)
    """Sorted declared names of modules participating in circular imports
    (issue #45). Empty when the resolved import graph is acyclic.
    """

    @property
    def ok(self) -> bool:
        """True when no errors occurred."""
        return not self.errors


class MibResolver:
    """Resolves a set of MIB names to a topologically-ordered list of
    MibModule objects, fetching transitive dependencies automatically.

    Args:
        reader: Any object satisfying FetchProtocol (AbstractReader subclass
                or ReaderChain). Typed as FetchProtocol so mypy validates the
                .fetch() contract without requiring inheritance.
        parser: A SmiParser instance (create once, reuse — grammar is cached).
        cache:  Optional MibCache. When provided, compiled modules are read
                from / written to disk, skipping re-parse on subsequent runs
                (the source is still fetched so its content fingerprint can
                be checked — issue #12). When the source is unreachable
                (MibNotFoundError), a warm cache entry is served instead of
                failing the compile (offline fallback, L1).
        max_fetch_concurrency: Maximum concurrent reader fetches per wave
                (default 16).
    """

    def __init__(
        self,
        reader: FetchProtocol,
        parser: SmiParser,
        cache: MibCache | None = None,
        *,
        max_fetch_concurrency: int = _DEFAULT_MAX_FETCH_CONCURRENCY,
        permissive: bool = False,
    ) -> None:
        if max_fetch_concurrency < 1:
            raise ValueError("max_fetch_concurrency must be >= 1")
        self._reader = reader
        self._parser = parser
        self._cache = cache
        self._max_fetch_concurrency = max_fetch_concurrency
        self._permissive = permissive

    def _record_module(
        self,
        fetched: dict[str, MibModule],
        declared_by: dict[str, str],
        resolved_this_wave: set[str],
        errors: dict[str, Exception],
        cached: set[str],
        requested: str,
        module: MibModule,
        *,
        from_cache: bool,
    ) -> None:
        """Key a resolved module by its DECLARED name, warning on duplicates.

        Two requested files can declare the same module name (issue #25): the
        later one silently wins today, dropping the first file's content.
        Emit a collision warning on the surviving module (same style as the
        ``_reconcile_name`` mismatch warning), naming the discarded requested
        file, and record which requested file filled each declared name.
        """
        if module.name in fetched:
            discarded = declared_by.get(module.name, "another requested file")
            warning = (
                f"Module name collision: both {discarded!r} and {requested!r} "
                f"declare {module.name!r}; using {requested!r} and discarding "
                f"{discarded!r}."
            )
            if warning not in module.warnings:
                module.warnings.append(warning)
        fetched[module.name] = module
        declared_by[module.name] = requested
        resolved_this_wave.add(module.name)
        # Content and cache status are recorded together: whichever module
        # survives a declared-name collision also decides whether the
        # surviving content was served from the disk cache (issue #82).
        if from_cache:
            cached.add(module.name)
        else:
            cached.discard(module.name)
        # Clear any earlier error recorded for this declared name in the same
        # wave (e.g. B-MIB failed to fetch, then Z-FILE declared B-MIB) so a
        # module never appears in both ResolveResult.modules and .errors.
        errors.pop(module.name, None)

    def _reconcile_name(
        self,
        aliases: dict[str, str],
        requested: str,
        module: MibModule,
    ) -> None:
        """Record a requested->declared alias when a file is misnamed.

        Misnamed MIB files (file fetched as ``requested`` whose ASN.1 header
        declares ``module.name``) are the root cause of issue #21: dependents
        importing the *declared* name miss the module in ``fetched`` and cause
        a phantom fetch. Recording the alias here lets dependency discovery,
        cache keying, output naming, and ``is_dependency`` all agree on the
        declared name.

        The mismatch warning is appended to ``module.warnings`` so it surfaces
        through CompileResult.warnings in the CLI.
        """
        if module.name == requested:
            return
        aliases[requested] = module.name
        # Carry the alias on the module itself so later consumers that only
        # receive the resolved modules (e.g. oid_resolver.resolve_oids, which
        # the compiler calls with the module list) can still map an importer's
        # alias-named provider back to the declared name (issue #39).
        module.aliases[requested] = module.name
        warning = (
            f"Module requested as {requested!r} but declares itself as "
            f"{module.name!r}; using the declared name."
        )
        if warning not in module.warnings:
            module.warnings.append(warning)

    async def resolve(self, mib_names: list[str]) -> ResolveResult:
        """Fetch and parse ``mib_names`` and all transitive dependencies.

        Returns:
            ResolveResult with .modules in topological order, .errors
            for anything that failed, and .cached for names served from the
            disk cache.
        """
        for mib_name in mib_names:
            validate_mib_name(mib_name)

        loop = asyncio.get_running_loop()
        fetch_sem = asyncio.Semaphore(self._max_fetch_concurrency)
        fetch_with_source = getattr(self._reader, "fetch_with_source", None)

        async def _fetch_one(mib_name: str) -> tuple[str, Path | None]:
            async with fetch_sem:
                if callable(fetch_with_source):
                    text, path = await fetch_with_source(mib_name)
                    return text, path
                text = await self._reader.fetch(mib_name)
                return text, self._reader.local_path(mib_name)

        fetched: dict[str, MibModule] = {}
        errors: dict[str, Exception] = {}
        cached: set[str] = set()
        # Explicit requests are always honoured; BASE_MIBS filter applies only
        # to transitive dependency resolution so that well-known infrastructure
        # MIBs are skipped when pulled in as deps but still compiled when the
        # user explicitly asks for them.
        pending: set[str] = set(mib_names)
        aliases: dict[str, str] = {}
        declared_by: dict[str, str] = {}
        fallback_served: set[str] = set()
        source_fps: dict[str, str] = {}
        source_paths: dict[str, Path] = {}

        while pending:
            # --- Queue the wave: fetch raw text first (issue #12) ---
            resolved_this_wave: set[str] = set()
            still_pending: set[str] = set(pending)

            if still_pending:
                # --- Bounded concurrent fetch, then parallel parse ---
                names_ordered = sorted(still_pending)
                fetch_results = await asyncio.gather(
                    *[_fetch_one(name) for name in names_ordered],
                    return_exceptions=True,
                )

                # Pre-check fingerprints and cache hits, then parse all
                # cache-missing fetched texts in one batched off-loop worker call.
                fingerprints = {
                    name: source_fingerprint(result[0])
                    for name, result in zip(names_ordered, fetch_results, strict=True)
                    if isinstance(result, tuple)
                }
                cache_hits: dict[str, MibModule] = {}
                if self._cache is not None and fingerprints:
                    cache_hits = await _cache_io(
                        self._cache,
                        partial(_lookup_sources, self._cache, fingerprints, self._permissive),
                    )
                to_parse = [
                    (name, result[0])
                    for name, result in zip(names_ordered, fetch_results, strict=True)
                    if isinstance(result, tuple) and name not in cache_hits
                ]

                parsed_results: dict[str, MibModule | Exception] = {}
                if to_parse:
                    parsed_results = await loop.run_in_executor(
                        _PARSE_EXECUTOR,
                        _parse_wave_batch,
                        self._parser,
                        to_parse,
                        self._permissive,
                    )

                # Process results deterministically in sorted wave order.
                for name, result in zip(names_ordered, fetch_results, strict=True):
                    if name in resolved_this_wave:
                        # A file earlier in this wave declared this requested
                        # name (e.g. "A" declares B-MIB while B-MIB was also
                        # requested and cannot be fetched). The declared-name
                        # copy is authoritative — skip so we do not report the
                        # module as both compiled and missing (issue #25).
                        if isinstance(result, tuple):
                            _, fresh_path = result
                            if name in fallback_served:
                                # Prefer the genuine fresh fetch over the
                                # offline cache fallback entry (v0.5.0 M1).
                                if name in cache_hits:
                                    fresh_module = cache_hits[name]
                                else:
                                    parsed = parsed_results[name]
                                    if isinstance(parsed, Exception):
                                        kept = fetched[name]
                                        warning = (
                                            f"fresh source for {name!r} failed to "
                                            f"parse; keeping the cached fallback "
                                            f"copy ({parsed})"
                                        )
                                        if warning not in kept.warnings:
                                            kept.warnings.append(warning)
                                        continue
                                    fresh_module = parsed
                                fingerprint = fingerprints[name]
                                if self._cache is not None and name not in cache_hits:
                                    cache_fp = _cache_fingerprint(fingerprint, self._permissive)
                                    await _cache_io(
                                        self._cache,
                                        partial(
                                            _put_requested,
                                            self._cache,
                                            name,
                                            fresh_module,
                                            cache_fp,
                                        ),
                                    )
                                self._record_module(
                                    fetched,
                                    declared_by,
                                    resolved_this_wave,
                                    errors,
                                    cached,
                                    name,
                                    fresh_module,
                                    from_cache=name in cache_hits,
                                )
                                self._reconcile_name(aliases, name, fresh_module)
                                fallback_served.discard(name)
                                source_fps[fresh_module.name] = fingerprint
                                if fresh_path is not None:
                                    source_paths[fresh_module.name] = fresh_path
                            else:
                                survivor = fetched[name]
                                supplier = declared_by.get(name, "another requested file")
                                warning = (
                                    f"Module requested as {name!r} was fetched but "
                                    f"discarded; {name!r} was already supplied by "
                                    f"{supplier!r}."
                                )
                                if warning not in survivor.warnings:
                                    survivor.warnings.append(warning)
                        continue
                    if isinstance(result, MibSizeLimitError):
                        raise result
                    elif isinstance(result, Exception):
                        if isinstance(result, MibNotFoundError) and self._cache is not None:
                            cached_module = await _cache_io(
                                self._cache,
                                partial(self._cache.get, name, allow_permissive=self._permissive),
                            )
                            if cached_module is not None:
                                warning = f"serving cached {name!r}; source unavailable"
                                if warning not in cached_module.warnings:
                                    cached_module.warnings.append(warning)
                                self._record_module(
                                    fetched,
                                    declared_by,
                                    resolved_this_wave,
                                    errors,
                                    cached,
                                    name,
                                    cached_module,
                                    from_cache=True,
                                )
                                self._reconcile_name(aliases, name, cached_module)
                                fallback_served.add(cached_module.name)
                                continue
                        errors[name] = result
                    elif isinstance(result, BaseException):
                        raise result
                    else:
                        _, local_path = result
                        fingerprint = fingerprints[name]
                        if name in cache_hits:
                            cached_module = cache_hits[name]
                            self._record_module(
                                fetched,
                                declared_by,
                                resolved_this_wave,
                                errors,
                                cached,
                                name,
                                cached_module,
                                from_cache=True,
                            )
                            self._reconcile_name(aliases, name, cached_module)
                            source_fps[cached_module.name] = fingerprint
                            if local_path is not None:
                                source_paths[cached_module.name] = local_path
                            continue

                        parsed = parsed_results[name]
                        if isinstance(parsed, Exception):
                            errors[name] = parsed
                            if local_path is not None:
                                source_paths[name] = local_path
                            continue

                        module = parsed
                        # Persist the pristine parsed module BEFORE mutating
                        # module.warnings/module.aliases with run-specific
                        # collision or mismatch diagnostics so the disk cache
                        # is never poisoned across runs.
                        if self._cache is not None:
                            cache_fp = _cache_fingerprint(fingerprint, self._permissive)
                            await _cache_io(
                                self._cache,
                                partial(_put_requested, self._cache, name, module, cache_fp),
                            )

                        self._record_module(
                            fetched,
                            declared_by,
                            resolved_this_wave,
                            errors,
                            cached,
                            name,
                            module,
                            from_cache=False,
                        )
                        self._reconcile_name(aliases, name, module)
                        source_fps[module.name] = fingerprint
                        if local_path is not None:
                            source_paths[module.name] = local_path

            # --- Discover new transitive dependencies ---
            pending = set()
            for name in resolved_this_wave:
                for dep in fetched[name].all_imports():
                    if (
                        dep not in fetched
                        and dep not in aliases
                        and dep not in errors
                        and dep not in BASE_MIBS
                    ):
                        pending.add(dep)

        order, cycle_members = topological_sort_with_cycles(fetched, aliases)
        if cycle_members:
            cycle_warning = f"Circular import dependency involving: {', '.join(cycle_members)}"
            for name in cycle_members:
                mod = fetched[name]
                if cycle_warning not in mod.warnings:
                    mod.warnings.append(cycle_warning)

        return ResolveResult(
            modules=[fetched[name] for name in order],
            errors=errors,
            aliases=aliases,
            cached=cached,
            source_fingerprints=source_fps,
            source_paths=source_paths,
            cycle_members=cycle_members,
        )
