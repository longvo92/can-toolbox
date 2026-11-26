"""An offline measurement: open logs as sources merged into one time-ordered frame table (Qt-free).

As in CANoe Offline Mode, every source can be enabled, shifted by an offset and given a channel
mapping. The enabled sources are merged by date/time (one wall-clock axis, gaps between files stay
gaps) or by time stamp only (every source on its own time base, laid over each other).

One enabled source without offset or mapping is returned as it is: no copy, no merge, so a single
log behaves exactly as before measurements existed.
"""

from __future__ import annotations

import enum
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from can_toolbox.canlog.blf import ReadCancelled
from can_toolbox.canlog.channel_map import ChannelMapSet
from can_toolbox.canlog.jit import njit
from can_toolbox.canlog.reader import LogFile
from can_toolbox.canlog.table import FrameTable

CancelCallback = Callable[[], bool]


class MergeMode(enum.Enum):
    # One wall-clock axis: each source sits at its absolute start time plus its offset.
    DATE_TIME = "date_time"
    # Every source on its own time base (plus its offset), laid over each other.
    TIMESTAMP_ONLY = "timestamp_only"


class IssueKind(enum.Enum):
    # Merging by date/time needs an absolute start time; this source has none and is left out.
    NO_START_TIME = "no_start_time"


@dataclass(frozen=True)
class SourceIssue:
    source: int  # index into Measurement.sources
    kind: IssueKind


@dataclass(frozen=True)
class Overlap:
    """Two merged sources that both have frames on one channel during the same stretch of time.

    ``first`` < ``second`` are indexes into ``Measurement.sources``; ``start_ns`` and ``end_ns`` are on
    the time base of the merged table. Each source is taken from its first to its last frame on the
    channel, so a log lying in a hole of another one on that channel is still reported.
    """

    channel: int
    first: int
    second: int
    start_ns: int
    end_ns: int


@dataclass(frozen=True)
class Source:
    """One log of a measurement. ``log`` holds the frames as read, with the logged channel numbers."""

    log: LogFile
    enabled: bool = True
    # Added to every time stamp of this source, in nanoseconds; may be negative.
    offset_ns: int = 0
    channel_map: ChannelMapSet | None = None

    @property
    def path(self):
        return self.log.path

    @property
    def start_time(self) -> float:
        """Absolute start in epoch seconds; 0.0 when the log records no wall-clock start."""
        return self.log.frames.start_time

    @property
    def has_start_time(self) -> bool:
        return self.start_time > 0

    @property
    def channel_counts(self) -> dict[int, int]:
        """Frames per destination channel in the whole file (``log.channel_counts`` through the map), sorted."""
        counts: dict[int, int] = {}
        for channel, count in self.log.channel_counts.items():
            target = channel if self.channel_map is None else self.channel_map.destination(channel)
            counts[target] = counts.get(target, 0) + count
        return dict(sorted(counts.items()))

    def channel_merges(self) -> dict[int, tuple[int, ...]]:
        """Destination channels that receive more than one logged channel of this log (see ``ChannelMapSet.merges``)."""
        return {} if self.channel_map is None else self.channel_map.merges(self._present_channels())

    def merge_warnings(self) -> tuple[str, ...]:
        return () if self.channel_map is None else self.channel_map.merge_warnings(self._present_channels())

    def _present_channels(self) -> list[int]:
        loaded = self.log.loaded_channels()
        return loaded or [int(number) for number in np.unique(self.log.frames.channel)]

    def frames(self) -> FrameTable:
        """The frames with destination channels, not shifted in time; ``log.frames`` itself without a mapping."""
        table = self.log.frames
        if self.channel_map is None or self.channel_map.is_identity():
            return table
        return _replace(table, channel=self.channel_map.apply(table.channel))


@dataclass(frozen=True, eq=False)
class MeasuredLog:
    """What ``Measurement.build`` returns; a :class:`~can_toolbox.canlog.view.LogView` takes it like a ``LogFile``."""

    frames: FrameTable
    measurement: Measurement
    # Indexes (into measurement.sources) of the sources merged into ``frames``, in source order.
    members: tuple[int, ...]
    # Per frame of ``frames``: the index into measurement.sources it came from (uint16);
    # None when every frame comes from members[0].
    source: np.ndarray | None = None
    # Reader warnings of the members; prefixed "<file name>: " when there are several members.
    warnings: tuple[str, ...] = ()
    issues: tuple[SourceIssue, ...] = ()
    # Merged sources whose frames overlap in time on the same channel (channel 0 is no bus), sorted.
    overlaps: tuple[Overlap, ...] = ()

    def source_index(self) -> np.ndarray:
        """``source`` as an array in every case (``members[0]`` repeated when ``source`` is None)."""
        if self.source is not None:
            return self.source
        return np.full(len(self.frames), self.members[0] if self.members else 0, np.uint16)


