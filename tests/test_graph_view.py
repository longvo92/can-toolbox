"""CANoe-style graph behaviour on long logs: stable lanes, bounded views, cursor shortcuts."""
# ruff: noqa: F811 - the window fixtures are imported from test_logview_window and requested by name

from __future__ import annotations

import numpy as np
import pytest

pytest.importorskip("PySide6.QtCore")
import can  # noqa: E402
from PySide6.QtCore import QPoint, QPointF, QRect, Qt  # noqa: E402
from PySide6.QtGui import QColor, QWheelEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QToolButton  # noqa: E402

from can_toolbox.canlog.refs import SignalRef  # noqa: E402
from can_toolbox.canlog.signals import SignalSeries  # noqa: E402
from tests.test_logview_window import (  # noqa: E402, F401 - fixtures
    _DBC,
    _load,
    app,
    legacy,
    settings,
    wait_until,
)

pytestmark = pytest.mark.gui

RPM = SignalRef(1, 0x100, "Engine", "Rpm")
GEAR = SignalRef(1, 0x100, "Engine", "Gear")


@pytest.fixture
def long_log(tmp_path):
    """1500 s of Engine frames, one every 0.5 s, on channel 1."""
    dbc = tmp_path / "engine.dbc"
    dbc.write_text(_DBC, encoding="ascii")
    blf = tmp_path / "long.blf"
    with can.BLFWriter(blf) as writer:
        for index in range(3001):
            writer.on_message_received(can.Message(
                timestamp=1_700_000_000 + index * 0.5, arbitration_id=0x100, is_extended_id=False,
                data=bytes([index % 256, 0x1F, index % 2, 0, 0, 0, 0, 0]), channel=0,
            ))
    return blf, dbc


@pytest.fixture
def window(app, settings, legacy, long_log):
    import json

    from can_toolbox.ui.main_window import MainWindow

    settings.setValue("logview/dbc_assignments", json.dumps([[str(long_log[1]), 0]]))
    viewer = MainWindow(settings, legacy=legacy)
    viewer.resize(1200, 800)
    viewer.show()
    _load(viewer, long_log[0])
    yield viewer
    viewer.wait_for_workers()
    viewer.close()
    viewer.deleteLater()
    app.processEvents()


def _plot(window, *refs):
    for ref in refs:
        window.plot_signal(ref)
    wait_until(lambda: not window.is_decoding())
    QApplication.processEvents()


def test_a_long_log_opens_on_its_last_50_seconds_with_cursor_1_at_the_end(window):
    graph = window.graph
    low, high = graph.x_range()
    assert low == pytest.approx(1450.0) and 1500.0 < high < 1500.0 + 25
    assert graph.cursor_time[0] == pytest.approx(1500.0)
    _plot(window, RPM)
    assert graph.x_range() == (low, high)  # the first lane opens where the view already is
    assert graph.time_scrollbar.isVisible()
    assert graph.time_scrollbar.value() == round(low * 1000)


def test_adding_hiding_and_removing_signals_keeps_lanes_range_and_cursors(window, monkeypatch):
    from can_toolbox.canlog import signals as signals_module

    decoded = []
    series = signals_module.SignalSource.series
    monkeypatch.setattr(signals_module.SignalSource, "series",
                        lambda self, ref: decoded.append(ref) or series(self, ref))
    graph = window.graph
    _plot(window, RPM)
    graph.set_x_range(700.0, 760.0)
    graph.set_cursor(730.0)
    rpm_plot = graph._plots[0]

    _plot(window, GEAR)
    assert graph._plots[0] is rpm_plot and len(graph._plots) == 2
    assert graph.x_range() == pytest.approx((700.0, 760.0)) and graph.cursor_time[0] == 730.0

    entry = window.signals.entry_for(RPM)
    window.signals.set_visible(entry, False)
    QApplication.processEvents()
    gear_plot = graph._plots[0]
    assert len(graph._plots) == 1 and graph.x_range() == pytest.approx((700.0, 760.0))
    window.signals.set_visible(entry, True)
    QApplication.processEvents()
    assert graph._plots[1] is gear_plot and graph.x_range() == pytest.approx((700.0, 760.0))

    window.signals.remove([window.signals.entry_for(GEAR)])
    QApplication.processEvents()
    assert len(graph._plots) == 1 and graph.x_range() == pytest.approx((700.0, 760.0))
    # Ticking a row again draws it from what was decoded: one decode per signal.
    assert sorted(ref.signal for ref in decoded) == ["Gear", "Rpm"]


def test_every_listed_signal_is_decoded_even_when_unticked(window):
    _plot(window, RPM)
    window.signals.set_visible(window.signals.entry_for(RPM), False)
    window.reload_log(window.logs.active)
    wait_until(lambda: not window.is_busy() and not window.is_decoding())
    assert RPM in window.logs.active.series and not window.graph._plots


def test_plotting_never_decodes_on_the_gui_thread(window, monkeypatch):
    import threading

    from can_toolbox.canlog import signals as signals_module

    threads = []
    series = signals_module.SignalSource.series
    monkeypatch.setattr(signals_module.SignalSource, "series",
                        lambda self, ref: threads.append(threading.current_thread()) or series(self, ref))
    window.plot_signal(RPM)
    assert window.signals.entry_for(RPM) is not None  # the row is there before its lane
    wait_until(lambda: not window.is_decoding() and window.graph._plots)
    assert threads and threading.main_thread() not in threads


def test_the_time_axis_never_auto_ranges_after_loading(window):
    graph = window.graph
    _plot(window, RPM, GEAR)
    changes = []
    graph._plots[0].sigXRangeChanged.connect(lambda *_args: changes.append(1))
    for _ in range(20):
        QApplication.processEvents()
    assert not changes
    for plot in graph._plots:
        assert not plot.vb.autoRangeEnabled()[0]


def test_fit_and_zoom_out_stop_at_the_fit_limit_around_the_view(window):
    graph = window.graph
    _plot(window, RPM)
    graph.set_x_range(300.0, 310.0)
    window.fit_x_action.trigger()
    low, high = graph.x_range()
    pad = 0.02 * 1000
    assert high - low == pytest.approx(1000 + 2 * pad)
    assert low == pytest.approx(-pad)  # centred on 305 s, pushed inside the log
    graph.set_x_range(1400.0, 1410.0)
    window.fit_action.trigger()
    low, high = graph.x_range()
    assert high == pytest.approx(1500 + pad) and high - low == pytest.approx(1000 + 2 * pad)
    # Zooming out (wheel or button) never shows more than the limit either.
    for _ in range(10):
        window.zoom_out_action.trigger()
    low, high = graph.x_range()
    assert high - low <= 1000 + 2 * pad + 1e-6
    assert graph._plots[0].vb.state["limits"]["xRange"][1] == pytest.approx(1000 + 2 * pad)


def test_the_scroll_bar_moves_the_view_along_the_log(window):
    graph = window.graph
    _plot(window, RPM)
    graph.set_x_range(100.0, 150.0)
    bar = graph.time_scrollbar
    assert bar.value() == 100_000 and bar.pageStep() == 50_000
    bar.setValue(600_000)
    assert graph.x_range() == pytest.approx((600.0, 650.0))


