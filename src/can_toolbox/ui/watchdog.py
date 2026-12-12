"""Records when the UI thread stops answering, so a freeze leaves a trace.

A timer on the UI thread beats every 50 ms; a daemon thread looks at the beat and, when it is overdue, takes the UI
thread's stack once (file, line and function only: no source text, no locals, no widget text, no log path or signal
name). The entry is written by that thread when the UI recovers. Only :mod:`can_toolbox.ui.app` turns it on.
"""

from __future__ import annotations

import os
import sys
import threading
import time
import traceback
from collections import deque
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

INTERVAL = 0.05  # seconds between beats and between looks at them
THRESHOLD = 0.2  # a beat older than this is a stall
LATE = 0.15  # a watchdog wake-up later than this cannot trust what it sees
MAX_GAP = 60.0  # longer than this: the PC slept or the process was suspended
MAX_BYTES = 256 * 1024  # then the log moves to ``<name>.1``


class Tracker:
    """The decisions, without a clock or a thread. ``beat`` is called by the UI thread, ``poll`` by the watchdog."""

    def __init__(self, start: float) -> None:
        self.last = start  # latest beat
        self.woke = start  # latest poll
        self.gaps: deque[tuple[float, float]] = deque()  # (beat that started it, seconds)
        self.seen: tuple[float, list[str] | None] | None = None  # the stall being watched

    def beat(self, now: float) -> None:
        start, self.last = self.last, now
        if THRESHOLD < now - start <= MAX_GAP:
            self.gaps.append((start, now - start))

    def poll(self, now: float, capture: Callable[[], list[str] | None]) -> list[tuple[float, list[str] | None]]:
        """The stalls that ended: ``(seconds, stack or None when it cannot be trusted)``."""
        late = now - self.woke > LATE
        self.woke = now
        if late and self.seen is not None:
            self.seen = (self.seen[0], None)
        done = []
        while self.gaps:
            start, gap = self.gaps.popleft()
            stack = self.seen[1] if self.seen and self.seen[0] == start else None
            done.append((gap, stack))
        last = self.last
        if now - last > THRESHOLD and (self.seen is None or self.seen[0] != last):
            stack = None if late else capture()
            if self.last != last:  # recovered while looking: the stack is of something else
                stack = None
            self.seen = (last, stack)
        return done


class StallWatchdog(QObject):
    failed = Signal(str)  # the log could not be written (once until a write works again); on the UI thread

    def __init__(self, path: Path, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.path = path
        self.error = ""  # why the last write failed; "" when it worked
        self._reported = ""
        self.timer = QTimer(self)
        self.timer.setInterval(int(INTERVAL * 1000))
        self.timer.timeout.connect(self._beat)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._tracker: Tracker | None = None
        self._ui_thread = 0

    def start(self) -> None:
        """Call on the UI thread."""
        self._ui_thread = threading.get_ident()
        self._tracker = Tracker(time.monotonic())
        self._stop.clear()
        self._thread = threading.Thread(target=self._watch, name="ui-watchdog", daemon=True)
        self.timer.start()
        self._thread.start()

    def stop(self) -> None:
        self.timer.stop()
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def _beat(self) -> None:
        self._tracker.beat(time.monotonic())
        error = self.error  # written by the watchdog thread
        if error != self._reported:
            self._reported = error
            if error:
                self.failed.emit(error)

    def _watch(self) -> None:
        while not self._stop.wait(INTERVAL):
            for gap, stack in self._tracker.poll(time.monotonic(), self._stack):
                self._write(gap, stack)

    def _stack(self) -> list[str] | None:
        frame = sys._current_frames().get(self._ui_thread)
        if frame is None:
            return None
        summary = traceback.StackSummary.extract(traceback.walk_stack(frame), lookup_lines=False)
        return [f'  File "{f.filename}", line {f.lineno}, in {f.name}' for f in reversed(summary)]

    def _write(self, gap: float, stack: list[str] | None) -> None:
        head = f"{time.strftime('%Y-%m-%d %H:%M:%S')}  UI stalled {gap * 1000:.0f} ms"
        entry = "\n".join([head, *(stack or ["  stack unavailable"])]) + "\n\n"
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            size = self.path.stat().st_size if self.path.is_file() else 0
            if size and size + len(entry.encode("utf-8", "replace")) > MAX_BYTES:
                os.replace(self.path, self.path.with_name(self.path.name + ".1"))
            with self.path.open("a", encoding="utf-8", errors="replace") as file:
                file.write(entry)
        except OSError as error:  # never break the app over its own diagnostics
            self.error = f"{type(error).__name__}: {error.strerror or error}"
        else:
            self.error = ""
