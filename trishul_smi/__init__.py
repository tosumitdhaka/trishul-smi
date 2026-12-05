"""trishul-smi — A clean, modern SMI/MIB compiler."""

from typing import TYPE_CHECKING, Any

from trishul_smi.config import CompilerConfig
from trishul_smi.errors import (
    CircularDependencyError,
    CodeGenError,
    MibCacheError,
    MibNotFoundError,
    MibSizeLimitError,
    NetworkError,
    ParseError,
    TrishulError,
    WriterError,
)
from trishul_smi.models import CompileResult
from trishul_smi.reader.localfile import FileReader
from trishul_smi.reader.zipreader import ZipReader
from trishul_smi.version import VERSION

if TYPE_CHECKING:
    from trishul_smi.compiler import MibCompiler
    from trishul_smi.reader.httpclient import HttpReader

__version__ = VERSION

__all__ = [
    "__version__",
    "MibCompiler",
    "CompilerConfig",
    "CompileResult",
    "FileReader",
    "HttpReader",
    "ZipReader",
    "TrishulError",
    "MibNotFoundError",
    "MibSizeLimitError",
    "ParseError",
    "CircularDependencyError",
    "NetworkError",
    "CodeGenError",
    "WriterError",
    "MibCacheError",
]


def __getattr__(name: str) -> Any:
    """PEP 562 lazy attribute access.

    ``HttpReader`` (pulls in httpx) and ``MibCompiler`` (pulls in Lark and the
    formatter stack) are resolved lazily and cached in module globals so
    ``import trishul_smi`` and lightweight CLI invocations (``--help``,
    ``version``) stay fast and free of heavy dependencies (issue #23).
    """
    if name == "HttpReader":
        from trishul_smi.reader.httpclient import HttpReader

        globals()["HttpReader"] = HttpReader
        return HttpReader
    if name == "MibCompiler":
        from trishul_smi.compiler import MibCompiler

        globals()["MibCompiler"] = MibCompiler
        return MibCompiler
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    """Expose full public surface (including lazy attributes) to dir()."""
    return sorted(set(globals()) | set(__all__))
