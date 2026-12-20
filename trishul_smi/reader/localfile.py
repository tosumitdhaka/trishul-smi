from __future__ import annotations

import logging
from pathlib import Path

from trishul_smi.config import validate_mib_name
from trishul_smi.errors import MibNotFoundError, MibSizeLimitError
from trishul_smi.reader.base import AbstractReader

_logger = logging.getLogger("trishul_smi.reader")

_EXTENSIONS = ["", ".mib", ".txt", ".my"]


class FileReader(AbstractReader):
    """Reads MIB files from one or more local filesystem directories."""

    def __init__(self, *dirs: str | Path, max_size: int = 10 * 1024 * 1024) -> None:
        self._dirs: list[Path] = [Path(d) for d in dirs]
        self._resolved_dirs: list[Path] = [d.resolve() for d in self._dirs]
        self._max_size = max_size

    async def fetch_with_source(self, mib_name: str) -> tuple[str, Path | None]:
        """Read *mib_name* and return ``(text, path)`` atomically from one scan."""
        validate_mib_name(mib_name)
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
                # Open first, check size after read to avoid TOCTOU race
                # between stat() and open(). Read max_size+1 bytes so we can
                # detect an overrun without reading the entire file.
                with open(resolved_candidate, "rb") as fh:
                    data = fh.read(self._max_size + 1)
                if len(data) > self._max_size:
                    raise MibSizeLimitError(
                        f"{candidate} exceeds size limit of {self._max_size} bytes"
                    )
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
