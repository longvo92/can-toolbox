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


def _dock(window, dock, area=None):
    """Put a floating panel into the main window, as a user dragging it there would."""
    window.open_panel(dock)
    dock.setFloating(False)
    if area is not None:
        window.addDockWidget(area, dock)
    _pump()


def test_the_main_window_shows_the_trace_and_every_other_panel_floats_hidden(tmp_path):
    from PySide6.QtWidgets import QDockWidget

    window = _open(tmp_path / "s.ini")
    left, right = Qt.DockWidgetArea.LeftDockWidgetArea, Qt.DockWidgetArea.RightDockWidgetArea
    assert window.dockWidgetArea(window.trace_dock) == left and window.trace_dock.isVisible()
    assert window.trace_dock.widget() is window.trace_panel and window.trace_dock.windowTitle() == "Trace"
    assert not window.trace_dock.isFloating() and window.trace_action in window.view_menu.actions()
    assert window.trace_dock.width() > window.width() * 0.3  # a share of the window, not a sliver
    assert set(window.panel_docks) == {window.logs_dock, window.dbc_dock, window.markers_dock,
                                       window.statistics_dock, window.info_dock, window.browser_dock}
    for dock in window.panel_docks:
        assert dock.isHidden() and dock.isFloating(), dock.objectName()
    for dock in window.findChildren(QDockWidget):
        assert dock.allowedAreas() == left | right, dock.objectName()
        assert not dock.isAreaAllowed(Qt.DockWidgetArea.BottomDockWidgetArea)
        assert not dock.isAreaAllowed(Qt.DockWidgetArea.TopDockWidgetArea)
    window.close()


def test_a_panel_opens_floating_inside_the_screen_and_can_be_docked(tmp_path):
    window = _open(tmp_path / "s.ini")
    right = Qt.DockWidgetArea.RightDockWidgetArea
    screen = window.screen().availableGeometry()
    for dock in window.panel_docks:
        window.open_panel(dock)
        _pump()
        assert dock.isVisible() and dock.isFloating() and dock.isWindow(), dock.objectName()
        assert screen.contains(dock.frameGeometry().topLeft()), dock.objectName()
    window.statistics_dock.setFloating(False)
    window.addDockWidget(right, window.statistics_dock)
    _pump()
    assert not window.statistics_dock.isFloating() and window.dockWidgetArea(window.statistics_dock) == right
    window.close()


def test_every_panel_has_a_view_menu_toggle_and_the_menus_keys(tmp_path):
    window = _open(tmp_path / "s.ini")
    entries = {action.text(): action for action in window.view_menu.actions()}
    for name in ("Trace", "Logs", "Markers", "DBC Files", "Statistics", "Log Info", "Signal Browser"):
        assert name in entries, name
    entries["Statistics"].trigger()
    _pump()
    assert window.statistics_dock.isVisible() and entries["Statistics"].isChecked()
    assert window.find_action in window.statistics_dock.actions()  # Ctrl+F also works from a floating panel
    window.close()


def test_a_layout_saved_by_an_older_version_is_dropped_once(tmp_path):
    window = _open(tmp_path / "old.ini")
    old_state = window.saveState(6)  # 6: the trace was a window of its own
    window.close()
    window = _open(tmp_path / "s.ini", state=old_state)
    assert not window._restored_layout
    window.close()
    window = _open(tmp_path / "s.ini")
    assert window._restored_layout
    window.close()


def test_the_obsolete_window_settings_are_removed(tmp_path):
    from can_toolbox.ui.settings_dialog import migrate_tool_settings

    settings = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    for key in ("tools/trace/geometry", "tools/signals/geometry", "logview/trace/visible"):
        settings.setValue(key, "x")
    migrate_tool_settings(settings)
    assert not any(settings.contains(key) for key in
                   ("tools/trace/geometry", "tools/signals/geometry", "logview/trace/visible"))


def test_a_hidden_trace_stays_hidden(tmp_path):
    window = _open(tmp_path / "s.ini")
    window.trace_action.trigger()
    _pump()
    assert not window.trace_dock.isVisible()
    window.close()
    window = _open(tmp_path / "s.ini")
    assert not window.trace_dock.isVisible() and not window.trace_action.isChecked()
    window.trace_action.trigger()
    window.close()
    window = _open(tmp_path / "s.ini")
    assert window.trace_dock.isVisible()
    window.close()


def test_a_small_window_collapses_the_docked_panels_but_never_the_trace(tmp_path):
    window = _open(tmp_path / "s.ini")
    left = Qt.DockWidgetArea.LeftDockWidgetArea
    _dock(window, window.statistics_dock, Qt.DockWidgetArea.RightDockWidgetArea)
    _dock(window, window.logs_dock, left)
    window.open_panel(window.dbc_dock)  # stays floating: a small window leaves it alone
    _resize(window, 1000)
    assert window.logs_dock.isHidden() and window.statistics_dock.isHidden()
    assert window.dbc_dock.isVisible() and window.trace_dock.isVisible()
    _resize(window, 1600)
    assert not window.logs_dock.isHidden() and not window.statistics_dock.isHidden()
    assert window.info_dock.isHidden()
    _resize(window, 1000)
    window.logs_dock.show()
    _resize(window, 1100)
    assert not window.logs_dock.isHidden()
    window.close()


