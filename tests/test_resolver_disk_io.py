"""Issue #81: async compile must yield while local source/cache work is pending."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path

import pytest

from trishul_smi.compiler import MibCompiler
from trishul_smi.config import CompilerConfig
from trishul_smi.reader import localfile
from trishul_smi.reader.localfile import FileReader
from trishul_smi.resolver.cache import MibCache

SOURCE = "X-MIB DEFINITIONS ::= BEGIN\nleaf OBJECT IDENTIFIER ::= { 1 3 6 }\nEND\n"


@pytest.mark.asyncio
@pytest.mark.parametrize("permissive", [False, True])
async def test_public_compile_makes_progress_during_source_and_cache_io(
    tmp_path, monkeypatch, permissive
):
    """A loop callback must run while each blocking operation is *still open*."""
    src = tmp_path / "X-MIB"
    src.write_text(SOURCE, encoding="utf-8")
    compiler = MibCompiler(
        CompilerConfig(
            cache_dir=tmp_path / "cache",
            output_dir=tmp_path / "out",
            permissive=permissive,
        )
    ).add_reader(FileReader(tmp_path))
    loop = asyncio.get_running_loop()
    loop_tid = threading.get_ident()
    seen = []

    def observe(owner, name, kind):
        orig = getattr(owner, name)

        def call(*args, **kwargs):
            on_loop = threading.get_ident() == loop_tid
            progressed = False
            if not on_loop:
                turn = threading.Event()
                loop.call_soon_threadsafe(turn.set)
                progressed = turn.wait(10)  # Deadlock watchdog, not a latency criterion.
            seen.append((kind, on_loop, progressed))
            return orig(*args, **kwargs)

        monkeypatch.setattr(owner, name, call)

    observe(localfile, "_read_bounded", "read")
    observe(MibCache, "get", "get")
    observe(MibCache, "put", "put")
    for index, expected in enumerate(("compiled", "cached", "cached")):
        if index == 2:
            src.unlink()  # Last request: genuine offline cache fallback.
        [result] = await compiler.compile("X-MIB")
        assert result.status == expected
    assert [row[0] for row in seen] == ["read", "get", "put", "read", "get", "get"]
    assert seen == [(op, False, True) for op, _, _ in seen], seen


@pytest.mark.asyncio
@pytest.mark.parametrize("where", ["file", "put", "put-error"])
async def test_cancellation_drains_active_work_and_never_starts_another_module(
    tmp_path, monkeypatch, where
):
    src = tmp_path / "X-MIB"
    src.write_text(SOURCE, encoding="utf-8")
    compiler = MibCompiler(
        CompilerConfig(cache_dir=tmp_path / "cache", output_dir=tmp_path / "out")
    ).add_reader(FileReader(tmp_path))
    loop = asyncio.get_running_loop()
    started, release, finished = asyncio.Event(), threading.Event(), threading.Event()
    target, attr = (localfile, "_read_bounded") if where == "file" else (MibCache, "put")
    original = getattr(target, attr)

    def blocked(*args, **kwargs):
        loop.call_soon_threadsafe(started.set)
        assert release.wait(10)
        try:
            if where == "put-error":
                raise OSError("deliberate write failure")
            return original(*args, **kwargs)
        finally:
            finished.set()

    monkeypatch.setattr(target, attr, blocked)
    task = asyncio.create_task(compiler.compile("X-MIB"))
    try:
        await asyncio.wait_for(started.wait(), 10)
        for _ in range(2):
            task.cancel()
            await asyncio.sleep(0)  # Deliver cancellation, not a timing assertion.
            assert not task.done()
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 10)
    assert finished.is_set()
    assert not list((tmp_path / "out").glob("*.json"))
    assert not list((tmp_path / "cache").rglob("*.tmp"))
    assert bool(list((tmp_path / "cache").rglob("X-MIB.json"))) == (where == "put")


@pytest.mark.asyncio
async def test_cancellation_skips_queued_disk_operation(monkeypatch, tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    from trishul_smi import _disk_io

    loop = asyncio.get_running_loop()
    pool = ThreadPoolExecutor(max_workers=1)
    monkeypatch.setattr(_disk_io, "_pool", pool)
    monkeypatch.setattr(_disk_io, "_admission", _disk_io._Admission())
    occupied, release = asyncio.Event(), threading.Event()

    def occupy():
        loop.call_soon_threadsafe(occupied.set)
        assert release.wait(10)

    other = asyncio.wrap_future(pool.submit(occupy))
    reads = []
    reader = FileReader(tmp_path)
    monkeypatch.setattr(reader, "_read_with_source", lambda name: reads.append(name))
    try:
        await asyncio.wait_for(occupied.wait(), 10)
        queued = asyncio.create_task(reader.fetch("X-MIB"))
        await asyncio.sleep(0)  # Submit behind the occupied worker.
        queued.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(queued, 10)
    finally:
        release.set()
        await other
    # FIFO barrier: if the cancelled operation ran its side effect is now visible.
    await asyncio.wrap_future(pool.submit(lambda: None))
    pool.shutdown(wait=True)
    assert reads == []


@pytest.mark.asyncio
async def test_caller_provided_cache_retains_event_loop_affinity(tmp_path):
    from trishul_smi.parser.smi_parser import SmiParser
    from trishul_smi.resolver.resolver import MibResolver

    owner = threading.get_ident()
    calls = []

    class CustomCache(MibCache):
        def get(self, *args, **kwargs):
            calls.append(("get", threading.get_ident()))
            return super().get(*args, **kwargs)

        def put(self, *args, **kwargs):
            calls.append(("put", threading.get_ident()))
            return super().put(*args, **kwargs)

    (tmp_path / "X-MIB").write_text(SOURCE, encoding="utf-8")
    resolver = MibResolver(FileReader(tmp_path), SmiParser(), CustomCache(tmp_path / "cache"))
    assert (await resolver.resolve(["X-MIB"])).ok
    (tmp_path / "X-MIB").unlink()
    assert (await resolver.resolve(["X-MIB"])).cached == {"X-MIB"}
    assert calls == [("get", owner), ("put", owner), ("get", owner)]


@pytest.mark.asyncio
async def test_real_local_fetch_preserves_physical_io_bound(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from trishul_smi.parser.smi_parser import SmiParser
    from trishul_smi.resolver.resolver import MibResolver

    names = ["C-MIB", "A-MIB", "B-MIB", "D-MIB"]
    for name in names:
        (tmp_path / name).write_text(SOURCE.replace("X-MIB", name), encoding="utf-8")
    loop = asyncio.get_running_loop()
    # Permit excess workers so that the test measures the fetch bound, not the pool bound.
    loop.set_default_executor(ThreadPoolExecutor(max_workers=4))
    two_queued, first_read = asyncio.Event(), asyncio.Event()
    release, lock = threading.Event(), threading.Lock()
    entered = []
    reader = FileReader(tmp_path)
    fetch = reader.fetch_with_source

    async def enter(name):
        entered.append(name)
        if len(entered) == 2:
            two_queued.set()
        return await fetch(name)

    monkeypatch.setattr(reader, "fetch_with_source", enter)
    original = localfile._read_bounded
    active = high = 0

    def block(*args):
        nonlocal active, high
        with lock:
            active += 1
            high = max(high, active)
            loop.call_soon_threadsafe(first_read.set)
        try:
            assert release.wait(10)
            return original(*args)
        finally:
            with lock:
                active -= 1

    monkeypatch.setattr(localfile, "_read_bounded", block)
    resolver = MibResolver(reader, SmiParser(), max_fetch_concurrency=2)
    task = asyncio.create_task(resolver.resolve(names))
    try:
        await asyncio.wait_for(two_queued.wait(), 10)
        await asyncio.wait_for(first_read.wait(), 10)
        assert len(entered) == 2  # Logical fetch concurrency cap.
        assert high == 1  # Only one native local disk operation can run per loop.
    finally:
        release.set()
    result = await task
    assert result.ok
    assert [m.name for m in result.modules] == sorted(names)
    assert high == 1 and active == 0


def test_stale_read_cannot_unlink_new_in_process_entry(tmp_path, monkeypatch):
    """Park a stale read *after* reading; witness another instance attempting its put."""
    from concurrent.futures import ThreadPoolExecutor

    from trishul_smi import _disk_io
    from trishul_smi.models.mib_module import MibModule

    first, second = MibCache(tmp_path), MibCache(tmp_path)
    module = MibModule(name="X-MIB", language="SMIv2")
    first.put("X-MIB", module, "old")
    inspected, attempted = threading.Event(), threading.Event()
    got_bytes = Path.read_bytes
    lock = threading.RLock()

    class Witness:
        def __enter__(self):
            if threading.current_thread().name.startswith("fresh"):
                attempted.set()  # Witness the put reaching the *same* directory lock.
            lock.acquire()

        def __exit__(self, *args):
            lock.release()

    witness = Witness()
    monkeypatch.setitem(_disk_io._namespaces, first._resolved_dir, witness)

    def old_bytes(path):
        data = got_bytes(path)
        if threading.current_thread().name.startswith("stale"):
            inspected.set()
            assert attempted.wait(10)
        return data

    monkeypatch.setattr(Path, "read_bytes", old_bytes)
    with (
        ThreadPoolExecutor(max_workers=1, thread_name_prefix="stale") as a,
        ThreadPoolExecutor(max_workers=1, thread_name_prefix="fresh") as b,
    ):
        stale = a.submit(first.get, "X-MIB", "new")
        assert inspected.wait(10)
        write = b.submit(second.put, "X-MIB", module, "new")
        assert stale.result(10) is None
        write.result(10)
    assert first.get("X-MIB", "new").name == "X-MIB"


def test_compiler_and_cache_reuse_across_independent_loops(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from contextvars import ContextVar

    caller = ContextVar("caller")
    meet = threading.Barrier(2)
    original = localfile._read_bounded
    names = ["A-MIB", "B-MIB"]
    for name in names:
        (tmp_path / name).write_text(SOURCE.replace("X-MIB", name), encoding="utf-8")
    compiler = MibCompiler(
        CompilerConfig(cache_dir=tmp_path / "cache", output_dir=tmp_path / "out")
    ).add_reader(FileReader(tmp_path))

    def observe(fh, limit, path):
        assert caller.get() == path.name  # Context propagated through the I/O handoff.
        meet.wait(10)  # Both independent loops must be able to execute local reads.
        return original(fh, limit, path)

    monkeypatch.setattr(localfile, "_read_bounded", observe)

    def run(name):
        token = caller.set(name)
        try:
            [row] = asyncio.run(compiler.compile(name))
            return row.name, row.status
        finally:
            caller.reset(token)

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(run, names)) == [(n, "compiled") for n in names]
        assert list(pool.map(run, names)) == [(n, "cached") for n in names]
        for name in names:
            (tmp_path / name).unlink()
        assert list(pool.map(run, names)) == [(n, "cached") for n in names]


@pytest.mark.asyncio
async def test_cancel_in_alias_write_finishes_pristine_pair_but_not_the_next_module(
    tmp_path, monkeypatch
):
    (tmp_path / "A-ALIAS").write_text(SOURCE, encoding="utf-8")
    (tmp_path / "Z-MIB").write_text(SOURCE.replace("X-MIB", "Z-MIB"), encoding="utf-8")
    compiler = MibCompiler(
        CompilerConfig(cache_dir=tmp_path / "cache", output_dir=tmp_path / "out")
    ).add_reader(FileReader(tmp_path))
    loop = asyncio.get_running_loop()
    started, finish = asyncio.Event(), threading.Event()
    keys = []
    old = MibCache.put

    def put(cache, key, module, fp):
        keys.append(key)
        if key == "X-MIB":
            loop.call_soon_threadsafe(started.set)
            assert finish.wait(10)
        old(cache, key, module, fp)

    monkeypatch.setattr(MibCache, "put", put)
    task = asyncio.create_task(compiler.compile("Z-MIB", "A-ALIAS"))
    try:
        await asyncio.wait_for(started.wait(), 10)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
    finally:
        finish.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert keys == ["X-MIB", "A-ALIAS"]
    cache = MibCache(tmp_path / "cache")
    for name in keys:
        module = cache.get(name)
        assert module is not None and module.name == "X-MIB"
        assert not module.aliases and not module.warnings
    assert cache.get("Z-MIB") is None
    assert not list((tmp_path / "out").glob("*.json"))


@pytest.mark.asyncio
@pytest.mark.parametrize("entry", ["reader", "resolver"])
@pytest.mark.parametrize("line_ending", ["\n", "\r\n"], ids=["lf", "crlf"])
async def test_sync_bridge_may_occupy_the_only_default_worker(tmp_path, entry, line_ending):
    """The default worker is the *caller*; it cannot also service the read."""
    from concurrent.futures import ThreadPoolExecutor

    from trishul_smi.parser.smi_parser import SmiParser
    from trishul_smi.resolver.resolver import MibResolver

    loop = asyncio.get_running_loop()
    occupied, unblock = threading.Event(), threading.Event()
    queued_behind_caller = []
    handles = []

    class WitnessPool(ThreadPoolExecutor):
        def submit(self, *args, **kwargs):
            behind = occupied.is_set()
            queued = super().submit(*args, **kwargs)
            if behind:
                queued_behind_caller.append(True)
                unblock.set()  # Break the observed circular wait, without waiting for a timeout.
            return queued

    pool = WitnessPool(max_workers=1)
    loop.set_default_executor(pool)
    # FileReader preserves source bytes; text-mode writes translate LF on Windows.
    source = SOURCE.replace("\n", line_ending)
    (tmp_path / "X-MIB").write_bytes(source.encode("utf-8"))
    reader = FileReader(tmp_path)
    resolver = MibResolver(reader, SmiParser(), MibCache(tmp_path / "cache"))

    async def target():
        if entry == "reader":
            assert await reader.fetch("X-MIB") == source
        else:
            got = await resolver.resolve(["X-MIB"])
            assert got.ok and [m.name for m in got.modules] == ["X-MIB"]

    def bridge():
        occupied.set()
        handle = asyncio.run_coroutine_threadsafe(target(), loop)
        handles.append(handle)
        handle.add_done_callback(lambda _: unblock.set())
        assert unblock.wait(10)
        occupied.clear()
        return handle.done()

    completed_with_caller_in_place = await loop.run_in_executor(None, bridge)
    await asyncio.wait_for(asyncio.wrap_future(handles[0]), 10)
    assert completed_with_caller_in_place and not queued_behind_caller


@pytest.mark.parametrize("forked", [False, True])
def test_pool_lifetime_and_interpreter_exit(tmp_path, forked):
    import os
    import subprocess
    import sys

    if forked and not hasattr(os, "fork"):
        pytest.skip("requires POSIX fork")
    (tmp_path / "X-MIB").write_text(SOURCE, encoding="utf-8")
    # Use a disposable process: verify actual clean interpreter exit and, on
    # POSIX, a successful fresh read in a child after parent workers existed.
    script = """
