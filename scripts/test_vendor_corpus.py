#!/usr/bin/env python3
"""Reproducible LibreNMS vendor MIB corpus benchmark & strict-vs-permissive comparison.

Performs a shallow sparse checkout of ``https://github.com/librenms/librenms.git``
covering the standard IETF/IANA MIBs and selected vendor directories, compiles each
vendor corpus offline with ``trishul-smi`` (dry-run), and prints a strict vs
permissive comparison table showing rescued modules.

Examples
--------
    # Run strict + permissive comparison across all default vendor corpora:
    python3 scripts/test_vendor_corpus.py

    # Run a subset of vendors and keep the sparse checkout for inspection:
    python3 scripts/test_vendor_corpus.py --vendors mimosa,huawei --keep-dir /tmp/librenms-mibs

    # Run permissive-only on a pinned git ref:
    python3 scripts/test_vendor_corpus.py --ref master --permissive
"""

from __future__ import annotations

import argparse
import asyncio
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from trishul_smi import CompilerConfig, FileReader, MibCompiler

LIBRENMS_REPO_URL = "https://github.com/librenms/librenms.git"

# Maps friendly vendor key -> sparse-checkout path inside librenms/mibs
VENDOR_PATHS: dict[str, str] = {
    "standard": "mibs",
    "alcatel": "mibs/alcatel",
    "arista": "mibs/arista",
    "ceragon": "mibs/ceraos",
    "cisco": "mibs/cisco",
    "ericsson": "mibs/ericsson",
    "huawei": "mibs/huawei",
    "juniper": "mibs/juniper",
    "mimosa": "mibs/mimosa",
    "nokia": "mibs/nokia",
}

MIB_EXTENSIONS = frozenset({"", ".mib", ".my", ".txt"})


@dataclass
class CorpusStats:
    vendor: str
    total: int
    strict_ok: int | None = None
    permissive_ok: int | None = None
    elapsed_s: float = 0.0

    @property
    def rescued(self) -> int:
        if self.strict_ok is None or self.permissive_ok is None:
            return 0
        return self.permissive_ok - self.strict_ok


def _run_git(args: list[str], *, cwd: Path | None = None) -> None:
    try:
        subprocess.run(
            ["git", *args],
            cwd=cwd,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or "").strip()
        if detail:
            print(f"git {' '.join(args)} failed:\n{detail}", file=sys.stderr)
        raise


def _sparse_patterns(vendors: list[str]) -> list[str]:
    """Build --no-cone sparse-checkout patterns for root mibs/* files + selected vendor dirs."""
    patterns = ["/mibs/*", "!/mibs/*/"]
    for vendor in vendors:
        rel = VENDOR_PATHS[vendor]
        if rel != "mibs":
            pat = f"/{rel}/"
            if pat not in patterns:
                patterns.append(pat)
    return patterns


def _checkout_corpus(dest: Path, *, ref: str, vendors: list[str]) -> Path:
    """Shallow sparse-checkout of the requested LibreNMS MIB directories."""
    patterns = _sparse_patterns(vendors)
    if dest.exists() and (dest / ".git").is_dir():
        missing = [v for v in vendors if not (dest / VENDOR_PATHS[v]).is_dir()]
        if missing or not (dest / "mibs").is_dir():
            _run_git(["sparse-checkout", "set", "--no-cone", *patterns], cwd=dest)
            _run_git(["checkout", ref], cwd=dest)
        return dest / "mibs"

    dest.parent.mkdir(parents=True, exist_ok=True)
    _run_git(
        [
            "clone",
            "--depth",
            "1",
            "--filter=blob:none",
            "--sparse",
            "--no-checkout",
            "--branch",
            ref,
            LIBRENMS_REPO_URL,
            str(dest),
        ]
    )
    _run_git(["sparse-checkout", "set", "--no-cone", *patterns], cwd=dest)
    _run_git(["checkout", ref], cwd=dest)
    return dest / "mibs"


def _discover_mibs(directory: Path) -> list[str]:
    """Return deduplicated MIB stems in *directory*, skipping hidden dotfiles."""
    if not directory.is_dir():
        return []
    seen: set[str] = set()
    names: list[str] = []
    for entry in sorted(directory.iterdir()):
        if entry.name.startswith("."):
            continue
        if entry.is_file() and entry.suffix.lower() in MIB_EXTENSIONS:
            stem = entry.stem
            if stem not in seen:
                seen.add(stem)
                names.append(stem)
    return names


async def _compile_vendor(
    vendor_dir: Path,
    standard_dir: Path,
    mib_names: list[str],
    *,
    permissive: bool,
    cache_dir: Path | None,
) -> int:
    """Compile *mib_names* in dry-run mode and return count of compiled/cached requested MIBs."""
    if not mib_names:
        return 0
    cfg = CompilerConfig(
        cache_dir=cache_dir,
        dry_run=True,
        permissive=permissive,
    )
    compiler = MibCompiler(cfg)
    compiler.add_reader(FileReader(vendor_dir))
    if vendor_dir != standard_dir and standard_dir.is_dir():
        compiler.add_reader(FileReader(standard_dir))
    results = await compiler.compile(*mib_names)
    requested = set(mib_names)
    return sum(
        1
        for r in results
        if not r.is_dependency and r.name in requested and r.status in ("compiled", "cached")
    )


def _format_pct(ok: int | None, total: int) -> str:
    if ok is None:
        return "—"
    if total == 0:
        return "0.0%"
    return f"{(ok / total) * 100.0:.1f}%"


