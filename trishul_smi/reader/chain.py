"""ReaderChain: tries a sequence of readers in priority order.

ReaderChain satisfies FetchProtocol so it can be passed directly to
MibResolver and MibCompiler without any special handling.

Fallback semantics:
- MibNotFoundError from a reader → try next reader.
- Any other exception (MibSizeLimitError, NetworkError after retries, …)
  propagates immediately without trying further readers.

This prevents a size-limit hit on reader 1 from silently falling through
to a second reader that might return a truncated or stale copy.
"""

from __future__ import annotations

from pathlib import Path

from trishul_smi.errors import MibNotFoundError
from trishul_smi.reader.base import FetchProtocol


class ReaderChain:
    """Try a list of readers in order; return the first successful result.

    Example::

        chain = ReaderChain(
            FileReader("/usr/share/snmp/mibs"),
            ZipReader("/opt/vendor-mibs.zip"),
            http_reader,
        )
        text = await chain.fetch("IF-MIB")
    """

    def __init__(self, *readers: FetchProtocol) -> None:
        if not readers:
            raise ValueError("ReaderChain requires at least one reader")
        self._readers: list[FetchProtocol] = list(readers)

    def append(self, reader: FetchProtocol) -> None:
        """Add a reader to the end of the chain at runtime.

        Note:
            ``MibCompiler`` does **not** call this method internally — it
            always constructs a fresh ``ReaderChain(*self._readers)`` at the
            start of each ``compile()`` call. This method is provided for
            library consumers who manage a ``ReaderChain`` directly and need
            to add readers after construction (e.g. in a long-running service
            that registers sources lazily). It is not used by the CLI or the
            compiler pipeline in v0.1.
        """
        self._readers.append(reader)

    async def fetch_with_source(self, mib_name: str) -> tuple[str, Path | None]:
        """Try each reader in order and return ``(text, local_path)`` from the winner.

        Calling ``local_path()`` only on the reader that actually served
        *mib_name* prevents misattribution when a non-local reader (e.g.
        ``ZipReader`` or a mock reader) shadows a later ``FileReader``.
        """
        last_exc: MibNotFoundError | None = None
        for reader in self._readers:
            try:
                fetch_with_src = getattr(reader, "fetch_with_source", None)
                if callable(fetch_with_src):
                    text, path = await fetch_with_src(mib_name)
                    return text, path
                text = await reader.fetch(mib_name)
                return text, reader.local_path(mib_name)
            except MibNotFoundError as exc:
                last_exc = exc
                # continue to next reader
        # Guaranteed: the constructor requires >= 1 reader, so the loop always
        # runs at least one iteration and every iteration either returns or
        # sets last_exc. Use an explicit raise of the last exception rather
        # than `assert last_exc is not None`, which silently disappears under
        # `python -O` and would leave the chain returning None (issue #24).
        if last_exc is None:  # pragma: no cover - unreachable by construction
            raise MibNotFoundError(f"MIB '{mib_name}' not found")
        raise last_exc

    async def fetch(self, mib_name: str) -> str:
        """Try each reader in order; raise the last MibNotFoundError if all fail."""
        text, _ = await self.fetch_with_source(mib_name)
        return text

    def local_path(self, mib_name: str) -> Path | None:
        """Return the local file path the first reader that can serve
        *mib_name* would read, or None when no reader has a local file for it.

        Mirrors fetch()'s first-wins fallback order, so the path reported for
        a module is the ACTUAL file that supplied it (issue C2). Readers
        without a local-file notion (HTTP/ZIP) contribute None and are
        skipped.
        """
        for reader in self._readers:
            path = reader.local_path(mib_name)
            if path is not None:
                return path
        return None
