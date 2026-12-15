# ruff: noqa: F811  (fixtures imported from test_logview_window)
"""The reference frame: Set as Reference, Δt in the Time column, Esc, reloading and workspaces."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6.QtCore")
from PySide6.QtCore import QSettings, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from can_toolbox.ui.main_window import MainWindow  # noqa: E402
from tests.test_logview_window import (  # noqa: E402,F401
    _load,
    app,
    legacy,
    log_files,
    settings,
    wait_until,
    window,
)
from tests.test_measurement_window import _settled, _two_logs  # noqa: E402

pytestmark = pytest.mark.gui


def _chronological(window):
    window.filters.mode_input.setCurrentIndex(window.filters.mode_input.findData("chronological"))
    wait_until(lambda: window.filters.mode() == "chronological" and window.model.rows is not None)


def _delta_mode(window):
    window.filters.time_input.setCurrentIndex(window.filters.time_input.findData("reference"))


def _reference_item_enabled(window) -> bool:
    return window.filters.time_input.model().item(window.filters.time_input.findData("reference")).isEnabled()


def test_set_as_reference_enables_the_delta_time_mode_and_esc_clears_it(window, log_files):
    _load(window, log_files[0])
    _chronological(window)
    assert not _reference_item_enabled(window)
    window.set_reference_at(window.model.top_index(10))
    assert _reference_item_enabled(window) and window.model.reference_row == int(window.view.rows[10])
    assert window.model.index(window.model.top_index(10).row(), 0).data(Qt.ItemDataRole.UserRole + 2) is True

    _delta_mode(window)
    assert window.model.time_mode == "reference"
    assert window.model.index(window.model.top_index(10).row(), 0).data() == "+0.000"
    assert window.model.index(window.model.top_index(12).row(), 0).data() == "+0.010"
    assert window.model.index(window.model.top_index(8).row(), 0).data() == "-0.010"

    window.trace.setFocus()
    QTest.keyClick(window.trace, Qt.Key.Key_Escape)
    assert window.reference is None and window.model.reference_row is None
    assert not _reference_item_enabled(window)
    assert window.filters.time_mode() == "relative" and "relative again" in window.status_label.text()


def test_a_reload_finds_the_reference_again(window, log_files):
    _load(window, log_files[0])
    _chronological(window)
    window.set_reference_at(window.model.top_index(10))
    row = window.model.reference_row
    window.reload_action.trigger()
    _settled(window)
    assert window.model.reference_row == row and window.reference is not None


def test_a_reference_that_leaves_the_view_sends_the_time_column_back_to_relative(window, log_files, tmp_path):
    first, second = _two_logs(window, log_files, tmp_path)
    _chronological(window)
    position = next(position for position in range(window.model.top_count())
                    if window.view.source_of(int(window.view.rows[position])) == 1)
    window.set_reference_at(window.model.top_index(position))
    _delta_mode(window)
    assert window.model.reference_row is not None
    window.set_source_enabled(second, False)
    _settled(window)
    assert window.model.reference_row is None and window.filters.time_mode() == "relative"
    assert any("The reference frame is not in this view" in note for note in window._session_notes)
    window.set_source_enabled(second, True)
    _settled(window)
    assert window.model.reference_row is not None and _reference_item_enabled(window)


def test_the_reference_and_the_delta_mode_are_saved_in_the_workspace(window, legacy, log_files, tmp_path):
    _load(window, log_files[0])
    _chronological(window)
    window.set_reference_at(window.model.top_index(10))
    _delta_mode(window)
    window.save_workspace(tmp_path / "ref.json")
    saved = tmp_path / "ref.cantoolbox.json"
    other = MainWindow(QSettings(str(tmp_path / "other.ini"), QSettings.Format.IniFormat), legacy=legacy)
    try:
        other.open_workspace(saved)
        wait_until(lambda: other.view is not None and not other.is_busy() and other.reference is not None)
        assert other.filters.time_mode() == "reference" and other.model.reference_row is not None
    finally:
        other.wait_for_workers()
        other.close()
        other.deleteLater()


def test_a_workspace_whose_reference_is_gone_opens_with_relative_times_and_a_note(window, legacy, log_files, tmp_path):
    from dataclasses import replace

    from can_toolbox.canlog.events import EventKey
    from can_toolbox.canlog.workspace import load_workspace, save_workspace

    _load(window, log_files[0])
    window.save_workspace(tmp_path / "gone.json")
    saved = tmp_path / "gone.cantoolbox.json"
    workspace = replace(load_workspace(saved), time="reference", reference=EventKey("", 1, 0x100, 123456789))
    save_workspace(saved, workspace)
    other = MainWindow(QSettings(str(tmp_path / "other.ini"), QSettings.Format.IniFormat), legacy=legacy)
    try:
        other.open_workspace(saved)
        wait_until(lambda: other.view is not None and not other.is_busy())
        wait_until(lambda: other.filters.time_mode() == "relative")
        assert other.model.reference_row is None
        assert any("reference frame is not in this view" in note for note in other._session_notes)
    finally:
        other.wait_for_workers()
        other.close()
        other.deleteLater()


def test_new_workspace_drops_the_reference(window, log_files):
    _load(window, log_files[0])
    _chronological(window)
    window.set_reference_at(window.model.top_index(3))
    window.new_workspace()
    assert window.reference is None and window.model.reference_row is None
