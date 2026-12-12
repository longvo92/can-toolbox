"""LiveSignalSource decodes only what a capture added: the result equals a full decode of the window."""

from __future__ import annotations

import numpy as np
import pytest

from can_toolbox.canlog.database import DbcAssignment, LogDatabase
from can_toolbox.canlog.decode import MessageCodec
from can_toolbox.canlog.live_signals import LiveSignalSource
from can_toolbox.canlog.live_view import LiveView
from can_toolbox.canlog.refs import AUTO_CHANNEL, SignalRef
from can_toolbox.canlog.signals import decode_window
from can_toolbox.canlog.table import FLAG_RX, FrameTable

_DBC = """VERSION ""
NS_ :
BS_:
BU_: ECU
BO_ 256 Mux: 8 ECU
 SG_ Sel M : 0|8@1+ (1,0) [0|255] "" ECU
 SG_ Always : 8|8@1+ (1,0) [0|255] "" ECU
 SG_ A m0 : 16|8@1+ (1,0) [0|255] "" ECU
 SG_ B m1 : 16|16@1+ (1,0) [0|65535] "" ECU
BO_ 512 Plain: 4 ECU
 SG_ Value : 0|16@1+ (0.5,0) [0|32767] "V" ECU
"""

WINDOW_NS = 2 * 10**9
REFS = (
    SignalRef(1, 0x100, "Mux", "Always"),
    SignalRef(1, 0x100, "Mux", "A"),
    SignalRef(1, 0x100, "Mux", "B"),
    SignalRef(AUTO_CHANNEL, 0x200, "Plain", "Value"),  # follows: CAN 2 first, CAN 1 later
    SignalRef(2, 0x200, "Plain", "Value"),
    SignalRef(1, 0x300, "Nothing", "Here"),
)


