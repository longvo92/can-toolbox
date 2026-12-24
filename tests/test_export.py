"""Cutting and exporting logs: every format reads back with the frames that were selected."""

from __future__ import annotations

import csv

import can
import numpy as np
import pytest
from scipy.io import loadmat

from can_toolbox.canlog import open_log
from can_toolbox.canlog.blf import ReadCancelled, read_blf
from can_toolbox.canlog.blf_writer import write_blf
from can_toolbox.canlog.export import (
    ExportRequest,
    cut_table,
    export_log,
    frame_fields,
    select_rows,
)
from can_toolbox.canlog.table import FLAG_ERROR, FLAG_FD, FLAG_RX, FrameTable
from can_toolbox.canlog.view import FrameFilter, FrameQuery, LogView
from tests import blf_factory as bf
from tests.test_canlog import _mixed_messages, assert_matches_python_can


@pytest.fixture
def source(tmp_path):
    path = tmp_path / "source.blf"
    with can.BLFWriter(path) as writer:
        for message in _mixed_messages(2500, seed=21):
            writer.on_message_received(message)
    return path


def _same_frames(left: FrameTable, right: FrameTable) -> None:
    assert len(left) == len(right)
    for column in ("arbitration_id", "channel", "dlc", "flags", "offsets", "payload"):
        assert np.array_equal(getattr(left, column), getattr(right, column)), column


def test_blf_writer_round_trip_is_exact(source, tmp_path):
    table, _ = read_blf(source)
    target = tmp_path / "copy.blf"
    assert write_blf(target, table) == len(table)
    copy, info = read_blf(target)
    _same_frames(copy, table)
    # Relative times are exact to the nanosecond; absolute times keep the header start.
    assert np.array_equal(copy.time_ns - copy.time_ns[0], table.time_ns - table.time_ns[0])
    assert np.allclose(copy.timestamps(), table.timestamps(), atol=1e-6, rtol=0)
    assert info.skipped_objects == {}
    with can.BLFReader(str(target)) as reader:
        assert_matches_python_can(copy, list(reader))


def test_blf_writer_keeps_sub_millisecond_start_and_unknown_wall_clock(tmp_path):
    messages = [can.Message(timestamp=1_700_000_000.0004567 + i * 0.001, arbitration_id=i, is_extended_id=False,
                            data=bytes([i])) for i in range(5)]
    from can_toolbox.canlog.reader import frames_from_messages

    table = frames_from_messages(messages)
    copy, _ = read_blf(write_blf(tmp_path / "start.blf", table) and tmp_path / "start.blf")
    assert np.allclose(copy.timestamps(), table.timestamps(), atol=1e-6, rtol=0)
    no_clock = FrameTable(table.time_ns, table.arbitration_id, table.channel, table.dlc, table.flags, table.offsets,
                          table.payload, 0.0)
    write_blf(tmp_path / "plain.blf", no_clock)
    plain, info = read_blf(tmp_path / "plain.blf")
    assert info.start_time == 0.0 and np.array_equal(plain.time_ns, no_clock.time_ns)


def test_cut_by_time_filter_and_rebase(source):
    view = LogView(open_log(source))
    view.apply(FrameFilter(FrameQuery.parse("0-7FF")))
    total = (int(view.frames.time_ns.max()) - view.origin_ns) / 1e9
    request = ExportRequest(start_s=total * 0.25, end_s=total * 0.75)
    rows = select_rows(view, request)
    seconds = (view.frames.time_ns[rows] - view.origin_ns) / 1e9
    assert len(rows) and seconds.min() >= total * 0.25 and seconds.max() <= total * 0.75
    assert np.all(np.diff(view.frames.time_ns[rows]) >= 0)
    filtered = select_rows(view, ExportRequest(start_s=total * 0.25, end_s=total * 0.75, filtered=True))
    assert 0 < len(filtered) < len(rows)
    assert set(filtered.tolist()) <= set(rows.tolist())

    cut = cut_table(view, ExportRequest(rebase=True))
    original = view.frames.take(view.order)
    assert np.array_equal(cut.channel, original.channel)
    assert cut.time_ns[0] == 0
    assert np.allclose(cut.timestamps(), original.timestamps(), atol=1e-6, rtol=0)


