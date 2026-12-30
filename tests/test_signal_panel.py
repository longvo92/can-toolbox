"""The signal list beside the graph: groups, visibility, values and drag payloads."""

from __future__ import annotations

import json
import os

import pytest

pytest.importorskip("PySide6.QtWidgets")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import numpy as np  # noqa: E402
from PySide6.QtCore import QEvent, QModelIndex, QSettings, Qt  # noqa: E402
from PySide6.QtGui import QFontMetrics  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from can_toolbox.canlog.refs import SignalRef  # noqa: E402
from can_toolbox.canlog.signals import SignalSeries  # noqa: E402
from can_toolbox.ui import theme as app_theme  # noqa: E402
from can_toolbox.ui.graphics import refs_from_mime, refs_to_mime  # noqa: E402
from can_toolbox.ui.logview.signal_panel import SignalPanel  # noqa: E402
from can_toolbox.ui.logview.signal_set import SignalSet  # noqa: E402
from can_toolbox.ui.widgets import TextBinder  # noqa: E402

pytestmark = pytest.mark.gui

RPM = SignalRef(1, 0x100, "Engine", "Rpm")
GEAR = SignalRef(1, 0x100, "Engine", "Gear")
CODE = SignalRef(2, 0x200, "Diag", "Code")


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def signals():
    return SignalSet()


@pytest.fixture
def panel(app, signals, tmp_path):
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    widget = SignalPanel(signals, TextBinder("en"), settings)
    yield widget
    widget.deleteLater()
    app.processEvents()


def _series(ref, times, values, unit=""):
    return SignalSeries(ref=ref, time=np.array(times, dtype=float), values=np.array(values, dtype=float), unit=unit)


# -- the model ----------------------------------------------------------------------


def test_colours_are_fixed_when_a_signal_is_added(signals):
    first = signals.add(RPM)
    second = signals.add(GEAR)
    assert (first.color_index, second.color_index) == (0, 1)
    signals.set_visible(first, False)
    assert second.color_index == 1  # hiding one never recolours the others
    signals.remove([first])
    third = signals.add(CODE)
    assert third.color_index == 0  # the freed colour comes back
    assert signals.add(CODE) is None  # already in the list


def test_groups_hold_signals_and_each_signal_sits_in_one(signals):
    powertrain = signals.new_group("Powertrain")
    signals.add(RPM, powertrain)
    gear = signals.add(GEAR)
    assert [entry.ref for entry in signals.entries()] == [RPM, GEAR]  # groups first, then loose
    signals.move([gear], powertrain)
    assert [entry.ref for entry in powertrain.entries] == [RPM, GEAR] and signals.root == []
    assert signals.group_of(gear) is powertrain

    signals.set_group_visible(powertrain, False)
    assert signals.visible_entries() == []
    signals.set_visible(gear, True)
    assert [entry.ref for entry in signals.visible_entries()] == [GEAR]

    assert signals.new_group("Powertrain").name == "Powertrain 2"
    signals.delete_group(powertrain)
    assert signals.entries() == []


