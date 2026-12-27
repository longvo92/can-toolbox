# ruff: noqa: F811  (fixtures imported from test_logview_window)
"""Markers on the graph, in the Markers panel and in workspaces, driven through the real window (offscreen Qt)."""

from __future__ import annotations

import json
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtCore")
from PySide6.QtCore import QPoint, QSettings, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from can_toolbox.canlog.refs import SignalRef  # noqa: E402
from can_toolbox.ui.main_window import MainWindow  # noqa: E402
from tests import blf_factory as bf  # noqa: E402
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

RPM = SignalRef(1, 0x100, "Engine", "Rpm")


def _plotted(window, log_files):
    _load(window, log_files[0])
    window.plot_signal(RPM)
    wait_until(lambda: bool(window.graph.series))
    return window


def _seconds(window, marker):
    return window.marker_control.seconds_of(marker.time_ns)


def _marked_log(tmp_path, name="marked.blf", *, markers=((15_000_000, "Start", "Test"), (60_000_000, "Stop", ""))):
    """100 engine frames every 1 ms (CAN 1, ID 0x100) with global markers."""
    objects = [bf.obj(1, bf.can_message(1, 0x100, bytes([0x40, 0x1F, 0, 0, 0, 0, 0, 0])), 1_000_000 * index)
               for index in range(100)]
    objects += [bf.obj(96, bf.global_marker(label, group, f"{label} comment"), stamp) for stamp, label, group in markers]
    return bf.write_blf(tmp_path / name, objects)


def test_m_adds_a_marker_at_cursor_1(window, log_files):
    _plotted(window, log_files)
    window.graph.set_cursor(0.25)
    window.add_marker_action.trigger()
    (marker,) = window.markers.user()
    assert marker.name == "Marker 1"
    assert _seconds(window, marker) == pytest.approx(0.25)
    assert [mark.id for mark in window.graph.marks_on_screen()] == [marker.id]
    assert window.markers_panel.table.rowCount() == 1
    assert window.markers_panel.table.item(0, 1).text() == "Marker 1"
    window.add_marker_action.trigger()
    assert [m.name for m in window.markers.user()] == ["Marker 1", "Marker 2"]


def test_the_m_shortcut_belongs_to_the_graph_not_to_text_fields(window, log_files):
    _plotted(window, log_files)
    assert window.add_marker_action.shortcutContext() == Qt.ShortcutContext.WidgetWithChildrenShortcut
    assert window.graph in window.add_marker_action.associatedObjects()
    window.show()
    window.filters.search_input.setFocus()
    QTest.keyClick(window.filters.search_input, Qt.Key.Key_M)
    assert window.filters.search_input.text() == "m"
    assert not window.markers.user()


def test_double_click_adds_on_the_nearest_sample_and_shift_does_not_snap(window, log_files):
    _plotted(window, log_files)
    window.graph.handle_bar_double_click(0.1234)
    window.graph.handle_bar_double_click(0.3456, shift=True)
    first, second = window.markers.user()
    assert _seconds(window, first) == pytest.approx(0.12)
    assert _seconds(window, second) == pytest.approx(0.3456)


def test_dragging_a_user_marker_moves_it_and_snaps(window, log_files):
    _plotted(window, log_files)
    marker_id = window.marker_control.add_at(0.10)
    grabbed = window.graph.handle_bar_press(0.1001)
    assert grabbed == marker_id
    window.graph.handle_bar_release(grabbed, 0.2749)
    assert _seconds(window, window.markers.get(marker_id)) == pytest.approx(0.27)
    window.graph.handle_bar_release(marker_id, 0.3333, shift=True)
    assert _seconds(window, window.markers.get(marker_id)) == pytest.approx(0.3333)
    assert window.graph.handle_bar_press(0.9) is None  # nothing there


def test_a_locked_marker_cannot_be_dragged(window, log_files):
    _plotted(window, log_files)
    marker_id = window.marker_control.add_at(0.10)
    window.marker_control.lock(marker_id, True)
    assert window.graph.handle_bar_press(0.10) is None
    assert "is locked" in window.status_label.text()
    assert not window.marker_control.moved(marker_id, 0.2)
    assert _seconds(window, window.markers.get(marker_id)) == pytest.approx(0.10)


