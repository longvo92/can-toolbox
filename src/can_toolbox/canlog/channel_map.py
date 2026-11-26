"""Channel mapping sets: which logged channel each frame is shown on, as in CANoe Offline Mode (Qt-free).

No NumPy import at module level: workspaces load this module while the window starts.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

BUS_CAN = "CAN"  # CAN FD frames ride on the same CAN channel numbers


class ChannelMapError(ValueError):
    """A mapping set that cannot be used, such as a source channel mapped twice."""


_CHANNELS = 65536  # the channel column is uint16


@lru_cache(maxsize=32)
def _build_lut(pairs: tuple[tuple[int, int], ...]):
    import numpy as np

    table = np.arange(_CHANNELS, dtype=np.uint16)
    for source, destination in pairs:
        if not (0 <= source < _CHANNELS and 0 <= destination < _CHANNELS):
            raise ChannelMapError(f"Channel {source} -> {destination} is outside 0-{_CHANNELS - 1}")
        table[source] = destination
    table.setflags(write=False)
    return table


@dataclass(frozen=True)
class ChannelPair:
    source: int        # channel number as logged, 1-255
    destination: int   # channel number the frame is shown and decoded on, 1-255
    bus: str = BUS_CAN


@dataclass(frozen=True)
class ChannelMapSet:
    """A named channel mapping set; channels it does not list keep their number."""

    name: str
    pairs: tuple[ChannelPair, ...] = ()

    def destination(self, channel: int) -> int:
        """Where frames logged on ``channel`` appear; unlisted channels (and 0, unknown) keep their number."""
        for pair in self.pairs:
            if pair.source == channel:
                return pair.destination
        return channel

    def is_identity(self) -> bool:
        """True when no pair moves a channel (no pairs, or only ``n -> n``)."""
        return all(pair.source == pair.destination for pair in self.pairs)

    def lut(self):
        """``uint16[65536]`` lookup table: ``lut[channel]`` is the destination. Cached per set (read-only)."""
        return _build_lut(tuple((pair.source, pair.destination) for pair in self.pairs))

    def apply(self, channel):
        """Destination channel per frame for a ``channel`` column (a new array; the input is not changed)."""
        return self.lut()[channel].astype(channel.dtype, copy=False)

    def sources_for(self, destinations: frozenset[int]) -> frozenset[int]:
        """Logged channels whose frames land on ``destinations``: what ``open_log(channels=...)`` must read."""
        moved = {pair.source for pair in self.pairs}
        return frozenset(
            {pair.source for pair in self.pairs if pair.destination in destinations}
            | {channel for channel in destinations if channel not in moved}
        )