def test_tree_shows_groups_with_their_signals_and_check_states(panel, signals):
    group = signals.new_group("Powertrain")
    entry = signals.add(RPM, group)
    signals.add(GEAR)
    model = panel.model

    assert model.rowCount(QModelIndex()) == 2  # one group, one loose signal
    group_index = model.index(0, 0)
    assert model.data(group_index) == "Powertrain  (1)"
    assert model.rowCount(group_index) == 1
    child = model.index(0, 0, group_index)
    assert model.data(child) == "Rpm"
    assert model.parent(child) == group_index
    assert model.data(child, Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked

    model.setData(child, Qt.CheckState.Unchecked, Qt.ItemDataRole.CheckStateRole)
    assert not entry.visible
    assert model.data(group_index, Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Unchecked
    model.setData(group_index, Qt.CheckState.Checked, Qt.ItemDataRole.CheckStateRole)
    assert entry.visible

    loose = model.index(1, 0)
    assert model.data(loose) == "Gear" and model.parent(loose) == QModelIndex()


def test_values_follow_the_cursors_and_the_visible_range(panel, signals):
    entry = signals.add(RPM)
    series = _series(RPM, [0.0, 1.0, 2.0, 3.0], [10.0, 20.0, 5.0, 30.0], unit="rpm")
    panel.set_series_lookup(lambda ref: series if ref == RPM else None)

    panel.set_range(0.0, 3.0)
    panel.set_cursors(1.0, 2.5, False)
    index = panel.model.index_of(entry)
    assert panel.model.data(index.siblingAtColumn(1)) == "20"  # Value: the unit has its own column
    assert panel.model.data(index.siblingAtColumn(2)) == "20"  # y, the bare number
    assert panel.model.data(index.siblingAtColumn(3)) == ""  # Value2: cursor 2 is off
    assert (panel.model.data(index.siblingAtColumn(4)), panel.model.data(index.siblingAtColumn(5))) == ("5", "30")
    assert panel.view.isColumnHidden(3) and panel.view.isColumnHidden(6)

    panel.set_cursors(1.0, 2.5, True)
    assert panel.model.data(index.siblingAtColumn(3)) == "5"
    assert panel.model.data(index.siblingAtColumn(6)) == "-15"
    # Measuring narrows min/max to the span between the cursors.
    assert (panel.model.data(index.siblingAtColumn(4)), panel.model.data(index.siblingAtColumn(5))) == ("5", "20")
    assert not panel.view.isColumnHidden(3) and not panel.view.isColumnHidden(6)


def test_a_named_value_reads_as_its_name_and_y_carries_the_number(panel, signals):
    entry = signals.add(GEAR)
    series = SignalSeries(ref=GEAR, time=np.array([0.0]), values=np.array([1.0]), choices={1: "Drive"})
    panel.set_series_lookup(lambda ref: series if ref == GEAR else None)
    panel.set_cursors(0.5, 0.0, False)
    index = panel.model.index_of(entry)
    assert panel.model.data(index.siblingAtColumn(1)) == "Drive"
    assert panel.model.data(index.siblingAtColumn(2)) == "1"


def test_ctrl_clicking_a_second_signal_adds_it_to_the_plot(panel, signals):
    """Resetting the model clears the view's selection silently; it must come back."""
    from PySide6.QtCore import QItemSelectionModel

    first = signals.add(RPM)
    second = signals.add(GEAR)
    panel.set_plot_mode(True)

    def ctrl_click(entry):
        index = panel.model.index_of(entry)
        panel.view.selectionModel().select(
            index, QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)

    ctrl_click(first)
    assert signals.visible_entries() == [first]
    ctrl_click(second)
    assert signals.visible_entries() == [first, second]
    assert panel.selected_entries() == [first, second]


def test_a_rebuild_keeps_the_plot_mode_selection(panel, signals):
    first = signals.add(RPM)
    second = signals.add(GEAR)
    panel.set_plot_mode(True, [first, second])
    signals.add(CODE)  # a structural change resets the model
    assert signals.visible_entries() == [first, second]
    assert panel.selected_entries() == [first, second]


def test_a_signal_the_log_cannot_decode_is_greyed_out(panel, signals):
    entry = signals.add(CODE)
    panel.set_series_lookup(lambda _ref: None)
    index = panel.model.index_of(entry)
    assert panel.model.data(index, Qt.ItemDataRole.ToolTipRole).endswith("not in this log")
    assert panel.model.data(index.siblingAtColumn(1)) == "—"


def test_plot_mode_makes_the_selection_the_visible_set(panel, signals):
    first = signals.add(RPM)
    second = signals.add(GEAR)
    signals.set_visible(second, False)  # unticked before the mode is switched on

    panel.set_plot_mode(True)
    assert [entry.visible for entry in signals.entries()] == [True, True]  # every box is ticked
    assert signals.visible_entries() == []  # nothing selected yet, so nothing is drawn
    panel.view.setCurrentIndex(panel.model.index_of(second))
    assert [entry.ref for entry in signals.visible_entries()] == [GEAR]

    panel.set_plot_mode(False)
    assert [entry.ref for entry in signals.visible_entries()] == [RPM, GEAR]  # back to the boxes
    panel.view.setCurrentIndex(panel.model.index_of(first))
    assert [entry.ref for entry in signals.visible_entries()] == [RPM, GEAR]  # selection no longer decides


def test_checkboxes_are_ignored_while_plot_mode_runs(panel, signals):
    """The two ways of choosing lanes must not fight over the same rows."""
    entry = signals.add(RPM)
    signals.add(GEAR)
    panel.set_plot_mode(True)
    index = panel.model.index_of(entry)

    assert panel.model.data(index, Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked
    assert not (panel.model.flags(index) & Qt.ItemFlag.ItemIsUserCheckable)
    assert not panel.model.setData(index, Qt.CheckState.Unchecked, Qt.ItemDataRole.CheckStateRole)
    assert entry.visible
    signals.set_visible(entry, False)  # even the model API leaves it alone
    assert entry.visible

    panel.set_plot_mode(False)
    assert panel.model.flags(index) & Qt.ItemFlag.ItemIsUserCheckable
    assert panel.model.setData(index, Qt.CheckState.Unchecked, Qt.ItemDataRole.CheckStateRole)
    assert not entry.visible


def test_group_rows_are_painted_across_every_column(panel, signals):
    from can_toolbox.ui import theme as app_theme

    group = signals.new_group("Powertrain")
    signals.add(RPM, group)
    group_index = panel.model.index(0, 0)
    for column in range(panel.model.columnCount()):
        brush = panel.model.data(group_index.siblingAtColumn(column), Qt.ItemDataRole.BackgroundRole)
        assert brush is not None and brush.color().name() == app_theme.current_theme().group_row
    assert panel.model.data(group_index, Qt.ItemDataRole.FontRole).bold()
    child = panel.model.index(0, 0, group_index)
    assert panel.model.data(child, Qt.ItemDataRole.BackgroundRole) is None


def test_dropping_signals_adds_or_moves_them(panel, signals):
    group = signals.new_group("Powertrain")
    signals.add(RPM)
    data = refs_to_mime([RPM, GEAR])
    group_index = panel.model.index(0, 0)
    assert panel.model.dropMimeData(data, Qt.DropAction.MoveAction, -1, 0, group_index)
    assert [entry.ref for entry in group.entries] == [RPM, GEAR]
    assert signals.root == []


def test_the_drag_payload_is_a_list_and_still_reads_the_old_one():
    data = refs_to_mime([RPM, GEAR])
    assert refs_from_mime(data) == [RPM, GEAR]
    legacy = refs_to_mime([CODE])
    legacy.setData("application/x-can-toolbox-signal",
                   b'{"channel": 2, "key": 512, "message": "Diag", "signal": "Code"}')
    assert refs_from_mime(legacy) == [CODE]
    from PySide6.QtCore import QMimeData

    assert refs_from_mime(QMimeData()) == []


def test_header_layout_is_remembered(app, signals, tmp_path):
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    first = SignalPanel(signals, TextBinder("en"), settings)
    first.view.header().resizeSection(0, 140)
    first._save_header()
    first.deleteLater()
    app.processEvents()

    second = SignalPanel(signals, TextBinder("en"), settings)
    try:
        assert second.view.header().sectionSize(0) == 140
    finally:
        second.deleteLater()
        app.processEvents()


def test_extrema_hold_the_sample_before_the_window():
    series = _series(RPM, [0.0, 1.0, 2.0], [10.0, 20.0, 5.0])
    assert series.extrema(1.5, 2.5) == (5.0, 20.0)  # 20 is still held at 1.5
    assert series.extrema(-2.0, -1.0) is None
    assert series.extrema(0.0, 3.0) == (5.0, 20.0)
    empty = _series(RPM, [], [])
    assert empty.extrema(0.0, 1.0) is None


def test_selecting_rows_restores_what_plot_mode_was_drawing(panel, signals):
    """A workspace stores what was drawn; the panel selects it back."""
    signals.add(RPM)
    second = signals.add(GEAR)
    panel.select_entries([second])
    panel.set_plot_mode(True)
    assert panel.plot_mode
    assert [entry.ref for entry in signals.visible_entries()] == [GEAR]
    assert all(entry.visible for entry in signals.entries())


def test_dropping_at_a_top_level_row_lands_in_the_root_list(panel, signals):
    """Top-level rows count the groups; the root list does not."""
    signals.new_group("Powertrain")
    signals.add(RPM)
    signals.add(GEAR)
    data = refs_to_mime([GEAR])
    from PySide6.QtCore import QModelIndex as _QModelIndex

    assert panel.model.dropMimeData(data, Qt.DropAction.MoveAction, 1, 0, _QModelIndex())
    assert [entry.ref for entry in signals.root] == [GEAR, RPM]


def test_mean_and_std_follow_the_range_and_are_hidden_until_enabled(panel, signals):
    entry = signals.add(RPM)
    series = _series(RPM, [0.0, 1.0, 2.0, 3.0], [10.0, 20.0, 5.0, 30.0], unit="rpm")
    panel.set_series_lookup(lambda ref: series if ref == RPM else None)
    panel.set_range(0.0, 3.0)
    panel.set_cursors(1.0, 2.5, False)
    assert panel.view.isColumnHidden(7) and panel.view.isColumnHidden(8)  # off by default
    index = panel.model.index_of(entry)
    mean, std = (panel.model.data(index.siblingAtColumn(column)) for column in (7, 8))
    assert mean == "16.250" and std == "9.601"  # population std of 10, 20, 5, 30, to 3 decimals
    panel.view.setColumnHidden(7, False)
    assert not panel.view.isColumnHidden(7)
    # Measuring narrows the statistics to the span between the cursors, as it does Min and Max.
    panel.set_cursors(1.0, 2.5, True)
    assert panel.model.data(index.siblingAtColumn(7)) == "12.500"  # 20 and 5
    assert panel.model.data(index.siblingAtColumn(8)) == "7.500"
    assert [panel.model.headerData(column, Qt.Orientation.Horizontal) for column in (7, 8)] == ["Mean", "Std"]


def test_mean_and_std_are_rounded_to_the_decimals_of_the_setting(panel, signals):
    from can_toolbox.ui.settings_dialog import STAT_DIGITS_KEY, stat_digits

    entry = signals.add(RPM)
    series = _series(RPM, [0.0, 1.0, 2.0, 3.0], [10.0, 20.0, 5.0, 30.0], unit="rpm")
    panel.set_series_lookup(lambda ref: series if ref == RPM else None)
    panel.set_range(0.0, 3.0)
    index = panel.model.index_of(entry)
    for digits, mean, std in ((0, "16", "10"), (1, "16.2", "9.6"), (5, "16.25000", "9.60143")):
        panel._settings.setValue(STAT_DIGITS_KEY, digits)
        assert stat_digits(panel._settings) == digits
        panel.refresh_values()
        assert (panel.model.data(index.siblingAtColumn(7)), panel.model.data(index.siblingAtColumn(8))) == (mean, std)
    panel._settings.setValue(STAT_DIGITS_KEY, 42)  # out of range: back to the default
    assert stat_digits(panel._settings) == 3


def test_a_signal_without_samples_leaves_mean_and_std_empty(panel, signals):
    entry = signals.add(RPM)
    panel.set_series_lookup(lambda ref: None)
    index = panel.model.index_of(entry)
    assert panel.model.data(index.siblingAtColumn(7)) == panel.model.data(index.siblingAtColumn(8)) == "—"


def test_a_header_layout_of_an_older_column_set_is_dropped(app, signals, tmp_path):
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("graph/signal_header_v2", b"stale")
    settings.setValue("graph/signal_header", b"older")
    panel = SignalPanel(signals, TextBinder("en"), settings)
    try:
        assert settings.value("graph/signal_header_v2") is None and settings.value("graph/signal_header") is None
        assert panel.view.isColumnHidden(7) and panel.view.isColumnHidden(8)
    finally:
        panel.deleteLater()
        app.processEvents()


# -- reordering groups ---------------------------------------------------------------


def _names(signals):
    return [group.name for group in signals.groups]


@pytest.fixture
def groups(signals):
    return [signals.new_group(name) for name in ("A", "B", "C", "D")]


def test_dragging_a_group_header_carries_the_group_names_in_list_order(panel, signals, groups):
    indexes = [panel.model.index_of(groups[2]), panel.model.index_of(groups[0])]
    data = panel.model.mimeData(indexes)
    assert data.hasFormat("application/x-can-toolbox-group") and not data.hasFormat("application/x-can-toolbox-signal")
    assert json.loads(bytes(data.data("application/x-can-toolbox-group")).decode()) == ["A", "C"]
    signals.add(RPM, groups[0])
    entry_index = panel.model.index(0, 0, panel.model.index_of(groups[0]))
    assert panel.model.mimeData([entry_index]).hasFormat("application/x-can-toolbox-signal")  # signals unchanged


def _drop(panel, names, row, parent=None):
    from PySide6.QtCore import QMimeData

    data = QMimeData()
    data.setData("application/x-can-toolbox-group", json.dumps(names).encode())
    return panel.model.dropMimeData(data, Qt.DropAction.MoveAction, row, 0, parent or QModelIndex())


def test_dropping_groups_between_top_level_rows_reorders_them(panel, signals, groups):
    assert _drop(panel, ["D"], 1)
    assert _names(signals) == ["A", "D", "B", "C"]
    assert _drop(panel, ["A"], 4)  # below the last group
    assert _names(signals) == ["D", "B", "C", "A"]
    assert _drop(panel, ["B"], -1)  # empty area below every row: to the end
    assert _names(signals) == ["D", "C", "A", "B"]
    assert _drop(panel, ["A", "C"], 0)  # several groups keep their order
    assert _names(signals) == ["C", "A", "D", "B"]


def test_a_group_dropped_on_a_group_or_with_a_bad_payload_is_refused(panel, signals, groups):
    assert not _drop(panel, ["A"], -1, panel.model.index_of(groups[2]))
    assert not _drop(panel, ["missing"], 0)
    assert _names(signals) == ["A", "B", "C", "D"]


def test_shifting_groups_up_down_top_and_bottom(signals, groups):
    a, b, c, d = groups
    signals.shift_groups([c], "up")
    assert _names(signals) == ["A", "C", "B", "D"]
    signals.shift_groups([c], "down")
    assert _names(signals) == ["A", "B", "C", "D"]
    signals.shift_groups([b], "down")
    assert _names(signals) == ["A", "C", "B", "D"]
    signals.shift_groups([d], "top")
    assert _names(signals) == ["D", "A", "C", "B"]
    signals.shift_groups([d, a], "bottom")
    assert _names(signals) == ["C", "B", "D", "A"]
    # Several groups move together; the one at the edge stays, so a block does not break up.
    signals.shift_groups([c, d], "up")
    assert _names(signals) == ["C", "D", "B", "A"]
    assert signals.shifted_groups([c, d], "top") == signals.groups  # already there: nothing to do


def test_the_group_menu_moves_the_selected_groups_and_greys_out_at_the_edge(panel, signals, groups, monkeypatch):
    from PySide6.QtCore import QPoint

    seen = {}

    def run(wanted):
        def fake_exec(menu, _position):
            seen["actions"] = {action.text(): action.isEnabled() for action in menu.actions() if action.text()}
            return next((action for action in menu.actions() if action.text() == wanted), None)
        return fake_exec

    a, b, c, d = groups
    panel.select_groups([a])
    monkeypatch.setattr(panel, "_exec_menu", run("Move Down"))
    panel._show_menu(QPoint(5, 5))
    assert _names(signals) == ["B", "A", "C", "D"]
    assert panel.selected_groups() == [a]  # the moved group stays selected for the next click
    monkeypatch.setattr(panel, "_exec_menu", run("Move to Top"))
    panel.select_groups([b])
    panel._show_menu(QPoint(5, 5))
    assert seen["actions"]["Move Up"] is False and seen["actions"]["Move to Top"] is False  # B is already first
    assert seen["actions"]["Move Down"] and seen["actions"]["Move to Bottom"]
    panel.select_groups([c, d])
    monkeypatch.setattr(panel, "_exec_menu", run("Move to Top"))
    panel._show_menu(QPoint(5, 5))
    assert _names(signals) == ["C", "D", "B", "A"]
    panel.view.clearSelection()
    monkeypatch.setattr(panel, "_exec_menu", run(""))
    panel._show_menu(QPoint(5, 5))
    assert "Move Up" not in seen["actions"]  # no group selected: no group moves offered


def test_add_message_makes_a_group_of_the_new_signals_with_one_change(signals):
    from can_toolbox.ui.logview.signal_set import SignalSet as Set

    assert isinstance(signals, Set)
    changes = []
    signals.changed.connect(lambda: changes.append(1))
    group, added = signals.add_message("Engine", [RPM, GEAR])
    assert [g.name for g in signals.groups] == ["Engine"] and group is signals.groups[0]
    assert [entry.ref for entry in added] == [RPM, GEAR] and [e.color_index for e in added] == [0, 1]
    assert changes == [1]

    # The same message again adds nothing and says nothing; a new signal joins the group that is there.
    assert signals.add_message("Engine", [RPM, GEAR]) == (group, [])
    assert changes == [1]
    extra = SignalRef(1, 0x100, "Engine", "Torque")
    assert [entry.ref for entry in signals.add_message("Engine", [RPM, extra])[1]] == [extra]
    assert [entry.ref for entry in group.entries] == [RPM, GEAR, extra] and changes == [1, 1]


def test_add_message_leaves_listed_signals_where_they_are_and_makes_no_empty_group(signals):
    loose = signals.add(RPM)
    group, added = signals.add_message("Engine", [RPM, GEAR])
    assert [entry.ref for entry in added] == [GEAR] and signals.root == [loose]
    assert [entry.ref for entry in group.entries] == [GEAR]
    assert signals.add_message("Diag", [CODE, CODE])[1][0].ref == CODE and len(signals.groups) == 2
    none_group, nothing = signals.add_message("Brake", [RPM])
    assert none_group is None and nothing == [] and signals.group_named("Brake") is None


def _lane_shape(lanes):
    return [(type(lane.owner).__name__, [entry.ref.signal for entry in lane.entries]) for lane in lanes]


def test_lanes_follow_layouts_visibility_and_list_order(signals):
    from can_toolbox.canlog.workspace import LAYOUT_ONE_LANE

    assert signals.lanes() == []
    group = signals.new_group("Engine")
    rpm = signals.add(RPM, group)
    gear = signals.add(GEAR, group)
    loose = signals.add(CODE)
    assert _lane_shape(signals.lanes()) == [("Entry", ["Rpm"]), ("Entry", ["Gear"]), ("Entry", ["Code"])]
    assert [lane.owner for lane in signals.lanes()] == [rpm, gear, loose]

    signals.set_layout(group, LAYOUT_ONE_LANE)
    assert _lane_shape(signals.lanes()) == [("Group", ["Rpm", "Gear"]), ("Entry", ["Code"])]
    signals.set_visible(rpm, False)
    assert _lane_shape(signals.lanes()) == [("Group", ["Gear"]), ("Entry", ["Code"])]
    signals.set_visible(gear, False)  # nothing visible: the group has no lane at all
    assert _lane_shape(signals.lanes()) == [("Entry", ["Code"])]
    signals.set_visible(gear, True)
    other = signals.new_group("Other")
    signals.move([loose], other)
    signals.move_groups([other], 0)  # a group moved to the top draws its lanes first
    assert _lane_shape(signals.lanes()) == [("Entry", ["Code"]), ("Group", ["Gear"])]


def test_plot_mode_draws_the_selection_in_lanes(signals):
    from can_toolbox.canlog.workspace import LAYOUT_ONE_LANE

    group = signals.new_group("Engine")
    rpm = signals.add(RPM, group)
    signals.add(GEAR, group)
    loose = signals.add(CODE)
    signals.set_layout(group, LAYOUT_ONE_LANE)
    signals.set_plot_mode(True, [rpm, loose])
    assert _lane_shape(signals.lanes()) == [("Group", ["Rpm"]), ("Entry", ["Code"])]


def test_layout_and_y_range_changes_are_one_change_each_and_default_all_y_keeps_stored_ranges(signals):
    from can_toolbox.canlog.workspace import LAYOUT_ONE_LANE, YRange

    group = signals.new_group("Engine")
    rpm = signals.add(RPM, group)
    changes = []
    signals.changed.connect(lambda: changes.append(1))
    signals.set_layout(group, LAYOUT_ONE_LANE)
    signals.set_layout(group, LAYOUT_ONE_LANE)
    assert changes == [1] and group.layout == LAYOUT_ONE_LANE
    with pytest.raises(ValueError):
        signals.set_layout(group, "stacked")
    signals.set_y_range(rpm, YRange("fixed", 0.0, 8000.0))
    signals.set_y_range(group, YRange("fixed", -1.0, 1.0))
    assert changes == [1, 1, 1]
    signals.default_all_y()
    assert rpm.y_range == YRange("auto", 0.0, 8000.0) and group.y_range == YRange("auto", -1.0, 1.0)
    assert len(changes) == 4
    signals.default_all_y()  # already automatic: nothing to say
    assert len(changes) == 4


def test_the_layout_menu_switches_the_selected_groups_and_a_one_lane_group_is_marked(panel, signals):
    from can_toolbox.canlog.workspace import LAYOUT_ONE_LANE

    group = signals.new_group("Engine")
    signals.add(RPM, group)
    panel.select_groups([group])
    chosen = {}

    def pick(menu, _position):
        layout_menu = next(action.menu() for action in menu.actions() if action.text() == "Layout")
        chosen["items"] = [(action.text(), action.isChecked()) for action in layout_menu.actions()]
        return next(action for action in layout_menu.actions() if action.text() == "One Lane")

    panel._exec_menu = pick
    panel._show_menu(panel.view.visualRect(panel.model.index_of(group)).center())
    assert chosen["items"] == [("Separate Lanes", True), ("One Lane", False)]
    assert group.layout == LAYOUT_ONE_LANE
    index = panel.model.index_of(group)
    assert panel.model.data(index).endswith("≡") and panel.model.data(index, Qt.ItemDataRole.ToolTipRole)


# -- copy --------------------------------------------------------------------------------


def _select(panel, *items):
    from PySide6.QtCore import QItemSelectionModel

    flags = QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows
    for item in items:
        panel.view.selectionModel().select(panel.model.index_of(item), flags)


def _engine_and_code(signals):
    group = signals.new_group("Engine")
    rpm, gear = signals.add(RPM, group), signals.add(GEAR, group)
    code = signals.add(CODE)
    return group, rpm, gear, code


def test_ctrl_c_copies_the_selected_signal_and_group_names_in_list_order(panel, signals):
    from PySide6.QtTest import QTest

    group, _rpm, gear, code = _engine_and_code(signals)
    _select(panel, code, gear, group)
    QApplication.clipboard().clear()
    QTest.keyClick(panel.view, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    assert QApplication.clipboard().text() == "Engine\nGear\nCode"


def test_the_panel_menu_copies_names_or_whole_rows(panel, signals):
    group, rpm, _gear, code = _engine_and_code(signals)
    _select(panel, rpm, code)
    panel._exec_menu = lambda menu, _point: next(action for action in menu.actions() if action.text() == "Copy Name")
    panel._show_menu(panel.view.rect().center())
    assert QApplication.clipboard().text() == "Rpm\nCode"

    panel._exec_menu = lambda menu, _point: next(action for action in menu.actions() if action.text() == "Copy")
    panel._show_menu(panel.view.rect().center())
    shown = [column for column in range(panel.model.columnCount()) if not panel.view.isColumnHidden(column)]
    rows = [line.split("\t") for line in QApplication.clipboard().text().splitlines()]
    assert [row[0] for row in rows] == ["Rpm", "Code"] and all(len(row) == len(shown) for row in rows)
    assert rows[0][1:] == [panel.model.data(panel.model.index_of(rpm).siblingAtColumn(column)) or ""
                           for column in shown[1:]]


# -- column widths -------------------------------------------------------------------


def _shown_panel(app, panel, signals, width: int):
    ref = SignalRef(1, 0x100, "Engine", "A_very_long_signal_name_that_never_fits_in_the_column")
    signals.add(ref)
    signals.add(RPM)
    series = {ref: _series(ref, [0.0, 1.0], [123456.0, 654321.0]), RPM: _series(RPM, [0.0, 1.0], [800.0, 900.0])}
    panel.resize(width, 300)
    panel.show()
    panel.set_view_state(series.get, None, (0.0, 1.0), True, (0.0, 1.0))
    app.processEvents()
    return ref


def _right_edge(panel, column: int) -> int:
    header = panel.view.header()
    return header.sectionViewportPosition(column) + header.sectionSize(column)


def test_value_columns_stay_in_view_at_the_minimum_width(app, panel, signals):
    _shown_panel(app, panel, signals, 260)
    viewport = panel.view.viewport().width()
    assert not panel.view.horizontalScrollBar().isVisible()
    assert panel.view.header().length() <= viewport
    for column in (1, 3):  # Value and Value2
        assert 0 < panel.view.header().sectionSize(column) and _right_edge(panel, column) <= viewport
        assert panel.view.header().sectionSize(column) >= 40


def test_the_name_takes_the_free_width(app, panel, signals):
    _shown_panel(app, panel, signals, 700)
    header = panel.view.header()
    assert header.length() == panel.view.viewport().width()
    assert header.sectionSize(0) > 200
    panel.resize(500, 300)
    app.processEvents()
    assert header.length() == panel.view.viewport().width()


def test_a_name_width_the_user_dragged_wins_and_is_saved(app, signals, tmp_path):
    settings = QSettings(str(tmp_path / "widths.ini"), QSettings.Format.IniFormat)
    first = SignalPanel(signals, TextBinder("en"), settings)
    _shown_panel(app, first, signals, 600)
    first.view.header().resizeSection(0, 150)  # as a drag does
    first.resize(640, 300)
    first.refresh_values()
    app.processEvents()
    assert first.view.header().sectionSize(0) == 150
    second = SignalPanel(SignalSet(), TextBinder("en"), settings)
    second.resize(700, 300)
    second.show()
    app.processEvents()
    assert second.view.header().sectionSize(0) == 150
    for widget in (first, second):
        widget.deleteLater()
    app.processEvents()


def test_a_value_is_in_the_tooltip_and_numbers_sit_right_in_the_mono_font(app, panel, signals):
    ref = _shown_panel(app, panel, signals, 260)
    index = panel.model.index_of(signals.entry_for(ref)).siblingAtColumn(1)
    tip = panel.model.data(index, Qt.ItemDataRole.ToolTipRole)
    assert "123456" in tip and ref.signal in tip
    name_tip = panel.model.data(index.siblingAtColumn(0), Qt.ItemDataRole.ToolTipRole)
    assert ref.signal in name_tip
    assert Qt.AlignmentFlag(panel.model.data(index, Qt.ItemDataRole.TextAlignmentRole)) & Qt.AlignmentFlag.AlignRight
    assert panel.model.data(index, Qt.ItemDataRole.FontRole).family() == app_theme.mono_font().family()


def test_long_values_leave_the_name_readable(app, panel, signals):
    signals.add(RPM)
    panel.resize(260, 300)
    panel.show()
    series = {RPM: _series(RPM, [0.0, 1.0], [876.75, 3427.5], "rpm")}
    panel.set_view_state(series.get, None, (0.0, 1.0), False, (0.0, 1.0))
    app.processEvents()
    header = panel.view.header()
    assert header.sectionSize(0) >= 90  # the indentation and the check box take a third of it
    assert header.length() <= panel.view.viewport().width()


def _cut_numbers(panel) -> list[tuple[str, str]]:
    """The shown value cells whose number does not fit its column."""
    metrics = QFontMetrics(panel.model.mono)
    header = panel.view.header()
    cut = []
    for values in panel.model.values.values():
        for column in range(1, panel.model.columnCount()):
            text = values[column - 1]
            if text and not panel.view.isColumnHidden(column) \
                    and header.sectionSize(column) < metrics.horizontalAdvance(text):
                cut.append((panel.model.headers[column], text))
    return cut


@pytest.fixture
def themed(app):
    """The app's own fonts and style, which the widths are measured with."""
    style, palette, sheet, font = app.style().objectName(), app.palette(), app.styleSheet(), app.font()
    app_theme.configure_appearance(app, "light")
    yield
    app.setStyle(style)
    app.setPalette(palette)
    app.setStyleSheet(sheet)
    app.setFont(font)


@pytest.mark.parametrize("width", [260, 300, 340])
def test_min_and_max_give_way_before_the_name_and_no_number_is_cut(app, themed, panel, signals, width):
    ref = SignalRef(1, 0x100, "Engine", "BrakePressure")
    signals.add(ref)
    for column in (4, 5):
        panel.view.setColumnHidden(column, False)
    panel.resize(width, 300)
    panel.show()
    series = {ref: _series(ref, [0.0, 1.0], [876.75, 3427.25], "rpm")}
    panel.set_view_state(series.get, None, (0.0, 1.0), False, (0.0, 1.0))
    app.processEvents()
    header = panel.view.header()
    room = header.sectionSize(0) - panel.view.indentation() - 24  # the check box
    wanted = QFontMetrics(panel.view.font()).horizontalAdvance("BrakePressur")
    # The name has its twelve characters, or nothing is left that could give way to it.
    assert room >= wanted or (panel.view.isColumnHidden(4) and panel.view.isColumnHidden(5))
    assert not panel.view.isColumnHidden(1) and not _cut_numbers(panel)
    assert header.length() <= panel.view.viewport().width()


def test_a_column_that_gave_way_comes_back_and_the_saved_choice_is_untouched(app, themed, signals, tmp_path):
    settings = QSettings(str(tmp_path / "squeeze.ini"), QSettings.Format.IniFormat)
    ref = SignalRef(1, 0x100, "Engine", "BrakePressure")
    signals.add(ref)
    series = {ref: _series(ref, [0.0, 1.0], [876.75, 3427.25], "rpm")}
    first = SignalPanel(signals, TextBinder("en"), settings)
    for column in (4, 5):
        first.view.setColumnHidden(column, False)
    first.resize(260, 300)
    first.show()
    first.set_view_state(series.get, None, (0.0, 1.0), False, (0.0, 1.0))
    app.processEvents()
    assert first.view.isColumnHidden(4) and first.view.isColumnHidden(5)
    first.select_entries([signals.entry_for(ref)])
    assert len(first.selected_rows()[0]) == 5  # copying still gives Signal, Value, Min, Max and Unit
    first.view.header().moveSection(4, 5)  # any change of layout saves it, squeezed columns and all
    second = SignalPanel(signals, TextBinder("en"), settings)
    second.resize(700, 300)
    second.show()
    second.set_view_state(series.get, None, (0.0, 1.0), False, (0.0, 1.0))
    app.processEvents()
    assert not second.view.isColumnHidden(4) and not second.view.isColumnHidden(5)
    first.resize(700, 300)
    app.processEvents()
    assert not first.view.isColumnHidden(4) and not first.view.isColumnHidden(5) and not _cut_numbers(first)
    for widget in (first, second):
        widget.deleteLater()
    app.processEvents()


def test_a_squeezed_column_stays_hidden_until_the_panel_grows(app, themed, signals, tmp_path):
    """Its header is as wide hidden as shown: it does not come back at the same width and leave again."""
    ref = SignalRef(1, 0x100, "Engine", "BrakePressure")
    signals.add(ref)
    series = {ref: _series(ref, [0.0, 1.0], [1.0, 2.0])}  # numbers narrower than any header
    panel = SignalPanel(signals, TextBinder("en"), QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    for column in (4, 5, 7, 8):
        panel.view.setColumnHidden(column, False)
    panel.show()
    panel.set_view_state(series.get, None, (0.0, 1.0), False, (0.0, 1.0))
    for width in range(260, 560, 4):
        panel.resize(width, 300)
        app.processEvents()
        states = []
        for _ in range(3):
            panel.refresh_values()
            states.append([panel.view.isColumnHidden(column) for column in (4, 5, 7, 8)])
        assert states[0] == states[1] == states[2], width
    panel.deleteLater()
    app.processEvents()


def test_saving_the_header_does_not_refit_in_the_middle(app, themed, panel, signals, monkeypatch):
    ref = SignalRef(1, 0x100, "Engine", "BrakePressure")
    signals.add(ref)
    for column in (4, 5):
        panel.view.setColumnHidden(column, False)
    panel.resize(260, 300)
    panel.show()
    series = {ref: _series(ref, [0.0, 1.0], [876.75, 3427.25], "rpm")}
    panel.set_view_state(series.get, None, (0.0, 1.0), False, (0.0, 1.0))
    app.processEvents()
    squeezed = sorted(panel._squeezed)
    header = panel.view.header()
    save_state = header.saveState

    hidden_when_saved = []

    def save_while_the_view_resizes():
        panel.eventFilter(panel.view.viewport(), QEvent(QEvent.Type.Resize))  # a scroll bar coming or going
        hidden_when_saved.extend(column for column in squeezed if panel.view.isColumnHidden(column))
        return save_state()

    monkeypatch.setattr(header, "saveState", save_while_the_view_resizes)
    panel._save_header()
    assert hidden_when_saved == []  # the saved layout is the user's choice
    assert squeezed and sorted(panel._squeezed) == squeezed
    assert all(panel.view.isColumnHidden(column) for column in squeezed)



def _group_rows_open(panel, signals):
    return [panel.view.isExpanded(panel.model.index(row, 0)) for row in range(len(signals.groups))]


def test_moving_a_signal_keeps_every_group_open_or_closed_as_it_was(panel, signals):

    panel.resize(400, 400)
    panel.show()
    first, second = signals.new_group("Engine"), signals.new_group("Body")
    signals.add(RPM, first)
    signals.add(GEAR, first)
    signals.add(CODE, second)
    QApplication.processEvents()
    assert _group_rows_open(panel, signals) == [True, True]

    # A drop inside the list resets the model; no group may fold up because of it.
    target = panel.model.index(1, 0)  # "Body"
    assert panel.model.dropMimeData(refs_to_mime([GEAR]), Qt.DropAction.MoveAction, -1, 0, target)
    QApplication.processEvents()
    assert _group_rows_open(panel, signals) == [True, True]
    assert [entry.ref for entry in second.entries] == [CODE, GEAR]

    # A group the user closed stays closed through the next move, and comes back open when they open it.
    panel.view.collapse(panel.model.index(0, 0))
    assert first.expanded is False
    assert panel.model.dropMimeData(refs_to_mime([CODE]), Qt.DropAction.MoveAction, -1, 0, panel.model.index(0, 0))
    QApplication.processEvents()
    assert CODE in [entry.ref for entry in first.entries]  # moved into the closed group
    assert _group_rows_open(panel, signals) == [False, True]
    signals.add(SignalRef(1, 0x300, "Misc", "Temp"), second)
    QApplication.processEvents()
    assert _group_rows_open(panel, signals) == [False, True]
    panel.view.expand(panel.model.index(0, 0))
    assert first.expanded is True
