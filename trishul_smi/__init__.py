"""trishul-smi — A clean, modern SMI/MIB compiler."""

from typing import TYPE_CHECKING, Any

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
from trishul_smi.version import VERSION

if TYPE_CHECKING:
    from trishul_smi.compiler import MibCompiler
    from trishul_smi.config import CompilerConfig
    from trishul_smi.models import CompileResult
    from trishul_smi.reader.httpclient import HttpReader
    from trishul_smi.reader.localfile import FileReader
    from trishul_smi.reader.zipreader import ZipReader
    from trishul_smi.validation import (
        ValidationResult,
        is_mib_file,
        is_mib_source,
        validate_mib,
    )

__version__ = VERSION

__all__ = [
    "__version__",
    "MibCompiler",
    "CompilerConfig",
    "CompileResult",
    "FileReader",
    "HttpReader",
    "ZipReader",
    "ValidationResult",
    "is_mib_file",
    "is_mib_source",
    "validate_mib",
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

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "MibCompiler": ("trishul_smi.compiler", "MibCompiler"),
    "CompilerConfig": ("trishul_smi.config", "CompilerConfig"),
    "CompileResult": ("trishul_smi.models", "CompileResult"),
    "FileReader": ("trishul_smi.reader.localfile", "FileReader"),
    "HttpReader": ("trishul_smi.reader.httpclient", "HttpReader"),
    "ZipReader": ("trishul_smi.reader.zipreader", "ZipReader"),
    "ValidationResult": ("trishul_smi.validation", "ValidationResult"),
    "is_mib_file": ("trishul_smi.validation", "is_mib_file"),
    "is_mib_source": ("trishul_smi.validation", "is_mib_source"),
    "validate_mib": ("trishul_smi.validation", "validate_mib"),
}


def __getattr__(name: str) -> Any:
    """PEP 562 lazy attribute access.

    Heavy subpackages (``MibCompiler``/Lark, ``HttpReader``/httpx, readers that
    pull in ``asyncio``/``ssl``, and config/models) are resolved lazily and
    cached in module globals so ``import trishul_smi`` and lightweight CLI
    invocations (``--help``, ``--version``, ``version``) stay fast and lean
    (issue #23).
    """
    target = _LAZY_EXPORTS.get(name)
    if target is not None:
        module_name, attr_name = target
        from importlib import import_module

        value = getattr(import_module(module_name), attr_name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    """Expose full public surface (including lazy attributes) to dir()."""
    return sorted(set(globals()) | set(__all__))
