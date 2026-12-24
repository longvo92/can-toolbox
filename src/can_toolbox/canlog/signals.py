"""Signal time series and the catalog of decodable signals in a log (Qt-free)."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from can_toolbox.canlog.decode import MessageCodec, keys_of
from can_toolbox.canlog.refs import BUS_KEY, BUS_LOAD_SIGNAL, BUS_MESSAGE, SignalRef
from can_toolbox.canlog.text import clean_comment
from can_toolbox.canlog.view import LogView

__all__ = ["GAP_FACTOR", "CatalogEntry", "SignalRef", "SignalSeries", "SignalSource", "decode_window",
           "estimate_period", "matching_channels"]

# Half a microsecond: closer than any CAN timestamp, so a cursor sitting exactly
# on a change still steps to the next one.
_CHANGE_EPSILON = 5e-7
# A hold longer than this many periods means samples went missing on the bus.
GAP_FACTOR = 1.5
# Measured intervals count as periodic when this share of them sits within
# half a period of the median; event-driven messages fall well short of it.
_REGULAR_SHARE = 0.8
_MIN_INTERVALS = 3


def estimate_period(times: np.ndarray) -> float | None:
    """The send period of a sorted time column, or ``None`` when it is not periodic.

    The median interval is the period when most intervals sit close to it; a few
    long ones (the missed samples this is used to find) do not move it.
    """
    if len(times) < _MIN_INTERVALS + 1:
        return None
    intervals = np.diff(times)
    median = float(np.median(intervals))
    if median <= 0:
        return None
    regular = np.count_nonzero(np.abs(intervals - median) <= median / 2)
    return median if regular >= _REGULAR_SHARE * len(intervals) else None


@dataclass(frozen=True)
class SignalSeries:
    ref: SignalRef
    # Seconds relative to the view origin (the first frame), like the trace.
    time: np.ndarray
    values: np.ndarray
    unit: str = ""
    choices: dict[int, str] = field(default_factory=dict)
    minimum: float | None = None
    maximum: float | None = None
    scale: float = 1.0
    offset: float = 0.0
    # Nominal send period in seconds; ``None`` for event-driven signals, which have no gaps.
    period: float | None = None
    # The channel the values were decoded on (``None``: ``ref.channel``, or not known yet for a following ref
    # whose message has not been seen) and the other channels that carry its message; the lowest one is drawn.
    channel: int | None = None
    other_channels: tuple[int, ...] = ()

    @property
    def shown_channel(self) -> int | None:
        """The channel drawn; ``None`` for a following ref whose message is on no channel yet."""
        if self.channel is not None:
            return self.channel
        return None if self.ref.follows else self.ref.channel

    @property
    def label(self) -> str:
        """The signal, its message and the channel drawn: ``Rpm (Engine, CAN 2)``, or ``Rpm (Engine)`` before
        a following ref's message has been seen."""
        channel = self.shown_channel
        return self.ref.label if channel is None else f"{self.ref.signal} ({self.ref.message}, CAN {channel})"

    def value_at(self, seconds: float) -> float | None:
        """Sample-and-hold value at ``seconds``; ``None`` before the first sample."""
        index = int(np.searchsorted(self.time, seconds, side="right")) - 1
        return None if index < 0 or not len(self.values) else float(self.values[index])

    def extrema(self, low: float, high: float) -> tuple[float, float] | None:
        """Smallest and largest held value between ``low`` and ``high``.

        Sample-and-hold means the sample before ``low`` is still on screen, so
        it counts. ``None`` when the signal has no sample at or before ``high``.
        """
        window = self._window(low, high)
        if window is None:
            return None
        return (float(np.min(window)), float(np.max(window)))

    def mean_std(self, low: float, high: float) -> tuple[float, float] | None:
        """Mean and population standard deviation (``ddof=0``) of the samples that :meth:`extrema` spans.

        It is per sample, not time-weighted, and uses the same window as :meth:`extrema`: the
        samples between ``low`` and ``high`` plus the one before ``low``, which is still held on
        screen, so Min <= Mean <= Max always holds. The physical values are used, also for a
        signal with a value table. ``None`` when the window holds no sample; one sample has std 0.
        """
        window = self._window(low, high)
        if window is None:
            return None
        return (float(np.mean(window)), float(np.std(window)))

    def _window(self, low: float, high: float) -> np.ndarray | None:
        """The values between ``low`` and ``high`` and the sample held at ``low``; ``None`` if none."""
        if not len(self.time) or high < low:
            return None
        start = max(int(np.searchsorted(self.time, low, side="right")) - 1, 0)
        stop = int(np.searchsorted(self.time, high, side="right"))
        if stop <= start:
            return None
        return self.values[start:stop]

    def change_times(self) -> np.ndarray:
        """Times at which the held value changes, the first sample included."""
        if not len(self.time):
            return np.zeros(0)
        changed = np.flatnonzero(self.values[1:] != self.values[:-1]) + 1
        return np.concatenate(([self.time[0]], self.time[changed]))

    def next_change(self, seconds: float, *, forward: bool = True) -> float | None:
        """The next (or previous) time this signal takes a new value.

        ``None`` when there is none in that direction, so a cursor at the last
        change stays where it is.
        """
        times = self.change_times()
        if not len(times):
            return None
        if forward:
            later = times[times > seconds + _CHANGE_EPSILON]
            return float(later[0]) if len(later) else None
        earlier = times[times < seconds - _CHANGE_EPSILON]
        return float(earlier[-1]) if len(earlier) else None

    def gaps(self, factor: float = GAP_FACTOR) -> np.ndarray:
        """Indices ``i`` whose hold up to sample ``i + 1`` means samples went missing.

        A hold counts when it is longer than ``factor`` periods, unless the next
        interval makes up for it: a late frame followed by an early one is jitter,
        not a lost frame.
        """
        if self.period is None or self.period <= 0 or len(self.time) < 2:
            return np.zeros(0, np.int64)
        intervals = np.diff(self.time)
        long = intervals > factor * self.period
        # A late frame shifts the next interval down: together they still span two periods.
        paired = np.append(intervals[:-1] + intervals[1:], np.inf)
        return np.flatnonzero(long & (paired > (factor + 1) * self.period))

    def nearest_sample(self, seconds: float) -> float | None:
        """Time of the sample closest to ``seconds``; the earlier one on a tie."""
        if not len(self.time):
            return None
        index = int(np.searchsorted(self.time, seconds))
        if index <= 0:
            return float(self.time[0])
        if index >= len(self.time):
            return float(self.time[-1])
        before, after = float(self.time[index - 1]), float(self.time[index])
        return before if seconds - before <= after - seconds else after

    def step_sample(self, seconds: float, *, forward: bool = True) -> float | None:
        """Time of the next (or previous) sample, ``None`` past the last (or first) one."""
        if not len(self.time):
            return None
        if forward:
            index = int(np.searchsorted(self.time, seconds + _CHANGE_EPSILON, side="right"))
            return float(self.time[index]) if index < len(self.time) else None
        index = int(np.searchsorted(self.time, seconds - _CHANGE_EPSILON, side="left")) - 1
        return float(self.time[index]) if index >= 0 else None

    def text_at(self, seconds: float) -> str:
        value = self.value_at(seconds)
        if value is None:
            return ""
        if self.choices:
            # Value tables are keyed by raw value. The named value is the whole text:
            # the number behind it has its own column.
            raw = round((value - self.offset) / self.scale) if self.scale else None
            if raw in self.choices:
                return str(self.choices[raw])
        return f"{value:.6g} {self.unit}".rstrip()