def test_a_dock_closed_by_hand_while_narrow_stays_closed(tmp_path):
    window = _open(tmp_path / "s.ini")
    _dock(window, window.logs_dock, Qt.DockWidgetArea.LeftDockWidgetArea)
    _dock(window, window.markers_dock, Qt.DockWidgetArea.RightDockWidgetArea)
    _resize(window, 1000)
    toggle = window.logs_dock.toggleViewAction()
    toggle.trigger()
    toggle.trigger()
    _pump()
    assert window.logs_dock.isHidden()
    _resize(window, 1600)
    assert window.logs_dock.isHidden() and not window.markers_dock.isHidden()
    window.close()


def test_log_info_comes_up_after_every_load_without_taking_the_focus(tmp_path):
    window = _open(tmp_path / "s.ini")
    window.activateWindow()
    dock = window.info_dock
    assert dock.isHidden()
    window.show_log_info()
    _pump()
    assert dock.isVisible() and dock.isFloating()
    assert dock.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    window.show_log_info()  # already open: nothing changes
    dock.close()  # its x
    _pump()
    assert dock.isHidden()
    window.show_log_info()  # the next load brings it back
    _pump()
    assert dock.isVisible()
    window.close()


def test_a_saved_layout_brings_back_what_the_user_docked_and_floated(tmp_path):
    window = _open(tmp_path / "s.ini")
    _dock(window, window.statistics_dock, Qt.DockWidgetArea.RightDockWidgetArea)
    window.open_panel(window.markers_dock)
    _pump()
    window.close()
    window = _open(tmp_path / "s.ini")
    assert window._restored_layout
    assert not window.statistics_dock.isFloating() and not window.statistics_dock.isHidden()
    assert window.dockWidgetArea(window.statistics_dock) == Qt.DockWidgetArea.RightDockWidgetArea
    assert window.markers_dock.isFloating() and window.markers_dock.property("placed")
    window.open_panel(window.markers_dock)
    _pump()
    assert window.markers_dock.isVisible() and window.markers_dock.isFloating()  # opened where Qt restored it
    window.close()


def test_log_info_comes_after_a_load_and_not_after_a_rebuild_of_open_logs():
    import inspect

    from can_toolbox.ui.logview.source_control import SourceController

    # Ticking a source or changing a DBC rebuilds the merged view: that is no load, and Log Info stays closed.
    assert "show_log_info" not in inspect.getsource(SourceController.on_built)
    assert "show_log_info" in inspect.getsource(SourceController.on_loaded)


def test_log_info_comes_up_in_the_middle_of_the_main_window(tmp_path):
    window = _open(tmp_path / "s.ini")
    window.resize(700, 500)  # inside the offscreen screen, which clamps a panel that would leave it
    window.move(40, 40)
    _pump()
    window.show_log_info()
    _pump()
    dock = window.info_dock
    assert dock.isFloating() and not dock.isHidden()
    x, y = _centre_off(window, dock)
    assert x <= 12 and y <= 12
    window.close()


def test_the_palette_and_new_graphics_are_not_in_the_view_menu_but_keep_their_shortcuts(tmp_path):
    window = _open(tmp_path / "s.ini")
    menu = window.view_menu.actions()
    assert window.palette_action not in menu and window.new_graphics_action not in menu
    assert window.palette_action in window.actions() and window.new_graphics_action in window.actions()
    assert window.palette_action.shortcut().toString() == "Ctrl+K"
    assert window.new_graphics_action.shortcut().toString() == "Ctrl+T"
    before = len(window.pages.pages)
    window.new_graphics_action.trigger()
    assert len(window.pages.pages) == before + 1
    window.close()


def _centre_off(window, dock):
    """How far ``dock`` is from the middle of the window, kept inside the screen: a wide panel on the small
    offscreen screen stops at its edge."""
    screen = window.screen().availableGeometry()
    frame, size = window.frameGeometry(), dock.size()
    left = min(max(frame.left() + (frame.width() - size.width()) // 2, screen.left()),
               max(screen.right() - size.width(), screen.left()))
    top = min(max(frame.top() + (frame.height() - size.height()) // 2, screen.top()),
              max(screen.bottom() - size.height(), screen.top()))
    return abs(dock.pos().x() - left), abs(dock.pos().y() - top)


def _small(window):
    window.resize(700, 500)  # inside the offscreen screen, which clamps a panel that would leave it
    window.move(40, 40)
    _pump()


def test_a_panel_opened_from_the_view_menu_comes_up_in_the_middle_of_the_window(tmp_path):
    window = _open(tmp_path / "s.ini")
    _small(window)
    window.open_panel(window.markers_dock)
    _pump()
    x, y = _centre_off(window, window.markers_dock)
    assert x <= 12 and y <= 12
    window.close()


def test_the_trace_floated_with_its_button_comes_up_in_the_middle_of_the_window(tmp_path):
    window = _open(tmp_path / "s.ini")
    _small(window)
    window.trace_dock.setFloating(True)
    _pump()
    x, y = _centre_off(window, window.trace_dock)
    assert x <= 12 and y <= 12
    window.close()


def test_a_floating_trace_comes_back_where_it_was_left(tmp_path):
    window = _open(tmp_path / "s.ini")
    _small(window)
    window.trace_dock.setFloating(True)
    _pump()
    window.trace_dock.resize(520, 300)
    window.trace_dock.move(60, 80)
    _pump()
    left, size = window.trace_dock.pos(), window.trace_dock.size()
    window.close()
    window = _open(tmp_path / "s.ini")
    _pump()
    assert window.trace_dock.isFloating()
    assert window.trace_dock.size() == size and window.trace_dock.pos() == left  # not resized or centred again
    window.close()
