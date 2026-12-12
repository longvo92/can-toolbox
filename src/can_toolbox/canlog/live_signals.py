"""Signals of a running capture (Qt-free): a :class:`SignalSource` over a growing :class:`LiveView`.

A finished log decodes a message once, over all its frames. A capture grows, so this source decodes only the
newest part of it: ``window_ns`` back from the last frame, which is what the graph shows while it follows the
capture. What was decoded is kept per message and channel: a refresh decodes the frames that arrived since and drops
those that left the window, so it costs what is new, not the width of the window. The result equals
:func:`~can_toolbox.canlog.signals.decode_window` over the window. A changed DBC, or a window that moved back (a late
frame as the newest one), decodes the window again. After Stop the capture's BLF is opened as a normal log and every
signal is decoded over all of it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from can_toolbox.canlog.decode import MessageCodec, keys_of, message_key
from can_toolbox.canlog.refs import BUS_KEY, SignalRef
from can_toolbox.canlog.signals import (
    CatalogEntry,
    SignalSeries,
    SignalSource,
    _build_series,
    matching_channels,
)
from can_toolbox.canlog.text import clean_comment

WINDOW_NS = 120 * 10**9  # decoded back from the newest frame
_NOTHING = (np.zeros(0, np.int64), np.zeros(0))  # (rows, values) of a signal with no sample


@dataclass
class _Decoded:
    """What one message on one channel decoded to: every frame of it before ``done`` that is inside the window."""

    codec: MessageCodec
    done: int  # frames of the capture looked at so far
    floor_row: int  # the window's first row and time when last trimmed: nothing before them is kept
    floor_low: int
    signals: dict[str, tuple[np.ndarray, np.ndarray]] = field(default_factory=dict)


class LiveSignalSource(SignalSource):
    def __init__(self, view, bitrates: dict | None = None, window_ns: int = WINDOW_NS) -> None:
        super().__init__(view, bitrates)
        self.window_ns = int(window_ns)
        self._cache: dict[tuple[int, int], _Decoded] = {}  # (message key, channel)

    def catalog(self) -> list[CatalogEntry]:
        """The DBC messages seen on the bus so far, by channel and ID (no bus load: that needs the whole log)."""
        entries = []
        for stats in self.view.statistics():
            codec = self.view.database.codec(stats.key, stats.channel)
            if codec is None:
                continue
            entries.append(CatalogEntry(
                stats.channel, stats.key, codec.name, stats.count,
                tuple(signal.name for signal in codec.message.signals), clean_comment(codec.message.comment),
                tuple(clean_comment(signal.comment) for signal in codec.message.signals)))
        entries.sort(key=lambda entry: (entry.channel, entry.message.casefold(), entry.key))
        return entries

    def _bus_channels(self) -> list[int]:
        return []

    def _seen_channels(self) -> dict[int, list[int]]:
        """The channels each message key has been seen on so far (the whole capture, not the window)."""
        seen: dict[int, list[int]] = {}
        for stats in self.view.statistics():
            seen.setdefault(stats.key, []).append(stats.channel)
        return seen

    def channels_of(self, ref: SignalRef, seen: dict[int, list[int]] | None = None) -> tuple[int, ...]:
        """The channels ``ref`` decodes on; ``seen`` (from :meth:`_seen_channels`) saves rebuilding it per ref."""
        if ref.key == BUS_KEY:
            return ()
        if seen is None:
            seen = self._seen_channels()
        present = seen.get(ref.key, [])
        if not ref.follows:
            present = [channel for channel in present if channel == ref.channel]
        return matching_channels(self.view.database, ref, present)

    def has_signal(self, ref: SignalRef) -> bool:
        """The DBC describes ``ref``; it may not have been seen on the bus yet (its curve starts when it is)."""
        if ref.key == BUS_KEY:
            return False
        if ref.follows:
            return any(scope_message.name == ref.message
                       and message_key(scope_message.frame_id, scope_message.is_extended_frame) == ref.key
                       and ref.signal in {signal.name for signal in scope_message.signals}
                       for _scope, scope_message in self.view.database.messages())
        codec = self.view.database.codec(ref.key, ref.channel)
        return (codec is not None and codec.name == ref.message
                and ref.signal in {signal.name for signal in codec.message.signals})

    def newest_ns(self) -> int:
        times = self.view.frames.time_ns
        return int(times[-1]) if len(times) else 0

    def series_for(self, refs) -> dict[SignalRef, SignalSeries]:
        """A series (possibly empty) for each of ``refs`` that the DBC can decode, over the newest window."""
        refs = list(refs)
        view = self.view
        times = view.frames.time_ns
        end = self.newest_ns()
        low = end - self.window_ns
        # The same rows of the capture as decode_window takes (late frames keep the order not quite monotonic).
        first = int(np.searchsorted(view.order_times, low, side="left"))
        last = max(first, int(np.searchsorted(view.order_times, end, side="right")))
        seen = self._seen_channels() if any(ref.follows for ref in refs) else {}
        channels = {ref: self.channels_of(ref, seen) for ref in refs if ref.follows}
        wanted: dict[SignalRef, tuple[tuple[int, int], tuple[int, ...]]] = {}
        codecs: dict[tuple[int, int], MessageCodec] = {}
        for ref in refs:
            if ref.key == BUS_KEY:
                continue
            on = channels[ref] if ref.follows else (ref.channel,)
            if not on:
                continue
            codec = view.database.codec(ref.key, on[0])
            if codec is None or codec.name != ref.message:
                continue
            if ref.signal not in {signal.name for signal in codec.message.signals}:
                continue
            wanted[ref] = ((ref.key, on[0]), on)
            codecs[(ref.key, on[0])] = codec
        self._update(codecs, first, low)
        result = {}
        for ref in refs:
            if ref in wanted:
                cache_key, on = wanted[ref]
                codec = codecs[cache_key]
                rows, values = self._cache[cache_key].signals.get(ref.signal, _NOTHING)
                stamps = times[rows]
                shown = (rows < last) & (stamps <= end)
                result[ref] = _build_series(ref, codec, (stamps[shown] - view.origin_ns) / 1e9, values[shown], on)
                continue
            if ref.key == BUS_KEY or not self.has_signal(ref):
                continue
            on = channels.get(ref) or (() if ref.follows else (ref.channel,))
            codec = self._codec_of(ref, on)
            if codec is not None:
                result[ref] = _build_series(ref, codec, np.zeros(0), np.zeros(0), on)
        # A message nobody asks for any more is dropped once everything kept of it has left the window.
        for cache_key in [key for key, entry in self._cache.items() if entry.done <= first and key not in codecs]:
            del self._cache[cache_key]
        return result

    def _update(self, codecs: dict[tuple[int, int], MessageCodec], first: int, low: int) -> None:
        """Bring the kept decode of each (key, channel) up to the newest frame, for the window that starts at row
        ``first`` and time ``low``."""
        frames = self.view.frames
        count = len(frames)
        starts = {}
        for cache_key, codec in codecs.items():
            entry = self._cache.get(cache_key)
            if entry is None or entry.codec is not codec or first < entry.floor_row or low < entry.floor_low:
                entry = self._cache[cache_key] = _Decoded(codec, first, first, low)
            starts[cache_key] = max(entry.done, first)
        if not starts:
            return
        origin = min(starts.values())
        keys = keys_of(frames.arbitration_id[origin:count], frames.flags[origin:count])
        channels = frames.channel[origin:count]
        recent = frames.time_ns[origin:count] >= low
        for cache_key, start in starts.items():
            key, channel = cache_key
            entry = self._cache[cache_key]
            skip = start - origin
            rows = start + np.flatnonzero((keys[skip:] == key) & (channels[skip:] == channel) & recent[skip:])
            added = entry.codec.decode(frames, rows) if len(rows) else {}
            signals = {}
            for name in entry.signals.keys() | added.keys():
                old_rows, old_values = entry.signals.get(name, _NOTHING)
                keep = (old_rows >= first) & (frames.time_ns[old_rows] >= low)
                new_rows, new_values = added.get(name, _NOTHING)
                signals[name] = (np.concatenate((old_rows[keep], new_rows)),
                                 np.concatenate((old_values[keep], new_values)))
            entry.signals, entry.done, entry.floor_row, entry.floor_low = signals, count, first, low

    def _codec_of(self, ref: SignalRef, channels: tuple[int, ...]):
        """The codec of ``ref`` on its first channel, or (a following ref not seen yet) from any DBC that has it."""
        if channels:
            return self.view.database.codec(ref.key, channels[0])
        for _scope, message in self.view.database.messages():
            if message.name == ref.message and message_key(message.frame_id, message.is_extended_frame) == ref.key:
                return MessageCodec(message)
        return None

    def series(self, ref: SignalRef) -> SignalSeries:
        found = self.series_for([ref])
        if ref not in found:
            raise KeyError(f"No DBC message {ref.message} for ID key {ref.key:#x} on CAN {ref.channel}")
        return found[ref]


def live_channel_statistics(view, bitrates: dict, peaks: dict[int, float] | None = None) -> list:
    """Per-channel statistics of a running capture, from the counters :class:`LiveView` keeps as frames arrive (no
    pass over the capture). Same rows as :func:`busstats.channel_statistics`, with two differences a live run needs:
    ``rate_max`` is the newest second's frame count, and ``load_max`` is the highest load the status line has seen
    (``peaks``, percent per channel)."""
    from can_toolbox.canlog.busstats import RATE_WINDOW_NS, ChannelStats

    peaks = peaks or {}
    frames = view.frames
    times = frames.time_ns
    origin = view.origin_ns
    newest = max((counts[6] for counts in view.channel_counts.values()), default=0)
    recent_start = int(np.searchsorted(view.order_times, newest - RATE_WINDOW_NS, side="left")) if len(times) else 0
    recent = frames.channel[view.order[recent_start:]] if len(times) else np.zeros(0, np.int64)
    rows = []
    for channel in sorted(view.channel_counts):
        count, errors, remote, fd, brs, first, last = view.channel_counts[channel]
        span = last - first
        rate_avg = (count - 1) / (span / 1e9) if count >= 2 and span > 0 else None
        bitrate = bitrates.get(channel)
        nominal_bits, fast_bits = view.channel_bits.get(channel, (0, 0))
        load_avg = None
        note = ""
        if bitrate is None:
            note = "no bitrate"
        elif fast_bits and not bitrate.data:
            note = "no data bitrate for CAN FD BRS frames"
        elif span > 0:
            # The same convention as busstats: the bus time of every frame but the newest, over the span.
            last_nominal, last_fast = view.channel_last_bits.get(channel, (0, 0))
            nominal_bits, fast_bits = nominal_bits - last_nominal, fast_bits - last_fast
            seconds = nominal_bits / bitrate.nominal + (fast_bits / bitrate.data if fast_bits else 0.0)
            load_avg = seconds / (span / 1e9) * 100.0
        rows.append(ChannelStats(
            channel=int(channel), frames=count, error_frames=errors, remote_frames=remote, fd_frames=fd,
            brs_frames=brs, first_s=(first - origin) / 1e9, last_s=(last - origin) / 1e9,
            rate_avg=rate_avg,
            # a channel shorter than the window has its average rate as maximum, as in busstats
            rate_max=math.ceil(rate_avg - 1e-9) if rate_avg is not None and span < RATE_WINDOW_NS
            else int(np.count_nonzero(recent == channel)), load_avg=load_avg,
            load_max=peaks.get(channel) if bitrate is not None and not note else None, bitrate=bitrate, note=note))
    return rows
