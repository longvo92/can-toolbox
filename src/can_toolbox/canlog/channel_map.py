"""Channel mapping sets: which logged channel each frame is shown on, as in CANoe Offline Mode (Qt-free).

No NumPy import at module level: workspaces load this module while the window starts.
"""

from __future__ import annotations

from dataclasses import dataclass

BUS_CAN = "CAN"  # CAN FD frames ride on the same CAN channel numbers


class ChannelMapError(ValueError):
    """A mapping set that cannot be used, such as a source channel mapped twice."""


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
        raise NotImplementedError

    def is_identity(self) -> bool:
        """True when no pair moves a channel (no pairs, or only ``n -> n``)."""
        raise NotImplementedError

    def lut(self):
        """``uint16[65536]`` lookup table: ``lut[channel]`` is the destination. Cached per set."""
        raise NotImplementedError

    def apply(self, channel):
        """Destination channel per frame for a ``channel`` column (a new array; the input is not changed)."""
        raise NotImplementedError

    def sources_for(self, destinations: frozenset[int]) -> frozenset[int]:
        """Logged channels whose frames land on ``destinations``: what ``open_log(channels=...)`` must read."""
        raise NotImplementedError
