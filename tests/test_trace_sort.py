"""The trace sort: every column against a plain Python sort, stability, subsets and the click state machine."""

from __future__ import annotations

import os
import random
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import can
import numpy as np
import pytest

from can_toolbox.canlog import trace_sort
from can_toolbox.canlog.reader import frames_from_messages
from can_toolbox.canlog.table import FLAG_ERROR, FLAG_EXTENDED, FLAG_RX
from can_toolbox.canlog.trace_sort import (
    CHANNEL,
    DATA,
    DIRECTION,
    DLC,
    ID,
    NAME,
    SOURCE,
    TIME,
    TYPE,
    TraceSort,
    sort_positions,
)
from can_toolbox.canlog.view import LogView, frame_type

_NAMES = {0x100: "alpha", 0x101: "Beta", 0x102: "beta", 0x103: "Alpha", 0x200: "", 0x18FF0001: "ext"}
_SHORT = [b"", b"\x01", b"\x01\x02", b"\x01\x02\x03", b"\x02", b"\xff", b"\x01\x02\x03\x04\x05\x06\x07\x08",
          b"\x01\x02\x03\x04\x05\x06\x07\x07", b"\x00"]
_LONG = [bytes(range(12)), bytes(range(12)) + b"\x00", bytes(range(20)), bytes(range(64)), bytes(range(63)) + b"\x00"]
_SOURCE_NAMES = ["b.blf", "a.blf", "C.blf"]


class _Database:
    """Names by message key, the way ``LogDatabase.message_name`` answers."""

    def __bool__(self) -> bool:
        return True

    def message_name(self, key: int, channel: int) -> str:
        return _NAMES.get(key & 0x1FFFFFFF, "")

    def signal_names(self, key: int, channel: int) -> tuple[str, ...]:
        return ()


def _messages(count: int = 90, seed: int = 5) -> list[can.Message]:
    rng = random.Random(seed)
    messages = []
    for index in range(count):
        kind = rng.choice(("data", "data", "data", "fd", "remote", "error"))
        extended = rng.random() < 0.3
        identifier = 0x18FF0001 if extended else rng.choice([0x100, 0x101, 0x102, 0x103, 0x200, 0x7FF])
        common = dict(timestamp=1000.0 + rng.choice((0.0, 0.001, 0.002, 0.003, 0.004)) + index // 30,
                      channel=rng.choice((0, 1, 1, 2)), is_rx=rng.random() < 0.6)
        if kind == "error":
            messages.append(can.Message(is_error_frame=True, is_extended_id=False, **common))
        elif kind == "remote":
            messages.append(can.Message(arbitration_id=identifier, is_extended_id=extended, is_remote_frame=True,
                                        dlc=rng.randrange(9), **common))
        elif kind == "fd":
            messages.append(can.Message(arbitration_id=identifier, is_extended_id=extended, is_fd=True,
                                        bitrate_switch=rng.random() < 0.5, data=rng.choice(_LONG), **common))
        else:
            messages.append(can.Message(arbitration_id=identifier, is_extended_id=extended,
                                        data=rng.choice(_SHORT), **common))
    return messages


def _view(with_sources: bool = True) -> LogView:
    table = frames_from_messages(_messages())
    source = np.random.default_rng(3).integers(0, 3, len(table)).astype(np.int16) if with_sources else None
    log = SimpleNamespace(frames=table, warnings=(), source=source, members=(0, 1, 2) if with_sources else ())
    return LogView(log, _Database())