@pytest.mark.parametrize("fmt", ["blf", "asc", "mf4"])
def test_log_formats_read_back(source, tmp_path, fmt):
    view = LogView(open_log(source))
    request = ExportRequest(start_s=0.5, end_s=None)
    expected = cut_table(view, request)
    result = export_log(view, request, tmp_path / f"cut.{fmt}")
    assert result.frames == len(expected) and result.path.is_file()
    back = open_log(result.path).frames
    if fmt == "blf":
        _same_frames(back, expected)
        assert np.allclose(back.timestamps(), expected.timestamps(), atol=1e-6, rtol=0)
        return

    # ASC and MF4 store no ID (ASC no data) for error frames, MF4 groups frame types (frames
    # sharing a timestamp may come back in another order) and ASC keeps its start
    # time to the millisecond: compare times relative to the first frame.
    def frames(table):
        times = table.timestamps() - table.timestamps().min()
        return sorted(
            (int(table.channel[i]), 0 if table.flags[i] & FLAG_ERROR else int(table.arbitration_id[i]),
             b"" if table.flags[i] & FLAG_ERROR else table.data(i),
             bool(table.flags[i] & FLAG_FD), bool(table.flags[i] & FLAG_RX), float(times[i]))
            for i in range(len(table))
        )

    got, want = frames(back), frames(expected)
    assert [item[:-1] for item in got] == [item[:-1] for item in want]
    # ASC stores microseconds.
    assert np.allclose([item[-1] for item in got], [item[-1] for item in want], atol=2e-6, rtol=0)


def test_csv_and_mat_exports(source, tmp_path):
    view = LogView(open_log(source))
    request = ExportRequest(end_s=0.2)
    expected = cut_table(view, request)
    csv_path = export_log(view, request, tmp_path / "cut.csv").path
    with open(csv_path, newline="", encoding="utf-8") as stream:
        rows = list(csv.reader(stream))
    assert rows[0] == ["Time", "Timestamp", "Channel", "ID", "Extended", "Dir", "Type", "DLC", "Length", "Data"]
    assert len(rows) == len(expected) + 1 and rows[1][0] == "0.000000000"
    assert rows[1][9] == expected.data(0).hex(" ").upper()
    mat = loadmat(export_log(view, request, tmp_path / "cut.mat").path, simplify_cells=True)["Frames"]
    for name, values in frame_fields(expected).items():
        assert np.array_equal(np.asarray(mat[name]).reshape(np.shape(values)), values), name


def test_errors_cancel_and_skipped_object_warning(tmp_path, source):
    view = LogView(open_log(source))
    with pytest.raises(ValueError, match="No frames"):
        export_log(view, ExportRequest(start_s=1e9), tmp_path / "none.blf")
    with pytest.raises(ValueError, match="Unsupported"):
        export_log(view, ExportRequest(), tmp_path / "out.txt")
    target = tmp_path / "cancelled.blf"
    with pytest.raises(ReadCancelled):
        export_log(view, ExportRequest(), target, cancel=lambda: True)
    assert not target.exists() and not list(tmp_path.glob("cancelled*"))

    marked = bf.write_blf(tmp_path / "marked.blf", [
        bf.obj(1, bf.can_message(1, 0x10, b"\x01"), 1000),
        bf.obj(96, b"\0" * 40, 2000),
    ])
    result = export_log(LogView(open_log(marked)), ExportRequest(), tmp_path / "marked_cut.blf")
    assert result.warnings == ("Not exported: 1 global marker",)


_CHANNEL_DBC = '''VERSION ""
NS_ :
BS_:
BU_: ECU
BO_ 256 Shared: 2 ECU
 SG_ Value : 0|16@1+ ({scale},0) [0|65535] "" ECU
'''


def test_a_channel_scoped_dbc_only_decodes_its_own_channel(tmp_path):
    """A DBC assigned to CAN 1 must not decode the same ID seen on CAN 2."""
    from can_toolbox.blf_mat.converter import (
        ChannelResolver,
        build_decode_requests,
        decode_table,
        load_dbc_sources,
    )
    from can_toolbox.canlog.database import DbcAssignment, LogDatabase

    first = tmp_path / "bus1.dbc"
    second = tmp_path / "bus2.dbc"
    first.write_text(_CHANNEL_DBC.format(scale=1), encoding="ascii")
    second.write_text(_CHANNEL_DBC.format(scale=10), encoding="ascii")
    path = tmp_path / "two_buses.blf"
    with can.BLFWriter(path) as writer:
        for index, channel in enumerate((0, 1)):  # python-can channels are 0-based
            writer.on_message_received(can.Message(
                timestamp=100.0 + index, arbitration_id=0x100, is_extended_id=False,
                data=[7, 0], channel=channel,
            ))
    table, _info = read_blf(path)

    candidates, _names = load_dbc_sources([first, second])
    requests = build_decode_requests([("Value", "")], candidates)

    # Without scopes the lowest channel that carries the ID is decoded, never both buses in one series.
    unscoped, _duration = decode_table(table, requests)
    assert unscoped["value"]["samples"] == 1 and unscoped["value"]["channels"] == (1, 2)

    scopes = ChannelResolver(table, LogDatabase.load([DbcAssignment(first, 1), DbcAssignment(second, 2)]))
    decoded, _duration = decode_table(table, requests, scopes)
    chosen = decoded["value"]["candidate"]
    assert chosen is not None
    # Both databases describe ID 0x100; each may only use the frames of its own bus.
    assert decoded["value"]["samples"] == 1
    scale = 1 if chosen.dbc_file == str(first.resolve()) else 10
    assert decoded["value"]["data"].tolist() == [7 * scale]


