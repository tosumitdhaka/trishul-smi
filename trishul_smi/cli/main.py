"""trishul-smi CLI — entry point: trishul_smi.cli.main:app

Commands
--------
trishul-smi compile [MIB ...]       Fetch, parse, and write MIB output files.
trishul-smi lint [MIB ...]          Validate MIBs against the v1 lint check set.
trishul-smi check PATH ...          Validate MIB files without compiling.
trishul-smi convert FILE.py         Convert a compiled PySNMP .py MIB to JSON.
trishul-smi version                 Print the installed package version.

Examples
--------
    # Compile from a local directory:
    trishul-smi compile IF-MIB -d /usr/share/snmp/mibs

    # Compile using HTTP sources (opt-in):
    trishul-smi compile IF-MIB IP-MIB --online

    # Lean output without description text:
    trishul-smi compile IF-MIB -d /usr/share/snmp/mibs --no-texts

    # Custom output dir, no disk cache:
    trishul-smi compile IF-MIB -o ./out --cache-dir "" -d /usr/share/snmp/mibs

    # Lint a MIB from a local directory:
    trishul-smi lint IF-MIB -d /usr/share/snmp/mibs

    # Lint every MIB found in --mib-dir directories:
    trishul-smi lint -d /usr/share/snmp/mibs

    # Gate CI on errors only (warnings report but exit 0):
    trishul-smi lint -d /usr/share/snmp/mibs --fail-level error

    # List available output formats (built-ins + plugins):
    trishul-smi compile --list-formats

Exit codes
----------
compile:
    0   All requested MIBs compiled successfully.
    1   One or more MIBs failed to fetch, parse, or format.
    2   Configuration error (bad CLI option value).
lint:
    0   No findings and no unresolved modules (with --fail-level error:
        no error-severity findings and no unresolved modules). With --fix:
        nothing to fix, or all fixable findings were fixed and none remain.
    1   One or more findings or unresolved modules remain (with --fail-level
        error: error-severity findings or unresolved modules). With --fix:
        unfixed findings remain.
    2   Configuration error (bad CLI option value).
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal

import typer

if TYPE_CHECKING:
    from trishul_smi.compiler import MibCompiler
    from trishul_smi.config import CompilerConfig
    from trishul_smi.models import CompileResult
    from trishul_smi.watch import WatchSummary

app = typer.Typer(
    name="trishul-smi",
    help="Compile SNMP MIB definitions to portable JSON.",
    no_args_is_help=True,
    pretty_exceptions_enable=False,
    rich_markup_mode=None,
)


def _ensure_utf8_streams() -> None:
    """Reconfigure non-UTF-8 standard streams to UTF-8 with replacement.

    Rich emits Unicode symbols (e.g. ``→``, ``✅``, ``❌``) that raise
    ``UnicodeEncodeError`` on Windows ``cp1252`` consoles when ``PYTHONUTF8``
    is not set. Reconfiguring ``sys.stdout`` and ``sys.stderr`` when they are
    not already UTF-8 avoids crashes while leaving test harness streams
    (such as Click/Typer ``CliRunner``) untouched.
    """
    for stream in (sys.stdout, sys.stderr):
        encoding = getattr(stream, "encoding", None)
        if not encoding or encoding.lower().replace("_", "").replace("-", "") == "utf8":
            continue
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (AttributeError, OSError, ValueError):
                pass


_ensure_utf8_streams()


class _LazyConsole:
    """Lazy proxy around ``rich.console.Console``.

    Defers importing ``rich`` (~30 ms and several MB of RSS) until styled
    markup or a Rich renderable is actually printed. Plain-text output without
    markup writes directly to ``sys.stdout`` / ``sys.stderr``, keeping
    ``--version``, ``--help``, ``--list-formats``, ``lint --format json``, and
    non-TTY plain prints free of ``rich`` import overhead.
    """

    def __init__(self, *, stderr: bool = False) -> None:
        self._stderr = stderr
        self._console: Any = None

    def _get(self) -> Any:
        if self._console is None:
            from rich.console import Console

            self._console = Console(stderr=self._stderr)
        return self._console

    @property
    def is_terminal(self) -> bool:
        if self._console is not None:
            return bool(self._console.is_terminal)
        stream = sys.stderr if self._stderr else sys.stdout
        isatty = getattr(stream, "isatty", None)
        return bool(isatty()) if callable(isatty) else False

    def print(
        self,
        *objects: Any,
        markup: bool | None = None,
        soft_wrap: bool | None = None,
        **kwargs: Any,
    ) -> None:
        if self._console is None and not kwargs:
            if len(objects) == 0:
                stream = sys.stderr if self._stderr else sys.stdout
                print("", file=stream)
                return
            if len(objects) == 1 and isinstance(objects[0], str):
                text = objects[0]
                is_plain = markup is False or "[" not in text
                no_wrap_needed = (
                    soft_wrap is True
                    or not self.is_terminal
                    or ("\n" not in text and len(text) < 80)
                )
                if is_plain and no_wrap_needed:
                    stream = sys.stderr if self._stderr else sys.stdout
                    print(text, file=stream)
                    return
        call_kwargs: dict[str, Any] = dict(kwargs)
        if markup is not None:
            call_kwargs["markup"] = markup
        if soft_wrap is not None:
            call_kwargs["soft_wrap"] = soft_wrap
        self._get().print(*objects, **call_kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._get(), name)


console = _LazyConsole()
err = _LazyConsole(stderr=True)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _get_version() -> str:
    """Return the installed package version, falling back to trishul_smi.version.VERSION."""
    import importlib.metadata

    try:
        return importlib.metadata.version("trishul-smi")
    except importlib.metadata.PackageNotFoundError:
        from trishul_smi.version import VERSION

        return VERSION


def _version_callback(value: bool) -> None:
    if value:
        console.print(f"trishul-smi {_get_version()}")
        raise typer.Exit(0)


@app.callback()
def _main_callback(
    version_flag: Annotated[
        bool,
        typer.Option(
            "--version",
            "-V",
            callback=_version_callback,
            is_eager=True,
            help="Print the installed trishul-smi version and exit.",
        ),
    ] = False,
) -> None:
    """Compile SNMP MIB definitions to portable JSON."""
    _ensure_utf8_streams()


def _resolve_cache_dir(raw: str | None) -> Path | None:
    """Convert the --cache-dir CLI string to the Path | None expected by CompilerConfig.

    Rules
    -----
    ''   (empty string)  → None  (cache disabled)
    None (flag not set)  → default XDG-style path under ~/.cache
    anything else        → Path(raw)
    """
    if raw == "":
        return None
    if raw is None:
        return Path.home() / ".cache" / "trishul-smi"
    return Path(raw)


def _resolve_and_validate_mibs(
    mib_names: list[str] | None,
    mib_dirs: list[Path] | None,
    *,
    use_http: bool,
    verb: str,
) -> tuple[list[Path], list[str]]:
    """Validate MIB sources, auto-discover from ``--mib-dir`` when needed, and validate names.

    Routes all diagnostic messages (warnings, errors, discovery counts) to ``err``
    so stdout stays clean for machine-readable modes like ``lint --format json``.
    """
    from trishul_smi.config import validate_mib_name

    if not mib_dirs and not use_http:
        err.print(
            "[bold red]Error:[/bold red] No MIB source configured. "
            "Pass --mib-dir to read from a local directory, "
            "or add --online to fetch from HTTP sources."
        )
        raise typer.Exit(2)

    valid_mib_dirs: list[Path] = []
    for d in mib_dirs or []:
        if d.is_dir():
            valid_mib_dirs.append(d)
        else:
            err.print(f"[yellow]Warning:[/yellow] --mib-dir {d} is not a directory, skipping.")

    if not valid_mib_dirs and not use_http:
        err.print(
            "[bold red]Error:[/bold red] None of the specified --mib-dir paths is a valid "
            "directory, and --online is not enabled."
        )
        raise typer.Exit(2)

    # Auto-discover MIB names from --mib-dir when none are specified explicitly
    # (stem dedup, first --mib-dir wins).
    resolved_names: list[str] = list(mib_names) if mib_names else []
    if not resolved_names:
        if not valid_mib_dirs:
            err.print(
                "[bold red]Error:[/bold red] No MIB names given and no --mib-dir to discover from."
            )
            raise typer.Exit(2)
        from trishul_smi.validation import is_mib_file

        seen: set[str] = set()
        for d in valid_mib_dirs:
            try:
                entries = sorted(d.iterdir())
            except OSError as exc:
                from rich.markup import escape

                err.print(
                    f"[bold red]Error:[/bold red] Cannot read directory {escape(str(d))}: "
                    f"{escape(str(exc))}"
                )
                raise typer.Exit(2) from exc
            for f in entries:
                if f.name.startswith("."):
                    continue
                if f.is_file() and f.suffix.lower() in {"", ".mib", ".my", ".txt"}:
                    if not is_mib_file(f):
                        continue
                    name = f.stem
                    if name not in seen:
                        seen.add(name)
                        resolved_names.append(name)
        if not resolved_names:
            err.print(
                "[bold red]Error:[/bold red] No MIB files found in the given --mib-dir directories."
            )
            raise typer.Exit(2)
        err.print(f"[dim]Discovered {len(resolved_names)} MIBs from --mib-dir[/dim]")

    # MIB-name validation choke point (issue #22): every name that reaches the
    # compiler or lint engine — explicit CLI args AND --mib-dir auto-discovered
    # stems — flows through resolved_names, so this single loop covers both
    # entry paths. Names are later interpolated into filesystem paths
    # (FileReader) and HTTP URL templates (HttpReader); rejecting anything
    # outside the allowlist here prevents path/URL escapes.
    invalid_names: list[str] = []
    for name in resolved_names:
        try:
            validate_mib_name(name)
        except ValueError as exc:
            invalid_names.append(str(exc))
    if invalid_names:
        for msg in invalid_names:
            err.print(f"[bold red]Error:[/bold red] {msg}")
        err.print(f"No MIBs were {verb} — fix the invalid name(s) and retry.")
        raise typer.Exit(2)

    return valid_mib_dirs, resolved_names


# ---------------------------------------------------------------------------
# version
# ---------------------------------------------------------------------------


@app.command()
def version() -> None:
    """Print the installed trishul-smi version."""
    console.print(f"trishul-smi {_get_version()}")


# ---------------------------------------------------------------------------
# compile
# ---------------------------------------------------------------------------


@app.command()
def compile(  # noqa: A001
    mib_names: Annotated[
        list[str] | None,
        typer.Argument(
            help="MIB names to compile (e.g. IF-MIB IP-MIB). "
            "Omit to compile every MIB found in --mib-dir directories."
        ),
    ] = None,
    output_dir: Annotated[
        Path,
        typer.Option("--output-dir", "-o", help="Directory for output files."),
    ] = Path("./mibs-output"),
    formats: Annotated[
        list[str] | None,
        typer.Option(
            "--format",
            "-f",
            help="Output format: json (default). Repeat for multiple.",
        ),
    ] = None,
    emit_manifest: Annotated[
        bool,
        typer.Option(
            "--emit-manifest",
            help="Emit optional manifest.json bundle metadata alongside JSON output. "
            "Requires json output.",
        ),
    ] = False,
    emit_oid_index: Annotated[
        bool,
        typer.Option(
            "--emit-oid-index",
            help="Emit optional oid_index.json reverse-lookup metadata alongside JSON "
            "output. Requires json output.",
        ),
    ] = False,
    mib_dirs: Annotated[
        list[Path] | None,
        typer.Option(
            "--mib-dir",
            "-d",
            help="Local directory to search for MIB text files. Repeat for multiple.",
        ),
    ] = None,
    online: Annotated[
        bool,
        typer.Option(
            "--online",
            help="Fetch missing MIBs from HTTP sources (mibs.pysnmp.com + mibbrowser.online). "
            "Off by default — use --mib-dir for local-only operation.",
        ),
    ] = False,
    sources: Annotated[
        list[str] | None,
        typer.Option(
            "--source",
            "-s",
            help="HTTP source URL template (@mib@ replaced with MIB name). "
            "Repeat for multiple. Implies --online; replaces default sources.",
        ),
    ] = None,
    cache_dir: Annotated[
        str | None,
        typer.Option(
            "--cache-dir",
            help="Compiled-module cache directory. Pass empty string to disable.",
        ),
    ] = None,
    cache_ttl_days: Annotated[
        int,
        typer.Option("--cache-ttl-days", help="Cache TTL in days (0 = never expire)."),
    ] = 7,
    max_mib_size: Annotated[
        int,
        typer.Option("--max-mib-size", help="Maximum MIB source size in bytes."),
    ] = 10 * 1024 * 1024,
    http_timeout: Annotated[
        float,
        typer.Option("--timeout", help="HTTP request timeout in seconds."),
    ] = 30.0,
    http_retries: Annotated[
        int,
        typer.Option("--retries", help="Number of HTTP retries on transient failure."),
    ] = 3,
    no_texts: Annotated[
        bool,
        typer.Option(
            "--no-texts",
            help="Omit description, organization, and contact text from output for leaner files. "
            "Structural metadata (OIDs, dates, types) is always preserved.",
        ),
    ] = False,
    reproducible: Annotated[
        bool,
        typer.Option(
            "--reproducible",
            help="Pin generated_at to a fixed epoch so repeated compiles of the "
            "same source produce byte-identical output files.",
        ),
    ] = False,
    permissive: Annotated[
        bool,
        typer.Option(
            "--permissive",
            help="Accept supported vendor SMI syntax with warnings, including SMIv1 "
            "OBJECT-TYPE UNITS / STATUS current and non-standard SMIv2 labels.",
        ),
    ] = False,
    verbose: Annotated[
        bool,
        typer.Option("--verbose", "-v", help="Show per-module output paths."),
    ] = False,
    watch: Annotated[
        bool,
        typer.Option(
            "--watch",
            help="Watch MIB source files for changes and recompile only the "
            "changed module and its dependents. Requires explicit MIB names "
            "or at least one --mib-dir.",
        ),
    ] = False,
    list_formats: Annotated[
        bool,
        typer.Option(
            "--list-formats",
            help="List available output formats (built-ins and discovered plugins) and exit.",
        ),
    ] = False,
) -> None:
    """Compile one or more MIB definitions and all transitive dependencies."""
    if list_formats:
        from trishul_smi.output.registry import BUILTIN_FORMATTERS, discover_plugins

        plugins = discover_plugins()
        console.print("Available output formats:")
        for name in sorted(BUILTIN_FORMATTERS):
            console.print(f"  {name} (built-in)")
        for name in sorted(plugins):
            console.print(f"  {name} (plugin)")
        raise typer.Exit(0)

    from trishul_smi.compiler import MibCompiler
    from trishul_smi.config import CompilerConfig

    try:
        # dict[str, Any]: values are either list[str] or left absent entirely.
        # Any is correct here — mypy cannot check **kwargs spread into a dataclass.
        extra: dict[str, Any] = {}
        if sources:
            extra["sources"] = sources
        if formats:
            extra["formats"] = formats
        config = CompilerConfig(
            output_dir=output_dir,
            cache_dir=_resolve_cache_dir(cache_dir),
            cache_ttl_days=cache_ttl_days,
            max_mib_size=max_mib_size,
            http_timeout=http_timeout,
            http_retries=http_retries,
            no_texts=no_texts,
            emit_manifest=emit_manifest,
            emit_oid_index=emit_oid_index,
            reproducible=reproducible,
            permissive=permissive,
            **extra,
        )
        compiler = MibCompiler(config)
    except ValueError as exc:
        err.print(f"[bold red]Configuration error:[/bold red] {exc}")
        raise typer.Exit(2) from exc

    use_http = online or bool(sources)

    if watch and not mib_names and not mib_dirs:
        err.print(
            "[bold red]Error:[/bold red] --watch requires explicit MIB names "
            "or at least one --mib-dir to watch for changes."
        )
        raise typer.Exit(2)

    valid_mib_dirs, resolved_names = _resolve_and_validate_mibs(
        mib_names, mib_dirs, use_http=use_http, verb="compiled"
    )

    import asyncio

    if watch:
        console.print(
            f"[bold]Watching[/bold] {', '.join(resolved_names)} → "
            f"{output_dir} [dim]({', '.join(config.formats)}, Ctrl-C to stop)[/dim]"
        )
        watch_status: dict[str, str] = {}
        try:
            summary = asyncio.run(
                _watch_async(
                    compiler,
                    config,
                    valid_mib_dirs,
                    resolved_names,
                    use_http=use_http,
                    verbose=verbose,
                    latest_status=watch_status,
                )
            )
        except KeyboardInterrupt:
            err.print("\n[yellow]Interrupted.[/yellow]")
            # Preserve the watch exit contract (issue #40 / #42 m2) if a
            # KeyboardInterrupt escapes the stop_event handler (e.g. during
            # signal-handler install/remove): only exit 0 when no tracked
            # modules are failed, missing, or stale. Ctrl-C during the initial
            # compile before any cycle completes leaves watch_status empty and
            # exits 0.
            if any(s in {"failed", "missing", "stale"} for s in watch_status.values()):
                err.print(
                    "[bold red]Watch stopped with outstanding failures: one or more "
                    "modules are still failed, missing, or stale.[/bold red]"
                )
                raise typer.Exit(1) from None
            raise typer.Exit(0) from None
        except Exception as exc:  # noqa: BLE001
            err.print(f"[bold red]Fatal error:[/bold red] {exc}")
            raise typer.Exit(1) from exc
        console.print(
            f"[dim]Watch stopped: {summary.cycles_run} cycle(s) run, "
            f"{summary.modules_recompiled} module(s) recompiled.[/dim]"
        )
        # Exit contract (issue #40): the exit code reflects the state at stop,
        # not history. Exit 1 when any watched module is still failed, missing,
        # or stale; a successful recovery clears the module's state, so a
        # module that failed mid-session and recovered does not keep the run
        # at exit 1. Ctrl-C routes through stop_event and follows the same
        # contract (a failed or stale watch set still exits 1).
        if summary.failed:
            err.print(
                "[bold red]Watch stopped with outstanding failures: one or more "
                "modules are still failed, missing, or stale.[/bold red]"
            )
            raise typer.Exit(1)
        raise typer.Exit(0)

    console.print(
        f"[bold]Compiling[/bold] {', '.join(resolved_names)} → "
        f"{output_dir} [dim]({', '.join(config.formats)})[/dim]"
    )
    try:
        results = asyncio.run(
            _compile_async(compiler, config, valid_mib_dirs, resolved_names, use_http=use_http)
        )
    except KeyboardInterrupt:
        err.print("\n[yellow]Interrupted.[/yellow]")
        # typer.Exit is intentional control flow, not derived from
        # KeyboardInterrupt — suppress the spurious exception context chain.
        raise typer.Exit(1) from None
    except Exception as exc:  # noqa: BLE001
        err.print(f"[bold red]Fatal error:[/bold red] {exc}")
        raise typer.Exit(1) from exc

    _print_results(results, verbose=verbose)

    if any(r.status in {"failed", "missing"} for r in results):
        raise typer.Exit(1)


# ---------------------------------------------------------------------------
# lint
# ---------------------------------------------------------------------------


@app.command()
def lint(
    mib_names: Annotated[
        list[str] | None,
        typer.Argument(
            help="MIB names to lint (e.g. IF-MIB IP-MIB). "
            "Omit to lint every MIB found in --mib-dir directories."
        ),
    ] = None,
    output_format: Annotated[
        Literal["text", "json", "sarif"],
        typer.Option(
            "--format",
            "-f",
            help="Output format: text (default), json (machine-readable, for CI), "
            "or sarif (SARIF 2.1.0 for code scanning).",
        ),
    ] = "text",
    profile: Annotated[
        Literal["core", "strict"],
        typer.Option(
            "--profile",
            help="Lint check profile: 'core' (default) or 'strict' (full SMIv2 conformance).",
        ),
    ] = "core",
    select: Annotated[
        list[str] | None,
        typer.Option(
            "--select",
            help="Run only the specified check ID(s) (comma-separated or repeatable).",
        ),
    ] = None,
    ignore: Annotated[
        list[str] | None,
        typer.Option(
            "--ignore",
            help="Suppress the specified check ID(s) (comma-separated or repeatable).",
        ),
    ] = None,
    fail_level: Annotated[
        Literal["error", "all"],
        typer.Option(
            "--fail-level",
            help="Exit-1 threshold: 'all' (default, any finding or unresolved "
            "module) or 'error' (only error-severity findings and unresolved "
            "modules; warnings report but exit 0).",
        ),
    ] = "all",
    fix: Annotated[
        bool,
        typer.Option(
            "--fix",
            help="Apply mechanical fixes for fixable findings — type-role "
            "missing-import (add the missing FROM import when the symbol "
            "resolves to exactly one provider module in the closure) and "
            "unused-import (remove the unused symbol; drop the IMPORTS "
            "clause when it empties) — to local --mib-dir source files. "
            "Other findings are report-only, and HTTP/ZIP-sourced modules "
            "are never modified.",
        ),
    ] = False,
    diff: Annotated[
        bool,
        typer.Option(
            "--diff",
            help="Dry-run: print unified diffs of what --fix would change and "
            "write nothing. Requires --fix.",
        ),
    ] = False,
    mib_dirs: Annotated[
        list[Path] | None,
        typer.Option(
            "--mib-dir",
            "-d",
            help="Local directory to search for MIB text files. Repeat for multiple.",
        ),
    ] = None,
    online: Annotated[
        bool,
        typer.Option(
            "--online",
            help="Fetch missing MIBs from HTTP sources (mibs.pysnmp.com + mibbrowser.online). "
            "Off by default — use --mib-dir for local-only operation.",
        ),
    ] = False,
    sources: Annotated[
        list[str] | None,
        typer.Option(
            "--source",
            "-s",
            help="HTTP source URL template (@mib@ replaced with MIB name). "
            "Repeat for multiple. Implies --online; replaces default sources.",
        ),
    ] = None,
    cache_dir: Annotated[
        str | None,
        typer.Option(
            "--cache-dir",
            help="Compiled-module cache directory. Pass empty string to disable.",
        ),
    ] = None,
    cache_ttl_days: Annotated[
        int,
        typer.Option("--cache-ttl-days", help="Cache TTL in days (0 = never expire)."),
    ] = 7,
    max_mib_size: Annotated[
        int,
        typer.Option("--max-mib-size", help="Maximum MIB source size in bytes."),
    ] = 10 * 1024 * 1024,
    http_timeout: Annotated[
        float,
        typer.Option("--timeout", help="HTTP request timeout in seconds."),
    ] = 30.0,
    http_retries: Annotated[
        int,
        typer.Option("--retries", help="Number of HTTP retries on transient failure."),
    ] = 3,
    permissive: Annotated[
        bool,
        typer.Option(
            "--permissive",
            help="Accept supported vendor SMI syntax with warnings, including SMIv1 "
            "OBJECT-TYPE UNITS / STATUS current and non-standard SMIv2 labels.",
        ),
    ] = False,
) -> None:
    """Validate one or more MIB definitions and their transitive dependencies.

    Runs the same resolve pipeline as compile (fetch → parse → cache →
    resolve_oids) and reports the v1 lint check set. With no NAME arguments,
    lints every MIB discovered in --mib-dir (stem-deduped, first --mib-dir
    wins — the same discovery semantics as compile).

    With --fix, the two fixable check kinds are applied to local --mib-dir
    source files: type-role missing-import (add the missing FROM import when
    the symbol resolves to exactly one provider module in the closure) and
    unused-import (remove the unused symbol; drop the IMPORTS clause when it
    empties). Files are rewritten atomically (temp-file rename) and a fix
    that would leave the file unparseable is rolled back with an error.
    Everything else is report-only and HTTP/ZIP-sourced modules are never
    modified. --fix --diff is a dry-run: it prints unified diffs and writes
    nothing.

    Exits 0 when clean (under --fix: nothing to fix or all fixed), 1 when
    findings or unresolved modules remain (under --fail-level error: only
    error-severity findings and unresolved modules; under --fix: unfixed
    findings remain), 2 on configuration or usage errors.
    """
    if diff and not fix:
        err.print(
            "[bold red]Error:[/bold red] --diff requires --fix "
            "(it is a dry-run of the fix; without --fix nothing would be written)."
        )
        raise typer.Exit(2)

    from trishul_smi.config import CompilerConfig
    from trishul_smi.lint import (
        VALID_CHECK_IDS,
        CheckId,
        Severity,
        format_lint_report_sarif,
        format_lint_report_text,
        lint_report_to_dict,
        run_lint,
    )

    def _parse_check_ids(raw: list[str] | None, *, flag: str) -> set[CheckId] | None:
        if not raw:
            return None
        parsed: set[CheckId] = set()
        unknown: list[str] = []
        for entry in raw:
            for item in entry.split(","):
                token = item.strip()
                if not token:
                    continue
                if token not in VALID_CHECK_IDS:
                    unknown.append(token)
                else:
                    parsed.add(CheckId(token))
        if unknown:
            valid_list = ", ".join(sorted(VALID_CHECK_IDS))
            err.print(
                f"[bold red]Error:[/bold red] Unknown check ID(s) for {flag}: "
                f"{', '.join(unknown)}. Valid check IDs: {valid_list}"
            )
            raise typer.Exit(2)
        if not parsed:
            err.print(f"[bold red]Error:[/bold red] {flag} requires at least one check ID.")
            raise typer.Exit(2)
        return parsed

    selected_checks = _parse_check_ids(select, flag="--select")
    ignored_checks = _parse_check_ids(ignore, flag="--ignore")

    try:
        # dict[str, Any]: values are either list[str] or left absent entirely.
        # Any is correct here — mypy cannot check **kwargs spread into a dataclass.
        extra: dict[str, Any] = {}
        if sources:
            extra["sources"] = sources
        config = CompilerConfig(
            cache_dir=_resolve_cache_dir(cache_dir),
            cache_ttl_days=cache_ttl_days,
            max_mib_size=max_mib_size,
            http_timeout=http_timeout,
            http_retries=http_retries,
            permissive=permissive,
            **extra,
        )
    except ValueError as exc:
        err.print(f"[bold red]Configuration error:[/bold red] {exc}")
        raise typer.Exit(2) from exc

    use_http = online or bool(sources)

    valid_mib_dirs, resolved_names = _resolve_and_validate_mibs(
        mib_names, mib_dirs, use_http=use_http, verb="linted"
    )

    import asyncio

    try:
        report = asyncio.run(
            run_lint(
                resolved_names,
                config,
                mib_dirs=valid_mib_dirs,
                use_http=use_http,
                fix=fix,
                diff=diff,
                permissive=permissive,
                profile=profile,
                select=selected_checks,
                ignore=ignored_checks,
            )
        )
    except KeyboardInterrupt:
        err.print("\n[yellow]Interrupted.[/yellow]")
        # typer.Exit is intentional control flow, not derived from
        # KeyboardInterrupt — suppress the spurious exception context chain.
        raise typer.Exit(1) from None
    except Exception as exc:  # noqa: BLE001
        err.print(f"[bold red]Fatal error:[/bold red] {exc}")
        raise typer.Exit(1) from exc

    if output_format == "json":
        import orjson

        # Bypass rich.Console completely so FORCE_COLOR=1 or TTY settings can
        # never inject ANSI escape codes into machine-readable JSON output.
        sys.stdout.buffer.write(
            orjson.dumps(
                lint_report_to_dict(report),
                option=orjson.OPT_INDENT_2 | orjson.OPT_APPEND_NEWLINE,
            )
        )
        sys.stdout.buffer.flush()
    elif output_format == "sarif":
        # Bypass rich.Console completely so SARIF 2.1.0 output stays pure JSON.
        sys.stdout.buffer.write(format_lint_report_sarif(report).encode("utf-8"))
        sys.stdout.buffer.flush()
    else:
        # markup=False: finding messages may contain rich markup characters
        # (e.g. "[json] ...") and must be printed verbatim. Text mode only wraps
        # on a real terminal, never when piped to a file or CI.
        console.print(
            format_lint_report_text(report),
            markup=False,
            soft_wrap=not console.is_terminal,
        )
        # --diff dry-run: print the planned unified diffs (text mode only —
        # in JSON mode the diffs are part of the document on stdout).
        # soft_wrap=True: diff hunks must print unwrapped at any terminal
        # width (a wrapped hunk would be misleading in review).
        if diff:
            for file_path, diff_text in report.diffs.items():
                console.print()
                console.print(file_path, markup=False, soft_wrap=True)
                console.print(diff_text, markup=False, soft_wrap=True)

    if fail_level == "error":
        # CI gating mode: only error-severity findings exit 1; warnings report
        # but exit 0. Unresolved modules are hard failures (the module could
        # not be fetched or parsed at all) and exit 1 under both levels.
        has_errors = any(f.severity is Severity.ERROR for f in report.findings)
        if has_errors or report.resolve_errors:
            raise typer.Exit(1)
    elif report.findings or report.resolve_errors:
        raise typer.Exit(1)


# ---------------------------------------------------------------------------
# Async runner
# ---------------------------------------------------------------------------


async def _compile_async(
    compiler: MibCompiler,
    config: CompilerConfig,
    mib_dirs: list[Path],
    mib_names: list[str],
    *,
    use_http: bool,
) -> list[CompileResult]:
    """Wire up readers and run the compiler inside the async event loop."""
    # Deferred imports: avoids pulling httpx into the import graph at CLI
    # startup for users who use the library programmatically without HTTP.
    from trishul_smi.reader.localfile import FileReader

    for d in mib_dirs:
        if d.is_dir():
            compiler.add_reader(FileReader(d, max_size=config.max_mib_size))

    if use_http:
        from trishul_smi.reader.httpclient import HttpReader

        async with HttpReader(
            *config.sources,
            timeout=config.http_timeout,
            retries=config.http_retries,
            max_size=config.max_mib_size,
        ) as http:
            compiler.add_reader(http)
            return await compiler.compile(*mib_names)

    return await compiler.compile(*mib_names)


async def _watch_async(
    compiler: MibCompiler,
    config: CompilerConfig,
    mib_dirs: list[Path],
    mib_names: list[str],
    *,
    use_http: bool,
    verbose: bool,
    latest_status: dict[str, str] | None = None,
) -> WatchSummary:
    """Run the watch loop. Readers are assembled once — MibCompiler rejects
    add_reader() after the first compile() — and every recompile cycle reuses
    the same compiler and reader chain. Returns a WatchSummary on clean stop
    (Ctrl-C, max_cycles, or stop_event).
    """
    import asyncio
    import signal

    from trishul_smi.errors import WriterError
    from trishul_smi.models import CompileResult
    from trishul_smi.reader.localfile import FileReader
    from trishul_smi.watch import run_watch

    for d in mib_dirs:
        if d.is_dir():
            compiler.add_reader(FileReader(d, max_size=config.max_mib_size))

    local_dirs = [d for d in mib_dirs if d.is_dir()]
    if not local_dirs:
        err.print(
            "[dim]Note: no local --mib-dir sources to poll — watch will only "
            "run the initial compile.[/dim]"
        )

    def on_cycle(cycle_no: int, results: list[CompileResult]) -> None:
        if latest_status is not None:
            for r in results:
                latest_status[r.name] = r.status
        if cycle_no > 1:
            console.print(f"\n[dim]Cycle {cycle_no}:[/dim]")
        _print_results(results, verbose=verbose)

    def on_new_files(files: list[str]) -> None:
        console.print(
            f"[dim]Note: new MIB file(s) appeared in --mib-dir, adopting: {', '.join(files)}[/dim]"
        )

    def on_stale(paths: list[Path]) -> None:
        for p in paths:
            if latest_status is not None:
                latest_status[p.stem] = "stale"
            err.print(
                f"[bold yellow]Stale output:[/bold yellow] {p} — source file "
                "removed and not re-supplied by any reader"
            )

    async def compile_cycle(names: list[str]) -> list[CompileResult]:
        try:
            return await compiler.compile(*names)
        except WriterError as exc:
            # A module-file write failure must not end the watch session, but
            # it must also not vanish: mark the affected module failed so the
            # engine's exit contract (issue #40) sees the failure — the
            # session survives, and the module recovers once a later cycle
            # writes its output successfully.
            err.print(f"[bold red]Write error:[/bold red] {exc}")
            if exc.module is None:
                # A bundle-level failure (output-dir creation, OID index,
                # manifest) does not name a single module — keep the session
                # alive; the last-known-good module outputs still stand.
                return []
            return [CompileResult(name=exc.module, status="failed", error=str(exc))]

    # Ctrl-C / SIGTERM end the watch session instead of interrupting it
    # mid-cycle: route the signal to the engine's stop_event so it returns a
    # summary whose exit contract (issue #40) is evaluated by the caller. A
    # KeyboardInterrupt raised during compile_cycle is still caught by the
    # engine as a fallback.
    loop = asyncio.get_running_loop()
    stop_event = asyncio.Event()
    installed: list[signal.Signals] = []
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
            installed.append(sig)
        except (NotImplementedError, RuntimeError):
            # Non-Unix or a signal that cannot be handled on this loop — the
            # engine's KeyboardInterrupt path covers it.
            pass

    try:
        if use_http:
            from trishul_smi.reader.httpclient import HttpReader

            async with HttpReader(
                *config.sources,
                timeout=config.http_timeout,
                retries=config.http_retries,
                max_size=config.max_mib_size,
            ) as http:
                compiler.add_reader(http)
                return await run_watch(
                    compile_cycle,
                    initial_names=mib_names,
                    mib_dirs=local_dirs,
                    output_dir=config.output_dir,
                    stop_event=stop_event,
                    on_cycle=on_cycle,
                    on_new_files=on_new_files,
                    on_stale=on_stale,
                )

        return await run_watch(
            compile_cycle,
            initial_names=mib_names,
            mib_dirs=local_dirs,
            output_dir=config.output_dir,
            stop_event=stop_event,
            on_cycle=on_cycle,
            on_new_files=on_new_files,
            on_stale=on_stale,
        )
    finally:
        for sig in installed:
            loop.remove_signal_handler(sig)


# ---------------------------------------------------------------------------
# Output formatting
# ---------------------------------------------------------------------------


def _print_results(results: list[CompileResult], *, verbose: bool) -> None:
    from rich import box
    from rich.markup import escape
    from rich.table import Table

    compiled = [r for r in results if r.status == "compiled"]
    cached = [r for r in results if r.status == "cached"]
    failed = [r for r in results if r.status == "failed"]
    missing = [r for r in results if r.status == "missing"]
    warned = [r for r in results if r.status in {"compiled", "cached"} and r.warnings]

    tbl = Table(box=box.SIMPLE, show_header=True, header_style="bold")
    tbl.add_column("Status", width=10)
    tbl.add_column("Module", style="cyan")
    tbl.add_column("Details")

    for r in results:
        if r.status in {"compiled", "cached"}:
            icon = "[green]✅[/green]" if r.status == "compiled" else "[cyan]♻[/cyan]"
            if r.warnings:
                detail = f"[yellow]{len(r.warnings)} warning(s)[/yellow]"
            elif verbose:
                detail = "  ".join(str(p) for p in r.output_paths)
            else:
                detail = ""
            name_cell = f"[dim]{r.name}[/dim]" if r.is_dependency and not verbose else r.name
        elif r.status == "missing":
            icon = "[dim]–[/dim]"
            detail = f"[dim]{escape(r.error or '')}[/dim]"
            name_cell = f"[dim]{r.name}[/dim]"
        else:
            icon = "[red]❌[/red]"
            detail = f"[red]{escape(r.error or '')}[/red]"
            name_cell = r.name
        tbl.add_row(icon, name_cell, detail)

    console.print(tbl)

    parts = [f"[green]{len(compiled)} compiled[/green]"]
    if cached:
        parts.append(f"[cyan]{len(cached)} cached[/cyan]")
    if failed:
        parts.append(f"[red]{len(failed)} failed[/red]")
    if missing:
        parts.append(f"[dim]{len(missing)} missing[/dim]")
    if warned:
        parts.append(f"[yellow]{len(warned)} with warnings[/yellow]")
    console.print("  ".join(parts))

    if warned:
        console.print()
        for r in warned:
            console.print(f"[cyan]{r.name}[/cyan] [yellow]({len(r.warnings)} warning(s)):[/yellow]")
            for w in r.warnings:
                console.print(f"  [yellow]•[/yellow] {w}")


# ---------------------------------------------------------------------------
# check
# ---------------------------------------------------------------------------


@app.command()
def check(
    paths: Annotated[
        list[Path],
        typer.Argument(
            help="One or more MIB files or directories to validate.",
        ),
    ],
    permissive: Annotated[
        bool,
        typer.Option(
            "--permissive",
            help="Accept supported vendor SMI syntax with warnings, including SMIv1 "
            "OBJECT-TYPE UNITS / STATUS current and non-standard SMIv2 labels.",
        ),
    ] = False,
    fast: Annotated[
        bool,
        typer.Option(
            "--fast",
            help="Run fast structural MIB header sniffing only (skip full ASN.1 parse).",
        ),
    ] = False,
    output_format: Annotated[
        Literal["text", "json"],
        typer.Option(
            "--format",
            "-f",
            help="Output format: text (default) or json.",
        ),
    ] = "text",
) -> None:
    """Validate MIB files without dependency resolution or writing output.

    Accepts one or more files or directories (directories are expanded to
    non-dotfile regular files in sorted order).

    Exits 0 when all checked files are valid, 1 when any file is invalid or
    not a MIB, and 2 on missing paths or invalid CLI options.
    """
    from trishul_smi.validation import (
        HINT_NOT_A_MIB,
        ValidationResult,
        is_mib_file,
        validate_mib,
    )

    targets: list[Path] = []
    for p in paths:
        if not p.exists():
            from rich.markup import escape

            err.print(f"[bold red]Error:[/bold red] Path does not exist: {escape(str(p))}")
            raise typer.Exit(2)
        if p.is_dir():
            try:
                children = sorted(p.iterdir())
            except OSError as exc:
                from rich.markup import escape

                err.print(
                    f"[bold red]Error:[/bold red] Cannot read directory {escape(str(p))}: "
                    f"{escape(str(exc))}"
                )
                raise typer.Exit(2) from exc
            for child in children:
                if child.name.startswith("."):
                    continue
                if child.is_file():
                    targets.append(child)
        elif p.is_file():
            targets.append(p)
        else:
            from rich.markup import escape

            err.print(
                "[bold red]Error:[/bold red] Path is neither a regular file nor a directory: "
                f"{escape(str(p))}"
            )
            raise typer.Exit(2)

    if not targets:
        err.print("[bold red]Error:[/bold red] No files found to check.")
        raise typer.Exit(2)

    results: list[ValidationResult] = []
    for target in targets:
        if fast:
            ok = is_mib_file(target)
            results.append(
                ValidationResult(
                    valid=ok,
                    is_mib=ok,
                    path=target,
                    error=None if ok else HINT_NOT_A_MIB,
                    hint=None if ok else HINT_NOT_A_MIB,
                )
            )
        else:
            results.append(validate_mib(target, permissive=permissive))

    passed = sum(1 for r in results if r.valid)
    failed = len(results) - passed
    all_valid = failed == 0

    if output_format == "json":
        import orjson

        payload = {
            "valid": all_valid,
            "fast": fast,
            "permissive": permissive,
            "checked": len(results),
            "passed": passed,
            "failed": failed,
            "results": [r.to_dict() for r in results],
        }
        sys.stdout.buffer.write(
            orjson.dumps(payload, option=orjson.OPT_INDENT_2 | orjson.OPT_APPEND_NEWLINE)
        )
        sys.stdout.buffer.flush()
    else:
        for r in results:
            if r.valid:
                if fast:
                    detail = "MIB header detected"
                else:
                    detail = f"{r.module_name}, {r.dialect}"
                    if r.warnings:
                        detail += f", {len(r.warnings)} warning(s)"
                console.print(f"OK   {r.path} ({detail})", markup=False)
                for w in r.warnings:
                    console.print(f"  warning: {w}", markup=False)
            else:
                console.print(f"FAIL {r.path}: {r.error}", markup=False)
                if r.hint and r.hint not in (r.error or ""):
                    console.print(f"  Hint: {r.hint}", markup=False)
        console.print(
            f"Checked {len(results)} file(s): {passed} valid, {failed} invalid.",
            markup=False,
        )

    if not all_valid:
        raise typer.Exit(1)


# ---------------------------------------------------------------------------
# convert
# ---------------------------------------------------------------------------


@app.command()
def convert(
    input_file: Annotated[
        Path,
        typer.Argument(help="Compiled PySNMP .py MIB file to convert to JSON."),
    ],
    output_dir: Annotated[
        Path,
        typer.Option("--output-dir", "-o", help="Directory for JSON output."),
    ] = Path("./mibs-output"),
    no_texts: Annotated[
        bool,
        typer.Option(
            "--no-texts",
            help="Omit description, organization, and contact text from output for leaner files. "
            "Structural metadata (OIDs, dates, types) is always preserved.",
        ),
    ] = False,
    reproducible: Annotated[
        bool,
        typer.Option(
            "--reproducible",
            help="Pin generated_at to a fixed epoch so repeated converts of the "
            "same source produce byte-identical output files.",
        ),
    ] = False,
) -> None:
    """Convert a compiled PySNMP .py MIB module to JSON."""
    from trishul_smi.config import validate_mib_name
    from trishul_smi.convert import PySNMPReader
    from trishul_smi.output.json_fmt import JsonFormatter
    from trishul_smi.output.json_ir import make_json_artifact_metadata

    if not input_file.is_file():
        err.print(f"[bold red]Error:[/bold red] {input_file} is not a file.")
        raise typer.Exit(2)

    try:
        module = PySNMPReader().read(input_file)
    except Exception as exc:  # noqa: BLE001
        err.print(f"[bold red]Parse error:[/bold red] {exc}")
        raise typer.Exit(1) from exc

    # Path-safety choke point (C1): the module name comes from the file's
    # exportSymbols() call and is interpolated into the output filename below.
    # A crafted name like '../outside' must never escape --output-dir — reject
    # it before any directory is created or file is written.
    try:
        validate_mib_name(module.name)
    except ValueError as exc:
        err.print(f"[bold red]Invalid module name:[/bold red] {exc}")
        raise typer.Exit(1) from exc

    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        out_path = output_dir / f"{module.name}.json"
        metadata = make_json_artifact_metadata(reproducible=reproducible)
        from trishul_smi.compiler import _atomic_write

        content = JsonFormatter(no_texts=no_texts, artifact_metadata=metadata).format(module)
        _atomic_write(out_path, content)
    except OSError as exc:
        err.print(f"[bold red]Write error:[/bold red] {exc}")
        raise typer.Exit(1) from exc

    console.print(f"[green]✅[/green] {module.name} → {out_path}")


def __getattr__(name: str) -> Any:
    """Lazy module attributes kept for backwards-compatible monkeypatching."""
    if name == "importlib":
        import importlib.metadata

        globals()["importlib"] = importlib
        return importlib
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
