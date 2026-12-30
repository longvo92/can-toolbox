"""The trace's Display and Filters menus: each group of choices is named by a heading."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from tests.test_logview_window import app, legacy, log_files, settings, window  # noqa: E402, F401

pytestmark = pytest.mark.gui


def _texts(menu):
    return [action.text() for action in menu.actions() if not action.isSeparator()]


def _headings(menu, names):
    return [action for action in menu.actions() if action.text() in names]


def test_every_display_group_has_a_heading_that_says_what_it_changes(window):  # noqa: F811
    menu = window.display_menu
    assert _texts(menu) == ["ID", "Hex", "Dec", "Data", "Hex", "Dec", "Signal values", "Symbolic", "Numeric"]
    assert not any(action.isEnabled() for action in _headings(menu, ("ID", "Data", "Signal values")))
    assert sum(1 for action in menu.actions() if action.isSeparator()) == 2
    window.set_gui_language("vi")
    assert _texts(menu)[0::3][:3] == ["ID", "Dữ liệu", "Giá trị signal"]


def test_the_filters_menu_names_its_groups_too(window):  # noqa: F811
    menu = window.filters.filters_menu
    texts = _texts(menu)
    assert texts[0] == "Channel" and "Direction" in texts
    assert not any(action.isEnabled() for action in _headings(menu, ("Channel", "Source", "Direction")))
    assert not menu.actions()[0].isSeparator()  # no separator above the first heading


@pytest.mark.parametrize("floating", [False, True])
def test_graph_actions_live_on_the_toolbar_and_keep_their_shortcuts(window, log_files, floating):  # noqa: F811
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QKeySequence
    from PySide6.QtTest import QTest

    from tests.test_logview_window import _load

    view = window.view_menu.actions()
    cursors = (window.cursor_action, window.cursors_action)
    for action in window.graph_actions:
        assert (action in view) == (action in cursors) and action in window.actions()
    for action in cursors:
        assert action in view
    for action in (window.fit_x_action, window.fit_y_action, window.default_all_y_action):
        assert action in window.graphics_menu.actions()
    assert window.go_to_time_action in window.find_menu.actions()
    _load(window, log_files[0])
    window.show()
    window.trace_dock.setFloating(floating)
    window.trace_dock.show()
    QTest.qWait(1)  # allow the deferred dock title and native frame change
    target = window.trace_dock if floating else window
    window.graph.toolbar.hide()  # the shortcuts must not depend on the toolbar being visible
    window.trace_panel.setFocus()
    target.activateWindow()
    assert QTest.qWaitForWindowActive(target)
    for action in (window.fit_action, window.fit_x_action, window.fit_y_action,
                   window.zoom_in_action, window.zoom_out_action):
        assert action.shortcut().toString() and action.shortcutContext() == Qt.ShortcutContext.WindowShortcut
        fired = []
        action.triggered.connect(lambda *_, fired=fired: fired.append(True))
        QTest.keySequence(target, QKeySequence(action.shortcut()))
        assert fired == [True], action.text()
    window.hide()
