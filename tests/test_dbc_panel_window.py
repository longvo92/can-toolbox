"""The DBC Files panel in the real window: the channel tree, adding, assigning, locating and removing DBC files."""

from __future__ import annotations

import json
import shutil

import pytest

pytest.importorskip("PySide6.QtCore")
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog, QMenu  # noqa: E402

from tests.test_logview_window import (  # noqa: E402, F401  (fixtures and helpers)
    _load,
    app,
    legacy,
    log_files,
    settings,
    wait_until,
    window,
)

pytestmark = pytest.mark.gui


def _settled(viewer):
    for _ in range(3):
        QApplication.processEvents()
        wait_until(lambda: not viewer.is_busy() and not viewer.is_decoding())


def _channel_nodes(viewer):
    """The channel nodes, under Channels > CAN."""
    tree = viewer.dbc_panel.tree
    assert tree.topLevelItemCount() == 1 and tree.topLevelItem(0).text(0) == "Channels"
    bus = tree.topLevelItem(0).child(0)
    assert bus.text(0) == "CAN" and tree.topLevelItem(0).childCount() == 1
    return [bus.child(index) for index in range(bus.childCount())]


def _nodes(viewer):
    """``{channel text: [DBC file names]}`` as the tree shows them."""
    return {node.text(0): [node.child(row).text(0) for row in range(node.childCount())]
            for node in _channel_nodes(viewer)}


def _node(viewer, text):
    return next(node for node in _channel_nodes(viewer) if node.text(0) == text)


def _menu_answering(monkeypatch, pick):
    """Replace the panel's QMenu: ``exec`` returns the action ``pick(menu)`` chooses and records the texts."""
    from can_toolbox.ui.logview import dbc_panel as module

    shown = []

    class Menu(QMenu):
        def exec(self, *_args):
            shown.append([action.text() for action in self.actions()])
            return pick(self)

    monkeypatch.setattr(module, "QMenu", Menu)
    return shown


def _right_click(viewer, item):
    viewer.dbc_panel._show_menu(viewer.dbc_panel.tree.visualItemRect(item).center())


def _answer_files(monkeypatch, *paths):
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *a, **k: ([str(p) for p in paths], ""))


def _answer_file(monkeypatch, path):
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(path), ""))


def _second_dbc(log_files, tmp_path, name="other.dbc"):  # noqa: F811
    path = tmp_path / name
    shutil.copy(log_files[1], path)
    return path


def test_the_panel_starts_in_the_left_column_and_the_menus_open_it(window):  # noqa: F811
    assert not window.dbc_dock.isHidden()
    window.dbc_dock.hide()
    titles = [action.text() for action in window.view_menu.actions() if action.text()]
    assert titles[titles.index("Markers") + 1] == "DBC Files"
    window.show()
    window.dbc_action.trigger()
    assert not window.dbc_dock.isHidden() and window.focusWidget() is window.dbc_panel.tree
    window.dbc_dock.hide()
    window.hide()


def test_the_tree_lists_each_channel_with_its_files(window, log_files, tmp_path):  # noqa: F811
    other = _second_dbc(log_files, tmp_path)
    window.dbc_assignments = [(str(log_files[1]), 0), (str(other), 2)]
    assert _nodes(window) == {"All channels": ["engine.dbc"], "Channel 2": ["other.dbc"]}
    _load(window, log_files[0])
    assert "Channel 1" in _nodes(window)  # a channel of the open log is there even without a DBC
    tree = window.dbc_panel.tree
    assert tree.isHeaderHidden() and tree.columnCount() == 1
    child = _node(window, "Channel 2").child(0)
    assert child.toolTip(0) == str(other) and not child.icon(0).isNull()
    assert not _node(window, "Channel 2").icon(0).isNull() and not tree.topLevelItem(0).icon(0).isNull()


def test_right_click_on_a_channel_adds_a_database_to_it_and_refuses_a_second_time(window, log_files, tmp_path, monkeypatch):  # noqa: F811
    other = _second_dbc(log_files, tmp_path)
    window.dbc_assignments = [(str(log_files[1]), 2)]
    _load(window, log_files[0])
    _settled(window)
    window.show()
    shown = _menu_answering(monkeypatch, lambda menu: menu.actions()[0])
    _answer_files(monkeypatch, other)
    _right_click(window, _node(window, "Channel 2"))
    assert shown == [["Add Database…"]]
    assert window.dbc_assignments == [(str(log_files[1]), 2), (str(other), 2)]
    _answer_files(monkeypatch, other)
    _right_click(window, _node(window, "Channel 2"))
    assert len(window.dbc_assignments) == 2
    assert window.status_label.text() == "other.dbc is already assigned to CAN 2."
    stored = json.loads(window._settings.value("logview/dbc_assignments"))
    assert stored == [[str(log_files[1]), 2], [str(other), 2]]


def test_assigning_a_file_to_a_channel_decodes_only_that_channel(window, log_files):  # noqa: F811
    window.dbc_assignments = [(str(log_files[1]), 0)]
    _load(window, log_files[0])
    _settled(window)
    top = window.model.rowCount()
    window.assign_dbc((str(log_files[1]), 0), 2)
    _settled(window)
    assert window.dbc_assignments == [(str(log_files[1]), 2)]
    assert _nodes(window)["Channel 2"] == ["engine.dbc"]
    assert window.model.rowCount() == top  # the rows stay; what decodes changes with the channel