@dataclass(frozen=True)
class Measurement:
    sources: tuple[Source, ...] = ()
    merge_mode: MergeMode = MergeMode.DATE_TIME

    def enabled(self) -> tuple[int, ...]:
        """Indexes of the enabled sources, in order."""
        return tuple(index for index, source in enumerate(self.sources) if source.enabled)

    def build(self, cancel: CancelCallback | None = None) -> MeasuredLog:
        """Merge the enabled sources into one table sorted by time (stable: equal time stamps keep source order).

        - No enabled source: an empty table, no members.
        - One member, no offset, no (or an identity) mapping: ``frames is source.log.frames``, ``source`` None.
        - DATE_TIME: ``start_time`` is the earliest member start; each member is shifted by its start
          difference plus its offset. With two or more enabled sources, one without a start time is
          left out and reported as ``NO_START_TIME``.
        - TIMESTAMP_ONLY: each member is shifted by its offset only; ``start_time`` is 0.0 with two
          or more members.
        ``cancel`` is polled between steps and raises ``ReadCancelled``.

        Date/time shifts come from the difference of two epoch start times (doubles, about 0.25 us
        resolution), rounded to whole nanoseconds.
        """
        enabled = self.enabled()
        placed = enabled
        issues: tuple[SourceIssue, ...] = ()
        if len(enabled) >= 2 and self.merge_mode is MergeMode.DATE_TIME:
            placed = tuple(index for index in enabled if self.sources[index].has_start_time)
            issues = tuple(SourceIssue(index, IssueKind.NO_START_TIME) for index in enabled if index not in placed)
        if not placed:
            return MeasuredLog(FrameTable.empty(), self, (), None, (), issues)
        if len(placed) == 1:
            return self._build_one(placed[0], issues)
        return self._build_merged(placed, issues, cancel)

    def _build_one(self, index: int, issues: tuple[SourceIssue, ...]) -> MeasuredLog:
        source = self.sources[index]
        table = source.frames()
        if source.offset_ns:
            table = _replace(table, time_ns=table.time_ns + np.int64(source.offset_ns))
        return MeasuredLog(table, self, (index,), None, tuple(source.log.warnings) + source.merge_warnings(), issues)

    def _build_merged(self, members: tuple[int, ...], issues: tuple[SourceIssue, ...],
                      cancel: CancelCallback | None) -> MeasuredLog:
        _check_cancel(cancel)
        starts = [self.sources[index].start_time for index in members]
        if self.merge_mode is MergeMode.DATE_TIME:
            base = min(starts)
            shifts = [round((start - base) * 1e9) for start in starts]
        else:
            base = 0.0
            shifts = [0] * len(members)
        runs = []
        spans: list[dict[int, tuple[int, int]]] = []
        for index, shift in zip(members, shifts):
            _check_cancel(cancel)
            source = self.sources[index]
            table = source.frames()
            moved = shift + source.offset_ns
            times = table.time_ns + np.int64(moved) if moved else table.time_ns
            table = _replace(table, time_ns=times, start_time=base)
            if len(times) > 1 and not bool(np.all(times[1:] >= times[:-1])):
                table = table.take(np.argsort(times, kind="stable"))
            runs.append(table)
            spans.append(_channel_spans(table))
        _check_cancel(cancel)
        joined = FrameTable.concat(runs, start_time=base)
        lengths = np.fromiter((len(run) for run in runs), np.int64, len(runs))
        bounds = np.concatenate(([0], np.cumsum(lengths))).astype(np.int64)
        _check_cancel(cancel)
        order = merged_order(joined.time_ns, bounds)
        source_column = np.repeat(np.asarray(members, np.uint16), lengths)
        if order is not None:
            joined = joined.take(order)
            source_column = source_column[order]
        _check_cancel(cancel)
        warnings = tuple(f"{Path(self.sources[index].path).name}: {warning}"
                         for index in members
                         for warning in (*self.sources[index].log.warnings, *self.sources[index].merge_warnings()))
        return MeasuredLog(joined, self, members, source_column, warnings, issues, _overlaps(members, spans))


def _channel_spans(table: FrameTable) -> dict[int, tuple[int, int]]:
    """Per channel (0 left out): the time stamps of its first and last frame, for a table sorted by time."""
    channel = table.channel
    spans: dict[int, tuple[int, int]] = {}
    if not len(channel):
        return spans
    for number in np.flatnonzero(np.bincount(channel)):
        if number == 0:
            continue
        hit = channel == number
        first = int(np.argmax(hit))
        last = len(hit) - 1 - int(np.argmax(hit[::-1]))
        spans[int(number)] = (int(table.time_ns[first]), int(table.time_ns[last]))
    return spans


