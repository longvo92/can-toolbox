"""Graphics v2: many signals on screen, what is not on screen costs nothing, and the tabs' own tools."""
# ruff: noqa: F811 - the window fixtures are imported from test_logview_window and requested by name

from __future__ import annotations

import json

import pytest

pytest.importorskip("PySide6.QtCore")
import pyqtgraph as pg  # noqa: E402
from PySide6.QtCore import QRect  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from can_toolbox.canlog.workspace import load_workspace, save_workspace  # noqa: E402
from tests import graphics_fixture as fixture  # noqa: E402
from tests.test_logview_window import (  # noqa: E402, F401 - fixtures
    _load,
    app,
    legacy,
    settings,
    wait_until,
)

pytestmark = pytest.mark.gui


@pytest.fixture
def window(app, settings, legacy, tmp_path):
    from can_toolbox.ui.main_window import MainWindow

    blf, dbc = fixture.write(tmp_path)
    settings.setValue("logview/dbc_assignments", json.dumps([[str(dbc), 0]]))
    viewer = MainWindow(settings, legacy=legacy)
    viewer.resize(1366, 728)
    viewer.show()
    _load(viewer, blf)
    yield viewer
    viewer.wait_for_workers()
    viewer.close()
    viewer.deleteLater()
    app.processEvents()


def _settle(window):
    wait_until(lambda: not window.is_decoding())
    QApplication.processEvents()


def _add_groups(window, groups=fixture.GROUPS):
    with window.signals.batch():
        for group in groups:
            window.signals.add_message(group, [fixture.ref(group, n) for n in range(fixture.SIGNALS_PER_GROUP)])
    _settle(window)


def _plot_items(graph) -> int:
    return sum(isinstance(item, pg.PlotItem) for item in graph.canvas.scene().items())


def _lane_of(graph, ref):
    return next(view for view in graph._order if view.series.ref == ref)


def test_a_hundred_signals_draw_only_the_lanes_on_screen(window):
    _add_groups(window)
    graph = window.graph
    capacity = graph.lane_capacity()
    assert graph.lane_count() == 100 and capacity < 20
    assert len(graph._order) == capacity
    assert _plot_items(graph) <= capacity + 1  # and the marker strip
    assert graph.lane_scrollbar.isVisible()

    built = {id(view.plot) for view in (*graph._order, *graph._pool)}
    for first in (1, 7, 50, 99, 3, 0):
        graph.scroll_lanes(first)
        QApplication.processEvents()
        assert _plot_items(graph) <= capacity + 1
    after = {id(view.plot) for view in (*graph._order, *graph._pool)}
    assert len(built | after) <= capacity + 4, "scrolling built new plots"


def test_scrolling_keeps_the_time_range_cursors_and_a_hand_zoom(window):
    _add_groups(window)
    graph = window.graph
    graph.set_x_range(10.0, 40.0)
    graph.restore_cursors(12.0, 25.0, True)
    graph._order[0].plot.setYRange(5.0, 9.0, padding=0)
    graph.scroll_lanes(60)
    QApplication.processEvents()
    assert all(view.cursors[0].value() == 12.0 and view.cursors[1].value() == 25.0 for view in graph._order)
    graph.scroll_lanes(0)
    QApplication.processEvents()
    assert graph.x_range() == (10.0, 40.0)
    assert graph._order[0].plot.viewRange()[1] == pytest.approx([5.0, 9.0])


def test_the_last_lane_is_reached_by_selecting_its_signal(window):
    _add_groups(window)
    target = fixture.ref("Climate", 9)
    window.graph.set_focus_ref(target)
    QApplication.processEvents()
    assert _lane_of(window.graph, target) is window.graph._order[-1]


def test_markers_sit_on_real_samples_and_never_in_a_gap(window):
    _add_groups(window, ("Braking", "Climate"))
    graph = window.graph
    sparse = fixture.ref("Climate", 0)
    graph.reveal(sparse)
    graph.set_x_range(0.0, 60.0)
    QApplication.processEvents()
    view = _lane_of(graph, sparse)
    times, values = view.curves[0].markers.getData()
    assert list(times) == list(view.series.time) and list(values) == list(view.series.values)

    dense = fixture.ref("Braking", 0)
    graph.reveal(dense)
    QApplication.processEvents()
    view = _lane_of(graph, dense)
    assert view.curves[0].markers.getData()[0] is None or not len(view.curves[0].markers.getData()[0])
    graph.set_x_range(19.0, 21.0)
    QApplication.processEvents()
    times = view.curves[0].markers.getData()[0]
    assert len(times) and set(times.tolist()) <= set(view.series.time.tolist())
    assert not [t for t in times if fixture.GAP[0] + 0.05 < t < fixture.GAP[1] - 0.05]