@dataclass(frozen=True)
class CatalogEntry:
    channel: int
    key: int
    message: str
    frames: int
    signals: tuple[str, ...]
    # The DBC comment of the message and, parallel to ``signals``, of each signal; "" when it has none.
    comment: str = ""
    descriptions: tuple[str, ...] = ()


class SignalSource:
    """Decode signals of a :class:`LogView` on demand, one message at a time.

    All signals of a message are decoded together and cached, so adding a
    second signal of the same message to a graph costs nothing.
    """

    def __init__(self, view: LogView, bitrates: dict | None = None) -> None:
        self.view = view
        # Bus bitrate per channel (``Bitrate``): the channels that have one also offer their bus load.
        self.bitrates: dict = dict(bitrates or {})
        # Counts the changes of ``bitrates``: a batch decoded under an older count holds stale bus loads.
        self.bitrate_generation = 0
        self._key_channels: dict[int, tuple[int, ...]] | None = None
        self._decoded: dict[tuple[int, int], dict[str, tuple[np.ndarray, np.ndarray]]] = {}

    def catalog(self) -> list[CatalogEntry]:
        """Messages present in the log that a DBC describes, by channel and ID."""
        frames = self.view.frames
        entries = []
        for (channel, key), count in self.view.message_counts().items():
            codec = self.view.database.codec(key, channel)
            if codec is None:
                continue
            names = tuple(signal.name for signal in codec.message.signals)
            descriptions = tuple(clean_comment(signal.comment) for signal in codec.message.signals)
            entries.append(CatalogEntry(channel, key, codec.name, count, names,
                                        clean_comment(codec.message.comment), descriptions))
        for channel in self._bus_channels():
            frames_on_bus = int(np.count_nonzero(frames.channel == channel))
            entries.append(CatalogEntry(channel, BUS_KEY, BUS_MESSAGE, frames_on_bus, (BUS_LOAD_SIGNAL,)))
        entries.sort(key=lambda entry: (entry.channel, entry.message.casefold(), entry.key))
        return entries

    def _bus_channels(self) -> list[int]:
        """Channels with frames and a bitrate: their bus load can be drawn."""
        if not self.bitrates:
            return []
        present = set(np.unique(self.view.frames.channel).tolist())
        return sorted(channel for channel in self.bitrates if channel and channel in present)

    def _channels_by_key(self) -> dict[int, tuple[int, ...]]:
        """The channels each message key is logged on, sorted."""
        if self._key_channels is None:
            channels: dict[int, list[int]] = {}
            for channel, key in self.view.message_counts():  # by channel, so each list is sorted
                channels.setdefault(key, []).append(channel)
            self._key_channels = {key: tuple(found) for key, found in channels.items()}
        return self._key_channels

    def channels_of(self, ref: SignalRef) -> tuple[int, ...]:
        """The channels of the log ``ref`` can be decoded on, lowest first; a pinned ref has at most its own."""
        if ref.key == BUS_KEY:
            return (ref.channel,) if self.has_signal(ref) else ()
        present = self._channels_by_key().get(ref.key, ())
        if not ref.follows:
            present = tuple(channel for channel in present if channel == ref.channel)
        return matching_channels(self.view.database, ref, present)

    def has_signal(self, ref: SignalRef) -> bool:
        """Whether the log carries ``ref`` (its message on its channel, or on any channel for a following ref,
        in a DBC); decodes nothing."""
        if ref.key == BUS_KEY:
            return ref.message == BUS_MESSAGE and ref.signal == BUS_LOAD_SIGNAL and ref.channel in self._bus_channels()
        return bool(self.channels_of(ref))

    def frame_values(self, ref: SignalRef) -> tuple[np.ndarray, np.ndarray]:
        """``(rows of view.frames, physical values)`` of ``ref``, one pair per frame that carries it; KeyError
        as :meth:`series` when the log's DBC has no such signal."""
        return self._signal(ref)[2]

    def _signal(self, ref: SignalRef):
        """``(channels, codec, (rows, values))``: the channels ``ref`` is on, lowest first, and its decode on the
        first one. A following ref that is on no channel of the log raises KeyError like a pinned one."""
        channels = self.channels_of(ref) if ref.follows else (ref.channel,)
        if not channels:
            raise KeyError(f"No DBC message {ref.message} for ID key {ref.key:#x} on any channel of the log")
        channel = channels[0]
        codec = self.view.database.codec(ref.key, channel)
        if codec is None or codec.name != ref.message:
            raise KeyError(f"No DBC message {ref.message} for ID key {ref.key:#x} on CAN {channel}")
        decoded = self._decode(codec, channel)
        if ref.signal not in {signal.name for signal in codec.message.signals}:
            raise KeyError(f"{ref.message} has no signal {ref.signal}")
        return channels, codec, decoded.get(ref.signal, (np.zeros(0, np.int64), np.zeros(0)))

    def series(self, ref: SignalRef) -> SignalSeries:
        if ref.key == BUS_KEY:
            return self._bus_load(ref)
        channels, codec, (rows, values) = self._signal(ref)
        frames = self.view.frames
        return _build_series(ref, codec, (frames.time_ns[rows] - self.view.origin_ns) / 1e9, values, channels)

    def _bus_load(self, ref: SignalRef) -> SignalSeries:
        """The estimated bus load of ``ref.channel`` in percent, one value per 100 ms from the view origin.

        KeyError when the channel has no bitrate or no frames; BusLoadError when a CAN FD BRS frame has no
        data bitrate to be timed with.
        """
        from can_toolbox.canlog.busstats import bus_load_series

        if ref.message != BUS_MESSAGE or ref.signal != BUS_LOAD_SIGNAL:
            raise KeyError(f"No bus signal {ref.signal}")
        bitrate = self.bitrates.get(ref.channel)
        if bitrate is None:
            raise KeyError(f"CAN {ref.channel} has no bitrate: enter it in Measurement > Bitrates")
        if ref.channel not in self._bus_channels():
            raise KeyError(f"The log has no frames on CAN {ref.channel}")
        seconds, percent = bus_load_series(self.view, ref.channel, bitrate)
        return SignalSeries(ref=ref, time=seconds, values=percent, unit="%", minimum=0.0, maximum=100.0, period=None,
                            channel=ref.channel)

    def _decode(self, codec: MessageCodec, channel: int) -> dict[str, tuple[np.ndarray, np.ndarray]]:
        cache_key = (codec.key, channel)
        if cache_key not in self._decoded:
            rows = self.view.message_rows().get(codec.key, np.zeros(0, np.int64))
            rows = rows[self.view.frames.channel[rows] == channel]
            self._decoded[cache_key] = codec.decode(self.view.frames, rows)
        return self._decoded[cache_key]


