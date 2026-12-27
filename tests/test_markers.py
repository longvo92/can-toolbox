"""Marker engine and BLF global markers (Qt-free)."""

from __future__ import annotations

from pathlib import Path

import can
import numpy as np
import pytest

from can_toolbox.canlog import markers as markers_module
from can_toolbox.canlog.export import ExportRequest, export_log
from can_toolbox.canlog.markers import Marker, MarkerError, MarkerOrigin, MarkerSet
from can_toolbox.canlog.measurement import Measurement, MergeMode, Source
from can_toolbox.canlog.reader import LogFile, frames_from_messages, open_log
from can_toolbox.canlog.view import LogView
from tests import blf_factory as bf

EPOCH = 1_700_000_000.0


def _log_marker(marker_id=1, time_ns=0, name="m", source=None):
    return Marker(marker_id, time_ns, name, origin=MarkerOrigin.LOG, locked=True, source=source)


# --- MarkerSet ---------------------------------------------------------------------------------


def test_markers_are_sorted_by_time_then_id():
    marker_set = MarkerSet((Marker(2, 50, "b"), Marker(1, 50, "a"), Marker(3, 10, "c")))
    assert [m.id for m in marker_set.markers] == [3, 1, 2]
    assert len(marker_set) == 3


def test_add_names_markers_and_fills_gaps():
    marker_set = MarkerSet()
    marker_set, first = marker_set.add(10)
    marker_set, second = marker_set.add(20)
    marker_set, third = marker_set.add(30, "Custom")
    assert [first.name, second.name, third.name] == ["Marker 1", "Marker 2", "Custom"]
    marker_set = marker_set.remove([first.id])
    marker_set, again = marker_set.add(40)
    assert again.name == "Marker 1"
    assert again.id == max(m.id for m in marker_set.markers)
    assert len({m.id for m in marker_set.markers}) == 3


def test_the_limit_is_enforced(monkeypatch):
    monkeypatch.setattr(markers_module, "MAX_MARKERS", 3)
    marker_set = MarkerSet()
    for index in range(3):
        marker_set, _ = marker_set.add(index)
    with pytest.raises(MarkerError):
        marker_set.add(99)
    with pytest.raises(MarkerError):
        MarkerSet(tuple(Marker(i, i, "x") for i in range(4)))


def test_log_markers_cannot_be_changed_or_removed():
    marker_set = MarkerSet((_log_marker(1), Marker(2, 5, "mine")))
    with pytest.raises(MarkerError):
        marker_set.edit(1, name="x")
    with pytest.raises(MarkerError):
        marker_set.move(1, 7)
    with pytest.raises(MarkerError):
        marker_set.remove([1])
    with pytest.raises(MarkerError):
        marker_set.remove([2, 1])  # nothing is removed when one id is refused
    assert len(marker_set) == 2
    with pytest.raises(MarkerError):
        marker_set.remove([42])
    with pytest.raises(MarkerError):
        Marker(1, 0, "x", origin=MarkerOrigin.LOG)  # a log marker is always locked


def test_a_locked_user_marker_cannot_move_but_can_be_renamed():
    marker_set, marker = MarkerSet().add(10)
    marker_set = marker_set.edit(marker.id, locked=True)
    with pytest.raises(MarkerError):
        marker_set.move(marker.id, 20)
    marker_set = marker_set.edit(marker.id, name="Renamed", comment="note", color="#112233")
    assert marker_set.get(marker.id).name == "Renamed"
    assert marker_set.get(marker.id).color == "#112233"
    assert marker_set.edit(marker.id, color=None).get(marker.id).color is None
    assert marker_set.edit(marker.id, name="Again").get(marker.id).color == "#112233"


def test_colours_are_validated():
    for bad in ("red", "#12345", "123456"):
        with pytest.raises(MarkerError):
            Marker(1, 0, "x", color=bad)