def test_the_two_cursor_buttons_exclude_each_other_and_none_is_allowed(window):
    graph = window.graph
    _plot(window, RPM)  # a lane gives the cursors their lines
    one, two = window.cursor_action, window.cursors_action
    assert one.shortcut().toString() == "Ctrl+." and two.shortcut().toString() == "Ctrl+,"
    assert (one.text(), two.text()) == ("Cursor", "2 Cursors")
    assert graph.cursor_mode() == "one" and one.isChecked() and not two.isChecked()
    two.trigger()  # 2 Cursors on: both lines show and Cursor is unticked
    assert graph.cursor_mode() == "two" and two.isChecked() and not one.isChecked() and graph.measuring
    one.trigger()  # and back: t2 goes
    assert graph.cursor_mode() == "one" and one.isChecked() and not two.isChecked()
    one.trigger()  # the ticked one switched off: no cursor
    assert graph.cursor_mode() == "none" and not one.isChecked() and not two.isChecked()
    two.trigger()
    two.trigger()
    assert graph.cursor_mode() == "none" and not one.isChecked() and not two.isChecked()
    two.trigger()  # from no cursor straight to two: both lines
    assert graph.cursor_mode() == "two" and graph._cursors[0][0].isVisible() and graph._cursors[1][0].isVisible()


def test_graph_settings_change_the_initial_window_and_fit_limit(window, settings, long_log):
    from can_toolbox.ui.settings_dialog import SettingsDialog, fit_limit_s, initial_window_s

    assert initial_window_s(settings) == 50 and fit_limit_s(settings) == 1000
    dialog = SettingsDialog(window, window._binder, gui_language="en", report_language="gui", mode="system",
                            matlab="", initial_window=20, fit_limit=300)
    try:
        assert dialog.values()["initial_window"] == "20" and dialog.values()["fit_limit"] == "300"
    finally:
        dialog.deleteLater()
    settings.setValue("graph/initial_window_s", 20)
    settings.setValue("graph/fit_limit_s", 300)
    window.apply_graph_settings()
    window.fit_x_action.trigger()
    low, high = window.graph.x_range()
    assert high - low == pytest.approx(300 + 2 * 6)
    window.close_logs(list(window.logs))
    _load(window, long_log[0])
    low, _high = window.graph.x_range()
    assert low == pytest.approx(1480.0)


def test_switching_logs_brings_back_each_log_view(window, long_log, tmp_path):
    second = tmp_path / "second.blf"
    second.write_bytes(long_log[0].read_bytes())
    graph = window.graph
    graph.set_x_range(200.0, 260.0)
    graph.set_cursor(230.0)
    first = window.logs.active
    window.open_log(str(second))
    wait_until(lambda: not window.is_busy() and len(window.logs) == 2)
    assert graph.x_range()[0] == pytest.approx(1450.0)
    window.logs.set_active(first)
    assert graph.x_range() == pytest.approx((200.0, 260.0)) and graph.cursor_time[0] == 230.0


def test_reloading_the_log_on_screen_keeps_its_view_and_cursors(window):
    graph = window.graph
    _plot(window, RPM)
    graph.set_x_range(500.0, 560.0)
    graph.set_cursor(530.0)
    window.reload_log(window.logs.active)
    wait_until(lambda: not window.is_busy() and not window.is_decoding() and graph._plots)
    assert graph.x_range() == pytest.approx((500.0, 560.0)) and graph.cursor_time[0] == 530.0


def test_reloading_another_log_leaves_the_view_of_the_one_on_screen(window, long_log, tmp_path):
    second = tmp_path / "second.blf"
    second.write_bytes(long_log[0].read_bytes())
    graph = window.graph
    window.open_log(str(second))
    wait_until(lambda: not window.is_busy() and len(window.logs) == 2)
    graph.set_x_range(300.0, 340.0)
    graph.set_cursor(320.0)
    window.reload_log(window.logs.entries[0])
    wait_until(lambda: not window.is_busy())
    assert window.logs.active.name == "second.blf"
    assert graph.x_range() == pytest.approx((300.0, 340.0)) and graph.cursor_time[0] == 320.0


def test_a_signal_that_fails_to_decode_is_reported_once(window, monkeypatch):
    from can_toolbox.canlog import signals as signals_module

    calls = []

    def broken(self, ref):
        calls.append(ref)
        raise RuntimeError("bad layout")

    monkeypatch.setattr(signals_module.SignalSource, "series", broken)
    window.plot_signal(RPM)
    wait_until(lambda: not window.is_decoding())
    for _ in range(20):
        QApplication.processEvents()
    assert calls == [RPM] and not window.is_decoding()
    assert "bad layout" in window.status_label.text() and not window.graph._plots


def test_closing_waits_for_a_running_decode(window, monkeypatch):
    import time

    from can_toolbox.canlog import signals as signals_module

    series = signals_module.SignalSource.series
    monkeypatch.setattr(signals_module.SignalSource, "series",
                        lambda self, ref: time.sleep(0.5) or series(self, ref))
    window.plot_signal(RPM)
    window.close()
    assert window.decode_worker.isFinished()


def test_a_fit_limit_below_the_initial_window_still_opens_at_the_end(window, settings, long_log):
    settings.setValue("graph/fit_limit_s", 10)
    window.close_logs(list(window.logs))
    _load(window, long_log[0])
    low, high = window.graph.x_range()
    assert low <= window.graph.cursor_time[0] <= high
    assert high == pytest.approx(1500.0 + 0.2) and high - low <= 10 + 0.4 + 1e-9


# -- P1.1 signal name in the lane ---------------------------------------------------------


def _curve_color(view, theme):
    return QColor(theme.curves[view.entry.color_index % len(theme.curves)])


def test_the_signal_name_runs_up_the_axis_in_the_signals_colour(window):
    from can_toolbox.ui import theme as app_theme
    from can_toolbox.ui.graph_axis import SignalAxis

    _plot(window, RPM)
    graph = window.graph
    view = graph._order[0]
    axis = view.plot.getAxis("left")
    theme = app_theme.current_theme()
    color = _curve_color(view, theme)
    assert isinstance(axis, SignalAxis)
    assert axis.name_text == "Rpm" and axis.name_shown == "Rpm" and axis.unit_shown == "[rpm]"
    assert axis.text_color == color and axis.line_color == color  # numbers and axis line take the colour
    assert axis.toolTip() == "Rpm (Engine, CAN 1) [rpm]"  # the full name with message and channel
    assert not axis.is_enum


def test_a_long_name_is_elided_to_the_lane_height(window):
    _plot(window, RPM)
    axis = window.graph._order[0].plot.getAxis("left")
    full = "Engine_speed_demand_from_the_transmission_control_unit_and_more_and_more"
    axis.configure([(full, "#ff0000")], "#ff0000", "#ff0000", None)
    assert axis.name_text == full
    head, _mark, tail = axis.name_shown.partition("…")
    assert axis.name_shown != full and full.startswith(head) and full.endswith(tail) and head and tail


def test_a_value_table_lane_shows_its_texts_in_place_of_numbers(window):
    _plot(window, GEAR)
    axis = window.graph._order[0].plot.getAxis("left")
    assert axis.is_enum and axis.name_text == "Gear"
    values = axis.tickValues(-0.5, 1.5, 200)
    assert values == [(1.0, [0.0, 1.0])]  # only the table's values, no minor levels
    assert axis.tickStrings([0.0, 1.0], 1, 1) == ["Park", "Drive"]
    assert axis.tickStrings([0.5], 1, 1) != ["Park"]  # a value that is not in the table stays a number
    assert axis.minor_values == []


