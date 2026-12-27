# ruff: noqa: F811  (fixtures imported from test_logview_window)
"""Cancelling, closing and failing while the window works: what it says, and what is left."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest
import scipy.io

pytest.importorskip("PySide6.QtCore")
from PySide6.QtWidgets import QMessageBox  # noqa: E402

from can_toolbox.canlog.export import ExportJob, ExportRequest  # noqa: E402
from can_toolbox.ui import main_window  # noqa: E402
from can_toolbox.ui.logview import source_control, tasks  # noqa: E402
from tests.test_logview_window import (  # noqa: E402, F401  (fixtures and helpers)
    _load,
    app,
    legacy,
    log_files,
    settings,
    wait_until,
    window,
)
from tests.test_measurement_window import _settled, _write_blf  # noqa: E402

pytestmark = pytest.mark.gui

EPOCH = 1_700_000_000


def _logs(tmp_path, *names):
    return [str(_write_blf(tmp_path / f"{name}.blf", EPOCH + 5 + index, channel=1))
            for index, name in enumerate(names)]


def _job(tmp_path, *formats, **extra):
    return ExportJob(request=ExportRequest(), formats=formats, folder=tmp_path / "out", base_name="cut", **extra)


def _quit_anyway(monkeypatch) -> None:
    """Closing during a task asks first; a modal question would hang the test."""
    monkeypatch.setattr(main_window, "ask_question", lambda *_args: QMessageBox.StandardButton.Yes)


def _gate_reads(monkeypatch, held: str):
    """Reading ``held`` waits for the gate; every file read is recorded."""
    gate, read = threading.Event(), []
    load_view = source_control.load_view

    def gated(path, *args, **kwargs):
        read.append(Path(path).stem)
        if Path(path).stem == held:
            gate.wait(30)
        return load_view(path, *args, **kwargs)

    monkeypatch.setattr(source_control, "load_view", gated)
    return gate, read


def _gate_savemat(monkeypatch):
    started, gate = threading.Event(), threading.Event()
    save = scipy.io.savemat

    def gated(*args, **kwargs):
        started.set()
        gate.wait(30)
        return save(*args, **kwargs)

    monkeypatch.setattr(scipy.io, "savemat", gated)
    return started, gate


def test_cancel_during_a_batch_keeps_what_was_read_and_says_what_was_not(window, log_files, tmp_path, monkeypatch):
    _load(window, log_files[0])
    first, second, third = _logs(tmp_path, "first", "second", "third")
    gate, read = _gate_reads(monkeypatch, "second")
    window.add_logs([first, second, third])
    wait_until(lambda: "second" in read)

    window.cancel_button.click()

    # The read in progress is still ending, and the window says so.
    assert window.status_label.text() == "Cancelling…" and not window.cancel_button.isEnabled()
    gate.set()
    _settled(window)
    assert window.status_label.text() == "Cancelled. Queued files not opened: 1"
    assert [entry.name for entry in window.logs] == ["drive.blf", "first.blf"]
    assert read == ["first", "second"] and window.cancel_button.isEnabled()


def test_closing_during_a_batch_starts_no_further_read(window, log_files, tmp_path, monkeypatch):
    first, second = _logs(tmp_path, "first", "second")
    gate, read = _gate_reads(monkeypatch, "first")
    window.add_logs([first, second])
    wait_until(lambda: read == ["first"])
    release = threading.Timer(0.2, gate.set)
    release.start()
    _quit_anyway(monkeypatch)

    window.close()
    wait_until(lambda: not window.is_busy())
    release.join()

    assert read == ["first"] and not window.worker.isRunning()


def test_closing_waits_for_a_step_that_cannot_be_interrupted(window, log_files, tmp_path, monkeypatch):
    _load(window, log_files[0])
    started = threading.Event()
    save = scipy.io.savemat

    def slow(*args, **kwargs):
        started.set()
        time.sleep(5.5)  # longer than the window gives its other workers
        return save(*args, **kwargs)

    monkeypatch.setattr(scipy.io, "savemat", slow)
    window.start_export(_job(tmp_path, "mat"))
    assert started.wait(30)
    _quit_anyway(monkeypatch)

    window.close()

    assert not window.worker.isRunning()
    assert not list((tmp_path / "out").iterdir())  # cancelled by the close: nothing half written


def test_an_export_says_which_format_it_writes(window, log_files, tmp_path, monkeypatch):
    _load(window, log_files[0])
    started, gate = _gate_savemat(monkeypatch)
    window.start_export(_job(tmp_path, "blf", "mat"))

    wait_until(lambda: window.status_label.text() == "Exporting cut: MAT frames (2 of 2)…")
    assert window.progress.maximum() == 0  # a MAT save cannot say how far it is
    gate.set()
    wait_until(lambda: not window.is_busy())
    assert window.status_label.text().startswith("Exported")


def test_cancelling_an_export_keeps_complete_files_and_queued_logs(window, log_files, tmp_path, monkeypatch):
    _load(window, log_files[0])
    other, = _logs(tmp_path, "other")
    started, gate = _gate_savemat(monkeypatch)
    window.start_export(_job(tmp_path, "blf", "mat"))
    wait_until(started.is_set)
    window.add_logs([other])  # waits for the export

    window.cancel_button.click()

    assert window.status_label.text() == "Cancelling the export: waiting for the current step to end…"
    assert not window.cancel_button.isEnabled()
    said = []
    set_status = window._set_status

    def record(key, **parameters):
        set_status(key, **parameters)
        said.append(window.status_label.text())

    monkeypatch.setattr(window, "_set_status", record)
    gate.set()
    _settled(window)
    assert "Export cancelled. Complete files written: cut.blf" in said
    assert sorted(path.name for path in (tmp_path / "out").iterdir()) == ["cut.blf"]
    assert [entry.name for entry in window.logs] == ["drive.blf", "other.blf"]  # the queued log was still read


def test_a_cancel_that_comes_too_late_does_not_hide_the_files(window, log_files, tmp_path, monkeypatch):
    from can_toolbox.canlog import export as engine

    _load(window, log_files[0])
    written, gate = threading.Event(), threading.Event()
    export_table = engine.export_table

    def finish_then_wait(*args, **kwargs):
        result = export_table(*args, **kwargs)
        written.set()
        gate.wait(30)
        return result

    monkeypatch.setattr(engine, "export_table", finish_then_wait)
    window.start_export(_job(tmp_path, "blf"))
    wait_until(written.is_set)

    window.cancel_button.click()
    gate.set()
    wait_until(lambda: not window.is_busy())

    assert window.status_label.text() == "The export finished before it could be cancelled: 1 file(s) written."
    assert window.open_folder_button.isVisibleTo(window)


def test_a_failed_export_names_the_complete_files_and_can_be_run_again(window, log_files, tmp_path):
    _load(window, log_files[0])
    with pytest.MonkeyPatch.context() as patch:
        def broken(path, *_args, **_kwargs):
            Path(path).write_bytes(b"half a file")
            raise OSError("disk full")

        patch.setattr(scipy.io, "savemat", broken)
        window.start_export(_job(tmp_path, "blf", "mat"))
        wait_until(lambda: not window.is_busy())

    message = "Export failed: disk full · Complete files written: cut.blf"
    assert window.status_label.text() == message and f"[!] {message}" in window.info.toPlainText()
    assert window.open_folder_button.isVisibleTo(window)
    assert sorted(path.name for path in (tmp_path / "out").iterdir()) == ["cut.blf"]

    window.start_export(_job(tmp_path, "blf", "mat", overwrite=True))
    wait_until(lambda: not window.is_busy())

    assert window.status_label.text().startswith("Exported") and window._export_warnings == []
    assert sorted(path.name for path in (tmp_path / "out").iterdir()) == ["cut.blf", "cut.mat"]


def test_a_log_being_prepared_shows_activity_and_says_so(window, log_files, monkeypatch):
    gate = threading.Event()
    rebuild = tasks.rebuild_view

    def gated(*args, **kwargs):
        gate.wait(30)
        return rebuild(*args, **kwargs)

    monkeypatch.setattr(tasks, "rebuild_view", gated)
    window.open_log(str(log_files[0]))

    wait_until(lambda: window.status_label.text() == "Preparing drive.blf…")
    assert window.progress.maximum() == 0  # no denominator: activity, not a bar stuck at 90 %
    gate.set()
    wait_until(lambda: not window.is_busy())
