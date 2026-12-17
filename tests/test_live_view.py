"""LiveView: growing it in steps gives what LogView gives for the final table."""

from __future__ import annotations

import time

import numpy as np
import pytest

from can_toolbox.canlog.busstats import frame_bits
from can_toolbox.canlog.database import DbcAssignment, LogDatabase
from can_toolbox.canlog.live_view import LiveView
from can_toolbox.canlog.reader import frames_from_messages
from can_toolbox.canlog.refs import SignalRef
from can_toolbox.canlog.signals import SignalSource, decode_window
from can_toolbox.canlog.table import FrameTable
from can_toolbox.canlog.view import FrameFilter, FrameQuery, LogView
from tests.golden_support import write_dbcs
from tests.test_canlog import _mixed_messages


class _Log:
    def __init__(self, frames: FrameTable) -> None:
        self.frames = frames
        self.warnings = ()


def _sorted(table: FrameTable) -> FrameTable:
    return table.take(np.argsort(table.time_ns, kind="stable"))


@pytest.fixture(scope="module")
def mixed() -> FrameTable:
    return _sorted(frames_from_messages(_mixed_messages(3000, seed=7)))


@pytest.fixture
def database(tmp_path):
    powertrain, body = write_dbcs(tmp_path)
    return LogDatabase.load([DbcAssignment(powertrain), DbcAssignment(body, 2)])


def _grow(table: FrameTable, steps: list[int]) -> list[FrameTable]:
    """Snapshots that are prefixes of ``table`` (views, as a LiveBuffer hands them out)."""
    snapshots = []
    for end in steps:
        end = min(end, len(table))
        snapshots.append(FrameTable(
            time_ns=table.time_ns[:end], arbitration_id=table.arbitration_id[:end], channel=table.channel[:end],
            dlc=table.dlc[:end], flags=table.flags[:end], offsets=table.offsets[: end + 1],
            payload=table.payload[: int(table.offsets[end])], start_time=table.start_time))
    return snapshots


def _live(table, database, steps=(1, 40, 41, 700, 1500, 3000), frame_filter=None):
    view = LiveView(database, table.start_time)
    if frame_filter is not None:
        view.apply(frame_filter)
    added = []
    for snapshot in _grow(table, list(steps) + [len(table)]):
        added.append(view.extend(snapshot))
    return view, added


def _same_stats(left, right):
    assert len(left) == len(right)
    for a, b in zip(left, right):
        assert (a.channel, a.key, a.name, a.count) == (b.channel, b.key, b.name, b.count)
        assert a.first_s == pytest.approx(b.first_s) and a.last_s == pytest.approx(b.last_s)
        for field in ("cycle_min_ms", "cycle_avg_ms", "cycle_max_ms"):
            x, y = getattr(a, field), getattr(b, field)
            assert (x is None) == (y is None)
            if x is not None:
                assert x == pytest.approx(y, rel=1e-9)


def _check_equal(live: LiveView, table: FrameTable, database, frame_filter=None):
    reference = LogView(_Log(table), database)
    if frame_filter is not None:
        reference.apply(frame_filter)
    assert np.array_equal(live.order, reference.order)
    assert np.array_equal(live.rows, reference.rows)
    assert np.array_equal(live.row_times, reference.row_times)
    assert np.array_equal(live.pair_values, reference.pair_values)
    assert np.array_equal(live.pair_codes, reference.pair_codes)
    assert live._names == reference._names
    assert live.origin_ns == reference.origin_ns
    _same_stats(live.statistics(), reference.statistics())
    # Fixed position: the newest frame of each channel and ID is what FixedIndex shows at the end of the log.
    pairs, latest = live.latest_rows()
    index = reference.fixed_index()
    expected, present = index.rows_at(int(table.time_ns[-1]))
    assert list(index.pairs) == list(pairs) and np.array_equal(expected[present], latest[present])
    # Bits per channel equal the one-pass kernel over the whole table.
    nominal, fast = frame_bits(table)
    for channel in np.unique(table.channel).tolist():
        here = table.channel == channel
        assert live.channel_bits[channel] == (int(nominal[here].sum()), int(fast[here].sum()))


def test_growing_in_steps_equals_the_log_view_of_the_final_table(mixed, database):
    live, added = _live(mixed, database)
    _check_equal(live, mixed, database)
    assert sum(len(rows) for rows in added) == len(mixed)
    assert np.array_equal(np.concatenate(added), np.arange(len(mixed)))


def test_a_filter_set_before_and_after_growth_gives_the_same_rows(mixed, database):
    wanted = FrameFilter(query=FrameQuery.parse("100-1FF"), channels=frozenset({1, 2}), include_errors=False)
    before, added = _live(mixed, database, frame_filter=wanted)
    _check_equal(before, mixed, database, wanted)
    assert np.array_equal(np.concatenate(added), before.rows)
    after, _ = _live(mixed, database)
    after.apply(wanted)
    _check_equal(after, mixed, database, wanted)
    after.apply(FrameFilter())
    _check_equal(after, mixed, database)


