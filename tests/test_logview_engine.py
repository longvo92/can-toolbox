"""Qt-free log viewer engine: channel-scoped DBCs, filters, find, fixed mode and statistics."""

from __future__ import annotations

from pathlib import Path

import can
import numpy as np
import pytest

from can_toolbox.canlog import open_log
from can_toolbox.canlog.database import ALL_CHANNELS, DbcAssignment, LogDatabase, decode_frame
from can_toolbox.canlog.reader import LogFile, frames_from_messages
from can_toolbox.canlog.table import (
    FLAG_BRS,
    FLAG_ERROR,
    FLAG_ESI,
    FLAG_EXTENDED,
    FLAG_FD,
    FLAG_REMOTE,
    FLAG_RX,
    FrameTable,
)
from can_toolbox.canlog.view import (
    FixedIndex,
    FrameFilter,
    FrameQuery,
    IdMatch,
    LogView,
    QueryError,
    dense_pair_codes,
    format_data,
    format_id,
    frame_type,
    pair_keys,
)

_DBC_ALL = """VERSION ""
NS_ :
BS_:
BU_: ECU
BO_ 256 Engine: 8 ECU
 SG_ Rpm : 0|16@1+ (0.25,0) [0|16383] "rpm" ECU
 SG_ Gear : 16|3@1+ (1,0) [0|7] "" ECU
BO_ 2566848513 Diag: 8 ECU
 SG_ Code : 0|8@1+ (1,0) [0|255] "" ECU
VAL_ 256 Gear 0 "Park" 1 "Drive" ;
"""
_DBC_CH2 = """VERSION ""
NS_ :
BS_:
BU_: ECU
BO_ 256 BodyStatus: 2 ECU
 SG_ Door : 0|1@1+ (1,0) [0|1] "" ECU
"""


@pytest.fixture
def dbcs(tmp_path) -> tuple[Path, Path]:
    common = tmp_path / "powertrain.dbc"
    common.write_text(_DBC_ALL, encoding="ascii")
    body = tmp_path / "body.dbc"
    body.write_text(_DBC_CH2, encoding="ascii")
    return common, body


def _log(messages) -> LogFile:
    return LogFile(Path("synthetic.blf"), frames_from_messages(messages), "BLF")


def _messages():
    return [
        can.Message(is_extended_id=False, timestamp=10.000, arbitration_id=0x100, data=bytes([0x40, 0x1F, 1, 0, 0, 0, 0, 0]), channel=0),
        can.Message(is_extended_id=False, timestamp=10.010, arbitration_id=0x100, data=bytes([1, 0]), channel=1),
        can.Message(timestamp=10.005, arbitration_id=0x18FF0001, is_extended_id=True, data=b"\x07" * 8, channel=0,
                    is_rx=False),
        can.Message(is_extended_id=False, timestamp=10.020, arbitration_id=0x100, data=bytes([0x80, 0x1F, 0, 0, 0, 0, 0, 0]), channel=0),
        can.Message(is_extended_id=False, timestamp=10.030, is_error_frame=True, channel=0),
        can.Message(is_extended_id=False, timestamp=10.040, arbitration_id=0x200, is_remote_frame=True, dlc=2, channel=1),
    ]


def test_channel_specific_dbc_wins_over_all_channels(dbcs, tmp_path):
    common, body = dbcs
    broken = tmp_path / "broken.dbc"
    broken.write_text("BO_ nonsense", encoding="ascii")
    database = LogDatabase.load([DbcAssignment(common), DbcAssignment(body, channel=2), DbcAssignment(broken)])
    assert database.message_name(0x100, 1) == "Engine"
    assert database.message_name(0x100, 2) == "BodyStatus"
    assert database.message_name(0x18FF0001 | 0x80000000, 1) == "Diag"
    assert database.message_name(0x18FF0001, 1) == ""
    assert len(database.errors) == 1 and "broken.dbc" in database.errors[0]
    assert {scope for scope, _ in database.messages()} == {ALL_CHANNELS, 2}


def test_decode_frame_reports_physical_raw_unit_and_label(dbcs):
    database = LogDatabase.load([DbcAssignment(dbcs[0])])
    values = {value.name: value for value in decode_frame(database.codec(0x100, 1), bytes([0x40, 0x1F, 1, 0, 0, 0, 0, 0]))}
    assert values["Rpm"].physical == 2000.0 and values["Rpm"].raw == 0x1F40 and values["Rpm"].unit == "rpm"
    assert values["Gear"].label == "Drive" and values["Gear"].physical == 1
    assert decode_frame(database.codec(0x100, 1), b"\x01") == []


