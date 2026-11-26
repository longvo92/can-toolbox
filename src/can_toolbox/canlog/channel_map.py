"""Channel mapping sets: which logged channel each frame is shown on, as in CANoe Offline Mode (Qt-free).

No NumPy import at module level: workspaces load this module while the window starts.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache

BUS_CAN = "CAN"  # CAN FD frames ride on the same CAN channel numbers


class ChannelMapError(ValueError):
    """A mapping set that cannot be used, such as a source channel mapped twice."""


_CHANNELS = 65536  # the channel column is uint16
MIN_CHANNEL, MAX_CHANNEL = 1, 255  # what a mapping set may use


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


def validate_sets(sets: Iterable[ChannelMapSet]) -> None:
    """Validate every set and require distinct names (ignoring case)."""
    names: set[str] = set()
    for mapping in sets:
        mapping.validate()
        key = mapping.name.strip().casefold()
        if key in names:
            raise ChannelMapError(f"Two channel mappings are named '{mapping.name.strip()}'")
        names.add(key)


def parse_pairs(text: str) -> tuple[ChannelPair, ...]:
    """``"1=2, 2=1"`` or ``"1>2"`` (also ``->`` and ``→``) -> pairs; raises :class:`ChannelMapError`."""
    pairs = []
    for term in text.replace(";", ",").split(","):
        term = term.strip()
        if not term:
            continue
        for separator in ("->", "→", "=", ">"):
            if separator in term:
                old, new = (part.strip() for part in term.split(separator, 1))
                break
        else:
            raise ChannelMapError(f"Channel mapping {term!r} needs the form old=new")
        if (not old.isdigit() or not new.isdigit() or not MIN_CHANNEL <= int(old) <= MAX_CHANNEL
                or not MIN_CHANNEL <= int(new) <= MAX_CHANNEL):
            raise ChannelMapError(f"Channel mapping {term!r} must use channel numbers {MIN_CHANNEL}-{MAX_CHANNEL}")
        pairs.append(ChannelPair(int(old), int(new)))
    if len({pair.source for pair in pairs}) != len(pairs):
        raise ChannelMapError("A channel is mapped twice")
    return tuple(pairs)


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

    def validate(self) -> None:
        """Raise :class:`ChannelMapError` unless the set can be used."""
        if not self.name.strip():
            raise ChannelMapError("A channel mapping needs a name")
        for pair in self.pairs:
            if pair.bus != BUS_CAN:
                raise ChannelMapError(f"Channel mapping '{self.name}': only the {BUS_CAN} bus is supported")
            if not (MIN_CHANNEL <= pair.source <= MAX_CHANNEL and MIN_CHANNEL <= pair.destination <= MAX_CHANNEL):
                raise ChannelMapError(f"Channel mapping '{self.name}': channels are {MIN_CHANNEL}-{MAX_CHANNEL}")
        if len({pair.source for pair in self.pairs}) != len(self.pairs):
            raise ChannelMapError(f"Channel mapping '{self.name}': a source channel is mapped twice")

    def merges(self, present: Iterable[int]) -> dict[int, tuple[int, ...]]:
        """Destination channels that receive frames of two or more of the ``present`` logged channels.

        Channels the set does not list keep their number, so ``1 -> 2`` with logged channels 1 and 2
        both present merges them on CAN 2. Channel 0 (unknown) is not a bus and never merges.
        """
        landed: dict[int, list[int]] = {}
        for channel in sorted({int(number) for number in present if number}):
            landed.setdefault(self.destination(channel), []).append(channel)
        return {destination: tuple(sources) for destination, sources in sorted(landed.items()) if len(sources) > 1}

    def merge_warnings(self, present: Iterable[int]) -> tuple[str, ...]:
        """One sentence per merged destination, e.g. ``CAN 1 and CAN 2 are both shown as CAN 2``."""
        warnings = []
        for destination, sources in self.merges(present).items():
            names = [f"CAN {number}" for number in sources]
            listed = f"{names[0]} and {names[1]} are both" if len(names) == 2 else (
                f"{', '.join(names[:-1])} and {names[-1]} are all")
            warnings.append(f"{listed} shown as CAN {destination}")
        return tuple(warnings)

    def sources_for(self, destinations: frozenset[int]) -> frozenset[int]:
        """Logged channels whose frames land on ``destinations``: what ``open_log(channels=...)`` must read."""
        moved = {pair.source for pair in self.pairs}
        return frozenset(
            {pair.source for pair in self.pairs if pair.destination in destinations}
            | {channel for channel in destinations if channel not in moved}
        )
