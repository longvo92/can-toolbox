"""Measurement → Start / Stop: an online measurement of CAN interfaces shown in the log viewer window.

While it runs the window shows the capture's :class:`LiveView` instead of the open logs, which stay listed and
untouched. A timer takes the capture's newest snapshot (about 15 Hz), grows the view by the new frames and appends
them to the trace; the status line follows with it, the graph about 5 times and the statistics about once a second.
The next tick is planned only after the last one and its paint have finished, at least as long after as they took, so
a screen that is slow to draw leaves half of the time to the user: it shows fewer steps and loses no frame. Stop
finalizes the capture's BLF and opens it like any log, so everything afterwards is the offline behaviour.
"""

from __future__ import annotations

import math
import time
from pathlib import Path

import numpy as np
from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QMessageBox

from can_toolbox.ui.logview.log_entries import ViewState

TRACE_INTERVAL_MS = 66  # about 15 Hz
GRAPH_INTERVAL_S = 0.19  # about 5 Hz: every third tick while ticks are quick
STATISTICS_INTERVAL_S = 0.95  # about 1 Hz
MAX_REFRESH_ERRORS = 5  # failed refreshes in a row before the measurement is stopped


class _Painted(QEvent):
    """Queued behind the repaints a tick asked for: once it arrives, the tick is on screen."""

    TYPE = QEvent.Type(QEvent.registerEventType())

    def __init__(self, capture, started: float) -> None:
        super().__init__(self.TYPE)
        self.capture = capture
        self.started = started


class LiveState(ViewState):
    """The state of the capture on screen: a view that grows, and signals decoded over its newest window."""

    live = True

    def signal_source(self, bitrates: dict | None = None):
        if self.source is None:
            from can_toolbox.canlog.live_signals import LiveSignalSource

            self.source = LiveSignalSource(self.view, bitrates)
        return self.source


def hardware_bitrates(config) -> dict:
    """The bitrate of each application channel as the hardware configuration sets it (a value outside the
    ranges a bus runs at is left out: its load is not shown)."""
    from can_toolbox.canlog.bitrate import Bitrate, BitrateError

    result = {}
    for channel in config.channels:
        try:
            result[channel.app_channel] = Bitrate(channel.bitrate, channel.data_bitrate if channel.fd else None,
                                                  origin="hardware")
        except BitrateError:
            continue
    return result


