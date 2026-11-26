"""Contract of the measurement engine: sources merged into one time-ordered table (Qt-free).

Written before the engine: every test starts as a strict xfail on the stubs and passes once the engine
exists (3a-1 removes ``pytestmark``).
"""

from __future__ import annotations

from pathlib import Path

import can
import numpy as np
import pytest

from can_toolbox.canlog.blf import ReadCancelled
from can_toolbox.canlog.channel_map import ChannelMapSet, ChannelPair
from can_toolbox.canlog.measurement import (
    IssueKind,
    MeasuredLog,
    Measurement,
    MergeMode,
    Source,
    SourceIssue,
    merge_order,
)
from can_toolbox.canlog.reader import LogFile, frames_from_messages
from can_toolbox.canlog.table import FrameTable

EPOCH = 1_700_000_000.0
_COLUMNS = ("time_ns", "arbitration_id", "channel", "dlc", "flags", "offsets", "payload")


def _message(stamp, arbitration_id=0x100, channel=0, data=b"\x01\x02", fd=False):
    return can.Message(timestamp=stamp, arbitration_id=arbitration_id, is_extended_id=False, channel=channel,
                       data=data, is_fd=fd, is_rx=True)


def _log(name, messages, start_time=None, warnings=()):
    table = frames_from_messages(messages, start_time=start_time)
    counts = {int(number): int((table.channel == number).sum()) for number in np.unique(table.channel)}
    return LogFile(Path(name), table, "BLF", tuple(warnings), counts)


def _run(name, start, count=20, step=0.05, channel=0, fd=False, start_time=None):
    """``count`` frames from ``start`` s (as absolute stamps when the log has a date), one per ``step`` s."""
    data = bytes(range(64)) if fd else b"\xaa\x55"
    messages = [_message(start + index * step, 0x100 + index % 3, channel, data, fd) for index in range(count)]
    return _log(name, messages, start_time=start_time)


def _same(actual: FrameTable, expected: FrameTable) -> None:
    assert len(actual) == len(expected)
    for column in _COLUMNS:
        assert np.array_equal(getattr(actual, column), getattr(expected, column)), column


def _oracle(members, base):
    """Concatenate ``(table, shift_ns)`` members and sort stably: what a merge must equal."""
    shifted = [FrameTable(table.time_ns + shift, table.arbitration_id, table.channel, table.dlc, table.flags,
                          table.offsets, table.payload, base) for table, shift in members]
    joined = FrameTable.concat(shifted, start_time=base)
    order = np.argsort(joined.time_ns, kind="stable")
    sources = np.repeat(np.arange(len(members)), [len(table) for table, _ in members])[order]
    return joined.take(order), sources


def test_one_source_is_returned_as_it_is():
    log = _run("a.blf", EPOCH)
    for mode in MergeMode:
        built = Measurement((Source(log),), mode).build()
        assert built.frames is log.frames and built.source is None and built.members == (0,)
        assert built.warnings == log.warnings
        index = built.source_index()
        assert index.dtype == np.uint16 and len(index) == len(log.frames) and not index.any()


def test_disabled_sources_are_left_out():
    a, b = _run("a.blf", EPOCH), _run("b.blf", EPOCH + 20)
    first = Measurement((Source(a), Source(b, enabled=False))).build()
    assert first.frames is a.frames and first.members == (0,)
    second = Measurement((Source(a, enabled=False), Source(b))).build()
    assert second.frames is b.frames and second.members == (1,)
    assert (second.source_index() == 1).all()


def test_nothing_enabled_builds_an_empty_table():
    built = Measurement((Source(_run("a.blf", EPOCH), enabled=False),)).build()
    assert len(built.frames) == 0 and built.members == () and built.issues == ()


def test_date_time_merges_files_that_follow_each_other():
    a, b = _run("a.blf", EPOCH, start_time=EPOCH), _run("b.blf", EPOCH + 20, start_time=EPOCH + 20)
    built = Measurement((Source(a), Source(b))).build()
    assert built.frames.start_time == EPOCH and built.members == (0, 1)
    assert len(built.frames) == len(a.frames) + len(b.frames)
    assert (np.diff(built.frames.time_ns) >= 0).all()
    assert built.frames.time_ns[len(a.frames)] == 20_000_000_000
    assert built.source.tolist() == [0] * len(a.frames) + [1] * len(b.frames)
    expected, sources = _oracle([(a.frames, 0), (b.frames, 20_000_000_000)], EPOCH)
    _same(built.frames, expected)
    assert np.array_equal(built.source, sources)