def test_a_numeric_lane_has_minor_ticks_between_the_majors(window):
    import numpy as np

    _plot(window, RPM)
    graph = window.graph
    graph.set_x_range(100.0, 140.0)
    window.show()
    window.resize(900, 500)
    QApplication.processEvents()
    axis = graph._order[0].plot.getAxis("left")
    graph.grab()  # paints the lanes, which lays the axis ticks out
    assert axis.minor_values
    major = axis.tickValues(axis.range[0], axis.range[1], max(axis.height(), 1.0))[0][1]
    assert not np.isclose(np.asarray(axis.minor_values)[:, None], np.asarray(major)[None, :]).any()


def test_a_one_lane_group_names_its_signals_and_uses_the_theme_colour_for_numbers(window):
    from can_toolbox.ui import theme as app_theme

    group = _one_lane_group(window, RPM, GEAR)
    axis = window.graph._order[0].plot.getAxis("left")
    theme = app_theme.current_theme()
    assert axis.name_text == "Rpm, Gear" and not axis.is_enum
    assert axis.text_color == QColor(theme.plot_fg) and axis.line_color == QColor(theme.plot_fg)
    assert [text for text, _color in axis.name_parts] == ["Rpm", "Gear"]
    assert [color for _text, color in axis.name_parts] == [
        QColor(theme.curves[group.entries[0].color_index]), QColor(theme.curves[group.entries[1].color_index])]


def test_every_lane_axis_is_as_wide_as_the_widest_one_needs(window):
    from can_toolbox.ui.graphics import AXIS_MAX_WIDTH, AXIS_MIN_WIDTH

    _plot(window, RPM)
    _plot(window, GEAR)
    graph = window.graph
    widths = {int(view.plot.getAxis("left").maximumWidth()) for view in graph._order}
    assert len(widths) == 1 and AXIS_MIN_WIDTH <= widths.pop() <= AXIS_MAX_WIDTH
    axis = graph._order[1].plot.getAxis("left")
    long_text = "x" * 200
    axis.configure([("Gear", "#00ff00")], "#00ff00", "#00ff00", ({0: long_text}, 1.0, 0.0))
    graph._equalize_axes()
    assert {int(view.plot.getAxis("left").maximumWidth()) for view in graph._order} == {AXIS_MAX_WIDTH}
    assert axis.tickStrings([0.0], 1, 1)[0].endswith("…")


def test_the_axis_colours_follow_the_theme(window):
    from can_toolbox.ui import theme as app_theme

    _plot(window, RPM)
    graph = window.graph
    for theme in (app_theme.DARK, app_theme.LIGHT):
        graph.apply_theme(theme)
        view = graph._order[0]
        axis = view.plot.getAxis("left")
        assert axis.text_color == _curve_color(view, theme) and axis.line_color == _curve_color(view, theme)


# -- P1.2 t1 / t2 beside Δt ---------------------------------------------------------------


def test_the_toolbar_reads_t1_t2_and_delta_for_the_cursors_that_are_shown(window):
    graph = window.graph
    _plot(window, RPM)  # a lane gives the cursors their lines to drag
    graph.set_cursor(12.5)
    assert graph.cursor_mode() == "one"
    assert graph.delta_label.text() == "t1 = 12.500 s"
    window.cursors_action.trigger()
    first, second = graph.cursor_time
    assert graph.delta_label.text() == f"t1 = {first:.3f} s   t2 = {second:.3f} s   Δt = {second - first:.3f} s"
    graph.set_cursor(20.0)  # the keys, the buttons and Go to Time all end here
    assert graph.delta_label.text().startswith("t1 = 20.000 s   t2 = ")
    assert f"Δt = {second - 20.0:.3f} s" in graph.delta_label.text()
    graph._cursors[1][0].setValue(30.0)  # a drag of cursor 2
    assert graph.delta_label.text() == "t1 = 20.000 s   t2 = 30.000 s   Δt = 10.000 s"
    window.cursor_action.trigger()
    assert graph.delta_label.text() == "t1 = 20.000 s"
    window.cursor_action.trigger()
    assert graph.cursor_mode() == "none" and graph.delta_label.text() == ""
    window.cursors_action.trigger()
    # Switching a cursor on brings it to the middle of the view.
    assert graph.cursor_mode() == "two" and graph.delta_label.text().startswith("t1 = ")


# -- cursor value label ---------------------------------------------------------------------


def _tr(key, **parameters):
    return key.format(**parameters) if parameters else key


def _series(times, values, **fields):
    return SignalSeries(RPM, np.array(times, dtype=float), np.array(values, dtype=float), **fields)


def test_cursor_value_text_holds_the_value_of_the_last_sample_at_or_before_the_time():
    from can_toolbox.ui.graphics import cursor_value_text

    series = _series([1.0, 2.0, 3.0], [10, 20, 30], unit="rpm")
    title = "Rpm (Engine, CAN 1) [rpm]"
    assert cursor_value_text([series], 2.5, _tr) == f"{title}\n20 rpm"  # between two samples
    assert cursor_value_text([series], 3.0, _tr) == f"{title}\n30 rpm"  # exactly on one
    assert cursor_value_text([series], 99.0, _tr).endswith("30 rpm")  # held past the last sample
    assert cursor_value_text([series], 0.5, _tr) == f"{title}\nno sample"  # before the first
    assert cursor_value_text([_series([], [])], 1.0, _tr).endswith("no sample")  # an empty lane
    assert cursor_value_text([_series([1.0], [5])], 1.0, _tr).startswith("Rpm (Engine, CAN 1)\n")  # no unit


def test_cursor_value_text_names_a_value_table_entry_and_adds_the_number_behind_it():
    from can_toolbox.ui.graphics import cursor_value_text

    series = _series([1.0, 2.0], [0, 1], choices={0: "Park", 1: "Drive"})
    assert cursor_value_text([series], 1.5, _tr).splitlines()[1:] == ["Park", "y = 0"]
    assert cursor_value_text([series], 2.0, _tr).splitlines()[1:] == ["Drive", "y = 1"]
    assert cursor_value_text([series], 0.0, _tr).splitlines()[1:] == ["no sample"]
    scaled = _series([1.0], [10.0], choices={20: "Twenty"}, scale=0.5)  # the table is keyed by the raw value
    assert cursor_value_text([scaled], 1.0, _tr).splitlines()[1:] == ["Twenty", "y = 10"]


def test_cursor_value_text_of_a_lane_of_several_signals_has_one_line_each():
    from can_toolbox.ui.graphics import cursor_value_text

    rpm = _series([1.0], [10], unit="rpm")
    gear = SignalSeries(GEAR, np.array([1.0]), np.array([1.0]), choices={0: "Park", 1: "Drive"})
    assert cursor_value_text([rpm, gear], 2.0, _tr).splitlines() == [
        "Rpm (Engine, CAN 1) [rpm]: 10 rpm", "Gear (Engine, CAN 1): Drive"]
    assert cursor_value_text([rpm, gear], 0.0, _tr).splitlines()[1] == "Gear (Engine, CAN 1): no sample"


def _cursor_pos(lane_view, seconds, dx=0.0):
    """The scene point ``dx`` pixels right of ``seconds`` in the middle of a lane."""
    vb = lane_view.plot.vb
    low, high = vb.viewRange()[1]
    point = vb.mapViewToScene(QPointF(seconds, (low + high) / 2))
    return QPointF(point.x() + dx, point.y())


def _rest(graph, position):
    """The mouse moves to ``position`` and rests there until the label's delay ran out."""
    graph._hover_moved((position,))
    if graph._cursor_label_timer.isActive():
        graph._cursor_label_timer.stop()
        graph._cursor_label_timer.timeout.emit()


