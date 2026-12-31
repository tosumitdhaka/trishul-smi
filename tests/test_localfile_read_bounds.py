"""Read-size hints must never decide what bytes a FileReader accepts."""

from __future__ import annotations

import os
import stat
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from trishul_smi.errors import MibSizeLimitError
from trishul_smi.reader import localfile
from trishul_smi.reader.localfile import FileReader


@pytest.fixture
def read_log(monkeypatch):
    calls = []

    @contextmanager
    def tracked_open(path, mode):
        with open(path, mode) as handle:

            def read(size):
                data = handle.read(size)
                calls.append((size, len(data)))
                return data

            yield SimpleNamespace(fileno=handle.fileno, read=read)

    monkeypatch.setattr(localfile, "open", tracked_open, raising=False)
    return calls


async def test_static_regular_file_requests_only_its_size_plus_one(tmp_path, read_log):
    path = tmp_path / "SMALL-MIB.mib"
    path.write_bytes(b"abc")
    assert await FileReader(tmp_path).fetch_with_source("SMALL-MIB") == ("abc", path)
    assert read_log == [(4, 3)]


@pytest.mark.parametrize("hint", [0, 1, 32, 999_999])
@pytest.mark.parametrize("length", [7, 8, 9, 100])
async def test_metadata_neither_truncates_nor_bypasses_actual_limit(
    tmp_path, read_log, monkeypatch, hint, length
):
    path = tmp_path / "X-MIB"
    path.write_bytes(b"x" * length)
    monkeypatch.setattr(
        localfile,
        "fstat",
        lambda fd: SimpleNamespace(st_mode=stat.S_IFREG, st_size=hint),
        raising=False,
    )
    reader = FileReader(tmp_path, max_size=8)
    if length > 8:
        with pytest.raises(MibSizeLimitError, match="X-MIB exceeds size limit of 8 bytes"):
            await reader.fetch("X-MIB")
    else:
        assert await reader.fetch_with_source("X-MIB") == ("x" * length, path)
    # Neither the single read nor any sum of actual bytes can exceed the cap+sentinel.
    assert read_log[0][0] == min(9, hint + 1)
    assert all(0 < size <= 9 for size, _ in read_log)
    assert sum(actual for _, actual in read_log) == min(9, length)


@pytest.mark.parametrize("length", [0, 1])
async def test_zero_cap_uses_actual_bytes(tmp_path, length, read_log):
    path = tmp_path / "EMPTY-MIB"
    path.write_bytes(b"x" * length)
    reader = FileReader(tmp_path, max_size=0)
    if length:
        with pytest.raises(MibSizeLimitError):
            await reader.fetch("EMPTY-MIB")
    else:
        assert await reader.fetch_with_source("EMPTY-MIB") == ("", path)
    assert read_log == [(1, length)]


@pytest.mark.parametrize("error", [True, False])
async def test_unavailable_hint_or_non_regular_fd_uses_original_bounded_read(
    tmp_path, monkeypatch, read_log, error
):
    path = tmp_path / "X-MIB"
    path.write_bytes(b"xyz")
    fstat_result = SimpleNamespace(st_mode=stat.S_IFIFO, st_size=0)
    fstat = Mock(side_effect=OSError("no stat") if error else None, return_value=fstat_result)
    monkeypatch.setattr(localfile, "fstat", fstat, raising=False)
    assert await FileReader(tmp_path, max_size=96).fetch_with_source("X-MIB") == ("xyz", path)
    assert read_log == [(97, 3)]
    fstat.assert_called_once()


async def test_tiny_hint_large_input_never_reads_past_sentinel(tmp_path, monkeypatch, read_log):
    limit = 200_000
    path = tmp_path / "LONG-MIB"
    monkeypatch.setattr(
        localfile,
        "fstat",
        lambda fd: SimpleNamespace(st_mode=stat.S_IFREG, st_size=0),
        raising=False,
    )
    for n in (limit, limit + 2):
        read_log.clear()
        path.write_bytes(b"t" * n)
        reader = FileReader(tmp_path, max_size=limit)
        if n > limit:
            with pytest.raises(MibSizeLimitError):
                await reader.fetch("LONG-MIB")
        else:
            assert await reader.fetch_with_source("LONG-MIB") == ("t" * n, path)
        assert sum(actual for _, actual in read_log) == min(n, limit + 1)
        assert read_log[0][0] == 1


@pytest.mark.parametrize("during", ["open", "read", "continued read"])
async def test_io_errors_are_not_treated_as_eof(tmp_path, monkeypatch, during):
    path = tmp_path / "X-MIB"
    path.write_bytes(b"abc")
    err = PermissionError("unreadable")
    reader = FileReader(tmp_path)
    if during == "open":
        monkeypatch.setattr(localfile, "open", Mock(side_effect=err), raising=False)
    else:

        @contextmanager
        def failing(path, mode):
            with open(path, mode) as fh:
                read = Mock(side_effect=[b"a", err] if during == "continued read" else [err])
                yield SimpleNamespace(fileno=fh.fileno, read=read)

        monkeypatch.setattr(localfile, "open", failing, raising=False)
        real_fstat = os.fstat
        monkeypatch.setattr(
            localfile,
            "fstat",
            lambda fd: SimpleNamespace(st_mode=real_fstat(fd).st_mode, st_size=0),
            raising=False,
        )
    with pytest.raises(PermissionError, match="unreadable"):
        await reader.fetch_with_source("X-MIB")


@pytest.mark.parametrize(
    "limit,error",
    [(-1, MibSizeLimitError), (-2, MibSizeLimitError), (1.25, TypeError), (1 << 80, OverflowError)],
)
async def test_nonstandard_direct_reader_limits_preserve_original_errors(tmp_path, limit, error):
    path = tmp_path / "X-MIB"
    path.write_bytes(b"Q")
    with pytest.raises(error):
        await FileReader(tmp_path, max_size=limit).fetch_with_source("X-MIB")


@pytest.mark.parametrize("before,after", [(b"x", b"\xff-grew"), (b"123456789012", b"x")])
async def test_real_file_changes_after_descriptor_stat(
    tmp_path, monkeypatch, caplog, before, after
):
    # In-place truncate/extend after fstat but before the first read.
    path = tmp_path / "RACE-MIB.my"
    path.write_bytes(before)

    def snapshot_then_change(fd):
        metadata = os.fstat(fd)
        path.write_bytes(after)
        return metadata

    monkeypatch.setattr(localfile, "fstat", snapshot_then_change)
    text, source = await FileReader(tmp_path, max_size=8).fetch_with_source("RACE-MIB")
    assert text.encode("latin-1") == after
    assert source == path
    assert ("falling back to latin-1" in caplog.text) == (b"\xff" in after)


async def test_returns_first_directory_and_extension_as_written(tmp_path, monkeypatch):
    first, second = tmp_path / "one", tmp_path / "two"
    first.mkdir()
    second.mkdir()
    (first / "X-MIB.txt").write_bytes(b"first txt")
    (second / "X-MIB").write_bytes(b"second bare")
    (first / "X-MIB.mib").write_bytes(b"first mib")
    monkeypatch.chdir(tmp_path)
    reader = FileReader("one", "two")
    text, chosen = await reader.fetch_with_source("X-MIB")
    assert text == "first mib"
    assert chosen is not None and not chosen.is_absolute()
    assert chosen == reader.local_path("X-MIB")
