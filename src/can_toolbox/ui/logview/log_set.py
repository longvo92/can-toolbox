"""The logs the viewer has open, and which of them the window is showing."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, Signal

from can_toolbox.canlog.paths import path_key
from can_toolbox.ui.logview.log_entries import LogEntry, MissingSource, ViewState


class LogSet(QObject):
    """Every open log, in the order they were opened: the sources of one measurement.

    Each source can be enabled. One enabled source is shown through its own view, so switching to it
    is instant (``active`` is that source). Two or more are shown through ``merged``, a view the
    window builds in the background; ``current`` is whichever state the window should show.
    ``changed`` fires when the list or a source's settings change, ``view_changing`` just before
    another state becomes current (while the old one still is) and ``view_changed`` after.
    """

    changed = Signal()
    view_changing = Signal()
    view_changed = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.entries: list[LogEntry] = []
        # Workspace sources that are not open (not found, or unreadable). They are not sources of the
        # measurement; the Logs panel lists them and a save keeps them.
        self.missing: list[MissingSource] = []
        # The order the workspace listed its sources in (paths); a save and a Locate keep it, so equal time
        # stamps keep breaking ties the same way around a missing log.
        self.source_order: list[str] = []
        self._current: ViewState | None = None
        # While an online measurement runs, the state of its capture: shown instead of the sources, which stay
        # listed and untouched.
        self._live: ViewState | None = None
        # The view of the enabled sources merged together; rebuilt by the window when they change.
        self.merged: ViewState | None = None
        # How enabled sources are merged (a ``MergeMode`` value); it belongs to the workspace.
        self.merge_mode = "date_time"

    # -- reading -------------------------------------------------------------------

    @property
    def active(self) -> LogEntry | None:
        """The source shown on its own: the only enabled one, else ``None``."""
        enabled = self.enabled_entries()
        return enabled[0] if len(enabled) == 1 else None

    @property
    def current(self) -> ViewState | None:
        """What the window shows: a running capture, else the active source's view, the merged view, or nothing."""
        return self._live if self._live is not None else self._current

    @property
    def live(self) -> ViewState | None:
        """The state of the capture on screen, ``None`` when no measurement runs."""
        return self._live

    def set_live(self, state: ViewState | None) -> None:
        """Show ``state`` (a capture) instead of the sources, or the sources again with ``None``."""
        if state is self._live:
            return
        self.view_changing.emit()
        self._live = state
        self.view_changed.emit()

    def enabled_entries(self) -> list[LogEntry]:
        return [entry for entry in self.entries if entry.enabled]

    @property
    def merging(self) -> bool:
        """True when two or more sources are enabled, so the merged view is the one to show."""
        return len(self.enabled_entries()) >= 2

    def paths(self) -> list[str]:
        return [entry.path for entry in self.entries]

    def find(self, path: str) -> LogEntry | None:
        """The open log of this file, however its path is spelled (``path_key``)."""
        wanted = path_key(path)
        return next((entry for entry in self.entries if path_key(entry.path) == wanted), None)

    def rank(self, path: str) -> int:
        """Place of ``path`` in the workspace's source order; sources it does not know come last."""
        wanted = path_key(path)
        for number, stored in enumerate(self.source_order):
            if path_key(stored) == wanted:
                return number
        return len(self.source_order)

    def replace_in_order(self, old: str, new: str) -> None:
        """A missing source was read from another file: it keeps its place."""
        wanted = path_key(old)
        self.source_order = [new if path_key(stored) == wanted else stored for stored in self.source_order]
        self.reorder(sorted(self.entries, key=lambda entry: self.rank(entry.path)))

    def find_missing(self, path: str) -> MissingSource | None:
        wanted = path_key(path)
        return next((item for item in self.missing if path_key(item.path) == wanted), None)

    def index_of(self, entry: LogEntry) -> int:
        return self.entries.index(entry)

    def __len__(self) -> int:
        return len(self.entries)

    def __iter__(self):
        return iter(self.entries)

    def states(self) -> list[ViewState]:
        """Every state that can be shown or decoded into: each source's own and the merged one."""
        return [*self.entries, *([self.merged] if self.merged is not None else [])]

    # -- editing -------------------------------------------------------------------

    def set_missing(self, items) -> None:
        """Replace the sources that are not open."""
        self.missing = list(items)
        self.changed.emit()

    def add_missing(self, item: MissingSource) -> None:
        """Add a source that is not open, replacing one with the same path."""
        wanted = path_key(item.path)
        self.missing = [other for other in self.missing if path_key(other.path) != wanted] + [item]
        self.changed.emit()

    def forget_missing(self, paths) -> None:
        """Drop the missing sources at ``paths``."""
        gone = {path_key(path) for path in paths}
        remaining = [item for item in self.missing if path_key(item.path) not in gone]
        if len(remaining) != len(self.missing):
            self.missing = remaining
            self.changed.emit()

    def add(self, loaded, *, offset_ns: int = 0, exclusive: bool = True, enabled: bool | None = None) -> LogEntry:
        """Add a log (a ``LoadedLog``) or replace the frames of the open log it was read from (same path).

        The entry is named after ``loaded.log.path``; there is no other name to pass.
        ``offset_ns`` is what the view was built with. A new log becomes the only
        enabled source, or is enabled beside the others when ``exclusive`` is false. A replaced log
        (a reload) keeps its place and whatever is enabled, so reloading several logs in a row does
        not leave the last one on screen. ``enabled`` overrides ``exclusive`` for a new log: true enables it
        beside the others, false adds it switched off and leaves what is shown alone.
        """
        entry = self.find(str(Path(loaded.log.path)))
        if entry is not None:
            entry.log = loaded.log
            entry.offset_ns = offset_ns
            entry.set_view(loaded.view)
            self.changed.emit()
            return entry
        entry = LogEntry(view=loaded.view, log=loaded.log, offset_ns=offset_ns)
        self.entries.append(entry)
        self.changed.emit()
        if enabled is False:
            return entry
        if enabled is None and exclusive:
            self.set_active(entry)
        else:
            self.set_enabled(entry, True)
        return entry

    def close(self, entries) -> None:
        wanted = set(entries)
        if not wanted:
            return
        remaining = [entry for entry in self.entries if entry not in wanted]
        if len(remaining) == len(self.entries):
            return
        had_enabled = bool(self.enabled_entries())
        self.entries = remaining
        self.changed.emit()
        if had_enabled and not self.enabled_entries():
            # Everything that was shown is gone: the newest of the rest takes over.
            self.set_active(self.entries[-1] if self.entries else None)
        else:
            self._settle()

    def reorder(self, ordered) -> None:
        """Put the sources in ``ordered`` (the same sources, another order); what is enabled stays."""
        ordered = list(ordered)
        if len(ordered) != len(self.entries) or set(ordered) != set(self.entries) or ordered == self.entries:
            return
        self.entries = ordered
        self.changed.emit()

    def clear(self) -> None:
        had_missing, self.missing = bool(self.missing), []
        self.source_order = []
        if not self.entries:
            if had_missing:
                self.changed.emit()
            return
        self.entries = []
        self.merged = None
        self.changed.emit()
        self._settle()

    def set_active(self, entry: LogEntry | None) -> None:
        """Enable only ``entry`` (``None``: none) and show it."""
        if entry is not None and entry not in self.entries:
            return
        self.set_enabled_only([] if entry is None else [entry])

    def set_enabled_only(self, entries) -> None:
        """Enable exactly ``entries``."""
        wanted = [entry for entry in entries if entry in self.entries]
        for candidate in self.entries:
            candidate.enabled = candidate in wanted
        self.changed.emit()
        self._settle()

    def set_enabled(self, entry: LogEntry, enabled: bool) -> None:
        if entry not in self.entries or entry.enabled == enabled:
            return
        entry.enabled = enabled
        self.changed.emit()
        self._settle()

    def enable_all(self) -> None:
        self.set_enabled_only(self.entries)

    def set_merged_view(self, view) -> ViewState:
        """The merged view the window built: it becomes current when two or more sources are enabled."""
        if self.merged is None:
            self.merged = ViewState(view=view)
        else:
            self.merged.set_view(view)
        self._settle(merged_ready=True)
        return self.merged

    def _settle(self, merged_ready: bool = False) -> None:
        """Make ``current`` what the enabled sources call for, announcing a change.

        One source shows its own view and none shows nothing. Two or more keep showing what was
        there until the window has built the merged view (``merged_ready``), then show it; the
        merged state is announced again whenever it holds a new view.
        """
        enabled = self.enabled_entries()
        if self._live is not None:
            # A measurement is running: the sources' own state is settled when it stops.
            return
        if len(enabled) == 1:
            wanted: ViewState | None = enabled[0]
        elif not enabled:
            wanted = None
        else:
            wanted = self.merged if merged_ready else self._current
        if wanted is self._current and not (merged_ready and wanted is self.merged):
            self._drop_merged(len(enabled))
            return
        self.view_changing.emit()
        self._current = wanted
        self.view_changed.emit()
        self._drop_merged(len(enabled))

    def _drop_merged(self, enabled: int) -> None:
        """Free the merged table once fewer than two sources are enabled: it would be built again anyway."""
        if enabled < 2 and self.merged is not self._current:
            self.merged = None

    def measurement(self):
        """The open logs as a :class:`~can_toolbox.canlog.measurement.Measurement`."""
        from can_toolbox.canlog.measurement import Measurement, MergeMode, Source

        return Measurement(tuple(Source(entry.log, entry.enabled, entry.offset_ns)
                                 for entry in self.entries), MergeMode(self.merge_mode))

    def set_database(self, database) -> None:
        """One database for every log; each view decodes its own frames with it."""
        for state in (*self.states(), *([self._live] if self._live is not None else [])):
            state.view.set_database(database)
            state.forget_signals()
        self.changed.emit()
