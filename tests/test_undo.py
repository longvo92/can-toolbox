# ruff: noqa: F811  (fixtures imported from test_logview_window)
"""Getting a usable view back: Undo Remove, Reset Panel Layout and Clear Trace Filters (offscreen Qt)."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtCore")
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from can_toolbox.canlog.refs import SignalRef  # noqa: E402
from can_toolbox.canlog.workspace import YRange  # noqa: E402
from can_toolbox.ui.logview import undo_control  # noqa: E402
from can_toolbox.ui.logview.signal_set import MAX_SIGNALS, SignalSet  # noqa: E402
from tests.test_logview_window import (  # noqa: E402,F401
    _load,
    app,
    legacy,
    log_files,
    settings,
    wait_until,
    window,
)

pytestmark = pytest.mark.gui

RPM = SignalRef(1, 0x100, "Engine", "Rpm")
GEAR = SignalRef(1, 0x100, "Engine", "Gear")
TEMP = SignalRef(1, 0x100, "Engine", "Temp")


def _shape(signals):
    """Everything a removal must not change: order, groups, ticks, colours and Y ranges."""
    def rows(entries):
        return [(e.ref, e.visible, e.color_index, e.y_range) for e in entries]

    return ([(g.name, g.expanded, g.layout, g.y_range, rows(g.entries)) for g in signals.groups],
            rows(signals.root))


def _list():
    signals = SignalSet()
    group = signals.new_group("Powertrain")
    signals.add(RPM, group)
    gear = signals.add(GEAR, group)
    signals.new_group("Empty")
    temp = signals.add(TEMP)
    signals.set_visible(gear, False)
    signals.set_y_range(temp, YRange("fixed", 0.0, 5.0))
    return signals


def _deleted(signals):
    records = []
    signals.deleted.connect(records.append)
    return records


# -- the model ----------------------------------------------------------------------


@pytest.mark.parametrize("pick", [
    lambda s: ([s.entry_for(RPM)], []),
    lambda s: ([s.entry_for(GEAR), s.entry_for(TEMP)], []),
    lambda s: ([], [s.groups[0]]),
    lambda s: ([s.entry_for(RPM), s.entry_for(TEMP)], [s.groups[0], s.groups[1]]),
    lambda s: (s.root, s.groups),
])
def test_restore_puts_order_groups_and_ticks_back(pick):
    signals = _list()
    before = _shape(signals)
    records = _deleted(signals)
    signals.delete(*pick(signals))
    assert _shape(signals) != before and len(records) == 1
    assert signals.restore(records[0])
    assert _shape(signals) == before


def test_deleting_nothing_records_nothing():
    signals = _list()
    records = _deleted(signals)
    assert signals.delete([], []) is None and records == []


def test_the_programs_own_removals_are_not_recorded():
    signals = _list()
    records = _deleted(signals)
    signals.remove([signals.entry_for(TEMP)])
    signals.delete_group(signals.groups[0])
    signals.clear()
    assert records == []


def test_restore_never_lists_a_signal_twice():
    signals = _list()
    records = _deleted(signals)
    signals.delete(groups=[signals.groups[0]])
    again = signals.add(RPM)
    assert signals.restore(records[0])
    assert [e.ref for e in signals.entries()].count(RPM) == 1 and signals.entry_for(RPM) is again
    assert [e.ref for e in signals.group_named("Powertrain").entries] == [GEAR]

    signals.delete([signals.entry_for(TEMP)])
    signals.add(TEMP)
    assert not signals.restore(records[1])  # nothing left to bring back


def test_restore_renames_a_group_whose_name_was_taken_since():
    signals = _list()
    records = _deleted(signals)
    signals.delete(groups=[signals.groups[0]])
    signals.new_group("Powertrain")
    signals.restore(records[0])
    assert [g.name for g in signals.groups] == ["Powertrain 2", "Empty", "Powertrain"]


def test_restore_keeps_the_cap_on_drawn_signals():
    signals = SignalSet()
    signals.limit = MAX_SIGNALS  # as while a measurement runs
    refs = [SignalRef(1, 0x100, "Engine", f"S{index}") for index in range(MAX_SIGNALS + 1)]
    for ref in refs[:MAX_SIGNALS]:
        signals.add(ref)
    records, capped = _deleted(signals), []
    signals.capped.connect(lambda: capped.append(True))
    signals.delete([signals.entry_for(refs[0])])
    signals.add(refs[-1])
    assert signals.restore(records[0])
    assert signals.entry_for(refs[0]) is signals.root[0] and not signals.root[0].visible
    assert len(signals.visible_entries()) == MAX_SIGNALS and capped


def test_restore_selects_again_what_plot_mode_was_drawing():
    signals = _list()
    signals.set_plot_mode(True)
    temp = signals.entry_for(TEMP)
    signals.set_selection([temp])
    records = _deleted(signals)
    signals.delete([temp])
    assert signals.visible_entries() == []
    signals.restore(records[0])
    assert signals.visible_entries() == [temp]


# -- the window ---------------------------------------------------------------------


def _plotted(window, log_files):
    _load(window, log_files[0])
    group = window.signals.new_group("Powertrain")
    window.signals.add(RPM, group)
    window.signals.add(GEAR)
    wait_until(lambda: len(window.graph.series) == 2)
    return window


def test_undo_brings_back_a_deleted_group_and_a_cleared_graph(window, log_files):
    _plotted(window, log_files)
    before = _shape(window.signals)
    assert not window.undo_action.isEnabled()

    window.signal_panel._delete([], [window.signals.groups[0]])
    window.graph.clear_action.trigger()
    assert window.signals.entries() == [] and window.undo_action.isEnabled()

    window.undo_action.trigger()
    assert [e.ref for e in window.signals.entries()] == [GEAR]
    window.undo_action.trigger()
    assert _shape(window.signals) == before and not window.undo_action.isEnabled()
    wait_until(lambda: len(window.graph.series) == 2)


def test_undo_shows_the_tab_it_restores_and_forgets_a_closed_one(window, log_files):
    _plotted(window, log_files)
    first = window.pages.current
    window.signal_panel._delete([window.signals.entry_for(GEAR)], [])
    second = window.pages.add()
    window.signals.add(GEAR)
    window.signal_panel._delete([window.signals.entry_for(GEAR)], [])

    window.pages.set_current(first)
    window.undo_action.trigger()  # the newest removal is on the second tab
    assert window.pages.current is second and second.signals.entry_for(GEAR) is not None
    assert first.signals.entry_for(GEAR) is None

    window.signal_panel._delete([window.signals.entry_for(GEAR)], [])
    window.pages.remove(second)
    window.undo_action.trigger()  # only the first tab's removal is left
    assert first.signals.entry_for(GEAR) is not None and not window.undo_action.isEnabled()


def test_the_history_is_bounded(window, log_files, monkeypatch):
    _load(window, log_files[0])
    for _ in range(undo_control.UNDO_LIMIT + 5):
        window.signal_panel._delete([window.signals.add(RPM)], [])
    assert len(window.undo_control) == undo_control.UNDO_LIMIT


def test_undo_brings_deleted_markers_back_with_their_data(window, log_files):
    _load(window, log_files[0])
    control = window.marker_control
    first = control.add_at(0.01, "Start", comment="note", color="#112233", group="Test")
    control.add_at(0.02, "Stop")
    before = window.markers

    assert control.delete([first])
    window.undo_action.trigger()
    assert window.markers == before

    assert control.delete_all(confirm=False)
    assert window.markers.user() == ()
    window.undo_action.trigger()
    assert window.markers == before and window.markers_panel.table.rowCount() == 2


def test_new_and_opened_workspaces_start_with_no_history(window, log_files, tmp_path):
    _plotted(window, log_files)
    path = tmp_path / "w.cantoolbox.json"
    window.save_workspace(path)
    window.signal_panel._delete([window.signals.entry_for(GEAR)], [])
    window.marker_control.add_at(0.01)
    window.marker_control.delete_all(confirm=False)
    assert len(window.undo_control) == 2

    window.open_workspace(path)
    wait_until(lambda: not window.is_busy())
    assert len(window.undo_control) == 0 and not window.undo_action.isEnabled()

    window.signal_panel._delete([window.signals.entry_for(GEAR)], [])
    window.workspace_control.reset()
    window.undo_action.trigger()
    assert window.signals.entries() == [] and window.markers.user() == ()


def test_ctrl_z_in_a_text_field_undoes_typing_only(window, log_files):
    _plotted(window, log_files)
    window.signal_panel._delete([window.signals.entry_for(GEAR)], [])
    window.show()
    window.activateWindow()
    assert QTest.qWaitForWindowActive(window), "the offscreen window never became active"

    field = window.filters.search_input
    field.setFocus()
    QTest.keyClicks(field, "abc")
    QTest.keyClick(field, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert field.text() != "abc" and window.signals.entry_for(GEAR) is None
    QTest.keyClick(field, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)  # nothing left to undo in the field
    assert window.signals.entry_for(GEAR) is None

    window.trace.setFocus()
    QTest.keyClick(window.trace, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert window.signals.entry_for(GEAR) is not None
    window.hide()


def test_reset_panel_layout_moves_panels_only(window, log_files):
    _plotted(window, log_files)
    window.marker_control.add_at(0.01)
    window.show()
    window.pages.add("Second")
    before = (_shape(window.pages.pages[0].signals), window.markers, list(window.dbc_assignments), len(window.logs))
    for dock in (window.statistics_dock, window.logs_dock):
        window.open_panel(dock)
        dock.setFloating(False)
    window.tabifyDockWidget(window.logs_dock, window.statistics_dock)
    window.trace_dock.hide()
    splitter = window.pages.pages[0].splitter
    splitter.setSizes([0, 1000])

    window.reset_layout_action.trigger()

    assert window.trace_dock.isVisible() and window.trace_dock.isFloating()  # as a new window has it
    assert window.dockWidgetArea(window.trace_dock) == Qt.DockWidgetArea.LeftDockWidgetArea
    for dock in window.panel_docks:
        assert dock.isHidden() and dock.isFloating(), dock.objectName()
    window.pages.set_current(window.pages.pages[0])
    assert splitter.sizes()[0] > 0
    assert window.pages.pages[1].splitter.sizes()[0] == 0  # an empty list still takes no width
    assert [page.name for page in window.pages.pages] == ["", "Second"]
    assert before == (_shape(window.pages.pages[0].signals), window.markers, list(window.dbc_assignments),
                      len(window.logs))
    window.hide()


def test_clear_trace_filters_is_a_command(window, log_files):
    assert not window.clear_filters_action.isEnabled()
    _load(window, log_files[0])
    window.filters.restore_filters("100", 1, "rx", False)
    window.clear_filters_action.trigger()
    assert window.filters.search_input.text() == "" and window.filters.channel() == 0


def test_the_command_palette_lists_the_view_commands(window):
    labels = [item.label for item in window.command_items()]
    for label in ("Reset Panel Layout", "Undo Remove", "Clear Trace Filters", "Fit X", "Fit Y", "Default All Y"):
        assert labels.count(label) == 1, label
    window.set_gui_language("vi")
    assert "Hoàn tác xóa" in [item.label for item in window.command_items()]