_TWO_MESSAGE_DBC = _CHANNEL_DBC + """
BO_ 512 Other: 2 ECU
 SG_ Extra : 0|16@1+ ({scale},0) [0|65535] "" ECU
"""


def _export_and_view(tmp_path, frames, assignments, refs):
    """MAT signals of ``frames`` (``(channel, ID, value)``) next to what the viewer draws for ``refs``."""
    from can_toolbox.canlog.database import DbcAssignment, LogDatabase
    from can_toolbox.canlog.export import ExportJob, run_export
    from can_toolbox.canlog.refs import AUTO_CHANNEL, SignalRef
    from can_toolbox.canlog.signals import SignalSource

    path = tmp_path / "buses.blf"
    with can.BLFWriter(path) as writer:
        for index, (channel, can_id, value) in enumerate(frames):
            writer.on_message_received(can.Message(
                timestamp=100.0 + index, arbitration_id=can_id, is_extended_id=False,
                data=[value, 0], channel=channel - 1,
            ))
    view = LogView(open_log(path), LogDatabase.load([DbcAssignment(dbc, channel) for dbc, channel in assignments]))
    job = ExportJob(request=ExportRequest(), formats=("signals",), folder=tmp_path / "out", base_name="cut",
                    dbc_paths=tuple(assignments))
    result = run_export(view, job, log_callback=lambda _line: None)
    scenario = loadmat(tmp_path / "out" / "cut.mat", simplify_cells=True)["Scenario"]
    source = SignalSource(view)
    exported, drawn = {}, {}
    for key, message, signal in refs:
        exported[signal] = np.atleast_1d(scenario[message][signal]["Data"]).tolist()
        drawn[signal] = source.series(SignalRef(AUTO_CHANNEL, key, message, signal)).values.tolist()
    return exported, drawn, result.warnings


def test_a_message_on_two_channels_is_exported_from_the_channel_the_viewer_draws(tmp_path):
    dbc = tmp_path / "all.dbc"
    dbc.write_text(_CHANNEL_DBC.format(scale=1), encoding="ascii")
    exported, drawn, warnings = _export_and_view(
        tmp_path, [(1, 0x100, 10), (2, 0x100, 200), (1, 0x100, 11), (2, 0x100, 201)], [(dbc, 0)],
        [(0x100, "Shared", "Value")])
    assert exported == drawn == {"Value": [10, 11]}
    assert warnings == ("Shared is on several channels: exported from CAN 1, not from CAN 2",)


def test_one_dbc_on_two_channels_decodes_both(tmp_path):
    """Each message is on one of the two channels: neither may be written as 0."""
    dbc = tmp_path / "both.dbc"
    dbc.write_text(_TWO_MESSAGE_DBC.format(scale=1), encoding="ascii")
    exported, drawn, warnings = _export_and_view(
        tmp_path, [(1, 0x100, 5), (2, 0x200, 6)], [(dbc, 1), (dbc, 2)],
        [(0x100, "Shared", "Value"), (0x200, "Other", "Extra")])
    assert exported == drawn == {"Value": [5], "Extra": [6]}
    assert warnings == ()


@pytest.mark.parametrize("channel_first", [True, False])
def test_a_dbc_on_the_channel_wins_over_one_on_all_channels_in_export(tmp_path, channel_first):
    everywhere, own = tmp_path / "all.dbc", tmp_path / "own.dbc"
    everywhere.write_text(_CHANNEL_DBC.format(scale=1), encoding="ascii")
    own.write_text(_CHANNEL_DBC.format(scale=10), encoding="ascii")
    assignments = [(own, 1), (everywhere, 0)] if channel_first else [(everywhere, 0), (own, 1)]
    exported, drawn, warnings = _export_and_view(
        tmp_path, [(1, 0x100, 10), (2, 0x100, 20), (2, 0x100, 21)], assignments, [(0x100, "Shared", "Value")])
    assert exported == drawn == {"Value": [100]}
    assert "Not exported: Shared of all.dbc, another DBC decodes its frames" in warnings
    # The overruled message is left out, not written as a second group of zeros.
    assert set(loadmat(tmp_path / "out" / "cut.mat", simplify_cells=True)["Scenario"]) == {"Shared"}