def test_resting_near_cursor_1_shows_the_lane_value_at_the_cursor_time(window):
    from can_toolbox.ui.graphics import CURSOR_LABEL_DELAY_MS

    _plot(window, RPM, GEAR)
    graph = window.graph
    low, high = graph.x_range()
    seconds = int((low + high) / 2) + 0.7  # frames come every 0.5 s: the sample held is at x.5 (odd index)
    graph.set_cursor(seconds)
    rpm_view, gear_view = graph._order
    label = graph.cursor_label
    assert not label.isVisible() and label.acceptedMouseButtons() == Qt.MouseButton.NoButton

    # Near the line: nothing yet, the delay runs first.
    graph._hover_moved((_cursor_pos(rpm_view, seconds, 4),))
    timer = graph._cursor_label_timer
    assert timer.isActive() and timer.isSingleShot() and timer.interval() == CURSOR_LABEL_DELAY_MS
    assert not label.isVisible()
    timer.stop()
    timer.timeout.emit()
    index = int(round((seconds - 0.2) / 0.5))
    assert label.isVisible()
    assert graph.cursor_label_text().splitlines() == ["Rpm (Engine, CAN 1) [rpm]", f"{1984 + (index % 256) / 4:g} rpm"]
    assert "t =" not in graph.cursor_label_text()
    line_x, rect = _cursor_pos(rpm_view, seconds).x(), label.sceneBoundingRect()
    assert rect.left() >= line_x - 1 or rect.right() <= line_x + 1  # beside the line, never across it
    area = rpm_view.plot.vb.sceneBoundingRect()
    assert area.top() <= rect.center().y() <= area.bottom()

    # The gear lane names the gear, still at the cursor's time.
    _rest(graph, _cursor_pos(gear_view, seconds, -3))
    assert graph.cursor_label_text().splitlines() == ["Gear (Engine, CAN 1)", ["Park", "Drive"][index % 2],
                                                      f"y = {index % 2}"]

    # Away from the line it goes, and stays gone.
    graph._hover_moved((_cursor_pos(rpm_view, seconds, 60),))
    assert not label.isVisible() and not timer.isActive()
    timer.timeout.emit()
    assert not label.isVisible()


def test_the_cursor_label_goes_when_the_cursor_moves_the_view_moves_or_the_mouse_leaves(window):
    _plot(window, RPM)
    graph = window.graph
    low, high = graph.x_range()
    seconds = (low + high) / 2
    graph.set_cursor(seconds)
    view = graph._order[0]
    label = graph.cursor_label
    _rest(graph, _cursor_pos(view, seconds, 2))
    assert label.isVisible()
    graph.set_cursor(seconds + 1.0)
    assert not label.isVisible()

    graph.set_cursor(seconds)
    _rest(graph, _cursor_pos(view, seconds, 2))
    assert label.isVisible()
    graph.set_x_range(low - 1.0, high - 1.0)
    assert not label.isVisible()

    _rest(graph, _cursor_pos(graph._order[0], seconds, 2))
    assert label.isVisible()
    graph.canvas.left.emit()
    assert not label.isVisible() and not graph._cursor_label_timer.isActive()


def test_far_from_every_cursor_or_with_a_button_down_no_label_shows(window, monkeypatch):
    _plot(window, RPM)
    graph = window.graph
    low, high = graph.x_range()
    graph.set_cursor((low + high) / 2)
    view = graph._order[0]
    _rest(graph, _cursor_pos(view, low + (high - low) / 4))
    assert not graph.cursor_label.isVisible()
    _rest(graph, QPointF(-20.0, -20.0))
    assert not graph.cursor_label.isVisible()
    # A pressed button means a drag (a cursor, the view): the label would only trail it.
    monkeypatch.setattr(QApplication, "mouseButtons", staticmethod(lambda: Qt.MouseButton.LeftButton))
    _rest(graph, _cursor_pos(view, graph.cursor_time[0], 1))
    assert not graph.cursor_label.isVisible()


def test_resting_near_cursor_2_shows_its_value_and_a_hidden_cursor_shows_none(window):
    _plot(window, RPM)
    graph = window.graph
    low, high = graph.x_range()
    first = int(low) + 5.0
    second = int(low) + 40.8  # held sample at x.5 below it: an odd index
    graph.set_cursor(first)
    graph.set_cursor_mode("two")
    graph._cursors[1][0].setValue(second)
    view = graph._order[0]
    _rest(graph, _cursor_pos(view, second, 3))
    index = int(round((second - 0.2) / 0.5))
    assert graph.cursor_label.isVisible()
    assert graph.cursor_label_text().splitlines()[1] == f"{1984 + (index % 256) / 4:g} rpm"
    # Near the right edge the label flips to the left of the line, so it stays on screen.
    graph.set_cursor_mode("one")
    graph.set_cursor_mode("two")
    edge = view.plot.vb.mapSceneToView(QPointF(view.plot.vb.sceneBoundingRect().right() - 10, 0)).x()
    graph._cursors[1][0].setValue(edge)
    _rest(graph, _cursor_pos(view, edge, -3))
    rect, line_x = graph.cursor_label.sceneBoundingRect(), _cursor_pos(view, edge).x()
    assert graph.cursor_label.isVisible() and rect.right() <= line_x + 1

    graph.set_cursor_mode("one")
    _rest(graph, _cursor_pos(view, second, 3))
    assert not graph.cursor_label.isVisible()


# -- P1.4 Go to time ----------------------------------------------------------------------


def test_go_to_centres_the_view_on_the_time_and_keeps_its_width(window):
    graph = window.graph
    _plot(window, RPM)
    low, high = graph.x_range()
    width = high - low
    moved = []
    graph.cursor_moved.connect(moved.append)
    graph.go_to(700.0)
    new_low, new_high = graph.x_range()
    assert (new_low + new_high) / 2 == pytest.approx(700.0) and new_high - new_low == pytest.approx(width)
    assert graph.cursor_time[0] == 700.0 and moved == [700.0]
    assert graph.delta_label.text() == "t1 = 700.000 s"
    assert graph.time_scrollbar.value() == round(new_low * 1000)

    # Near either end the view stays inside the log, so the cursor sits off-centre.
    graph.go_to(1499.0)
    new_low, new_high = graph.x_range()
    assert new_high == pytest.approx(1500.0 + graph._padding()) and new_low < 1499.0 < new_high
    assert new_high - new_low == pytest.approx(width)
    graph.go_to(0.0)
    new_low, new_high = graph.x_range()
    assert new_low == pytest.approx(-graph._padding()) and new_high - new_low == pytest.approx(width)
    assert graph.cursor_time[0] == 0.0


def test_go_to_shows_cursor_1_when_it_was_hidden(window):
    graph = window.graph
    _plot(window, RPM)
    window.cursor_action.trigger()
    assert graph.cursor_mode() == "none"
    graph.go_to(300.0)
    assert graph.cursor_mode() == "one" and graph._cursors[0][0].isVisible()
    assert graph.cursor_time[0] == 300.0 and graph.delta_label.text() == "t1 = 300.000 s"


def test_go_to_works_before_any_signal_is_plotted(window):
    graph = window.graph
    assert not graph._plots
    graph.go_to(400.0)
    low, high = graph.x_range()
    assert (low + high) / 2 == pytest.approx(400.0) and graph.cursor_time[0] == 400.0


