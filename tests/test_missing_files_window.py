# ruff: noqa: F811  (fixtures imported from test_logview_window)
"""Opening a workspace whose DBC or log is gone: the question, the replacements and what Save keeps."""

from __future__ import annotations

import json
import shutil

import pytest

pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication  # noqa: E402

from can_toolbox.canlog.missing import MissingFile, Replacement  # noqa: E402
from can_toolbox.canlog.workspace import load_workspace  # noqa: E402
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


def _broken_workspace(window, log_files, tmp_path):
    """A saved workspace (one DBC on channel 2, one log) whose files are then moved away; returns the paths."""
    blf, dbc = log_files
    _load(window, blf)
    window.dbc_assignments = [(str(dbc), 2)]
    path = tmp_path / "session.cantoolbox.json"
    assert window.save_workspace(path)
    moved = tmp_path / "moved"
    moved.mkdir()
    new_blf, new_dbc = moved / "drive.blf", moved / "renamed.dbc"
    shutil.copy(blf, new_blf)
    shutil.copy(dbc, new_dbc)
    blf.unlink()
    dbc.unlink()
    window.new_workspace()
    _settled(window)
    return path, blf, dbc, new_blf, new_dbc


def test_a_workspace_with_nothing_missing_never_asks(window, log_files, tmp_path, monkeypatch):
    _load(window, log_files[0])
    path = tmp_path / "s.cantoolbox.json"
    assert window.save_workspace(path)
    asked = []
    monkeypatch.setattr(window, "_ask_missing_files", lambda items, *, opening: asked.append(items) or [])
    window.open_workspace(path)
    _settled(window)
    assert asked == []


def test_opening_asks_once_with_the_dbc_and_the_log_before_any_log_loads(window, log_files, tmp_path, monkeypatch):
    path, blf, dbc, *_ = _broken_workspace(window, log_files, tmp_path)
    calls = []

    def ask(items, *, opening):
        calls.append((list(items), opening, len(window.logs)))
        return []

    monkeypatch.setattr(window, "_ask_missing_files", ask)
    window.open_workspace(path)
    _settled(window)
    assert calls == [([MissingFile("dbc", str(dbc), 2), MissingFile("log", str(blf))], True, 0)]
    assert window.missing_button.isVisibleTo(window) is False or window.missing_button.text()
    assert not window.missing_button.isHidden() and "2" in window.missing_button.text()


def test_replacing_a_dbc_with_another_name_keeps_its_channel_and_the_trace_decodes(window, log_files, tmp_path,
                                                                                    monkeypatch):
    path, blf, dbc, new_blf, new_dbc = _broken_workspace(window, log_files, tmp_path)
    monkeypatch.setattr(window, "_ask_missing_files", lambda items, *, opening: [
        Replacement(MissingFile("dbc", str(dbc), 2), str(new_dbc)),
        Replacement(MissingFile("log", str(blf)), str(new_blf)),
    ])
    window.open_workspace(path)
    _settled(window)
    assert window.dbc_assignments == [(str(new_dbc), 2)]
    assert [entry.path for entry in window.logs] == [str(new_blf)] and not window.logs.missing
    assert window.missing_button.isHidden()
    assert window.is_dirty()  # the new paths are something to save
    assert window.save_workspace(path)
    stored = load_workspace(path)
    assert stored.dbcs == ((str(new_dbc), 2),) and [source.path for source in stored.sources] == [str(new_blf)]
    assert not window.is_dirty()


def test_cancel_leaves_the_window_as_it_was(window, log_files, tmp_path, monkeypatch):
    path, *_ = _broken_workspace(window, log_files, tmp_path)
    before = list(window.dbc_assignments)
    monkeypatch.setattr(window, "_ask_missing_files", lambda items, *, opening: None)
    window.open_workspace(path)
    _settled(window)
    assert window.dbc_assignments == before and len(window.logs) == 0 and window.workspace_control.pending is None


def test_skip_opens_with_the_files_still_missing_and_save_keeps_their_paths(window, log_files, tmp_path, monkeypatch):
    path, blf, dbc, *_ = _broken_workspace(window, log_files, tmp_path)
    monkeypatch.setattr(window, "_ask_missing_files", lambda items, *, opening: [])
    window.open_workspace(path)
    _settled(window)
    assert window.dbc_assignments == [(str(dbc), 2)] and window.logs.find_missing(str(blf)) is not None
    assert not window.missing_button.isHidden()
    window.save_workspace(path)
    stored = load_workspace(path)
    assert stored.dbcs == ((str(dbc), 2),) and [source.path for source in stored.sources] == [str(blf)]