def test_view_sorts_by_time_and_names_frames_per_channel(dbcs):
    view = LogView(_log(_messages()), LogDatabase.load([DbcAssignment(dbcs[0]), DbcAssignment(dbcs[1], 2)]))
    assert view.order.tolist() == [0, 2, 1, 3, 4, 5]
    assert [view.message_name(row) for row in view.rows] == ["Engine", "Diag", "BodyStatus", "Engine", "", ""]
    assert view.origin_ns == view.frames.time_ns[0]


def test_query_parsing_and_filters(dbcs):
    view = LogView(_log(_messages()), LogDatabase.load([DbcAssignment(dbcs[0])]))
    query = FrameQuery.parse("100, 18ff0000x-18FF00FFx diag 0x7FF")
    assert query.ids == (IdMatch(0x100, 0x100), IdMatch(0x18FF0000, 0x18FF00FF, True), IdMatch(0x7FF, 0x7FF))
    assert query.names == ("diag",)
    assert view.apply(FrameFilter(FrameQuery.parse("engine"))).tolist() == [0, 1, 3]
    assert view.apply(FrameFilter(FrameQuery.parse("18FF0001x"))).tolist() == [2]
    assert view.apply(FrameFilter(FrameQuery.parse("18FF0001"))).tolist() == [2]
    assert view.apply(FrameFilter(channels=frozenset({2}))).tolist() == [1, 5]
    assert view.apply(FrameFilter(direction="tx")).tolist() == [2]
    assert view.apply(FrameFilter(include_errors=False, include_remote=False)).tolist() == [0, 2, 1, 3]
    assert view.apply(FrameFilter(FrameQuery.parse("nothing-here"))).tolist() == []


def test_regex_query_searches_the_message_name_and_the_id_text(dbcs):
    view = LogView(_log(_messages()), LogDatabase.load([DbcAssignment(dbcs[0])]))

    def rows(text: str) -> list[int]:
        return view.apply(FrameFilter(FrameQuery.parse(text, regex=True))).tolist()

    assert rows("^eng") == [0, 1, 3]
    assert rows("ENGINE|DIAG") == [0, 2, 1, 3]  # case-insensitive, both names, in time order
    assert rows("^100$") == [0, 1, 3]  # the ID as the trace shows it
    assert rows("x$") == [2]  # extended IDs end in x
    assert rows("^18ff") == [2]
    assert rows("^nothing$") == []
    assert rows("") == rows("   ") == view.apply(FrameFilter()).tolist()
    # Off, the text keeps its substring syntax: a regex metacharacter is just a name fragment.
    assert view.apply(FrameFilter(FrameQuery.parse("^eng"))).tolist() == []


def _rows(view, text: str, **options) -> list[int]:
    return view.apply(FrameFilter(FrameQuery.parse(text, **options))).tolist()


def test_a_name_fragment_finds_the_messages_that_carry_a_signal(dbcs):
    view = LogView(_log(_messages()), LogDatabase.load([DbcAssignment(dbcs[0])]))
    assert _rows(view, "rpm") == [0, 1, 3]  # a signal of Engine
    assert _rows(view, "GEAR") == [0, 1, 3]
    assert _rows(view, "code") == [2]  # the only signal of Diag
    assert _rows(view, "engine") == [0, 1, 3]  # the message name still works
    assert _rows(view, "rpm diag") == [0, 2, 1, 3]  # terms are alternatives, signal or message
    assert _rows(view, "!rpm") == [2, 4, 5]  # an exclusion looks at signal names too
    assert _rows(view, "door") == []  # no DBC describes it
    assert view.database.signal_names(0x100, 1) == ("Rpm", "Gear")
    assert view.database.signal_names(0x555, 1) == ()


def test_a_regular_expression_is_searched_in_the_signal_names_too(dbcs):
    view = LogView(_log(_messages()), LogDatabase.load([DbcAssignment(dbcs[0])]))
    assert _rows(view, "^rpm$", regex=True) == [0, 1, 3]
    assert _rows(view, "^(rpm|code)$", regex=True) == [0, 2, 1, 3]
    assert _rows(view, "^ge", regex=True) == [0, 1, 3]


def test_match_case_makes_a_name_fragment_case_sensitive(dbcs):
    view = LogView(_log(_messages()), LogDatabase.load([DbcAssignment(dbcs[0])]))
    assert _rows(view, "RPM") == [0, 1, 3]
    assert _rows(view, "RPM", match_case=True) == []
    assert _rows(view, "Rpm", match_case=True) == [0, 1, 3]
    assert _rows(view, "engine", match_case=True) == []  # the name is Engine
    assert _rows(view, "!Rpm", match_case=True) == [2, 4, 5]
    assert _rows(view, "!rpm", match_case=True) == [0, 2, 1, 3, 4, 5]  # nothing to exclude
    assert _rows(view, "^rpm$", regex=True, match_case=True) == []
    assert _rows(view, "^Rpm$", regex=True, match_case=True) == [0, 1, 3]
    assert FrameQuery.parse("Rpm", match_case=True).names == ("Rpm",)
    assert FrameQuery.parse("Rpm").names == ("rpm",)


