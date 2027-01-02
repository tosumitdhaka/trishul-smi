"""MibCompiler: top-level orchestrator.

Wires together readers, parser, resolver, cache, and formatters into
a single async ``compile()`` call.

Typical usage::

    from trishul_smi.compiler import MibCompiler
    from trishul_smi.config import CompilerConfig
    from trishul_smi.reader import FileReader, HttpReader

    config = CompilerConfig(output_dir=Path("./out"))
    async with HttpReader(*config.sources) as http:
        compiler = (
            MibCompiler(config)
            .add_reader(FileReader("/usr/share/snmp/mibs"))
            .add_reader(http)
        )
        results = await compiler.compile("IF-MIB", "IP-MIB")
        for r in results:
            print(r.name, r.status, r.output_paths)
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import tempfile
from pathlib import Path

from trishul_smi.config import CompilerConfig
from trishul_smi.errors import MibNotFoundError, WriterError
from trishul_smi.models import CompileResult
from trishul_smi.output.base import FormatterProtocol
from trishul_smi.output.json_bundle import (
    MANIFEST_FILENAME,
    OID_INDEX_FILENAME,
    JsonModuleArtifact,
    build_manifest_bytes,
    build_oid_index_bytes,
)
from trishul_smi.output.json_fmt import JsonFormatter
from trishul_smi.output.json_ir import JsonArtifactMetadata, make_json_artifact_metadata
from trishul_smi.output.registry import BundleWriters, resolve_formatter
from trishul_smi.parser._constants import BASE_MIBS
from trishul_smi.parser.smi_parser import SmiParser
from trishul_smi.reader.base import FetchProtocol
from trishul_smi.reader.chain import ReaderChain
from trishul_smi.resolver.cache import MibCache, _replace_with_retry
from trishul_smi.resolver.oid_resolver import resolve_oids
from trishul_smi.resolver.resolver import MibResolver

logger = logging.getLogger(__name__)


def _make_formatter(fmt: str, config: CompilerConfig) -> FormatterProtocol:
    """Instantiate the formatter class for *fmt* (built-in or plugin).

    Plugins resolve through the entry-point registry; an unknown name raises
    a ValueError listing every available format.
    """
    formatter_cls = resolve_formatter(fmt)
    if formatter_cls is JsonFormatter:
        return JsonFormatter(no_texts=config.no_texts, permissive=config.permissive)
    return formatter_cls()


def _atomic_write(path: Path, content: bytes | str) -> None:
    """Write *content* to *path* atomically via a same-directory temp file."""
    data = content if isinstance(content, bytes) else content.encode("utf-8")
    fd: int | None = None
    tmp_name: str | None = None
    try:
        fd, tmp_name = tempfile.mkstemp(
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
        )
        with os.fdopen(fd, "wb") as fh:
            fd = None  # fd is now owned by the buffered writer
            fh.write(data)
        _replace_with_retry(Path(tmp_name), path)
    except BaseException:
        if fd is not None:
            os.close(fd)
        if tmp_name is not None:
            with contextlib.suppress(OSError):
                os.unlink(tmp_name)
        raise


class MibCompiler:
    """Compiles one or more MIB names to structured output files.

    Build with a fluent ``add_reader()`` chain, then call ``compile()``.

    Args:
        config: CompilerConfig controlling output location, formats, cache,
                HTTP settings, and size limits.

    Raises:
        ValueError: if ``config.formats`` contains an unrecognised format name,
            or if ``emit_oid_index`` / ``emit_manifest`` is enabled without an
            active JSON formatter. Raised at construction time so the CLI
            surfaces the error before any I/O begins.
    """

    def __init__(self, config: CompilerConfig | None = None) -> None:
        self._config = config or CompilerConfig()

        # Format names are validated eagerly by _make_formatter() below (via
        # the formatter registry): unknown names — including any that the
        # config layer cannot statically reject — raise ValueError here, before
        # any I/O begins. Plugin format names pass config construction and
        # resolve (or fail with the full available-format listing) here.

        self._readers: list[FetchProtocol] = []
        # Set on the first compile() call; add_reader() raises RuntimeError
        # afterwards (readers are snapshotted into a ReaderChain per run).
        self._compiled: bool = False
        # Parser is a singleton per compiler — grammar compiled on first parse.
        self._parser = SmiParser()
        # Formatter instances keyed by format name — typed against FormatterProtocol
        # so mypy can verify FILE_SUFFIX and format() calls in compile().
        self._formatters: dict[str, FormatterProtocol] = {
            fmt: _make_formatter(fmt, self._config) for fmt in self._config.formats
        }
        builtin = self._formatters.get("json")
        self._bundle: BundleWriters | None
        self._templates: tuple[tuple[str, str, JsonFormatter | None], ...]
        self._primary: str | None
        if len(self._formatters) == 1 and type(builtin) is JsonFormatter:
            # _make_formatter constructs this exact built-in itself. There is
            # no plugin and no second output destination to disambiguate.
            self._bundle = None
            self._templates = (("json", ".json", builtin),)
            self._primary = "json"
        else:
            self._bundle = BundleWriters(self._formatters)
            self._bundle.validate(
                manifest=self._config.emit_manifest, index=self._config.emit_oid_index
            )
            self._templates = tuple(
                (name, suffix, self._bundle.canonical.get(name))
                for name, suffix in self._bundle.suffixes.items()
            )
            self._primary = self._bundle.primary
        # Compiled-module cache (None when cache_dir is None).
        self._cache: MibCache | None = (
            MibCache(self._config.cache_dir, self._config.cache_ttl_days)
            if self._config.cache_dir is not None
            else None
        )

    # ------------------------------------------------------------------
    # Fluent reader registration
    # ------------------------------------------------------------------

    def add_reader(self, reader: FetchProtocol) -> MibCompiler:
        """Append a reader to the fallback chain. Returns self for chaining.

        Raises:
            RuntimeError: if called after compile() has already been invoked
                (readers are snapshotted into a ReaderChain at compile time).
        """
        if self._compiled:
            raise RuntimeError(
                "Cannot add readers after compile() has been invoked; "
                "readers are snapshotted into a ReaderChain at compile time."
            )
        self._readers.append(reader)
        return self

    # ------------------------------------------------------------------
    # Main entry point
    # ------------------------------------------------------------------

    async def compile(self, *mib_names: str) -> list[CompileResult]:
        """Fetch, parse, and write output files for *mib_names* and all
        transitive dependencies.

        Returns a list of CompileResult, one per module (including deps).
        Status values:
        - ``'compiled'`` — successfully parsed and written to disk.
        - ``'cached'``   — served from the compiled-module disk cache this
          run; output files are still written (issue #15).
        - ``'failed'``   — fetch, parse, or dependency-blocking error; see ``.error``.
        - ``'missing'``  — the module could not be found in any configured reader.

        Formatter errors (e.g. a buggy Jinja2 template) are non-fatal:
        they are appended to ``result.warnings`` and logged at WARNING
        level so they surface in the CLI without aborting the entire run.
        A module file write failure (e.g. an existing directory at the
        intended output path, or a permission error) is the opposite: it
        aborts the run with ``WriterError`` so a module is never reported
        as compiled when its requested output could not be written.

        Raises:
            RuntimeError: if no readers were registered via add_reader().
            WriterError: if the output directory cannot be created (e.g.
                permission denied), or a module output file cannot be
                written (e.g. an existing directory at the module's JSON
                path, or a permission error).
        """
        if not self._readers:
            raise RuntimeError("No readers registered. Call add_reader() before compile().")

        # The published mode must describe the parser that actually ran.
        permissive = self._config.permissive
        initial_manifest, initial_index = self._config.emit_manifest, self._config.emit_oid_index
        bundle_requested = initial_manifest or initial_index
        if self._bundle is not None:
            self._bundle.validate(manifest=initial_manifest, index=initial_index)

        # Do not permanently poison add_reader() if validation fails.
        self._compiled = True
        chain = ReaderChain(*self._readers)
        resolver = MibResolver(chain, self._parser, self._cache, permissive=permissive)
        resolve_result = await resolver.resolve(list(mib_names))
        resolve_oids(
            resolve_result.modules,
            cycle_members=resolve_result.cycle_members,
            resolver_aliases=resolve_result.aliases,
        )

        # Read render policy after asynchronous source resolution. A reader
        # may have requested redaction while the compiler was awaiting input.
        no_texts = self._config.no_texts
        json_artifact_metadata: JsonArtifactMetadata | None = None
        modules_by_name = None
        if self._bundle is None or self._bundle.canonical:
            json_artifact_metadata = make_json_artifact_metadata(
                reproducible=self._config.reproducible
            )
            modules_by_name = {module.name: module for module in resolve_result.modules}
        writers: list[tuple[str, str, FormatterProtocol]] = []
        primary_needs_context = False
        for name, suffix, template in self._templates:
            formatter = self._formatters[name]
            if template is not None and formatter is template:
                # Exact aliases preserve the existing per-run behavior. For a
                # subclass, prepare canonical context only when it is actually
                # selected to produce a bundle. Ordinary/supplemental plugins
                # retain their constructor-owned metadata and output choices.
                primary = name == self._primary
                if type(template) is JsonFormatter or (primary and bundle_requested):
                    formatter = JsonFormatter(
                        no_texts=no_texts
                        or (type(template) is not JsonFormatter and template._no_texts),
                        artifact_metadata=json_artifact_metadata,
                        modules_by_name=modules_by_name,
                        aliases=resolve_result.aliases,
                        permissive=permissive,
                        compact=template._compact,
                    )
                elif primary:
                    primary_needs_context = True
            writers.append((name, suffix, formatter))

        requested_set = set(mib_names)
        resolved_names = {module.name for module in resolve_result.modules}
        # Misnamed files are re-keyed by the resolver to their DECLARED name
        # (resolve_result.aliases). A module requested under an alias is still
        # an explicit request — the result is just named by its declared name.
        explicit_declared = {
            declared
            for requested, declared in resolve_result.aliases.items()
            if requested in requested_set
        }
        blocked: dict[str, list[str]] = {}

        results: list[CompileResult] = []
        emitted_json_modules: list[JsonModuleArtifact] = []
        out_dir = self._config.output_dir
        if not self._config.dry_run:
            try:
                out_dir.mkdir(parents=True, exist_ok=True)
            except OSError as _mkdir_exc:
                raise WriterError(
                    f"Cannot create output directory {out_dir}: {_mkdir_exc}",
                    path=out_dir,
                ) from _mkdir_exc

        # Queue-based reverse-dependency propagation guarantees transitive
        # blocking in O(V + E) even when consumer order differs from dep order.
        from collections import deque

        queue: deque[str] = deque()
        raw_import_by_target: dict[str, dict[str, list[str]]] = {}
        for module in resolve_result.modules:
            unresolved: list[str] = []
            for dep in module.all_imports():
                target = resolve_result.aliases.get(dep, dep)
                if target in BASE_MIBS:
                    continue
                if target in resolve_result.errors or target not in resolved_names:
                    unresolved.append(dep)
                else:
                    raw_import_by_target.setdefault(target, {}).setdefault(module.name, []).append(
                        dep
                    )
            if unresolved:
                blocked[module.name] = sorted(unresolved)
                queue.append(module.name)

        blocked_deps: dict[str, set[str]] = {name: set(deps) for name, deps in blocked.items()}

        while queue:
            bad = queue.popleft()
            for consumer, raw_names in raw_import_by_target.get(bad, {}).items():
                was_blocked = consumer in blocked_deps
                blocked_deps.setdefault(consumer, set()).update(raw_names)
                if not was_blocked:
                    queue.append(consumer)

        blocked = {name: sorted(deps) for name, deps in blocked_deps.items()}

        # --- Successfully resolved modules ---
        for module in resolve_result.modules:
            if module.name in blocked:
                continue
            output_paths: list[Path] = []
            # Seed with parser-level warnings (non-standard syntax accepted leniently).
            # Surfaced in the CLI via CompileResult.warnings; not logged here to avoid
            # noisy duplicate output for modules with many warnings.
            warnings: list[str] = list(module.warnings)

            for fmt_name, suffix, formatter in writers:
                out_path = out_dir / f"{module.name}{suffix}"
                try:
                    content = formatter.format(module)
                except Exception as _fmt_exc:  # noqa: BLE001
                    # Formatter generation failures stay non-fatal (plugin
                    # contract): surface as a warning and keep compiling.
                    msg = f"[{fmt_name}] formatter error for {module.name}: {_fmt_exc}"
                    warnings.append(msg)
                    logger.warning(msg)  # visible in CLI without aborting the run
                    continue
                if not self._config.dry_run:
                    try:
                        await asyncio.to_thread(_atomic_write, out_path, content)
                    except OSError as _write_exc:
                        raise WriterError(
                            f"Cannot write {fmt_name} output for {module.name} "
                            f"to {out_path}: {_write_exc}",
                            module=module.name,
                            path=out_path,
                        ) from _write_exc
                    output_paths.append(out_path)
                    if fmt_name == self._primary:
                        emitted_json_modules.append(
                            JsonModuleArtifact(
                                module=module.name,
                                file=out_path.name,
                                module_data=module,
                            )
                        )

            results.append(
                CompileResult(
                    name=module.name,
                    status="cached" if module.name in resolve_result.cached else "compiled",
                    output_paths=output_paths,
                    warnings=warnings,
                    is_dependency=(
                        module.name not in requested_set and module.name not in explicit_declared
                    ),
                    source_path=resolve_result.source_paths.get(module.name),
                )
            )

        for module in resolve_result.modules:
            if module.name not in blocked:
                continue
            results.append(
                CompileResult(
                    name=module.name,
                    status="failed",
                    error=(
                        f"Unresolved non-base imports for {module.name}: "
                        f"{', '.join(blocked[module.name])}"
                    ),
                    warnings=list(module.warnings),
                    is_dependency=(
                        module.name not in requested_set and module.name not in explicit_declared
                    ),
                    missing_dependencies=blocked[module.name],
                    source_path=resolve_result.source_paths.get(module.name),
                )
            )

        # --- Failed / missing modules ---
        for name, exc in resolve_result.errors.items():
            results.append(
                CompileResult(
                    name=name,
                    status="missing" if isinstance(exc, MibNotFoundError) else "failed",
                    error=str(exc),
                    is_dependency=name not in requested_set,
                    missing_dependencies=[name] if isinstance(exc, MibNotFoundError) else [],
                    source_path=resolve_result.source_paths.get(name),
                )
            )

        # Exact built-ins/aliases always have canonical context, so late flags
        # during module writes remain supported. A standalone plugin subclass
        # may already have emitted its own metadata; don't mislabel that output
        # as a canonical bundle.
        emit_manifest, emit_index = self._config.emit_manifest, self._config.emit_oid_index
        if self._bundle is not None:
            self._bundle.validate(manifest=emit_manifest, index=emit_index)
            if primary_needs_context and (emit_manifest or emit_index):
                raise ValueError("Request sidecars before compile() for a JSON formatter subclass")
        oid_index_written = False
        manifest_required = False
        if not self._config.dry_run and emit_index and emitted_json_modules:
            if json_artifact_metadata is None:  # pragma: no cover - validated in __init__
                raise RuntimeError("emit_oid_index requires an active JSON formatter")
            # When multiple JSON files are discoverable, this index is valid
            # only with the manifest that identifies each authoritative file.
            manifest_required = (
                self._bundle is not None and self._bundle.requires_manifest_for_index
            )
            oid_index_path = out_dir / OID_INDEX_FILENAME
            try:
                await asyncio.to_thread(
                    _atomic_write,
                    oid_index_path,
                    build_oid_index_bytes(json_artifact_metadata, emitted_json_modules),
                )
                oid_index_written = True
            except OSError as _oid_index_exc:
                raise WriterError(
                    f"Cannot write OID index {oid_index_path}: {_oid_index_exc}",
                    path=oid_index_path,
                ) from _oid_index_exc

        # Preserve the original live read between the two sidecar writes.
        # A mixed-format index already written under a manifest request must
        # also receive that manifest even if the mutable flag is then cleared.
        emit_manifest = self._config.emit_manifest or manifest_required
        if self._bundle is not None:
            self._bundle.validate(manifest=emit_manifest, index=oid_index_written)
        if not self._config.dry_run and emit_manifest and emitted_json_modules:
            if json_artifact_metadata is None:  # pragma: no cover - validated in __init__
                raise RuntimeError("emit_manifest requires an active JSON formatter")
            manifest_path = out_dir / MANIFEST_FILENAME
            try:
                await asyncio.to_thread(
                    _atomic_write,
                    manifest_path,
                    build_manifest_bytes(
                        json_artifact_metadata,
                        emitted_json_modules,
                        oid_index_filename=OID_INDEX_FILENAME if oid_index_written else None,
                        permissive=permissive,
                    ),
                )
            except OSError as _manifest_exc:
                raise WriterError(
                    f"Cannot write bundle manifest {manifest_path}: {_manifest_exc}",
                    path=manifest_path,
                ) from _manifest_exc

        return results
