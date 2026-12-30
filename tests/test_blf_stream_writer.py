"""The streaming BLF writer: any split of the frames into batches gives the bytes ``write_blf`` gives."""

from __future__ import annotations

import random

import can
import numpy as np
import pytest

from can_toolbox.canlog.blf import ReadCancelled, read_blf
from can_toolbox.canlog.blf_writer import BlfWriter, write_blf
from can_toolbox.canlog.table import FrameTable
from tests.test_canlog import _mixed_messages


@pytest.fixture(scope="module")
def table(tmp_path_factory) -> FrameTable:
    path = tmp_path_factory.mktemp("stream") / "source.blf"
    with can.BLFWriter(path) as writer:
        for message in _mixed_messages(6000, seed=33):
            writer.on_message_received(message)
    return read_blf(path)[0]


def _batches(table: FrameTable, sizes: list[int]) -> list[FrameTable]:
    parts, start = [], 0
    for size in sizes:
        parts.append(table.take(np.arange(start, min(start + size, len(table)))))
        start += size
    if start < len(table):
        parts.append(table.take(np.arange(start, len(table))))
    return parts


def _stream(path, table: FrameTable, sizes: list[int]) -> int:
    with BlfWriter(path, table.start_time) as writer:
        for part in _batches(table, sizes):
            writer.write(part)
    return writer.count


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_any_batch_split_is_byte_identical_to_write_blf(table, tmp_path, seed):
    whole = tmp_path / "whole.blf"
    write_blf(whole, table)
    rng = random.Random(seed)
    sizes = [rng.choice([1, 2, 7, 64, 500, 2000]) for _ in range(40)]
    streamed = tmp_path / "streamed.blf"
    assert _stream(streamed, table, sizes) == len(table)
    assert streamed.read_bytes() == whole.read_bytes()


def test_finished_writer_cannot_touch_a_later_recording(tmp_path):
    target = tmp_path / "recording.blf"
    writer = BlfWriter(target)
    writer.abort()
    recovery = tmp_path / "recording.blf.tmp"
    recovery.write_bytes(b"next session")
    writer.detach()
    writer.abort()
    assert recovery.read_bytes() == b"next session"


def test_export_preserves_unfinished_capture(table, tmp_path):
    recovery = tmp_path / "capture.blf.tmp"
    recovery.write_bytes(b"recording")
    target = tmp_path / "capture.blf"
    with pytest.raises(FileExistsError):
        write_blf(target, table)
    assert recovery.read_bytes() == b"recording"
    assert not target.exists()


def test_one_frame_per_batch_and_an_empty_batch_change_nothing(table, tmp_path):
    small = table.take(np.arange(300))
    small = FrameTable(**{**small.__dict__, "start_time": table.start_time})
    whole = tmp_path / "whole.blf"
    write_blf(whole, small)
    streamed = tmp_path / "one.blf"
    with BlfWriter(streamed, small.start_time) as writer:
        writer.write(small.take(np.arange(0)))
        for row in range(len(small)):
            writer.write(small.take(np.array([row])))
    assert streamed.read_bytes() == whole.read_bytes()


def test_reading_the_stream_back_gives_the_frames(table, tmp_path):
    path = tmp_path / "back.blf"
    _stream(path, table, [1000, 1500, 777])
    copy, _ = read_blf(path)
    for column in ("time_ns", "arbitration_id", "channel", "dlc", "flags", "offsets", "payload"):
        assert np.array_equal(getattr(copy, column), getattr(table, column)), column


def test_only_the_temporary_file_exists_until_close_and_abort_removes_it(table, tmp_path):
    path = tmp_path / "live.blf"
    writer = BlfWriter(path, table.start_time)
    writer.write(table.take(np.arange(100)))
    assert not path.exists() and (tmp_path / "live.blf.tmp").exists()
    writer.abort()
    writer.abort()
    assert not path.exists() and not (tmp_path / "live.blf.tmp").exists()
    with pytest.raises(ValueError):
        writer.write(table.take(np.arange(1)))


