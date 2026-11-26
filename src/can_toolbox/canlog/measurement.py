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

import numpy as np

from can_toolbox.canlog.channel_map import ChannelMapSet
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
        raise NotImplementedError

    def frames(self) -> FrameTable:
        """The frames with destination channels, not shifted in time; ``log.frames`` itself without a mapping."""
        raise NotImplementedError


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

    def source_index(self) -> np.ndarray:
        """``source`` as an array in every case (``members[0]`` repeated when ``source`` is None)."""
        raise NotImplementedError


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
        """
        raise NotImplementedError


def merge_order(times: np.ndarray, bounds: np.ndarray) -> np.ndarray:
    """Permutation that merges sorted runs ``times[bounds[i]:bounds[i + 1]]`` into one ascending order.

    Stable: equal values keep run order, then position. Always equal to
    ``np.argsort(times, kind="stable")`` when every run is sorted; costs O(N log k) for k runs and
    O(N) when the runs already follow each other.
    """
    raise NotImplementedError