def test_a_filter_by_message_name_sees_names_of_frames_that_arrive_later(mixed, database):
    wanted = FrameFilter(query=FrameQuery.parse("Engine"))
    live, _ = _live(mixed, database, steps=(5, 60), frame_filter=wanted)
    _check_equal(live, mixed, database, wanted)


def _with_late_frames(table: FrameTable, positions) -> FrameTable:
    """``table`` where the frame at each position arrives after the next one (a late frame)."""
    order = np.arange(len(table))
    for position in positions:
        order[position], order[position + 1] = order[position + 1], order[position]
    return table.take(order)


def test_late_frames_keep_statistics_and_the_latest_frame_in_time_order(mixed, database):
    late = _with_late_frames(mixed, [39, 40, 698, 1499, 2000])  # around the step boundaries
    live, _ = _live(late, database)
    reference = LogView(_Log(late), database)
    _same_stats(live.statistics(), reference.statistics())
    pairs, latest = live.latest_rows()
    index = reference.fixed_index()
    expected, present = index.rows_at(int(late.time_ns.max()))
    assert list(index.pairs) == list(pairs)
    assert np.array_equal(late.time_ns[expected[present]], late.time_ns[latest[present]])  # the newest time stamp
    nominal, fast = frame_bits(late)
    assert sum(bits[0] for bits in live.channel_bits.values()) == int(nominal.sum())


def test_the_arrays_handed_out_are_never_written_again(mixed, database):
    live = LiveView(database, mixed.start_time)
    live.extend(_grow(mixed, [30])[0])
    codes, values = live.pair_codes, live.pair_values
    held = codes.copy()
    live.extend(_grow(mixed, [3000])[0])  # new messages appear: the codes are renumbered
    assert np.array_equal(codes, held) and codes.max() < len(values)
    live.apply(FrameFilter(query=FrameQuery.parse("100-1FF")))
    rows, times = live.rows, live.row_times
    kept = (rows.copy(), times.copy())
    live.apply(FrameFilter(query=FrameQuery.parse("200-2FF")))
    assert np.array_equal(rows, kept[0]) and np.array_equal(times, kept[1])


def test_a_signal_condition_cannot_be_applied_to_a_running_capture(mixed, database):
    live, _ = _live(mixed, database, steps=(10,))
    with pytest.raises(ValueError, match="finished log"):
        live.apply(FrameFilter(condition="x > 1", frames=np.ones(len(mixed), np.bool_)))


def test_a_new_message_renumbers_the_codes_once_and_keeps_old_rows(mixed, database):
    live = LiveView(database, mixed.start_time)
    seen = set()
    for snapshot in _grow(mixed, [30, 31, 32, 500, 3000]):
        live.extend(snapshot)
        seen = set(live.pair_values.tolist())
        assert np.array_equal(live.pair_values[live.pair_codes], live._pairs)  # codes stay consistent
    assert len(seen) > 3


def test_the_snapshot_may_not_shrink(mixed, database):
    live, _ = _live(mixed, database, steps=(100,))
    with pytest.raises(ValueError, match="only grows"):
        live.extend(_grow(mixed, [50])[0])
    assert len(live.extend(_grow(mixed, [len(mixed)])[0])) == 0  # the same snapshot again adds nothing


def test_an_empty_view_answers_everything(database):
    live = LiveView(database)
    assert live.statistics() == [] and len(live.rows) == 0 and live.origin_ns == 0
    assert live.latest_rows()[0].size == 0 and live.channel_bits == {}


def test_decode_window_equals_the_series_restricted_to_the_window(tmp_path):
    from tests.golden_support import make_periodic

    log, database = make_periodic(tmp_path)
    table = _sorted(log.frames)
    live, _ = _live(table, database, steps=(100, 150))
    refs = [SignalRef(1, 0x100, "Engine", "Rpm")]
    full = SignalSource(LogView(_Log(table), database)).series(refs[0])
    low, high = 0.6, 1.2
    start = int(table.time_ns[0])
    window = decode_window(live, refs, start + int(low * 1e9), start + int(high * 1e9))[refs[0]]
    inside = (full.time >= low) & (full.time <= high)
    assert np.allclose(window.time, full.time[inside]) and np.allclose(window.values, full.values[inside])
    assert window.unit == full.unit
    assert decode_window(live, [SignalRef(1, 0x999, "Nope", "x")], 0, 10**12) == {}


def test_decode_window_with_late_frames_keeps_only_frames_in_the_window(tmp_path):
    from tests.golden_support import make_periodic

    log, database = make_periodic(tmp_path)
    table = _with_late_frames(_sorted(log.frames), [60, 61, 120])
    live, _ = _live(table, database, steps=(100,))
    ref = SignalRef(1, 0x100, "Engine", "Rpm")
    low, high = int(table.time_ns[0]) + 600_000_000, int(table.time_ns[0]) + 1_200_000_000
    window = decode_window(live, [ref], low, high)[ref]
    expected = (table.time_ns >= low) & (table.time_ns <= high) & (table.arbitration_id == 0x100) & (table.channel == 1)
    assert len(window.time) == int(expected.sum())