import asyncio, gc, os, sys, threading, weakref
from trishul_smi import FileReader
from trishul_smi import _disk_io

assert _disk_io._pool is None
reader = FileReader(sys.argv[1])
refs = []
async def read():
    refs.append(weakref.ref(asyncio.get_running_loop()))
    assert "X-MIB DEFINITIONS" in await reader.fetch("X-MIB")

asyncio.run(read())
original = _disk_io._pool
assert original is not None
for _ in range(4):
    asyncio.run(read())
assert _disk_io._pool is original
gc.collect()
assert all(ref() is None for ref in refs)
assert 1 <= sum(t.name.startswith("tsmi-disk") for t in threading.enumerate()) <= 2

if sys.argv[2] == "fork":
    pid = os.fork()
    if not pid:
        try:
            assert _disk_io._pool is None
            asyncio.run(read())
            assert _disk_io._pool is not original
        except BaseException:
            os._exit(1)
        os._exit(0)
    assert os.waitpid(pid, 0)[1] == 0
"""
    subprocess.run(
        [sys.executable, "-c", script, str(tmp_path), "fork" if forked else "exit"],
        check=True,
        timeout=30,
    )


def test_repeated_cancellation_does_not_queue_payloads_behind_occupied_workers(monkeypatch):
    """Cancellation must not mint new work items while both native workers are held."""
    import gc
    import weakref
    from concurrent.futures import ThreadPoolExecutor

    from trishul_smi import _disk_io

    held = threading.Barrier(3)
    release = threading.Event()
    refs = []
    loop_refs = []
    pool = ThreadPoolExecutor(max_workers=2)
    monkeypatch.setattr(_disk_io, "_pool", pool)
    admission = _disk_io._Admission()
    monkeypatch.setattr(_disk_io, "_admission", admission)

    def occupy():
        held.wait(10)
        assert release.wait(10)

    def owner():
        asyncio.run(_disk_io.run_disk_io(occupy))

    class Payload:
        pass

    def consume(_):
        pytest.fail("cancelled request executed")

    async def cancel_many():
        loop_refs.append(weakref.ref(asyncio.get_running_loop()))
        for _ in range(64):
            value = Payload()
            refs.append(weakref.ref(value))
            task = asyncio.create_task(_disk_io.run_disk_io(consume, value))
            await asyncio.sleep(0)  # Allow the request to wait for a physical permit.
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            del value, task

    with ThreadPoolExecutor(max_workers=2) as callers:
        owners = [callers.submit(owner) for _ in range(2)]
        try:
            held.wait(10)
            asyncio.run(cancel_many())
            gc.collect()
            assert admission._physical == 2
            assert not admission._waiting
            assert pool._work_queue.qsize() == 0
            assert all(ref() is None for ref in refs)
            assert loop_refs[0]() is None
        finally:
            release.set()
            for owner_task in owners:
                owner_task.result(10)
            pool.shutdown(wait=True)
    assert admission._physical == 0


class _ManualExecutor:
    """Let tests hold physical submissions before or after they are admitted."""

    def __init__(self):
        from collections import deque

        self.pending = deque()
        self.high = 0
        self.fail_once = False

    def submit(self, fn, *args):
        from concurrent.futures import Future

        future = Future()
        self.pending.append((future, fn, args))
        self.high = max(self.high, len(self.pending))
        if self.fail_once:
            self.fail_once = False
            # The executor can have enqueued its work item before thread-start fails.
            raise RuntimeError("executor refused submission")
        return future

    def step(self):
        future, fn, args = self.pending.popleft()
        future.set_running_or_notify_cancel()
        try:
            result = fn(*args)
        except BaseException as exc:
            future.set_exception(exc)
            raise
        else:
            future.set_result(result)


@pytest.mark.asyncio
async def test_cancel_after_admission_keeps_physical_bound_and_releases_inputs(monkeypatch):
    import gc
    import weakref
    from contextvars import ContextVar

    from trishul_smi import _disk_io

    pool, admission = _ManualExecutor(), _disk_io._Admission()
    monkeypatch.setattr(_disk_io, "_disk_pool", lambda: pool)
    monkeypatch.setattr(_disk_io, "_admission", admission)
    context = ContextVar("native-request")

    class Payload:
        pass

    def never(_):
        pytest.fail("cancelled request executed")

    refs = []
    for _ in range(64):
        argument, contextual = Payload(), Payload()
        refs.extend((weakref.ref(argument), weakref.ref(contextual)))
        token = context.set(contextual)
        task = asyncio.create_task(_disk_io.run_disk_io(never, argument))
        context.reset(token)
        await asyncio.sleep(0)
        task.cancel()
        task.cancel()  # Repeated cancellation, before actual wrapper execution.
        with pytest.raises(asyncio.CancelledError):
            await task
        del argument, contextual, task, token
    # The first two jobs were physically admitted. They must remain as *empty*
    # wrappers rather than allow each cancellation to mint replacements.
    # Flush cancellation notifications scheduled on this still-open caller loop.
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    gc.collect()
    assert pool.high == len(pool.pending) == admission._physical == 2
    assert admission._waiting == {}
    assert all(ref() is None for ref in refs)
    final = asyncio.create_task(_disk_io.run_disk_io(lambda: 7))
    await asyncio.sleep(0)
    assert len(admission._waiting) == 1
    pool.step()  # First skipped wrapper frees exactly one slot, admits final.
    assert len(pool.pending) == 2
    pool.step()  # Other skipped wrapper.
    pool.step()  # The final request actually runs.
    assert await asyncio.wait_for(final, 10) == 7
    assert admission._physical == 0 and not admission._waiting and not pool.pending


def test_fifo_admission_skips_cancelled_abandoned_and_dead_loop_requests(monkeypatch):
    import gc
    import weakref
    from concurrent.futures import Future

    from trishul_smi import _disk_io

    pool, admission = _ManualExecutor(), _disk_io._Admission()
    monkeypatch.setattr(_disk_io, "_disk_pool", lambda: pool)
    live, dead_admitted, dead_waiting = [asyncio.new_event_loop() for _ in range(3)]
    order = []

    def request(index, loop):
        completion = Future()
        req = _disk_io._Request(loop, completion, lambda: order.append(index))
        admission.submit(req)
        return req, completion

    try:
        a, fa = request(0, dead_admitted)
        b, fb = request(1, live)
        c, fc = request(2, live)
        dead, fd = request(3, dead_waiting)
        abandoned, fg = request(4, live)
        e, fe = request(5, live)
        f, ff = request(6, live)
        assert len(pool.pending) == admission._physical == 2
        assert len(admission._waiting) == 5
        assert admission.cancel(c, fc)
        assert admission.cancel(c, fc)  # No extra release on repeated cancel.
        dead_admitted.close()
        dead_waiting.close()
        abandoned_ref = weakref.ref(abandoned)
        del abandoned
        gc.collect()
        assert abandoned_ref() is None
        assert len(admission._waiting) == 3
        while pool.pending:
            pool.step()
        assert order == [1, 5, 6]
        assert fa.cancelled() and fc.cancelled() and fd.cancelled()
        assert fb.result() is None and fe.result() is None and ff.result() is None
        assert not fg.done()  # Dropping the request didn't run or retain it.
        assert a.invoke is b.invoke is c.invoke is dead.invoke is e.invoke is f.invoke is None
        assert pool.high == 2 and admission._physical == 0 and not admission._waiting
    finally:
        live.close()
        dead_admitted.close()
        dead_waiting.close()


@pytest.mark.asyncio
async def test_submission_failure_stops_queueing_and_worker_error_releases_permit(monkeypatch):
    from trishul_smi import _disk_io

    pool, admission = _ManualExecutor(), _disk_io._Admission()
    monkeypatch.setattr(_disk_io, "_disk_pool", lambda: pool)
    monkeypatch.setattr(_disk_io, "_admission", admission)
    pool.fail_once = True
    with pytest.raises(RuntimeError, match="refused submission"):
        await _disk_io.run_disk_io(lambda: 3)
    assert admission._physical == 0
    for _ in range(64):
        with pytest.raises(RuntimeError, match="unavailable after a submission failure"):
            await _disk_io.run_disk_io(lambda: pytest.fail("failed submit executed"))
    assert len(pool.pending) == 1  # Even the failed submit's ghost is bounded and empty.
    pool.step()
    assert not pool.pending and not admission._waiting

    admission = _disk_io._Admission()
    monkeypatch.setattr(_disk_io, "_admission", admission)

    def fail():
        raise OSError("deliberate I/O failure")

    failing = asyncio.create_task(_disk_io.run_disk_io(fail))
    await asyncio.sleep(0)
    pool.step()
    with pytest.raises(OSError, match="I/O failure"):
        await failing
    assert admission._physical == 0
    okay = asyncio.create_task(_disk_io.run_disk_io(lambda: 4))
    await asyncio.sleep(0)
    pool.step()
    assert await okay == 4
    assert admission._physical == 0


def test_fork_child_can_collect_old_waiter_without_inherited_broker_lock():
    import os
    import subprocess
    import sys

    if not hasattr(os, "fork"):
        pytest.skip("requires POSIX fork")
    script = """