def test_remove_user_keeps_log_markers_and_show_all_unhides():
    marker_set = MarkerSet((_log_marker(1), Marker(2, 5, "a"), Marker(3, 6, "b")))
    assert [m.id for m in marker_set.remove_user().markers] == [1]
    hidden = marker_set.set_visible([1, 2], False)
    assert [m.id for m in hidden.visible()] == [3]
    assert [m.id for m in hidden.show_all().visible()] == [1, 2, 3]
    with pytest.raises(MarkerError):
        marker_set.set_visible([9], False)


def test_restore_keeps_marker_data_and_wall_clock_time():
    marker_set = MarkerSet((Marker(1, 5_000_000_000, "a", "#112233", "note", "g", visible=False),
                            Marker(2, 6_000_000_000, "b", locked=True)), start_time=EPOCH)
    removed = MarkerSet(marker_set.user(), marker_set.start_time)
    empty = marker_set.remove_user()
    assert empty.restore(removed) == marker_set
    later = empty.rebased(EPOCH + 2).restore(removed)
    assert [m.time_ns for m in later.markers] == [3_000_000_000, 4_000_000_000]
    taken, _ = empty.add(1, "new")  # takes id 1
    assert sorted((m.name, m.id) for m in taken.restore(removed).markers) == [("a", 3), ("b", 2), ("new", 1)]


def test_restore_refuses_to_pass_the_limit(monkeypatch):
    monkeypatch.setattr(markers_module, "MAX_MARKERS", 2)
    removed = MarkerSet((Marker(1, 1, "a"),))
    with pytest.raises(MarkerError):
        MarkerSet((Marker(2, 2, "b"), Marker(3, 3, "c"))).restore(removed)


def test_neighbour_skips_hidden_markers_and_stops_at_the_ends():
    marker_set = MarkerSet((Marker(1, 10, "a"), Marker(2, 20, "b", visible=False), Marker(3, 30, "c")))
    assert marker_set.neighbour(10, forward=True).id == 3
    assert marker_set.neighbour(30, forward=False).id == 1
    assert marker_set.neighbour(30, forward=True) is None
    assert marker_set.neighbour(10, forward=False) is None
    assert marker_set.neighbour(5, forward=True).id == 1


def test_in_range_includes_both_ends():
    marker_set = MarkerSet((Marker(1, 10, "a"), Marker(2, 20, "b"), Marker(3, 30, "c", visible=False)))
    assert [m.id for m in marker_set.in_range(10, 20)] == [1, 2]
    assert marker_set.in_range(21, 40) == ()


def test_log_markers_come_back_with_their_visibility(monkeypatch):
    marker_set = MarkerSet((Marker(1, 1, "mine"),))
    marker_set, left_out = marker_set.with_log_markers([_log_marker(0, 100, "a", 0), _log_marker(1, 200, "b", 0)])
    assert left_out == 0
    assert len(marker_set.log()) == 2
    hidden_id = next(m.id for m in marker_set.log() if m.name == "a")
    marker_set = marker_set.set_visible([hidden_id], False)
    again, _ = marker_set.with_log_markers([_log_marker(0, 100, "a", 0), _log_marker(1, 300, "c", 0)])
    assert {m.name: m.visible for m in again.log()} == {"a": False, "c": True}
    assert len({m.id for m in again.markers}) == 3
    monkeypatch.setattr(markers_module, "MAX_MARKERS", 2)
    limited, left_out = again.with_log_markers([_log_marker(i, i, f"x{i}") for i in range(5)])
    assert len(limited) == 2 and left_out == 4


def test_rebase_keeps_the_wall_clock_time_of_user_markers():
    marker_set = MarkerSet((Marker(1, 5_000_000_000, "a"), _log_marker(2, 7)), start_time=EPOCH)
    later = marker_set.rebased(EPOCH + 2)
    assert later.start_time == EPOCH + 2
    assert later.get(1).time_ns == 3_000_000_000
    assert later.get(2).time_ns == 7  # log markers are read again, not moved here
    assert marker_set.rebased(0.0).get(1).time_ns == 5_000_000_000
    assert MarkerSet((Marker(1, 9, "a"),)).rebased(EPOCH).get(1).time_ns == 9


