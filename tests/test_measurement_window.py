"""Several enabled logs in one measurement, in the real window: merging, graph state, overlaps, workspaces."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytest.importorskip("PySide6.QtCore")
import can  # noqa: E402
from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from can_toolbox.ui.main_window import MainWindow  # noqa: E402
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

EPOCH = 1_700_000_000


def _settled(viewer):
    """Every worker is done and its result delivered (a finished thread may still have signals queued)."""
    for _ in range(3):
        QApplication.processEvents()
        wait_until(lambda: not viewer.is_busy() and not viewer.is_decoding())


def _write_blf(path, start: float, count: int = 10, channel: int = 0, arbitration_id: int = 0x200):
    with can.BLFWriter(path) as writer:
        for index in range(count):
            writer.on_message_received(can.Message(
                timestamp=start + index * 0.01, arbitration_id=arbitration_id, is_extended_id=False,
                data=bytes([index]), channel=channel,
            ))
    return path


def _two_logs(window, log_files, tmp_path, *, start=EPOCH + 5, channel=1):  # noqa: F811
    """drive.blf shown, ``other.blf`` added beside it and merged (so two sources are enabled)."""
    other = _write_blf(tmp_path / "other.blf", start, channel=channel)
    _load(window, log_files[0])
    window.add_logs([str(other)])
    _settled(window)
    return window.logs.entries[0], window.logs.entries[1]


def _close(a, b, places=6):
    return a == pytest.approx(b, abs=10 ** -places)


def test_adding_a_log_merges_it_with_the_enabled_ones(window, log_files, tmp_path):  # noqa: F811
    first, second = _two_logs(window, log_files, tmp_path)
    assert first.enabled and second.enabled and window.logs.merging and window.logs.active is None
    assert window.logs.current is window.logs.merged
    assert len(window.view.frames) == len(first.log.frames) + len(second.log.frames)
    # drive.blf has three (channel, id) rows; other.blf adds one on CAN 2.
    assert window.model.rowCount() == 4
    assert window.file_label.text().startswith("2 logs merged") or "2" in window.file_label.text()

    window.set_source_enabled(second, False)
    _settled(window)
    assert window.logs.active is first and window.model.rowCount() == 3 and window.view is first.view
    window.set_source_enabled(second, True)
    _settled(window)
    assert window.logs.current is window.logs.merged and window.model.rowCount() == 4


def test_ticking_keeps_the_zoom_and_cursors_while_enable_only_this_restores_each_logs_own(window, log_files, tmp_path):  # noqa: F811
    other = _write_blf(tmp_path / "other.blf", EPOCH + 5, channel=1)
    _load(window, log_files[0])
    window.graph.set_x_range(0.1, 0.5)
    window.graph.set_cursor(0.3)
    window.add_logs([str(other)])
    _settled(window)
    first, second = window.logs.entries

    low, high = window.graph.x_range()
    assert _close(low, 0.1) and _close(high, 0.5) and _close(window.graph.cursor_time[0], 0.3)

    window.graph.set_x_range(0.2, 0.9)  # the merged view is zoomed on its own now
    window.enable_only(first)  # a switch, not a setting: the log comes back as it was left
    _settled(window)
    assert window.logs.active is first
    assert _close(window.graph.x_range()[0], 0.1) and _close(window.graph.x_range()[1], 0.5)
    window.enable_all()
    _settled(window)
    assert window.logs.current is window.logs.merged
    assert _close(window.graph.x_range()[0], 0.1)  # the enabled logs were merged again from where it looked
    window.graph.set_x_range(0.2, 0.9)
    window.set_source_enabled(second, False)
    _settled(window)
    assert _close(window.graph.x_range()[0], 0.2) and _close(window.graph.x_range()[1], 0.9)
    window.set_source_enabled(second, True)
    _settled(window)
    assert _close(window.graph.x_range()[0], 0.2)

    window.set_source_offset(second, 1_000_000_000)
    _settled(window)
    assert second.offset_ns == 1_000_000_000 and _close(window.graph.x_range()[0], 0.2)
    window.set_merge_mode("timestamp_only")
    _settled(window)
    assert window.logs.merge_mode == "timestamp_only" and _close(window.graph.x_range()[0], 0.2)


def test_an_overlap_on_the_same_channel_is_reported_in_the_status_the_panel_and_its_tooltip(window, log_files, tmp_path):  # noqa: F811
    first, second = _two_logs(window, log_files, tmp_path, start=EPOCH + 0.1, channel=0)  # CAN 1 in both
    notes = window.merge_notes()
    assert [kind for kind, _text in notes] == ["overlap"] and "CAN 1" in notes[0][1]
    assert not window.merge_label.isHidden() and "CAN 1" in window.merge_label.text()
    assert window.merge_label.objectName() == "warningLabel"
    panel = window.logs_panel
    assert "Overlaps other.blf" in panel.table.item(0, 1).toolTip()
    assert "Overlaps drive.blf" in panel.table.item(1, 1).toolTip()

    window.set_source_offset(second, 5_000_000_000)  # moved clear of the other log
    _settled(window)
    assert window.merge_notes() == [] and window.merge_label.isHidden()
    assert "Overlaps" not in panel.table.item(1, 1).toolTip()


def test_a_log_without_a_start_time_is_marked_and_left_out_of_a_date_time_merge(window, log_files, tmp_path):  # noqa: F811
    first, second = _two_logs(window, log_files, tmp_path, channel=3)
    object.__setattr__(second.log.frames, "start_time", 0.0)  # as if the file carried no date
    window.set_merge_mode("timestamp_only")
    _settled(window)
    assert window.merge_notes() == []
    window.set_merge_mode("date_time")
    _settled(window)
    assert [kind for kind, _text in window.merge_notes()] == ["no_start_time"]
    assert len(window.view.frames) == len(first.log.frames)  # the undated log is not in the merge
    assert "timestamp" in window.logs_panel.table.item(1, 1).toolTip().lower().replace(" ", "")


def test_offsets_are_typed_in_seconds_and_refused_when_they_are_not_numbers(window, log_files, tmp_path):  # noqa: F811
    first, second = _two_logs(window, log_files, tmp_path)
    window.set_source_offset_text(second, "1,5")
    _settled(window)
    assert second.offset_ns == 1_500_000_000
    assert window.logs_panel.table.item(1, 4).text() == "1.5"
    window.set_source_offset_text(second, "soon")
    _settled(window)
    assert second.offset_ns == 1_500_000_000 and "soon" in window.status_label.text()
    window.set_source_offset_text(second, "1e30")  # beyond what the time axis can hold
    _settled(window)
    assert second.offset_ns == 1_500_000_000


def test_the_signal_list_survives_a_rebuild_of_the_merged_view(window, log_files, tmp_path):  # noqa: F811
    from can_toolbox.canlog.refs import SignalRef

    first, second = _two_logs(window, log_files, tmp_path)
    window.plot_signal(SignalRef(1, 0x100, "Engine", "Rpm"))
    _settled(window)
    assert len(window.signals.entries()) == 1
    window.set_source_offset(second, 2_000_000_000)
    _settled(window)
    assert [entry.ref.signal for entry in window.signals.entries()] == ["Rpm"]
    assert len(window.series_for(SignalRef(1, 0x100, "Engine", "Rpm")).time) == 40


def test_a_stale_build_is_dropped_when_the_settings_change_again(window, log_files, tmp_path):  # noqa: F811
    first, second = _two_logs(window, log_files, tmp_path)
    window.logs.merge_mode = "timestamp_only"
    window.source_control.request_build()
    window.logs.merge_mode = "date_time"
    window.source_control.request_build()  # the second request supersedes the first, whichever one the worker started
    _settled(window)
    assert not window.source_control.build_pending
    assert window.logs.merged.view.log.frames.start_time == pytest.approx(first.log.frames.start_time)


def test_the_workspace_keeps_enabled_logs_offsets_and_merge_mode(window, log_files, tmp_path, legacy):  # noqa: F811
    first, second = _two_logs(window, log_files, tmp_path)
    window.set_source_offset(second, 250_000_000)
    _settled(window)
    window.set_merge_mode("timestamp_only")
    _settled(window)
    window.save_workspace(tmp_path / "pair.json")
    saved = tmp_path / "pair.cantoolbox.json"
    data = json.loads(saved.read_text(encoding="utf-8"))["measurement"]
    assert data["merge_mode"] == "timestamp_only" and [s["enabled"] for s in data["sources"]] == [True, True]
    assert [s["offset_ns"] for s in data["sources"]] == [0, 250_000_000]

    other = MainWindow(QSettings(str(tmp_path / "other.ini"), QSettings.Format.IniFormat), legacy=legacy)
    try:
        other.open_workspace(saved)
        wait_until(lambda: len(other.logs) == 2)
        _settled(other)
        assert other.logs.merging and other.logs.merge_mode == "timestamp_only"
        assert [entry.offset_ns for entry in other.logs] == [0, 250_000_000]
        assert other.logs.current is other.logs.merged and len(other.view.frames) == len(window.view.frames)
        assert other.merge_timestamp_action.isChecked() and not other.merge_date_time_action.isChecked()
    finally:
        other.wait_for_workers()
        other.workspace_control.mark_clean()
        other.close()
        other.deleteLater()


def test_the_source_column_names_the_file_of_each_frame_and_copy_follows_the_visible_columns(window, log_files, tmp_path):  # noqa: F811
    from can_toolbox.ui.logview.trace import SOURCE_COLUMN

    first, second = _two_logs(window, log_files, tmp_path)
    assert window.trace.isColumnHidden(SOURCE_COLUMN)  # hidden until asked for
    window.filters.mode_input.setCurrentIndex(window.filters.mode_input.findData("chronological"))
    _settled(window)
    names = {window.model.index(row, SOURCE_COLUMN).data() for row in range(window.model.rowCount())}
    assert names == {"drive.blf", "other.blf"}
    assert "Source" not in window.model.copy_text([0], window.trace.visible_columns()).splitlines()[0]

    window.set_trace_column_visible(SOURCE_COLUMN, True)
    header = window.model.copy_text([0], window.trace.visible_columns()).splitlines()
    assert header[0].endswith("Source") and header[1].split("\t")[-1] in names
    assert json.loads(window._settings.value("logview/trace/columns", type=str)) == []
    window.set_trace_column_visible(SOURCE_COLUMN, False)
    assert json.loads(window._settings.value("logview/trace/columns", type=str)) == ["Source"]


def _source_actions(win):
    """The entries of the Source section of the trace's Filters menu (empty while it is not offered)."""
    found, inside = [], False
    for action in win.filters.filters_menu.actions():
        if action.isSeparator() or (not action.isEnabled() and not action.isCheckable()):  # a heading
            inside = action.text() == "Source"
            continue
        if inside:
            found.append(action)
    return found


