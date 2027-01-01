"""Run a bounded native disk transaction without borrowing the caller's executor."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from contextvars import copy_context
from pathlib import Path
from threading import Lock, RLock
from typing import Any, Generic, ParamSpec, TypeVar
from weakref import WeakValueDictionary, ref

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
_MAX_DISK_WORKERS = 2
_pool: ThreadPoolExecutor | None = None


def _disk_pool() -> ThreadPoolExecutor:
    global _pool
    # Called only while admission owns its lock. Avoid a nested index lock.
    if _pool is None:
        _pool = ThreadPoolExecutor(max_workers=_MAX_DISK_WORKERS, thread_name_prefix="tsmi-disk")
    return _pool


class _Request(Generic[_T]):
    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        complete: Future[_T],
        invoke: Callable[[], _T],
    ) -> None:
        self.loop = ref(loop)
        self.complete: Future[_T] | None = complete
        self.invoke: Callable[[], _T] | None = invoke

    def clear(self) -> None:
        self.complete = None
        self.invoke = None

    def live(self) -> bool:
        loop = self.loop()
        return loop is not None and not loop.is_closed()


class _Admission:
    """FIFO admission without putting a canceled request in the executor's queue.

    The awaiting coroutine owns the pending request. A weak queue entry cannot
    retain an abandoned task or loop; cancellation also removes its entry
    eagerly. An admitted wrapper owns a physical slot until that wrapper
    completes, even if its operation is canceled before starting.
    """

    def __init__(self) -> None:
        self._lock = RLock()
        # WeakValueDictionary defers dead-key removal during iteration and
        # needs no callback acquiring our broker lock (including after fork).
        self._waiting: WeakValueDictionary[int, _Request[Any]] = WeakValueDictionary()
        self._physical = 0
        self._submission_failed = False

    def submit(self, request: _Request[Any]) -> None:
        with self._lock:
            self._waiting[id(request)] = request
            self._dispatch()

    def cancel(self, request: _Request[Any], complete: Future[Any]) -> bool:
        with self._lock:
            if not complete.cancel():
                return False  # Already started (or completed): caller must drain.
            self._waiting.pop(id(request), None)
            # A physically admitted but not started wrapper stays in the pool
            # only as a lightweight tombstone. Do not retain its arguments,
            # context or completion callbacks; do not release its slot early.
            request.clear()
            return True

    def _dispatch(self) -> None:
        # Called under _lock. A wrapper cannot finish before it acquires this
        # lock, so adding its completion callback here cannot recurse inline.
        while self._waiting and (self._submission_failed or self._physical < _MAX_DISK_WORKERS):
            key = next(iter(self._waiting), None)
            if key is None:
                break  # An abandoned caller can vanish during weak-value iteration.
            request = self._waiting.pop(key, None)
            if request is None:
                continue
            complete = request.complete
            if complete is None:
                continue
            if not request.live():
                complete.cancel()
                request.clear()
                continue
            if self._submission_failed:
                request.clear()
                complete.set_exception(
                    RuntimeError("Native disk executor unavailable after a submission failure")
                )
                continue
            self._physical += 1
            try:
                physical = _disk_pool().submit(self._run, request)
            except Exception as exc:
                self._physical -= 1
                # Executor.submit may raise *after* enqueuing its work item
                # (e.g. a thread-start failure). Never mint replacements on
                # that now-unreliable queue. Discard any queued payload and
                # fail the pool closed until a fresh process/fork.
                self._submission_failed = True
                request.clear()
                complete.set_exception(exc)
                continue
            physical.add_done_callback(self._finished)

    def _run(self, request: _Request[Any]) -> None:
        with self._lock:
            complete, invoke = request.complete, request.invoke
            request.clear()
            if complete is None or invoke is None:
                return
            if not request.live():
                complete.cancel()
                return
            if not complete.set_running_or_notify_cancel():
                return
        try:
            result = invoke()
        except BaseException as exc:
            complete.set_exception(exc)
        else:
            complete.set_result(result)

    def _finished(self, _: Future[None]) -> None:
        with self._lock:
            self._physical -= 1
            self._dispatch()


_admission = _Admission()


def _reset_after_fork() -> None:
    global _lanes, _namespaces, _index_lock, _pool, _admission
    # Never call shutdown on the inherited pool: its parent threads are gone.
    _pool = None
    _admission = _Admission()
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
    owned: Future[_T] = Future()
    request = _Request(loop, owned, lambda: context.run(operation, *args, **kwargs))
    admission = _admission
    admission.submit(request)
    job = asyncio.wrap_future(owned, loop=loop)
    try:
        return await asyncio.shield(job)
    except asyncio.CancelledError:
        if admission.cancel(request, owned):
            job.cancel()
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