def test_reordering_groups_reorders_the_lanes_and_keeps_zoom_and_cursors(window):
    graph, signals = window.graph, window.signals
    first, second = signals.new_group("Speed"), signals.new_group("Gear")
    signals.add(RPM, first)
    signals.add(GEAR, second)
    wait_until(lambda: not window.is_decoding())
    QApplication.processEvents()
    graph.set_x_range(700.0, 760.0)
    graph.set_cursor(730.0)
    rpm_plot, gear_plot = graph._plots
    assert [entry.ref for entry, _series in graph.plotted] == [RPM, GEAR]

    signals.shift_groups([second], "up")
    QApplication.processEvents()
    assert graph._plots == [gear_plot, rpm_plot]  # the same plots, in the new order
    assert [entry.ref for entry, _series in graph.plotted] == [GEAR, RPM]
    assert graph.x_range() == pytest.approx((700.0, 760.0)) and graph.cursor_time[0] == 730.0


# -- one-lane groups ----------------------------------------------------------------------------


def _one_lane_group(window, *refs):
    """A group holding ``refs``, drawn in one lane."""
    from can_toolbox.canlog.workspace import LAYOUT_ONE_LANE

    group = window.signals.new_group("Engine")
    for ref in refs:
        window.signals.add(ref, group)
    window.signals.set_layout(group, LAYOUT_ONE_LANE)
    wait_until(lambda: not window.is_decoding())
    QApplication.processEvents()
    return group


def test_a_one_lane_group_draws_its_signals_over_each_other_in_one_lane(window):

    group = _one_lane_group(window, RPM, GEAR)
    graph = window.graph
    assert len(graph._plots) == 1 and len(graph._order[0].curves) == 2
    assert graph._order[0].owner is group
    assert [(entry.ref, series.ref) for entry, series in graph.plotted] == [(RPM, RPM), (GEAR, GEAR)]
    axis = graph._order[0].plot.getAxis("left")
    assert axis.name_text == "Rpm, Gear"
    tip = graph._plots[0].getAxis("left").toolTip().splitlines()
    assert tip == ["Rpm (Engine, CAN 1) [rpm]", "Gear (Engine, CAN 1)"]  # one unit only: no warning


def test_a_lane_with_different_units_says_so_in_its_axis_tooltip(window):
    from can_toolbox.ui.graphics import LanePlan

    group = _one_lane_group(window, RPM, GEAR)
    graph = window.graph
    view = graph._order[0]
    gear_entry, gear_series = view.members[1]
    other = SignalSeries(GEAR, gear_series.time, gear_series.values, unit="km/h")
    graph.show_lanes([LanePlan(group, (view.members[0], (gear_entry, other)))])
    assert graph._plots[0].getAxis("left").toolTip().splitlines()[-1] == "Different units in one lane: rpm, km/h"


def test_the_cursor_label_of_a_one_lane_group_lists_every_signal(window):
    _one_lane_group(window, RPM, GEAR)
    graph = window.graph
    low, high = graph.x_range()
    seconds = int((low + high) / 2) + 0.7
    graph.set_cursor(seconds)
    _rest(graph, _cursor_pos(graph._order[0], seconds, 2))
    index = int(round((seconds - 0.2) / 0.5))
    assert graph.cursor_label_text().splitlines() == [
        f"Rpm (Engine, CAN 1) [rpm]: {1984 + (index % 256) / 4:g} rpm",
        f"Gear (Engine, CAN 1): {['Park', 'Drive'][index % 2]}",
    ]


def test_fit_y_of_a_one_lane_group_covers_every_signal(window):
    _one_lane_group(window, RPM, GEAR)
    graph = window.graph
    graph.fit_y()
    bottom, top = graph._plots[0].viewRange()[1]
    assert bottom <= 0 and top >= 1984 + 255 / 4  # the gear's 0 and the rpm's top, on one axis


def test_a_cursor_drag_in_a_one_lane_group_snaps_to_the_selected_signal_else_the_first(window):
    _one_lane_group(window, RPM, GEAR)
    graph = window.graph
    view = graph._order[0]
    assert graph._lane_series(view).ref == RPM
    graph.set_focus_ref(GEAR)
    assert graph._lane_series(view).ref == GEAR
    graph.set_focus_ref(None)


def test_switching_the_layout_keeps_the_zoom_the_cursors_and_the_other_lanes(window):
    from can_toolbox.canlog.workspace import LAYOUT_ONE_LANE, LAYOUT_SEPARATE

    graph = window.graph
    group = window.signals.new_group("Engine")
    window.signals.add(RPM, group)
    window.signals.add(GEAR)  # loose: its lane has no part in the group
    wait_until(lambda: not window.is_decoding() and len(graph._plots) == 2)
    graph.set_x_range(700.0, 760.0)
    graph.set_cursor(730.0)
    gear_plot = graph._plots[1]
    for layout in (LAYOUT_ONE_LANE, LAYOUT_SEPARATE, LAYOUT_ONE_LANE):
        window.signals.set_layout(group, layout)
        QApplication.processEvents()
        assert graph._plots[1] is gear_plot and len(graph._plots) == 2
        assert graph.x_range() == pytest.approx((700.0, 760.0)) and graph.cursor_time[0] == 730.0


def test_only_lanes_on_screen_get_plots_and_a_lane_caps_its_curves(app):
    from can_toolbox.canlog.workspace import YRange
    from can_toolbox.ui.graphics import MAX_CURVES_PER_LANE, GraphPanel, LanePlan
    from can_toolbox.ui.logview.signal_set import Entry
    from can_toolbox.ui.widgets import TextBinder

    graph = GraphPanel(TextBinder("en"))

    def member(number):
        ref = SignalRef(1, 0x100, "Engine", f"S{number}")
        return Entry(ref, number % 16), SignalSeries(ref, np.array([0.0, 1.0]), np.array([0.0, 1.0]))

    plans = [LanePlan(object(), (member(number),), YRange()) for number in range(40)]
    graph.show_lanes(plans)
    assert graph.lane_count() == 40 and len(graph.series) == 40  # every one is there to scroll to
    assert len(graph._plots) == graph.lane_capacity() < 20
    wide = LanePlan(object(), tuple(member(number) for number in range(MAX_CURVES_PER_LANE + 3)), YRange())
    graph.show_lanes([wide])
    assert len(graph._order[0].curves) == MAX_CURVES_PER_LANE and len(graph.series) == MAX_CURVES_PER_LANE
    graph.show_lanes([])
    assert not graph._plots and not graph.series
    graph.deleteLater()


def test_a_sparse_value_table_keeps_the_numbers(window):
    import numpy as np

    from can_toolbox.canlog.signals import SignalSeries
    from can_toolbox.ui.graphics import _table_covers

    sparse = SignalSeries(RPM, np.arange(4.0), np.array([0.0, 120.0, 340.0, 800.0]), choices={0: "Init"})
    assert not _table_covers(sparse)
    full = SignalSeries(GEAR, np.arange(3.0), np.array([0.0, 1.0, 1.0]), choices={0: "Park", 1: "Drive"})
    assert _table_covers(full)
    assert not _table_covers(SignalSeries(GEAR, np.zeros(0), np.zeros(0), choices={0: "Park"}))


def test_a_lane_of_large_numbers_gets_a_wider_axis(window):
    from can_toolbox.ui.graphics import AXIS_MIN_WIDTH

    _plot(window, RPM)
    axis = window.graph._order[0].plot.getAxis("left")
    axis.configure([("Big", "#ff0000")], "#ff0000", "#ff0000", None, extremes=(-1234567.891, 4294967295.0))
    assert axis.required_width() > AXIS_MIN_WIDTH