def _build_series(ref: SignalRef, codec, times: np.ndarray, values: np.ndarray,
                  channels: tuple[int, ...] = ()) -> SignalSeries:
    """The series of ``ref`` from decoded ``values`` at ``times`` (seconds); sorts them when they are not.

    ``channels`` are the channels ``ref`` is on, the decoded one first (empty: ``ref.channel``).
    """
    if len(times) > 1 and not bool(np.all(times[1:] >= times[:-1])):
        order = np.argsort(times, kind="stable")
        times, values = times[order], values[order]
    signal = codec.message.get_signal_by_name(ref.signal)
    choices = {int(raw): str(text) for raw, text in (signal.conversion.choices or {}).items()}
    return SignalSeries(
        period=_signal_period(codec.message, signal, times),
        ref=ref,
        time=times,
        values=values,
        unit=signal.unit or "",
        choices=choices,
        minimum=signal.minimum,
        maximum=signal.maximum,
        scale=float(signal.scale),
        offset=float(signal.offset),
        channel=channels[0] if channels else None,
        other_channels=tuple(channels[1:]),
    )


def matching_channels(database, ref: SignalRef, channels) -> tuple[int, ...]:
    """The channels among ``channels`` where the DBC that decodes the channel describes ``ref``: same message key,
    same message name, and the signal in it. Sorted; a DBC assigned to another channel never matches."""
    found = []
    for channel in sorted({int(number) for number in channels}):
        codec = database.codec(ref.key, channel)
        if (codec is not None and codec.name == ref.message
                and ref.signal in {signal.name for signal in codec.message.signals}):
            found.append(channel)
    return tuple(found)


