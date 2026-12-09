"""Frames named by what they are, not by their row: pinned events and the trace reference (Qt-free).

Only the standard library at module level (workspaces load this module while the window starts); NumPy
and the decode module (Numba) are imported inside the functions.
"""

from __future__ import annotations

from dataclasses import dataclass

from can_toolbox.canlog.paths import same_path

MAX_PINS = 100


@dataclass(frozen=True)
class EventKey:
    """One frame of a measurement, found again after offsets, merge mode or filters change."""

    # Path of the measurement source the frame came from ("" for a log outside a measurement).
    source: str
    # Channel number as logged.
    channel: int
    # Message key: ID | 0x80000000 for an extended ID; -1 for error and remote frames.
    key: int
    # Time stamp on the source's own time base (its log as read, before offset and merge shift).
    time_ns: int


def _source_of(view, row: int) -> tuple[int, str, int]:
    """``(index into the measurement's sources, path, shift in ns)`` of the source behind frame ``row``."""
    log = view.log
    measurement = getattr(log, "measurement", None)
    if measurement is None:
        return 0, "", 0
    index = view.source_of(row)
    return index, str(measurement.sources[index].path), log.shift_of(index)


def event_key(view, row: int) -> EventKey:
    """The key of frame ``row`` of ``view.frames`` (``view.log`` a MeasuredLog or a LogFile)."""
    from can_toolbox.canlog.decode import frame_keys

    row = int(row)
    frames = view.frames
    _, path, shift = _source_of(view, row)
    return EventKey(
        source=path,
        channel=int(frames.channel[row]),
        key=int(frame_keys(frames.take([row]))[0]),
        time_ns=int(frames.time_ns[row]) - shift,
    )


def _resolve_source(view, source: str) -> tuple[int, int] | None:
    """``(source index, shift in ns)`` of the source ``source`` names in this view, or ``None``."""
    log = view.log
    measurement = getattr(log, "measurement", None)
    if measurement is None:
        # A plain log is its own, only source: the empty name and its own path both mean it.
        own = getattr(log, "path", None)
        return (0, 0) if source == "" or (own is not None and same_path(source, own)) else None
    members = log.members
    if source == "":
        return (members[0], log.shift_of(members[0])) if len(members) == 1 else None
    for index in members:
        if same_path(measurement.sources[index].path, source):
            return index, log.shift_of(index)
    return None


def find_event(view, event: EventKey) -> int | None:
    """Frame row of ``view.frames`` that ``event`` names, or ``None`` when this view does not hold it.

    Binary search on ``view.order_times`` for the shifted time, then the first row there with the same
    source, channel and key (stable: two identical frames at one instant resolve to the first).
    """
    import numpy as np

    from can_toolbox.canlog.decode import frame_keys

    found = _resolve_source(view, event.source)
    if found is None:
        return None
    index, shift = found
    stamp = event.time_ns + shift
    low = int(np.searchsorted(view.order_times, stamp, side="left"))
    high = int(np.searchsorted(view.order_times, stamp, side="right"))
    if low == high:
        return None
    candidates = view.order[low:high]
    frames = view.frames
    keep = frames.channel[candidates] == event.channel
    keep &= frame_keys(frames.take(candidates)) == event.key
    if view.sources is not None:
        keep &= view.sources[candidates] == index
    hits = np.flatnonzero(keep)
    return int(candidates[hits[0]]) if len(hits) else None