def test_assign_to_channel_keeps_the_place_and_a_drop_does_the_same(window, log_files, tmp_path, monkeypatch):  # noqa: F811
    other = _second_dbc(log_files, tmp_path)
    window.dbc_assignments = [(str(log_files[1]), 0), (str(other), 0)]
    _load(window, log_files[0])
    _settled(window)
    window.show()

    def pick(menu):
        assign = next(action for action in menu.actions() if action.menu() is not None)
        return next(action for action in assign.menu().actions() if action.text() == "Channel 1")

    shown = _menu_answering(monkeypatch, pick)
    # The file right-clicked is the one assigned, whatever was selected before.
    window.dbc_panel.tree.setCurrentItem(_node(window, "All channels").child(0))
    _right_click(window, _node(window, "All channels").child(1))
    assert shown == [["Assign to Channel", "Remove"]]
    assert window.dbc_assignments == [(str(log_files[1]), 0), (str(other), 1)]
    # dragging the first file onto CAN 1 (the tree's drop event emits this)
    window.dbc_panel.tree.dropped.emit([(str(log_files[1]), 0)], 1)
    assert window.dbc_assignments == [(str(log_files[1]), 1), (str(other), 1)]


def test_a_missing_dbc_is_grey_and_can_be_located_or_removed(window, log_files, tmp_path, monkeypatch):  # noqa: F811
    from can_toolbox.ui import theme as app_theme

    gone = str(tmp_path / "nowhere" / "x.dbc")
    window.dbc_assignments = [(str(log_files[1]), 0), (gone, 1)]
    child = _node(window, "Channel 1").child(0)
    assert child.text(0) == "x.dbc  (Not found)" and not window.missing_button.isHidden()
    assert child.foreground(0).color().name() == app_theme.manager.theme.disabled_text
    assert "Not found" not in _node(window, "All channels").child(0).text(0)
    other = _second_dbc(log_files, tmp_path)
    _answer_file(monkeypatch, other)
    window.dbc_panel.locate_requested.emit((gone, 1))
    assert window.dbc_assignments[1] == (str(other), 1) and window.missing_button.isHidden()
    window.dbc_assignments = [(str(log_files[1]), 0), (gone, 1)]
    window.dbc_panel.tree.setCurrentItem(_node(window, "Channel 1").child(0))
    QTest.keyClick(window.dbc_panel.tree, Qt.Key.Key_Delete)
    assert window.dbc_assignments == [(str(log_files[1]), 0)] and window.missing_button.isHidden()
    window.dbc_assignments = [(gone, 3)]
    window.show()
    _menu_answering(monkeypatch, lambda menu: next(a for a in menu.actions() if a.text() == "Remove"))
    _right_click(window, _node(window, "Channel 3").child(0))
    window.hide()
    assert window.dbc_assignments == [] and window.missing_button.isHidden()


def test_a_channel_beyond_the_choices_is_shown_and_saved_back_as_it_was(window, log_files, tmp_path):  # noqa: F811
    window.dbc_assignments = [(str(log_files[1]), 40)]
    assert _nodes(window) == {"All channels": [], "Channel 40": ["engine.dbc"]}
    path = tmp_path / "far.cantoolbox.json"
    window.save_workspace(path)
    assert json.loads(path.read_text(encoding="utf-8"))["dbcs"][0]["channel"] == 40


def test_a_workspace_round_trips_and_the_tree_locks_while_a_log_is_read(window, log_files, tmp_path):  # noqa: F811
    other = _second_dbc(log_files, tmp_path)
    window.dbc_assignments = [(str(log_files[1]), 0), (str(other), 2)]
    _load(window, log_files[0])
    _settled(window)
    path = tmp_path / "round.cantoolbox.json"
    window.save_workspace(path)
    window.workspace_control.reset()
    assert window.dbc_assignments == []
    window.open_workspace(path)
    _settled(window)
    assert window.dbc_assignments == [(str(log_files[1]), 0), (str(other), 2)]
    window.dbc_panel.set_editable(False)
    assert not window.dbc_panel.tree.isEnabled()
    window.dbc_panel.set_editable(True)
    assert window.dbc_panel.tree.isEnabled()


def _drop(tree, node, urls):
    from PySide6.QtCore import QMimeData, QUrl
    from PySide6.QtGui import QDropEvent

    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(path)) for path in urls])
    point = tree.visualItemRect(node).center()
    event = QDropEvent(point, Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    tree.dropEvent(event)
    return event


def test_a_dbc_dragged_in_from_outside_goes_to_the_channel_it_is_dropped_on(window, log_files, tmp_path):  # noqa: F811
    other = _second_dbc(log_files, tmp_path)
    window.dbc_assignments = [(str(log_files[1]), 0), (str(log_files[1]), 2)]
    window.show()
    tree = window.dbc_panel.tree
    tree.setCurrentItem(_node(window, "All channels").child(0))  # a selected row must not be moved by the drop
    _drop(tree, _node(window, "Channel 2"), [other, tmp_path / "notes.txt"])
    assert window.dbc_assignments == [(str(log_files[1]), 0), (str(log_files[1]), 2), (str(other), 2)]
    window.hide()


def test_assigning_several_files_decodes_once_and_a_locate_onto_a_duplicate_is_refused(window, log_files, tmp_path):  # noqa: F811
    other = _second_dbc(log_files, tmp_path)
    window.dbc_assignments = [(str(log_files[1]), 0), (str(other), 0)]
    applied = []
    real = window.apply_databases
    window.apply_databases = lambda: (applied.append(True), real())
    window.dbc_panel.assign_requested.emit([(str(log_files[1]), 0), (str(other), 0)], 3)
    assert window.dbc_assignments == [(str(log_files[1]), 3), (str(other), 3)] and len(applied) == 1
    window.locate_dbc((str(other), 3), str(log_files[1]))
    assert window.dbc_assignments == [(str(log_files[1]), 3), (str(other), 3)]
    assert window.status_label.text() == "engine.dbc is already assigned to CAN 3."