def _key(view: LogView, row: int, column: int):
    frames = view.frames
    flags = int(frames.flags[row])
    if column == TIME:
        return int(frames.time_ns[row])
    if column == CHANNEL:
        return int(frames.channel[row])
    if column == ID:
        return -1 if flags & FLAG_ERROR else int(frames.arbitration_id[row]) * 2 + bool(flags & FLAG_EXTENDED)
    if column == NAME:
        text = "Error Frame" if flags & FLAG_ERROR else view.message_name(row)
        return text.casefold(), text
    if column == DIRECTION:
        return 0 if flags & FLAG_RX else 1
    if column == TYPE:
        return frame_type(flags)
    if column == DLC:
        return int(frames.dlc[row])
    if column == DATA:
        return frames.data(row)
    index = view.source_of(row)
    return _SOURCE_NAMES[index] if 0 <= index < len(_SOURCE_NAMES) else ""


def _expected(view: LogView, rows: np.ndarray, column: int, descending: bool) -> list[int]:
    # Python's sort is stable also with reverse=True: equal keys keep their order.
    return sorted(range(len(rows)), key=lambda position: _key(view, int(rows[position]), column),
                  reverse=descending)


@pytest.mark.parametrize("descending", [False, True])
@pytest.mark.parametrize("column", [TIME, CHANNEL, ID, NAME, DIRECTION, TYPE, DLC, DATA, SOURCE])
def test_every_column_sorts_like_a_python_sort_of_its_cells(column, descending):
    view = _view()
    rows = view.rows
    sort = TraceSort(column, descending)
    got = sort_positions(view, rows, sort, _SOURCE_NAMES)
    assert got.dtype == np.int64
    assert got.tolist() == (list(range(len(rows))) if sort.natural else _expected(view, rows, column, descending))


