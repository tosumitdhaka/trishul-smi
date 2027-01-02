"""Formatter registry: built-in formatters plus entry-point-discovered plugins.

Third-party packages can register a custom output formatter by exposing a
class that conforms to the structural :class:`FormatterProtocol` under the
``trishul_smi.formatters`` entry-point group::

    [project.entry-points."trishul_smi.formatters"]
    yaml = "my_package.formatters:YamlFormatter"

Format-name resolution checks built-ins first, then discovered plugins — a
plugin may never shadow a built-in. A plugin that fails to import, or whose
loaded object is not a formatter class, is skipped with a logged warning and
never aborts a compile run. This is the escape hatch for the v0.5.0 pysnmp
format removal: anyone who needs the old ``.py`` output can ship it as a
plugin.

Discovery is deliberately uncached: every call re-reads distribution metadata
so tests can monkeypatch ``importlib.metadata.entry_points`` between calls
without stale state.
"""

from __future__ import annotations

import logging
import re
from types import MethodType
from typing import TYPE_CHECKING, TypeGuard

from trishul_smi.output.json_fmt import JsonFormatter

if TYPE_CHECKING:
    from importlib.metadata import EntryPoint

    from trishul_smi.output.base import FormatterProtocol

logger = logging.getLogger(__name__)

#: Entry-point group under which third-party formatter classes are registered.
ENTRY_POINT_GROUP: str = "trishul_smi.formatters"

#: Built-in formatter classes keyed by format name. Resolution checks this
#: mapping first, so a plugin cannot shadow a built-in name.
BUILTIN_FORMATTERS: dict[str, type[FormatterProtocol]] = {
    "json": JsonFormatter,
}

_FILE_SUFFIX_RE = re.compile(r"^\.[A-Za-z0-9._-]+$")


def _is_valid_file_suffix(suffix: object) -> bool:
    """Validate that a formatter's FILE_SUFFIX is a safe filename extension."""
    return (
        isinstance(suffix, str)
        and bool(_FILE_SUFFIX_RE.fullmatch(suffix))
        and ".." not in suffix
        and "/" not in suffix
        and "\\" not in suffix
    )


def _is_formatter_class(obj: object) -> TypeGuard[type[FormatterProtocol]]:
    """True if *obj* is a class structurally conforming to FormatterProtocol."""
    return (
        isinstance(obj, type)
        and _is_valid_file_suffix(getattr(obj, "FILE_SUFFIX", None))
        and callable(getattr(obj, "format", None))
    )


def _load_entry_point(ep: EntryPoint) -> type[FormatterProtocol] | None:
    """Load and validate a single formatter entry point, warning on failure."""
    try:
        loaded = ep.load()
    except Exception as exc:  # noqa: BLE001 — a broken plugin must not crash the run
        logger.warning("Skipping broken formatter plugin %r (%s): %s", ep.name, ep.value, exc)
        return None
    if not _is_formatter_class(loaded):
        logger.warning(
            "Skipping formatter plugin %r (%s): loaded object is not a "
            "formatter class (requires a valid FILE_SUFFIX attribute and a "
            "format(module) method)",
            ep.name,
            ep.value,
        )
        return None
    return loaded


def discover_plugins() -> dict[str, type[FormatterProtocol]]:
    """Load formatter classes from the ``trishul_smi.formatters`` entry points.

    Broken entry points — import errors, non-class targets, or classes missing
    the structural formatter surface (valid ``FILE_SUFFIX`` + ``format()``) —
    are skipped with a logged warning instead of raising. Entry points whose
    name collides with a built-in format or an earlier plugin are skipped with
    a warning as well. Discovery order is deterministic: sorted by
    ``(ep.name, ep.value)``.

    Returns a mapping of format name → formatter class. No caching: every call
    re-reads distribution metadata so monkeypatched tests stay isolated.
    """
    plugins: dict[str, type[FormatterProtocol]] = {}
    try:
        from importlib.metadata import entry_points
    except ImportError:  # pragma: no cover — importlib.metadata is stdlib
        return plugins
    eps = sorted(
        entry_points(group=ENTRY_POINT_GROUP),
        key=lambda ep: (ep.name, ep.value),
    )
    for ep in eps:
        name = ep.name
        if name in BUILTIN_FORMATTERS:
            logger.warning(
                "Skipping formatter plugin %r (%s): cannot shadow built-in format",
                name,
                ep.value,
            )
            continue
        if name in plugins:
            logger.warning(
                "Skipping duplicate formatter plugin %r (%s): already registered",
                name,
                ep.value,
            )
            continue
        loaded = _load_entry_point(ep)
        if loaded is not None:
            plugins[name] = loaded
    return plugins


def available_formats() -> list[str]:
    """All format names usable with ``-f``: built-ins then discovered plugins.

    Each group is sorted. Plugin discovery side effects (skipping broken
    plugins with a logged warning) apply.
    """
    plugins = discover_plugins()
    return sorted(BUILTIN_FORMATTERS) + sorted(plugins)


