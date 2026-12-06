"""Exception hierarchy for trishul-smi.

Design rules:
- Flat hierarchy: all exceptions inherit directly from TrishulError.
- No imports from other trishul_smi modules at module level.
- Forward references use TYPE_CHECKING guard to avoid circular imports.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


class TrishulError(Exception):
    """Base exception for all trishul-smi errors."""


class MibNotFoundError(TrishulError):
    """No reader in the chain could locate the requested MIB."""


class MibSizeLimitError(TrishulError):
    """MIB source exceeds CompilerConfig.max_mib_size."""


class ParseError(TrishulError):
    """Grammar or syntax error encountered while parsing ASN.1 source."""

    def __init__(
        self,
        message: str,
        *,
        line: int | None = None,
        column: int | None = None,
        token: str | None = None,
        expected: tuple[str, ...] = (),
        hint: str | None = None,
        excerpt: str | None = None,
    ) -> None:
        super().__init__(message)
        self.line = line
        self.column = column
        self.token = token
        self.expected = expected
        self.hint = hint
        self.excerpt = excerpt


class CircularDependencyError(TrishulError):
    """A circular import chain was detected during dependency resolution."""


class NetworkError(TrishulError):
    """HTTP/network failure that is not a simple 404 (MibNotFoundError).

    Raised by HttpReader when retries are exhausted and the underlying cause
    is a transport error, DNS failure, timeout, or a 5xx response.
    Wraps the original exception as ``__cause__`` so callers can inspect it.

    Example::

        raise NetworkError(f"GET {url} failed after {retries} retries") from exc
    """


class CodeGenError(TrishulError):
    """Code generation failed for a MibModule."""


class WriterError(TrishulError):
    """Output artifact could not be written to the target destination."""

    def __init__(
        self,
        message: str,
        *,
        module: str | None = None,
        path: Path | None = None,
    ) -> None:
        super().__init__(message)
        self.module = module
        self.path = path


class MibCacheError(TrishulError):
    """Cache read or write operation failed."""
