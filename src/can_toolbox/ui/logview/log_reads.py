"""Which logs the window has still to read, and what the read in progress is for, without Qt.

A read is fixed when it starts (:class:`SourceRead`: its path, offset and DBCs) and its result is applied only
while it is the running one, so what the window shows meanwhile (``log_path``, the enabled logs) cannot change what
a result lands on. What may be asked while a read runs (add the log beside the others, locate it, change its offset)
is kept per file (``path_key``, so two spellings of a path are one file) and consumed when that file's read ends.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from can_toolbox.canlog.paths import path_key, same_path
from can_toolbox.ui.logview.log_entries import MissingSource


@dataclass(eq=False)
class SourceRead:
    """One read of one log, as it was when it started."""

    path: str  # ``str(Path(...))`` of the file being read, spelled as the open log or the caller spelled it
    offset_ns: int  # the offset its view is built with
    dbcs: list  # the DBC assignments it was built with (a copy)
    rebuild: bool  # the frames in memory are shifted again, the file is not read
    locate: bool  # the file is the replacement of a missing log
    withdrawn: bool = False  # the log was closed meanwhile: the result is dropped


@dataclass(frozen=True)
class ReadIntents:
    """What was asked for a file while its read was queued or running."""

    also: bool  # enable it beside the other logs instead of alone
    located: MissingSource | None  # the missing log this file replaces


class LogReads:
    """The queue of paths to read, the intents attached to them and the read in progress.

    ``queue`` holds paths as spelled. The intent collections (``rebuild_paths``, ``requested_offset``, ``add_also``,
    ``locating``) are keyed by ``path_key``; ask for them through the methods below.
    """

    def __init__(self) -> None:
        self.queue: list[str] = []
        # Logs to shift again from memory (an offset change) instead of reading the file.
        self.rebuild_paths: set[str] = set()
        self.requested_offset: dict[str, int] = {}
        # Logs read for Add Logs / Add Folder: enabled beside the others instead of alone.
        self.add_also: set[str] = set()
        # Missing logs being pointed at a file: ``{path_key of the new file: MissingSource}`` until it is read.
        self.locating: dict[str, MissingSource] = {}
        self.running: SourceRead | None = None
        self.done = 0  # reads of the current queue that are over

    def position(self) -> tuple[int, int]:
        """``(which file is being read, how many the queue holds in all)``, counted from 1."""
        return self.done + 1, self.done + 1 + len(self.queue)

    # -- what is asked for a file ------------------------------------------------------------

    def is_queued(self, path) -> bool:
        return any(same_path(path, queued) for queued in self.queue)

    def ask_offset(self, path, offset_ns: int) -> None:
        """Read ``path`` with this offset: the frames in memory are shifted again, the file is not read."""
        self.requested_offset[path_key(path)] = offset_ns
        self.rebuild_paths.add(path_key(path))

    def offset_for(self, path, default: int) -> int:
        return self.requested_offset.get(path_key(path), default)

    def wants_rebuild(self, path) -> bool:
        return path_key(path) in self.rebuild_paths

    def ask_also(self, paths) -> None:
        """Enable these logs beside the others once they are read."""
        self.add_also.update(path_key(path) for path in paths)

    def ask_locate(self, path, missing: MissingSource) -> None:
        """Read ``path`` in place of the missing log ``missing``."""
        self.locating[path_key(path)] = missing

    def located_by(self, path) -> MissingSource | None:
        return self.locating.get(path_key(path))

    # -- reads ---------------------------------------------------------------------------------

    def begin(self, path, *, offset_ns: int, dbcs, rebuild: bool) -> SourceRead:
        """Start reading ``path``; any read still marked running is superseded and its result will be dropped."""
        key = path_key(path)
        self.rebuild_paths.discard(key)
        self.running = SourceRead(str(Path(path)), offset_ns, list(dbcs), rebuild, key in self.locating)
        return self.running

    def settle(self, read: SourceRead) -> ReadIntents:
        """Take what was asked for ``read.path`` (and nothing asked for another file) now that its read ended."""
        key = path_key(read.path)
        self.requested_offset.pop(key, None)
        self.rebuild_paths.discard(key)
        also = key in self.add_also
        self.add_also.discard(key)
        return ReadIntents(also, self.locating.pop(key, None))

    def end(self, read: SourceRead | None = None) -> None:
        """The worker of ``read`` (or of whichever read is running) is over."""
        if read is None or read is self.running:
            self.done = self.done + (self.running is not None) if self.queue else 0
            self.running = None

    def withdraw(self, paths) -> None:
        """Drop everything pending for ``paths``: queued reads and their intents; a read in progress is dropped
        when its result arrives."""
        self._withdraw({path_key(path) for path in paths})

    def withdraw_locates(self, missing_paths) -> None:
        """Removing a missing log wins over a Locate of it that has not finished: nothing may bring it back."""
        stored = {path_key(path) for path in missing_paths}
        keys = {key for key, item in self.locating.items() if path_key(item.path) in stored}
        for key in keys:
            del self.locating[key]
        self._withdraw(keys)

    def _withdraw(self, keys: set[str]) -> None:
        if not keys:
            return
        self.queue = [path for path in self.queue if path_key(path) not in keys]
        for key in keys:
            self.requested_offset.pop(key, None)
            self.rebuild_paths.discard(key)
            self.add_also.discard(key)
        if self.running is not None and path_key(self.running.path) in keys:
            self.running.withdrawn = True

    def clear(self) -> None:
        """Forget everything, the read in progress included: its result is dropped when it arrives."""
        self.queue.clear()
        self.rebuild_paths.clear()
        self.requested_offset.clear()
        self.add_also.clear()
        self.locating.clear()
        self.running = None
        self.done = 0
