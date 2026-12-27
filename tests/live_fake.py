"""A running online measurement without hardware: a fake capture that hands out longer and longer slices of one
prebuilt frame table, and a window showing the graph, the Trace window and Statistics. Shared by
``scripts/bench_load.py --live`` and ``tests/test_perf.py``; only the ticks are timed."""

from __future__ import annotations

import os
import statistics
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from can_toolbox.canlog.live import Capture, CaptureResult, CaptureStatus, HardwareChannel, HardwareConfig
from can_toolbox.canlog.refs import SignalRef
from can_toolbox.canlog.table import FLAG_RX, FrameTable

MESSAGES = 400
SIGNALS = 20
FRAMES = 1_000_000
STEP = 500  # new frames per tick
FRAME_RATE = 7_500  # frames per second of the synthetic bus
FIRST_ID = 0x100
TICK_S = 0.066  # the clock the pacing sees advances this much per measured tick
WARM_TICKS = 15
KINDS = ("trace", "graph", "statistics")


def live_table(frames: int = FRAMES, messages: int = MESSAGES, rate: int = FRAME_RATE, seed: int = 0) -> FrameTable:
    """``messages`` 8-byte messages sent in turn on CAN 1, ``rate`` frames a second."""
    rng = np.random.default_rng(seed)
    return FrameTable(
        time_ns=(np.arange(frames, dtype=np.int64) * (10**9 // rate)),
        arbitration_id=(FIRST_ID + np.arange(frames) % messages).astype(np.uint32),
        channel=np.ones(frames, np.uint16),
        dlc=np.full(frames, 8, np.uint8),
        flags=np.full(frames, FLAG_RX, np.uint8),
        offsets=np.arange(frames + 1, dtype=np.int64) * 8,
        payload=rng.integers(0, 256, frames * 8, dtype=np.uint8),
    )


def write_live_dbc(path: Path, messages: int = MESSAGES) -> None:
    """One signal per message."""
    lines = ['VERSION ""', "NS_ :", "BS_:", "BU_: ECU"]
    for number in range(messages):
        lines.append(f"BO_ {FIRST_ID + number} Msg{number}: 8 ECU")
        lines.append(f' SG_ Sig{number} : 0|16@1+ (1,0) [0|65535] "" ECU')
    path.write_text("\n".join(lines) + "\n", encoding="ascii")


class FakeCapture:
    """What :class:`OnlineMeasurement` asks of a :class:`Capture`: ``shown`` frames of ``table`` are on the bus."""

    def __init__(self, table: FrameTable, path: Path, shown: int) -> None:
        self.table = table
        self.path = path
        self.start_time = table.start_time
        self.shown = shown

    def advance(self, count: int) -> None:
        self.shown = min(self.shown + count, len(self.table))

    def poll(self) -> CaptureStatus:
        return CaptureStatus("running", self.shown, 0, 0, 0, (), "", "", False, self.shown / FRAME_RATE)

    def snapshot(self) -> FrameTable:
        table, end = self.table, self.shown
        return FrameTable(table.time_ns[:end], table.arbitration_id[:end], table.channel[:end], table.dlc[:end],
                          table.flags[:end], table.offsets[: end + 1], table.payload[: int(table.offsets[end])],
                          table.start_time)

    def stop(self) -> CaptureResult:
        return CaptureResult(self.path, self.shown, 0, 0, ())


@dataclass
class TickSample:
    kind: str  # "trace", "graph" or "statistics" (the heaviest work the tick did)
    call: float  # seconds inside _tick()
    paint: float  # seconds in processEvents() after it


class LiveRun:
    """A window showing a measurement of ``signals`` plotted signals; :meth:`tick` is one timer tick."""

    def __init__(self, window, capture: FakeCapture, messages: int, signals: int) -> None:
        from PySide6.QtWidgets import QApplication

        self.app = QApplication.instance()
        self.window = window
        self.capture = capture
        self.messages, self.signals = messages, signals
        self.online = window._online
        self.now = time.monotonic()  # the measurement started on the real clock
        self._kinds: list[str] = []
        self.online._clock = lambda: self.now  # read by the pacing, if the code has it
        self.online._graphed = self.online._counted = self.now  # every third tick draws the graph, as at 15 Hz
        for name in ("graph", "statistics"):
            self._record(name)

    def _record(self, name: str) -> None:
        original = getattr(self.online, f"_{name}")

        def recorded(*args, **kwargs):
            self._kinds.append(name)
            return original(*args, **kwargs)

        setattr(self.online, f"_{name}", recorded)

    def tick(self, new_frames: int = STEP, paint: bool = True) -> TickSample:
        self.capture.advance(new_frames)
        self.now += TICK_S
        self._kinds.clear()
        start = time.perf_counter()
        self.online._tick()
        middle = time.perf_counter()
        if paint:
            self.app.processEvents()
        end = time.perf_counter()
        kind = "statistics" if "statistics" in self._kinds else "graph" if "graph" in self._kinds else "trace"
        return TickSample(kind, middle - start, end - middle)

    def check_visible(self) -> None:
        """What is timed is really on screen; without this a measurement could silently stop measuring."""
        window = self.window
        assert window.graph.isVisible() and len(window.graph.series) == self.signals, "the graph is not showing its signals"
        assert window.trace.isVisible(), "the trace is not visible"
        assert window.statistics.isVisible() and window.statistics.rowCount() == self.messages, "Statistics is not filled"


@contextmanager
def live_run(*, frames: int = FRAMES, messages: int = MESSAGES, signals: int = SIGNALS,
             warm_ticks: int = WARM_TICKS, ticks_ahead: int = 200) -> Iterator[LiveRun]:
    """Open a window on a fake measurement, plot ``signals`` signals and warm it up. ``ticks_ahead`` ticks of new
    frames are kept in reserve."""
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from can_toolbox.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    # SAVE_PROMPT=0: closing the window must not open the modal "Unsaved Workspace" box, which nobody answers
    saved = {name: os.environ.get(name) for name in ("CAN_TOOLBOX_VIRTUAL_BUS", "CAN_TOOLBOX_SAVE_PROMPT")}
    original_start = Capture.__dict__["start"]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
        folder = Path(temporary)
        table = live_table(frames, messages)
        capture = FakeCapture(table, folder / "capture.blf", frames - ticks_ahead * STEP)
        dbc = folder / "live.dbc"
        write_live_dbc(dbc, messages)
        settings = QSettings(str(folder / "settings.ini"), QSettings.Format.IniFormat)
        legacy = QSettings(str(folder / "legacy.ini"), QSettings.Format.IniFormat)
        window = None
        try:
            os.environ["CAN_TOOLBOX_VIRTUAL_BUS"] = "1"
            os.environ["CAN_TOOLBOX_SAVE_PROMPT"] = "0"
            Capture.start = classmethod(lambda cls, *args, **kwargs: capture)
            window = MainWindow(settings, legacy=legacy)
            window.resize(1600, 900)
            window.set_hardware(HardwareConfig((HardwareChannel(1, "virtual", "bench", bitrate=500_000),)),
                                str(folder))
            window.dbc_assignments = [(str(dbc), 0)]
            window.show()
            window.show_trace()
            window.statistics_dock.show()
            window.statistics_dock.raise_()
            for _ in range(5):
                app.processEvents()  # the docks take their sizes before the measurement starts
            window.filters.mode_input.setCurrentIndex(0)  # chronological
            window.start_measurement()
            assert window.is_online(), "the fake measurement did not start"
            window._online._timer.stop()  # the ticks are driven by hand
            run = LiveRun(window, capture, messages, signals)
            run.tick()
            for number in range(signals):
                window.plot_signal(SignalRef(1, FIRST_ID + number, f"Msg{number}", f"Sig{number}"), quiet=True)
            for _ in range(warm_ticks):
                run.tick()
            run.check_visible()
            yield run
        finally:
            Capture.start = original_start
            if window is not None:
                if window.is_online():
                    window._online.stop(open_log=False)
                window.stop_workers()
                window.close()
                window.deleteLater()
                app.processEvents()
            for name, value in saved.items():  # after the close, which reads them
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value


def measure_round(run: LiveRun, ticks: int = 15, paint: bool = True) -> list[TickSample]:
    return [run.tick(paint=paint) for _ in range(ticks)]


def summarize(samples: list[TickSample]) -> dict[str, tuple[int, float, float]]:
    """Per kind of tick: ``(ticks, median seconds inside the call, median seconds painting)``."""
    result = {}
    for kind in KINDS:
        chosen = [sample for sample in samples if sample.kind == kind]
        if chosen:
            result[kind] = (len(chosen), statistics.median(s.call for s in chosen),
                            statistics.median(s.paint for s in chosen))
    return result


@dataclass
class LiveCost:
    """Time inside ``_tick()`` (painting is not in it), in milliseconds."""

    second_ms: float  # 15 ticks, one second of a measurement; the best round
    ticks_ms: dict[str, float]  # per kind of tick, its median in the best round

    @property
    def worst_kind(self) -> str:
        return max(self.ticks_ms, key=self.ticks_ms.__getitem__)


def measure_cost(run: LiveRun, rounds: int = 3, limit_tick_ms: float | None = None) -> LiveCost:
    """``rounds`` times 15 ticks; a tick over ten times ``limit_tick_ms`` stops at once."""
    taken = []
    for _ in range(rounds):
        samples = []
        for _ in range(15):
            sample = run.tick()
            if limit_tick_ms is not None and sample.call * 1000 > 10 * limit_tick_ms:
                raise AssertionError(f"a {sample.kind} tick took {sample.call * 1000:.0f} ms, over 10x the budget "
                                     f"of {limit_tick_ms:.0f} ms")
            samples.append(sample)
        taken.append(samples)
    return cost_of(taken)


def cost_of(rounds: list[list[TickSample]]) -> LiveCost:
    """The cost of rounds of 15 ticks, each holding every kind of tick."""
    seconds, medians = [], []
    for samples in rounds:
        found = summarize(samples)
        assert set(found) == set(KINDS), f"a round must hold every kind of tick, it held {sorted(found)}"
        seconds.append(sum(sample.call for sample in samples) * 1000)
        medians.append({kind: call * 1000 for kind, (_count, call, _paint) in found.items()})
    return LiveCost(min(seconds), {kind: min(round_[kind] for round_ in medians) for kind in KINDS})
