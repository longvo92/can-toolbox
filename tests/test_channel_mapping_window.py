"""Channel mapping in the real window: the dialog, the Logs panel combo, the Channels dialog, workspaces."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6.QtCore")
from PySide6.QtWidgets import QApplication, QDialog, QInputDialog, QMessageBox  # noqa: E402

from can_toolbox.canlog.channel_map import ChannelMapSet, ChannelPair  # noqa: E402
from tests.test_logview_window import (  # noqa: E402, F401  (fixtures and helpers)
    _cell,
    _load,
    app,
    legacy,
    log_files,
    settings,
    wait_until,
    window,
)

pytestmark = pytest.mark.gui

TO3 = ChannelMapSet("to3", (ChannelPair(1, 3),))
SWAP = ChannelMapSet("swap", (ChannelPair(1, 3), ChannelPair(3, 1)))


def _settled(viewer):
    """Every worker is done and its result delivered (a finished thread may still have signals queued)."""
    for _ in range(3):
        QApplication.processEvents()
        wait_until(lambda: not viewer.is_busy() and not viewer.is_decoding())


def _trace_channels(viewer) -> set[str]:
    return {_cell(viewer, row, 1) for row in range(viewer.model.rowCount())}


def _catalog_channels(viewer) -> set[int]:
    return {entry.channel for entry in viewer.source.catalog()}


def _dialog(viewer, sets=(), used=None):
    from can_toolbox.ui.logview.channel_map_dialog import ChannelMappingDialog

    return ChannelMappingDialog(viewer, viewer._binder, sets, used)


def _answer_name(monkeypatch, name):
    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: (name, True))


def test_dialog_creates_edits_and_returns_sets(window, monkeypatch):  # noqa: F811
    dialog = _dialog(window)
    try:
        assert dialog.current_name() is None and not dialog.table.isEnabled()
        _answer_name(monkeypatch, "Car A")
        dialog.new_set()
        assert dialog.current_name() == "Car A" and dialog.table.isEnabled()
        dialog.add_row()
        dialog.table.cellWidget(0, 2).setValue(3)  # destination of the new row: CAN 1 -> CAN 3
        dialog.quick_input.setText("2=4")
        dialog.apply_quick_entry()
        assert dialog.table.rowCount() == 1 and dialog.table.cellWidget(0, 1).value() == 2
        dialog.add_row()  # next free source channel
        dialog.table.cellWidget(1, 2).setValue(5)
        assert [(p.source, p.destination) for p in dialog.sets()[0].pairs] == [(2, 4), (1, 5)]
        _answer_name(monkeypatch, "Car B")
        dialog.copy_set()
        assert [mapping.name for mapping in dialog.sets()] == ["Car A", "Car B"]
        assert dialog.sets()[1].pairs == dialog.sets()[0].pairs
        assert dialog.renames() == {} and dialog.removed() == ()
    finally:
        dialog.deleteLater()


def test_dialog_refuses_bad_input_and_stays_open(window, monkeypatch):  # noqa: F811
    dialog = _dialog(window, [ChannelMapSet("one", ())])
    try:
        dialog.show()
        dialog.quick_input.setText("1=2, 1=3")
        dialog.apply_quick_entry()
        assert "twice" in dialog.error_label.text() and dialog.table.rowCount() == 0
        dialog.add_row()
        dialog.add_row()
        dialog.table.cellWidget(1, 1).setValue(1)  # the same source channel twice
        dialog._accept()
        assert "mapped twice" in dialog.error_label.text() and dialog.result() != QDialog.DialogCode.Accepted
        dialog.remove_row()
        _answer_name(monkeypatch, "ONE")
        dialog.new_set()  # names differ only in case
        assert "named" in dialog.error_label.text() and [m.name for m in dialog.sets()] == ["one"]
        dialog._accept()
        assert dialog.result() == QDialog.DialogCode.Accepted
    finally:
        dialog.deleteLater()


def test_dialog_renames_and_deletes_sets_in_use(window, monkeypatch):  # noqa: F811
    dialog = _dialog(window, [TO3, SWAP], used={"to3": 2})
    try:
        dialog.set_list.setCurrentRow(0)
        _answer_name(monkeypatch, "renamed")
        dialog.rename_set()
        assert dialog.renames() == {"to3": "renamed"} and dialog.current_name() == "renamed"
        asked = []
        monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: asked.append(args[2])
                            or QMessageBox.StandardButton.No)
        dialog.delete_set()  # in use: asks, and the answer is no
        assert asked and "2 log(s) use 'renamed'" in asked[0] and dialog.current_name() == "renamed"
        monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Yes)
        dialog.delete_set()
        assert [mapping.name for mapping in dialog.sets()] == ["swap"] and dialog.removed() == ("to3",)
        dialog.delete_set()  # not in use: no question
        assert dialog.sets() == () and dialog.current_name() is None
    finally:
        dialog.deleteLater()


def test_a_set_picked_in_the_logs_panel_moves_the_channels_without_reading_the_file(window, log_files):  # noqa: F811
    _load(window, log_files[0])
    entry = window.logs.active
    log = entry.log
    assert _trace_channels(window) == {"1", "2"} and _catalog_channels(window) == {1}
    window.apply_mapping_sets([TO3])
    combo = window.logs_panel.mapping_combo(0)
    assert [combo.itemText(index) for index in range(combo.count())] == ["None", "to3"]

    combo.setCurrentIndex(combo.findData("to3"))
    combo.activated.emit(combo.currentIndex())
    _settled(window)
    assert entry.mapping == "to3" and entry.log is log  # the frames in memory were mapped again
    assert _trace_channels(window) == {"2", "3"} and _catalog_channels(window) == {3}
    assert window.logs_panel.mapping_combo(0).currentData() == "to3"
    assert not window.mapping_label.isHidden() and "drive.blf: to3" in window.mapping_label.toolTip()
    assert "Channel Mapping: to3" in window.info.toPlainText()

    window.set_source_mapping(entry, None)
    _settled(window)
    assert entry.mapping is None and _trace_channels(window) == {"1", "2"} and window.mapping_label.isHidden()


def test_renaming_follows_and_deleting_releases_the_logs_using_a_set(window, log_files):  # noqa: F811
    _load(window, log_files[0])
    entry = window.logs.active
    window.apply_mapping_sets([TO3])
    window.set_source_mapping(entry, "to3")
    _settled(window)
    view = entry.view

    window.apply_mapping_sets([ChannelMapSet("renamed", TO3.pairs)], {"to3": "renamed"})
    assert entry.mapping == "renamed" and entry.view is view  # same pairs: nothing to rebuild
    assert window.logs_panel.mapping_combo(0).currentData() == "renamed"

    window.apply_mapping_sets([ChannelMapSet("renamed", (ChannelPair(1, 4),))])
    _settled(window)
    assert _trace_channels(window) == {"2", "4"}  # edited pairs map the log again

    window.apply_mapping_sets([], removed=("renamed",))
    _settled(window)
    assert entry.mapping is None and _trace_channels(window) == {"1", "2"}


def test_the_channels_dialog_speaks_of_destinations_and_reads_the_logged_ones(window, log_files, monkeypatch):  # noqa: F811
    from can_toolbox.ui.logview import window as window_module

    labels = []

    class Pick(window_module.ChannelDialog):
        def exec(self):
            labels.append({number: box.text() for number, box in self.boxes.items()})
            for number, box in self.boxes.items():
                box.setChecked(number == 3)
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr(window_module, "ChannelDialog", Pick)
    _load(window, log_files[0])
    entry = window.logs.active
    window.apply_mapping_sets([SWAP])
    window.set_source_mapping(entry, "swap")
    _settled(window)

    window.choose_channels(entry)
    assert sorted(labels[0]) == [2, 3] and "CAN 3 (logged as 1)" in labels[0][3]
    assert labels[0][2].startswith("CAN 2") and "logged as" not in labels[0][2]
    _settled(window)
    # Showing only CAN 3 reads only the channel logged as 1, and shows it as CAN 3.
    assert entry.log.channels == frozenset({1})
    assert window.channel_choices[entry.path] == frozenset({3})
    assert _trace_channels(window) == {"3"} and _catalog_channels(window) == {3}


def test_channel_mapping_is_saved_in_the_workspace_and_cleared_by_a_new_one(window, log_files, tmp_path):  # noqa: F811
    _load(window, log_files[0])
    window.apply_mapping_sets([TO3])
    window.set_source_mapping(window.logs.active, "to3")
    _settled(window)
    path = tmp_path / "mapped.cantoolbox.json"
    assert window.save_workspace(path)

    window._reset_workspace()
    assert window.logs.mapping_sets == [] and not len(window.logs) and window.mapping_label.isHidden()
    window.open_workspace(path)
    wait_until(lambda: window._pending_workspace is None and not window.is_busy() and not window.is_decoding())
    assert [mapping.name for mapping in window.logs.mapping_sets] == ["to3"]
    assert window.logs.active.mapping == "to3" and _trace_channels(window) == {"2", "3"}
    assert not window.mapping_label.isHidden()