def test_interleaved_sources_on_other_channels_merge_like_a_stable_sort():
    # Multi CANoe: the same moments on different buses; FD frames carry 64-byte payloads.
    a = _run("a.blf", EPOCH, channel=0, fd=True, start_time=EPOCH)
    b = _run("b.blf", EPOCH, channel=1, start_time=EPOCH)
    built = Measurement((Source(a), Source(b))).build()
    expected, sources = _oracle([(a.frames, 0), (b.frames, 0)], EPOCH)
    _same(built.frames, expected)
    assert np.array_equal(built.source, sources)
    # Equal time stamps: the source with the lower index comes first.
    assert built.source[:2].tolist() == [0, 1]


def test_timestamp_only_overlays_sources_from_their_own_time_base():
    a, b = _run("a.blf", EPOCH, start_time=EPOCH), _run("b.blf", EPOCH + 500, step=0.07, start_time=EPOCH + 500)
    built = Measurement((Source(a), Source(b)), MergeMode.TIMESTAMP_ONLY).build()
    expected, _ = _oracle([(a.frames, 0), (b.frames, 0)], 0.0)
    _same(built.frames, expected)
    assert built.frames.start_time == 0.0


def test_offset_shifts_a_source():
    a, b = _run("a.blf", EPOCH, start_time=EPOCH), _run("b.blf", EPOCH, channel=1, start_time=EPOCH)
    for offset in (250_000_000, -300_000_000):
        built = Measurement((Source(a), Source(b, offset_ns=offset))).build()
        expected, _ = _oracle([(a.frames, 0), (b.frames, offset)], EPOCH)
        _same(built.frames, expected)
    only = Measurement((Source(a, offset_ns=5_000_000),)).build()
    assert only.frames is not a.frames
    assert np.array_equal(only.frames.time_ns, a.frames.time_ns + 5_000_000)
    assert np.shares_memory(only.frames.payload, a.frames.payload)


def test_a_source_without_start_time_is_not_placed_by_date_time():
    dated, undated = _run("a.blf", EPOCH, start_time=EPOCH), _run("c.blf", 0.0, start_time=0.0)
    sources = (Source(dated), Source(undated))
    built = Measurement(sources).build()
    assert built.members == (0,) and built.issues == (SourceIssue(1, IssueKind.NO_START_TIME),)
    both = Measurement(sources, MergeMode.TIMESTAMP_ONLY).build()
    assert both.members == (0, 1) and both.issues == ()
    alone = Measurement((Source(dated, enabled=False), Source(undated))).build()
    assert alone.frames is undated.frames and alone.issues == ()


def test_an_unsorted_source_is_sorted_before_merging():
    backwards = _log("u.blf", [_message(EPOCH + 0.3), _message(EPOCH + 0.1), _message(EPOCH + 0.2)], EPOCH)
    other = _run("b.blf", EPOCH, channel=1, start_time=EPOCH)
    built = Measurement((Source(backwards), Source(other))).build()
    expected, _ = _oracle([(backwards.frames, 0), (other.frames, 0)], EPOCH)
    _same(built.frames, expected)


def test_channel_map_is_applied_to_the_channel_column():
    messages = [_message(EPOCH + i * 0.01, channel=channel) for i, channel in enumerate((0, 1, 299, -1))]
    log = _log("m.blf", messages, EPOCH)
    assert log.frames.channel.tolist() == [1, 2, 300, 0]
    mapped = Source(log, channel_map=ChannelMapSet("one-to-three", (ChannelPair(1, 3),)))
    frames = mapped.frames()
    assert frames.channel.tolist() == [3, 2, 300, 0]
    assert np.shares_memory(frames.arbitration_id, log.frames.arbitration_id)
    assert np.shares_memory(frames.payload, log.frames.payload)
    assert mapped.channel_counts == {0: 1, 2: 1, 3: 1, 300: 1}
    for identity in (ChannelMapSet("x"), ChannelMapSet("same", (ChannelPair(1, 1),))):
        assert Measurement((Source(log, channel_map=identity),)).build().frames is log.frames


@pytest.mark.parametrize("runs", [1, 2, 3, 7, 64])
def test_merge_order_equals_a_stable_argsort(runs):
    rng = np.random.default_rng(runs)
    pieces = [np.sort(rng.integers(0, 40, size=int(rng.integers(0, 30)))) for _ in range(runs)]
    pieces.append(np.arange(100, 110))  # a run that follows the others
    times = np.concatenate(pieces).astype(np.int64)
    bounds = np.concatenate(([0], np.cumsum([len(piece) for piece in pieces]))).astype(np.int64)
    assert np.array_equal(merge_order(times, bounds), np.argsort(times, kind="stable"))


