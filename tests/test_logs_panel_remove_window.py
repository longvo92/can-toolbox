"""Missing logs can be removed from the Logs panel: the menu, the Delete key, and a Locate still in flight.

If a real case turns up where a missing log cannot be removed, add it here.
"""

from __future__ import annotations

import json
import shutil

import pytest

pytest.importorskip("PySide6.QtCore")
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QMenu  # noqa: E402

from tests.test_logview_window import (  # noqa: E402, F401  (fixtures and helpers)
    _load,
    app,
    legacy,
    log_files,
    settings,
    wait_until,
    window,
)
from tests.test_workspace_missing_window import _open_with_log_gone, _saved_workspace, _sources  # noqa: E402

pytestmark = pytest.mark.gui


def _settled(viewer):
    for _ in range(3):
        QApplication.processEvents()
        wait_until(lambda: not viewer.is_busy() and not viewer.is_decoding())


def _choose(monkeypatch, text):
    """Make the Logs panel's context menu answer with the item called ``text``; returns the item texts it showed."""
    from can_toolbox.ui.logview import logs_panel as logs_panel_module

    shown: list[str] = []

    class AnsweringMenu(QMenu):
        def exec(self, *_args):
            shown.extend(action.text() for action in self.actions() if not action.isSeparator())
            return next((action for action in self.actions() if action.text() == text), None)

    monkeypatch.setattr(logs_panel_module, "QMenu", AnsweringMenu)
    return shown


def _right_click(window):  # noqa: F811
    panel = window.logs_panel
    panel.table.selectRow(0)
    panel._show_menu(panel.table.visualRect(panel.table.model().index(0, 1)).center())


def _saved_without_missing(window, tmp_path, name="after.cantoolbox.json"):  # noqa: F811
    path = tmp_path / name
    window.save_workspace(path)
    return _sources(path)


def test_the_menu_removes_a_missing_log_and_the_workspace_forgets_it(window, log_files, tmp_path, monkeypatch):  # noqa: F811
    _open_with_log_gone(window, log_files, tmp_path)
    shown = _choose(monkeypatch, "Remove")
    _right_click(window)
    assert "Locate…" in shown and "Remove" in shown and "Close" not in shown
    assert not window.logs.missing and window.logs_panel.table.rowCount() == 0
    assert window.missing_button.isHidden() and window.is_dirty()
    assert _saved_without_missing(window, tmp_path) == []


def test_the_delete_key_removes_a_missing_log(window, log_files, tmp_path):  # noqa: F811
    _open_with_log_gone(window, log_files, tmp_path)
    window.logs_panel.table.selectRow(0)
    QTest.keyClick(window.logs_panel.table, Qt.Key.Key_Delete)
    assert not window.logs.missing and window.logs_panel.table.rowCount() == 0


def test_a_selection_with_an_open_log_says_close_and_takes_the_missing_ones_too(window, log_files, tmp_path, monkeypatch):  # noqa: F811
    saved = _saved_workspace(window, log_files, tmp_path)
    document = json.loads(saved.read_text(encoding="utf-8"))
    document["measurement"]["sources"].append(
        dict(document["measurement"]["sources"][0], path=str(tmp_path / "ghost.blf")))
    saved.write_text(json.dumps(document), encoding="utf-8")
    window.workspace_control.reset()
    window.open_workspace(saved)
    _settled(window)
    assert len(window.logs) == 1 and len(window.logs.missing) == 1
    window.logs_panel.table.selectAll()
    shown = _choose(monkeypatch, "Close")
    window.logs_panel._show_menu(window.logs_panel.table.rect().center())
    assert "Close" in shown and "Remove" not in shown
    assert len(window.logs) == 0 and not window.logs.missing


def test_an_unreadable_log_is_removed_like_a_missing_one(window, log_files, tmp_path):  # noqa: F811
    saved = _saved_workspace(window, log_files, tmp_path)
    log_files[0].write_bytes(b"not a blf file" * 40)
    window.workspace_control.reset()
    window.open_workspace(saved)
    _settled(window)
    assert window.logs.missing and window.logs.missing[0].reason == "unreadable"
    window.logs_panel.table.selectRow(0)
    QTest.keyClick(window.logs_panel.table, Qt.Key.Key_Delete)
    assert not window.logs.missing


def test_removing_missing_logs_cancels_the_locates_still_to_run(window, log_files, tmp_path):  # noqa: F811
    saved = _saved_workspace(window, log_files, tmp_path)
    document = json.loads(saved.read_text(encoding="utf-8"))
    document["measurement"]["sources"].append(
        dict(document["measurement"]["sources"][0], path=str(tmp_path / "ghost.blf")))
    saved.write_text(json.dumps(document), encoding="utf-8")
    first, second = tmp_path / "first.blf", tmp_path / "second.blf"
    shutil.copy(log_files[0], first)
    shutil.copy(log_files[0], second)
    shutil.move(log_files[0], tmp_path / "moved.blf")
    window.workspace_control.reset()
    window.open_workspace(saved)
    _settled(window)
    missing = list(window.logs.missing)
    assert len(missing) == 2
    assert window.locate_sources([(missing[0], str(first)), (missing[1], str(second))]) == 2
    assert window.is_busy()
    # the first read is running, the rest waits in the queue
    window.close_logs(missing)
    _settled(window)
    assert len(window.logs) == 0 and not window.logs.missing and not window.source_control.reads.locating
    assert window.logs_panel.table.rowCount() == 0
    assert window.status_label.text().startswith("Removed")


def test_delete_in_the_offset_editor_edits_the_text_and_closes_nothing(window, log_files, tmp_path):  # noqa: F811
    from can_toolbox.ui.logview import logs_panel

    _load(window, log_files[0])
    table = window.logs_panel.table
    item = table.item(0, logs_panel.OFFSET_COLUMN)
    table.setCurrentItem(item)
    table.editItem(item)
    assert table.state() == table.State.EditingState
    QTest.keyClick(table, Qt.Key.Key_Delete)
    assert len(window.logs) == 1
    table.closePersistentEditor(item)


def test_a_cancelled_locate_of_a_removed_log_does_not_swallow_the_next_open(window, log_files, tmp_path):  # noqa: F811
    saved = _saved_workspace(window, log_files, tmp_path)
    first = tmp_path / "first.blf"
    shutil.copy(log_files[0], first)
    shutil.move(log_files[0], tmp_path / "moved.blf")
    window.workspace_control.reset()
    window.open_workspace(saved)
    _settled(window)
    missing = list(window.logs.missing)
    assert window.locate_sources([(missing[0], str(first))]) == 1 and window.is_busy()
    window.close_logs(missing)
    window.source_control.cancel_load()
    _settled(window)
    window.open_log(str(first))
    _settled(window)
    assert [entry.name for entry in window.logs] == ["first.blf"]
