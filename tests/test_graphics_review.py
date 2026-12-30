"""Regressions from the cross-review of Graphics v2: filtered bulk commands, recycled lanes, Stop with plots,
the Export summary of a large log and the search left over by another workspace."""
# ruff: noqa: F811 - the window fixtures are imported from test_logview_window and requested by name

from __future__ import annotations

import gc
import json
import sys
import threading
import time
import weakref

import numpy as np
import pytest

pytest.importorskip("PySide6.QtCore")
can = pytest.importorskip("can")

from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from can_toolbox.canlog import export  # noqa: E402
from can_toolbox.canlog.live import HardwareChannel, HardwareConfig  # noqa: E402
from tests import graphics_fixture as fixture  # noqa: E402
from tests.test_logview_window import (  # noqa: E402, F401 - fixtures
    MainWindow,
    _load,
    app,
    legacy,
    settings,
    wait_until,
)

pytestmark = pytest.mark.gui


@pytest.fixture
def window(app, settings, legacy, tmp_path):
    blf, dbc = fixture.write(tmp_path)
    settings.setValue("logview/dbc_assignments", json.dumps([[str(dbc), 0]]))
    viewer = MainWindow(settings, legacy=legacy)
    viewer.resize(1366, 728)
    viewer.show()
    _load(viewer, blf)
    yield viewer
    viewer.wait_for_workers()
    viewer.close()
    viewer.deleteLater()
    app.processEvents()


@pytest.fixture
def slot_errors(monkeypatch):
    """What a Qt slot raised: PySide prints it and goes on, so a test has to ask."""
    errors: list = []
    monkeypatch.setattr(sys, "excepthook", lambda kind, value, _trace: errors.append(f"{kind.__name__}: {value}"))
    return errors


def _settle(window):
    wait_until(lambda: not window.is_decoding())
    QApplication.processEvents()


def _add_groups(window, groups):
    with window.signals.batch():
        for group in groups:
            window.signals.add_message(group, [fixture.ref(group, n) for n in range(fixture.SIGNALS_PER_GROUP)])
    _settle(window)


def _names(signals) -> list[str]:
    return [entry.ref.signal for entry in signals.entries()]


# -- a search hides rows: commands leave them alone -----------------------------------


def _filtered_select_all(window):
    """Two ten-signal groups searched down to one signal of each, then Ctrl+A."""
    _add_groups(window, ("Powertrain", "Battery"))
    panel = window.signal_panel
    panel.search.setText("_07")
    panel.view.selectAll()
    assert [group.name for group in panel.selected_groups()] == ["Powertrain", "Battery"]
    return panel


def test_moving_a_filtered_selection_takes_only_the_rows_shown(window):
    panel = _filtered_select_all(window)
    source = window.pages.current
    panel.transfer_requested.emit(None, True)
    target = window.pages.pages[-1]
    assert _names(target.signals) == ["Powertrain_07", "Battery_07"]
    assert len(source.signals) == 18 and not {"Powertrain_07", "Battery_07"} & set(_names(source.signals))


@pytest.mark.parametrize("how", ["key", "action", "menu"])
def test_deleting_a_filtered_selection_keeps_the_hidden_signals(window, monkeypatch, how):
    panel = _filtered_select_all(window)
    if how == "key":
        panel.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Delete, Qt.KeyboardModifier.NoModifier))
    elif how == "action":
        window._remove_selected_signals()
    else:
        monkeypatch.setattr(panel, "_exec_menu",
                            lambda menu, _at: next(a for a in menu.actions() if a.text() == "Delete"))
        panel._show_menu(panel.view.rect().center())
    assert len(window.signals) == 18 and [group.name for group in window.signals.groups] == ["Powertrain", "Battery"]
    assert not {"Powertrain_07", "Battery_07"} & set(_names(window.signals))


def test_a_selected_group_row_stands_for_its_matching_signals(window):
    _add_groups(window, ("Powertrain", "Battery"))
    panel = window.signal_panel
    panel.search.setText("_07")
    panel.select_groups(window.signals.groups[:1])
    entries, groups = panel.bulk_selection()
    assert [entry.ref.signal for entry in entries] == ["Powertrain_07"] and not groups
    panel.search.setText("battery")  # the group's own name matches: all of it is shown, so it goes as a group
    panel.select_groups(window.signals.groups[1:])
    entries, groups = panel.bulk_selection()
    assert not entries and groups == window.signals.groups[1:]


# -- recycled plots ----------------------------------------------------------------------


def test_unticking_the_bottom_lane_keeps_every_planned_plot_on_the_canvas(window):
    _add_groups(window, ("Powertrain",))
    graph = window.graph
    capacity = graph.lane_capacity()
    assert 1 < capacity < graph.lane_count()
    bottom = graph._order[-1].owner
    window.signals.set_visible(bottom, False)
    QApplication.processEvents()
    assert len(graph._order) == capacity
    assert all(view.plot in graph.canvas.ci.items for view in graph._order)


# -- Stop with signals plotted --------------------------------------------------------------