def test_whole_word_matches_a_name_only_as_a_whole(dbcs):
    view = LogView(_log(_messages()), LogDatabase.load([DbcAssignment(dbcs[0])]))
    assert _rows(view, "eng") == [0, 1, 3]
    assert _rows(view, "eng", whole_word=True) == []
    assert _rows(view, "Engine", whole_word=True) == [0, 1, 3]
    assert _rows(view, "gea", whole_word=True) == []
    assert _rows(view, "gear", whole_word=True) == [0, 1, 3]
    assert _rows(view, "rp|gear", regex=True, whole_word=True) == [0, 1, 3]
    assert _rows(view, "rp", regex=True, whole_word=True) == []
    assert _rows(view, "100", whole_word=True, match_case=True) == [0, 1, 3]  # IDs are read as before


def test_find_steps_through_the_frames_of_a_signal_name(dbcs):
    view = LogView(_log(_messages()), LogDatabase.load([DbcAssignment(dbcs[0])]))
    query = FrameQuery.parse("rpm")
    assert view.find(query, -1, True) == 0
    assert view.find(query, 0, True) == 2  # the next frame of Engine in time order
    assert view.find(FrameQuery.parse("RPM", match_case=True), -1, True) == -1


def test_regex_query_with_a_bad_pattern_raises_query_error():
    with pytest.raises(QueryError, match="unterminated subpattern"):
        FrameQuery.parse("(eng", regex=True)
    assert issubclass(QueryError, ValueError)


def test_find_wraps_in_both_directions_and_time_lookup():
    view = LogView(_log(_messages()))
    query = FrameQuery.parse("100")
    assert view.find(query, -1) == 0
    assert view.find(query, 0) == 2
    assert view.find(query, 3) == 0
    assert view.find(query, 0, forward=False) == 3
    assert view.find(FrameQuery.parse("5AA"), 0) == -1
    origin = view.origin_ns
    assert view.position_at_time(origin + 12_000_000) == 2
    assert view.position_at_time(origin - 1) == 0


def test_fixed_index_shows_the_newest_frame_per_channel_and_id_at_a_time():
    view = LogView(_log(_messages()))
    fixed = view.fixed_index()
    origin = view.origin_ns
    # Channel 1: error frame (ID 0), 0x100, 18FF0001x; channel 2: 0x100, 0x200.
    rows, present = fixed.rows_at(origin + 10**12)
    assert rows.tolist() == [4, 3, 2, 1, 5] and present.all()
    rows, present = fixed.rows_at(origin + 6_000_000)
    assert present.tolist() == [False, True, True, False, False]
    assert rows[present].tolist() == [0, 2]
    # Rows not seen yet still carry their first frame, so the row keeps its message.
    assert rows[~present].tolist() == [4, 1, 5]
    assert fixed.rows_at(origin - 1)[1].tolist() == [False] * 5
    assert fixed.rows_at(origin)[1].tolist() == [False, True, False, False, False]
    assert fixed.first_rows().tolist() == [4, 0, 2, 1, 5]


def test_fixed_index_follows_the_filter_and_survives_huge_time_spans():
    view = LogView(_log(_messages()))
    view.apply(FrameFilter(channels=frozenset({2})))
    fixed = view.fixed_index()
    assert len(fixed) == 2
    assert fixed.rows_at(view.origin_ns + 10**12)[0].tolist() == [1, 5]
    # Many rows over a long span take the per-row search instead of one combined key.
    rng = np.random.default_rng(0)
    times = np.sort(rng.integers(0, 2**61, 5000)).astype(np.int64)
    pairs = rng.integers(0, 3000, 5000).astype(np.int64)
    from can_toolbox.canlog.view import FixedIndex

    narrow_times = np.sort(rng.integers(0, 10**12, 5000)).astype(np.int64)
    for stamps, combined in ((times, False), (narrow_times, True)):
        index = FixedIndex(stamps, np.arange(5000), pairs)
        assert (index._key is not None) == combined
        for moment in (int(stamps[0]) - 1, int(stamps[2500]), int(stamps[-1])):
            rows, present = index.rows_at(moment)
            for pair, row, seen in zip(index.pairs.tolist(), rows.tolist(), present.tolist()):
                mine = np.flatnonzero((pairs == pair) & (stamps <= moment))
                assert seen == bool(len(mine)) and (not seen or row == int(mine[-1]))


