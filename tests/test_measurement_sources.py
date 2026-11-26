"""Several sources in one measurement: gaps, overlaps, start order and the source filter (Qt-free)."""

from __future__ import annotations

import dataclasses

import numpy as np

from can_toolbox.canlog.channel_map import ChannelMapSet, ChannelPair
from can_toolbox.canlog.measurement import (
    IssueKind,
    Measurement,
    MergeMode,
    Overlap,
    Source,
    SourceIssue,
    _replace,
    start_order,
)
from can_toolbox.canlog.refs import SignalRef
from can_toolbox.canlog.signals import SignalSource
from can_toolbox.canlog.view import FrameFilter, LogView
from tests.golden_support import write_dbcs
from tests.test_measurement import EPOCH, _log, _message, _run


def _overlaps(sources, mode=MergeMode.DATE_TIME):
    return Measurement(tuple(sources), mode).build().overlaps


def test_two_files_in_a_row_leave_a_gap_on_the_graph(tmp_path):
    from can_toolbox.canlog.database import DbcAssignment, LogDatabase

    powertrain, _ = write_dbcs(tmp_path)
    data = bytes([0x40, 0x1F, 1, 0, 0, 0, 0, 0])
    first = _log("a.blf", [_message(EPOCH + 0.05 * index, 0x100, 0, data) for index in range(20)], EPOCH)
    second = _log("b.blf", [_message(EPOCH + 20 + 0.05 * index, 0x100, 0, data) for index in range(20)], EPOCH + 20)
    built = Measurement((Source(first), Source(second))).build()
    assert built.overlaps == ()
    view = LogView(built, LogDatabase.load([DbcAssignment(powertrain, 1)]))
    series = SignalSource(view).series(SignalRef(1, 0x100, "Engine", "Rpm"))
    # The 20 s between the files is a hold the graph draws dashed: the gap sits at the join.
    assert series.gaps().tolist() == [19]


def test_the_same_channel_over_the_same_time_overlaps():
    a = _run("a.blf", EPOCH, start_time=EPOCH)  # 0.00 ... 0.95 s on CAN 1
    b = _run("b.blf", EPOCH + 0.5, start_time=EPOCH + 0.5)
    # a ends at its last frame (epoch stamps are doubles: the nanoseconds are what the log holds).
    assert _overlaps([Source(a), Source(b)]) == (Overlap(1, 0, 1, 500_000_000, int(a.frames.time_ns[-1])),)


def test_other_channels_at_the_same_time_are_a_multi_canoe_measurement():
    a, b = _run("a.blf", EPOCH, start_time=EPOCH), _run("b.blf", EPOCH, channel=1, start_time=EPOCH)
    assert _overlaps([Source(a), Source(b)]) == ()
    # Once a mapping puts both on one channel they overlap.
    moved = Source(b, channel_map=ChannelMapSet("m", (ChannelPair(2, 1),)))
    assert [(item.channel, item.first, item.second) for item in _overlaps([Source(a), moved])] == [(1, 0, 1)]


def test_touching_ends_and_channel_zero_do_not_overlap():
    a = _run("a.blf", EPOCH, start_time=EPOCH)  # last frame at 0.95 s
    touching = _run("b.blf", EPOCH + 0.95, start_time=EPOCH + 0.95)
    assert _overlaps([Source(a), Source(touching)]) == ()
    nobus = _run("c.blf", EPOCH, start_time=EPOCH)
    nobus = dataclasses.replace(nobus, frames=_replace(nobus.frames, channel=np.zeros_like(nobus.frames.channel)))
    other = dataclasses.replace(a, frames=_replace(a.frames, channel=np.zeros_like(a.frames.channel)))
    assert _overlaps([Source(other), Source(nobus)]) == ()


def test_time_stamp_only_lays_runs_over_each_other_and_an_offset_moves_them_apart():
    a, b = _run("a.blf", EPOCH, start_time=EPOCH), _run("b.blf", EPOCH + 500, start_time=EPOCH + 500)
    # Each run keeps its own time base, so both start at 0 and overlap on CAN 1.
    assert _overlaps([Source(a), Source(b)], MergeMode.TIMESTAMP_ONLY) == (Overlap(1, 0, 1, 0, int(a.frames.time_ns[-1])),)
    assert _overlaps([Source(a), Source(b, offset_ns=5_000_000_000)], MergeMode.TIMESTAMP_ONLY) == ()
    # By date/time they are 500 s apart, but an offset can bring one back onto the other.
    assert _overlaps([Source(a), Source(b)]) == ()
    assert len(_overlaps([Source(a), Source(b, offset_ns=-499_900_000_000)])) == 1


def test_overlaps_are_sorted_and_name_every_pair():
    runs = [_run(f"{name}.blf", EPOCH, start_time=EPOCH) for name in "abc"]
    found = _overlaps([Source(run) for run in runs])
    assert [(item.channel, item.first, item.second) for item in found] == [(1, 0, 1), (1, 0, 2), (1, 1, 2)]


def test_disabled_and_unplaced_sources_do_not_overlap():
    a, b = _run("a.blf", EPOCH, start_time=EPOCH), _run("b.blf", EPOCH, start_time=EPOCH)
    assert _overlaps([Source(a), Source(b, enabled=False)]) == ()
    undated = _run("c.blf", 0.0, start_time=0.0)
    built = Measurement((Source(a), Source(undated), Source(b))).build()
    assert built.issues == (SourceIssue(1, IssueKind.NO_START_TIME),)
    assert [(item.first, item.second) for item in built.overlaps] == [(0, 2)]


def test_sources_start_in_date_order_with_undated_logs_last():
    late = _run("late.blf", EPOCH + 100, start_time=EPOCH + 100)
    early = _run("Early.blf", EPOCH, start_time=EPOCH)
    same_a, same_b = _run("b.blf", EPOCH + 50, start_time=EPOCH + 50), _run("A.blf", EPOCH + 50, start_time=EPOCH + 50)
    undated = _run("0.blf", 0.0, start_time=0.0)
    sources = [Source(item) for item in (late, undated, same_a, early, same_b)]
    assert [sources[index].log.path.name for index in start_order(sources)] == [
        "Early.blf", "A.blf", "b.blf", "late.blf", "0.blf"]
    assert start_order([]) == []


def test_a_view_can_keep_the_frames_of_some_sources():
    a, b = _run("a.blf", EPOCH, count=10, start_time=EPOCH), _run("b.blf", EPOCH, count=7, channel=1, start_time=EPOCH)
    view = LogView(Measurement((Source(a), Source(b))).build())
    assert len(view.apply(FrameFilter())) == 17
    only_b = view.apply(FrameFilter(sources=frozenset({1})))
    assert len(only_b) == 7 and {view.source_of(int(row)) for row in only_b} == {1}
    assert len(view.apply(FrameFilter(sources=frozenset({0, 1})))) == 17
    # A plain log has no source column: the filter keeps everything and every row is source 0.
    plain = LogView(a)
    assert len(plain.apply(FrameFilter(sources=frozenset({1})))) == 10 and plain.source_of(3) == 0
