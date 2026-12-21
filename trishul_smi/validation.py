"""Fast input MIB file validation and pre-flight sniffing (issue #71).

Provides zero-Lark structural sniffing (:func:`is_mib_source`, :func:`is_mib_file`)
and a lightweight parse-only validation API (:func:`validate_mib`) that distinguishes
"not an SMI MIB file" from an actual ASN.1/SMI syntax error without running
dependency resolution or writing output files.
"""

from __future__ import annotations

import re
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any

HINT_NOT_A_MIB = (
    "Input does not appear to be an SMI MIB module (missing 'DEFINITIONS ::= BEGIN' header)."
)

# ASN.1 comment: starts with "--" and ends at the next "--" on the same line or at EOL.
_ASN1_COMMENT_RE = re.compile(r"--[^-\n]*(?:-(?!-)[^-\n]*)*(?:--)?")

# Standard SMI module header anchored at start (after optional whitespace/comments):
# <MODULE-NAME> DEFINITIONS ::= BEGIN
_MIB_HEADER_RE = re.compile(
    r"\A\s*[A-Za-z][A-Za-z0-9\-]*\s+DEFINITIONS\s*::=\s*BEGIN(?![A-Za-z0-9\-])"
)

_DEFAULT_MAX_SCAN_BYTES = 65536
_DEFAULT_MAX_MIB_SIZE = 10 * 1024 * 1024


@dataclass(frozen=True)
class ValidationResult:
    """Result of validating a single MIB source string or file."""

    valid: bool
    is_mib: bool
    path: Path | None = None
    module_name: str | None = None
    dialect: str | None = None
    warnings: tuple[str, ...] = ()
    error: str | None = None
    line: int | None = None
    column: int | None = None
    hint: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        return {
            "valid": self.valid,
            "is_mib": self.is_mib,
            "path": str(self.path) if self.path is not None else None,
            "module_name": self.module_name,
            "dialect": self.dialect,
            "warnings": list(self.warnings),
            "error": self.error,
            "line": self.line,
            "column": self.column,
            "hint": self.hint,
        }


def is_mib_source(text: str, *, max_scan_chars: int = _DEFAULT_MAX_SCAN_BYTES) -> bool:
    """Return ``True`` if *text* structurally looks like an SMI MIB module.

    Zero-dependency, zero-Lark fast check: rejects empty strings and NUL-byte
    payloads, strips ASN.1 ``--`` comments within the first *max_scan_chars*
    characters, and verifies the presence of a ``<MODULE-NAME> DEFINITIONS ::= BEGIN``
    module header.
    """
    if not text or max_scan_chars <= 0 or "\x00" in text:
        return False
    head = text[:max_scan_chars].lstrip("\ufeff")
    cleaned = _ASN1_COMMENT_RE.sub(" ", head)
    return _MIB_HEADER_RE.match(cleaned) is not None


