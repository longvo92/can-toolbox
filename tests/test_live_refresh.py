"""A refresh of a running measurement changes what is on screen in place: no plot item and no table cell is made
again for what is already there."""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("can")

import pyqtgraph as pg  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QTableWidgetItem  # noqa: E402

from can_toolbox.canlog.refs import SignalRef  # noqa: E402
from can_toolbox.ui.logview import panels  # noqa: E402
from tests.live_fake import FIRST_ID, live_run  # noqa: E402

pytestmark = pytest.mark.gui

MESSAGES, SIGNALS = 30, 4


@pytest.fixture
def run():
    with live_run(frames=60_000, messages=MESSAGES, signals=SIGNALS, ticks_ahead=40) as live:
        yield live


def _advance(run) -> None:
    run.capture.advance(500)
    run.online.view.extend(run.capture.snapshot())


def _count(monkeypatch, owner, name: str) -> list:
    """Count the constructions of ``owner.name`` from now on."""
    made = []
    real = getattr(owner, name)

    class Counting(real):
        def __init__(self, *args, **kwargs) -> None:
            made.append(name)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(owner, name, Counting)
    return made


def _spy(monkeypatch, owner, name: str) -> list:
    calls = []
    real = getattr(owner, name)

    def spy(*args, **kwargs):
        calls.append(name)
        return real(*args, **kwargs)

    monkeypatch.setattr(owner, name, spy)
    return calls


def _newest_on_screen(graph) -> float:
    return max(float(curve.curve.getData()[0][-1]) for lane in graph._order for curve in lane.curves)


def test_a_graph_tick_with_the_same_lanes_keeps_its_items_and_draws_once(run, monkeypatch):
    graph = run.window.graph
    made = _count(monkeypatch, pg, "PlotDataItem")
    drawn = _spy(monkeypatch, graph, "_refresh_lanes")
    for _ in range(3):
        _advance(run)
        before = _newest_on_screen(graph)
        drawn.clear()
        run.online._graph()
        assert len(drawn) == 1
        assert _newest_on_screen(graph) > before  # the curves did get the new samples
    assert made == []
    run.window.plot_signal(SignalRef(1, FIRST_ID + SIGNALS, f"Msg{SIGNALS}", f"Sig{SIGNALS}"), quiet=True)
    assert made and len(graph.series) == SIGNALS + 1  # the counter does see new items


