"""Reading logs in the real window: each result lands on the log it was read for, whatever else happens meanwhile."""

from __future__ import annotations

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
from tests.test_measurement_window import _settled, _write_blf  # noqa: E402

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
    assert window.source_control.queue == [str(other)]
    _settled(window)

    assert _summary(window) == [("drive.blf", "drive.blf", frames), ("other.blf", "other.blf", 10)]
    assert all(entry.enabled for entry in window.logs) and window.logs.merging
    assert len(window.view.frames) == frames + 10