def test_log_markers_show_up_locked_and_can_only_be_hidden(window, tmp_path):
    _load(window, _marked_log(tmp_path))
    window.plot_signal(RPM)
    wait_until(lambda: bool(window.graph.series))
    markers = window.markers.log()
    assert [m.name for m in markers] == ["Start", "Stop"] and all(m.locked for m in markers)
    assert [mark.name for mark in window.graph.marks_on_screen()] == ["Start", "Stop"]
    assert "Markers: 2 from the log" in window.info.toPlainText()
    first = markers[0]
    assert window.graph.handle_bar_press(window.marker_control.seconds_of(first.time_ns)) is None
    assert "locked" in window.status_label.text()
    assert not window.marker_control.delete([first.id])
    assert len(window.markers.log()) == 2
    window.marker_control.set_visible([first.id], False)
    assert [mark.name for mark in window.graph.marks_on_screen()] == ["Stop"]
    window.marker_control.show_all()
    assert len(window.graph.marks_on_screen()) == 2
    assert "from marked.blf" in window.graph.marks_on_screen()[0].tooltip


def test_a_log_without_markers_has_no_markers_line(window, log_files):
    _load(window, log_files[0])
    assert "Markers" not in window.info.toPlainText()


def test_next_and_previous_skip_hidden_markers_and_stop_at_the_ends(window, log_files):
    _plotted(window, log_files)
    control = window.marker_control
    ids = [control.add_at(t) for t in (0.1, 0.2, 0.3)]
    control.set_visible([ids[1]], False)
    window.graph.set_cursor(0.0)
    assert window.next_marker_action.trigger() is None
    assert window.graph.cursor_time[0] == pytest.approx(0.1)
    window.next_marker_action.trigger()
    assert window.graph.cursor_time[0] == pytest.approx(0.3)
    window.next_marker_action.trigger()
    assert window.graph.cursor_time[0] == pytest.approx(0.3)
    assert "No more markers" in window.status_label.text()
    window.previous_marker_action.trigger()
    assert window.graph.cursor_time[0] == pytest.approx(0.1)
    window.previous_marker_action.trigger()
    assert window.graph.cursor_time[0] == pytest.approx(0.1)


def test_measure_puts_both_cursors_on_two_markers(window, log_files):
    _plotted(window, log_files)
    control = window.marker_control
    a, b = control.add_at(0.1), control.add_at(0.35)
    control.measure(b, a)
    assert window.graph.measuring
    assert window.graph.cursor_time == pytest.approx([0.1, 0.35])
    assert "Δt = 0.250000 s" in window.status_label.text()


def test_the_panel_drives_the_markers(window, log_files):
    _plotted(window, log_files)
    control, panel = window.marker_control, window.markers_panel
    ids = [control.add_at(t) for t in (0.1, 0.2)]
    panel.table.selectRow(0)
    assert panel.selected_ids() == [ids[0]]
    panel.table.selectAll()
    assert panel.measure_button.isEnabled() and not panel.edit_button.isEnabled()
    panel.table.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
    assert not window.markers.get(ids[0]).visible
    panel.go_to_requested.emit(ids[1])
    assert window.graph.cursor_time[0] == pytest.approx(0.2)
    panel.table.selectRow(0)
    panel.delete_button.click()
    assert [m.id for m in window.markers.user()] == [ids[1]]


def test_many_markers_on_screen_stay_listed(window, log_files):
    _plotted(window, log_files)
    for index in range(300):
        window.marker_control.add_at(index * 0.003)
    assert len(window.graph.marks_on_screen()) > 200
    window.graph.grab()  # paints the strip with ticks only


def test_edit_changes_name_colour_comment_and_time(window, log_files):
    _plotted(window, log_files)
    control = window.marker_control
    marker_id = control.add_at(0.1)
    assert control.edit(marker_id, "Gear change", "#112233", "two\nlines", "Shift", 0.2)
    marker = window.markers.get(marker_id)
    assert (marker.name, marker.color, marker.comment, marker.group) == ("Gear change", "#112233", "two\nlines", "Shift")
    assert _seconds(window, marker) == pytest.approx(0.2)
    mark = window.graph.marks_on_screen()[0]
    assert mark.color == "#112233" and "two\nlines" in mark.tooltip and "Shift" in mark.tooltip


