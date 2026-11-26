"""The logs the viewer has open, and which of them the window is showing."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QObject, Signal


@dataclass(eq=False)
class ViewState:
    """What the window shows of some frames: the view, the signals decoded from it, the graph's zoom."""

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

        return [int(channel) for channel in np.unique(self.view.frames.channel) if channel]

    def signal_source(self):
        """Decode signals of this view; kept for its lifetime."""
        if self.source is None:
            from can_toolbox.canlog.signals import SignalSource

            self.source = SignalSource(self.view)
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

    path: str
    log: object  # LogFile: the frames with the channel numbers as logged
    enabled: bool = False
    offset_ns: int = 0
    # Name of the channel mapping set applied to this log; None: channels as logged.
    mapping: str | None = None

    @property
    def name(self) -> str:
        return Path(self.path).name

    def file_channels(self) -> list[int]:
        """Bus channels the file holds, loaded or not."""
        counts = getattr(self.log, "channel_counts", None) or {}
        return sorted(number for number in counts if number) or self.channels()

    def is_channel_subset(self) -> bool:
        return getattr(self.log, "channels", None) is not None and self.channels() != self.file_channels()

    def channel_summary(self) -> str:
        """``1, 3`` when every channel is loaded, ``1, 3 of 6`` when some were left out."""
        loaded = ", ".join(str(channel) for channel in self.channels()) or "-"
        if not self.is_channel_subset():
            return loaded
        return f"{loaded} / {len(self.file_channels())}"


class LogSet(QObject):
    """Every open log, in the order they were opened, and the active one.

    Each log is a source of one measurement. For now one source is enabled at a time: the active
    log, which the trace, the graph and the status bar show. ``changed`` fires when the list
    changes, ``active_changed`` when the window should show a different log.
    """

    changed = Signal()
    # Fires just before another log becomes active, while the old one still is.
    active_changing = Signal()
    active_changed = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.entries: list[LogEntry] = []
        self._active: LogEntry | None = None
        # How enabled sources are merged (a ``MergeMode`` value) and the channel mapping sets
        # (``ChannelMapSet``) the sources refer to by name; both belong to the workspace.
        self.merge_mode = "date_time"
        self.mapping_sets: list = []

    # -- reading -------------------------------------------------------------------

    @property
    def active(self) -> LogEntry | None:
        return self._active

    def paths(self) -> list[str]:
        return [entry.path for entry in self.entries]

    def find(self, path: str) -> LogEntry | None:
        wanted = str(Path(path))
        return next((entry for entry in self.entries if str(Path(entry.path)) == wanted), None)

    def index_of(self, entry: LogEntry) -> int:
        return self.entries.index(entry)

    def __len__(self) -> int:
        return len(self.entries)

    def __iter__(self):
        return iter(self.entries)

    # -- editing -------------------------------------------------------------------

    def add(self, path: str, loaded, *, offset_ns: int = 0, mapping: str | None = None) -> LogEntry:
        """Add a log (a ``LoadedLog``) and make it active, or replace the frames of one already open.

        ``offset_ns`` and ``mapping`` are what the view was built with. A replaced log (a reload)
        keeps whichever log is active, so reloading several logs in a row does not leave the last
        one on screen.
        """
        entry = self.find(path)
        if entry is not None:
            entry.log = loaded.log
            entry.offset_ns, entry.mapping = offset_ns, mapping
            entry.set_view(loaded.view)
            self.changed.emit()
            return entry
        entry = LogEntry(view=loaded.view, path=str(Path(path)), log=loaded.log, offset_ns=offset_ns,
                         mapping=mapping)
        self.entries.append(entry)
        self.changed.emit()
        self.set_active(entry)
        return entry

    def close(self, entries) -> None:
        wanted = set(entries)
        if not wanted:
            return
        remaining = [entry for entry in self.entries if entry not in wanted]
        if len(remaining) == len(self.entries):
            return
        active = self._active
        self.entries = remaining
        self.changed.emit()
        if active in wanted:
            self.set_active(self.entries[-1] if self.entries else None)

    def clear(self) -> None:
        if not self.entries:
            return
        self.entries = []
        self.changed.emit()
        self.set_active(None)

    def set_active(self, entry: LogEntry | None) -> None:
        if entry is not None and entry not in self.entries:
            return
        if entry is self._active:
            return
        self.active_changing.emit()
        self._active = entry
        for candidate in self.entries:
            candidate.enabled = candidate is entry
        self.active_changed.emit()

    def mapping_named(self, name: str | None):
        """The channel mapping set called ``name``, or ``None`` (no name, or no such set)."""
        return next((mapping for mapping in self.mapping_sets if mapping.name == name), None) if name else None

    def measurement(self):
        """The open logs as a :class:`~can_toolbox.canlog.measurement.Measurement`."""
        from can_toolbox.canlog.measurement import Measurement, MergeMode, Source

        return Measurement(tuple(Source(entry.log, entry.enabled, entry.offset_ns, self.mapping_named(entry.mapping))
                                 for entry in self.entries), MergeMode(self.merge_mode))

    def set_database(self, database) -> None:
        """One database for every log; each view decodes its own frames with it."""
        for entry in self.entries:
            entry.view.set_database(database)
            entry.forget_signals()
        self.changed.emit()
