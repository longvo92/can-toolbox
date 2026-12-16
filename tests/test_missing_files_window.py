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


def test_the_dialog_locates_and_skip_drops_the_logs_left_without_a_file(app, tmp_path, monkeypatch):
    from can_toolbox.ui.logview.dialogs import MissingFilesDialog
    from can_toolbox.ui.widgets import TextBinder

    folder = tmp_path / "found"
    (folder / "deep").mkdir(parents=True)
    (folder / "deep" / "A.dbc").write_text("x")
    items = [MissingFile("dbc", str(tmp_path / "gone" / "a.dbc"), 1), MissingFile("dbc", str(tmp_path / "b.dbc")),
             MissingFile("log", str(tmp_path / "gone" / "c.blf"))]
    dialog = MissingFilesDialog(None, items, TextBinder("en"), opening=True)
    assert dialog.table.rowCount() == 3 and dialog.table.columnCount() == 2
    assert dialog.open_button.text() == "Skip"
    # A DBC left out stays listed as missing; a log left out is dropped, with nothing else to click.
    assert [(r.item.name, r.path) for r in dialog.replacements()] == [("c.blf", None)]
    monkeypatch.setattr(dialog, "_pick_folder", lambda: str(folder))
    dialog._find_in_folder()
    assert dialog.table.item(0, 1).text() == str(folder / "deep" / "A.dbc")
    assert dialog.open_button.text() == "Skip"
    dialog.locate(1, str(tmp_path / "b2.dbc"))
    dialog.locate(2, str(tmp_path / "c2.blf"))
    assert dialog.open_button.text() == "Open"
    assert [r.path for r in dialog.replacements()] == [
        str(folder / "deep" / "A.dbc"), str(tmp_path / "b2.dbc"), str(tmp_path / "c2.blf")]
    dialog.open_button.click()
    assert dialog.choice == "open"
    other = MissingFilesDialog(None, items, TextBinder("en"), opening=False)
    other.locate(0, "a"), other.locate(1, "b"), other.locate(2, "c")
    assert other.open_button.text() == "Apply"
    dialog.deleteLater()
    other.deleteLater()


def test_skipping_a_missing_log_drops_it_and_the_window_stays_usable(window, log_files, tmp_path, monkeypatch):
    from can_toolbox.canlog.refs import SignalRef

    blf = log_files[0]
    _load(window, blf)
    window.plot_signal(SignalRef(-1, 0x100, "Engine", "Rpm"))
    _settled(window)
    path = tmp_path / "s.cantoolbox.json"
    assert window.save_workspace(path)
    copy = tmp_path / "copy.blf"
    shutil.copy(blf, copy)
    blf.unlink()
    window.new_workspace()
    _settled(window)
    monkeypatch.setattr(window, "_ask_missing_files", lambda items, *, opening: [
        Replacement(MissingFile("log", str(blf)), None)])
    window.open_workspace(path)
    _settled(window)
    assert not len(window.logs) and not window.logs.missing and window.missing_button.isHidden()
    assert str(blf) in window.info.toPlainText() and window.is_dirty()
    # Without a log the workspace can still be worked on and saved.
    assert window.signal_panel.isEnabled() and window.info_action.isEnabled()
    assert window.save_workspace_action.isEnabled()
    assert [entry.ref.signal for entry in window.signals.entries()] == ["Rpm"]
    assert window.save_workspace(path)
    assert load_workspace(path).sources == ()
    window.open_log(str(copy))  # and the next log gets the workspace's signals
    _settled(window)
    assert [series.ref.signal for series in window.graph.series] == ["Rpm"]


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


def test_a_missing_definitions_file_is_listed_and_located(window, log_files, tmp_path, monkeypatch):
    from can_toolbox.canlog.missing import Replacement

    definitions = tmp_path / "signals.csv"
    window.export_definitions = str(definitions)
    assert window.missing_button.isVisibleTo(window)
    definitions.write_text("x", encoding="utf-8")
    moved = tmp_path / "moved.csv"
    definitions.rename(moved)
    monkeypatch.setattr(window, "_ask_missing_files",
                        lambda items, **_kwargs: [Replacement(item, str(moved)) for item in items])
    window.resolve_missing_files()
    assert window.export_definitions == str(moved) and not window.missing_button.isVisibleTo(window)
    moved.unlink()
    window.export_use_definitions = False  # not used: not asked for
    assert not window.missing_button.isVisibleTo(window)