class OnlineMeasurement(QObject):
    """Owns the capture, the live view and the timers of one online measurement at a time."""

    running_changed = Signal(bool)

    def __init__(self, window) -> None:
        super().__init__(window)
        self.window = window
        self.capture = None
        self.state: LiveState | None = None
        self.config = None
        self.bitrates: dict = {}
        self.follow = True
        self._clock = time.monotonic
        self._graphed = self._counted = 0.0  # when the graph and the statistics were last brought up to date
        self._loads: dict[int, float] = {}
        self._peaks: dict[int, float] = {}
        self._channels: tuple[int, ...] = ()
        self._noted: set[str] = set()
        self._errors = 0  # consecutive ticks whose screen refresh failed
        self._messages = 0
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)  # the next tick is planned once this one is on screen
        self._timer.timeout.connect(self._run)
        self._finishing = False

    @property
    def running(self) -> bool:
        return self.capture is not None

    @property
    def view(self):
        return self.state.view if self.state is not None else None

    # -- start and stop --------------------------------------------------------------

    def start(self) -> bool:
        """Open the configured interfaces and show the capture. ``False`` (with the reason on screen) when it
        cannot start; nothing is left half open."""
        window = self.window
        tr = window._tr
        if self.running or window.is_busy():
            return False
        config = window.hardware_config()
        if not config.channels:
            window._set_status("Set up the hardware first: Measurement → Hardware Configuration…")
            window.edit_hardware()
            return False
        problems = config.problems()
        if problems:
            QMessageBox.warning(window, tr("Start Measurement"), "\n".join(problems))
            return False
        if window.sample_control.active() and not window.sample_control.leave():
            return False  # the sample DBC must not decode a live bus
        from can_toolbox.canlog.database import LogDatabase
        from can_toolbox.canlog.live import Capture, CaptureError
        from can_toolbox.canlog.live_view import LiveView

        window.setCursor(Qt.CursorShape.WaitCursor)
        try:
            capture = Capture.start(config, Path(window.capture_folder()))
        except CaptureError as error:
            self._start_failed(str(error))
            return False
        except Exception as error:  # a driver can fail in any way
            self._start_failed(f"{type(error).__name__}: {error}")
            return False
        finally:
            window.unsetCursor()
        self.capture, self.config = capture, config
        self.bitrates = hardware_bitrates(config)
        view = LiveView(LogDatabase.load(window._assignments()), capture.start_time)
        self.state = LiveState(view=view)
        self.follow = True
        self._graphed = self._counted = self._clock()
        self._loads, self._peaks = {}, {}
        self._messages = self._errors = 0
        self._finishing = False
        self._noted = set()
        try:
            window._online_started(self.state)
        except Exception as error:  # nothing may be left running without a screen for it
            self.capture = self.state = None
            capture.stop()
            window._online_stopped()
            self._start_failed(f"{type(error).__name__}: {error}")
            return False
        self._timer.start(TRACE_INTERVAL_MS)
        self.running_changed.emit(True)
        self._note(capture.poll().warnings)
        return True

    def _note(self, notes) -> None:
        """Add each warning of the capture to the session notes once (the capture repeats them)."""
        for note in notes:
            if note not in self._noted:
                self._noted.add(note)
                self.window._add_session_note("[!] " + note)

    def _start_failed(self, message: str) -> None:
        window = self.window
        QMessageBox.warning(window, window._tr("Start Measurement"), message)
        window._set_status("The measurement did not start: {error}", error=message.splitlines()[0])

    def stop(self, open_log: bool = True) -> None:
        """Stop reading, finalize the BLF and open it as a log (not when the window is closing). Safe to call twice."""
        if self.capture is None or self._finishing:
            return
        self._finishing = True
        self._timer.stop()
        window = self.window
        capture = self.capture
        window.setCursor(Qt.CursorShape.WaitCursor)
        failure = None
        result = None
        try:
            result = capture.stop()
        except Exception as error:  # the file may be incomplete, but the measurement is over either way
            failure = f"{type(error).__name__}: {error}"
        finally:
            window.unsetCursor()
            self.capture = self.state = None
            self._finishing = False
            window._online_stopped()
            self.running_changed.emit(False)
        if result is None:
            QMessageBox.warning(window, window._tr("Measurement"),
                                window._tr("The measurement stopped: {error}", error=failure))
            return
        self._note(result.warnings)
        if result.error:
            QMessageBox.warning(window, window._tr("Measurement"),
                                window._tr("The measurement stopped: {error}", error=result.error))
        if not open_log:
            return
        if result.error or not Path(result.path).is_file():
            window._set_status("The measurement ended without a file: {path}", path=str(result.path))
        elif result.frames:
            window.open_logs([str(result.path)])
        else:
            window._set_status("The measurement ended without a frame: {path}", path=str(result.path))

    # -- ticks ---------------------------------------------------------------------

    def _run(self) -> None:
        """A timer tick. What it changed is painted before :meth:`customEvent` measures what the tick cost."""
        capture, started = self.capture, self._clock()
        if capture is None:
            return
        try:
            self._tick()
        finally:  # even a tick that raised: the timer fires once, so nothing else would plan the next one
            # Two hops: the plots ask for their repaint from an event of their own, and a repaint is a low priority
            # event.
            QTimer.singleShot(0, self, lambda: QCoreApplication.postEvent(
                self, _Painted(capture, started), Qt.EventPriority.LowEventPriority.value))

    def customEvent(self, event) -> None:
        if event.type() == _Painted.TYPE:
            self._plan(event.capture, event.started)

    def _plan(self, capture, started: float) -> None:
        if self.capture is not capture or self._finishing:
            return  # stopped meanwhile (and maybe started again: that run plans its own ticks)
        cost_ms = math.ceil((self._clock() - started) * 1000 - 1e-6)
        self._timer.start(max(TRACE_INTERVAL_MS, cost_ms))

    def _tick(self) -> None:
        capture, state = self.capture, self.state
        if capture is None or self._finishing:
            return
        status = capture.poll()
        window = self.window
        try:
            added = state.view.extend(capture.snapshot())
            if len(added):
                self._append(added)
            now = self._clock()
            if now - self._graphed >= GRAPH_INTERVAL_S:
                self._graphed = now
                self._graph()
            if now - self._counted >= STATISTICS_INTERVAL_S:
                self._counted = now
                self._statistics()
            self._errors = 0
        except Exception as error:  # a failing refresh must neither freeze the screen unseen nor stop the file
            self._errors += 1
            self._note([f"The live display failed: {type(error).__name__}: {error}"])
            if self._errors >= MAX_REFRESH_ERRORS:
                window._set_status("The measurement stopped by itself: {error}", error=str(error))
                self.stop()
                return
        self._status(status)
        if status.state != "running":
            window._set_status("The measurement stopped by itself: {error}", error=status.error or "")
            self.stop()

    def _append(self, added) -> None:
        window = self.window
        view = self.view
        if window.filters.mode() == "fixed":
            _pairs, rows = view.latest_rows()
            window.model.update_rows(rows, None)
        else:
            window.model.append_rows(view.rows)
            if self.follow:
                window.scroll_trace_to_end()

    def _graph(self) -> None:
        window = self.window
        state = self.state
        from can_toolbox.ui.settings_dialog import fit_limit_s

        duration = state.duration
        graph = window.graph
        with graph.deferred_refresh():  # the new range and the new samples are drawn once
            graph.set_time_bounds(duration, fit_limit_s(window._settings))
            if self.follow:
                low, high = graph.x_range()
                width = max(high - low, 1.0)
                graph.set_x_range(max(duration - width, 0.0), max(duration, width))
            refs = window.signals.live_refs_to_decode()
            if refs:
                state.series.update(state.signal_source(self.bitrates).series_for(refs))
            window._refresh_graph()

    def decode_missing(self) -> bool:
        """Signals just added to the list get their curve now (the window asks); True when there were any."""
        state = self.state
        refs = [ref for ref in self.window.signals.live_refs_to_decode() if ref not in state.series]
        if refs:
            state.series.update(state.signal_source(self.bitrates).series_for(refs))
        return bool(refs)

    def _statistics(self) -> None:
        window = self.window
        self._loads = self._measure_loads()
        for channel, load in self._loads.items():
            self._peaks[channel] = max(self._peaks.get(channel, 0.0), load)
        if self.view.message_count != self._messages:  # a message was seen for the first time
            self._messages = self.view.message_count
            window._reset_signals()
        channels = tuple(window.bus_channels())
        if channels != self._channels:
            self._channels = channels
            window._populate_channels()
        window._stats_dirty = True
        window._channels_dirty = True
        window._refresh_statistics()

    def _measure_loads(self) -> dict[int, float]:
        """Percent of each channel's bandwidth used by the frames of the last second."""
        from can_toolbox.canlog.busstats import slice_bits

        frames = self.view.frames
        count = len(frames)
        if not count:
            return {}
        times = frames.time_ns
        start = int(np.searchsorted(times, int(times[-1]) - 10**9, side="left"))
        nominal, fast = slice_bits(frames, start, count)
        channels = frames.channel[start:count]
        loads = {}
        for channel in np.unique(channels).tolist():
            bitrate = self.bitrates.get(channel)
            if bitrate is None:
                continue
            here = channels == channel
            seconds = float(nominal[here].sum(dtype=np.int64)) / bitrate.nominal
            fast_bits = float(fast[here].sum(dtype=np.int64))
            if fast_bits:
                if not bitrate.data:
                    continue
                seconds += fast_bits / bitrate.data
            loads[channel] = seconds * 100.0
        return loads

    @property
    def peaks(self) -> dict[int, float]:
        return dict(self._peaks)

    def _status(self, status) -> None:
        window = self.window
        tr = window._tr
        elapsed = int(status.elapsed_s)
        clock = f"{elapsed // 3600:02d}:{elapsed // 60 % 60:02d}:{elapsed % 60:02d}"
        extra = "".join(f"  ·  CAN {channel} {load:.0f} %" for channel, load in sorted(self._loads.items()))
        if status.late:
            extra += "  ·  " + tr("late {count}", count=status.late)
        if status.dropped or status.buffer_full:
            extra += "  ·  " + tr("buffer full")
        window._set_status("Online  ·  {time}  ·  {frames} frames{extra}", time=clock, frames=f"{status.frames:,}",
                           extra=extra)
