"""Markers on the time axis of a measurement, like CANoe's global markers (Qt-free).

No NumPy at module level: workspaces load this module while the window starts.
"""

from __future__ import annotations

import bisect
import enum
import re
from collections.abc import Iterable
from dataclasses import dataclass, field, replace

MAX_MARKERS = 10_000  # as in CANoe; user and log markers together
DEFAULT_NAME = "Marker"
_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
_KEEP = object()


class MarkerError(ValueError):
    """A marker change that cannot be made: a locked or log marker changed, the limit reached, an unknown id."""


class MarkerOrigin(enum.Enum):
    USER = "user"  # placed in this program; saved in the workspace
    LOG = "log"    # a global marker read from the log; read again from the file, never saved


@dataclass(frozen=True)
class Marker:
    # Unique within a MarkerSet; markers read from a file are numbered in file order until a set takes them.
    id: int
    # On the time base of the view's frame table (FrameTable.time_ns), in nanoseconds.
    time_ns: int
    name: str
    # "#RRGGBB"; None draws the theme's marker colour.
    color: str | None = None
    comment: str = ""
    group: str = ""
    origin: MarkerOrigin = MarkerOrigin.USER
    # A locked marker cannot be moved. Log markers are always locked and cannot be deleted one by one.
    locked: bool = False
    visible: bool = True
    # Log markers: index (into Measurement.sources) of the log it came from; None for user markers.
    source: int | None = None

    def __post_init__(self) -> None:
        if self.color is not None and not _COLOR.match(self.color):
            raise MarkerError(f"Marker colour must be #RRGGBB, not {self.color!r}")
        if self.origin is MarkerOrigin.LOG and not self.locked:
            raise MarkerError("A marker read from a log is always locked")


def _sort_key(marker: Marker) -> tuple[int, int]:
    return marker.time_ns, marker.id