def test_user_markers_are_saved_and_log_markers_are_read_again(window, legacy, tmp_path):
    _load(window, _marked_log(tmp_path))
    marker_id = window.marker_control.add_at(0.03)
    window.marker_control.edit(marker_id, "Mine", "#abcdef", "note", "", None)
    window.save_workspace(tmp_path / "marks.json")
    saved = tmp_path / "marks.cantoolbox.json"
    data = json.loads(saved.read_text(encoding="utf-8"))
    assert [item["name"] for item in data["markers"]["items"]] == ["Mine"]

    other = MainWindow(QSettings(str(tmp_path / "other.ini"), QSettings.Format.IniFormat), legacy=legacy)
    try:
        other.open_workspace(saved)
        wait_until(lambda: other.view is not None and not other.is_busy())
        wait_until(lambda: len(other.markers.user()) == 1)
        assert [m.name for m in other.markers.user()] == ["Mine"]
        assert other.markers.user()[0].color == "#abcdef"
        assert [m.name for m in other.markers.log()] == ["Start", "Stop"]
    finally:
        other.wait_for_workers()
        other.close()
        other.deleteLater()


def test_user_markers_keep_their_wall_clock_time_when_the_time_base_moves(window, log_files, tmp_path):
    import can

    later = tmp_path / "later.blf"
    with can.BLFWriter(later) as writer:
        for index in range(20):
            writer.on_message_received(can.Message(
                timestamp=1_700_000_020 + index * 0.01, arbitration_id=0x100, is_extended_id=False,
                data=bytes([0x40, 0x1F, 0, 0, 0, 0, 0, 0]), channel=0))
    _load(window, log_files[0])
    window.open_log(str(later))
    wait_until(lambda: len(window.logs) == 2 and not window.is_busy())
    window.logs.set_enabled_only(list(window.logs))
    window.set_merge_mode("date_time")
    wait_until(lambda: not window.is_busy() and window.view is not None and len(window.logs.enabled_entries()) == 2)
    absolute = window.view.frames.start_time
    marker_id = window.marker_control.add_at(21.0)  # 1 s into the second log
    stamp = absolute + 21.0
    window.enable_only(window.logs.entries[1])
    wait_until(lambda: not window.is_busy())
    moved = window.markers.get(marker_id)
    assert window.view.frames.start_time == pytest.approx(1_700_000_020.0, abs=1e-3)
    assert window.view.frames.start_time + _seconds(window, moved) + window.view.origin_ns / 1e9 == pytest.approx(
        stamp, abs=1e-3)


def test_new_workspace_clears_the_markers(window, log_files):
    _plotted(window, log_files)
    window.marker_control.add_at(0.1)
    assert window.markers.user()
    window.new_workspace()
    assert len(window.markers) == 0
    assert window.markers_panel.table.rowCount() == 0


def _bar_point(window, seconds):
    """The canvas viewport pixel of ``seconds`` in the middle of the marker strip."""
    bar = window.graph._bar
    area = bar.sceneBoundingRect()
    point = window.graph.canvas.mapFromScene(area.left() + bar._x_of(seconds), area.center().y())
    return QPoint(point.x(), point.y())


def test_the_mouse_on_the_strip_adds_and_drags_markers(window, log_files):
    _plotted(window, log_files)
    window.resize(1280, 860)  # the first size follows the screen, which offscreen is only 800 wide
    window.show()
    wait_until(lambda: window.graph._bar.plot_width >= 100)
    viewport = window.graph.canvas.viewport()
    QTest.mouseDClick(viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, _bar_point(window, 0.2))
    (marker,) = window.markers.user()
    assert _seconds(window, marker) == pytest.approx(0.2, abs=0.01)
    start = _bar_point(window, _seconds(window, marker))
    end = _bar_point(window, 0.3)
    QTest.mousePress(viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    QTest.mouseMove(viewport, end)
    QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, end)
    assert _seconds(window, window.markers.get(marker.id)) == pytest.approx(0.3, abs=0.02)
    assert window.graph._grab is None


def _chronological(window):
    window.filters.mode_input.setCurrentIndex(window.filters.mode_input.findData("chronological"))
    wait_until(lambda: window.filters.mode() == "chronological" and window.model.rows is not None)