def _table(frames: int = 3000, seed: int = 3) -> FrameTable:
    """CAN 1 and CAN 2 traffic, ~150 frames a second, in time order: Mux on CAN 1, Plain on CAN 2 and, from the
    middle on, on CAN 1 too; some frames are too short for their message."""
    rng = np.random.default_rng(seed)
    times = np.cumsum(rng.integers(3_000_000, 10_000_000, frames)).astype(np.int64)
    pick = rng.integers(0, 3, frames)
    ids = np.where(pick == 0, 0x100, 0x200).astype(np.uint32)
    channel = np.where(pick == 1, 2, 1).astype(np.uint16)
    channel[(ids == 0x200) & (channel == 1) & (np.arange(frames) < frames // 2)] = 2
    dlc = np.full(frames, 8, np.uint8)
    dlc[rng.random(frames) < 0.02] = 2
    payload = rng.integers(0, 256, int(dlc.sum()), dtype=np.uint8)
    offsets = np.concatenate(([0], np.cumsum(dlc, dtype=np.int64)))
    selectors = offsets[:-1][(ids == 0x100) & (dlc > 2)]
    payload[selectors] = rng.integers(0, 3, len(selectors))  # 2 is not a multiplexer id: no signal of the frame
    return FrameTable(times, ids, channel, dlc, np.full(frames, FLAG_RX, np.uint8), offsets, payload)


def _late(table: FrameTable, moves) -> FrameTable:
    """``table`` with each frame at ``position`` arriving ``by`` frames later."""
    order = list(range(len(table)))
    for position, by in moves:
        frame = order.pop(position)
        order.insert(position + by, frame)
    return table.take(np.asarray(order, np.int64))


def _snapshot(table: FrameTable, end: int) -> FrameTable:
    return FrameTable(table.time_ns[:end], table.arbitration_id[:end], table.channel[:end], table.dlc[:end],
                      table.flags[:end], table.offsets[: end + 1], table.payload[: int(table.offsets[end])])


@pytest.fixture
def database(tmp_path):
    path = tmp_path / "live.dbc"
    path.write_text(_DBC, encoding="ascii")
    return LogDatabase.load([DbcAssignment(path)])


def _full(source: LiveSignalSource, refs) -> dict:
    """The series a full decode of the newest window gives."""
    end = source.newest_ns()
    seen = source._seen_channels()
    channels = {ref: source.channels_of(ref, seen) for ref in refs if ref.follows}
    return decode_window(source.view, refs, end - source.window_ns, end, channels)


def _check(source: LiveSignalSource) -> None:
    got = source.series_for(REFS)
    expected = _full(source, REFS)
    assert set(expected) <= set(got)
    for ref, series in got.items():
        if ref not in expected:
            assert not len(series.time), ref
            continue
        reference = expected[ref]
        assert np.array_equal(series.time, reference.time), ref
        assert np.array_equal(series.values, reference.values), ref
        assert series.period == reference.period, ref
        assert np.array_equal(series.gaps(), reference.gaps()), ref
        assert (series.channel, series.other_channels) == (reference.channel, reference.other_channels), ref


@pytest.mark.parametrize("moves", [
    (),
    ((99, 1), (100, 3), (1199, 40), (1200, 1), (1499, 500), (1700, 900), (2400, 599)),
], ids=["in order", "late frames"])
def test_growing_in_steps_equals_a_full_decode_of_the_window(database, moves):
    table = _late(_table(), moves)
    view = LiveView(database)
    source = LiveSignalSource(view, window_ns=WINDOW_NS)
    assert int(table.time_ns.max()) > 4 * WINDOW_NS  # the window is much shorter than the capture
    # Uneven steps, some of them empty, some with a late frame as the newest one.
    ends = sorted({1, 2, 90, 100, 101, 104, *range(150, len(table), 67), 1200, 1201, 1500, 2000, 2401, len(table)})
    for end in ends:
        view.extend(_snapshot(table, end))
        _check(source)
    _check(source)  # nothing new
    following = source.series_for(REFS)[REFS[3]]
    assert following.channel == 1 and following.other_channels == (2,)  # the channel changed on the way


def test_a_changed_dbc_decodes_the_window_again(database, tmp_path):
    table = _table()
    view = LiveView(database)
    source = LiveSignalSource(view, window_ns=WINDOW_NS)
    view.extend(_snapshot(table, 1000))
    _check(source)
    other = tmp_path / "other.dbc"
    other.write_text(_DBC.replace("(0.5,0)", "(2,1)"), encoding="ascii")
    view.database = LogDatabase.load([DbcAssignment(other)])
    view.extend(_snapshot(table, 1100))
    _check(source)


def test_only_the_new_frames_are_decoded(database, monkeypatch):
    table = _table()
    view = LiveView(database)
    source = LiveSignalSource(view, window_ns=WINDOW_NS)
    handed = []
    real = MessageCodec.decode

    def decode(codec, frames, rows, names=None):
        handed.append(len(rows))
        return real(codec, frames, rows, names)

    monkeypatch.setattr(MessageCodec, "decode", decode)
    refs = [REFS[0], REFS[4]]  # Mux on CAN 1 and Plain on CAN 2
    view.extend(_snapshot(table, 2000))
    source.series_for(refs)
    assert sum(handed) > 100  # the first decode is the whole window
    handed.clear()
    view.extend(_snapshot(table, 2100))
    source.series_for(refs)
    new = slice(2000, 2100)
    wanted = ((table.arbitration_id[new] == 0x100) & (table.channel[new] == 1)) | (
        (table.arbitration_id[new] == 0x200) & (table.channel[new] == 2))
    assert sum(handed) == int(wanted.sum())
    handed.clear()
    source.series_for(refs)  # nothing new
    assert sum(handed) == 0


def test_what_left_the_window_is_dropped(database):
    table = _table()
    view = LiveView(database)
    source = LiveSignalSource(view, window_ns=WINDOW_NS)
    biggest = 0
    for end in range(100, len(table) + 1, 100):
        view.extend(_snapshot(table, end))
        source.series_for(REFS)
        held = sum(len(rows) for entry in source._cache.values() for rows, _values in entry.signals.values())
        biggest = max(biggest, held)
    in_window = int(np.count_nonzero(table.time_ns >= table.time_ns[-1] - WINDOW_NS))
    assert 0 < biggest <= 3 * in_window  # three signals at most per frame


def test_a_message_nobody_asks_for_is_dropped_once_it_left_the_window(database):
    table = _table()
    view = LiveView(database)
    source = LiveSignalSource(view, window_ns=WINDOW_NS)
    view.extend(_snapshot(table, 500))
    source.series_for(REFS)
    assert (0x200, 2) in source._cache
    view.extend(_snapshot(table, len(table)))
    source.series_for([REFS[0]])
    assert set(source._cache) == {(0x100, 1)}