def _pick_source(win, name):
    next(action for action in _source_actions(win) if action.text() == name).trigger()


def test_the_source_filter_appears_with_two_logs_and_keeps_one_of_them(window, log_files, tmp_path):  # noqa: F811
    _load(window, log_files[0])
    assert not _source_actions(window)
    _two_logs(window, log_files, tmp_path)
    second = window.logs.find(str(tmp_path / "other.blf"))
    assert second is not None and [entry.name for entry in window.logs] == ["drive.blf", "other.blf"]
    names = [action.text() for action in _source_actions(window)]
    assert sorted(names) == ["All", "drive.blf", "other.blf"] and names[0] == "All"

    # The item named after the second log shows that log's frames, whatever index its source has.
    _pick_source(window, "other.blf")
    _settled(window)
    chosen = window.filters.source()
    assert window.filters.current_filter().sources == frozenset({chosen})
    assert window.view.rows is not None and len(window.view.rows) == len(second.log.frames)

    window.set_source_offset(second, 1_000_000_000)  # the merged view is built again
    _settled(window)
    assert [a.text() for a in _source_actions(window) if a.isChecked()] == ["other.blf"] and len(window.view.rows) == len(second.log.frames)

    window.set_source_enabled(second, False)
    _settled(window)
    assert not _source_actions(window) and window.filters.current_filter().sources == frozenset()