def test_a_first_gap_adds_only_the_dashed_item_below_the_markers(run, monkeypatch):
    from can_toolbox.ui.graphics import LanePlan

    graph = run.window.graph
    lane = graph._order[0]
    entry, series = lane.members[0]
    assert lane.curves[0].dashed is None
    keep = np.ones(len(series.time), np.bool_)
    keep[len(keep) // 2 : len(keep) // 2 + 20] = False  # samples missing in the middle
    holed = dataclasses.replace(series, time=series.time[keep], values=series.values[keep])
    assert len(holed.gaps())
    made = _count(monkeypatch, pg, "PlotDataItem")
    plans = [LanePlan(view.owner, ((entry, holed),) if view is lane else view.members, view.y_range)
             for view in graph._order]
    graph.show_lanes(plans)
    assert len(made) == 1
    curve = graph._order[0].curves[0]
    children = curve.curve.parentItem().childItems()
    assert children.index(curve.curve) < children.index(curve.dashed) < children.index(curve.markers)
    made.clear()
    graph.show_lanes([LanePlan(view.owner, ((entry, series),) if view.owner is lane.owner else view.members,
                               view.y_range) for view in graph._order])
    emptied = curve.dashed.getData()[0]
    assert made == [] and (emptied is None or not len(emptied))  # the hole is gone, the item is only emptied


def _table(run):
    table = run.window.statistics
    table.sortByColumn(3, Qt.SortOrder.DescendingOrder)  # by count, not the order the rows were filled in
    return table


def _row_of(table, key: str) -> int:
    return next(row for row in range(table.rowCount()) if table.item(row, 1).text() == key)


def test_a_statistics_tick_with_the_same_messages_writes_only_the_values(run, monkeypatch):
    table = _table(run)
    key = table.item(7, 1).text()
    table.setCurrentCell(7, 2)
    bar = table.verticalScrollBar()
    bar.setValue(3)
    scrolled = bar.value()
    run.online._statistics()
    made = _count(monkeypatch, panels, "QTableWidgetItem")
    measured = _spy(monkeypatch, table, "resizeColumnsToContents")
    before = table.item(_row_of(table, key), 3).data(Qt.ItemDataRole.DisplayRole)
    _advance(run)
    run.online._statistics()
    assert made == [] and measured == []
    assert table.item(_row_of(table, key), 3).data(Qt.ItemDataRole.DisplayRole) > before
    assert table.item(table.currentRow(), 1).text() == key and table.currentColumn() == 2
    assert bar.value() == scrolled
    assert table.horizontalHeader().sortIndicatorSection() == 3
    counts = [table.item(row, 3).data(Qt.ItemDataRole.DisplayRole) for row in range(table.rowCount())]
    assert counts == sorted(counts, reverse=True)


def test_a_new_message_fills_the_table_again(run, monkeypatch):
    table = run.window.statistics
    made = _count(monkeypatch, panels, "QTableWidgetItem")
    measured = _spy(monkeypatch, table, "resizeColumnsToContents")
    stats = run.online.view.statistics()
    panels.fill_statistics(table, stats + [dataclasses.replace(stats[-1], key=0x7F0, name="New")])
    assert made and measured and table.rowCount() == MESSAGES + 1


def test_a_value_that_outgrows_its_column_widens_it(run):
    table = run.window.statistics
    stats = run.online.view.statistics()
    panels.fill_statistics(table, stats)
    width = table.columnWidth(3)
    panels.fill_statistics(table, [dataclasses.replace(item, count=10**18) for item in stats])
    assert table.columnWidth(3) > width


def test_a_fill_that_failed_half_way_is_done_over(run, monkeypatch):
    table = run.window.statistics
    stats = run.online.view.statistics()
    panels.fill_statistics(table, stats)
    changed = [dataclasses.replace(item, count=item.count + 1000) for item in stats]
    written = []

    def fail(self, *args):
        written.append(1)
        if len(written) > 5:
            raise RuntimeError("half way")
        QTableWidgetItem.setData(self, *args)

    monkeypatch.setattr(QTableWidgetItem, "setData", fail)
    with pytest.raises(RuntimeError):
        panels.fill_statistics(table, changed)
    monkeypatch.undo()
    made = _count(monkeypatch, panels, "QTableWidgetItem")
    panels.fill_statistics(table, changed)
    assert made  # nothing of the broken fill is trusted
    shown = sorted(table.item(row, 3).data(Qt.ItemDataRole.DisplayRole) for row in range(table.rowCount()))
    assert shown == sorted(item.count for item in changed)


def test_the_channel_table_is_updated_in_place(run, monkeypatch):
    window = run.window
    window.statistics_tabs.setCurrentWidget(window.channel_panel)
    window._channels_dirty = True
    window._refresh_statistics()
    table = window.channel_statistics
    assert table.rowCount() == 1
    before = table.item(0, 1).data(Qt.ItemDataRole.DisplayRole)
    made = _count(monkeypatch, panels, "QTableWidgetItem")
    _advance(run)
    run.online._statistics()
    assert made == [] and table.item(0, 1).data(Qt.ItemDataRole.DisplayRole) == before + 500


def test_a_graph_tick_works_out_the_signal_values_once(run, monkeypatch):
    panel = run.window.signal_panel
    worked = _spy(monkeypatch, panel, "refresh_values")
    for _ in range(3):
        _advance(run)
        worked.clear()
        run.online._graph()
        run.app.processEvents()  # the range change is reported after the tick
        assert len(worked) == 1
    run.window.graph.set_cursor(run.window.view.order_times[-1] / 1e9 - 1.0)
    run.window.graph.cursors_changed.emit()
    assert len(worked) > 1  # moving a cursor still updates the values


def test_sample_markers_that_stay_hidden_are_not_filled_again(run, monkeypatch):
    graph = run.window.graph
    filled = []
    for lane in graph._order:
        for curve in lane.curves:
            filled.append(_spy(monkeypatch, curve.markers, "setData"))
    _advance(run)
    run.online._graph()
    assert not any(filled)  # hundreds of samples in a lane: no room for markers
    run.online.follow = False
    low, high = graph.x_range()
    graph.set_x_range(high - 0.1, high)
    assert all(filled)  # zoomed in, they appear
    assert all(len(curve.markers.getData()[0]) for lane in graph._order for curve in lane.curves)
    graph.set_x_range(low, high)
    assert all(not _points(curve.markers) for lane in graph._order for curve in lane.curves)


def _points(item) -> int:
    x = item.getData()[0]
    return 0 if x is None else len(x)


def test_statistics_of_new_frames_are_added_without_a_pass_per_message(run, monkeypatch):
    passes = _spy(monkeypatch, np, "diff")
    _advance(run)  # 500 new frames of 30 messages
    assert len(passes) <= 5, len(passes)