def test_markers_are_rows_of_the_chronological_trace_only(window, log_files):
    _plotted(window, log_files)
    control = window.marker_control
    marker_id = control.add_at(0.0105)
    assert window.model.rowCount() == window.model.top_count()  # fixed position: no marker rows
    _chronological(window)
    row = window.model.marker_row(marker_id)
    assert row > 0 and window.model.index(row, 3).data() == "Marker 1"
    window.graph.set_cursor(0.0)
    window.add_marker_action.trigger()  # the second marker appears at once
    assert window.model.rowCount() == window.model.top_count() + 2
    control.set_visible([marker_id], False)
    assert window.model.rowCount() == window.model.top_count() + 1
    control.delete([marker_id])
    window.filters.mode_input.setCurrentIndex(window.filters.mode_input.findData("fixed"))
    assert window.model.rowCount() == window.model.top_count()


def test_choosing_a_marker_row_puts_cursor_1_on_the_marker_and_back(window, log_files):
    _plotted(window, log_files)
    marker_id = window.marker_control.add_at(0.0105)
    _chronological(window)
    row = window.model.marker_row(marker_id)
    window.trace.setCurrentIndex(window.model.index(row, 0))
    assert window.graph.cursor_time[0] == pytest.approx(0.0105)
    window.graph.set_cursor(0.002)
    window._cursor_moved(0.002)
    assert window.model.marker_at(window.trace.currentIndex()) is None  # the frame at the cursor again
    window.cursor_to_frame(window.model.index(row, 0))
    assert window.graph.cursor_time[0] == pytest.approx(0.0105)
    assert window.model.marker_at(window.trace.currentIndex()).id == marker_id


def test_plot_and_find_cope_with_a_selected_marker_row(window, log_files):
    _plotted(window, log_files)
    marker_id = window.marker_control.add_at(0.0105)
    _chronological(window)
    index = window.model.index(window.model.marker_row(marker_id), 0)
    window.trace.setCurrentIndex(index)
    count = len(window.plotted_refs()) if hasattr(window, "plotted_refs") else len(window.graph.series)
    window._plot_message(index)  # nothing to plot for a marker
    assert len(window.graph.series) == count
    window.filters.filter_button.setChecked(False)
    window.filters.search_input.setText("100")
    window._find(True)
    found = window.trace.currentIndex()
    assert window.model.marker_at(found) is None and found.row() > index.row()
    window.trace.setCurrentIndex(index)
    window._find(False)
    assert window.model.marker_at(window.trace.currentIndex()) is None
    assert window.trace.currentIndex().row() < index.row()


def test_arrow_keys_and_enter_leave_the_neighbours_of_a_marker_row_alone(window, log_files):
    _plotted(window, log_files)
    marker_id = window.marker_control.add_at(0.0105)
    _chronological(window)
    window.show()
    window.trace.setFocus()
    before = window.model.rowCount()
    window.trace.setCurrentIndex(window.model.index(window.model.marker_row(marker_id), 0))
    for key in (Qt.Key.Key_Right, Qt.Key.Key_Left, Qt.Key.Key_Return):
        QTest.keyClick(window.trace, key)
    assert window.model.rowCount() == before
    assert window.model.marker_at(window.trace.currentIndex()) is not None


def _flag_point(window, seconds):
    """Viewport position of the flag of a marker at ``seconds`` in the strip."""

    bar = window.graph._bar
    scene = bar.mapToScene(bar._x_of(seconds), bar.boundingRect().height() / 2)
    return window.graph.canvas.mapFromScene(scene)


def test_a_click_on_a_flag_does_not_move_the_marker_but_a_drag_does(window, log_files):
    _plotted(window, log_files)
    window.show()
    marker_id = window.marker_control.add_at(0.10)
    before = window.markers.get(marker_id).time_ns
    viewport = window.graph.canvas.viewport()
    point = _flag_point(window, 0.10)
    QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=point)
    assert window.markers.get(marker_id).time_ns == before  # a click only looks at it
    QTest.mouseDClick(viewport, Qt.MouseButton.LeftButton, pos=point)
    assert len(window.markers.user()) == 1  # and a double-click on a flag adds no second one

    QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=point)
    target = point + QPoint(40, 0)
    QTest.mouseMove(viewport, target)
    QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=target)
    assert window.markers.get(marker_id).time_ns != before