def _decode_bytes(raw: bytes) -> str:
    """Decode raw bytes as UTF-8, falling back to Latin-1 for legacy vendor MIBs."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def is_mib_file(path: Path | str, *, max_bytes: int = _DEFAULT_MAX_SCAN_BYTES) -> bool:
    """Return ``True`` if *path* is an existing regular file that looks like a MIB.

    Reads at most *max_bytes* bytes, rejects empty or binary (NUL-byte) files,
    decodes UTF-8 with Latin-1 fallback, and delegates to :func:`is_mib_source`.
    """
    if max_bytes <= 0:
        return False
    file_path = Path(path)
    try:
        st = file_path.stat()
        if not stat.S_ISREG(st.st_mode) or st.st_size == 0:
            return False
        with file_path.open("rb") as fh:
            raw = fh.read(max_bytes)
    except OSError:
        return False

    if not raw or b"\x00" in raw:
        return False

    text = _decode_bytes(raw)
    return is_mib_source(text, max_scan_chars=len(text))


def validate_mib(
    source_or_path: Path | str,
    *,
    permissive: bool = False,
    is_path: bool | None = None,
    max_mib_size: int = _DEFAULT_MAX_MIB_SIZE,
) -> ValidationResult:
    """Validate a single MIB source string or file without resolving dependencies.

    Runs :func:`is_mib_source` first so non-MIB inputs (such as ``README.txt``,
    HTML error pages, or binary files) fail fast with ``is_mib=False`` and
    :data:`HINT_NOT_A_MIB` without importing or invoking Lark.
    """
    treat_as_path = isinstance(source_or_path, Path) or is_path is True
    file_path: Path | None = None

    if treat_as_path:
        import os

        file_path = Path(source_or_path)
        try:
            flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
            fd = os.open(file_path, flags)
            try:
                st = os.fstat(fd)
                if not stat.S_ISREG(st.st_mode):
                    return ValidationResult(
                        valid=False,
                        is_mib=False,
                        path=file_path,
                        error=f"Not a regular file: {file_path}",
                    )
                if st.st_size > max_mib_size:
                    return ValidationResult(
                        valid=False,
                        is_mib=False,
                        path=file_path,
                        error=(
                            f"File exceeds maximum MIB size ({st.st_size} > {max_mib_size} bytes)."
                        ),
                    )
                with os.fdopen(fd, "rb") as fh:
                    fd = -1
                    raw = fh.read(max_mib_size + 1)
            finally:
                if fd >= 0:
                    os.close(fd)
        except IsADirectoryError:
            return ValidationResult(
                valid=False,
                is_mib=False,
                path=file_path,
                error=f"Not a regular file: {file_path}",
            )
        except PermissionError as exc:
            # On Windows, os.open() on a directory raises PermissionError (WinError 5)
            # instead of IsADirectoryError.
            try:
                if file_path.is_dir():
                    return ValidationResult(
                        valid=False,
                        is_mib=False,
                        path=file_path,
                        error=f"Not a regular file: {file_path}",
                    )
            except OSError:
                pass
            return ValidationResult(
                valid=False,
                is_mib=False,
                path=file_path,
                error=f"Cannot read file: {exc}",
            )
        except OSError as exc:
            return ValidationResult(
                valid=False,
                is_mib=False,
                path=file_path,
                error=f"Cannot read file: {exc}",
            )
        if len(raw) > max_mib_size:
            return ValidationResult(
                valid=False,
                is_mib=False,
                path=file_path,
                error=f"File exceeds maximum MIB size ({len(raw)} > {max_mib_size} bytes).",
            )
        if b"\x00" in raw:
            return ValidationResult(
                valid=False,
                is_mib=False,
                path=file_path,
                error=HINT_NOT_A_MIB,
                hint=HINT_NOT_A_MIB,
            )
        text = _decode_bytes(raw)
    else:
        assert isinstance(source_or_path, str)
        text = source_or_path
        if len(text.encode("utf-8", errors="replace")) > max_mib_size:
            return ValidationResult(
                valid=False,
                is_mib=False,
                path=None,
                error=f"Source exceeds maximum MIB size ({max_mib_size} bytes).",
            )

    if not is_mib_source(text):
        return ValidationResult(
            valid=False,
            is_mib=False,
            path=file_path,
            error=HINT_NOT_A_MIB,
            hint=HINT_NOT_A_MIB,
        )

    from trishul_smi.errors import ParseError
    from trishul_smi.parser import SmiParser

    try:
        mod = SmiParser().parse(text, permissive=permissive)
    except ParseError as exc:
        return ValidationResult(
            valid=False,
            is_mib=True,
            path=file_path,
            error=str(exc),
            line=exc.line,
            column=exc.column,
            hint=exc.hint,
        )

    return ValidationResult(
        valid=True,
        is_mib=True,
        path=file_path,
        module_name=mod.name,
        dialect=mod.language,
        warnings=tuple(mod.warnings),
    )


__all__ = [
    "HINT_NOT_A_MIB",
    "ValidationResult",
    "is_mib_file",
    "is_mib_source",
    "validate_mib",
]