def test_removing_a_missing_dbc_drops_it_from_the_workspace(window, log_files, tmp_path, monkeypatch):
    path, blf, dbc, new_blf, _ = _broken_workspace(window, log_files, tmp_path)
    monkeypatch.setattr(window, "_ask_missing_files", lambda items, *, opening: [
        Replacement(MissingFile("dbc", str(dbc), 2), None),
        Replacement(MissingFile("log", str(blf)), str(new_blf)),
    ])
    window.open_workspace(path)
    _settled(window)
    assert window.dbc_assignments == [] and window.is_dirty()


def test_the_status_label_reopens_the_question_and_applies_the_answer(window, log_files, tmp_path, monkeypatch):
    path, blf, dbc, new_blf, new_dbc = _broken_workspace(window, log_files, tmp_path)
    monkeypatch.setattr(window, "_ask_missing_files", lambda items, *, opening: [])
    window.open_workspace(path)
    _settled(window)
    seen = []

    def answer(items, *, opening):
        seen.append((list(items), opening))
        return [Replacement(MissingFile("dbc", str(dbc), 2), str(new_dbc)),
                Replacement(MissingFile("log", str(blf)), str(new_blf))]

    monkeypatch.setattr(window, "_ask_missing_files", answer)
    window.missing_button.click()
    _settled(window)
    assert seen[0][1] is False and len(seen[0][0]) == 2
    assert window.dbc_assignments == [(str(new_dbc), 2)] and window.missing_button.isHidden()
    assert [entry.path for entry in window.logs] == [str(new_blf)]


def test_the_dialog_locates_finds_in_a_folder_and_removes(app, tmp_path, monkeypatch):
    from can_toolbox.ui.logview.dialogs import MissingFilesDialog
    from can_toolbox.ui.widgets import TextBinder

    folder = tmp_path / "found"
    (folder / "deep").mkdir(parents=True)
    (folder / "deep" / "A.dbc").write_text("x")
    items = [MissingFile("dbc", str(tmp_path / "gone" / "a.dbc"), 1), MissingFile("dbc", str(tmp_path / "b.dbc")),
             MissingFile("log", str(tmp_path / "gone" / "c.blf"))]
    dialog = MissingFilesDialog(None, items, TextBinder("en"), opening=True)
    assert dialog.table.rowCount() == 3 and dialog.replacements() == []
    monkeypatch.setattr(dialog, "_pick_folder", lambda: str(folder))
    dialog._find_in_folder()
    assert [r.path for r in dialog.replacements()] == [str(folder / "deep" / "A.dbc")]
    assert dialog.table.item(0, 3).text() == str(folder / "deep" / "A.dbc")
    dialog.remove(1)
    dialog.locate(2, str(tmp_path / "c2.blf"))
    result = {r.item.name: r.path for r in dialog.replacements()}
    assert result == {"a.dbc": str(folder / "deep" / "A.dbc"), "b.dbc": None, "c.blf": str(tmp_path / "c2.blf")}
    dialog.skip_button.click()
    assert dialog.choice == "skip"
    other = MissingFilesDialog(None, items, TextBinder("en"), opening=False)
    assert other.skip_button.isHidden() and other.open_button.text() == "Apply"
    dialog.deleteLater()
    other.deleteLater()


def test_a_workspace_file_is_valid_json_after_replacements(window, log_files, tmp_path, monkeypatch):
    path, blf, dbc, new_blf, new_dbc = _broken_workspace(window, log_files, tmp_path)
    monkeypatch.setattr(window, "_ask_missing_files", lambda items, *, opening: [
        Replacement(MissingFile("dbc", str(dbc), 2), str(new_dbc)),
        Replacement(MissingFile("log", str(blf)), str(new_blf)),
    ])
    window.open_workspace(path)
    _settled(window)
    window.save_workspace(path)
    assert json.loads(path.read_text(encoding="utf-8"))


def test_the_status_label_locates_every_missing_log_in_one_answer(window, log_files, tmp_path, monkeypatch):
    blf, dbc = log_files
    second = tmp_path / "second.blf"
    shutil.copy(blf, second)
    _load(window, blf)
    window.open_logs([str(second)])
    _settled(window)
    path = tmp_path / "two.cantoolbox.json"
    assert window.save_workspace(path)
    moved = tmp_path / "moved"
    moved.mkdir()
    new_first, new_second = moved / "a.blf", moved / "b.blf"
    shutil.copy(blf, new_first)
    shutil.copy(second, new_second)
    blf.unlink()
    second.unlink()
    window.new_workspace()
    _settled(window)
    monkeypatch.setattr(window, "_ask_missing_files", lambda items, *, opening: [])
    window.open_workspace(path)
    _settled(window)
    monkeypatch.setattr(window, "_ask_missing_files", lambda items, *, opening: [
        Replacement(MissingFile("log", str(blf)), str(new_first)),
        Replacement(MissingFile("log", str(second)), str(new_second)),
    ])
    window.missing_button.click()
    _settled(window)
    assert sorted(entry.path for entry in window.logs) == sorted([str(new_first), str(new_second)])
    assert not window.logs.missing and window.missing_button.isHidden()