def test_equal_sets_compare_equal():
    assert MarkerSet((Marker(1, 1, "a"),)) == MarkerSet((Marker(1, 1, "a"),))
    assert MarkerSet((Marker(1, 1, "a"),)) != MarkerSet((Marker(1, 2, "a"),))


# --- BLF global markers ------------------------------------------------------------------------


def _frame(stamp=1000):
    return bf.obj(1, bf.can_message(1, 0x10, b"\x01"), stamp)


@pytest.mark.parametrize("compress", [True, False])
def test_markers_in_containers_are_read(tmp_path, compress):
    body = bf.global_marker("Start", "Test", "first run", background=0x00FF3300)
    path = bf.write_blf(
        tmp_path / "m.blf",
        [_frame(), bf.obj(96, body, 5000, version=2), bf.obj(96, bf.global_marker("B"), 7000, ten_us=True)],
        compress=compress,
    )
    log = open_log(path)
    first, second = log.markers
    assert (first.name, first.group, first.comment, first.color) == ("Start", "Test", "first run", "#0033FF")
    assert first.time_ns == 5000 and first.origin is MarkerOrigin.LOG and first.locked
    assert second.time_ns == 70_000_000 and second.name == "B"
    assert not any("marker" in warning for warning in log.warnings)
    assert len(log.frames) == 1


def test_a_marker_split_over_containers_is_read(tmp_path):
    objects = [_frame(i) for i in range(4)] + [bf.obj(96, bf.global_marker("Split", description="d" * 80), 9)]
    path = bf.write_blf(tmp_path / "split.blf", objects, container_size=97)
    log = open_log(path)
    assert [m.name for m in log.markers] == ["Split"]
    assert log.markers[0].comment == "d" * 80


def test_top_level_markers_are_read(tmp_path):
    path = bf.write_blf(tmp_path / "top.blf", [_frame()], top_level=[bf.obj(96, bf.global_marker("Top"), 3)])
    assert [m.name for m in open_log(path).markers] == ["Top"]


def test_names_fall_back_and_encodings_are_decoded(tmp_path):
    body = bf.global_marker(group="OnlyGroup")
    latin = bf.global_marker("caf?").replace(b"caf?", b"caf\xe9")
    path = bf.write_blf(
        tmp_path / "n.blf",
        [_frame(), bf.obj(96, body, 1), bf.obj(96, bf.global_marker(), 2), bf.obj(96, latin, 3),
         bf.obj(96, bf.global_marker("é"), 4)],
    )
    names = [m.name for m in open_log(path).markers]
    assert names == ["OnlyGroup", "Marker", "caf\xe9", "é"]


def test_an_unreadable_marker_is_counted_not_dropped(tmp_path):
    corrupt = bf.global_marker("x", lengths=(0, 5000, 0))
    path = bf.write_blf(tmp_path / "bad.blf", [_frame(), bf.obj(96, corrupt, 1)])
    log = open_log(path)
    assert log.markers == ()
    assert "Skipped non-CAN objects: 1 global marker" in log.warnings


def test_markers_past_the_limit_are_counted(tmp_path, monkeypatch):
    monkeypatch.setattr(markers_module, "MAX_MARKERS", 2)
    path = bf.write_blf(tmp_path / "many.blf", [_frame()] + [bf.obj(96, bf.global_marker(f"m{i}"), i) for i in range(3)])
    log = open_log(path)
    assert len(log.markers) == 2
    assert "Skipped non-CAN objects: 1 global marker" in log.warnings


