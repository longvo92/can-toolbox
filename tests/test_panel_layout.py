"""Where the panels live, and what a small window does with them."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
from PySide6.QtCore import QSettings, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from can_toolbox.ui.logview.window import LogViewerWindow  # noqa: E402

pytestmark = pytest.mark.gui


def _open(path, width=1600, state=None):
    QApplication.instance() or QApplication([])
    settings = QSettings(str(path), QSettings.Format.IniFormat)
    if state is not None:
        settings.setValue("window/state", state)
    window = LogViewerWindow(settings)
    window.resize(width, 900)
    window.show()
    _pump()
    return window


def _pump():
    for _ in range(3):
        QApplication.processEvents()


def _resize(window, width):
    window.resize(width, 900)
    _pump()


def test_panels_do_not_cover_the_trace(tmp_path):
    window = _open(tmp_path / "s.ini")
    left, bottom = Qt.DockWidgetArea.LeftDockWidgetArea, Qt.DockWidgetArea.BottomDockWidgetArea
    assert window.dockWidgetArea(window.logs_dock) == left == window.dockWidgetArea(window.dbc_dock)
    assert not window.logs_dock.isHidden() and not window.dbc_dock.isHidden()
    for dock in window.panel_docks:
        assert dock.isHidden()
        window.open_panel(dock)
        _pump()
        assert not dock.isFloating() and window.dockWidgetArea(dock) == bottom
        assert window.trace_dock.isVisible() and window.trace_dock.width() > 0
    assert set(window.tabifiedDockWidgets(window.statistics_dock)) >= {window.info_dock, window.markers_dock}
    assert window.trace_dock not in window.tabifiedDockWidgets(window.statistics_dock)
    window.close()


def test_a_layout_saved_by_an_older_version_is_dropped_once(tmp_path):
    window = _open(tmp_path / "old.ini")
    old_state = window.saveState(4)
    window.close()
    window = _open(tmp_path / "s.ini", state=old_state)
    assert not window._restored_layout
    window.close()
    window = _open(tmp_path / "s.ini")
    assert window._restored_layout
    window.close()


def test_a_hidden_trace_stays_hidden_and_the_graph_takes_its_room(tmp_path):
    window = _open(tmp_path / "s.ini")
    before = window.centralWidget().height()
    window.trace_dock.toggleViewAction().trigger()
    _pump()
    assert window.centralWidget().height() > before
    window.close()
    window = _open(tmp_path / "s.ini")
    assert window.trace_dock.isHidden()
    window.close()


def test_a_small_window_collapses_the_side_docks_and_brings_them_back(tmp_path):
    window = _open(tmp_path / "s.ini")
    window.open_panel(window.statistics_dock)
    _resize(window, 1000)
    assert window.logs_dock.isHidden() and window.dbc_dock.isHidden() and window.statistics_dock.isHidden()
    assert not window.trace_dock.isHidden()
    _resize(window, 1600)
    assert not any(d.isHidden() for d in (window.logs_dock, window.dbc_dock, window.statistics_dock))
    assert window.info_dock.isHidden()
    _resize(window, 1000)
    window.logs_dock.show()
    _resize(window, 1100)
    assert not window.logs_dock.isHidden()
    window.close()
    window = _open(tmp_path / "s.ini", width=1600)
    assert not window.dbc_dock.isHidden() and not window.statistics_dock.isHidden()
    window.close()


def test_a_first_show_in_a_narrow_window_folds_the_left_column(tmp_path):
    window = _open(tmp_path / "s.ini", width=1000)
    assert window.logs_dock.isHidden() and window.dbc_dock.isHidden()
    window.close()


def test_a_dock_closed_by_hand_while_narrow_stays_closed(tmp_path):
    window = _open(tmp_path / "s.ini")
    _resize(window, 1000)
    toggle = window.logs_dock.toggleViewAction()
    toggle.trigger()
    toggle.trigger()
    _pump()
    assert window.logs_dock.isHidden()
    _resize(window, 1600)
    assert window.logs_dock.isHidden() and not window.dbc_dock.isHidden()
    window.close()


def test_log_notes_do_not_take_the_front_from_statistics(tmp_path):
    window = _open(tmp_path / "s.ini")
    window.open_panel(window.statistics_dock)
    _pump()
    window._show_log_notes()
    _pump()
    assert not window.info_dock.isHidden()
    assert not window.statistics_tabs.visibleRegion().isEmpty()
    window.close()