@pytest.mark.parametrize("descending", [False, True])
@pytest.mark.parametrize("column", [CHANNEL, ID, NAME, TYPE, DATA, SOURCE, TIME])
def test_a_filtered_subset_in_any_order_sorts_by_its_own_positions(column, descending):
    view = _view()
    rng = np.random.default_rng(11)
    rows = np.sort(rng.choice(view.order, size=len(view.order) // 2, replace=False))
    rows = rows[rng.permutation(len(rows))]  # not time ordered: the permutation is of these positions
    sort = TraceSort(column, descending)
    got = sort_positions(view, rows, sort, _SOURCE_NAMES)
    assert got.tolist() == (list(range(len(rows))) if sort.natural else _expected(view, rows, column, descending))


@pytest.mark.parametrize("descending", [False, True])
@pytest.mark.parametrize("column", [TIME, DIRECTION, TYPE, DLC, DATA, SOURCE])
def test_rows_without_a_frame_at_the_cursor_rank_as_empty_cells(column, descending):
    if column == TIME and not descending:
        pytest.skip("Time ascending is the natural order: the identity")
    view = _view()
    rows = view.rows[:20]
    present = np.ones(len(rows), bool)
    present[[2, 5, 6, 13]] = False
    got = sort_positions(view, rows, TraceSort(column, descending), _SOURCE_NAMES, present).tolist()
    assert sorted(got) == list(range(len(rows)))
    blank = [position for position in got if not present[position]]
    assert blank == [2, 5, 6, 13]  # stable among themselves
    first = [not present[position] for position in got]
    assert first == sorted(first, reverse=not descending)  # empty cells first ascending, last descending
    shown = [position for position in got if present[position]]
    keep = np.flatnonzero(present)
    expected = sort_positions(view, rows[keep], TraceSort(column, descending), _SOURCE_NAMES)
    assert shown == keep[expected].tolist()


def test_the_fixture_has_the_cases_the_columns_must_handle():
    view = _view()
    frames = view.frames
    assert (frames.flags & FLAG_ERROR).any() and (frames.lengths() >= 12).any() and (frames.lengths() == 0).any()
    assert len(set(frames.time_ns.tolist())) < len(frames)  # equal time stamps
    assert set(frames.channel.tolist()) >= {1, 2, 3}
    assert {view.message_name(int(row)) for row in view.order} >= {"alpha", "Alpha", "beta", "Beta", ""}


def test_data_orders_by_byte_value_and_a_prefix_comes_first():
    messages = [can.Message(timestamp=1.0 + index, arbitration_id=0x100, is_extended_id=False, data=data)
                for index, data in enumerate([b"\x01\x02", b"\x01", b"\x00\xff", b"", b"\x01\x02\x00", b"\x01"])]
    view = LogView(SimpleNamespace(frames=frames_from_messages(messages), warnings=(), source=None, members=()))
    rows = view.rows
    up = sort_positions(view, rows, TraceSort(DATA), ())
    assert [view.frames.data(int(rows[p])) for p in up] == sorted(view.frames.data(int(r)) for r in rows)
    # The two equal b"\x01" frames keep their order both ways.
    assert [p for p in up if p in (1, 5)] == [1, 5]
    down = sort_positions(view, rows, TraceSort(DATA, True), ())
    assert [p for p in down if p in (1, 5)] == [1, 5]


def test_a_view_without_sources_keeps_the_order_and_a_missing_name_is_an_empty_cell():
    view = _view(with_sources=False)
    assert sort_positions(view, view.rows, TraceSort(SOURCE, True), ["x"]).tolist() == list(range(len(view.rows)))
    view = _view()
    # Source 2 has no name: its cells are empty and sort before "a.blf".
    got = sort_positions(view, view.rows, TraceSort(SOURCE), ["b.blf", "a.blf"])
    cells = [["b.blf", "a.blf"][view.source_of(int(view.rows[p]))] if view.source_of(int(view.rows[p])) < 2 else ""
             for p in got]
    assert cells == sorted(cells)


def test_empty_and_single_row_inputs_and_unknown_columns():
    view = _view()
    assert sort_positions(view, np.zeros(0, np.int64), TraceSort(CHANNEL), ()).tolist() == []
    assert sort_positions(view, view.rows[:1], TraceSort(DATA, True), ()).tolist() == [0]
    for column in (-1, 9, 99):
        with pytest.raises(ValueError):
            sort_positions(view, view.rows, TraceSort(column), ())


def test_natural_is_the_identity_and_only_time_ascending_is_natural():
    view = _view()
    assert TraceSort().natural and not TraceSort(TIME, True).natural and not TraceSort(CHANNEL).natural
    assert sort_positions(view, view.rows, TraceSort(), ()).tolist() == list(range(len(view.rows)))


@pytest.mark.parametrize(("start", "column", "expected"), [
    (TraceSort(), TIME, TraceSort(TIME, True)),
    (TraceSort(TIME, True), TIME, TraceSort()),
    (TraceSort(), CHANNEL, TraceSort(CHANNEL)),
    (TraceSort(CHANNEL), CHANNEL, TraceSort(CHANNEL, True)),
    (TraceSort(CHANNEL, True), CHANNEL, TraceSort(CHANNEL)),
    (TraceSort(CHANNEL, True), ID, TraceSort(ID)),
    (TraceSort(CHANNEL), TIME, TraceSort()),
    (TraceSort(CHANNEL, True), TIME, TraceSort()),
    (TraceSort(TIME, True), DATA, TraceSort(DATA)),
])
def test_a_header_click_moves_through_the_states(start, column, expected):
    assert start.clicked(column) == expected


def test_importing_the_module_loads_neither_numba_nor_qt():
    root = Path(__file__).resolve().parents[1] / "src"
    code = ("import sys, can_toolbox.canlog.trace_sort;"
            "print(','.join(sorted(n for n in ('numba', 'PySide6', 'can', 'asammdf') if n in sys.modules)))")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120,
                            env={**os.environ, "PYTHONPATH": str(root)})
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == ""


def test_warm_up_compiles_the_data_kernel(monkeypatch):
    from can_toolbox.canlog import warm_up

    calls = []
    original = trace_sort._data_kernel()

    def spy():
        calls.append(1)
        return original

    monkeypatch.setattr(trace_sort, "_data_kernel", spy)
    warm_up()
    assert calls