def test_statistics_cycle_times(dbcs):
    messages = [can.Message(is_extended_id=False, timestamp=1 + 0.01 * i + (0.005 if i == 3 else 0), arbitration_id=0x100,
                            data=bytes(8), channel=0) for i in range(5)]
    messages.append(can.Message(timestamp=1.5, arbitration_id=0x18FF0001, is_extended_id=True, data=bytes(8)))
    view = LogView(_log(messages), LogDatabase.load([DbcAssignment(dbcs[0])]))
    stats = {item.name: item for item in view.statistics()}
    engine = stats["Engine"]
    assert engine.count == 5 and engine.channel == 1
    assert engine.cycle_min_ms == pytest.approx(5.0)
    assert engine.cycle_max_ms == pytest.approx(15.0)
    assert engine.cycle_avg_ms == pytest.approx(10.0)
    assert stats["Diag"].cycle_avg_ms is None
    assert stats["Diag"].first_s == pytest.approx(0.5)


def test_formatting_helpers():
    assert format_id(0x1AB, False) == "1AB"
    assert format_id(0x18FF0001, True) == "18FF0001x"
    assert format_data(b"\x01\xab") == "01 AB"
    assert [frame_type(flags) for flags in (0, 0x02, 0x06, 0x10, 0x20)] == ["CAN", "CAN FD", "CAN FD BRS", "Remote",
                                                                            "Error"]


def test_mf4_bus_logging_opens(tmp_path):
    path = tmp_path / "drive.mf4"
    messages = [can.Message(is_extended_id=False, timestamp=200 + i * 0.5, arbitration_id=0x100 + i, data=bytes([i] * 8), channel=i % 2)
                for i in range(6)]
    with can.MF4Writer(str(path)) as writer:
        for message in messages:
            writer.on_message_received(message)
    log = open_log(path)
    assert log.format == "MF4"
    assert log.frames.arbitration_id.tolist() == [0x100 + i for i in range(6)]
    assert log.frames.channel.tolist() == [1, 2, 1, 2, 1, 2]
    assert np.allclose(log.frames.seconds(), [0.5 * i for i in range(6)], atol=1e-6)


def test_peak_trace_opens(tmp_path):
    path = tmp_path / "drive.trc"
    messages = [can.Message(is_extended_id=False, timestamp=10 + i * 0.5, arbitration_id=0x100 + i,
                            data=bytes([i] * 8), channel=1) for i in range(4)]
    with can.TRCWriter(str(path)) as writer:
        for message in messages:
            writer.on_message_received(message)
    log = open_log(path)
    assert log.format == "TRC"
    assert log.frames.arbitration_id.tolist() == [0x100 + i for i in range(4)]
    assert np.allclose(log.frames.seconds(), [0.5 * i for i in range(4)], atol=1e-3)


def test_candump_log_opens_and_names_its_buses(tmp_path):
    """candump writes a bus name, not a number; each name gets a channel of its own."""
    path = tmp_path / "drive.log"
    with can.CanutilsLogWriter(str(path)) as writer:
        for index in range(4):
            writer.on_message_received(can.Message(
                is_extended_id=False, timestamp=5 + index * 0.25, arbitration_id=0x200 + index,
                data=bytes([index] * 4), channel="vcan0" if index % 2 == 0 else "vcan1"))
    log = open_log(path)
    assert log.format == "candump"
    assert log.frames.arbitration_id.tolist() == [0x200 + i for i in range(4)]
    assert log.frames.channel.tolist() == [1, 2, 1, 2]
    assert np.allclose(log.frames.seconds(), [0.25 * i for i in range(4)], atol=1e-6)


def test_a_named_bus_keeps_the_number_in_its_name():
    """candump calls the second bus can1 even when the first never appears."""
    from can_toolbox.canlog.reader import _channel_number

    named = {}
    assert _channel_number("can1", named) == 2
    assert _channel_number("vcan0", named) == 1
    assert _channel_number("can1", named) == 2  # the same name keeps its channel
    # A name with no number in it takes the lowest channel nothing else claimed.
    assert _channel_number("pcan_usb", named) == 3
    assert _channel_number(None, named) == 0
    assert _channel_number(0, named) == 1  # python-can numbers its own channels from 0


def _csv_source(tmp_path):
    messages = [
        can.Message(is_extended_id=False, timestamp=100.0, arbitration_id=0x100, data=b"\x01\x02", channel=0),
        can.Message(is_extended_id=True, timestamp=100.5, arbitration_id=0x18FF0001, data=bytes(range(8)),
                    channel=1, is_fd=True, bitrate_switch=True),
        can.Message(is_extended_id=False, timestamp=101.0, arbitration_id=0x200, data=b"", channel=0,
                    is_remote_frame=True, dlc=4),
    ]
    return frames_from_messages(messages)


