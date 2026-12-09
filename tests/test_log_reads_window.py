"""Reading logs in the real window: each result lands on the log it was read for, whatever else happens meanwhile."""

from __future__ import annotations

import os

import pytest

pytest.importorskip("PySide6.QtCore")
from can_toolbox.ui.logview.tasks import Task  # noqa: E402
from tests.test_logview_window import (  # noqa: E402, F401  (fixtures and helpers)
    _load,
    app,
    legacy,
    log_files,
    settings,
    wait_until,
    window,
)
from tests.test_measurement_window import _settled, _two_logs, _write_blf  # noqa: E402

pytestmark = pytest.mark.gui

EPOCH = 1_700_000_000


def _summary(window):  # noqa: F811
    """``[(name the entry shows, name of the file it holds, frames it holds)]`` for every open log."""
    return [(entry.name, entry.log.path.name, len(entry.log.frames)) for entry in window.logs]


def test_a_task_stays_active_until_its_end_is_delivered(app):  # noqa: F811
    task = Task(lambda _task: 1)
    assert not task.active
    task.start()
    task.wait(10000)
    # The thread is over, but its result and ``finished`` are still queued for the GUI thread.
    assert not task.isRunning() and task.active
    wait_until(lambda: not task.active)
    task.mark_delivered()  # idempotent
    assert not task.active


def test_reopening_the_shown_log_then_adding_another_keeps_each_log_under_its_name(window, log_files, tmp_path):  # noqa: F811
    other = _write_blf(tmp_path / "other.blf", EPOCH + 5, channel=1)
    _load(window, log_files[0])
    frames = len(window.logs.entries[0].log.frames)

    window.open_log(str(log_files[0]))
    window.worker.wait(10000)  # the run is over, its result is not delivered yet
    assert window.is_busy()
    window.add_logs([str(other)])
    assert window.source_control.reads.queue == [str(other)]
    _settled(window)

    assert _summary(window) == [("drive.blf", "drive.blf", frames), ("other.blf", "other.blf", 10)]
    assert all(entry.enabled for entry in window.logs) and window.logs.merging
    assert len(window.view.frames) == frames + 10


def test_a_read_lands_under_its_own_path_whatever_the_window_shows(window, log_files, tmp_path):  # noqa: F811
    other = _write_blf(tmp_path / "other.blf", EPOCH + 5, channel=1)
    _load(window, log_files[0])
    window.add_logs([str(other)])
    window.log_path = str(log_files[0])  # the window now says another log than the one being read
    _settled(window)

    assert _summary(window) == [("drive.blf", "drive.blf", 81), ("other.blf", "other.blf", 10)]
    assert all(entry.enabled for entry in window.logs) and window.logs.merging
    assert window.source_control.reads.add_also == set()


def test_closing_a_log_while_another_is_added_keeps_both_apart(window, log_files, tmp_path):  # noqa: F811
    first, _second = _two_logs(window, log_files, tmp_path)  # drive.blf and other.blf, merged
    added = _write_blf(tmp_path / "added.blf", EPOCH + 9, count=7, channel=2)
    window.add_logs([str(added)])
    window.close_logs([first])
    _settled(window)

    assert _summary(window) == [("other.blf", "other.blf", 10), ("added.blf", "added.blf", 7)]
    assert all(entry.enabled for entry in window.logs) and window.logs.merging
    assert window.source_control.reads.add_also == set() and window.source_control.reads.running is None


def test_cancel_drops_a_result_already_on_its_way(window, log_files, tmp_path):  # noqa: F811
    other = _write_blf(tmp_path / "other.blf", EPOCH + 5, channel=1)
    _load(window, log_files[0])
    window.add_logs([str(other)])
    window.worker.wait(10000)  # the read is over, its result is not delivered yet
    window.source_control.cancel_load()
    _settled(window)

    assert [entry.name for entry in window.logs] == ["drive.blf"] and window.logs.find(str(other)) is None
    assert window.status_label.text() == "Cancelled."
    assert window.logs.active is window.logs.entries[0]


