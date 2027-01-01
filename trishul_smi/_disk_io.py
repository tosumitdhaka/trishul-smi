"""Run a bounded native disk transaction without borrowing the caller's executor."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from pathlib import Path
from threading import Lock, RLock
from typing import ParamSpec, TypeVar
from weakref import WeakValueDictionary

_P = ParamSpec("_P")
_T = TypeVar("_T")


# Weak values retain only active/awaited operations. Neither an inactive event
# loop nor a cache root (even an untrusted, ever-changing directory) is retained.
_lanes: WeakValueDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = WeakValueDictionary()
_namespaces: WeakValueDictionary[Path, RLock] = WeakValueDictionary()
_index_lock = Lock()
# Shared by loops, never by caller callbacks or the parser. A sync caller can
# occupy its entire default executor while waiting for an async FileReader.
# Fixed lifetime/bound: zero workers at import, at most two lazily started
# threads per process, joined by ThreadPoolExecutor on interpreter shutdown.
_pool: ThreadPoolExecutor | None = None


def _disk_pool() -> ThreadPoolExecutor:
    global _pool
    with _index_lock:
        if _pool is None:
            _pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="tsmi-disk")
        return _pool


def _reset_after_fork() -> None:
    global _lanes, _namespaces, _index_lock, _pool
    # Never call shutdown on the inherited pool: its parent threads are gone.
    _pool = None
    _lanes = WeakValueDictionary()
    _namespaces = WeakValueDictionary()
    _index_lock = Lock()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_after_fork)


def namespace_guard(directory: Path) -> RLock:
    """Cache.get may unlink: serialize the full read/check/mutate with same-root writers."""
    with _index_lock:
        guard = _namespaces.get(directory)
        if guard is None:
            guard = RLock()
            _namespaces[directory] = guard
        return guard


def _lane(loop: asyncio.AbstractEventLoop) -> asyncio.Lock:
    with _index_lock:
        gate = _lanes.get(loop)
        if gate is None:
            gate = asyncio.Lock()
            _lanes[loop] = gate
        return gate


async def run_disk_io(operation: Callable[_P, _T], /, *args: _P.args, **kwargs: _P.kwargs) -> _T:
    """Cancel queued I/O; drain a started operation before surrendering its inputs.

    A cancelled await alone cannot stop a running thread. Draining matters for
    both the fetch concurrency permit and the native cache: no outstanding
    transaction may write after cancellation has returned to the caller.
    """
    # Before offload local disk operations were serial on a given loop. Keep
    # that bound (including simultaneous compiles) without blocking the loop
    # or occupying executor threads while waiting for the lane.
    loop = asyncio.get_running_loop()
    async with _lane(loop):
        return await _owned_io(loop, operation, *args, **kwargs)


async def _owned_io(
    loop: asyncio.AbstractEventLoop,
    operation: Callable[_P, _T],
    /,
    *args: _P.args,
    **kwargs: _P.kwargs,
) -> _T:
    context = copy_context()
    owned = _disk_pool().submit(lambda: context.run(operation, *args, **kwargs))
    job = asyncio.wrap_future(owned, loop=loop)
    try:
        return await asyncio.shield(job)
    except asyncio.CancelledError:
        if owned.cancel():
            job.cancel()  # Genuine concurrent future: cancelled only before the operation began.
        else:
            while not job.done():
                try:
                    await asyncio.shield(job)
                except asyncio.CancelledError:
                    continue  # Repeated cancellation must not orphan an active write.
                except Exception:
                    break  # The caller's cancellation wins over a late worker exception.
            if not job.cancelled():
                job.exception()
        raise