def test_an_exported_csv_opens_again(tmp_path):
    from can_toolbox.canlog.export import export_table

    table = _csv_source(tmp_path)
    path = tmp_path / "cut.csv"
    export_table(table, path, "csv")
    log = open_log(path)
    assert log.format == "CSV"
    frames = log.frames
    assert frames.arbitration_id.tolist() == table.arbitration_id.tolist()
    assert frames.channel.tolist() == table.channel.tolist()
    assert frames.dlc.tolist() == table.dlc.tolist()
    assert frames.flags.tolist() == table.flags.tolist()
    assert [frames.data(i) for i in range(len(frames))] == [table.data(i) for i in range(len(table))]
    assert np.allclose(frames.seconds(), table.seconds(), atol=1e-6)


@pytest.mark.parametrize(
    ("row", "message"),
    [
        ("0,nan,1,123,0,Rx,CAN,2,2,AA BB", "timestamp 'nan' is not a finite number"),
        ("0,1,1,123,0,Rx,LIN,2,2,AA BB", "unknown frame type 'LIN'"),
        ("0,1,1,123,0,Rx,CAN,2,2,ZZ", "non-hexadecimal number"),
    ],
)
def test_a_bad_exported_csv_row_names_its_line(tmp_path, row, message):
    path = tmp_path / "bad.csv"
    path.write_text("Time,Timestamp,Channel,ID,Extended,Dir,Type,DLC,Length,Data\n" + row + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match=f"line 2: {message}"):
        open_log(path)


def test_a_python_can_csv_opens_and_a_foreign_one_is_rejected(tmp_path):
    path = tmp_path / "theirs.csv"
    with can.CSVWriter(str(path)) as writer:
        writer.on_message_received(can.Message(is_extended_id=False, timestamp=1.0,
                                               arbitration_id=0x123, data=b"\xaa\xbb"))
    log = open_log(path)
    assert log.format == "CSV"
    assert log.frames.arbitration_id.tolist() == [0x123]
    assert log.frames.data(0) == b"\xaa\xbb"

    stranger = tmp_path / "stranger.csv"
    stranger.write_text("a,b,c\n1,2,3\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Unsupported CSV columns"):
        open_log(stranger)


def test_a_canedge_or_cansub_csv_opens(tmp_path):
    """The CSS Electronics CSV: semicolons, epoch seconds, BusChannel numbered like the MF4 reader."""
    path = tmp_path / "css.csv"
    path.write_text(
        "TimestampEpoch;BusChannel;ID;IDE;DLC;DataLength;Dir;EDL;BRS;ESI;RTR;DataBytes\n"
        "1700000000.000100;1;123;0;2;2;0;0;0;0;0;AABB\n"
        "1700000000.500100;2;18FF0001;1;9;12;1;1;1;1;0;000102030405060708090A0B\n"
        "1700000001.000100;1;200;0;4;4;0;0;0;0;1;\n",
        encoding="utf-8",
    )
    log = open_log(path)
    frames = log.frames
    assert log.format == "CSV"
    assert frames.start_time == pytest.approx(1700000000.0001)
    assert np.allclose(frames.seconds(), [0.0, 0.5, 1.0], atol=1e-6)
    assert frames.arbitration_id.tolist() == [0x123, 0x18FF0001, 0x200]
    assert frames.channel.tolist() == [2, 3, 2]  # BusChannel 1 is channel 2, as the MF4 reader shows it
    assert frames.dlc.tolist() == [2, 9, 4]
    assert frames.flags.tolist() == [
        FLAG_RX,
        FLAG_EXTENDED | FLAG_FD | FLAG_BRS | FLAG_ESI,
        FLAG_RX | FLAG_REMOTE,
    ]
    assert [frames.data(i) for i in range(len(frames))] == [b"\xaa\xbb", bytes(range(12)), b""]


@pytest.mark.parametrize(
    ("row", "message"),
    [
        ("1;1;123;true;2;2;0;0;0;0;0;AABB", "IDE must be 0 or 1"),
        ("1;1;800;0;2;2;0;0;0;0;0;AABB", "ID 2048 is out of range"),
        ("1;-1;123;0;2;2;0;0;0;0;0;AABB", "BusChannel -1 is out of range"),
        ("1;1;123;0;99;2;0;0;0;0;0;AABB", "DLC 99 is out of range"),
        ("nan;1;123;0;2;2;0;0;0;0;0;AABB", "timestamp 'nan' is not a finite number"),
        ("1;1;123;0;2;2;0;1;0;0;1;", "a remote frame cannot be CAN FD"),
        ("1;1;123;0;4;4;0;0;0;0;0;AABB", "DataLength is 4 but DataBytes holds 2"),
    ],
)
def test_a_bad_canedge_row_names_its_line(tmp_path, row, message):
    path = tmp_path / "bad.csv"
    header = "TimestampEpoch;BusChannel;ID;IDE;DLC;DataLength;Dir;EDL;BRS;ESI;RTR;DataBytes"
    path.write_text(f"{header}\n{row}\n", encoding="utf-8")
    with pytest.raises(ValueError, match=f"line 2: {message}"):
        open_log(path)