def test_a_log_closed_while_queued_for_reload_stays_closed(window, log_files, tmp_path):  # noqa: F811
    first, second = _two_logs(window, log_files, tmp_path)
    window._reload_shown()  # both enabled logs are read again, one after the other
    assert window.source_control.reads.queue == [second.path]
    window.close_logs([second])
    _settled(window)

    assert [entry.name for entry in window.logs] == ["drive.blf"] and window.logs.find(second.path) is None
    assert window.logs.active is window.logs.entries[0] and window.view is window.logs.entries[0].view
    assert window.model.rowCount() == 3  # the three rows drive.blf alone shows


def test_a_log_closed_while_it_is_reread_stays_closed(window, log_files, tmp_path):  # noqa: F811
    first, _second = _two_logs(window, log_files, tmp_path)
    window.reload_log(first)
    window.close_logs([first])
    _settled(window)

    assert _summary(window) == [("other.blf", "other.blf", 10)]
    assert window.logs.active is window.logs.entries[0] and not window.logs.missing
    assert "Reading" not in window.status_label.text() and "frames" in window.status_label.text()


def test_a_log_closed_while_its_offset_is_applied_stays_closed(window, log_files, tmp_path):  # noqa: F811
    first, _second = _two_logs(window, log_files, tmp_path)
    window.set_source_offset(first, 1_000_000_000)
    window.close_logs([first])
    _settled(window)

    assert _summary(window) == [("other.blf", "other.blf", 10)]
    assert window.logs.active is window.logs.entries[0]
    assert window.source_control.reads.requested_offset == {}
    assert "Applying" not in window.status_label.text() and "frames" in window.status_label.text()


def test_the_only_log_closed_while_it_is_reread_leaves_nothing_open(window, log_files):  # noqa: F811
    _load(window, log_files[0])
    entry = window.logs.entries[0]
    window.reload_log(entry)
    window.close_logs([entry])
    _settled(window)

    assert len(window.logs) == 0 and window.view is None
    assert window.status_label.text() == "Removed drive.blf"


def test_a_failed_read_of_a_log_closed_meanwhile_is_not_reported(window, log_files, monkeypatch):  # noqa: F811
    from can_toolbox.ui.logview import source_control

    _load(window, log_files[0])
    other = window.logs.entries[0]

    def fail(*_args, **_kwargs):
        raise OSError("disk gone")

    monkeypatch.setattr(source_control, "load_view", fail)
    window.reload_log(other)
    window.close_logs([other])
    _settled(window)

    assert len(window.logs) == 0 and not window.logs.missing
    assert "disk gone" not in window.status_label.text()


def test_closing_does_not_ask_about_a_task_whose_thread_has_ended(window, log_files):  # noqa: F811
    window.open_log(str(log_files[0]))
    window.worker.wait(10000)  # the thread is over; its result and `finished` are still queued
    assert window.is_busy()
    assert window.busy_widgets() == []  # nothing is running that closing would cut short
    _settled(window)


_SPELLINGS = pytest.mark.skipif(os.path.normcase("A") == "A", reason="this file system is case sensitive")


@_SPELLINGS
def test_a_log_opened_or_added_under_another_spelling_is_the_same_log(window, log_files):  # noqa: F811
    drive = str(log_files[0])
    _load(window, drive)
    entry = window.logs.entries[0]

    window.add_logs([drive.upper()])  # already open: nothing is read, nothing is added
    assert not window.is_busy() and window.source_control.reads.queue == [] and len(window.logs) == 1

    window.open_log(drive.upper())  # a reload keeps the open log's own spelling
    _settled(window)
    assert [e.path for e in window.logs] == [drive] and window.logs.entries[0] is entry


@_SPELLINGS
def test_a_workspace_saved_after_two_spellings_were_opened_has_one_source(window, log_files, tmp_path):  # noqa: F811
    from can_toolbox.canlog.workspace import load_workspace

    drive = str(log_files[0])
    _load(window, drive)
    window.open_logs([drive.upper(), drive.replace("\\", "/")])
    _settled(window)
    assert len(window.logs) == 1
    saved = tmp_path / "once.cantoolbox.json"
    assert window.save_workspace(saved)
    assert len(load_workspace(saved).sources) == 1  # it opens again: no log is listed twice