def test_the_rotated_name_is_painted_in_the_signals_colour(window):
    from can_toolbox.ui import theme as app_theme

    _plot(window, RPM)
    window.show()
    window.resize(900, 520)
    QApplication.processEvents()
    graph = window.graph
    view = graph._order[0]
    image = graph.grab().toImage()
    color = _curve_color(view, app_theme.current_theme())
    rect = view.plot.getAxis("left").sceneBoundingRect()
    origin = graph.canvas.viewport().mapTo(graph, graph.canvas.mapFromScene(rect.topLeft()))
    corner = graph.canvas.viewport().mapTo(graph, graph.canvas.mapFromScene(rect.bottomRight()))
    hits = 0
    for x in range(max(origin.x(), 0), min(origin.x() + 22, image.width())):  # the strip left of the numbers
        for y in range(max(origin.y(), 0), min(corner.y(), image.height())):
            pixel = QColor(image.pixel(x, y))
            if (abs(pixel.red() - color.red()) < 40 and abs(pixel.green() - color.green()) < 40
                    and abs(pixel.blue() - color.blue()) < 40):
                hits += 1
    assert hits > 20


def test_stepping_without_a_signal_says_so_for_three_seconds(window):
    graph = window.graph
    heard = []
    graph.notice.connect(heard.append)
    assert graph.jump_to_change(forward=True) is False
    assert heard == ["Select one signal in the list to step through its changes."]
    assert graph.delta_label.text() == heard[0] and graph._notice_timer.interval() == 3000
    graph._notice_timer.timeout.emit()  # three seconds later the t1/t2 text is back
    assert graph.delta_label.text() == graph._delta_text
    assert graph.step_sample(forward=True) is False
    assert heard[-1] == "Select one signal in the list to step through its samples."


def test_stepping_past_the_last_change_says_there_is_none(window):
    _plot(window, RPM)
    graph = window.graph
    heard = []
    graph.notice.connect(heard.append)
    moves = 0
    while graph.jump_to_change(forward=True) and moves < 1000:
        moves += 1
    assert heard and heard[-1] in ("No later change.", "Select one signal in the list to step through its changes.")


def _lane_graph(height, count):
    from can_toolbox.canlog.workspace import YRange
    from can_toolbox.ui.graphics import GraphPanel, LanePlan
    from can_toolbox.ui.logview.signal_set import Entry
    from can_toolbox.ui.widgets import TextBinder

    graph = GraphPanel(TextBinder("en"))
    graph.resize(900, height)
    graph.show()

    def member(number):
        ref = SignalRef(1, 0x100, "Engine", f"S{number}")
        times = np.linspace(0.0, 10.0, 50)
        return Entry(ref, number % 16), SignalSeries(ref, times, np.sin(times + number) * (number + 1) * 100)

    graph.show_lanes([LanePlan(object(), (member(number),), YRange()) for number in range(count)])
    graph.set_x_range(0.0, 10.0)
    QApplication.processEvents()
    graph.grab()
    return graph


def test_twenty_lanes_in_a_low_window_scroll_at_a_readable_height(app):
    from can_toolbox.ui.graphics import LANE_MIN_PX

    graph = _lane_graph(600, 20)
    assert graph.lane_count() == 20 and len(graph._order) == graph.lane_capacity() < 20
    assert graph.lane_scrollbar.isVisible()
    canvas = graph.canvas.mapToScene(graph.canvas.viewport().rect()).boundingRect()
    heights = []
    for view in graph._order:
        rect = view.plot.vb.sceneBoundingRect()
        assert rect.height() >= LANE_MIN_PX * 0.75  # the plot area: the lane less its axes
        assert canvas.top() - 0.5 <= rect.top() and rect.bottom() <= canvas.bottom() + 0.5
        heights.append(rect.height())
    assert max(heights) - min(heights) <= 3  # the lanes share the height evenly
    graph.deleteLater()


@pytest.mark.parametrize("count", [1, 2, 3, 6])
def test_a_few_lanes_share_the_height_evenly_and_follow_a_resize(app, count):
    graph = _lane_graph(700, count)
    canvas = graph.canvas.mapToScene(graph.canvas.viewport().rect()).boundingRect()

    def heights():
        rects = [view.plot.vb.sceneBoundingRect() for view in graph._order]
        assert all(canvas.top() - 0.5 <= rect.top() and rect.bottom() <= canvas.bottom() + 0.5 for rect in rects)
        return [rect.height() for rect in rects]

    first = heights()
    assert min(first) > 0 and max(first) - min(first) <= 2  # the time axis row does not take a lane's room
    graph.resize(900, 500)
    QApplication.processEvents()
    canvas = graph.canvas.mapToScene(graph.canvas.viewport().rect()).boundingRect()
    second = heights()
    assert max(second) - min(second) <= 2 and second[0] < first[0]
    graph.deleteLater()


def test_low_lanes_keep_their_axis_labels_apart_and_inside_the_lane(app):
    from PySide6.QtGui import QImage, QPainter

    graph = _lane_graph(600, 20)
    image = QImage(10, 10, QImage.Format.Format_ARGB32)
    painter = QPainter(image)
    try:
        rects = []
        for view in graph._order:
            axis = view.plot.getAxis("left")
            specs = axis.generateDrawSpecs(painter)
            bounds = axis.mapRectToScene(axis.mapRectFromParent(axis.geometry()))
            for rect, _flags, _text in specs[2]:
                scene = axis.mapRectToScene(rect)
                assert bounds.top() - 0.5 <= scene.top() and scene.bottom() <= bounds.bottom() + 0.5
                rects.append(scene)
    finally:
        painter.end()
    for index, first in enumerate(rects):
        for second in rects[index + 1:]:
            assert not first.intersects(second)
    graph.deleteLater()


# -- quiet lines and low lanes --------------------------------------------------------


def test_lane_separators_and_grid_are_quiet(window):
    from can_toolbox.ui import theme as app_theme

    _plot(window, RPM)
    _plot(window, GEAR)
    theme = app_theme.current_theme()
    first, second = (view.plot for view in window.graph._order)
    assert second.getAxis("top").pen().color().name() == theme.border
    assert first.getAxis("bottom").pen().style() == Qt.PenStyle.NoPen  # one line between lanes, not two
    for plot in (first, second):
        for name in ("left", "bottom"):
            assert plot.getAxis(name).tickPen().color().name() == theme.grid_line, name


@pytest.mark.parametrize("table", [None, {0: "No charging", 1: "Scc_StateMachineStatus_Initialized"}])
@pytest.mark.parametrize("height", [30, 60, 88, 600])
def test_a_lane_name_runs_up_its_own_strip_at_any_height(window, app, height, table):
    """Written level in a low lane, the name read as one sentence with the value text on the same row."""
    _plot(window, RPM)
    view = window.graph._order[0]
    axis = view.plot.getAxis("left")
    name = "Engine_speed_demand_from_the_gateway"
    axis.configure([(name, "#ff0000")], "#ff0000", "#ff0000", (table, 1.0, 0.0) if table else None,
                   extremes=(-0.25, 1.25))
    axis.setWidth(axis.required_width())
    view.plot.setYRange(-0.3, 1.3, padding=0)
    view.plot.setMinimumHeight(height)
    view.plot.setMaximumHeight(height)
    app.processEvents()
    image = window.graph.canvas.grab().toImage()  # the numbers are laid out when the axis is painted
    if height == 600:
        assert axis.name_shown == name
    else:  # the time axis shares the height: the lowest lanes have no room even for the ellipsis
        assert "\u2026" in axis.name_shown or (height < 88 and axis.name_shown == "")
        if len(axis.name_shown) >= 3:
            assert axis.name_shown.startswith(name[0]) and axis.name_shown.endswith(name[-1])
    assert "Rpm" in axis.toolTip()  # the lane's tooltip keeps the whole names
    strip = axis.name_strip
    for label in axis.number_rects:
        assert label.left() >= strip.right()
    if height < 88:
        return
    assert axis.number_rects
    # Where no label is, the name's colour stays inside the strip: nothing is written level beside the labels.
    ratio = image.devicePixelRatio()
    scene = axis.mapRectToScene(axis.mapRectFromParent(axis.geometry()))
    edge = axis.mapRectToScene(strip).right()
    labels = min(axis.mapRectToScene(label).left() for label in axis.number_rects)

    def red(left, right):
        return any(color.red() > color.green() + 60 and color.red() > color.blue() + 60
                   for x in range(int(left * ratio), int(right * ratio))
                   for y in range(int((scene.top() + 1) * ratio), int((scene.bottom() - 1) * ratio))
                   for color in [image.pixelColor(x, y)])

    assert red(scene.left(), edge)
    assert not red(edge + 1, labels - 1)


