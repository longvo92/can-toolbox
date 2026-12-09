"""EventKey: a frame named by source, channel, message key and its own time stamp (Qt-free)."""

from __future__ import annotations

from dataclasses import replace

import numpy as np

from can_toolbox.canlog.events import MAX_PINS, EventKey, event_key, find_event
from can_toolbox.canlog.measurement import Measurement, MergeMode, Source
from can_toolbox.canlog.missing import MissingFile, Replacement, apply_replacements
from can_toolbox.canlog.view import FrameFilter, LogView
from can_toolbox.canlog.workspace import SourceEntry, Workspace
from tests.test_measurement import EPOCH, _log, _message, _run


def _view(log) -> LogView:
    view = LogView(log)
    view.apply(FrameFilter())
    return view


def _round_trip(view: LogView) -> None:
    for row in range(len(view.frames)):
        assert find_event(view, event_key(view, row)) == row, row


def test_a_plain_log_round_trips_and_names_no_source():
    view = _view(_run("a.blf", EPOCH, start_time=EPOCH))
    _round_trip(view)
    assert event_key(view, 4).source == ""
    assert find_event(view, replace(event_key(view, 4), source=str(view.log.path))) == 4
    assert find_event(view, replace(event_key(view, 4), source="other.blf")) is None


def test_a_measurement_with_an_offset_keys_on_the_sources_own_time():
    log = _run("a.blf", EPOCH, start_time=EPOCH)
    view = _view(Measurement((Source(log, offset_ns=2_000_000_000),)).build())
    key = event_key(view, 3)
    assert key.time_ns == int(log.frames.time_ns[3]) and key.source == "a.blf"
    _round_trip(view)
    # Another offset moves the frame on the shared axis, not its key.
    later = _view(Measurement((Source(log, offset_ns=-500_000_000),)).build())
    row = find_event(later, key)
    assert row == 3 and int(later.frames.time_ns[row]) == int(log.frames.time_ns[3]) - 500_000_000


def test_merged_sources_find_the_frame_of_the_right_one():
    first = _run("a.blf", EPOCH, start_time=EPOCH)
    second = _run("b.blf", EPOCH + 0.3, start_time=EPOCH + 0.3)  # laid over the first: frames at equal times
    for mode in MergeMode:
        view = _view(Measurement((Source(first), Source(second)), mode).build())
        _round_trip(view)
        keys = {event_key(view, row).source for row in range(len(view.frames))}
        assert keys == {"a.blf", "b.blf"}
        key_b = next(event_key(view, row) for row in range(len(view.frames)) if view.source_of(row) == 1)
        row = find_event(view, key_b)
        assert view.source_of(row) == 1
        shifted = _view(Measurement((Source(first), Source(second, offset_ns=7_000_000)), mode).build())
        assert shifted.source_of(find_event(shifted, key_b)) == 1


def test_a_source_that_is_not_in_the_view_or_another_channel_finds_nothing():
    log = _run("a.blf", EPOCH, start_time=EPOCH)
    plain = _view(Measurement((Source(log),)).build())
    key = event_key(plain, 2)
    assert key.channel == 1
    assert find_event(plain, replace(key, channel=3)) is None
    other = _view(Measurement((Source(_run("b.blf", EPOCH, start_time=EPOCH)),)).build())
    assert find_event(other, key) is None
    assert find_event(plain, replace(key, time_ns=key.time_ns + 1)) is None


def test_error_frames_key_as_minus_one():
    messages = [_message(EPOCH + 0.1 * n) for n in range(3)]
    error = _message(EPOCH + 0.25)
    error.is_error_frame = True
    log = _log("a.blf", messages + [error], start_time=EPOCH)
    view = _view(log)
    row = int(np.flatnonzero(view.frames.time_ns == view.frames.time_ns.max())[0])
    key = event_key(view, row)
    assert key.key == -1 and find_event(view, key) == row


def test_two_identical_frames_at_one_instant_resolve_to_the_first():
    log = _log("a.blf", [_message(EPOCH), _message(EPOCH + 0.1), _message(EPOCH + 0.1), _message(EPOCH + 0.2)],
               start_time=EPOCH)
    view = _view(log)
    assert find_event(view, event_key(view, 2)) == 1


def test_order_times_are_the_times_of_every_frame_whatever_the_filter_shows():
    log = _log("a.blf", [_message(EPOCH + 0.3, 0x102), _message(EPOCH + 0.1, 0x100), _message(EPOCH + 0.2, 0x101)],
               start_time=EPOCH)
    view = LogView(log)
    assert view.order_times is view.row_times and np.all(np.diff(view.order_times) >= 0)
    view.apply(FrameFilter(direction="tx"))  # every frame is Rx: nothing is shown
    assert len(view.row_times) == 0 and len(view.order_times) == 3
    sorted_log = _run("b.blf", EPOCH, start_time=EPOCH)
    assert LogView(sorted_log).order_times is sorted_log.frames.time_ns  # no copy when already in order


def test_the_pin_limit_is_a_hundred():
    assert MAX_PINS == 100 and EventKey("", 1, 2, 3).key == 2


def test_a_build_of_one_member_that_is_not_the_first_source_still_keys_and_finds_its_frames():
    """A log without a wall-clock start drops out of a date/time merge: the build has no source column."""
    undated = _run("a.blf", EPOCH, start_time=0.0)
    dated = _run("b.blf", EPOCH, start_time=EPOCH)
    built = Measurement((Source(undated), Source(dated))).build()
    assert built.members == (1,) and built.source is None
    view = _view(built)
    assert view.source_of(0) == 1
    assert event_key(view, 0).source == "b.blf"
    _round_trip(view)


def test_a_source_is_found_whatever_way_its_path_is_spelled():
    view = _view(Measurement((Source(_run("sub/a.blf", EPOCH, start_time=EPOCH)),)).build())
    key = event_key(view, 3)
    assert find_event(view, replace(key, source="./sub//a.blf")) == 3
    assert find_event(view, replace(key, source="sub/b.blf")) is None


def test_pins_and_the_reference_still_find_their_frame_after_a_locate_in_another_spelling():
    log = _run("sub/a.blf", EPOCH, start_time=EPOCH)
    view = _view(Measurement((Source(log),)).build())
    stored = replace(event_key(view, 3), source="gone/a.blf")  # as the workspace stored it before the file moved
    workspace = Workspace(sources=(SourceEntry("gone/a.blf"),), pins=(stored,), reference=stored)
    # A file dialog hands the new place back as the user's system spells it, not as the window opens the file.
    result = apply_replacements(workspace, [Replacement(MissingFile("log", "gone/a.blf"), "./sub//a.blf")])

    assert result.sources[0].path == str(log.path) == result.pins[0].source == result.reference.source
    assert find_event(view, result.pins[0]) == 3 and find_event(view, result.reference) == 3
