# ruff: noqa: F811  (fixtures imported from test_logview_window)
"""Sorting the trace by clicking a column header, driven through the real window (offscreen Qt)."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6.QtCore")
from PySide6.QtCore import Qt  # noqa: E402

from can_toolbox.canlog.trace_sort import CHANNEL, ID, TIME, TraceSort  # noqa: E402
from can_toolbox.ui.logview.tasks import Task  # noqa: E402
from tests.test_logview_window import (  # noqa: E402,F401
    _load,
    app,
    legacy,
    log_files,
    settings,
    wait_until,
    window,
)

pytestmark = pytest.mark.gui


def _chronological(window):
    window.filters.mode_input.setCurrentIndex(window.filters.mode_input.findData("chronological"))
    wait_until(lambda: window.filters.mode() == "chronological" and window.model.rows is not None)
    _settled(window)


def _settled(window):
    wait_until(lambda: window.sort_control.worker is None)


def _click(window, column):
    window.sort_control.header_clicked(column)
    _settled(window)


def _texts(window):
    """Every cell of the trace (no row is expanded here), row by row."""
    model = window.model
    return [[model.index(row, column).data() for column in range(model.columnCount())]
            for row in range(model.rowCount())]


def _frames(window):
    """(channel, time_ns) of the frame of every row."""
    frames = window.view.frames
    rows = [window.model.frame_row(position) for position in range(window.model.top_count())]
    return [(int(frames.channel[row]), int(frames.time_ns[row])) for row in rows]


def test_chronological_sort_by_channel_is_stable_and_time_returns_to_natural(window, log_files):
    _load(window, log_files[0])
    _chronological(window)
    natural = _texts(window)
    assert len(natural) == 81

    _click(window, CHANNEL)
    up = _frames(window)
    assert up == sorted(up) and {channel for channel, _ in up} == {1, 2}

    _click(window, CHANNEL)
    down = _frames(window)
    # The channel falls, and inside a channel the frames are still in time order: equal keys are not reversed.
    assert [channel for channel, _ in down] == sorted((channel for channel, _ in down), reverse=True)
    assert down == sorted(down, key=lambda pair: (-pair[0], pair[1]))

    _click(window, TIME)
    assert _texts(window) == natural
    _click(window, TIME)
    times = [time_ns for _, time_ns in _frames(window)]
    assert times == sorted(times, reverse=True) and window.sort_control.sort == TraceSort(TIME, True)


def test_marker_rows_exist_only_in_the_natural_order(window, log_files):
    _load(window, log_files[0])
    window.marker_control.add_at(0.0105)
    _chronological(window)
    assert window.model.rowCount() == window.model.top_count() + 1
    _click(window, CHANNEL)
    assert window.model.rowCount() == window.model.top_count() == 81
    assert window.markers.user()  # the Markers panel still lists it
    _click(window, TIME)
    assert window.model.rowCount() == window.model.top_count() + 1


def test_the_frame_at_the_cursor_and_a_pinned_frame_are_selected_in_the_sorted_trace(window, log_files):
    _load(window, log_files[0])
    _chronological(window)
    _click(window, CHANNEL)
    _click(window, CHANNEL)  # CAN 2 first
    view = window.view
    window.graph.set_cursor(0.2)
    window._cursor_moved(0.2)
    expected = int(view.rows[view.position_at_time(window._cursor_ns(0.2))])
    position = window.model.locate(window.trace.currentIndex())[0]
    assert window.model.frame_row(position) == expected
    assert position != view.position_at_time(window._cursor_ns(0.2))  # not the unsorted position

    target = int(view.rows[7])
    window.jump_to_pinned(target)
    assert window.model.frame_row(window.model.locate(window.trace.currentIndex())[0]) == target


def test_a_new_filter_keeps_the_sort_and_lists_only_the_filtered_frames(window, log_files):
    _load(window, log_files[0])
    _chronological(window)
    _click(window, TIME)  # Time descending
    window.filters.search_input.setText("engine")
    window.filters.search_input.returnPressed.emit()
    _settled(window)
    times = [time_ns for _, time_ns in _frames(window)]
    assert len(times) == 40 and times == sorted(times, reverse=True)
    assert {cell[3] for cell in _texts(window)} == {"Engine"}


def test_fixed_position_sorts_the_slots_and_the_cursor_does_not_reorder_them(window, log_files):
    _load(window, log_files[0])
    assert window.filters.mode() == "fixed"
    natural = _texts(window)
    assert len(natural) == 3
    _click(window, ID)
    _click(window, ID)  # descending: the extended ID first, the error frame last
    ids = [cell[2] for cell in _texts(window)]
    assert ids == ["18FF0001x", "100", ""]

    window.graph.set_cursor(0.0)
    window._cursor_moved(0.0)
    moved = _texts(window)
    assert [cell[2] for cell in moved] == ids  # same slots in the same order
    assert moved != _texts_after_sort_at_end(natural, ids)  # but the rows now show other frames

    _click(window, TIME)
    assert [cell[2] for cell in _texts(window)] == [cell[2] for cell in natural]


def _texts_after_sort_at_end(natural, ids):
    """The cells the sorted slots showed with cursor 1 at the end of the log."""
    by_id = {cell[2]: cell for cell in natural}
    return [by_id[identifier] for identifier in ids]


def test_the_header_indicator_follows_the_sort_and_a_new_workspace_resets_it(window, log_files):
    header = window.trace.horizontalHeader()
    assert header.isSortIndicatorShown()
    _load(window, log_files[0])
    assert header.sortIndicatorSection() == -1  # fixed position, natural: no arrow
    _chronological(window)
    assert (header.sortIndicatorSection(), header.sortIndicatorOrder()) == (TIME, Qt.SortOrder.AscendingOrder)
    _click(window, CHANNEL)
    assert (header.sortIndicatorSection(), header.sortIndicatorOrder()) == (CHANNEL, Qt.SortOrder.AscendingOrder)
    _click(window, CHANNEL)
    assert header.sortIndicatorOrder() == Qt.SortOrder.DescendingOrder
    window.filters.mode_input.setCurrentIndex(window.filters.mode_input.findData("fixed"))
    _settled(window)
    assert (header.sortIndicatorSection(), header.sortIndicatorOrder()) == (CHANNEL, Qt.SortOrder.DescendingOrder)

    assert window.new_workspace()
    assert window.sort_control.sort == TraceSort() and window.sort_control.worker is None
    assert header.sortIndicatorSection() == -1 and window.sort_control.order() is None


def test_the_trace_is_listed_in_the_natural_order_until_the_sort_is_done(window, log_files):
    _load(window, log_files[0])
    _chronological(window)
    natural = _texts(window)
    window.sort_control.header_clicked(CHANNEL)
    assert window.sort_control.worker is not None and window.sort_control.order() is None
    assert [cell[:1] for cell in _texts(window)] == [cell[:1] for cell in natural if cell[3] != "Marker"]
    _settled(window)
    assert window.sort_control.order() is not None
    assert window.sort_control.trace_position(0) == int(window.sort_control.order().tolist().index(0))


def test_closing_the_window_waits_for_a_running_sort(window):
    """A QThread destroyed while it runs aborts the process, and a sort is not "busy" work."""
    worker = Task(lambda task: task.cancelled.wait(30))
    window.sort_control.worker = worker
    worker.start()
    try:
        window.close()
        assert worker.cancelled.is_set() and not worker.isRunning()
    finally:
        worker.cancelled.set()
        worker.wait()
        window.sort_control.worker = None