def test_the_time_label_keeps_the_text_colour(window):
    from can_toolbox.ui import theme as app_theme

    _plot(window, RPM)
    bottom = window.graph._order[0].plot.getAxis("bottom")
    assert bottom.label.toHtml().count(app_theme.current_theme().plot_fg) >= 1


# -- the grid stays behind the data ---------------------------------------------------


def _close(first: QColor, second: QColor, slack: int = 8) -> bool:
    return all(abs(a - b) <= slack for a, b in zip(first.getRgb()[:3], second.getRgb()[:3]))


@pytest.mark.parametrize("name", ["light", "dark"])
def test_the_grid_is_painted_behind_the_curves(window, app, name):
    """A step signal whose levels sit on grid lines: the grid never paints over its flat parts or its edges."""
    from can_toolbox.ui import theme as app_theme

    app_theme.configure_appearance(app, name)
    try:
        _plot(window, GEAR)  # 0 and 1, changing every 0.5 s
        graph = window.graph
        graph.set_x_range(1000.0, 1002.0)
        view = graph._order[0]
        view.plot.setYRange(-0.2, 1.2, padding=0)
        app.processEvents()
        image = graph.canvas.grab().toImage()
        ratio = image.devicePixelRatio()

        def pixel(t, value):
            point = graph.canvas.mapFromScene(view.plot.vb.mapViewToScene(QPointF(t, value)))
            return round(point.x() * ratio), round(point.y() * ratio)

        theme = app_theme.current_theme()
        grid, curve = QColor(theme.grid_line), view.curves[0].curve.opts["pen"].color()
        for level in (0, 1):
            # The flat part at this level, away from its two edges; the other level's time shows the bare grid.
            start = 1000.0 + 0.5 * level
            bare, row = pixel(start + 0.75, level)
            rows = [y for y in range(row - 2, row + 3) if _close(image.pixelColor(bare, y), grid)]
            assert rows, f"no grid line at {level}"
            left, right = pixel(start + 0.1, level)[0], pixel(start + 0.4, level)[0]
            for y in rows:
                covered = [x for x in range(left, right) if not _close(image.pixelColor(x, y), curve)]
                assert not covered, f"level {level}: the grid hides the curve at x={covered[:5]}"
        # The edge at 1000.5 s sits on a vertical grid line.
        edge, top = pixel(1000.5, 1.1)
        columns = [x for x in range(edge - 2, edge + 3) if _close(image.pixelColor(x, top), grid)]
        assert columns, "no grid line at the edge"
        low, high = pixel(1000.5, 1)[1], pixel(1000.5, 0)[1]
        for x in columns:
            covered = [y for y in range(low + 4, high - 4) if not _close(image.pixelColor(x, y), curve)]
            assert not covered, f"the grid hides the edge at y={covered[:5]}"
    finally:
        app_theme.configure_appearance(app, "light")