def _print_table(rows: list[CorpusStats], *, show_strict: bool, show_permissive: bool) -> None:
    headers = ["Vendor", "Total"]
    if show_strict:
        headers.extend(["Strict OK", "Strict %"])
    if show_permissive:
        headers.extend(["Permissive OK", "Permissive %"])
    if show_strict and show_permissive:
        headers.append("Rescued")
    headers.append("Time (s)")

    table_rows: list[list[str]] = []
    for r in rows:
        row = [r.vendor, str(r.total)]
        if show_strict:
            row.extend([str(r.strict_ok or 0), _format_pct(r.strict_ok, r.total)])
        if show_permissive:
            row.extend([str(r.permissive_ok or 0), _format_pct(r.permissive_ok, r.total)])
        if show_strict and show_permissive:
            row.append(f"+{r.rescued}" if r.rescued > 0 else str(r.rescued))
        row.append(f"{r.elapsed_s:.2f}")
        table_rows.append(row)

    total_mibs = sum(r.total for r in rows)
    total_strict = sum(r.strict_ok or 0 for r in rows) if show_strict else None
    total_perm = sum(r.permissive_ok or 0 for r in rows) if show_permissive else None
    total_rescued = (
        (total_perm - total_strict) if (total_strict is not None and total_perm is not None) else 0
    )
    total_time = sum(r.elapsed_s for r in rows)

    summary = ["TOTAL", str(total_mibs)]
    if show_strict:
        summary.extend([str(total_strict or 0), _format_pct(total_strict, total_mibs)])
    if show_permissive:
        summary.extend([str(total_perm or 0), _format_pct(total_perm, total_mibs)])
    if show_strict and show_permissive:
        summary.append(f"+{total_rescued}" if total_rescued > 0 else str(total_rescued))
    summary.append(f"{total_time:.2f}")

    all_rows = [headers, *table_rows, summary]
    widths = [max(len(row[i]) for row in all_rows) for i in range(len(headers))]

    def _fmt(row: list[str]) -> str:
        cells = [
            row[i].ljust(widths[i]) if i == 0 else row[i].rjust(widths[i]) for i in range(len(row))
        ]
        return " | ".join(cells)

    sep = "-+-".join("-" * w for w in widths)
    print(_fmt(headers))
    print(sep)
    for row in table_rows:
        print(_fmt(row))
    print(sep)
    print(_fmt(summary))


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Compile LibreNMS vendor MIB corpora in strict vs permissive mode."
    )
    parser.add_argument(
        "--ref",
        default="master",
        help="Git branch or tag in librenms/librenms to sparse-checkout (default: master).",
    )
    parser.add_argument(
        "--vendors",
        default=",".join(VENDOR_PATHS.keys()),
        help=(
            f"Comma-separated vendor keys to test (available: {', '.join(VENDOR_PATHS.keys())})."
        ),
    )
    parser.add_argument(
        "--cache-dir",
        default="",
        help="Optional compiled-module cache directory (default: disabled).",
    )
    parser.add_argument(
        "--keep-dir",
        default="",
        help="Optional directory to keep/reuse the sparse LibreNMS checkout.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--both",
        action="store_true",
        help="Run both strict and permissive modes and report rescued counts (default).",
    )
    mode.add_argument(
        "--strict",
        action="store_true",
        help="Run strict mode only.",
    )
    mode.add_argument(
        "--permissive",
        action="store_true",
        help="Run permissive mode only.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.ref.startswith("-"):
        print(f"Invalid --ref value {args.ref!r}: ref must not start with '-'.", file=sys.stderr)
        return 2

    vendors = [v.strip().lower() for v in args.vendors.split(",") if v.strip()]
    unknown = [v for v in vendors if v not in VENDOR_PATHS]
    if unknown:
        print(
            f"Unknown vendor(s): {', '.join(unknown)}. Valid: {', '.join(VENDOR_PATHS.keys())}",
            file=sys.stderr,
        )
        return 2

    run_strict = args.strict or args.both or (not args.strict and not args.permissive)
    run_permissive = args.permissive or args.both or (not args.strict and not args.permissive)
    cache_dir = Path(args.cache_dir) if args.cache_dir else None

    tmp_root: Path | None = None
    if args.keep_dir:
        checkout_dir = Path(args.keep_dir)
    else:
        tmp_root = Path(tempfile.mkdtemp(prefix="trishul_librenms_"))
        checkout_dir = tmp_root / "librenms"

    try:
        print(f"Checking out LibreNMS ({args.ref}) for {len(vendors)} corpus group(s)...")
        mibs_root = _checkout_corpus(checkout_dir, ref=args.ref, vendors=vendors)
        stats: list[CorpusStats] = []
        for vendor in vendors:
            rel = VENDOR_PATHS[vendor]
            vendor_dir = checkout_dir / rel
            mib_names = _discover_mibs(vendor_dir)
            t0 = time.perf_counter()
            strict_ok: int | None = None
            perm_ok: int | None = None
            if run_strict:
                strict_ok = asyncio.run(
                    _compile_vendor(
                        vendor_dir,
                        mibs_root,
                        mib_names,
                        permissive=False,
                        cache_dir=cache_dir,
                    )
                )
            if run_permissive:
                perm_ok = asyncio.run(
                    _compile_vendor(
                        vendor_dir,
                        mibs_root,
                        mib_names,
                        permissive=True,
                        cache_dir=cache_dir,
                    )
                )
            elapsed = time.perf_counter() - t0
            stats.append(
                CorpusStats(
                    vendor=vendor,
                    total=len(mib_names),
                    strict_ok=strict_ok,
                    permissive_ok=perm_ok,
                    elapsed_s=elapsed,
                )
            )
        print()
        _print_table(stats, show_strict=run_strict, show_permissive=run_permissive)
        return 0
    finally:
        if tmp_root is not None:
            shutil.rmtree(tmp_root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