def resolve_formatter(name: str) -> type[FormatterProtocol]:
    """Resolve a format name to its formatter class.

    Built-ins are checked first; otherwise only entry points matching *name*
    are loaded lazily (so unrelated broken or slow plugins are never imported).
    Unknown names raise a ``ValueError`` listing every available format,
    marking which are plugins.
    """
    if name in BUILTIN_FORMATTERS:
        return BUILTIN_FORMATTERS[name]

    try:
        from importlib.metadata import entry_points
    except ImportError:  # pragma: no cover — importlib.metadata is stdlib
        matching_eps: list[EntryPoint] = []
    else:
        matching_eps = sorted(
            entry_points(group=ENTRY_POINT_GROUP, name=name),
            key=lambda ep: (ep.name, ep.value),
        )

    selected: type[FormatterProtocol] | None = None
    for ep in matching_eps:
        if selected is not None:
            logger.warning(
                "Skipping duplicate formatter plugin %r (%s): already registered",
                ep.name,
                ep.value,
            )
            continue
        loaded = _load_entry_point(ep)
        if loaded is not None:
            selected = loaded
    if selected is not None:
        return selected

    if name == "pysnmp":
        # No plugin registers a `pysnmp` formatter (which is exactly what the
        # v0.5.0 removal promised as the escape hatch), so the name is gone
        # from the built-ins. Point at the JSON bundle output and the plugin
        # route instead of the generic unknown-format listing.
        raise ValueError(
            "the 'pysnmp' output format was removed in v0.5.0 — use the JSON "
            "bundle output instead (--format json, optionally with "
            "--emit-manifest / --emit-oid-index); 'tsmi convert' is unaffected "
            "for reading existing .py files. To keep producing .py output, a "
            "plugin can register a 'pysnmp' formatter under the "
            f"{ENTRY_POINT_GROUP!r} entry-point group — the trishul-smi-pysnmp "
            "package does exactly that."
        )
    plugins = discover_plugins()
    available = ", ".join(
        [f"{fmt} (built-in)" for fmt in sorted(BUILTIN_FORMATTERS)]
        + [f"{fmt} (plugin)" for fmt in sorted(plugins)]
    )
    raise ValueError(f"Unknown output format: {name!r}. Available formats: {available}")


class BundleWriters:
    """Resolve one authoritative module file per bundle, before any compiler I/O.

    An entry point may name the canonical renderer, but a JSON extension alone
    says nothing about the IR it emits. Keep the resolved destinations fixed:
    the writer and both sidecars must agree even on case-insensitive systems.
    """

    def __init__(self, formatters: dict[str, FormatterProtocol]) -> None:
        self.suffixes: dict[str, str] = {}
        self.canonical: dict[str, JsonFormatter] = {}
        self.primary: str | None = None
        self._error: str | None = None
        for name, formatter in formatters.items():
            suffix = formatter.FILE_SUFFIX
            if not _is_valid_file_suffix(suffix):
                raise ValueError(f"Invalid FILE_SUFFIX for formatter {name!r}: {suffix!r}")
            self.suffixes[name] = suffix
            if isinstance(formatter, JsonFormatter) and suffix.endswith(".json"):
                render = formatter.format
                if (
                    isinstance(render, MethodType)
                    and render.__self__ is formatter
                    and render.__func__ is JsonFormatter.format
                    and isinstance(getattr(formatter, "_compact", None), bool)
                    and isinstance(getattr(formatter, "_no_texts", None), bool)
                ):
                    self.canonical[name] = formatter

        # Use conservative path identity across platforms. In particular the
        # usual Windows filename handling ignores case and trailing dots.
        destinations = {
            name: suffix.rstrip(".").casefold() for name, suffix in self.suffixes.items()
        }
        self.requires_manifest_for_index = (
            sum(key.endswith(".json") for key in set(destinations.values())) > 1
        )
        if "json" in self.canonical:
            self.primary = "json"
        elif self.canonical:
            first = next(iter(self.canonical))
            if all(
                name == first or self._equivalent_aliases(first, name) for name in self.canonical
            ):
                self.primary = first
            else:
                self._error = (
                    "multiple canonical JSON formatters; select one, or include the built-in 'json'"
                )

        # Only the elected file is referenced by the sidecars. Overwriting
        # that file invalidates the bundle; unrelated plugins retain their
        # existing writer order even when they share a supplemental path.
        if self.primary is not None:
            primary_key = destinations[self.primary]
            for name, key in destinations.items():
                if (
                    key == primary_key
                    and name != self.primary
                    and not self._equivalent_aliases(self.primary, name)
                ):
                    self._error = (
                        f"formatters {self.primary!r} and {name!r} have "
                        f"conflicting output suffix {self.suffixes[name]!r}"
                    )
                    break

    def _equivalent_aliases(self, a: str, b: str) -> bool:
        left, right = self.canonical.get(a), self.canonical.get(b)
        return (
            type(left) is JsonFormatter
            and type(right) is JsonFormatter
            and self.suffixes[a] == self.suffixes[b]
            and left._compact == right._compact
        )

    def validate(self, *, manifest: bool, index: bool) -> None:
        if not (manifest or index):
            return
        flag = "emit_manifest" if manifest else "emit_oid_index"
        if self._error:
            raise ValueError(f"{flag}: {self._error}")
        if self.primary is None:
            raise ValueError(
                f"{flag} requires an active JSON formatter using JsonFormatter.format "
                "and a filename suffix ending in '.json'"
            )
        if index and not manifest and self.requires_manifest_for_index:
            raise ValueError(
                "Multiple JSON output files per module require emit_manifest with emit_oid_index"
            )
