"""Several Graphics tabs: each has its own signal list and lanes, time and cursors are shared, workspaces keep all."""
# ruff: noqa: F811 - the window fixtures are imported from test_graph_view and requested by name

from __future__ import annotations

import pytest

pytest.importorskip("PySide6.QtCore")
from PySide6.QtWidgets import QApplication  # noqa: E402

from tests.test_graph_view import (  # noqa: E402, F401 - fixtures
    GEAR,
    RPM,
    _plot,
    app,
    legacy,
    long_log,
    settings,
    window,
)
from tests.test_logview_window import wait_until  # noqa: E402

pytestmark = pytest.mark.gui


def test_each_page_has_its_own_signals_and_only_the_page_on_screen_draws(window):
    first = window.pages.current
    _plot(window, RPM)
    second = window.pages.add()
    assert window.pages.current is second and window.signals is second.signals
    assert not second.signals.entries()
    _plot(window, GEAR)
    assert [entry.ref for entry in first.signals.entries()] == [RPM]
    assert [entry.ref for entry in second.signals.entries()] == [GEAR]
    assert len(second.graph._order) == 1 and len(first.graph._order) == 1
    window.pages.set_current(first)
    assert window.graph is first.graph and window.signal_panel is first.panel


def test_a_hidden_page_neither_decodes_nor_draws(window, monkeypatch):
    first = window.pages.current
    _plot(window, RPM)
    second = window.pages.add()
    window.pages.set_current(first)
    drawn = []
    real = second.graph.show_lanes
    monkeypatch.setattr(second.graph, "show_lanes", lambda plans: (drawn.append(plans), real(plans))[1])
    second.signals.add(GEAR, None)  # added to the page that is not on screen
    QApplication.processEvents()
    assert second.stale and not drawn
    assert GEAR not in window._decoding and GEAR not in window._decode_queue
    window.pages.set_current(second)
    wait_until(lambda: not window.is_decoding())
    QApplication.processEvents()
    assert drawn and not second.stale and len(second.graph._order) == 1


def test_a_signal_queued_behind_a_finished_decode_still_gets_its_values(window):
    first = window.pages.current
    window.plot_signal(RPM)  # a decode starts
    second = window.pages.add()
    window.plot_signal(GEAR)  # waits behind it
    # The thread is done and its results are not delivered yet: nothing below may run the event loop
    # (set_current does not) until the tab change has asked for a decode again.
    window.decode_worker.wait()
    window.pages.set_current(first)  # changing tab asks for a decode again
    wait_until(lambda: not window.is_decoding())
    QApplication.processEvents()
    window.pages.set_current(second)
    values = window.signal_panel.model.values[id(second.signals.entries()[0])]
    assert values[0] and values[3] and values[4]  # Value, Min and Max


def test_a_tab_takes_over_the_time_range_and_cursors(window):
    first = window.pages.current
    _plot(window, RPM)
    first.graph.set_x_range(1000.0, 1100.0)
    first.graph.set_cursor_mode("two")
    first.graph.set_cursor(1050.0)
    second = window.pages.add()
    assert second.graph.x_range() == pytest.approx(first.graph.x_range())
    assert second.graph.cursor_time[0] == pytest.approx(1050.0)
    assert second.graph.measuring
    assert window.cursors_action.isChecked() and not window.cursor_action.isChecked()
    assert second.graph.cursor_mode() == "two"


def test_settings_reach_every_page_and_the_last_page_stays(window):
    second = window.pages.add()
    window.set_line_width(4)  # View → Line Width
    assert [page.graph.line_width() for page in window.pages.pages] == [4, 4]
    assert window.pages.remove(second)
    assert window.pages.remove(window.pages.pages[0]) is False  # the last page cannot be closed
    assert len(window.pages.pages) == 1


def test_pages_can_be_renamed_and_have_default_names(window):
    first = window.pages.current
    second = window.pages.add()
    assert window.pages.title(first) == "Graphics 1" and window.pages.title(second) == "Graphics 2"
    window.pages.rename(second, "Chassis")
    assert window.graph_tabs.tabText(1) == "Chassis"
    window.pages.rename(second, "  ")
    assert window.graph_tabs.tabText(1) == "Graphics 2"
    assert window.pages.remove(first)
    assert window.graph_tabs.tabText(0) == "Graphics 1"  # a default name follows the position


def test_a_workspace_keeps_every_tab_and_the_active_one(window):
    first = window.pages.current
    _plot(window, RPM)
    second = window.pages.add("Chassis")
    _plot(window, GEAR)
    window.pages.add()
    window.pages.set_current(second)
    workspace = window.current_workspace()
    assert [page.name for page in workspace.graphics] == ["", "Chassis", ""]
    assert workspace.active_graphics == 1
    assert [plotted.ref for plotted in workspace.graphics[0].signals] == [RPM]
    assert [plotted.ref for plotted in workspace.graphics[1].signals] == [GEAR]
    assert first is window.pages.pages[0]


