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


def test_panels_sit_left_and_right_and_never_below_the_graph(tmp_path):
    from PySide6.QtWidgets import QDockWidget

    window = _open(tmp_path / "s.ini")
    left, right = Qt.DockWidgetArea.LeftDockWidgetArea, Qt.DockWidgetArea.RightDockWidgetArea
    assert window.dockWidgetArea(window.logs_dock) == left == window.dockWidgetArea(window.dbc_dock)
    assert not window.logs_dock.isHidden() and not window.dbc_dock.isHidden()
    for dock in window.panel_docks:
        assert dock.isHidden()
        window.open_panel(dock)
        _pump()
        assert not dock.isFloating() and window.dockWidgetArea(dock) == right
    assert set(window.tabifiedDockWidgets(window.statistics_dock)) >= {window.info_dock, window.markers_dock}
    for dock in window.findChildren(QDockWidget):
        assert dock.allowedAreas() == left | right, dock.objectName()
        assert dock.isAreaAllowed(right) and not dock.isAreaAllowed(Qt.DockWidgetArea.BottomDockWidgetArea)
        assert not dock.isAreaAllowed(Qt.DockWidgetArea.TopDockWidgetArea)
        assert window.dockWidgetArea(dock) in (left, right)
    # The trace is a window of its own, shown from the start.
    assert window.trace_window.isVisible() and window.trace_window.isWindow()
    assert window.trace_panel not in [dock.widget() for dock in window.findChildren(QDockWidget)]
    window.close()
    assert not window.trace_window.isVisible()  # closing the viewer closes its trace


def test_a_layout_saved_by_an_older_version_is_dropped_once(tmp_path):
    window = _open(tmp_path / "old.ini")
    old_state = window.saveState(5)  # 5: the trace was a dock below the graph
    window.close()
    window = _open(tmp_path / "s.ini", state=old_state)
    assert not window._restored_layout
    window.close()
    window = _open(tmp_path / "s.ini")
    assert window._restored_layout
    window.close()


def test_a_hidden_trace_stays_hidden(tmp_path):
    window = _open(tmp_path / "s.ini")
    window.trace_action.trigger()
    _pump()
    assert not window.trace_window.isVisible()
    window.close()
    window = _open(tmp_path / "s.ini")
    assert not window.trace_window.isVisible() and not window.trace_action.isChecked()
    window.trace_action.trigger()
    window.close()
    window = _open(tmp_path / "s.ini")
    assert window.trace_window.isVisible()
    window.close()


def test_a_small_window_collapses_the_side_docks_and_brings_them_back(tmp_path):
    window = _open(tmp_path / "s.ini")
    window.open_panel(window.statistics_dock)
    _resize(window, 1000)
    assert window.logs_dock.isHidden() and window.dbc_dock.isHidden() and window.statistics_dock.isHidden()
    assert window.trace_window.isVisible()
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
