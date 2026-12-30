"""The first plot from the Signal Browser (one click or Enter, membership in the active tab) and shortcut hints."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QKeySequence  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from can_toolbox.canlog.refs import SignalRef  # noqa: E402
from tests.test_logview_window import (  # noqa: E402,F401  (fixtures)
    _load,
    app,
    legacy,
    log_files,
    settings,
    wait_until,
    window,
)

pytestmark = pytest.mark.gui


@pytest.fixture
def browser(window, log_files):  # noqa: F811
    _load(window, log_files[0])
    window.show()
    window._open_signal_browser()
    tree = window.signal_browser.tree
    tree.expandAll()
    QApplication.processEvents()
    return tree


def _row(tree, signal):
    for top in range(tree.topLevelItemCount()):
        parent = tree.topLevelItem(top)
        for index in range(parent.childCount()):
            if parent.child(index).text(0) == signal:
                return parent.child(index)
    raise AssertionError(signal)


def _index(tree, signal):
    return tree.indexFromItem(_row(tree, signal), 0)


def _button(tree, signal):
    return tree.mark_rect(_index(tree, signal)).center()


def _refs(window):  # noqa: F811
    return [entry.ref.signal for entry in window.signals.entries()]


def test_one_click_on_the_plot_button_adds_exactly_one_signal(window, browser):  # noqa: F811
    other = _row(browser, "Gear")
    browser.setCurrentItem(other)
    assert browser.mark(_index(browser, "Rpm")) == ""  # nothing on a row that is neither hovered nor focused
    assert browser.mark(_index(browser, "Rpm"), hovered=True) == "plot"

    QTest.mouseClick(browser.viewport(), Qt.MouseButton.LeftButton, pos=_button(browser, "Rpm"))

    assert _refs(window) == ["Rpm"]
    assert browser.selectedItems() == [other] and browser.currentItem() is other  # the selection stays
    assert browser.mark(_index(browser, "Rpm")) == "plotted"
    wait_until(lambda: not window.is_decoding())
    assert window.graph._plots[0].getAxis("left").toolTip() == "Rpm (Engine, CAN 1) [rpm]"  # name and unit


def test_the_second_half_of_a_double_click_on_the_button_adds_nothing(window, browser):  # noqa: F811
    point = _button(browser, "Rpm")
    said = []
    window._set_status = lambda key, **_parameters: said.append(key)
    QTest.mouseClick(browser.viewport(), Qt.MouseButton.LeftButton, pos=point)
    QTest.mouseDClick(browser.viewport(), Qt.MouseButton.LeftButton, pos=point)
    assert _refs(window) == ["Rpm"] and not any("already" in key for key in said)


def test_message_rows_and_a_double_click_elsewhere_keep_their_behaviour(window, browser):  # noqa: F811
    parent = _row(browser, "Rpm").parent()
    assert browser.mark(browser.indexFromItem(parent, 0), hovered=True) == ""
    left = browser.visualItemRect(_row(browser, "Gear")).center()
    left.setX(browser.visualItemRect(_row(browser, "Gear")).left() + 6)
    QTest.mouseClick(browser.viewport(), Qt.MouseButton.LeftButton, pos=left)
    assert _refs(window) == [] and browser.selectedItems() == [_row(browser, "Gear")]
    QTest.mouseDClick(browser.viewport(), Qt.MouseButton.LeftButton, pos=left)
    assert _refs(window) == ["Gear"]


def test_enter_plots_the_focused_signal_and_the_arrows_still_move(window, browser):  # noqa: F811
    browser.setFocus()
    browser.setCurrentItem(_row(browser, "Rpm"))
    wait_until(browser.hasFocus)
    assert browser.mark(_index(browser, "Rpm"), focused=True) == "plot"
    QTest.keyClick(browser, Qt.Key.Key_Return)
    assert _refs(window) == ["Rpm"]
    QTest.keyClick(browser, Qt.Key.Key_Down)
    assert browser.currentItem() is _row(browser, "Gear")
    QTest.keyClick(browser, Qt.Key.Key_Enter, Qt.KeyboardModifier.KeypadModifier)
    assert _refs(window) == ["Rpm", "Gear"]
    browser.setCurrentItem(_row(browser, "Rpm").parent())
    QTest.keyClick(browser, Qt.Key.Key_Return)
    assert _refs(window) == ["Rpm", "Gear"]


def test_the_mark_follows_the_active_graphics_tab(window, browser):  # noqa: F811
    first = window.pages.current
    window.plot_signal(SignalRef(1, 0x100, "Engine", "Rpm").follow())
    assert browser.mark(_index(browser, "Rpm")) == "plotted"
    window.pages.add()
    assert browser.mark(_index(browser, "Rpm")) == ""
    window.pages.set_current(first)
    assert browser.mark(_index(browser, "Rpm")) == "plotted"
    window.signals.remove(window.signals.entries())
    assert browser.mark(_index(browser, "Rpm")) == ""


def test_past_the_drawn_limit_a_signal_is_marked_as_listed_but_not_drawn(window, browser):  # noqa: F811
    from can_toolbox.ui.logview.signal_set import MAX_SIGNALS

    window.signals.set_limit(MAX_SIGNALS)  # as while a measurement runs
    with window.signals.batch():
        for number in range(MAX_SIGNALS):
            window.signals.add(SignalRef(1, 0x700 + number, "Other", f"S{number}"))
    QTest.mouseClick(browser.viewport(), Qt.MouseButton.LeftButton, pos=_button(browser, "Rpm"))
    entry = window.signals.entries()[-1]
    assert entry.ref.signal == "Rpm" and not entry.visible
    assert browser.mark(_index(browser, "Rpm")) == "hidden"

    window.plot_signal(entry.ref)  # a second request says why nothing is drawn
    assert "listed but not drawn" in window.status_label.text()
    window.signals.set_visible(window.signals.entries()[0], False)
    window.signals.set_visible(entry, True)
    assert browser.mark(_index(browser, "Rpm")) == "plotted"


def test_painting_the_marks_does_not_walk_the_signal_list(window, browser, monkeypatch):  # noqa: F811
    window.plot_signal(SignalRef(1, 0x100, "Engine", "Rpm").follow())
    QApplication.processEvents()
    calls = []
    for name in ("entries", "visible_entries", "entry_for"):
        original = getattr(window.signals, name)
        monkeypatch.setattr(window.signals, name,
                            lambda *args, _original=original, _name=name: calls.append(_name) or _original(*args))
    assert not browser.viewport().grab().isNull()
    assert calls == []


def test_the_browser_says_how_to_plot(window, browser):  # noqa: F811
    from PySide6.QtWidgets import QLabel

    texts = " ".join(label.text() for label in window.signal_browser.findChildren(QLabel))
    assert "Double-click or drag" in texts and "Enter" in texts


def test_a_trace_chevron_says_how_to_show_the_signals(window, browser):  # noqa: F811
    assert window.model.data(window.model.index(0, 0), Qt.ItemDataRole.UserRole + 1) is False  # expandable
    assert "→" in window.trace.arrow_tip


def _keys(action):
    return action.shortcut().toString(QKeySequence.SequenceFormat.NativeText)


@pytest.mark.parametrize("language", ["en", "vi"])
def test_tooltips_name_the_bound_shortcut_once(window, language):  # noqa: F811
    window.set_gui_language(language)
    actions = (window.open_action, window.export_action, window.find_action, window.find_next_action,
               window.find_previous_action, window.new_graphics_action, window.palette_action,
               window.fit_action, window.zoom_in_action, window.stop_action)
    for action in actions:
        assert _keys(action) and action.toolTip().count(f"({_keys(action)})") == 1, action.text()
        assert action.toolTip().count("(") == 1, action.toolTip()
    assert window.add_dbc_action.toolTip() == window.add_dbc_action.text()  # no key, no brackets
    assert window.filters.find_next_button.toolTip() == window.find_next_action.toolTip()
    assert window.filters.find_prev_button.toolTip() == window.find_previous_action.toolTip()
    assert window.filters.search_input.toolTip() == window.find_action.toolTip()
    assert window.command_search.field.toolTip() == window.palette_action.toolTip()
    assert _keys(window.palette_action) in window.command_search.field.placeholderText()
    assert window.pages.add_button.toolTip() == window.new_graphics_action.toolTip()
    assert window.graph.next_button.toolTip() == window.open_action.toolTip()  # the empty graph's Open Log
    if language == "vi":
        assert window.new_graphics_action.toolTip() == "Đồ thị mới (Ctrl+T)"


def test_a_floating_trace_keeps_the_shortcut_hints(window, browser):  # noqa: F811
    window.trace_dock.setFloating(True)
    QApplication.processEvents()
    assert window.filters.find_next_button.toolTip().endswith(f"({_keys(window.find_next_action)})")
