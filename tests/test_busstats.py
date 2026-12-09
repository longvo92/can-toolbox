"""Per-channel statistics and the estimated bus load, against a bit-by-bit reference (Qt-free)."""

from __future__ import annotations

import random
from pathlib import Path

import numpy as np
import pytest

from can_toolbox.canlog.bitrate import (
    Bitrate,
    BitrateError,
    DbcBitrate,
    resolve_bitrates,
)
from can_toolbox.canlog.busstats import (
    BusLoadError,
    bus_load_series,
    channel_statistics,
    frame_bits,
    frame_seconds,
)
from can_toolbox.canlog.reader import LogFile
from can_toolbox.canlog.table import (
    FLAG_BRS,
    FLAG_ERROR,
    FLAG_ESI,
    FLAG_EXTENDED,
    FLAG_FD,
    FLAG_REMOTE,
    FrameTable,
)
from can_toolbox.canlog.view import LogView

FD_LENGTHS = (0, 1, 2, 3, 4, 5, 6, 7, 8, 12, 16, 20, 24, 32, 48, 64)


# -- the reference: build the bit stream of ISO 11898-1 and stuff it, one bit at a time ----------------

def _bits(value: int, width: int) -> list[int]:
    return [(value >> shift) & 1 for shift in range(width - 1, -1, -1)]


def _crc15(bits) -> int:
    crc = 0
    for bit in bits:
        feedback = bit ^ (crc >> 14 & 1)
        crc = (crc << 1) & 0x7FFF
        if feedback:
            crc ^= 0x4599
    return crc


def _stuff(bits, segment_of) -> list[tuple[int, int]]:
    """Stuff ``bits``; ``(bit, segment)`` per bit sent. A stuff bit takes the segment of the next bit."""
    sent = []
    run = 0
    previous = None
    for index, bit in enumerate(bits):
        sent.append((bit, segment_of(index)))
        run = run + 1 if bit == previous else 1
        previous = bit
        if run == 5:
            nxt = segment_of(index + 1)
            sent.append((1 - bit, nxt))
            previous = 1 - bit
            run = 1
    return sent