def test_an_element_only_an_overruled_dbc_describes_is_named(tmp_path):
    from can_toolbox.canlog.database import DbcAssignment, LogDatabase
    from can_toolbox.canlog.export import ExportJob, run_export

    first, second = tmp_path / "first.dbc", tmp_path / "second.dbc"
    first.write_text(_CHANNEL_DBC.format(scale=1), encoding="ascii")
    second.write_text(_CHANNEL_DBC.format(scale=1).replace("Shared", "Old").replace("Value", "Speed"), encoding="ascii")
    path = tmp_path / "one.blf"
    with can.BLFWriter(path) as writer:
        writer.on_message_received(can.Message(timestamp=100.0, arbitration_id=0x100, is_extended_id=False,
                                               data=[7, 0], channel=0))
    paths = ((first, 0), (second, 0))
    view = LogView(open_log(path), LogDatabase.load([DbcAssignment(dbc, channel) for dbc, channel in paths]))
    job = ExportJob(request=ExportRequest(), formats=("signals",), folder=tmp_path / "out", base_name="cut",
                    dbc_paths=paths, definitions=_definitions(tmp_path, "      - {element: V, can_signal: Speed}\n"))
    result = run_export(view, job, log_callback=lambda _line: None)
    assert result.warnings == ("Holds 0: Speed of Old (second.dbc), another DBC decodes its frames",)


def test_signal_formats_keep_the_name_the_user_typed(scoped_log, tmp_path):
    """No format token: MAT signals writes exactly <name>.mat."""
    from can_toolbox.canlog import open_log
    from can_toolbox.canlog.database import DbcAssignment, LogDatabase

    path, dbc = scoped_log
    view = LogView(open_log(path), LogDatabase.load([DbcAssignment(dbc, 1)]))
    result = _signal_export(view, tmp_path / "plain", dbc)
    assert [file.name for file in result.files] == ["cut.mat"]
    assert not list((tmp_path / "plain").glob("cut_*.mat"))


@pytest.fixture
def scoped_log(tmp_path):
    """One DBC assigned to CAN 1, frames on CAN 1 and CAN 2 with the same ID."""
    dbc = tmp_path / "bus1.dbc"
    dbc.write_text(_CHANNEL_DBC.format(scale=1), encoding="ascii")
    path = tmp_path / "scoped.blf"
    with can.BLFWriter(path) as writer:
        for index, channel in enumerate((0, 1)):  # python-can channels are 0-based
            writer.on_message_received(can.Message(
                timestamp=100.0 + index, arbitration_id=0x100, is_extended_id=False,
                data=[7, 0], channel=channel,
            ))
    return path, dbc


def _signal_export(view, folder, dbc, **extra):
    from can_toolbox.canlog.export import ExportJob, run_export

    job = ExportJob(
        request=ExportRequest(),
        formats=("signals",), folder=folder, base_name="cut",
        dbc_paths=((dbc, 1),), **extra,
    )
    return run_export(view, job, log_callback=lambda _line: None)


def test_signal_export_keeps_the_dbc_scope(scoped_log, tmp_path):
    """A DBC assigned to CAN 1 decodes the frames of CAN 1 only."""
    from can_toolbox.canlog import open_log
    from can_toolbox.canlog.database import DbcAssignment, LogDatabase

    path, dbc = scoped_log
    view = LogView(open_log(path), LogDatabase.load([DbcAssignment(dbc, 1)]))
    result = _signal_export(view, tmp_path / "scoped", dbc)
    scenario = loadmat(tmp_path / "scoped" / "cut.mat", simplify_cells=True)["Scenario"]
    assert result.frames == 2
    # Decoded from the one frame of the assigned bus, not defaulted to 0.
    assert np.atleast_1d(scenario["Shared"]["Value"]["Data"]).tolist() == [7]


def _scoped_view(scoped_log):
    from can_toolbox.canlog import open_log
    from can_toolbox.canlog.database import DbcAssignment, LogDatabase

    path, dbc = scoped_log
    return LogView(open_log(path), LogDatabase.load([DbcAssignment(dbc, 1)])), dbc