def decode_window(view: LogView, refs, low_ns: int, high_ns: int,
                  channels: dict[SignalRef, tuple[int, ...]] | None = None) -> dict[SignalRef, SignalSeries]:
    """The series of ``refs`` over the frames with ``low_ns <= time <= high_ns`` only, so following a live capture
    costs the width of the window and not the length of the capture. Times are seconds from the view origin, as
    in :meth:`SignalSource.series`. A ref the view's DBC cannot decode (or the bus load) is left out.

    ``channels`` gives the channels of a following ref, lowest first (from the whole capture, so the channel drawn
    does not change with the window); a following ref it does not list is resolved within the window.
    """
    frames = view.frames
    times = frames.time_ns
    order_times = view.order_times
    first = int(np.searchsorted(order_times, low_ns, side="left"))
    last = int(np.searchsorted(order_times, high_ns, side="right"))
    window = view.order[first: max(first, last)]
    window = window[(times[window] >= low_ns) & (times[window] <= high_ns)]
    keys = keys_of(frames.arbitration_id[window], frames.flags[window])
    window_channels = frames.channel[window]
    result: dict[SignalRef, SignalSeries] = {}
    decoded: dict[tuple[int, int], dict[str, tuple[np.ndarray, np.ndarray]]] = {}
    known = channels or {}
    for ref in refs:
        if ref.key == BUS_KEY:
            continue
        if ref.follows:
            on = known.get(ref)
            if on is None:
                on = matching_channels(view.database, ref, np.unique(window_channels[keys == ref.key]).tolist())
            if not on:
                continue
        else:
            on = (ref.channel,)
        channel = on[0]
        codec = view.database.codec(ref.key, channel)
        if codec is None or codec.name != ref.message:
            continue
        if ref.signal not in {signal.name for signal in codec.message.signals}:
            continue
        cache_key = (ref.key, channel)
        if cache_key not in decoded:
            rows = window[(keys == ref.key) & (window_channels == channel)]
            decoded[cache_key] = codec.decode(frames, rows)
        rows, values = decoded[cache_key].get(ref.signal, (np.zeros(0, np.int64), np.zeros(0)))
        result[ref] = _build_series(ref, codec, (times[rows] - view.origin_ns) / 1e9, values, on)
    return result


def _signal_period(message, signal, times: np.ndarray) -> float | None:
    """The period a signal is expected at: the DBC cycle time, else the measured one.

    The DBC cycle time counts only when the log agrees with it, i.e. most
    intervals are no longer than a gap: cantools also hands out the database
    default ``GenMsgCycleTime`` for event-driven messages, which would dash
    every hold between their events. A multiplexed signal rides only in the
    frames that select it, so the message cycle time says nothing about it.
    """
    cycle_ms = getattr(message, "cycle_time", None)
    if cycle_ms and cycle_ms > 0 and getattr(signal, "multiplexer_ids", None) is None:
        cycle = float(cycle_ms) / 1000.0
        if len(times) < 2 or float(np.median(np.diff(times))) <= GAP_FACTOR * cycle:
            return cycle
    return estimate_period(times)