@dataclass(frozen=True)
class MarkerSet:
    """User and log markers sorted by (time_ns, id); every change returns a new set."""

    markers: tuple[Marker, ...] = ()
    # Epoch seconds at time_ns == 0 of the user markers; 0.0 when the time base has no wall clock.
    start_time: float = 0.0
    _times: tuple[int, ...] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        ordered = tuple(sorted(self.markers, key=_sort_key))
        if len({marker.id for marker in ordered}) != len(ordered):
            raise MarkerError("Marker ids must be unique")
        if len(ordered) > MAX_MARKERS:
            raise MarkerError(f"At most {MAX_MARKERS} markers fit in a measurement")
        object.__setattr__(self, "markers", ordered)
        object.__setattr__(self, "_times", tuple(marker.time_ns for marker in ordered))

    def __len__(self) -> int:
        return len(self.markers)

    def user(self) -> tuple[Marker, ...]:
        return tuple(marker for marker in self.markers if marker.origin is MarkerOrigin.USER)

    def log(self) -> tuple[Marker, ...]:
        return tuple(marker for marker in self.markers if marker.origin is MarkerOrigin.LOG)

    def visible(self) -> tuple[Marker, ...]:
        return tuple(marker for marker in self.markers if marker.visible)

    def get(self, marker_id: int) -> Marker:
        """The marker with this id; MarkerError when there is none."""
        for marker in self.markers:
            if marker.id == marker_id:
                return marker
        raise MarkerError(f"No marker with id {marker_id}")

    def next_name(self) -> str:
        """``"Marker <n>"`` with the smallest n >= 1 that no marker of this set is named."""
        taken = {marker.name for marker in self.markers}
        number = 1
        while f"{DEFAULT_NAME} {number}" in taken:
            number += 1
        return f"{DEFAULT_NAME} {number}"

    def _replacing(self, changed: dict[int, Marker]) -> MarkerSet:
        return replace(self, markers=tuple(changed.get(marker.id, marker) for marker in self.markers))

    def _user_marker(self, marker_id: int) -> Marker:
        marker = self.get(marker_id)
        if marker.origin is not MarkerOrigin.USER:
            raise MarkerError(f"Marker {marker.name!r} comes from the log and cannot be changed")
        return marker

    def add(self, time_ns: int, name: str = "", *, color: str | None = None, comment: str = "",
            group: str = "") -> tuple[MarkerSet, Marker]:
        """A user marker at ``time_ns`` (blank name: :meth:`next_name`); id = max id + 1.
        MarkerError when the set holds MAX_MARKERS already."""
        if len(self.markers) >= MAX_MARKERS:
            raise MarkerError(f"At most {MAX_MARKERS} markers fit in a measurement")
        marker = Marker(
            id=max((m.id for m in self.markers), default=0) + 1,
            time_ns=int(time_ns),
            name=name.strip() or self.next_name(),
            color=color,
            comment=comment,
            group=group,
        )
        return replace(self, markers=(*self.markers, marker)), marker

    def edit(self, marker_id: int, *, name: str | None = None, color=_KEEP,
             comment: str | None = None, group: str | None = None, locked: bool | None = None) -> MarkerSet:
        """Change the given fields of a user marker (``color=None`` resets to the theme colour; leaving
        ``color`` out keeps it). MarkerError for a log marker."""
        marker = self._user_marker(marker_id)
        changes: dict[str, object] = {}
        if name is not None:
            changes["name"] = name.strip() or marker.name
        if color is not _KEEP:
            changes["color"] = color
        if comment is not None:
            changes["comment"] = comment
        if group is not None:
            changes["group"] = group
        if locked is not None:
            changes["locked"] = locked
        return self._replacing({marker_id: replace(marker, **changes)})

    def move(self, marker_id: int, time_ns: int) -> MarkerSet:
        """MarkerError when the marker is locked (log markers always are)."""
        marker = self.get(marker_id)
        if marker.locked:
            raise MarkerError(f"Marker {marker.name!r} is locked")
        return self._replacing({marker_id: replace(marker, time_ns=int(time_ns))})

    def remove(self, ids: Iterable[int]) -> MarkerSet:
        """Remove user markers; MarkerError (and nothing removed) when any id is a log marker or unknown."""
        wanted = set(ids)
        for marker_id in wanted:
            self._user_marker(marker_id)
        return replace(self, markers=tuple(m for m in self.markers if m.id not in wanted))

    def remove_log(self) -> MarkerSet:
        """Only the user's markers stay (no log is shown)."""
        return replace(self, markers=self.user())

    def remove_user(self) -> MarkerSet:
        """Delete All: every user marker goes, the log markers stay."""
        return replace(self, markers=self.log())

    def restore(self, removed: MarkerSet) -> MarkerSet:
        """Add removed user markers back with their data, on this set's time base.

        ``removed`` carries the ``start_time`` it was taken from; a marker whose id has been taken since gets a new
        one. MarkerError when they no longer fit.
        """
        markers = list(self.markers)
        taken = {marker.id for marker in markers}
        back = removed.rebased(self.start_time).user()
        next_id = max(taken | {marker.id for marker in back}, default=0) + 1
        for marker in back:
            if marker.id in taken:
                marker = replace(marker, id=next_id)
                next_id += 1
            markers.append(marker)
        return replace(self, markers=tuple(markers))

    def set_visible(self, ids: Iterable[int], visible: bool) -> MarkerSet:
        wanted = set(ids)
        known = {marker.id for marker in self.markers}
        unknown = wanted - known
        if unknown:
            raise MarkerError(f"No marker with id {min(unknown)}")
        return replace(
            self,
            markers=tuple(replace(m, visible=visible) if m.id in wanted else m for m in self.markers),
        )

    def show_all(self) -> MarkerSet:
        return replace(self, markers=tuple(m if m.visible else replace(m, visible=True) for m in self.markers))

    def with_log_markers(self, markers: Iterable[Marker]) -> tuple[MarkerSet, int]:
        """Replace the log markers (user markers stay); returns ``(set, left_out)``.

        The new log markers get fresh ids; a log marker hidden before stays hidden when one with the
        same (source, time_ns, name) comes back. Markers past MAX_MARKERS (counting the user ones)
        are left out and counted in ``left_out`` for the caller to report.
        """
        hidden = {(m.source, m.time_ns, m.name) for m in self.log() if not m.visible}
        user = self.user()
        room = max(MAX_MARKERS - len(user), 0)
        incoming = list(markers)
        kept = incoming[:room]
        next_id = max((m.id for m in user), default=0) + 1
        fresh = tuple(
            replace(m, id=next_id + offset, visible=(m.source, m.time_ns, m.name) not in hidden)
            for offset, m in enumerate(kept)
        )
        return replace(self, markers=(*user, *fresh)), len(incoming) - len(kept)

    def rebased(self, start_time: float) -> MarkerSet:
        """The set on a time base that starts at ``start_time``: when both the old and the new start
        are > 0, user markers move by ``round((old - new) * 1e9)`` ns so they keep their wall-clock
        time; otherwise they keep their time stamps. The set remembers the last start that is > 0: a visit
        to a view without a wall clock moves nothing, so the markers stay anchored to that start."""
        if self.start_time > 0 and start_time > 0:
            delta = round((self.start_time - start_time) * 1e9)
            moved = tuple(
                replace(m, time_ns=m.time_ns + delta) if m.origin is MarkerOrigin.USER else m for m in self.markers
            )
        else:
            moved = self.markers
        return replace(self, markers=moved, start_time=start_time if start_time > 0 else self.start_time)

    def neighbour(self, time_ns: int, *, forward: bool) -> Marker | None:
        """The next visible marker strictly after (``forward``) or before ``time_ns``; None at the end."""
        if forward:
            for index in range(bisect.bisect_right(self._times, time_ns), len(self.markers)):
                if self.markers[index].visible:
                    return self.markers[index]
            return None
        for index in range(bisect.bisect_left(self._times, time_ns) - 1, -1, -1):
            if self.markers[index].visible:
                return self.markers[index]
        return None

    def in_range(self, low_ns: int, high_ns: int) -> tuple[Marker, ...]:
        """Visible markers with low_ns <= time_ns <= high_ns, in order (binary search on ``_times``)."""
        start = bisect.bisect_left(self._times, low_ns)
        stop = bisect.bisect_right(self._times, high_ns)
        return tuple(m for m in self.markers[start:stop] if m.visible)