def _overlaps(members: tuple[int, ...], spans: list[dict[int, tuple[int, int]]]) -> tuple[Overlap, ...]:
    found = []
    for low in range(len(members)):
        for high in range(low + 1, len(members)):
            for channel, (first_a, last_a) in spans[low].items():
                if channel not in spans[high]:
                    continue
                first_b, last_b = spans[high][channel]
                start, end = max(first_a, first_b), min(last_a, last_b)
                if end > start:  # touching at one instant is no overlap
                    found.append(Overlap(channel, members[low], members[high], start, end))
    return tuple(sorted(found, key=lambda item: (item.channel, item.first, item.second)))


def start_order(sources) -> list[int]:
    """Indexes of ``sources`` by start: those with a date first, by the wall-clock time of their
    first frame, then by path (case-insensitive) so equal starts stay in a stable order."""

    def key(index: int):
        source = sources[index]
        times = source.log.frames.time_ns
        started = source.has_start_time and len(times) > 0
        when = source.start_time + int(times.min()) / 1e9 if started else 0.0
        return (not started, when, str(source.path).casefold())

    return sorted(range(len(sources)), key=key)


def _replace(table: FrameTable, **changes) -> FrameTable:
    """``table`` with some columns replaced; the other arrays are shared, not copied."""
    values = {name: getattr(table, name) for name in
              ("time_ns", "arbitration_id", "channel", "dlc", "flags", "offsets", "payload", "start_time")}
    values.update(changes)
    return FrameTable(**values)


def _check_cancel(cancel: CancelCallback | None) -> None:
    if cancel is not None and cancel():
        raise ReadCancelled()


_FEW_RUNS = 8


@njit
def _merge_few(times, bounds):
    """One pass over up to a handful of sorted runs: take the smallest head each time (ties: lower run)."""
    n = len(times)
    runs = len(bounds) - 1
    head = bounds[:-1].copy()
    end = bounds[1:]
    order = np.empty(n, np.int64)
    for out in range(n):
        best = -1
        best_key = 0
        for run in range(runs):
            if head[run] < end[run]:
                key = times[head[run]]
                if best < 0 or key < best_key:
                    best = run
                    best_key = key
        order[out] = head[best]
        head[best] += 1
    return order


@njit
def _merge_runs(times, bounds):
    """Bottom-up stable merge of adjacent sorted runs: ``log2(runs)`` passes, each one O(N).

    The keys travel with the indexes, so every pass reads and writes sequentially.
    """
    n = len(times)
    keys = times.copy()
    other_keys = np.empty(n, np.int64)
    index = np.arange(n)
    other_index = np.empty(n, np.int64)
    current = bounds.copy()
    while len(current) > 2:
        runs = len(current) - 1
        following = np.empty((runs + 1) // 2 + 1, np.int64)
        following[0] = 0
        slot = 1
        for run in range(0, runs, 2):
            low = current[run]
            middle = current[run + 1]
            high = current[run + 2] if run + 1 < runs else middle
            left = low
            right = middle
            out = low
            while left < middle and right < high:
                if keys[right] < keys[left]:
                    other_keys[out] = keys[right]
                    other_index[out] = index[right]
                    right += 1
                else:
                    other_keys[out] = keys[left]
                    other_index[out] = index[left]
                    left += 1
                out += 1
            while left < middle:
                other_keys[out] = keys[left]
                other_index[out] = index[left]
                left += 1
                out += 1
            while right < high:
                other_keys[out] = keys[right]
                other_index[out] = index[right]
                right += 1
                out += 1
            following[slot] = high
            slot += 1
        keys, other_keys = other_keys, keys
        index, other_index = other_index, index
        current = following[:slot]
    return index


def merged_order(times: np.ndarray, bounds: np.ndarray) -> np.ndarray | None:
    """:func:`merge_order`, or ``None`` when the runs already follow each other (no reordering needed)."""
    times = np.ascontiguousarray(times, dtype=np.int64)
    bounds = np.ascontiguousarray(bounds, dtype=np.int64)
    if (bounds.ndim != 1 or len(bounds) < 1 or int(bounds[0]) != 0 or int(bounds[-1]) != len(times)
            or bool(np.any(np.diff(bounds) < 0))):
        raise ValueError("bounds must be non-decreasing, start at 0 and end at len(times)")
    if len(times) < 2 or bool(np.all(times[1:] >= times[:-1])):
        return None
    if len(bounds) - 1 <= _FEW_RUNS:
        return _merge_few(times, bounds)
    return _merge_runs(times, bounds)


def merge_order(times: np.ndarray, bounds: np.ndarray) -> np.ndarray:
    """Permutation that merges sorted runs ``times[bounds[i]:bounds[i + 1]]`` into one ascending order.

    Stable: equal values keep run order, then position. Always equal to
    ``np.argsort(times, kind="stable")`` when every run is sorted; costs O(N log k) for k runs and
    O(N) when the runs already follow each other.
    """
    order = merged_order(times, bounds)
    return np.arange(len(times), dtype=np.int64) if order is None else order
