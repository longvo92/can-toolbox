"""Signals of a running capture (Qt-free): a :class:`SignalSource` over a growing :class:`LiveView`.

A finished log decodes a message once, over all its frames. A capture grows, so this source decodes only the
newest part of it: ``window_ns`` back from the last frame, which is what the graph shows while it follows the
capture. The cost of a decode is the width of the window, not the length of the capture. After Stop the capture's
BLF is opened as a normal log and every signal is decoded over all of it.
"""

from __future__ import annotations

import math

import numpy as np

from can_toolbox.canlog.decode import MessageCodec, message_key
from can_toolbox.canlog.refs import BUS_KEY, SignalRef
from can_toolbox.canlog.signals import (
    CatalogEntry,
    SignalSeries,
    SignalSource,
    _build_series,
    decode_window,
    matching_channels,
)
from can_toolbox.canlog.text import clean_comment

WINDOW_NS = 120 * 10**9  # decoded back from the newest frame


class LiveSignalSource(SignalSource):
    def __init__(self, view, bitrates: dict | None = None, window_ns: int = WINDOW_NS) -> None:
        super().__init__(view, bitrates)
        self.window_ns = int(window_ns)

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
        end = self.newest_ns()
        seen = self._seen_channels() if any(ref.follows for ref in refs) else {}
        channels = {ref: self.channels_of(ref, seen) for ref in refs if ref.follows}
        found = decode_window(self.view, refs, end - self.window_ns, end, channels)
        result = {}
        for ref in refs:
            if ref in found:
                result[ref] = found[ref]
                continue
            if ref.key == BUS_KEY or not self.has_signal(ref):
                continue
            on = channels.get(ref) or (() if ref.follows else (ref.channel,))
            codec = self._codec_of(ref, on)
            if codec is not None:
                result[ref] = _build_series(ref, codec, np.zeros(0), np.zeros(0), on)
        return result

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
