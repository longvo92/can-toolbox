"""The float and Dock controls of the panels."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
from PySide6.QtCore import QPoint, QSettings, Qt  # noqa: E402
from PySide6.QtGui import QKeySequence  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QToolButton  # noqa: E402

from can_toolbox.ui.logview.window import LogViewerWindow  # noqa: E402

pytestmark = pytest.mark.gui


def _pump():
    for _ in range(4):  # the title bars follow on a later pass of the event loop
        QApplication.processEvents()


def _open(path, language="en"):
    QApplication.instance() or QApplication([])
    settings = QSettings(str(path), QSettings.Format.IniFormat)
    window = LogViewerWindow(settings)
    window.resize(1600, 900)
    window.show()
    if language != "en":
        window.set_gui_language(language)
    _pump()
    return window


@pytest.fixture()
def window(tmp_path):
    window = _open(tmp_path / "s.ini")
    yield window
    window.close()


def _buttons(dock, name):
    return [button for button in dock.findChildren(QToolButton, name) if button.isVisible()]


def _float_button(dock):
    found = _buttons(dock, "dockFloatButton")
    assert len(found) == 1, (dock.objectName(), found)
    return found[0]


def _docked(window, dock):
    window.open_panel(dock)
    dock.setFloating(False)
    _pump()


def _all(window):
    return (window.trace_dock, *window.panel_docks)


def _check_docked_control(dock):
    button = _float_button(dock)
    assert button.width() >= 24 and button.height() >= 24, dock.objectName()
    assert button.toolTip() == "Float panel (Ctrl+Shift+D)" and button.accessibleName() == "Float panel"
    assert not button.icon().isNull() and button.focusPolicy() & Qt.FocusPolicy.TabFocus
    assert button.mapTo(dock, QPoint(button.width(), 0)).x() > dock.width() / 2  # on the right
    assert button.mapTo(dock, QPoint(0, 0)).y() < 16  # at the top


def test_every_docked_panel_shows_one_float_button_that_floats_it(window):
    for dock in _all(window):
        _docked(window, dock)
        _check_docked_control(dock)
        assert len(_buttons(dock, "dockCloseButton")) == 1
        QTest.mouseClick(_float_button(dock), Qt.MouseButton.LeftButton)
        _pump()
        assert dock.isFloating() and dock.isVisible(), dock.objectName()
        assert dock.titleBarWidget() is None  # the system frame: drag, double click and close
        assert not _buttons(dock, "dockCloseButton")
        button = _float_button(dock)
        assert button.text() == "Dock" and button.toolTip() == "Dock panel (Ctrl+Shift+D)"
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        _pump()
        assert not dock.isFloating() and dock.isVisible(), dock.objectName()
        _check_docked_control(dock)
        dock.hide()
        _pump()


def test_trace_regains_a_movable_system_window_after_each_detach(window):
    dock = window.trace_dock
    for _ in range(2):
        _docked(window, dock)
        QTest.mouseClick(_float_button(dock), Qt.MouseButton.LeftButton)
        _pump()
        assert dock.isFloating() and dock.isVisible() and dock.titleBarWidget() is None
        assert dock.windowType() == Qt.WindowType.Window
        assert dock.windowFlags() & Qt.WindowType.WindowMaximizeButtonHint
        if QApplication.platformName() == "windows":
            from ctypes import c_void_p, windll

            style = windll.user32.GetWindowLongW(c_void_p(int(dock.winId())), -16)  # GWL_STYLE
            assert style & 0x00010000  # WS_MAXIMIZEBOX
            # A missing non-client caption makes even a titled window impossible to drag.
            assert dock.geometry().top() - dock.frameGeometry().top() >= 12


def test_a_double_click_on_the_title_still_floats_the_panel(window):
    dock = window.logs_dock
    _docked(window, dock)
    title = dock.titleBarWidget()
    QTest.mouseDClick(title, Qt.MouseButton.LeftButton, pos=QPoint(40, 10))
    QTest.mouseRelease(title, Qt.MouseButton.LeftButton, pos=QPoint(40, 10))  # mouseDClick leaves it held
    _pump()
    assert dock.isFloating()
    assert QApplication.mouseButtons() == Qt.MouseButton.NoButton  # or the later tests wait for a drop


def test_a_click_in_a_tab_group_floats_only_the_active_panel(window):
    first, second = window.statistics_dock, window.info_dock
    for dock in (first, second):
        _docked(window, dock)
    window.tabifyDockWidget(first, second)
    second.raise_()
    _pump()
    button = _float_button(second)
    assert not _buttons(second, "dockCloseButton")  # the tab already names it
    assert button.mapTo(second, QPoint(button.width(), 0)).x() > second.width() - 16
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    _pump()
    assert second.isFloating() and not first.isFloating()
    assert first.isVisible() and len(_buttons(first, "dockCloseButton")) == 1  # alone again: named, closable


def test_the_close_button_hides_the_panel_and_the_view_menu_brings_it_back(window):
    dock = window.trace_dock
    _docked(window, dock)  # it floats at first, under the system's title bar
    QTest.mouseClick(_buttons(dock, "dockCloseButton")[0], Qt.MouseButton.LeftButton)
    _pump()
    assert dock.isHidden() and not window.trace_action.isChecked()
    window.trace_action.trigger()
    _pump()
    assert dock.isVisible()
    _check_docked_control(dock)


def test_float_and_dock_work_from_the_keyboard(window):
    dock = window.logs_dock
    _docked(window, dock)
    window.activateWindow()  # the floating panel it came from held the focus
    _pump()
    button = _float_button(dock)
    button.setFocus(Qt.FocusReason.TabFocusReason)
    assert QApplication.focusWidget() is button
    QTest.keyClick(button, Qt.Key.Key_Return)
    _pump()
    assert dock.isFloating()
    assert QApplication.focusWidget() is _float_button(dock)  # the keyboard stays on the panel
    keys = QKeySequence("Ctrl+Shift+D")
    QTest.keySequence(QApplication.focusWidget(), keys)
    _pump()
    assert not dock.isFloating()
    assert QApplication.focusWidget() is _float_button(dock)
    QTest.keySequence(QApplication.focusWidget(), keys)
    _pump()
    assert dock.isFloating()


def test_a_floating_panel_restored_from_the_layout_can_be_docked(tmp_path):
    window = _open(tmp_path / "s.ini")
    window.open_panel(window.markers_dock)
    _docked(window, window.logs_dock)
    window.close()

    window = _open(tmp_path / "s.ini")
    assert window.markers_dock.isFloating() and window.markers_dock.isVisible()
    assert window.markers_dock.titleBarWidget() is None
    assert not window.logs_dock.isFloating()
    _check_docked_control(window.logs_dock)
    QTest.mouseClick(_float_button(window.markers_dock), Qt.MouseButton.LeftButton)
    _pump()
    assert not window.markers_dock.isFloating() and window.markers_dock.isVisible()
    window.close()


def test_the_panel_controls_are_translated(tmp_path):
    window = _open(tmp_path / "s.ini", "vi")
    _docked(window, window.trace_dock)
    button = _float_button(window.trace_dock)
    assert button.accessibleName() != "Float panel" and "Ctrl+Shift+D" in button.toolTip()
    close = _buttons(window.trace_dock, "dockCloseButton")[0]
    assert close.accessibleName() != "Close panel"
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    _pump()
    assert _float_button(window.trace_dock).text() != "Dock"
    window.close()
