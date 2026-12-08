"""Which logs the window has still to read, and what the read in progress is for, without Qt.

A read is fixed when it starts (:class:`SourceRead`: its path, offset and DBCs) and its result is applied only
while it is the running one, so what the window shows meanwhile (``log_path``, the enabled logs) cannot change what
a result lands on. What may be asked while a read runs (add the log beside the others, locate it, change its offset)
is kept per path and consumed when that path's read ends.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from can_toolbox.ui.logview.log_entries import MissingSource


def _key(path) -> str:
    return str(Path(path))


@dataclass(eq=False)
class SourceRead:
    """One read of one log, as it was when it started."""

    path: str  # ``str(Path(...))`` of the file being read
    offset_ns: int  # the offset its view is built with
    dbcs: list  # the DBC assignments it was built with (a copy)
    rebuild: bool  # the frames in memory are shifted again, the file is not read
    locate: bool  # the file is the replacement of a missing log
    withdrawn: bool = False  # the log was closed meanwhile: the result is dropped


@dataclass(frozen=True)
class ReadIntents:
    """What was asked for a path while its read was queued or running."""

    also: bool  # enable it beside the other logs instead of alone
    located: MissingSource | None  # the missing log this file replaces


class LogReads:
    """The queue of paths to read, the intents attached to them and the read in progress."""

    def __init__(self) -> None:
        self.queue: list[str] = []
        # Logs to shift again from memory (an offset change) instead of reading the file.
        self.rebuild_paths: set[str] = set()
        self.requested_offset: dict[str, int] = {}
        # Logs read for Add Logs / Add Folder: enabled beside the others instead of alone.
        self.add_also: set[str] = set()
        # Missing logs being pointed at a file: ``{new path: MissingSource}`` until that file is read.
        self.locating: dict[str, MissingSource] = {}
        self.running: SourceRead | None = None

    def begin(self, path, *, offset_ns: int, dbcs, rebuild: bool) -> SourceRead:
        """Start reading ``path``; any read still marked running is superseded and its result will be dropped."""
        key = _key(path)
        self.rebuild_paths.discard(key)
        self.running = SourceRead(key, offset_ns, list(dbcs), rebuild, key in self.locating)
        return self.running

    def settle(self, read: SourceRead) -> ReadIntents:
        """Take what was asked for ``read.path`` (and nothing asked for another path) now that its read ended."""
        self.requested_offset.pop(read.path, None)
        self.rebuild_paths.discard(read.path)
        also = read.path in self.add_also
        self.add_also.discard(read.path)
        return ReadIntents(also, self.locating.pop(read.path, None))

    def end(self, read: SourceRead | None = None) -> None:
        """The worker of ``read`` (or of whichever read is running) is over."""
        if read is None or read is self.running:
            self.running = None

    def withdraw(self, paths) -> None:
        """Drop everything pending for ``paths``: queued reads and their intents; a read in progress is dropped
        when its result arrives."""
        keys = {_key(path) for path in paths}
        if not keys:
            return
        self.queue = [path for path in self.queue if path not in keys]
        for key in keys:
            self.requested_offset.pop(key, None)
            self.rebuild_paths.discard(key)
            self.add_also.discard(key)
        if self.running is not None and self.running.path in keys:
            self.running.withdrawn = True

    def withdraw_locates(self, missing_paths) -> None:
        """Removing a missing log wins over a Locate of it that has not finished: nothing may bring it back."""
        stored = {_key(path) for path in missing_paths}
        keys = [key for key, item in self.locating.items() if _key(item.path) in stored]
        for key in keys:
            del self.locating[key]
        self.withdraw(keys)

    def clear(self) -> None:
        """Forget everything, the read in progress included: its result is dropped when it arrives."""
        self.queue.clear()
        self.rebuild_paths.clear()
        self.requested_offset.clear()
        self.add_also.clear()
        self.locating.clear()
        self.running = None