def test_canedge_dlc_follows_data_length(tmp_path):
    path = tmp_path / "dlc.csv"
    path.write_text(
        "TimestampEpoch;BusChannel;ID;IDE;DLC;DataLength;Dir;EDL;BRS;ESI;RTR;DataBytes\n"
        "1;0;123;0;15;8;0;0;0;0;0;0001020304050607\n"
        "2;0;123;0;8;12;0;1;0;0;0;000102030405060708090A0B\n",
        encoding="utf-8",
    )
    assert open_log(path).frames.dlc.tolist() == [8, 9]


def test_canedge_padding_past_data_length_is_dropped(tmp_path):
    path = tmp_path / "padded.csv"
    path.write_text(
        "TimestampEpoch;BusChannel;ID;IDE;DLC;DataLength;Dir;EDL;BRS;ESI;RTR;DataBytes\n"
        "1;1;123;0;2;2;0;0;0;0;0;AABB000000000000\n",
        encoding="utf-8",
    )
    assert open_log(path).frames.data(0) == b"\xaa\xbb"


def test_an_unknown_suffix_names_the_formats_that_open(tmp_path):
    path = tmp_path / "notes.txt"
    path.write_text("not a log", encoding="utf-8")
    with pytest.raises(ValueError, match="Unsupported log format"):
        open_log(path)


# -- channel counts, channel selection and the old cache folder --------------------------


def test_channel_counts_are_sorted_and_skip_empty_channels():
    from can_toolbox.canlog.table import channel_counts

    assert channel_counts(np.zeros(0, np.uint16)) == {}
    counts = channel_counts(np.asarray([3, 1, 3, 3, 0, 1], np.uint16))
    assert counts == {0: 1, 1: 2, 3: 3}
    assert list(counts) == [0, 1, 3]


def test_open_log_reads_every_channel_of_a_blf(tmp_path):
    from can_toolbox.canlog.blf_writer import write_blf

    path = tmp_path / "two_buses.blf"
    table = frames_from_messages([
        can.Message(timestamp=1.0 + index / 100, arbitration_id=0x100 + index % 3, is_extended_id=False,
                    data=bytes([index]), channel=index % 3)
        for index in range(30)
    ])
    write_blf(path, table)
    full = open_log(path)
    assert len(full.frames) == 30
    assert full.channel_counts == {1: 10, 2: 10, 3: 10}
    assert sorted(set(full.frames.channel.tolist())) == [1, 2, 3]
    assert not hasattr(full, "cached")


def test_remove_legacy_cache_deletes_only_the_old_cache_folder(tmp_path):
    from can_toolbox.app_paths import remove_legacy_cache

    cache = tmp_path / "CAN Toolbox" / "cache"
    (cache / "entry").mkdir(parents=True)
    (cache / "entry" / "meta.json").write_text("{}", encoding="utf-8")
    other = tmp_path / "CAN Toolbox" / "workspaces"
    other.mkdir()
    foreign = tmp_path / "Other" / "cache"
    foreign.mkdir(parents=True)

    assert not remove_legacy_cache(other) and other.is_dir()
    assert not remove_legacy_cache(foreign) and foreign.is_dir()
    assert remove_legacy_cache(cache)
    assert not cache.exists() and (tmp_path / "CAN Toolbox").is_dir()
    assert not remove_legacy_cache(cache)


def test_remove_legacy_cache_leaves_a_junction_and_its_target(tmp_path):
    winapi = pytest.importorskip("_winapi")
    from can_toolbox.app_paths import remove_legacy_cache

    target = tmp_path / "elsewhere"
    target.mkdir()
    (target / "keep.txt").write_text("keep", encoding="utf-8")
    link = tmp_path / "CAN Toolbox" / "cache"
    link.parent.mkdir()
    winapi.CreateJunction(str(target), str(link))

    assert not remove_legacy_cache(link)
    assert (target / "keep.txt").is_file() and link.exists()


def test_legacy_cache_directory_is_under_local_app_data(monkeypatch, tmp_path):
    from can_toolbox.app_paths import legacy_cache_directory

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert legacy_cache_directory() == tmp_path / "CAN Toolbox" / "cache"


# --- Equivalence with the algorithms the engine used before the dense pair codes -----------------


