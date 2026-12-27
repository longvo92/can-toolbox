"""Background work for the log viewer: one thread per load, export or statistics run."""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PySide6.QtCore import QThread, Signal


class Task(QThread):
    """Run one callable off the GUI thread; ``progress`` receives a 0-1000 fraction."""

    progress = Signal(int)
    stage = Signal(object)  # what the work is doing now, in the terms of whoever started it
    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, work: Callable[[Task], Any]) -> None:
        super().__init__()
        self._work = work
        self.cancelled = threading.Event()
        self._delivered = False
        self._reported = -1
        # First, so that by the time any later ``finished`` slot runs this worker no longer counts as active.
        self.finished.connect(self.mark_delivered)

    @property
    def active(self) -> bool:
        """True from ``start()`` until the GUI thread has handled this worker's ``finished``.

        ``isRunning()`` turns False when the thread ends, but the ``succeeded``/``failed`` and ``finished``
        signals it emitted are still queued for the GUI thread; a new read started in that gap would be
        mistaken for the one whose result is about to arrive. Anything that asks "is a task in progress" uses
        this, not ``isRunning()``.
        """
        return (self.isRunning() or self.isFinished()) and not self._delivered

    def mark_delivered(self) -> None:
        """The GUI thread has seen this worker end: it is no longer active (idempotent)."""
        self._delivered = True

    def report(self, done: int, total: int) -> None:
        self.report_fraction(done / total if total else 0.0)

    def report_fraction(self, fraction: float) -> None:
        """Tell the window how far the work is (0-1); the same value twice is not sent again."""
        value = max(0, min(1000, int(1000 * fraction)))
        if value != self._reported:
            self._reported = value
            self.progress.emit(value)

    def run(self) -> None:
        try:
            result = self._work(self)
        except Exception as exc:  # surfaced in the window, never swallowed
            if not self.cancelled.is_set():
                self.failed.emit(str(exc) or type(exc).__name__)
            return
        if not self.cancelled.is_set():
            self.succeeded.emit(result)


def decode_series(source, refs, task: Task | None = None) -> tuple[dict, dict]:
    """Decode ``refs`` from one log's ``SignalSource`` (Qt-free work).

    Returns ``({ref: series or None}, {ref: error text})``: a signal the log does
    not carry is ``None``; one that fails to decode is ``None`` too and its error
    is reported, so it is neither retried forever nor shown as plain absence.
    """
    decoded: dict = {}
    errors: dict = {}
    for ref in refs:
        if task is not None and task.cancelled.is_set():
            break
        try:
            decoded[ref] = source.series(ref)
        except KeyError:
            decoded[ref] = None  # the log does not carry it
        except Exception as exc:  # reported in the window, never swallowed
            decoded[ref] = None
            errors[ref] = str(exc) or type(exc).__name__
    return decoded, errors


READ_SHARE = 0.9  # of a load's progress bar that reading the file takes


@dataclass(frozen=True, eq=False)
class LoadedLog:
    """One log as read (``log``, logged channel numbers) and the view the window shows of it."""

    log: Any  # LogFile
    view: Any  # LogView


def load_view(path: Path, assignments, task: Task | None = None, *, offset_ns: int = 0) -> LoadedLog:
    """Read a log, shift it, sort it and attach DBCs."""
    from can_toolbox.canlog import open_log

    cancel = task.cancelled.is_set if task else None
    # Reading is most of the work; sorting and attaching the DBCs take the last tenth of the bar.
    reading = (lambda done, total: task.report_fraction(READ_SHARE * done / total if total else 0.0)) if task else None
    log = open_log(path, progress=reading, cancel=cancel)
    if task:
        task.report_fraction(READ_SHARE)
        task.stage.emit("prepare")  # sorting and the DBC files cannot say how far they are
    loaded = rebuild_view(log, assignments, task, offset_ns=offset_ns)
    if task:
        task.report_fraction(1.0)
    return loaded


def build_merged_view(measurement, assignments, task: Task | None = None):
    """Merge the enabled sources of ``measurement`` and attach DBCs; returns the :class:`LogView`."""
    from can_toolbox.canlog.database import LogDatabase
    from can_toolbox.canlog.view import LogView

    cancel = task.cancelled.is_set if task else None
    built = measurement.build(cancel=cancel)
    view = LogView(built, LogDatabase.load(assignments, cancel=cancel))
    view.prepare_signals()
    return view


def rebuild_view(log, assignments, task: Task | None = None, *, offset_ns: int = 0) -> LoadedLog:
    """Shift a log already read, sort it and attach DBCs; the file is not read again."""
    from can_toolbox.canlog.database import LogDatabase
    from can_toolbox.canlog.measurement import Measurement, Source
    from can_toolbox.canlog.view import LogView

    cancel = task.cancelled.is_set if task else None
    built = Measurement((Source(log, True, offset_ns),)).build(cancel=cancel)
    view = LogView(built, LogDatabase.load(assignments, cancel=cancel))
    view.prepare_signals()
    return LoadedLog(log, view)