def _definitions(tmp_path, elements):
    path = tmp_path / "definitions.yaml"
    path.write_text(f"interfaces:\n  - name: Inputs\n    elements:\n{elements}", encoding="utf-8")
    return path


def test_a_mapping_file_beside_the_app_is_not_read(scoped_log, tmp_path, monkeypatch):
    from can_toolbox import app_paths

    beside = tmp_path / "app"
    beside.mkdir()
    (beside / "signal_mapping.yaml").write_text(
        "interfaces:\n  - name: Inputs\n    elements:\n      - {element: Enable, constant: 3}\n", encoding="utf-8")
    monkeypatch.setattr(app_paths, "application_directory", lambda: beside)
    view, dbc = _scoped_view(scoped_log)
    _signal_export(view, tmp_path / "out", dbc)
    assert set(loadmat(tmp_path / "out" / "cut.mat", simplify_cells=True)["Scenario"]) == {"Shared"}


def test_a_signal_export_without_a_dbc_writes_nothing(scoped_log, tmp_path):
    from can_toolbox.canlog.export import ExportJob, run_export

    view, _dbc = _scoped_view(scoped_log)
    job = ExportJob(request=ExportRequest(), formats=("blf", "signals"), folder=tmp_path / "out", base_name="cut")
    with pytest.raises(ValueError, match="assign a DBC"):
        run_export(view, job)
    assert not (tmp_path / "out").exists()


def test_unknown_names_stop_the_export_until_they_are_accepted(scoped_log, tmp_path):
    from can_toolbox.canlog.export import UnknownReferencesError

    view, dbc = _scoped_view(scoped_log)
    definitions = _definitions(tmp_path, "      - {element: Typo, can_signal: NoSuch}\n")
    with pytest.raises(UnknownReferencesError, match="Inputs.Typo \\(CAN Signal NoSuch\\)") as refused:
        _signal_export(view, tmp_path / "out", dbc, definitions=definitions)
    assert [item.element for item in refused.value.check.unknown] == ["Typo"]
    assert not (tmp_path / "out").exists()
    result = _signal_export(view, tmp_path / "out", dbc, definitions=definitions, accept_unknown=True)
    assert result.warnings == ("Not in the DBC files, holds 0: input Inputs.Typo (CAN Signal NoSuch)",)
    data = loadmat(tmp_path / "out" / "cut.mat", simplify_cells=True)["Scenario"]["Inputs"]["Typo"]["Data"]
    assert data.tolist() == [0, 0]


def test_definitions_switched_off_are_not_read(scoped_log, tmp_path):
    view, dbc = _scoped_view(scoped_log)
    _signal_export(view, tmp_path / "out", dbc, definitions=tmp_path / "gone.yaml", use_definitions=False)
    assert set(loadmat(tmp_path / "out" / "cut.mat", simplify_cells=True)["Scenario"]) == {"Shared"}


def test_explicit_rows_replace_the_range_and_the_filter(source, tmp_path):
    view = LogView(open_log(source))
    view.apply(FrameFilter(FrameQuery.parse("0-7FF")))
    # Unsorted, with a duplicate: the cut is still those frames once each, in time order.
    wanted = view.order[[40, 7, 7, 25]]
    request = ExportRequest(start_s=1e9, filtered=True, rows=wanted)  # the range and filter do not apply
    rows = select_rows(view, request)
    assert sorted(rows.tolist()) == sorted(set(wanted.tolist()))
    assert np.all(np.diff(view.frames.time_ns[rows]) >= 0)
    assert len(cut_table(view, request)) == 3
    result = export_log(view, request, tmp_path / "picked.blf")
    assert result.frames == 3
    copy, _ = read_blf(tmp_path / "picked.blf")
    assert np.array_equal(copy.arbitration_id, view.frames.arbitration_id[rows])


def test_explicit_rows_outside_the_log_are_rejected(source):
    view = LogView(open_log(source))
    for bad in ([-1], [len(view.frames)]):
        with pytest.raises(ValueError, match="not in this log"):
            select_rows(view, ExportRequest(rows=np.asarray(bad)))
    assert len(select_rows(view, ExportRequest(rows=np.zeros(0, np.int64)))) == 0
    with pytest.raises(ValueError, match="No frames"):
        export_log(view, ExportRequest(rows=np.zeros(0, np.int64)), source.with_name("empty.blf"))


def test_a_request_with_rows_compares_by_its_other_fields():
    assert ExportRequest(rows=np.arange(3)) == ExportRequest(rows=np.arange(5))  # no ambiguous array ==
    assert ExportRequest(rebase=True, rows=np.arange(3)) != ExportRequest(rows=np.arange(3))
