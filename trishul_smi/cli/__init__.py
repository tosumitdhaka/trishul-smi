"""CLI package for trishul-smi.

Exports ``app`` lazily via PEP 562 ``__getattr__`` so importing
``trishul_smi.cli.entrypoint`` does not eagerly pull in ``typer`` or ``click``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from trishul_smi.cli.main import app

__all__ = ["app"]


def __getattr__(name: str) -> Any:
    if name == "app":
        from trishul_smi.cli.main import app as _app

        globals()["app"] = _app
        return _app
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    """Expose full public surface (including lazy attributes) to dir()."""
    return sorted(set(globals()) | set(__all__))
