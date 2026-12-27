# ruff: noqa: F811  (fixtures imported from test_logview_window)
"""A laptop screen: the filter row, the trace columns, the signal list and the window size.

The widths are compared with each other, not with pixel values: the test fonts are far wider than the app's.
"""

from __future__ import annotations

import gc
import weakref

import pytest

pytest.importorskip("PySide6.QtCore")
from PySide6.QtCore import QSize  # noqa: E402
from PySide6.QtGui import QFontMetrics  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from can_toolbox.ui.logview.panels import CELL_MARGIN, EIGHT_BYTES, NAME_WIDTHS, build_trace_view  # noqa: E402
from can_toolbox.ui.logview.trace import DATA_COLUMN, NAME_COLUMN, TraceModel  # noqa: E402
from can_toolbox.ui.logview.window import MINIMUM_SIZE, initial_size  # noqa: E402
from tests.test_logview_window import (  # noqa: E402,F401  (fixtures and helpers)
    _load,
    app,
    legacy,
    log_files,
    settings,
    window,
)

pytestmark = pytest.mark.gui


def _show(window, width=1600, height=900):
    window.resize(width, height)
    window.show()
    QApplication.processEvents()


def _row_width(window, width):
    window.filter_area.setFixedWidth(width)
    QApplication.processEvents()


def _controls(filters):
    return (filters.time_input, filters.find_prev_button, filters.find_next_button, filters.filters_button,
            filters.filter_button, filters.find_button)


def _menu(filters):
    filters._fill_more_menu()
    return {action.text(): action for action in filters.more_menu.actions()}


def _narrow_until(window, done):
    for width in range(2400, 100, -10):
        _row_width(window, width)
        if done():
            return width
    raise AssertionError("the row never got there")


def test_a_narrow_filter_row_moves_controls_into_a_menu_before_it_clips(window):
    _show(window)
    filters, bar = window.filters, window.filter_area.horizontalScrollBar()
    seen: dict[int, tuple] = {}
    for _turn in range(3):  # the same width gives the same row, however often it went narrow and wide
        for width in (2400, 1100, 900, 700, 500, 700, 900, 1100, 2400):
            _row_width(window, width)
            hidden = tuple(widget.isHidden() for widget in _controls(filters))
            assert seen.setdefault(width, hidden) == hidden
            assert not filters.search_input.isHidden() and not filters.mode_input.isHidden()
            assert filters.more_button.isHidden() == (not any(hidden))
            if bar.maximum():  # it scrolls only once nothing is left to move
                assert all(hidden)
    assert not any(seen[2400]) and all(seen[500])


def test_the_menu_of_a_narrow_row_works_the_hidden_controls(window, log_files):
    _show(window)
    _load(window, log_files[0])  # without a log the controls are disabled, in the menu too
    filters = window.filters
    _narrow_until(window, lambda: all(widget.isHidden() for widget in _controls(filters)))

    actions = _menu(filters)
    assert {"Filter", "Find", "Find Previous", "Find Next", "Show", "Time"} <= set(actions)
    actions["Find"].trigger()
    assert filters.find_button.isChecked() and not filters.filter_button.isChecked()
    _menu(filters)["Time"].menu().actions()[1].trigger()
    assert filters.time_input.currentData() == "absolute"
    assert _menu(filters)["Show"].menu() is filters.filters_menu

    window.set_gui_language("vi")
    QApplication.processEvents()
    assert filters.more_button.accessibleName() == "Thêm điều khiển"
    assert "Thời gian" in _menu(filters)


def test_a_show_button_with_filters_on_stays_longer(window):
    _show(window)
    filters = window.filters
    _narrow_until(window, filters.filter_button.isHidden)
    assert filters.filters_button.isHidden()

    filters.set_errors(False)
    _row_width(window, 2400)
    _narrow_until(window, filters.filter_button.isHidden)
    assert not filters.filters_button.isHidden()