def test_the_wheel_over_an_axis_still_zooms_its_lane(window, app):
    """The axes sit behind the view box for the grid's sake; the mouse must still reach them."""
    _plot(window, RPM)
    view = window.graph._order[0]
    axis = view.plot.getAxis("left")
    canvas = window.graph.canvas
    before = view.plot.vb.viewRange()[1]
    at = canvas.mapFromScene(axis.mapRectToScene(axis.mapRectFromParent(axis.geometry())).center())
    event = QWheelEvent(QPointF(at), QPointF(canvas.viewport().mapToGlobal(at)), QPoint(0, 0), QPoint(0, 120),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(canvas.viewport(), event)
    app.processEvents()
    assert view.plot.vb.viewRange()[1] != pytest.approx(before)


# -- a narrow window ------------------------------------------------------------------


@pytest.mark.parametrize("name", ["light", "dark"])
def test_a_narrow_graph_keeps_the_cursor_times_and_shows_what_its_toolbar_hides(window, app, name):
    from can_toolbox.ui import theme as app_theme

    app_theme.configure_appearance(app, name)
    try:
        graph = window.graph
        window.statistics_dock.show()
        window.resize(1280, 720)
        _plot(window, RPM)
        graph.set_cursor_mode("two")
        graph.setMaximumWidth(300)  # as narrow as the docks leave it on a small screen
        app.processEvents()
        label = graph.delta_label
        assert label.isVisible() and label.height() >= label.heightForWidth(label.width())  # nothing cut off
        assert graph.rect().contains(QRect(label.mapTo(graph, QPoint(0, 0)), label.size()))
        more = graph.toolbar.findChild(QToolButton, "qt_toolbar_ext_button")
        assert more.isVisible(), "the panel is meant to be too narrow for every button here"
        assert more.width() >= 24
        image = more.grab().toImage()
        ink = QColor(app_theme.current_theme().text)
        assert any(_close(image.pixelColor(x, y), ink, 60)
                   for x in range(image.width()) for y in range(image.height())), "no visible mark on the button"
        app_theme.configure_appearance(app, "dark" if name == "light" else "light")  # without a resize
        app.processEvents()
        image = more.grab().toImage()
        ink = QColor(app_theme.current_theme().text)
        assert any(_close(image.pixelColor(x, y), ink, 60)
                   for x in range(image.width()) for y in range(image.height())), "the mark kept the old theme"
        graph.setMaximumWidth(16_777_215)
        window.resize(2200, 800)
        app.processEvents()
        assert not more.isVisible()
        assert label.mapTo(graph, QPoint(0, 0)).y() < graph.toolbar.height()  # back beside the buttons
    finally:
        app_theme.configure_appearance(app, "light")



def test_the_graph_buttons_hide_behind_the_overflow_button_before_the_readout_drops_below_them(window, app):
    from can_toolbox.ui.graphics import TOOLBAR_MIN_WIDTH

    graph = window.graph
    window.resize(2600, 800)
    _plot(window, RPM)
    graph.set_cursor_mode("two")
    app.processEvents()
    full = graph.toolbar.sizeHint().width()
    reserved = graph._readout_width()
    # Too narrow for every button beside the readout, wide enough for the first few: the buttons give way.
    graph.setMaximumWidth(reserved + max(TOOLBAR_MIN_WIDTH, full - 60))
    app.processEvents()
    assert graph.width() >= reserved + TOOLBAR_MIN_WIDTH, "the window is meant to leave the graph this much room"
    more = graph.toolbar.findChild(QToolButton, "qt_toolbar_ext_button")
    assert not graph._readout_below, "the readout went under the buttons while they could still shrink"
    assert more.isVisible() and graph.toolbar.width() < full
    # Too narrow even for that: the readout moves under the buttons.
    graph.setMaximumWidth(reserved + TOOLBAR_MIN_WIDTH - 40)
    app.processEvents()
    assert graph._readout_below
    graph.setMaximumWidth(16_777_215)


def test_the_cursor_readout_uses_the_timestamp_decimals(window):
    graph = window.graph
    _plot(window, RPM)
    graph.set_cursor(1.5)
    assert graph.time_digits() == 3 and graph.delta_label.text() == "t1 = 1.500 s"
    graph.set_time_digits(9)
    assert graph.delta_label.text() == "t1 = 1.500000000 s"


@pytest.mark.parametrize("width", [560, 760, 1100])
def test_moving_a_cursor_never_moves_the_canvas_or_wraps_the_readout(window, width):
    graph = window.graph
    _plot(window, RPM)
    window.cursors_action.trigger()
    window.setMinimumWidth(0)
    window.resize(width, 800)
    QApplication.processEvents()
    line = graph._cursors[0][0]
    label = graph.delta_label
    needed = graph._readout_width()
    assert label.wordWrap() == (needed > graph.width())  # one line whenever the panel has room for it
    wrapped = label.wordWrap()
    canvas, below, height, label_width = graph.canvas.geometry(), graph._readout_below, label.height(), label.width()
    for seconds in (1.5, 12.25, 123.125, 999.0, 1499.5, 3.0):
        line.setValue(seconds)
        graph._cursor_dragged(0, line)
        QApplication.processEvents()
        assert graph.canvas.geometry() == canvas
        assert graph._readout_below == below
        assert label.height() == height and label.width() == label_width and label.wordWrap() == wrapped
        if not wrapped:
            text_width = label.fontMetrics().horizontalAdvance(label.text())
            assert text_width + label.contentsMargins().left() + label.contentsMargins().right() <= label.width()


def test_a_saved_image_carries_the_cursor_times(window):
    graph = window.graph
    _plot(window, RPM)
    graph.set_cursor(1.5)
    plots = graph.canvas.grab().toImage()
    ratio = plots.devicePixelRatio()
    assert graph.image_caption() == "t1 = 1.500 s"
    image = graph.image()
    assert image.width() == plots.width() and image.height() > plots.height()
    background = QColor(graph._theme.plot_bg)
    band = image.copy(0, 0, image.width(), image.height() - plots.height())
    assert any(band.pixelColor(x, y) != background for x in range(band.width()) for y in range(band.height()))
    window.cursors_action.trigger()
    first, second = graph.cursor_time
    caption = graph.image_caption()
    assert caption == f"t1 = {first:.3f} s   t2 = {second:.3f} s   Δt = {second - first:.3f} s"
    graph.set_time_digits(6)
    assert graph.image_caption().startswith(f"t1 = {first:.6f} s")
    window.cursors_action.trigger()  # no cursor: the picture is the canvas as before
    assert graph.image_caption() == ""
    assert graph.image().size() == plots.size() and ratio >= 1


# -- hovering a marker ----------------------------------------------------------------------


def test_marker_value_text_names_the_marker_then_every_signal():
    from can_toolbox.ui.graphics import marker_value_text

    rpm = _series([0.0, 1.0], [10.0, 20.0], unit="rpm")
    gear = SignalSeries(GEAR, np.array([0.5]), np.array([1.0]), choices={0: "Park", 1: "Drive"})
    title = "Rpm (Engine, CAN 1) [rpm]"
    assert marker_value_text("Start", [rpm], 0.5, _tr).splitlines() == ["Start", f"{title}: 10 rpm"]
    assert marker_value_text("", [rpm, gear], 0.25, _tr).splitlines() == [
        f"{title}: 10 rpm", "Gear (Engine, CAN 1): no sample"]
    assert marker_value_text("Stop", [], 1.0, _tr) == "Stop"


def _mark(seconds, name="Start", tooltip="Start\nat 1 s"):
    from can_toolbox.ui.graph_markers import MarkerMark

    return MarkerMark(7, seconds, name, None, False, tooltip)


def test_the_marker_flag_tooltip_adds_the_values_of_the_plotted_signals(window):
    _plot(window, RPM, GEAR)
    graph = window.graph
    low, high = graph.x_range()
    seconds = int((low + high) / 2) + 0.7
    graph.set_markers([_mark(seconds)])
    bar_pos = graph._bar.mapToScene(QPointF(graph._bar._x_of(seconds), graph._bar.boundingRect().height() / 2))
    tip = graph._marker_tip_at(bar_pos)
    assert tip is not None and tip.startswith("Start\nat 1 s")
    assert "Rpm (Engine, CAN 1) [rpm]: " in tip and "Gear (Engine, CAN 1): " in tip


def test_resting_near_a_marker_line_shows_its_name_and_the_lane_values(window):
    _plot(window, RPM, GEAR)
    graph = window.graph
    low, high = graph.x_range()
    seconds = int((low + high) / 2) + 0.7
    graph.set_cursor(low + 2.0)  # out of the way: t1 starts at the end of the log
    graph.set_markers([_mark(seconds, "Start")])
    rpm_view, gear_view = graph._order
    _rest(graph, _cursor_pos(rpm_view, seconds, 3))
    index = int(round((seconds - 0.2) / 0.5))
    assert graph.cursor_label.isVisible()
    assert graph.cursor_label_text().splitlines() == ["Start", f"Rpm (Engine, CAN 1) [rpm]: {1984 + (index % 256) / 4:g} rpm"]
    _rest(graph, _cursor_pos(gear_view, seconds, -3))
    assert graph.cursor_label_text().splitlines()[0] == "Start"
    assert graph.cursor_label_text().splitlines()[1].startswith("Gear (Engine, CAN 1): ")
    _rest(graph, _cursor_pos(rpm_view, seconds, 60))  # away from the line
    assert not graph.cursor_label.isVisible()
    # a cursor on the same spot wins: its label has no marker name
    graph.set_cursor(seconds)
    _rest(graph, _cursor_pos(rpm_view, seconds, 2))
    assert graph.cursor_label_text().splitlines()[0] == "Rpm (Engine, CAN 1) [rpm]"


def test_2_cursors_works_after_go_to_switched_cursor_back_on(window):
    _plot(window, RPM)
    graph = window.graph
    window.cursor_action.trigger()  # Cursor off: no cursor
    assert graph.cursor_mode() == "none"
    graph.go_to(300.0)  # a trace double-click, a marker or Go to Time brings t1 back
    assert graph.cursor_mode() == "one" and window.cursor_action.isChecked()
    window.cursors_action.trigger()
    assert graph.cursor_mode() == "two"
    assert window.cursors_action.isChecked() and not window.cursor_action.isChecked()
    window.cursor_action.trigger()
    assert graph.cursor_mode() == "one" and not window.cursors_action.isChecked()


def test_the_readout_has_room_for_a_cursor_in_the_padding_past_the_log(window):
    _plot(window, RPM)
    graph = window.graph
    graph.set_x_range(-5.0, 99999.0)  # a wide view: times of five digits
    narrow = graph._readout_width()
    graph.set_time_bounds(10.0)
    graph.set_cursor(10.05)
    assert graph._readout_width() >= narrow - 40  # sized from the view as well as the log
    assert graph.delta_label.fontMetrics().horizontalAdvance(graph.delta_label.text()) <= graph.delta_label.width()