def test_one_tick_costs_the_new_frames_not_the_capture(database):
    count = 400_000
    rng = np.random.default_rng(1)
    ids = rng.integers(0x100, 0x140, count).astype(np.uint32)
    table = FrameTable(
        time_ns=np.arange(count, dtype=np.int64) * 1000, arbitration_id=ids, channel=np.ones(count, np.uint16),
        dlc=np.full(count, 8, np.uint8), flags=np.zeros(count, np.uint8),
        offsets=np.arange(count + 1, dtype=np.int64) * 8, payload=np.zeros(count * 8, np.uint8),
        start_time=1.0)
    live = LiveView(database, 1.0)
    big, small = _grow(table, [count - 1000, count])
    live.extend(big)
    live.extend(small)  # warm up the compiled kernels on the same shapes
    live2 = LiveView(database, 1.0)
    live2.extend(_grow(table, [count - 1000])[0])
    started = time.perf_counter()
    live2.extend(small)
    assert time.perf_counter() - started < 0.25
    assert len(live.rows) == count


def test_decode_window_costs_the_window_not_the_capture(tmp_path):
    from tests.golden_support import make_periodic

    log, database = make_periodic(tmp_path)
    small = _sorted(log.frames)
    repeats = 4000
    count = len(small) * repeats
    shift = int(small.time_ns[-1]) + 1_000_000
    table = FrameTable(
        time_ns=(np.tile(small.time_ns, repeats) + np.repeat(np.arange(repeats, dtype=np.int64) * shift, len(small))),
        arbitration_id=np.tile(small.arbitration_id, repeats), channel=np.tile(small.channel, repeats),
        dlc=np.tile(small.dlc, repeats), flags=np.tile(small.flags, repeats),
        offsets=np.concatenate(([0], np.cumsum(np.tile(small.lengths(), repeats)))).astype(np.int64),
        payload=np.tile(small.payload, repeats), start_time=small.start_time)
    assert len(table) == count
    live = LiveView(database, table.start_time)
    live.extend(table)
    ref = SignalRef(1, 0x100, "Engine", "Rpm")
    decode_window(live, [ref], 0, 10**9)  # warm up
    end = int(table.time_ns[-1])
    started = time.perf_counter()
    decode_window(live, [ref], end - 50_000_000, end)
    assert time.perf_counter() - started < 0.05


def test_channel_statistics_of_a_growing_view_match_the_finished_log(mixed, database):
    from can_toolbox.canlog.bitrate import Bitrate
    from can_toolbox.canlog.busstats import channel_statistics
    from can_toolbox.canlog.live_signals import live_channel_statistics

    channels = np.unique(mixed.channel).tolist()
    bitrates = {channel: Bitrate(500_000, 2_000_000) for channel in channels if channel}
    live, _ = _live(mixed, database)
    expected = {row.channel: row for row in channel_statistics(LogView(_Log(mixed), database), bitrates)}
    rows = live_channel_statistics(live, bitrates, {1: 42.0})
    assert [row.channel for row in rows] == sorted(expected)
    for row in rows:
        want = expected[row.channel]
        assert (row.frames, row.error_frames, row.remote_frames, row.fd_frames, row.brs_frames) == (
            want.frames, want.error_frames, want.remote_frames, want.fd_frames, want.brs_frames)
        assert row.first_s == pytest.approx(want.first_s) and row.last_s == pytest.approx(want.last_s)
        assert row.note == want.note
        if want.load_avg is None:
            assert row.load_avg is None
        else:
            assert row.load_avg == pytest.approx(want.load_avg, rel=1e-9)
        assert row.rate_avg == pytest.approx(want.rate_avg) if want.rate_avg else row.rate_avg is None
    assert next(row for row in rows if row.channel == 1).load_max == 42.0
    assert all(row.load_max is None for row in rows if row.channel != 1)


def test_a_filter_by_signal_name_sees_signals_of_messages_that_arrive_later(mixed, database):
    log = LogView(_Log(mixed), database)
    signal = next(names[0] for names in log._signal_names.values() if names)
    wanted = FrameFilter(query=FrameQuery.parse(signal))
    expected = log.apply(wanted) or log.rows
    live, _ = _live(mixed, database, steps=(5, 60), frame_filter=wanted)
    assert 0 < len(live.rows) < len(mixed)
    assert np.array_equal(live.rows, expected)
    after, _ = _live(mixed, database, steps=(5, 60))
    after.apply(wanted)  # the same filter set after the growth (the re-filter path)
    assert np.array_equal(after.rows, expected)