class _ReferenceFixedIndex:
    """The fixed-position index as it was built before pair codes: a full stable argsort and np.unique."""

    def __init__(self, time_ns, rows, pairs):
        rows = np.asarray(rows, np.int64)
        order = np.argsort(pairs, kind="stable")
        self._rows = rows[order]
        sorted_pairs = np.asarray(pairs)[order]
        self.pairs, self._starts = np.unique(sorted_pairs, return_index=True)
        self._starts = self._starts.astype(np.int64)
        times = np.asarray(time_ns)[self._rows].astype(np.int64)
        self._times = times
        count = len(self.pairs)
        self._key = None
        if count and len(times):
            self._origin = int(times.min())
            self._span = int(times.max()) - self._origin + 1
            if count * (self._span + 1) < 2**62:
                group = np.repeat(np.arange(count, dtype=np.int64), np.diff(np.append(self._starts, len(times))))
                self._key = group * (self._span + 1) + (times - self._origin)

    def __len__(self):
        return len(self.pairs)

    def first_rows(self):
        return self._rows[self._starts] if len(self.pairs) else np.zeros(0, np.int64)

    def rows_at(self, time_ns):
        count = len(self.pairs)
        if not count:
            return np.zeros(0, np.int64), np.zeros(0, np.bool_)
        ends = np.append(self._starts[1:], len(self._rows))
        if self._key is not None:
            local = min(max(int(time_ns) - self._origin, -1), self._span)
            queries = np.arange(count, dtype=np.int64) * (self._span + 1) + local
            positions = np.searchsorted(self._key, queries, side="right") - 1
        else:
            positions = np.asarray([
                start + int(np.searchsorted(self._times[start:end], time_ns, side="right")) - 1
                for start, end in zip(self._starts.tolist(), ends.tolist())
            ], np.int64)
        present = (positions >= self._starts) & (positions < ends)
        return np.where(present, self._rows[np.clip(positions, 0, len(self._rows) - 1)],
                        self._rows[self._starts]), present


def _random_table(seed: int, count: int, *, shuffled: bool, time_range: int = 400) -> FrameTable:
    """Frames on channels 0-5 with standard and extended IDs, error frames and many equal timestamps."""
    rng = np.random.default_rng(seed)
    pool_ids = np.concatenate((rng.integers(1, 0x7FF, 25), [0x100], rng.integers(0x100, 0x1FFFFFFF, 10), [0x18FF0001]))
    pool_extended = np.concatenate((np.zeros(26, np.bool_), np.ones(11, np.bool_)))
    pick = rng.integers(0, len(pool_ids), count)
    flags = np.where(pool_extended[pick], FLAG_EXTENDED, 0).astype(np.uint8)
    flags |= np.where(rng.random(count) < 0.5, FLAG_RX, 0).astype(np.uint8)
    arbitration = pool_ids[pick].astype(np.uint32)
    errors = rng.random(count) < 0.04
    flags[errors] = FLAG_ERROR | (flags[errors] & FLAG_RX)
    arbitration[errors] = 0
    remote = (~errors) & (rng.random(count) < 0.03)
    flags[remote] |= FLAG_REMOTE
    times = rng.integers(0, time_range, count).astype(np.int64) * 1_000_000 + 5_000_000_000
    if not shuffled:
        times = np.sort(times)
    lengths = rng.integers(0, 9, count)
    return FrameTable(
        time_ns=times,
        arbitration_id=arbitration,
        channel=rng.choice(np.array([0, 1, 2, 3, 5], np.uint16), count),
        dlc=lengths.astype(np.uint8),
        flags=flags,
        offsets=np.concatenate(([0], np.cumsum(lengths))).astype(np.int64),
        payload=rng.integers(0, 256, int(lengths.sum()), dtype=np.uint8),
    )


_FILTERS = (
    FrameFilter(),
    FrameFilter(channels=frozenset({1, 3})),
    FrameFilter(channels=frozenset({0, 5}), direction="rx"),
    FrameFilter(FrameQuery.parse("100-3FF 18FF0001x"), include_errors=False),
    FrameFilter(direction="tx", include_remote=False),
    FrameFilter(FrameQuery.parse("engine")),
    FrameFilter(FrameQuery.parse("nothing-matches-this-name")),
)


def _query_times(view: LogView) -> list[int]:
    stamps = view.frames.time_ns
    low, high = int(stamps.min()), int(stamps.max())
    rng = np.random.default_rng(1)
    picked = rng.choice(stamps, 25).tolist()
    return [low - 1, low, high, high + 1, low - 10**12, high + 10**12, *picked, *(p + 1 for p in picked),
            *rng.integers(low, high, 15).tolist()]


@pytest.mark.parametrize("seed,shuffled", [(0, False), (1, True), (2, True), (3, False)])
def test_fixed_index_and_time_lookup_match_the_previous_algorithms(seed, shuffled, dbcs):
    table = _random_table(seed, 3000, shuffled=shuffled)
    database = LogDatabase.load([DbcAssignment(dbcs[0]), DbcAssignment(dbcs[1], 2)])
    view = LogView(LogFile(Path("synthetic.blf"), table, "BLF"), database)
    stamps = table.time_ns
    assert np.array_equal(view.row_times, stamps[view.order])
    for frame_filter in _FILTERS:
        rows = view.apply(frame_filter)
        assert np.array_equal(view.row_times, stamps[rows])
        pairs = pair_keys(table)[rows]
        reference = _ReferenceFixedIndex(stamps, rows, pairs)
        fresh = view.fixed_index()
        assert len(fresh) == len(reference)
        assert np.array_equal(fresh.pairs, reference.pairs)
        assert np.array_equal(fresh.first_rows(), reference.first_rows())
        # The pair-based constructor keeps working and agrees as well.
        direct = FixedIndex(stamps, rows, pairs)
        old_times = stamps[rows]
        for moment in _query_times(view):
            expected = reference.rows_at(moment)
            for index in (fresh, direct):
                got = index.rows_at(moment)
                assert np.array_equal(got[0], expected[0]) and np.array_equal(got[1], expected[1])
            assert view.position_at_time(moment) == max(int(np.searchsorted(old_times, moment, side="right")) - 1, 0)


