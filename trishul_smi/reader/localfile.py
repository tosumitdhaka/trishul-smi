from __future__ import annotations

import logging
import sys
from os import fstat
from pathlib import Path
from stat import S_ISREG
from typing import BinaryIO

from trishul_smi._disk_io import run_disk_io
from trishul_smi.config import validate_mib_name
from trishul_smi.errors import MibNotFoundError, MibSizeLimitError
from trishul_smi.reader.base import AbstractReader

_logger = logging.getLogger("trishul_smi.reader")

_EXTENSIONS = ["", ".mib", ".txt", ".my"]


def _read_bounded(fh: BinaryIO, max_size: int, candidate: Path) -> bytes:
    limit = max_size + 1
    request = limit
    if isinstance(limit, int) and 1 < limit <= sys.maxsize:
        try:
            metadata = fstat(fh.fileno())
        except (AttributeError, OSError):
            pass  # No usable hint: keep the original bounded read.
        else:
            if S_ISREG(metadata.st_mode) and metadata.st_size >= 0:
                request = min(limit, metadata.st_size + 1)

    data = fh.read(request)
    if len(data) < request:
        return data  # EOF on a blocking buffered file, usually in one small read.
    if len(data) <= max_size:
        # The file grew, or a pseudo-file reported zero. Continue on the same
        # descriptor; check actual bytes before joining any parts.
        parts = [data]
        total = len(data)
        while total < limit:
            request = min(64 * 1024, limit - total)
            chunk = fh.read(request)
            total += len(chunk)
            if total > max_size:
                break
            parts.append(chunk)
            if len(chunk) < request:
                return b"".join(parts)
    raise MibSizeLimitError(f"{candidate} exceeds size limit of {max_size} bytes")


class FileReader(AbstractReader):
    """Reads MIB files from one or more local filesystem directories."""

    def __init__(self, *dirs: str | Path, max_size: int = 10 * 1024 * 1024) -> None:
        self._dirs: list[Path] = [Path(d) for d in dirs]
        self._resolved_dirs: list[Path] = [d.resolve() for d in self._dirs]
        self._max_size = max_size

    async def fetch_with_source(self, mib_name: str) -> tuple[str, Path | None]:
        """Read *mib_name* and return ``(text, path)`` atomically from one scan."""
        validate_mib_name(mib_name)
        return await run_disk_io(self._read_with_source, mib_name)

    def _read_with_source(self, mib_name: str) -> tuple[str, Path | None]:
        for directory, resolved_dir in zip(self._dirs, self._resolved_dirs, strict=True):
            for ext in _EXTENSIONS:
                candidate = directory / f"{mib_name}{ext}"
                if not candidate.is_file():
                    continue
                resolved_candidate = candidate.resolve()
                if not resolved_candidate.is_relative_to(resolved_dir):
                    _logger.warning(
                        "Refusing to read %s: resolved path %s escapes directory %s",
                        candidate,
                        resolved_candidate,
                        resolved_dir,
                    )
                    continue
                # An opened-file size is only an allocation hint, never a validation.
                with open(resolved_candidate, "rb") as fh:
                    data = _read_bounded(fh, self._max_size, candidate)
                try:
                    return data.decode("utf-8"), candidate
                except UnicodeDecodeError:
                    # Old vendor MIBs are sometimes latin-1. latin-1 maps every
                    # byte 1:1, so re-decoding is lossless — the round-trip
                    # bytes are preserved instead of being silently replaced
                    # with U+FFFD (issue #24).
                    _logger.warning(
                        "%s is not valid UTF-8; falling back to latin-1 decode",
                        candidate,
                    )
                    return data.decode("latin-1"), candidate
        raise MibNotFoundError(
            f"MIB '{mib_name}' not found in directories: " + ", ".join(str(d) for d in self._dirs)
        )

    async def fetch(self, mib_name: str) -> str:
        text, _ = await self.fetch_with_source(mib_name)
        return text

    def local_path(self, mib_name: str) -> Path | None:
        """Return the local file path ``fetch()`` would serve for *mib_name*.

        Mirrors fetch()'s directory/extension search order exactly; None when
        no file matches. Lets the resolver report the ACTUAL source file of a
        resolved module (issue C2) — a misnamed file (stem != declared module
        name) is looked up by its requested name, i.e. by its real path.
        """
        validate_mib_name(mib_name)
        for directory, resolved_dir in zip(self._dirs, self._resolved_dirs, strict=True):
            for ext in _EXTENSIONS:
                candidate = directory / f"{mib_name}{ext}"
                if not candidate.is_file():
                    continue
                resolved_candidate = candidate.resolve()
                if not resolved_candidate.is_relative_to(resolved_dir):
                    continue
                return candidate
        return None