def test_stop_with_plotted_signals_raises_nothing(app, settings, legacy, tmp_path, monkeypatch, slot_errors):
    monkeypatch.setenv("CAN_TOOLBOX_VIRTUAL_BUS", "1")
    blf, dbc = fixture.write(tmp_path)
    settings.setValue("logview/dbc_assignments", json.dumps([[str(dbc), 0]]))
    viewer = MainWindow(settings, legacy=legacy)
    name = f"review-{tmp_path.name}"
    viewer.set_hardware(HardwareConfig((HardwareChannel(1, "virtual", name, bitrate=500_000),)),
                        str(tmp_path / "captures"))
    sender = can.Bus(interface="virtual", channel=name)
    try:
        viewer.show()
        _load(viewer, blf)
        _add_groups(viewer, ("Powertrain", "Battery", "Thermal"))
        viewer.start_measurement()
        assert viewer.is_online()
        sender.send(can.Message(arbitration_id=0x100, is_extended_id=False, data=bytes(8)))
        deadline = time.monotonic() + 10
        while not len(viewer.view.frames) and time.monotonic() < deadline:
            QApplication.processEvents()
            time.sleep(0.01)
        viewer.stop_measurement()
        wait_until(lambda: not viewer.is_busy())
        QApplication.processEvents()
        assert not slot_errors
        assert viewer.signals.limit is None and viewer.logs.live is None
    finally:
        sender.shutdown()
        if viewer.is_online():
            viewer.stop_measurement()
        viewer.wait_for_workers()
        viewer.close()
        viewer.deleteLater()


# -- the Export summary ------------------------------------------------------------------


def _export_dialog(window, tmp_path, **options):
    from can_toolbox.ui.logview.export_dialog import ExportDialog

    view = window.view
    return ExportDialog(window, window._binder, settings=window._settings, duration=60.0, cursors=None,
                        filtered_count=len(view.rows), total_count=len(view.order), folder=str(tmp_path),
                        base_name="cut", view=view, **options)


@pytest.mark.parametrize("filtered", [False, True])
@pytest.mark.parametrize("bounds", [(None, None), (0.0, 0.1), (0.1, 0.1), (19.95, 30.0), (-5.0, 1e300),
                                    (70.0, 80.0), (30.0, None), (None, 20.0)])
def test_the_bisected_cut_is_the_cut_a_scan_finds(window, filtered, bounds):
    from can_toolbox.canlog.view import FrameFilter

    view = window.view
    view.apply(FrameFilter())
    if filtered:
        view.rows = view.order[::3]
        view.row_times = view.frames.time_ns[view.rows]
    start, end = bounds
    rows = view.rows if filtered else view.order
    seconds = (view.frames.time_ns[rows] - view.origin_ns) / 1e9
    wanted = rows[(seconds >= (-np.inf if start is None else start) - 1e-10)
                  & (seconds <= (np.inf if end is None else end) + 1e-10)]
    request = export.ExportRequest(start_s=start, end_s=end, filtered=filtered)
    assert np.array_equal(export.select_rows(view, request), wanted)


def test_a_large_cut_is_counted_by_a_worker_and_a_stale_count_is_not_shown(window, tmp_path, monkeypatch):
    from can_toolbox.ui.logview import export_dialog

    monkeypatch.setattr(export_dialog, "COUNT_INLINE_FRAMES", 0)
    gate, calls = threading.Event(), []
    count = export.channel_counts

    def slow(channel, rows):
        calls.append(len(rows))
        assert gate.wait(10)
        return count(channel, rows)

    monkeypatch.setattr(export, "channel_counts", slow)
    window.view.frames.channel[window.view.order[-5:]] = 0  # the last frames name no channel
    dialog = _export_dialog(window, tmp_path)
    try:
        assert "counting channels" in dialog.summary_label.text() and "CAN" not in dialog.summary_label.text()
        dialog.custom.setChecked(True)
        for text in ("1", "2", "3"):  # typed while the first count still runs
            dialog.end_input.setText(text)
        assert len(calls) <= 1 and "counting channels" in dialog.summary_label.text()
        gate.set()
        wait_until(lambda: "CAN 1" in dialog.summary_label.text())
        assert len(calls) == 2 and "unknown channel" not in dialog.summary_label.text()  # only 0 - 3 s
        dialog.whole.setChecked(True)
        wait_until(lambda: "5 frames on unknown channel" in dialog.summary_label.text())
        assert "CAN 0" not in dialog.summary_label.text()
    finally:
        gate.set()
        dialog.done(0)
        dialog.deleteLater()


def test_the_export_window_closes_while_it_is_still_counting(window, tmp_path, monkeypatch, slot_errors):
    from can_toolbox.ui.logview import export_dialog

    monkeypatch.setattr(export_dialog, "COUNT_INLINE_FRAMES", 0)
    count = export.channel_counts

    gate = threading.Event()
    workers = []

    def slow(channel, rows):
        assert gate.wait(5)
        return count(channel, rows)

    monkeypatch.setattr(export, "channel_counts", slow)
    try:
        for close in (lambda dialog: dialog.done(0), lambda _dialog: None):  # closed, or just thrown away
            dialog = _export_dialog(window, tmp_path)
            workers.append(weakref.ref(dialog._counter))
            close(dialog)
            assert workers[-1]().isRunning()
            dialog.deleteLater()
            QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            del dialog
    finally:
        gate.set()
    wait_until(lambda: not export_dialog._COUNTING)
    gc.collect()
    assert all(worker() is None for worker in workers)
    assert not slot_errors


def test_a_count_that_fails_is_said(window, tmp_path, monkeypatch):
    from can_toolbox.ui.logview import export_dialog

    monkeypatch.setattr(export_dialog, "COUNT_INLINE_FRAMES", 0)

    def broken(_channel, _rows):
        raise MemoryError("no room")

    monkeypatch.setattr(export, "channel_counts", broken)
    dialog = _export_dialog(window, tmp_path)
    try:
        wait_until(lambda: "channels not counted: no room" in dialog.summary_label.text())
    finally:
        dialog.done(0)
        dialog.deleteLater()


# -- another workspace ------------------------------------------------------------------------


def test_a_new_workspace_starts_without_the_old_search(window):
    _add_groups(window, ("Powertrain",))
    panel = window.signal_panel
    panel.search.setText("nothing like it")
    assert not panel.matching_entries()
    window.pages.reset()
    assert panel.search.text() == "" and panel.match_label.isHidden()
    assert len(panel.matching_entries()) == 10