def test_build_is_deterministic():
    a, b = _run("a.blf", EPOCH, start_time=EPOCH), _run("b.blf", EPOCH, channel=1, start_time=EPOCH)
    measurement = Measurement((Source(a), Source(b)))
    first, second = measurement.build(), measurement.build()
    _same(first.frames, second.frames)
    assert np.array_equal(first.source, second.source)


def test_warnings_name_their_file_when_merged():
    a = _log("a.blf", [_message(EPOCH)], EPOCH, warnings=("Skipped non-CAN objects: 3",))
    b = _log("b.blf", [_message(EPOCH + 1, channel=1)], EPOCH, warnings=("Ignored 7 bytes",))
    built = Measurement((Source(a), Source(b))).build()
    assert built.warnings == ("a.blf: Skipped non-CAN objects: 3", "b.blf: Ignored 7 bytes")


def test_views_and_exports_read_the_merged_table(tmp_path):
    from can_toolbox.canlog import open_log
    from can_toolbox.canlog.export import ExportJob, ExportRequest, run_export
    from can_toolbox.canlog.view import LogView

    a, b = _run("a.blf", EPOCH, start_time=EPOCH), _run("b.blf", EPOCH + 3, channel=1, start_time=EPOCH + 3)
    built = Measurement((Source(a), Source(b))).build()
    assert isinstance(built, MeasuredLog)
    view = LogView(built)
    assert sum(stat.count for stat in view.statistics()) == len(a.frames) + len(b.frames)
    assert view.origin_ns == int(built.frames.time_ns.min())
    job = ExportJob(request=ExportRequest(), formats=("blf",), folder=tmp_path, base_name="merged")
    assert run_export(view, job, log_callback=lambda _line: None).frames == len(built.frames)
    again = open_log(tmp_path / "merged.blf").frames
    assert len(again) == len(built.frames) and (np.diff(again.time_ns) >= 0).all()


def test_a_merged_export_still_reports_skipped_objects_of_its_sources(tmp_path):
    from can_toolbox.canlog.export import ExportRequest, export_log
    from can_toolbox.canlog.view import LogView

    a = _log("a.blf", [_message(EPOCH)], EPOCH, warnings=("Skipped non-CAN objects: 1 global marker", "Ignored 7 bytes"))
    b = _log("b.blf", [_message(EPOCH + 1, channel=1)], EPOCH)
    view = LogView(Measurement((Source(a), Source(b))).build())
    result = export_log(view, ExportRequest(), tmp_path / "merged_cut.blf")
    assert result.warnings == ("Not exported: a.blf: Skipped non-CAN objects: 1 global marker",)


def test_cancel_stops_a_build():
    a, b = _run("a.blf", EPOCH, start_time=EPOCH), _run("b.blf", EPOCH, channel=1, start_time=EPOCH)
    with pytest.raises(ReadCancelled):
        Measurement((Source(a), Source(b))).build(cancel=lambda: True)


def test_channel_map_lookup_and_sources_for():
    mapping = ChannelMapSet("swap", (ChannelPair(1, 3), ChannelPair(3, 1), ChannelPair(2, 2)))
    assert [mapping.destination(number) for number in (0, 1, 2, 3, 4, 300)] == [0, 3, 2, 1, 4, 300]
    assert not mapping.is_identity() and ChannelMapSet("same", (ChannelPair(2, 2),)).is_identity()
    lut = mapping.lut()
    assert lut.dtype == np.uint16 and len(lut) == 65536 and not lut.flags.writeable
    assert lut is mapping.lut()  # cached per set
    column = np.array([1, 2, 3, 4, 0], np.uint16)
    assert mapping.apply(column).tolist() == [3, 2, 1, 4, 0] and column.tolist() == [1, 2, 3, 4, 0]
    # Reading CAN 1 and 4 means reading logged channels 3 and 4; logged 1 lands on 3.
    assert mapping.sources_for(frozenset({1, 4})) == frozenset({3, 4})
    assert mapping.sources_for(frozenset({3})) == frozenset({1})
    assert ChannelMapSet("none").sources_for(frozenset({2, 5})) == frozenset({2, 5})


def test_merge_order_rejects_bad_bounds():
    times = np.arange(4, dtype=np.int64)
    for bounds in ([1, 4], [0, 3], [0, 3, 2, 4]):
        with pytest.raises(ValueError):
            merge_order(times, np.asarray(bounds, np.int64))