def _folder_of_logs(tmp_path):
    """``logs/``: three readable logs (starting 20, 0 and 10 s after the epoch), a corrupt one and a note."""
    folder = tmp_path / "logs"
    folder.mkdir()
    for name, offset in (("a_last.blf", 20), ("b_first.blf", 0), ("c_middle.blf", 10)):
        _write_blf(folder / name, EPOCH + offset, channel=offset // 10)
    (folder / "broken.blf").write_bytes(b"this is not a blf file")
    (folder / "notes.txt").write_text("not a log", encoding="utf-8")
    return folder


def _answer_folder_dialog(monkeypatch, folder, recursive=False):
    from PySide6.QtWidgets import QDialog

    from can_toolbox.ui.logview import dialogs

    def run(self):
        self.folder_input.setText(str(folder))
        self.subfolders_input.setChecked(recursive)
        self._rescan()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(dialogs.AddFolderDialog, "exec", run)


def test_the_add_folder_dialog_counts_the_logs_and_warns_about_a_lot_of_data(window, tmp_path, monkeypatch):  # noqa: F811
    from can_toolbox.ui.logview import dialogs

    folder = _folder_of_logs(tmp_path)
    (folder / "deeper").mkdir()
    _write_blf(folder / "deeper" / "inner.blf", EPOCH + 30)
    dialog = dialogs.AddFolderDialog(window, window._binder)
    try:
        assert not dialog.ok_button.isEnabled() and not dialog.recursive()
        dialog.folder_input.setText(str(folder))
        dialog.folder_input.editingFinished.emit()
        assert dialog.summary_label.text().startswith("4 log files,") and dialog.ok_button.isEnabled()
        assert [path.name for path in dialog.files()] == ["a_last.blf", "b_first.blf", "broken.blf", "c_middle.blf"]
        assert not dialog.warning_label.text()
        dialog.subfolders_input.setChecked(True)
        assert dialog.summary_label.text().startswith("5 log files,")
        monkeypatch.setattr(dialogs, "FOLDER_WARN_FILES", 4)
        dialog._rescan()
        assert dialog.warning_label.text()
        dialog.folder_input.setText(str(tmp_path / "missing"))
        dialog.folder_input.editingFinished.emit()
        assert not dialog.ok_button.isEnabled() and dialog.summary_label.text() == "Not a folder."
        (tmp_path / "empty").mkdir()
        dialog.folder_input.setText(str(tmp_path / "empty"))
        dialog.folder_input.editingFinished.emit()
        assert dialog.summary_label.text() == "No log files in this folder." and not dialog.ok_button.isEnabled()
    finally:
        dialog.deleteLater()


def test_add_folder_adds_every_readable_log_in_start_order_and_reports_the_broken_one(window, log_files, tmp_path, monkeypatch):  # noqa: F811
    folder = _folder_of_logs(tmp_path)
    _answer_folder_dialog(monkeypatch, folder)
    window.add_folder_action.trigger()
    wait_until(lambda: not window.is_busy() and len(window.logs) == 3)
    _settled(window)
    assert [entry.name for entry in window.logs] == ["b_first.blf", "c_middle.blf", "a_last.blf"]
    assert all(entry.enabled for entry in window.logs) and window.logs.merging
    assert len(window.view.frames) == 30
    assert "Added 3 logs" in window.status_label.text() and "1 could not be read" in window.status_label.text()
    info = window.info.toPlainText()
    assert "[!] Could not read" in info and "broken.blf" in info
    assert [entry.path for entry in window.logs] == sorted((entry.path for entry in window.logs),
                                                           key=lambda p: {"b_first.blf": 0, "c_middle.blf": 1,
                                                                          "a_last.blf": 2}[Path(p).name])
    # The trace follows the new order: the Source filter lists the logs the way they were sorted.
    assert [action.text() for action in _source_actions(window)] == ["All", "b_first.blf", "c_middle.blf", "a_last.blf"]


def test_add_folder_keeps_the_logs_already_open_and_includes_subfolders_on_request(window, log_files, tmp_path, monkeypatch):  # noqa: F811
    folder = _folder_of_logs(tmp_path)
    (folder / "deeper").mkdir()
    _write_blf(folder / "deeper" / "inner.blf", EPOCH + 30, channel=5)
    _load(window, log_files[0])
    _answer_folder_dialog(monkeypatch, folder, recursive=True)
    window.add_folder_action.trigger()
    wait_until(lambda: not window.is_busy() and len(window.logs) == 5)
    _settled(window)
    assert window.logs.entries[0].name == "drive.blf" and window.logs.entries[0].enabled
    assert [entry.name for entry in window.logs][1:] == ["b_first.blf", "c_middle.blf", "a_last.blf", "inner.blf"]
    assert window.logs.merging and len(window.logs.enabled_entries()) == 5

    window.add_folder_action.trigger()  # the same folder again: nothing new, nothing breaks
    _settled(window)
    assert len(window.logs) == 5


def test_a_dropped_folder_is_accepted_and_opens_the_add_folder_dialog(window, log_files, tmp_path, monkeypatch):  # noqa: F811
    from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
    from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent

    folder = _folder_of_logs(tmp_path)
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(folder))])
    enter = QDragEnterEvent(QPoint(5, 5), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                            Qt.KeyboardModifier.NoModifier)
    enter.ignore()
    window.dragEnterEvent(enter)
    assert enter.isAccepted()

    elsewhere = QMimeData()
    elsewhere.setUrls([QUrl.fromLocalFile(str(folder / "notes.txt"))])
    entered = QDragEnterEvent(QPoint(5, 5), Qt.DropAction.CopyAction, elsewhere, Qt.MouseButton.LeftButton,
                              Qt.KeyboardModifier.NoModifier)
    window.dragEnterEvent(entered)  # taken, so the move below can be refused and the preview can leave
    refused = QDragMoveEvent(QPoint(5, 5), Qt.DropAction.CopyAction, elsewhere, Qt.MouseButton.LeftButton,
                             Qt.KeyboardModifier.NoModifier)
    window.dragMoveEvent(refused)
    assert not refused.isAccepted()

    _answer_folder_dialog(monkeypatch, folder)
    window.dropEvent(QDropEvent(QPointF(5, 5), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                                Qt.KeyboardModifier.NoModifier))
    wait_until(lambda: not window.is_busy() and len(window.logs) == 3)
    _settled(window)
    assert len(window.logs) == 3 and window.logs.merging