def test_a_hidden_tab_is_not_drawn(window, monkeypatch):
    _add_groups(window, ("Powertrain",))
    first = window.pages.current
    window.pages.add()
    drawn = []
    monkeypatch.setattr(first.graph, "show_lanes", lambda plans: drawn.append(plans))
    first.signals.set_visible(first.signals.entries()[0], False)
    window.plot_signal(fixture.ref("Battery", 1))
    _settle(window)
    assert not drawn and first.stale


def test_six_tabs_of_a_hundred_signals_draw_only_the_one_on_screen(window, monkeypatch):
    _add_groups(window)
    everything = window.pages.current
    window.pages.rename(everything, "All")
    built = []
    for name, group in (("Powertrain", "Powertrain"), ("Battery", "Battery"), ("Thermal", "Thermal"),
                        ("Braking", "Braking"), ("E-drive", "EDrive")):
        window.pages.add(name)
        _add_groups(window, (group,))
        built.append(window.pages.current)
    assert [window.pages.title(page) for page in (everything, *built)] == [
        "All", "Powertrain", "Battery", "Thermal", "Braking", "E-drive"]

    drawn = []
    for page in (everything, *built[:-1]):
        monkeypatch.setattr(page.graph, "show_lanes", lambda plans, page=page: drawn.append(page))
    window.signals.set_visible(window.signals.entries()[0], False)  # a change on the tab on screen
    QApplication.processEvents()
    assert not drawn, "a hidden tab was drawn"

    monkeypatch.undo()
    for page, count in ((everything, 100), *((page, 10) for page in built[:-1]), (built[-1], 9)):
        window.pages.set_current(page)
        _settle(window)
        assert page.graph.lane_count() == count
        assert len(page.graph._order) <= min(count, page.graph.lane_capacity())


def test_a_measurement_caps_what_is_drawn_without_unticking(window):
    _add_groups(window)
    window.signals.set_limit(20)
    QApplication.processEvents()
    assert window.graph.lane_count() == 20
    assert all(entry.visible for entry in window.signals.entries())
    saved = window.current_workspace().graphics[0]
    assert all(plotted.visible for group in saved.groups for plotted in group.signals)
    window.signals.set_limit(None)
    QApplication.processEvents()
    assert window.graph.lane_count() == 100


def test_graphics_focus_hides_the_list_and_gives_its_width_back(window):
    _add_groups(window, ("Powertrain",))
    first = window.pages.current
    width = first.splitter.sizes()[0]
    trace = window.trace_dock.geometry()
    window.focus_action.trigger()
    window.pages.add()
    QApplication.processEvents()
    assert not window.signal_panel.isVisible() and window.trace_dock.geometry() == trace  # a new tab too
    window.focus_action.trigger()
    window.pages.set_current(first)
    QApplication.processEvents()
    assert first.panel.isVisible() and first.splitter.sizes()[0] == pytest.approx(width, abs=2)


def test_the_trace_floats_at_first(window):
    assert window.trace_dock.isFloating() and window.trace_dock.isVisible()


def test_a_floating_panel_is_brought_back_on_a_screen():
    from can_toolbox.ui.logview.window import fit_on_screens

    screen = QRect(0, 0, 1366, 728)
    left = QRect(-1920, 0, 1920, 1080)
    for frame in (QRect(-1800, 100, 900, 600), QRect(-400, 60, 900, 600)):
        assert fit_on_screens(frame, [screen, left]) == frame
    assert fit_on_screens(QRect(10, 10, 640, 560), [screen]) == QRect(10, 10, 640, 560)
    assert fit_on_screens(QRect(2000, 100, 640, 560), [screen]) == QRect(726, 100, 640, 560)
    assert fit_on_screens(QRect(-50, 700, 2000, 900), [screen]) == screen