import asyncio, gc, os, signal, threading
from concurrent.futures import Future
from trishul_smi import _disk_io
loop = asyncio.new_event_loop(); broker = _disk_io._admission
broker._physical = 2
old = _disk_io._Request(loop, Future(), lambda: None)
broker.submit(old)
held, release = threading.Event(), threading.Event()
def hold():
    with broker._lock:
        held.set()
        assert release.wait(20)
t = threading.Thread(target=hold)
t.start()
assert held.wait(10)
try:
    pid = os.fork()
    if not pid:
        signal.alarm(10)
        del old
        gc.collect()
        assert _disk_io._admission is not broker
        assert asyncio.run(_disk_io.run_disk_io(lambda: 42)) == 42
        os._exit(0)
    _, status = os.waitpid(pid, 0)
    assert status == 0
finally:
    release.set()
    t.join(10)
    loop.close()
"""
    subprocess.run([sys.executable, "-c", script], check=True, timeout=30)


def test_skipped_admitted_wrappers_do_not_retain_closed_caller_loop(monkeypatch):
    import gc
    import weakref

    from trishul_smi import _disk_io

    pool, admission = _ManualExecutor(), _disk_io._Admission()
    monkeypatch.setattr(_disk_io, "_disk_pool", lambda: pool)
    monkeypatch.setattr(_disk_io, "_admission", admission)
    loop_refs = []

    async def cancel_from_ephemeral_loop():
        loop_refs.append(weakref.ref(asyncio.get_running_loop()))
        for _ in range(64):
            task = asyncio.create_task(_disk_io.run_disk_io(lambda: pytest.fail("canceled")))
            await asyncio.sleep(0)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    asyncio.run(cancel_from_ephemeral_loop())
    gc.collect()
    assert len(pool.pending) == admission._physical == 2
    assert not admission._waiting
    assert loop_refs[0]() is None
    while pool.pending:
        pool.step()
    assert admission._physical == 0
