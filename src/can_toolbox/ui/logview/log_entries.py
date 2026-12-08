"""The state of one open log or one log that is not open, without Qt: what the window shows of some frames.

``LogSet`` (``log_set.py``) holds these; they live here so the engine CI job, which runs without PySide6, can test them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar

from can_toolbox.canlog.workspace import SourceEntry


@dataclass(frozen=True)
class MissingSource:
    """A workspace source that is not open: its file was not found, or reading it failed."""

    source: SourceEntry  # as the workspace stored it (path, enabled, offset_ns, mapping)
    reason: str = "not_found"  # "not_found" | "unreadable"
    error: str = ""  # the read error when unreadable

    @property
    def path(self) -> str:
        return self.source.path

    @property
    def name(self) -> str:
        return Path(self.source.path).name


@dataclass(eq=False)
class ViewState:
    """What the window shows of some frames: the view, the signals decoded from it, the graph's zoom."""

    live: ClassVar[bool] = False  # True for the state of a running capture

    view: object  # LogView
    source: object | None = None  # SignalSource, created on first use
    series: dict = field(default_factory=dict)  # SignalRef -> SignalSeries | None
    # What the graph showed when another view became active or this one was rebuilt:
    # x-range and cursors.
    graph_state: tuple | None = None

    @property
    def frames(self) -> int:
        return len(self.view.frames)

    @property
    def duration(self) -> float:
        view = self.view
        if not len(view.order):
            return 0.0
        return (int(view.frames.time_ns[view.order[-1]]) - view.origin_ns) / 1e9

    def channels(self) -> list[int]:
        """Bus channels with frames in memory."""
        import numpy as np

        frames = self.view.frames
        cached = getattr(self, "_channels_cache", None)
        if cached is None or cached[0] is not frames:
            # Read by the DBC Files panel on every refresh: one pass over the frames per table, not per refresh.
            cached = (frames, [int(channel) for channel in np.unique(frames.channel) if channel])
            self._channels_cache = cached
        return list(cached[1])

    def signal_source(self, bitrates: dict | None = None):
        """Decode signals of this view; kept for its lifetime. ``bitrates`` (per channel) serve its bus load."""
        if self.source is None:
            from can_toolbox.canlog.signals import SignalSource

            self.source = SignalSource(self.view, bitrates)
        return self.source

    def set_view(self, view) -> None:
        """Replace the frames, e.g. after a reload or a DBC change."""
        self.view = view
        self.source = None
        self.series.clear()

    def forget_signals(self) -> None:
        self.source = None
        self.series.clear()


@dataclass(eq=False, kw_only=True)
class LogEntry(ViewState):
    """One open log, a source of the measurement: the file as read, whether it is enabled, its offset."""

    log: object  # LogFile: the frames with the channel numbers as logged
    enabled: bool = False
    offset_ns: int = 0
    # (log, first, last) time stamps of ``log.frames`` in ns, cached while the log stays the same.
    _span: tuple | None = field(default=None, init=False, repr=False)

    def time_span(self) -> tuple[int, int]:
        """First and last time stamp of the frames as read, without offset (0, 0 for an empty log)."""
        if self._span is None or self._span[0] is not self.log:
            times = self.log.frames.time_ns
            self._span = (self.log, int(times.min()), int(times.max())) if len(times) else (self.log, 0, 0)
        return self._span[1], self._span[2]

    @property
    def path(self) -> str:
        """The file ``log`` was read from: an entry cannot be named after one file and hold another's frames."""
        return str(Path(self.log.path))

    @property
    def name(self) -> str:
        return Path(self.path).name

    def channel_summary(self) -> str:
        """The channels with frames, e.g. ``1, 3``; ``-`` when there is none."""
        return ", ".join(str(channel) for channel in self.channels()) or "-"