def test_search_shows_matches_and_commands_act_on_what_is_shown(window):
    _add_groups(window, ("Powertrain", "Battery"))
    panel = window.signal_panel
    panel.search.setText("_07")
    assert [entry.ref.signal for entry in panel.matching_entries()] == ["Powertrain_07", "Battery_07"]
    panel.view.selectAll()
    assert {entry.ref.signal for entry in panel.selected_entries()} <= {"Powertrain_07", "Battery_07"}
    window.signals.set_entries_visible(panel.matching_entries(), False)
    QApplication.processEvents()
    assert sum(not entry.visible for entry in window.signals.entries()) == 2
    assert len(panel.matching_entries()) == 2  # the search survives the rebuild
    panel.search.clear()
    assert len(panel.matching_entries()) == 20


def test_copy_move_and_duplicate_lose_nothing(window):
    _add_groups(window, ("Powertrain", "Battery"))
    first = window.pages.current
    powertrain = first.signals.groups[0]
    window._transfer_signals(first, None, False, entries=powertrain.entries[:3], groups=[])
    second = window.pages.pages[1]
    assert len(second.signals) == 3 and len(first.signals) == 20
    window._transfer_signals(first, second, True, entries=powertrain.entries[:5], groups=[])
    assert len(second.signals) == 5 and len(first.signals) == 18  # the three listed there already stayed
    window._transfer_signals(first, second, True, entries=[], groups=[first.signals.groups[1]])
    assert [group.name for group in first.signals.groups] == ["Powertrain"]
    assert len(second.signals) == 15

    copy = window._duplicate_page(second)
    assert [(e.ref, e.color_index, e.visible) for e in copy.signals.entries()] == \
        [(e.ref, e.color_index, e.visible) for e in second.signals.entries()]
    assert copy.signals.entries()[0] is not second.signals.entries()[0]


def test_tabs_share_time_and_cursors_until_told_not_to(window, tmp_path):
    _add_groups(window, ("Powertrain",))
    first = window.pages.current
    second = window.pages.add()
    window.graph.set_x_range(10.0, 20.0)
    window.graph.restore_cursors(11.0, 12.0, True)
    window.pages.set_current(first)
    assert window.graph.x_range() == pytest.approx((10.0, 20.0)) and window.graph.cursor_time[0] == 11.0

    window.sync_tabs_action.trigger()
    window.pages.set_current(second)
    window.graph.set_x_range(30.0, 40.0)
    window.graph.restore_cursors(31.0, 32.0, True)
    window.pages.set_current(first)
    assert window.graph.x_range() == pytest.approx((10.0, 20.0)) and window.graph.cursor_time[0] == 11.0

    path = save_workspace(tmp_path / "tabs.cantoolbox.json", window.current_workspace())
    loaded = load_workspace(path)
    assert not loaded.sync_tabs and loaded.graphics[1].cursors == (31.0, 32.0) and loaded.graphics[1].measure

    window.sync_tabs_action.trigger()
    data = json.loads(save_workspace(path, window.current_workspace()).read_text(encoding="utf-8"))
    assert "sync" not in data["graph"]  # a default workspace keeps the shape older versions wrote
    assert not any("cursors" in page for page in data["graph"]["pages"])


def test_export_dialog_says_what_it_will_write(window, tmp_path):
    from can_toolbox.ui.logview.export_dialog import ExportDialog

    view = window.view
    dialog = ExportDialog(window, window._binder, settings=window._settings, duration=60.0, cursors=(19.0, 24.0),
                          filtered_count=len(view.rows), total_count=len(view.order), folder=str(tmp_path),
                          base_name="cut", view=view)
    try:
        assert "19.000 – 24.000 s" in dialog.summary_label.text() and "CAN 1" in dialog.summary_label.text()
        assert dialog.definitions_card.isHidden()
        dialog.definitions_input.setText("kept.xlsx")
        dialog.format_inputs["signals"].setChecked(True)
        assert not dialog.definitions_card.isHidden() and dialog.definitions_input.text() == "kept.xlsx"
        dialog.whole.setChecked(True)
        assert f"{len(view.order):,} frames" in dialog.summary_label.text()
    finally:
        dialog.deleteLater()