def test_opening_a_workspace_restores_the_tabs_and_new_workspace_leaves_one(window):
    _plot(window, RPM)
    window.pages.add("Second")
    _plot(window, GEAR)
    window.pages.add()
    workspace = window.current_workspace()
    window.workspace_control.reset()
    assert len(window.pages.pages) == 1 and not window.signals.entries()
    assert window.pages.pages[0].name == ""
    window.workspace_control.restore_view_settings(workspace)
    assert [page.name for page in window.pages.pages] == ["", "Second", ""]
    assert [entry.ref for entry in window.pages.pages[0].signals.entries()] == [RPM.follow()]
    assert [entry.ref for entry in window.pages.pages[1].signals.entries()] == [GEAR.follow()]
    assert window.pages.current is window.pages.pages[2]  # the tab that was active when it was saved


def test_changing_tabs_does_not_make_the_workspace_dirty_but_renaming_does(window):
    window.workspace_control.mark_clean()
    window.pages.add()
    assert window.is_dirty()  # a new tab is a change
    window.workspace_control.mark_clean()
    window.pages.set_current(window.pages.pages[0])
    assert not window.is_dirty()
    window.pages.rename(window.pages.pages[1], "Named")
    assert window.is_dirty()


def test_the_language_can_change_after_a_tab_was_closed(window):
    second = window.pages.add()
    window.pages.remove(second)
    QApplication.sendPostedEvents(None, 0)  # DeferredDelete: the closed tab's widgets are really gone
    window.set_gui_language("vi")
    assert window.graph_tabs.tabText(0) == "Đồ thị 1"
    window.set_gui_language("en")


def test_cursor_1_handed_to_a_tab_keeps_the_trace_on_it(window):
    first = window.pages.current
    _plot(window, RPM)
    second = window.pages.add()
    _plot(window, GEAR)
    second.graph.set_cursor_mode("none", place=False)
    window.pages.set_current(first)
    first.graph.set_cursor(1457.0)
    window.pages.set_current(second)
    assert second.graph.cursor_time[0] == pytest.approx(1457.0)


def test_the_add_button_follows_the_last_tab_and_adds_a_page(window):
    window.resize(1600, 900)
    window.show()
    QApplication.processEvents()
    pages = window.pages
    button, bar = pages.add_button, pages.bar

    def beside_last_tab():
        return button.geometry().left() > bar.tabRect(bar.count() - 1).right()

    assert beside_last_tab()
    button.click()
    assert len(pages.pages) == 2 and beside_last_tab()
    pages.rename(pages.pages[1], "A much longer tab title than the first")
    QApplication.processEvents()
    assert beside_last_tab()
    window.new_graphics_action.trigger()
    assert len(pages.pages) == 3 and beside_last_tab()
    assert window.new_graphics_action.shortcut().toString() == "Ctrl+T"


def test_tabs_close_with_their_button_or_middle_click_but_never_the_last_one(window):
    pages = window.pages
    assert not pages._tabs.tabsClosable()
    pages.add()
    pages.add()
    assert pages._tabs.tabsClosable()
    pages.bar.tabCloseRequested.emit(1)
    assert len(pages.pages) == 2
    pages.bar.tabCloseRequested.emit(0)
    assert len(pages.pages) == 1 and not pages._tabs.tabsClosable()
    pages._close_requested(0)  # the last page stays
    assert len(pages.pages) == 1


def test_an_empty_graph_offers_add_signals_and_hides_it_with_a_signal(window):
    graph = window.graph
    asked = []
    graph.next_step_requested.connect(asked.append)
    assert not graph.empty_area.isHidden()
    graph.next_button.click()
    assert asked == ["add_signals"]
    _plot(window, RPM)
    assert graph.empty_area.isHidden()


def test_the_add_button_stays_inside_the_bar_when_the_tabs_overflow(window):
    window.resize(1200, 800)
    window.show()
    pages = window.pages
    for number in range(14):
        pages.add(f"A rather long Graphics tab title {number}")
    QApplication.processEvents()
    bar = pages.bar
    assert pages.add_button.geometry().right() <= bar.width()
    pages.set_current(pages.pages[0])  # the bar scrolls back to the first tab
    QApplication.processEvents()
    assert pages.add_button.geometry().right() <= bar.width()


def test_the_empty_graph_hint_and_its_button_sit_together(window):
    window.resize(1200, 800)
    window.show()
    QApplication.processEvents()
    graph = window.graph
    label, button = graph.placeholder.geometry(), graph.next_button.geometry()
    assert 0 <= button.top() - label.bottom() <= 40