def reference_bits(identifier, dlc, flags, payload: bytes) -> tuple[int, int]:
    if flags & FLAG_ERROR:
        return 0, 0
    extended = bool(flags & FLAG_EXTENDED)
    if flags & FLAG_FD:
        length = FD_LENGTHS[dlc]
        brs = bool(flags & FLAG_BRS)
        esi = 1 if flags & FLAG_ESI else 0
        if extended:
            head = [0] + _bits(identifier >> 18, 11) + [1, 1] + _bits(identifier & 0x3FFFF, 18) + [0, 1, 0]
        else:
            head = [0] + _bits(identifier, 11) + [0, 0, 1, 0]
        brs_index = len(head)
        stream = head + [1 if brs else 0, esi] + _bits(dlc, 4)
        for byte in payload[:length]:
            stream += _bits(byte, 8)
        # Bits from ESI on are fast when BRS is set; the stuff bit after the BRS bit goes with them.
        sent = _stuff(stream, lambda index: 1 if brs and index > brs_index else 0)
        crc_length = 17 if length <= 16 else 21
        fixed = -(-(4 + crc_length) // 4)
        fast = sum(segment for _, segment in sent) + (4 + crc_length + fixed if brs else 0)
        nominal = len(sent) - sum(segment for _, segment in sent) + (0 if brs else 4 + crc_length + fixed) + 13
        return nominal, fast
    rtr = 1 if flags & FLAG_REMOTE else 0
    length = 0 if rtr else min(dlc, 8)
    if extended:
        stream = [0] + _bits(identifier >> 18, 11) + [1, 1] + _bits(identifier & 0x3FFFF, 18) + [rtr, 0, 0]
    else:
        stream = [0] + _bits(identifier, 11) + [rtr, 0, 0]
    stream += _bits(dlc, 4)
    for byte in payload[:length]:
        stream += _bits(byte, 8)
    stream += _bits(_crc15(stream), 15)
    return len(_stuff(stream, lambda index: 0)) + 13, 0


def _table(frames, step_ns=1_000_000) -> FrameTable:
    """``frames``: (id, channel, dlc, flags, payload bytes, time_ns or None)."""
    sizes = [len(item[4]) for item in frames]
    times = [item[5] if len(item) > 5 and item[5] is not None else index * step_ns for index, item in enumerate(frames)]
    return FrameTable(
        time_ns=np.array(times, np.int64),
        arbitration_id=np.array([item[0] for item in frames], np.uint32),
        channel=np.array([item[1] for item in frames], np.uint16),
        dlc=np.array([item[2] for item in frames], np.uint8),
        flags=np.array([item[3] for item in frames], np.uint8),
        offsets=np.concatenate(([0], np.cumsum(sizes))).astype(np.int64),
        payload=np.frombuffer(b"".join(item[4] for item in frames), np.uint8).copy(),
    )


def _view(table) -> LogView:
    return LogView(LogFile(Path("synthetic.blf"), table, "BLF"))


def _random_frames(count, seed=11):
    rng = random.Random(seed)
    frames = []
    for _ in range(count):
        flags = 0
        kind = rng.random()
        extended = rng.random() < 0.4
        if extended:
            flags |= FLAG_EXTENDED
        identifier = rng.getrandbits(29) if extended else rng.getrandbits(11)
        if kind < 0.05:
            flags |= FLAG_ERROR
        if kind < 0.45:
            flags |= FLAG_FD
            if rng.random() < 0.6:
                flags |= FLAG_BRS
            if rng.random() < 0.3:
                flags |= FLAG_ESI
            dlc = rng.randrange(16)
            size = FD_LENGTHS[dlc]
        else:
            if rng.random() < 0.15:
                flags |= FLAG_REMOTE
            dlc = rng.randrange(16)
            size = min(dlc, 8) if not flags & FLAG_REMOTE else 0
        data = bytes(rng.getrandbits(8) if rng.random() < 0.7 else rng.choice((0, 255)) for _ in range(size))
        frames.append((identifier, rng.choice((1, 2, 3)), dlc, flags, data))
    return frames


# -- frame_bits ----------------------------------------------------------------------------------

def test_hand_computed_vectors():
    # Classic standard ID 0, DLC 0, data frame: 34 bits of 0 (6 stuff bits; the CRC of zeros is 0) + 13.
    classic = _table([(0, 1, 0, 0, b"")])
    assert frame_bits(classic)[0].tolist() == [53] and frame_bits(classic)[1].tolist() == [0]
    # CAN FD standard ID 0, DLC 0, no BRS, ESI 0: 22 bits + 3 stuff + 4 + 17 + 6 fixed stuff + 13.
    fd = _table([(0, 1, 0, FLAG_FD, b"")])
    assert frame_bits(fd)[0].tolist() == [65] and frame_bits(fd)[1].tolist() == [0]


def test_the_kernel_equals_the_bit_by_bit_reference_on_random_frames():
    frames = _random_frames(2000)
    nominal, fast = frame_bits(_table(frames))
    for index, (identifier, _, dlc, flags, data) in enumerate(frames):
        expected = reference_bits(identifier, dlc, flags, data)
        assert (int(nominal[index]), int(fast[index])) == expected, (index, identifier, dlc, flags, data)


def test_classic_frames_stay_inside_the_stuffing_bounds():
    rng = random.Random(3)
    for extended in (False, True):
        frames = []
        for length in range(9):
            for _ in range(60):
                frames.append((rng.getrandbits(29 if extended else 11), 1, length,
                               FLAG_EXTENDED if extended else 0, bytes(rng.getrandbits(8) for _ in range(length))))
        nominal, fast = frame_bits(_table(frames))
        base, stuffed = (67, 54) if extended else (47, 34)
        for index, (_, _, length, _, _) in enumerate(frames):
            low = base + 8 * length
            assert low <= nominal[index] <= low + (stuffed + 8 * length - 1) // 4
            assert fast[index] == 0


def test_an_error_frame_has_no_bits_and_a_remote_frame_no_data():
    table = _table([(0, 1, 0, FLAG_ERROR, b""), (0x123, 1, 8, FLAG_REMOTE, b""), (0x123, 1, 8, 0, bytes(8))])
    nominal, fast = frame_bits(table)
    assert nominal[0] == 0 and fast[0] == 0
    assert nominal[1] < nominal[2] and nominal[2] - nominal[1] >= 64 - 16


def test_brs_splits_a_fd_frame_between_the_two_bitrates():
    plain = _table([(0x55, 1, 15, FLAG_FD, bytes(64))])
    fast = _table([(0x55, 1, 15, FLAG_FD | FLAG_BRS, bytes(64))])
    plain_bits, plain_fast = frame_bits(plain)
    nominal, data = frame_bits(fast)
    assert plain_fast[0] == 0 and data[0] > 500 and nominal[0] < 60
    assert int(nominal[0] + data[0]) in range(int(plain_bits[0]) - 4, int(plain_bits[0]) + 5)


def test_bits_are_deterministic():
    table = _table(_random_frames(300, seed=2))
    first, second = frame_bits(table), frame_bits(table)
    assert all(np.array_equal(a, b) for a, b in zip(first, second))


# -- statistics ----------------------------------------------------------------------------------

def test_a_periodic_log_gives_the_expected_load_and_rates():
    bits = int(frame_bits(_table([(0x100, 1, 8, 0, bytes(range(8)))]))[0][0])
    frames = [(0x100, 1, 8, 0, bytes(range(8)), index * 10_000_000) for index in range(1001)]
    view = _view(_table(frames))
    (row,) = channel_statistics(view, {1: Bitrate(500_000)})
    assert row.channel == 1 and row.frames == 1001 and row.first_s == 0.0 and row.last_s == pytest.approx(10.0)
    assert row.rate_avg == pytest.approx(100.0) and row.rate_max == 100  # 1000 intervals in 10 s
    assert row.load_avg == pytest.approx(1000 * bits / 500_000 / 10.0 * 100.0, abs=1e-9)  # the last frame ends after the span
    assert row.load_max == pytest.approx(100 * bits / 500_000 * 100.0, abs=1e-6)
    assert row.note == "" and row.bitrate == Bitrate(500_000)


def _one_channel(times_ns, bitrate=500_000):
    frames = [(0x100, 1, 8, 0, bytes(range(8)), time) for time in times_ns]
    (row,) = channel_statistics(_view(_table(frames)), {1: Bitrate(bitrate)})
    return row


@pytest.mark.parametrize("times_ns", [
    [0, 250_000],                                    # two frames
    [0, 250_000, 500_000],                           # three frames 0.25 ms apart: dense but possible
    [index * 10_000_000 for index in range(51)],     # a 10 ms period over 0.5 s
    [index * 10_000_000 for index in range(301)],    # the same over 3 s
])
def test_averages_count_intervals_and_the_maxima_stay_above_them(times_ns):
    row = _one_channel(times_ns)
    span = (times_ns[-1] - times_ns[0]) / 1e9
    assert row.rate_avg == pytest.approx((len(times_ns) - 1) / span)
    assert 0 < row.load_avg <= 100.0  # a bus cannot be more than full
    assert row.load_max >= row.load_avg - 1e-9 and row.rate_max + 0.5 >= row.rate_avg


def test_a_channel_shorter_than_the_window_has_its_averages_as_maxima():
    row = _one_channel([0, 250_000, 500_000])
    assert row.rate_avg == pytest.approx(4000.0) and row.rate_max == 4000
    assert row.load_max == row.load_avg
    row = _one_channel([index * 500_000 for index in range(1001)])  # 1000 frames over 0.5 s
    assert row.rate_avg == pytest.approx(2000.0) and row.rate_max == 2000 and row.load_max == row.load_avg


def test_the_maxima_are_never_below_the_averages_even_for_a_bursty_channel():
    # Five frames at the start and five at the end of 1.5 s: no 1 s window holds more than five of them, yet the
    # mean rate over the whole span is 9 intervals in 1.5 s.
    burst = [index * 10_000_000 for index in range(5)] + [1_460_000_000 + index * 10_000_000 for index in range(5)]
    row = _one_channel(burst)
    assert row.rate_avg == pytest.approx(6.0) and row.rate_max >= 6
    assert row.load_max >= row.load_avg

    # A short last frame: the average counts the two long ones, the busiest window holds one long and the short one.
    frames = [(0x100, 1, 8, 0, bytes(8), 0), (0x100, 1, 8, 0, bytes(8), 1_000_000_000),
              (0x101, 1, 0, 0, b"", 1_500_000_000)]
    (row,) = channel_statistics(_view(_table(frames)), {1: Bitrate(500_000)})
    assert row.load_max >= row.load_avg > 0

    # The maximum is a whole number of frames, so it rounds the average up, never down.
    row = _one_channel([0, 714_285_715])
    assert row.rate_avg == pytest.approx(1.4) and row.rate_max == 2


def test_a_channel_without_an_interval_has_no_average():
    single = _one_channel([5_000_000])
    assert (single.rate_avg, single.load_avg, single.load_max) == (None, None, None) and single.rate_max == 1
    together = _one_channel([5_000_000, 5_000_000])  # two frames at one instant
    assert (together.rate_avg, together.load_avg, together.load_max) == (None, None, None) and together.rate_max == 2


def test_the_peak_window_finds_a_burst():
    quiet = [(0x100, 1, 8, 0, bytes(8), index * 100_000_000) for index in range(40)]
    burst = [(0x200, 1, 8, 0, bytes(8), 2_000_000_000 + index * 1_000_000) for index in range(200)]
    view = _view(_table(sorted(quiet + burst, key=lambda item: item[5])))
    (row,) = channel_statistics(view, {1: Bitrate(500_000)})
    assert row.rate_max >= 200
    assert row.load_max > row.load_avg * 3


def test_a_channel_without_a_bitrate_has_no_load_and_says_why():
    view = _view(_table([(0x100, 1, 8, 0, bytes(8)), (0x100, 2, 8, 0, bytes(8))]))
    rows = channel_statistics(view, {1: Bitrate(500_000)})
    assert [row.channel for row in rows] == [1, 2]
    assert rows[0].load_avg is not None or rows[0].frames < 2
    assert rows[1].load_avg is None and rows[1].load_max is None and rows[1].note == "no bitrate"
    assert rows[1].bitrate is None and rows[1].rate_avg is None


def test_can_fd_brs_frames_need_a_data_bitrate_for_a_load():
    frames = [(0x10, 1, 8, FLAG_FD | FLAG_BRS, bytes(8), index * 1_000_000) for index in range(5)]
    view = _view(_table(frames))
    (row,) = channel_statistics(view, {1: Bitrate(500_000)})
    assert row.load_avg is None and row.note == "no data bitrate for CAN FD BRS frames"
    (row,) = channel_statistics(view, {1: Bitrate(500_000, 2_000_000)})
    assert row.load_avg > 0 and row.note == "" and row.fd_frames == 5 and row.brs_frames == 5
    with pytest.raises(BusLoadError):
        bus_load_series(view, 1, Bitrate(500_000))


def test_counts_per_kind_and_the_trace_filter_does_not_apply():
    frames = [(0x1, 1, 0, FLAG_ERROR, b""), (0x2, 1, 4, FLAG_REMOTE, b""), (0x3, 1, 1, FLAG_FD, b"a"),
              (0x4, 1, 1, FLAG_FD | FLAG_BRS, b"a"), (0x5, 0, 0, 0, b"")]
    view = _view(_table(frames))
    rows = {row.channel: row for row in channel_statistics(view, {})}
    assert (rows[1].frames, rows[1].error_frames, rows[1].remote_frames, rows[1].fd_frames,
            rows[1].brs_frames) == (4, 1, 1, 2, 1)
    assert rows[0].frames == 1 and rows[0].note == "no bitrate"


def test_an_empty_view_has_no_rows():
    assert channel_statistics(_view(FrameTable.empty()), {1: Bitrate(500_000)}) == []


def test_frame_seconds_is_nan_without_a_bitrate():
    table = _table([(0x1, 1, 8, 0, bytes(8)), (0x1, 2, 8, 0, bytes(8))])
    seconds = frame_seconds(table, {1: Bitrate(250_000)})
    assert seconds[0] == pytest.approx(frame_bits(table)[0][0] / 250_000) and np.isnan(seconds[1])


def test_the_bus_load_series_area_is_the_bus_time():
    frames = _random_frames(600, seed=9)
    table = _table([(i, 1, d, f, p, index * 7_300_000) for index, (i, _, d, f, p) in enumerate(frames)])
    bitrate = Bitrate(500_000, 2_000_000)
    view = _view(table)
    seconds, percent = bus_load_series(view, 1, bitrate)
    total = float(np.nansum(frame_seconds(table, {1: bitrate})))
    assert float(np.sum(percent)) / 100.0 * 0.1 == pytest.approx(total, rel=1e-9)
    assert seconds[0] == 0.0 and seconds[1] == pytest.approx(0.1)
    assert len(seconds) == int(view.frames.time_ns[-1] // 100_000_000) + 1
    again = bus_load_series(view, 1, bitrate)
    assert np.array_equal(again[1], percent)


# -- bitrates ------------------------------------------------------------------------------------

def test_bitrates_outside_the_ranges_are_errors():
    for args in ((9_999,), (1_000_001,), (500_000, 9_999), (500_000, 15_000_001), (500_000, 250_000)):
        with pytest.raises(BitrateError):
            Bitrate(*args)
    assert Bitrate(500_000, 500_000).data == 500_000 and Bitrate(10_000).origin == "user"


def test_resolve_prefers_the_user_then_the_channel_dbc_then_the_dbc_for_all_channels():
    user = {1: Bitrate(1_000_000)}
    dbc = (
        DbcBitrate(0, "any.dbc", 250_000, None),
        DbcBitrate(2, "two.dbc", 500_000, 2_000_000),
        DbcBitrate(2, "later.dbc", 125_000, None),
        DbcBitrate(3, "bad.dbc", None, None, "Baudrate 5 is outside 10000-1000000 bit/s"),
    )
    resolved = resolve_bitrates([0, 1, 2, 3, 4], user, dbc)
    assert resolved[1] == Bitrate(1_000_000)
    assert resolved[2] == Bitrate(500_000, 2_000_000, "two.dbc")
    assert resolved[3] == Bitrate(250_000, None, "any.dbc") and resolved[4] == resolved[3]
    assert 0 not in resolved  # "no bus" is never guessed from a DBC for every channel
    assert resolve_bitrates([5], {}, ()) == {}


def test_a_dbc_value_that_does_not_fit_its_partner_is_skipped():
    dbc = (DbcBitrate(1, "odd.dbc", 500_000, 250_000), DbcBitrate(1, "ok.dbc", 500_000, 2_000_000))
    assert resolve_bitrates([1], {}, dbc)[1].origin == "ok.dbc"


def test_a_typed_nominal_rate_keeps_the_dbc_data_rate_unless_it_would_be_below_it():
    dbc = (DbcBitrate(1, "body.dbc", 500_000, 2_000_000),)
    assert resolve_bitrates([1], {1: Bitrate(1_000_000)}, dbc)[1] == Bitrate(1_000_000, 2_000_000)
    assert resolve_bitrates([1], {1: Bitrate(1_000_000, 4_000_000)}, dbc)[1] == Bitrate(1_000_000, 4_000_000)
    # The DBC's data rate would be below the typed nominal one: not combined.
    assert resolve_bitrates([1], {1: Bitrate(1_000_000)}, (DbcBitrate(1, "x.dbc", 250_000, 500_000),))[1] == \
        Bitrate(1_000_000)
    assert resolve_bitrates([0], {0: Bitrate(250_000)}, dbc)[0] == Bitrate(250_000)  # "no bus": never the DBC's
