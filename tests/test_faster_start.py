"""From an empty window to a plotted signal without opening a menu."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from tests.test_logview_window import (  # noqa: E402,F401  (fixtures)
    _load,
    app,
    legacy,
    log_files,
    settings,
    wait_until,
    window,
)
from tests.test_trace_model import double_click  # noqa: E402

pytestmark = pytest.mark.gui


def test_the_toolbar_and_the_next_step_button_lead_to_a_plot(window, log_files, monkeypatch):  # noqa: F811
    asked = []
    monkeypatch.setattr(window, "_choose_log", lambda: asked.append("log"))
    monkeypatch.setattr(window, "_add_dbc_dialog", lambda channel: asked.append("dbc"))
    window.graph.next_button.click()
    assert asked == ["log"] and window.graph.next_button.text() == "Open Log…"
    assert [action.iconText() for action in window.main_toolbar.actions() if action.iconText()][:4] == [
        "Open Log", "Add DBC", "Add Signals", "Export"]
    assert window.measure_button.defaultAction() is window.start_action

    _load(window, log_files[0])
    assert window.dbc_assignments and window.graph.next_button.text() == "Add Signals…"
    model = window.model
    model.expand(0)
    index = model.index(1, 0)
    assert model.locate(index)[1] >= 0
    window.trace.signal_activated.emit(index)
    assert [series.ref.signal for series in window.graph.series] == [model.signals_at(0)[0].name]
    assert model.is_expanded(0)


def test_without_a_dbc_the_next_step_is_to_add_one(window, log_files):  # noqa: F811
    window.dbc_assignments = []
    window.open_log(str(log_files[0]))
    wait_until(lambda: not window.is_busy() and window.view is not None)
    assert window.graph.next_button.text() == "Add DBC…"


def test_recent_workspaces_are_listed_newest_first(window, log_files, tmp_path):  # noqa: F811
    _load(window, log_files[0])
    first, second = tmp_path / "one.cantoolbox.json", tmp_path / "two.cantoolbox.json"
    assert window.save_workspace(first) and window.save_workspace(second)
    names = [action.text() for action in window.recent_workspaces_menu.actions()]
    assert names == [second.name, first.name]
    window.recent_workspaces_menu.actions()[1].trigger()
    wait_until(lambda: not window.is_busy() and window.view is not None)
    assert window.recent_workspaces_menu.actions()[0].text() == first.name
    first.unlink()
    window._fill_recent_workspaces()
    assert [action.text() for action in window.recent_workspaces_menu.actions()] == [second.name]


def test_the_graph_keeps_two_lanes_on_a_small_screen(window, log_files):  # noqa: F811
    window.resize(1280, 720)
    window.show()
    _load(window, log_files[0])
    model = window.model
    model.expand(0)
    window.trace.signal_activated.emit(model.index(1, 0))
    QApplication.processEvents()
    assert window.graph.scroll.height() >= 160


def test_a_real_double_click_plots_a_signal_row_and_toggles_a_frame_row(window, log_files):  # noqa: F811
    window.show()
    _load(window, log_files[0])
    model, trace = window.model, window.trace
    QApplication.processEvents()

    def cell(row):
        return QPoint(trace.columnViewportPosition(3) + 20, trace.visualRect(model.index(row, 3)).center().y())

    double_click(trace, cell(0))
    assert model.is_expanded(0)
    double_click(trace, cell(1))
    assert model.is_expanded(0) and len(window.signals.entries()) == 1
