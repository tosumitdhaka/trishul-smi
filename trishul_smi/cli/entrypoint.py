"""Zero-framework CLI entry point for trishul-smi / tsmi.

Dispatches trivial version queries (``--version``, ``-V``, ``version``) directly
from ``trishul_smi.version.VERSION`` without importing ``typer``, ``click``,
``rich``, ``asyncio``, ``ssl``, or ``importlib.metadata``. All other invocations
delegate immediately to ``trishul_smi.cli.main:app``.
"""

from __future__ import annotations

import sys

_VERSION_ARGS = frozenset({"--version", "-V", "version"})


def main() -> None:
    """Console script entry point for ``trishul-smi`` and ``tsmi``."""
    argv = sys.argv[1:]
    if len(argv) == 1 and argv[0] in _VERSION_ARGS:
        from trishul_smi.version import VERSION

        sys.stdout.write(f"trishul-smi {VERSION}\n")
        return

    from trishul_smi.cli.main import app

    app()
