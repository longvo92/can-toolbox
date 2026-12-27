"""The DBC files of the window and the channel each one decodes: one ordered list, one place that holds it.

An assignment is ``(path, channel)``; channel 0 means every channel. The order is the order of the workspace:
a DBC assigned to a channel wins over one assigned to all channels, and among equals the earlier one wins.
"""

from __future__ import annotations

import os
from collections.abc import Iterable
from pathlib import Path

from PySide6.QtCore import QObject, Signal

# The channels the panel offers for a new assignment (0 is "All channels"). A stored channel outside the
# range is shown and kept as it is.
MAX_CHANNEL_CHOICES = 16

Assignment = tuple[str, int]


def same_path(first: str, second: str) -> bool:
    """Paths that name one file: case and slash differences do not matter on Windows."""
    return os.path.normcase(str(Path(first))) == os.path.normcase(str(Path(second)))


class DbcSet(QObject):
    """The ordered ``(path, channel)`` assignments; every change is announced once through ``changed``."""

    changed = Signal()

    def __init__(self, assignments: Iterable[Assignment] = (), parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._items: tuple[Assignment, ...] = tuple((str(path), int(channel)) for path, channel in assignments)

    @property
    def assignments(self) -> tuple[Assignment, ...]:
        return self._items

    def __len__(self) -> int:
        return len(self._items)

    def channels(self) -> set[int]:
        """The channels that have a DBC of their own (0, all channels, excluded)."""
        return {channel for _path, channel in self._items if channel}

    def of_channel(self, channel: int) -> list[Assignment]:
        return [item for item in self._items if item[1] == channel]

    def set(self, assignments: Iterable[Assignment]) -> None:
        """Replace everything exactly as given: a workspace or a setting loads as stored, duplicates included."""
        items = tuple((str(path), int(channel)) for path, channel in assignments)
        if items != self._items:
            self._items = items
            self.changed.emit()

    def split(self, paths: Iterable[str], channel: int) -> tuple[list[str], list[str]]:
        """What :meth:`add` would do with ``paths``: the ones it assigns and the ones it refuses."""
        added: list[str] = []
        refused: list[str] = []
        taken = [path for path, _channel in self.of_channel(channel)]
        for path in map(str, paths):
            if any(same_path(path, other) for other in taken):
                refused.append(path)
            else:
                added.append(path)
                taken.append(path)
        return added, refused

    def add(self, paths: Iterable[str], channel: int) -> list[str]:
        """Assign ``paths`` to ``channel``; the paths already assigned to it are refused and returned."""
        added, refused = self.split(paths, channel)
        if added:
            self._items += tuple((path, int(channel)) for path in added)
            self.changed.emit()
        return refused

    def remove(self, items: Iterable[Assignment]) -> None:
        """Drop each given assignment (its first occurrence)."""
        remaining = list(self._items)
        changed = False
        for item in items:
            key = (str(item[0]), int(item[1]))
            if key in remaining:
                remaining.remove(key)
                changed = True
        if changed:
            self._items = tuple(remaining)
            self.changed.emit()

    def can_assign(self, item: Assignment, channel: int) -> bool:
        """Whether :meth:`assign` would move ``item`` to ``channel``."""
        key = (str(item[0]), int(item[1]))
        if key not in self._items or key[1] == channel:
            return False
        return not any(same_path(key[0], other) for other, _channel in self.of_channel(channel))

    def assign(self, item: Assignment, channel: int) -> bool:
        """Move ``item`` to ``channel`` keeping its place in the list. False when the file is already on it."""
        if not self.can_assign(item, channel):
            return False
        key = (str(item[0]), int(item[1]))
        items = list(self._items)
        items[items.index(key)] = (key[0], int(channel))
        self._items = tuple(items)
        self.changed.emit()
        return True

    def replace(self, item: Assignment, new_path: str) -> bool:
        """Point ``item`` at another file, on the same channel and in the same place (Locate)."""
        key = (str(item[0]), int(item[1]))
        if key not in self._items:
            return False
        if any(same_path(new_path, other) for other, channel in self._items if channel == key[1] and (other, channel) != key):
            return False  # that file is already on this channel
        items = list(self._items)
        items[items.index(key)] = (str(new_path), key[1])
        self._items = tuple(items)
        self.changed.emit()
        return True
