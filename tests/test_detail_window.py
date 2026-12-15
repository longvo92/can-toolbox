# ruff: noqa: F811  (fixtures imported from test_logview_window)
"""The Detail view under the trace: toggle, what it shows for frames, signals and markers, display settings."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtCore")

from can_toolbox.ui.logview.window import DETAIL_VISIBLE_KEY  # noqa: E402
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


def _chronological(window):
    window.filters.mode_input.setCurrentIndex(window.filters.mode_input.findData("chronological"))
    wait_until(lambda: window.filters.mode() == "chronological" and window.model.rows is not None)


def _field(window, key: str) -> str:
    return window.detail_panel._labels[key][1].text()


def _table(window) -> list[list[str]]:
    table = window.detail_panel.signals
    return [[table.item(row, column).text() for column in range(table.columnCount())]
            for row in range(table.rowCount())]


def _engine_row(window) -> int:
    """Flat row of the first frame of the DBC message Engine."""
    return next(position for position in range(window.model.top_count()) if window.model.has_signals(position))


def test_the_detail_view_is_off_until_it_is_turned_on_and_remembers_it(window, log_files):
    _load(window, log_files[0])
    assert window.detail_panel.isHidden() and not window.detail_action.isChecked()
    window.detail_action.trigger()
    assert not window.detail_panel.isHidden() and window.detail_action.isChecked()
    assert window._settings.value(DETAIL_VISIBLE_KEY, False, type=bool) is True
    assert window.detail_panel.placeholder.isVisibleTo(window.detail_panel)  # nothing selected
    window.detail_action.trigger()
    assert window.detail_panel.isHidden() and window._settings.value(DETAIL_VISIBLE_KEY, True, type=bool) is False


def test_a_frame_row_shows_its_fields_and_decoded_signals(window, log_files):
    _load(window, log_files[0])
    _chronological(window)
    window.set_detail_visible(True)
    position = _engine_row(window)
    window.trace.setCurrentIndex(window.model.top_index(position))
    assert not window.detail_panel.placeholder.isVisibleTo(window.detail_panel)
    assert _field(window, "Name") == "Engine" and _field(window, "Channel") == "1"
    assert _field(window, "ID") == "100" and _field(window, "DLC").startswith("8 / 8")
    assert _field(window, "Type").startswith("CAN") and _field(window, "Time").endswith(" s")
    assert len(_field(window, "Data").split()) == 8
    rows = _table(window)
    assert [row[0] for row in rows] == ["Rpm", "Gear"]
    assert rows[0][2].startswith(str(int(float(rows[0][1]) * 4)))  # raw is the physical value / 0.25, then "(0x…)"
    assert "(0x" in rows[0][2]
    # A signal row of the open frame shows the same frame.
    window.model.expand(position)
    window.trace.setCurrentIndex(window.model.index(window.model.top_index(position).row() + 1, 0))
    assert _field(window, "Name") == "Engine" and len(_table(window)) == 2


def test_a_frame_without_a_dbc_message_has_no_signals(window, log_files):
    _load(window, log_files[0])
    _chronological(window)
    window.set_detail_visible(True)
    position = next(position for position in range(window.model.top_count()) if not window.model.has_signals(position))
    window.trace.setCurrentIndex(window.model.top_index(position))
    assert _field(window, "Name") == "" and _table(window) == []


def test_the_detail_follows_the_display_settings(window, log_files):
    _load(window, log_files[0])
    _chronological(window)
    window.set_detail_visible(True)
    window.trace.setCurrentIndex(window.model.top_index(_engine_row(window)))
    hex_data, hex_id = _field(window, "Data"), _field(window, "ID")
    window._display_actions[("id_hex", False)].trigger()
    window._display_actions[("data_hex", False)].trigger()
    assert _field(window, "ID") == "256" != hex_id
    assert _field(window, "Data") != hex_data and all(part.isdigit() for part in _field(window, "Data").split())


def test_a_marker_row_shows_the_marker(window, log_files):
    _load(window, log_files[0])
    marker_id = window.marker_control.add_at(0.0105)
    _chronological(window)
    window.set_detail_visible(True)
    window.trace.setCurrentIndex(window.model.index(window.model.marker_row(marker_id), 0))
    assert _field(window, "Name") == "Marker 1" and _field(window, "Time") == "0.010500 s"
    assert window.detail_panel.signals.isHidden()
    window.trace.setCurrentIndex(window.model.top_index(_engine_row(window)))
    assert _field(window, "Name") == "Engine" and not window.detail_panel.signals.isHidden()


def test_the_detail_clears_when_the_log_goes(window, log_files):
    _load(window, log_files[0])
    _chronological(window)
    window.set_detail_visible(True)
    window.trace.setCurrentIndex(window.model.top_index(_engine_row(window)))
    assert _field(window, "Name") == "Engine"
    window.close_logs(list(window.logs.states()))
    wait_until(lambda: window.view is None)
    assert window.detail_panel.placeholder.isVisibleTo(window.detail_panel)


def test_the_source_field_names_the_log_even_when_only_the_second_one_is_shown(window, log_files, tmp_path):
    from tests.test_measurement_window import _settled, _two_logs

    first, second = _two_logs(window, log_files, tmp_path)
    window.set_source_enabled(first, False)
    _settled(window)
    assert window.view is second.view
    _chronological(window)
    window.set_detail_visible(True)
    window.trace.setCurrentIndex(window.model.top_index(0))
    assert window.model.source_names[window.view.source_of(int(window.model.rows[0]))] == second.name
    window.set_source_enabled(first, True)
    _settled(window)
    _chronological(window)
    window.trace.setCurrentIndex(window.model.top_index(0))
    assert _field(window, "Source") in (first.name, second.name)


def test_the_detail_view_is_a_button_in_the_trace_and_not_in_the_view_menu(window, log_files):
    from PySide6.QtWidgets import QToolButton

    _load(window, log_files[0])
    button = window.detail_button
    assert isinstance(button, QToolButton) and button.defaultAction() is window.detail_action
    assert window.trace_panel.isAncestorOf(button) and not button.icon().isNull()
    assert window.detail_action not in window.view_menu.actions()
    assert window.detail_panel.isHidden()
    button.click()  # the panel opens inside the Trace and the choice is remembered
    assert not window.detail_panel.isHidden() and window.trace_panel.isAncestorOf(window.detail_panel)
    assert window._settings.value(DETAIL_VISIBLE_KEY, False, type=bool) is True
    button.click()
    assert window.detail_panel.isHidden()
    assert any(item.label == "Detail View" for item in window.command_items())