def test_the_add_folder_dialog_scans_on_confirmation_and_refuses_an_endless_folder(window, tmp_path, monkeypatch):  # noqa: F811
    from can_toolbox.ui.logview import dialogs

    folder = _folder_of_logs(tmp_path)
    dialog = dialogs.AddFolderDialog(window, window._binder)
    try:
        dialog.folder_input.setText(str(folder))  # typing alone scans nothing
        assert dialog.summary_label.text() == "Choose a folder." and not dialog.files()
        dialog.accept()  # OK confirms the folder first
        assert len(dialog.files()) == 4 and dialog.result() == dialog.DialogCode.Accepted
        monkeypatch.setattr(dialogs, "FOLDER_SCAN_LIMIT", 2)
        dialog._rescan()
        assert "More than 2 log files" in dialog.summary_label.text()
        assert not dialog.files() and not dialog.ok_button.isEnabled()
    finally:
        dialog.deleteLater()


def test_a_failed_or_cancelled_merge_goes_back_to_the_log_on_screen(window, log_files, tmp_path):  # noqa: F811
    first, second = _two_logs(window, log_files, tmp_path)
    window.set_source_enabled(second, False)
    _settled(window)
    window._snapshot_graph_state()
    window.logs.set_enabled(second, True)  # ticked, merged view not built yet
    assert window.logs.merging and window.logs.current is first
    window.workspace_control.deferred = object()
    window.source_control.on_build_failed("boom")
    assert window.workspace_control.deferred is None and window.source_control.inherited is None
    assert [entry.enabled for entry in window.logs] == [True, False]
    assert "boom" in window.status_label.text() and window.logs.current is first
    assert "merged" not in window.file_label.text()

    window.workspace_control.deferred = object()
    window.source_control.inherited = (0, 1)
    window.source_control.cancel_load()
    assert window.workspace_control.deferred is None and window.source_control.inherited is None