def test_the_name_column_leaves_its_room_to_the_data_without_a_dbc(window, log_files):
    window.dbc_assignments = []
    _show(window, 2400, 900)
    _load(window, log_files[0])
    trace = window.trace
    error_frame = QFontMetrics(trace.font()).horizontalAdvance("Error Frame") + 2 * CELL_MARGIN
    eight = QFontMetrics(window.model.mono_font()).horizontalAdvance(EIGHT_BYTES) + 2 * CELL_MARGIN

    assert trace.columnWidth(NAME_COLUMN) == error_frame
    assert trace.columnWidth(DATA_COLUMN) >= eight
    assert window.pinned_panel.trace.columnWidth(DATA_COLUMN) == trace.columnWidth(DATA_COLUMN)

    _show(window, 900, 600)  # less room than eight bytes need: they keep their width, the table scrolls
    assert trace.columnWidth(DATA_COLUMN) == eight


def test_a_dbc_widens_the_name_column_and_a_dragged_width_stays(window, log_files):
    _show(window, 2400, 900)
    _load(window, log_files[0])
    trace = window.trace
    assert NAME_WIDTHS[0] <= trace.columnWidth(NAME_COLUMN) <= NAME_WIDTHS[1]

    trace.horizontalHeader().resizeSection(NAME_COLUMN, 333)
    for width in (900, 1600, 2400):
        _show(window, width)
        assert trace.columnWidth(NAME_COLUMN) == 333


def test_an_empty_signal_list_takes_no_width_and_gets_its_width_back(window):
    _show(window)
    splitter, signals = window.pages.current.splitter, window.signals
    assert splitter.sizes()[0] == 0

    group = signals.new_group("Speed")
    QApplication.processEvents()
    assert splitter.sizes()[0] >= window.signal_panel.minimumWidth()

    total = sum(splitter.sizes())
    splitter.setSizes([total // 2, total - total // 2])
    dragged = splitter.sizes()[0]
    signals.new_group("Torque")  # not the first addition: nothing moves
    assert splitter.sizes()[0] == dragged

    signals.delete_group(signals.groups[1])
    signals.delete_group(group)
    QApplication.processEvents()
    assert splitter.sizes()[0] == 0
    signals.new_group("Speed")
    QApplication.processEvents()
    assert splitter.sizes()[0] == dragged


def test_a_list_filled_in_a_narrow_window_does_not_keep_most_of_a_wide_one(window):
    _show(window)
    window.resize(1280, 720)
    QApplication.processEvents()
    window.signals.new_group("Speed")  # at its minimum width here, a large part of the tab
    window.resize(2200, 800)
    QApplication.processEvents()
    sizes = window.pages.current.splitter.sizes()
    assert sizes[0] >= window.signal_panel.minimumWidth() and sizes[0] < 0.3 * sum(sizes)


def test_a_signal_list_the_user_closed_stays_closed_and_tabs_are_independent(window):
    _show(window)
    first, signals = window.pages.current.splitter, window.signals
    group = signals.new_group("Speed")
    QApplication.processEvents()
    first.setSizes([0, sum(first.sizes())])
    signals.delete_group(group)
    signals.new_group("Speed")
    QApplication.processEvents()
    assert first.sizes()[0] == 0

    window.new_graphics_action.trigger()
    QApplication.processEvents()
    second = window.pages.current.splitter
    assert second is not first and second.sizes()[0] == 0
    window.signals.new_group("Torque")
    QApplication.processEvents()
    assert second.sizes()[0] > 0 and first.sizes()[0] == 0


def test_the_guidance_names_the_list_only_when_there_is_one(window, log_files):
    _show(window)
    _load(window, log_files[0])
    assert window.graph.guidance.state == "matches"
    assert "from the list" not in window.graph.placeholder.text()
    assert "Add signals" in window.graph.placeholder.text()


def test_a_trace_model_does_not_keep_its_view_alive():
    # A connection that holds the view outlives its widgets and crashes the interpreter at exit.
    QApplication.instance() or QApplication([])
    model = TraceModel()
    view = build_trace_view(model)
    alive = weakref.ref(view)
    del view
    gc.collect()
    assert alive() is None


def test_the_window_opens_inside_a_laptop_screen():
    assert initial_size(QSize(1920, 1032)) == QSize(1280, 860)
    assert initial_size(QSize(1366, 728)) == QSize(1280, 688)
    assert initial_size(QSize(911, 472)) == QSize(911, 432)
    assert MINIMUM_SIZE[0] <= 911 and MINIMUM_SIZE[1] <= 432
