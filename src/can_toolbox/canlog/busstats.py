"""Per-channel traffic statistics and an estimated bus load (Qt-free).

Bits per frame follow ISO 11898-1 from the frame itself: SOF to the end of the 3-bit interframe space,
dynamic stuff bits counted on the real bit stream (with the real CRC-15 for classic CAN), fixed stuff
bits for the CAN FD CRC field. It is an estimate of bus time: a log does not hold retransmissions,
error and overload frames or the real ACK, and error frames count no bits.

A stuff bit belongs to the segment of the bit that follows it, so in a CAN FD frame with BRS the stuff
bit right after the BRS bit is sent at the data bitrate. SOF to BRS and the 13-bit tail are sent at the
nominal bitrate; ESI to the end of the CRC field, fixed stuff bits included, at the data bitrate.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from numba import prange

from can_toolbox.canlog.bitrate import Bitrate
from can_toolbox.canlog.jit import njit, njit_parallel
from can_toolbox.canlog.table import FLAG_BRS, FLAG_ERROR, FLAG_FD, FLAG_REMOTE

RATE_WINDOW_NS = 1_000_000_000   # max frames/s and peak load: the busiest 1 s window
LOAD_BIN_NS = 100_000_000        # the bus-load lane: one value per 100 ms

_TAIL_BITS = 13                  # CRC delimiter, ACK slot and delimiter, EOF (7), interframe space (3)
_FD_LENGTHS = np.asarray([0, 1, 2, 3, 4, 5, 6, 7, 8, 12, 16, 20, 24, 32, 48, 64], dtype=np.int64)


class BusLoadError(ValueError):
    """A bus load that cannot be computed, with the reason in the message."""


@dataclass(frozen=True)
class ChannelStats:
    channel: int
    frames: int
    error_frames: int
    remote_frames: int
    fd_frames: int
    brs_frames: int
    first_s: float              # from the view origin
    last_s: float
    rate_avg: float | None      # frames/s: the intervals from first to last frame over their span; None without two times
    rate_max: int               # most frames in any RATE_WINDOW_NS window, at least the average rate
    load_avg: float | None      # percent of the span taken by every frame but the last; None without a usable bitrate
    load_max: float | None      # percent of the busiest RATE_WINDOW_NS window, at least the average
    bitrate: Bitrate | None
    note: str = ""              # why there is no load: "no bitrate" or "no data bitrate for CAN FD BRS frames"


@njit
def _push(bit, last, run, count, crc):
    """One bit of a classic frame: CRC-15 over it, and the stuff bit it may force."""
    top = ((crc >> 14) & 1) ^ bit
    crc = (crc << 1) & 0x7FFF
    if top:
        crc ^= 0x4599
    count += 1
    if bit == last:
        run += 1
    else:
        last = bit
        run = 1
    if run == 5:
        count += 1
        last = 1 - bit
        run = 1
    return last, run, count, crc


@njit
def _push_fd(bit, last, run, nominal, fast, here_fast, next_fast):
    """One bit of a CAN FD frame before its CRC field: counted in its own segment, its stuff bit in the next."""
    if here_fast:
        fast += 1
    else:
        nominal += 1
    if bit == last:
        run += 1
    else:
        last = bit
        run = 1
    if run == 5:
        if next_fast:
            fast += 1
        else:
            nominal += 1
        last = 1 - bit
        run = 1
    return last, run, nominal, fast


@njit
def _classic_bits(identifier, dlc, flags, offsets_start, offsets_end, payload):
    extended = (flags & 0x01) != 0
    remote = (flags & 0x10) != 0
    rtr = 1 if remote else 0
    count = 0
    last = 2
    run = 0
    crc = 0
    # SOF
    last, run, count, crc = _push(0, last, run, count, crc)
    if extended:
        word = (((identifier >> 18) & 0x7FF) << 27) | (1 << 26) | (1 << 25) | ((identifier & 0x3FFFF) << 7) \
            | (rtr << 6) | dlc
        width = 38
    else:
        word = ((identifier & 0x7FF) << 7) | (rtr << 6) | dlc
        width = 18
    for k in range(width - 1, -1, -1):
        last, run, count, crc = _push((word >> k) & 1, last, run, count, crc)
    length = 0 if remote else min(dlc, 8)
    stored = offsets_end - offsets_start
    for i in range(length):
        value = np.int64(payload[offsets_start + i]) if i < stored else np.int64(0)
        for k in range(7, -1, -1):
            last, run, count, crc = _push((value >> k) & 1, last, run, count, crc)
    final = crc
    for k in range(14, -1, -1):
        last, run, count, crc = _push((final >> k) & 1, last, run, count, crc)
    return count + _TAIL_BITS


@njit
def _fd_bits(identifier, dlc, flags, offsets_start, offsets_end, payload):
    extended = (flags & 0x01) != 0
    brs = (flags & 0x04) != 0
    esi = 1 if (flags & 0x08) != 0 else 0
    brs_bit = 1 if brs else 0
    nominal = 0
    fast = 0
    last = 2
    run = 0
    # SOF .. BRS: nominal, but the stuff bit after the BRS bit is sent at the data bitrate
    last, run, nominal, fast = _push_fd(0, last, run, nominal, fast, False, False)
    if extended:
        word = (((identifier >> 18) & 0x7FF) << 24) | (1 << 23) | (1 << 22) | ((identifier & 0x3FFFF) << 4) \
            | (1 << 2) | brs_bit
        width = 35
    else:
        word = ((identifier & 0x7FF) << 5) | (1 << 2) | brs_bit
        width = 16
    for k in range(width - 1, -1, -1):
        last_bit = k == 0
        last, run, nominal, fast = _push_fd((word >> k) & 1, last, run, nominal, fast, False, brs and last_bit)
    # ESI .. DATA: sent at the data bitrate when BRS is set
    word = (esi << 4) | dlc
    for k in range(4, -1, -1):
        last, run, nominal, fast = _push_fd((word >> k) & 1, last, run, nominal, fast, brs, brs)
    length = _FD_LENGTHS[dlc]
    stored = offsets_end - offsets_start
    for i in range(length):
        value = np.int64(payload[offsets_start + i]) if i < stored else np.int64(0)
        for k in range(7, -1, -1):
            last, run, nominal, fast = _push_fd((value >> k) & 1, last, run, nominal, fast, brs, brs)
    crc_length = 17 if length <= 16 else 21
    fixed = (4 + crc_length + 3) // 4
    field = 4 + crc_length + fixed
    if brs:
        fast += field
    else:
        nominal += field
    return nominal + _TAIL_BITS, fast


@njit_parallel
def _frame_bits_kernel(arbitration_id, dlc, flags, offsets, payload):
    n = len(dlc)
    nominal = np.zeros(n, np.int32)
    fast = np.zeros(n, np.int32)
    for i in prange(n):
        frame_flags = flags[i]
        if frame_flags & 0x20:
            continue
        code = min(int(dlc[i]), 15)
        if frame_flags & 0x02:
            a, b = _fd_bits(np.int64(arbitration_id[i]), code, frame_flags, offsets[i], offsets[i + 1], payload)
            nominal[i] = a
            fast[i] = b
        else:
            nominal[i] = _classic_bits(np.int64(arbitration_id[i]), code, frame_flags, offsets[i], offsets[i + 1],
                                       payload)
    return nominal, fast


def frame_bits(frames) -> tuple[np.ndarray, np.ndarray]:
    """Per frame ``(nominal_bits, fast_bits)`` (int32): bits sent at the nominal and at the data bitrate.

    ``fast_bits`` is ESI through the CRC field of a CAN FD frame with BRS, 0 otherwise. Error frames give
    (0, 0). Compiled kernel; about one pass over the payload.
    """
    return _frame_bits_kernel(frames.arbitration_id, frames.dlc, frames.flags, frames.offsets, frames.payload)


def slice_bits(frames, start: int, end: int) -> tuple[np.ndarray, np.ndarray]:
    """:func:`frame_bits` of frames ``start`` to ``end`` of ``frames``, without copying them (a live capture counts
    only the frames that arrived since the last tick)."""
    return _frame_bits_kernel(frames.arbitration_id[start:end], frames.dlc[start:end], frames.flags[start:end],
                              frames.offsets[start:end + 1], frames.payload)


def frame_seconds(frames, bitrates: dict[int, Bitrate]) -> np.ndarray:
    """Bus time per frame in seconds (float64); NaN where its channel has no usable bitrate."""
    nominal_bits, fast_bits = frame_bits(frames)
    channel = frames.channel.astype(np.int64)
    size = int(channel.max()) + 1 if len(channel) else 1
    nominal_rate = np.zeros(size)
    data_rate = np.zeros(size)
    for number, bitrate in bitrates.items():
        if 0 <= number < size:
            nominal_rate[number] = bitrate.nominal
            data_rate[number] = bitrate.data or 0
    rate = nominal_rate[channel]
    fast_rate = data_rate[channel]
    with np.errstate(divide="ignore", invalid="ignore"):
        seconds = nominal_bits / rate + np.where(fast_bits > 0, fast_bits / fast_rate, 0.0)
    seconds[(rate == 0) | ((fast_bits > 0) & (fast_rate == 0))] = np.nan
    return seconds


def channel_statistics(view, bitrates: dict[int, Bitrate]) -> list[ChannelStats]:
    """One row per channel (0 included as "no bus") over every frame of ``view`` — the trace filter does not
    apply: bus load is about the whole bus. Sorted by channel.

    N frames span only N-1 intervals, so the averages count those: ``rate_avg`` is ``(N - 1)`` over the time from
    the first to the last frame, and ``load_avg`` the bus time of every frame but the last over the same time (a
    frame occupies the bus after its time stamp, up to the next one). A channel with fewer than two frames, or
    all at one instant, has neither. The maxima are those of the busiest sliding 1 s window, never below the
    averages (windows start at frame times, so a bursty channel could otherwise sit under its own mean); a channel
    shorter than that fits in one window, so its maxima are its averages."""
    frames = view.frames
    if not len(frames):
        return []
    order = view.order
    times = view.order_times
    origin = view.origin_ns
    channel = frames.channel[order]
    flags = frames.flags[order]
    seconds = frame_seconds(frames, bitrates)[order]
    window = RATE_WINDOW_NS
    rows = []
    for number in np.unique(channel).tolist():
        picked = np.flatnonzero(channel == number)
        t = times[picked]
        f = flags[picked]
        count = len(picked)
        first, last = int(t[0]), int(t[-1])
        span = last - first
        rate_avg = (count - 1) / (span / 1e9) if count >= 2 and span > 0 else None
        rate_max = int(np.max(np.searchsorted(t, t + window, side="left") - np.arange(count)))
        if rate_avg is not None:
            rate_floor = math.ceil(rate_avg - 1e-9)
            rate_max = rate_floor if span < window else max(rate_max, rate_floor)
        bitrate = bitrates.get(number)
        fd_brs = ((f & FLAG_FD) != 0) & ((f & FLAG_BRS) != 0) & ((f & FLAG_ERROR) == 0)
        load_avg = load_max = None
        note = ""
        if bitrate is None:
            note = "no bitrate"
        elif bitrate.data is None and bool(fd_brs.any()):
            note = "no data bitrate for CAN FD BRS frames"
        else:
            s = seconds[picked]
            if count >= 2 and span > 0:
                load_avg = float(np.sum(s[:-1])) / (span / 1e9) * 100.0
            if span < window:
                load_max = load_avg
            else:
                total = np.concatenate(([0.0], np.cumsum(s)))
                ends = np.searchsorted(t, t + window, side="left")
                load_max = float(np.max(total[ends] - total[np.arange(count)])) / (window / 1e9) * 100.0
                if load_avg is not None:
                    load_max = max(load_max, load_avg)
        rows.append(ChannelStats(
            channel=int(number), frames=count,
            error_frames=int(np.count_nonzero(f & FLAG_ERROR)),
            remote_frames=int(np.count_nonzero(f & FLAG_REMOTE)),
            fd_frames=int(np.count_nonzero(f & FLAG_FD)),
            brs_frames=int(np.count_nonzero(f & FLAG_BRS)),
            first_s=(first - origin) / 1e9, last_s=(last - origin) / 1e9,
            rate_avg=rate_avg, rate_max=rate_max, load_avg=load_avg, load_max=load_max,
            bitrate=bitrate, note=note,
        ))
    return rows


def bus_load_series(view, channel: int, bitrate: Bitrate,
                    bin_ns: int = LOAD_BIN_NS) -> tuple[np.ndarray, np.ndarray]:
    """``(seconds, percent)``: bus load of ``channel`` per ``bin_ns`` bin from the view origin, each value at
    its bin's start (a frame counts in the bin of its time stamp)."""
    frames = view.frames
    order = view.order
    times = view.order_times
    origin = view.origin_ns
    on_channel = frames.channel[order] == channel
    seconds = frame_seconds(frames, {channel: bitrate})[order][on_channel]
    if bool(np.isnan(seconds).any()):
        raise BusLoadError("no data bitrate for CAN FD BRS frames")
    bins = (times[on_channel] - origin) // bin_ns
    count = int((times[-1] - origin) // bin_ns) + 1 if len(times) else 0
    busy = np.bincount(bins, weights=seconds, minlength=count)[:count]
    return np.arange(count, dtype=np.float64) * (bin_ns / 1e9), busy / (bin_ns / 1e9) * 100.0