def test_a_new_workspace_clears_the_pending_source_state(window):  # noqa: F811
    sources = window.source_control
    reads = sources.reads
    reads.queue.append("a.blf")
    reads.requested_offset["a.blf"] = 5
    reads.add_also.add("a.blf")
    reads.rebuild_paths.add("a.blf")
    reads.locating["a.blf"] = object()
    reads.begin("a.blf", offset_ns=0, dbcs=[], rebuild=False)
    sources.build_pending = True
    sources.inherited = (0, 1)
    window.workspace_control.reset()
    assert not reads.queue and not reads.requested_offset and not reads.add_also
    assert not reads.rebuild_paths and not reads.locating and reads.running is None
    assert sources.build_pending is False and sources.inherited is None


def test_the_source_filter_keeps_its_log_when_another_one_is_closed(window, log_files, tmp_path):  # noqa: F811
    first, second = _two_logs(window, log_files, tmp_path)
    third = _write_blf(tmp_path / "third.blf", EPOCH + 9, channel=2)
    window.add_logs([str(third)])
    wait_until(lambda: len(window.logs) == 3)
    _settled(window)
    _pick_source(window, "other.blf")
    _settled(window)
    assert window.filters.current_filter().sources == frozenset({1})

    window.close_logs([first])  # other.blf is source 0 now
    _settled(window)
    assert [a.text() for a in _source_actions(window) if a.isChecked()] == ["other.blf"]
    assert window.filters.current_filter().sources == frozenset({0})
    assert len(window.view.rows) == len(second.log.frames)


def test_sources_the_workspace_could_not_find_stay_in_the_saved_file(window, log_files, tmp_path, legacy):  # noqa: F811
    from can_toolbox.canlog.workspace import SourceEntry, Workspace, save_workspace

    present = _write_blf(tmp_path / "present.blf", EPOCH)
    absent = tmp_path / "gone.blf"
    path = save_workspace(tmp_path / "partial.cantoolbox.json",
                          Workspace(sources=(SourceEntry(str(present)), SourceEntry(str(absent), False, 5))))
    window.open_workspace(path)
    wait_until(lambda: len(window.logs) == 1)
    _settled(window)
    assert "[!] Not found" in window.info.toPlainText() and "gone.blf" in window.info.toPlainText()
    window.save_workspace(tmp_path / "again.json")
    sources = json.loads((tmp_path / "again.cantoolbox.json").read_text(encoding="utf-8"))["measurement"]["sources"]
    assert [Path(source["path"]).name for source in sources] == ["present.blf", "gone.blf"]
    assert sources[1]["offset_ns"] == 5 and sources[1]["enabled"] is False