def test_an_error_inside_the_with_block_leaves_no_file(table, tmp_path):
    path = tmp_path / "failed.blf"
    with pytest.raises(RuntimeError):
        with BlfWriter(path, table.start_time) as writer:
            writer.write(table.take(np.arange(10)))
            raise RuntimeError("stop")
    assert list(tmp_path.iterdir()) == []


def test_cancel_aborts_the_writer_and_removes_the_temporary_file(table, tmp_path):
    path = tmp_path / "cancel.blf"
    writer = BlfWriter(path, table.start_time)
    with pytest.raises(ReadCancelled):
        writer.write(table, cancel=lambda: True)
    assert list(tmp_path.iterdir()) == []


def test_close_twice_returns_the_count_and_an_empty_file_reads_back(tmp_path):
    path = tmp_path / "empty.blf"
    writer = BlfWriter(path, 0.0)
    assert writer.close() == 0 and writer.close() == 0
    assert len(read_blf(path)[0]) == 0


def test_close_after_an_abort_or_a_cancel_raises_instead_of_reporting_success(table, tmp_path):
    aborted = BlfWriter(tmp_path / "a.blf", table.start_time)
    aborted.write(table.take(np.arange(5)))
    aborted.abort()
    with pytest.raises(ValueError):
        aborted.close()
    cancelled = BlfWriter(tmp_path / "c.blf", table.start_time)
    with pytest.raises(ReadCancelled):
        cancelled.write(table, cancel=lambda: True)
    with pytest.raises(ValueError):
        cancelled.close()
    assert list(tmp_path.iterdir()) == []


def _reopened(tmp_path):
    kept = tmp_path / "live.blf.tmp"
    opened = kept.rename(tmp_path / "kept.blf")
    return read_blf(opened)[0]


def test_a_failed_rename_can_keep_the_whole_recording(table, tmp_path, monkeypatch):
    writer = BlfWriter(tmp_path / "live.blf", table.start_time)
    writer.write(table)
    monkeypatch.setattr(type(writer._temporary), "replace", lambda self, target: (_ for _ in ()).throw(OSError("locked")))
    with pytest.raises(OSError):
        writer.close(keep_file_on_error=True)
    monkeypatch.undo()
    copy = _reopened(tmp_path)
    assert np.array_equal(copy.time_ns, table.time_ns) and np.array_equal(copy.payload, table.payload)


def test_a_full_disk_keeps_the_containers_written_before_it(table, tmp_path):
    """The failing container is half written: it is cut off and the file still opens."""
    rows = np.resize(np.arange(len(table)), 12_000)
    big = table.take(rows)
    writer = BlfWriter(tmp_path / "live.blf", table.start_time)
    writer.write(big)
    whole = writer._kept[2]
    assert 0 < whole < len(big)
    stream = writer._stream

    class FullDisk:
        def write(self, data):
            stream.write(data[:10])
            raise OSError("disk full")

        def __getattr__(self, name):
            return getattr(stream, name)

    writer._stream = FullDisk()
    with pytest.raises(OSError, match="disk full"):
        writer.close(keep_file_on_error=True)
    copy = _reopened(tmp_path)
    assert whole - 1 <= len(copy) <= whole
    assert np.array_equal(copy.arbitration_id, big.arbitration_id[:len(copy)])


def test_a_failed_rename_leaves_the_writer_unfinished_and_a_second_close_raises(table, tmp_path, monkeypatch):
    path = tmp_path / "r.blf"
    writer = BlfWriter(path, table.start_time)
    writer.write(table.take(np.arange(5)))
    monkeypatch.setattr(type(writer._temporary), "replace", lambda self, target: (_ for _ in ()).throw(OSError("locked")))
    with pytest.raises(OSError):
        writer.close()
    monkeypatch.undo()
    with pytest.raises(ValueError):
        writer.close()
    assert not path.exists()