def test_python_can_writes_a_marker_this_reader_finds(tmp_path):
    path = tmp_path / "pc.blf"
    with can.BLFWriter(path) as writer:
        for index in range(3):
            writer.on_message_received(
                can.Message(timestamp=EPOCH + index, arbitration_id=0x10, data=b"\x01", channel=0)
            )
        writer.log_event("Gear change", timestamp=EPOCH + 1.5)
    log = open_log(path)
    assert len(log.markers) == 1
    marker = log.markers[0]
    assert (marker.group, marker.name, marker.comment) == ("Gear change", "python-can", "Added by python-can")
    assert abs(marker.time_ns - 1_500_000_000) <= 1_000_000
    assert not any("global marker" in warning for warning in log.warnings)


# --- measurement and export ----------------------------------------------------------------------


def _marked(name, start, marker_ns, offset_s=0.0):
    table = frames_from_messages(
        [can.Message(timestamp=start, arbitration_id=0x100, is_extended_id=False, channel=0, data=b"\x01")],
        start_time=start,
    )
    marker = Marker(1, marker_ns, name, origin=MarkerOrigin.LOG, locked=True)
    return LogFile(Path(f"{name}.blf"), table, "BLF", (), {1: 1}, (marker,))


def test_log_markers_follow_the_shift_of_their_source():
    a, b = _marked("a", EPOCH, 100), _marked("b", EPOCH + 20, 100)
    built = Measurement((Source(a), Source(b))).build()
    assert [(m.name, m.time_ns, m.source) for m in built.markers] == [("a", 100, 0), ("b", 20_000_000_100, 1)]
    assert built.shifts == (0, 20_000_000_000)
    assert built.shift_of(1) == 20_000_000_000
    with pytest.raises(ValueError):
        built.shift_of(7)
    shifted = Measurement((Source(a, offset_ns=-1_000), Source(b))).build()
    assert shifted.markers[0].time_ns == -900


def test_timestamp_only_shifts_are_the_offsets():
    a, b = _marked("a", EPOCH, 100), _marked("b", EPOCH + 20, 100)
    built = Measurement((Source(a, offset_ns=5), Source(b, offset_ns=7)), MergeMode.TIMESTAMP_ONLY).build()
    assert built.shifts == (5, 7)
    assert [m.time_ns for m in built.markers] == [105, 107]


def test_one_source_reports_its_markers_without_copying_frames():
    log = _marked("a", EPOCH, 42)
    built = Measurement((Source(log),)).build()
    assert built.frames is log.frames
    assert built.markers[0].time_ns == 42 and built.markers[0].source == 0 and built.shifts == (0,)
    assert Measurement().build().markers == ()


def test_export_says_global_markers_are_not_written(tmp_path):
    path = bf.write_blf(tmp_path / "m.blf", [_frame(), bf.obj(96, bf.global_marker("x"), 1)])
    result = export_log(LogView(open_log(path)), ExportRequest(), tmp_path / "cut.blf")
    assert result.warnings == ("Not exported: 1 global marker",)


def test_frames_are_unchanged_by_markers(tmp_path):
    plain = bf.write_blf(tmp_path / "p.blf", [_frame(10), _frame(20)])
    marked = bf.write_blf(tmp_path / "q.blf", [_frame(10), bf.obj(96, bf.global_marker("x"), 15), _frame(20)])
    one, two = open_log(plain).frames, open_log(marked).frames
    assert np.array_equal(one.time_ns, two.time_ns) and np.array_equal(one.payload, two.payload)


def test_a_visit_to_a_view_without_a_wall_clock_keeps_the_markers_anchored():
    marker_set = MarkerSet((Marker(1, 5_000_000_000, "a"),), start_time=EPOCH + 2)
    clockless = marker_set.rebased(0.0)
    assert clockless.start_time == EPOCH + 2 and clockless.get(1).time_ns == 5_000_000_000
    earlier = clockless.rebased(EPOCH)  # the dated view of a log that started 2 s before
    assert earlier.start_time == EPOCH and earlier.get(1).time_ns == 7_000_000_000