@pytest.mark.parametrize("seed", [0, 1])
def test_pair_codes_are_dense_sorted_and_names_stay_per_frame(seed, dbcs):
    table = _random_table(seed, 2000, shuffled=True)
    database = LogDatabase.load([DbcAssignment(dbcs[0]), DbcAssignment(dbcs[1], 2)])
    view = LogView(LogFile(Path("synthetic.blf"), table, "BLF"), database)
    pairs = pair_keys(table)
    unique, inverse = np.unique(pairs, return_inverse=True)
    assert view.pair_codes.dtype == np.uint16
    assert np.array_equal(view.pair_values, unique)
    assert np.array_equal(view.pair_codes, inverse)
    assert np.array_equal(view.pair_values[view.pair_codes], pairs)
    named = 0
    for row in range(0, len(table), 7):
        key = int(table.arbitration_id[row]) | (0x80000000 if table.flags[row] & FLAG_EXTENDED else 0)
        expected = database.message_name(key, int(table.channel[row]))
        assert view.message_name(row) == expected
        named += bool(expected)
    assert named
    # A new database renames from the unique pairs only.
    view.set_database(LogDatabase())
    assert {view.message_name(row) for row in range(len(table))} == {""}


def test_dense_pair_codes_handle_empty_input_hash_growth_and_wide_codes():
    codes, values = dense_pair_codes(np.zeros(0, np.int64))
    assert codes.dtype == np.uint16 and len(codes) == 0 and len(values) == 0
    rng = np.random.default_rng(5)
    # Keys that differ only in the channel bits (multiples of 2**33) and in the extended bit.
    stride = np.arange(3000, dtype=np.int64) << 33
    pairs = rng.permutation(np.concatenate((stride, stride | (1 << 31), rng.integers(0, 2**40, 5000))))
    codes, values = dense_pair_codes(np.tile(pairs, 3))
    assert codes.dtype == np.uint16
    assert np.array_equal(values, np.unique(pairs))
    assert np.array_equal(values[codes], np.tile(pairs, 3))
    wide = rng.permutation(70_000).astype(np.int64) * 977 + 3
    codes, values = dense_pair_codes(np.concatenate((wide, wide[:1000])))
    assert codes.dtype == np.uint32 and len(values) == 70_000
    assert np.array_equal(values, np.sort(wide))
    assert np.array_equal(values[codes], np.concatenate((wide, wide[:1000])))
    # A fixed index built from 32-bit codes matches the reference.
    stamps = np.arange(len(codes), dtype=np.int64)
    rows = np.arange(len(codes), dtype=np.int64)
    fresh = FixedIndex.from_codes(stamps, rows, codes, values)
    reference = _ReferenceFixedIndex(stamps, rows, values[codes])
    assert np.array_equal(fresh.pairs, reference.pairs)
    for moment in (-1, 0, 500, 40_000, 71_000):
        assert all(np.array_equal(a, b) for a, b in zip(fresh.rows_at(moment), reference.rows_at(moment)))


def test_warm_up_compiles_the_view_kernels():
    from can_toolbox.canlog import warm_up

    warm_up()


def test_fixed_index_from_codes_rejects_indexes_it_cannot_cover():
    from can_toolbox.canlog.view import FixedIndex

    times = np.arange(4, dtype=np.int64)
    codes = np.zeros(4, np.uint16)
    values = np.asarray([7], np.int64)
    with pytest.raises(ValueError):
        FixedIndex.from_codes(times, np.asarray([0, 4]), codes, values)
    with pytest.raises(ValueError):
        FixedIndex.from_codes(times, np.asarray([0, 1]), np.asarray([0, 1, 0, 0], np.uint16), values)


def test_a_regex_finds_the_id_text_whatever_the_case_and_the_word_option(dbcs):
    view = LogView(_log(_messages()), LogDatabase.load([DbcAssignment(dbcs[0])]))
    for options in ({}, {"match_case": True}, {"whole_word": True}):
        assert len(_rows(view, "18ff", regex=True, **options)) == 1  # the extended frame 18FF0001x, by its ID text
