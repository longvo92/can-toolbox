"""The DBC lookup engine: what a DBC defines, found with a find-bar query (case, whole word, regex)."""

from __future__ import annotations

import os

import pytest

from can_toolbox.canlog.database import clear_dbc_cache
from can_toolbox.canlog.dbc_lookup import Query, QueryError, build_index, search

EXTENDED_ID = 0x18FF1234

VEHICLE = f"""VERSION ""

NS_ :

BS_:

BU_: ECU Dash

BO_ 1024 Gearbox: 8 ECU
 SG_ Gear : 0|4@1+ (1,0) [0|8] "" Dash
 SG_ Speed_Kph : 8|16@1+ (0.1,0) [0|250] "km/h" Dash

BO_ {EXTENDED_ID | 0x80000000} Body_Ext: 8 Dash
 SG_ Door_Open : 0|1@1+ (1,0) [0|1] "" ECU

BO_ 100 Empty_Msg: 8 ECU

CM_ BO_ 1024 "Gearbox state, sent every cycle";
CM_ SG_ 1024 Gear "Selected gear of the transmission";
VAL_ 1024 Gear 0 "Neutral" 1 "First" 8 "Reverse" ;
BA_DEF_ BO_ "GenMsgCycleTime" INT 0 65535;
BA_DEF_DEF_ "GenMsgCycleTime" 0;
BA_ "GenMsgCycleTime" BO_ 1024 20;
"""


@pytest.fixture(autouse=True)
def _fresh_cache():
    clear_dbc_cache()
    yield
    clear_dbc_cache()


@pytest.fixture
def vehicle(tmp_path):
    path = tmp_path / "vehicle.dbc"
    path.write_text(VEHICLE, encoding="utf-8")
    return str(path)


@pytest.fixture
def index(vehicle):
    return build_index([(vehicle, 0)])


def _names(hits):
    return [(hit.row.message, hit.row.signal) for hit in hits]


def test_every_signal_and_every_message_without_signals_is_a_row(index):
    assert [(row.message, row.signal) for row in index.rows] == [
        ("Gearbox", "Gear"), ("Gearbox", "Speed_Kph"), ("Body_Ext", "Door_Open"), ("Empty_Msg", "")]
    assert index.errors == ()
    (file,) = index.files
    assert (file.name, file.messages, file.signals, file.channels) == ("vehicle.dbc", 3, 3, (0,))


def test_a_row_carries_what_the_detail_shows(index):
    gear = index.rows[0]
    assert (gear.id_hex, gear.frame_id, gear.extended, gear.length) == ("0x400", 1024, False, 8)
    assert (gear.start, gear.size, gear.scale, gear.minimum, gear.maximum) == (0, 4, 1.0, 0.0, 8.0)
    assert gear.senders == ("ECU",) and gear.receivers == ("Dash",)
    assert gear.choices == ((0, "Neutral"), (1, "First"), (8, "Reverse"))
    assert gear.comment == "Selected gear of the transmission"
    assert gear.message_comment == "Gearbox state, sent every cycle"
    assert ("GenMsgCycleTime", "20") in gear.attributes and gear.cycle_time == 20
    assert index.rows[1].unit == "km/h"
    extended = index.rows[2]
    assert extended.extended and extended.frame_id == EXTENDED_ID and extended.id_hex == "0x18FF1234"


def test_an_empty_query_lists_every_row_with_no_match_to_show(index):
    hits = search(index.rows, Query())
    assert len(hits) == len(index.rows) and all(hit.fields == () for hit in hits)


@pytest.mark.parametrize("text, found", [
    ("reverse", [("Gearbox", "Gear")]),  # the value table, any case
    ("8 = Rev", [("Gearbox", "Gear")]),  # the value and its name, as the table is written
    ("transmission", [("Gearbox", "Gear")]),  # a signal comment
    ("every cycle", [("Gearbox", "Gear"), ("Gearbox", "Speed_Kph")]),  # a message comment: all its signals
    ("km/h", [("Gearbox", "Speed_Kph")]),  # the unit
    ("0x400", [("Gearbox", "Gear"), ("Gearbox", "Speed_Kph")]),  # the ID in hex
    ("1024", [("Gearbox", "Gear"), ("Gearbox", "Speed_Kph")]),  # ... and in decimal
    ("18ff1234", [("Body_Ext", "Door_Open")]),  # hex without the prefix, any case
    ("dash", [("Gearbox", "Gear"), ("Gearbox", "Speed_Kph"), ("Body_Ext", "Door_Open")]),  # sender and receiver
    ("GenMsgCycleTime = 20", [("Gearbox", "Gear"), ("Gearbox", "Speed_Kph")]),  # an attribute
    ("empty", [("Empty_Msg", "")]),  # a message with no signals
    ("vehicle.dbc", []),  # the file is picked by the scope, its name never buries the real hits
    ("nothing like this", []),
])
def test_the_text_is_found_in_every_field_of_a_row(index, text, found):
    assert _names(search(index.rows, Query(text))) == found


def test_a_hit_says_where_the_text_was_found(index):
    (hit,) = search(index.rows, Query("reverse"))
    assert [(field.label, field.text) for field in hit.fields] == [("Value table", "8 = Reverse")]
    assert hit.fields[0].spans == ((4, 11),)
    assert [field.label for field in hit.elsewhere({"Signal", "Message", "ID"})] == ["Value table"]
    (hit,) = search(index.rows, Query("gear", whole_word=True))
    assert hit.spans("Signal", "Gear") == ((0, 4),) and hit.spans("Signal", "Other") == ()


def test_match_case_is_off_unless_asked(index):
    assert len(search(index.rows, Query("GEAR"))) == 2  # Gear itself and the other signal of Gearbox
    assert _names(search(index.rows, Query("GEAR", match_case=True))) == []
    assert _names(search(index.rows, Query("Gear", match_case=True)))


def test_whole_word_does_not_match_inside_a_word(index):
    assert _names(search(index.rows, Query("Gear", whole_word=True))) == [("Gearbox", "Gear")]  # not Gearbox
    assert _names(search(index.rows, Query("Kph", whole_word=True))) == []  # an underscore joins words
    assert _names(search(index.rows, Query("km/h", whole_word=True))) == [("Gearbox", "Speed_Kph")]


def test_a_regular_expression_is_searched_in_each_field(index):
    assert _names(search(index.rows, Query(r"^Door_\w+$", regex=True))) == [("Body_Ext", "Door_Open")]
    assert _names(search(index.rows, Query(r"^\d+ = (Neutral|First)$", regex=True))) == [("Gearbox", "Gear")]
    assert _names(search(index.rows, Query(r"Gear|Door", regex=True, whole_word=True))) == [("Gearbox", "Gear")]
    assert _names(search(index.rows, Query("km/h|0x18", regex=True)))  # the pattern is one alternation


def test_the_special_characters_of_a_plain_text_mean_themselves(index):
    assert _names(search(index.rows, Query("*"))) == []  # no row has a star
    assert _names(search(index.rows, Query("(", regex=False))) == []


def test_a_bad_regular_expression_is_an_error_not_an_empty_result(index):
    with pytest.raises(QueryError, match="unterminated|missing"):
        search(index.rows, Query("(abc", regex=True))
    with pytest.raises(QueryError):
        Query("[", regex=True).pattern()


def test_a_pattern_that_matches_nothing_but_the_empty_text_finds_nothing(index):
    assert _names(search(index.rows, Query("^$", regex=True))) == []
    assert _names(search(index.rows, Query("(?=G)", regex=True))) == []  # a look-ahead matches no text


def test_rows_of_picks_the_files(tmp_path, vehicle):
    other = tmp_path / "other.dbc"
    other.write_text(VEHICLE.replace("Gearbox", "Engine"), encoding="utf-8")
    index = build_index([(vehicle, 1), (str(other), 2)])
    assert [file.name for file in index.files] == ["vehicle.dbc", "other.dbc"]
    assert {row.dbc for row in index.rows_of(None)} == {"vehicle.dbc", "other.dbc"}
    assert {row.dbc for row in index.rows_of([str(other)])} == {"other.dbc"}
    assert {hit.row.message for hit in search(index.rows_of([vehicle]), Query("box"))} == {"Gearbox"}
    assert index.rows_of([]) == ()


def test_a_file_assigned_to_several_channels_is_listed_once(vehicle):
    other_spelling = os.path.join(os.path.dirname(vehicle), "sub", "..", os.path.basename(vehicle))  # same file, on any OS
    index = build_index([(vehicle, 2), (vehicle, 1), (other_spelling, 0)])
    assert len(index.files) == 1 and index.files[0].channels == (0, 1, 2)
    assert len(index.rows) == 4


def test_a_file_that_cannot_be_read_is_reported_and_the_others_are_still_indexed(tmp_path, vehicle):
    broken = tmp_path / "broken.dbc"
    broken.write_text("BO_ nonsense", encoding="utf-8")
    index = build_index([(str(broken), 0), (str(tmp_path / "gone.dbc"), 0), (vehicle, 0)])
    assert [file.name for file in index.files] == ["vehicle.dbc"]
    assert len(index.errors) == 2 and index.errors[0].startswith("broken.dbc: ")
    assert index.errors[1].startswith("gone.dbc: ")
    assert len(index.rows) == 4


def test_a_cancelled_build_stops_between_files(vehicle):
    index = build_index([(vehicle, 0)], cancelled=lambda: True)
    assert index.files == () and index.rows == ()


def test_an_anchored_pattern_is_tried_on_each_field_not_on_the_joined_text(index):
    assert _names(search(index.rows, Query("^Gear$", regex=True))) == [("Gearbox", "Gear")]
    assert _names(search(index.rows, Query("^Gearbox$", regex=True))) == [("Gearbox", "Gear"), ("Gearbox", "Speed_Kph")]
    assert _names(search(index.rows, Query(r"(?<=^)Door", regex=True))) == [("Body_Ext", "Door_Open")]


def test_a_pattern_cannot_match_across_two_fields(index):
    assert _names(search(index.rows, Query(r"vehicle\.dbc\sGearbox", regex=True))) == []
    assert _names(search(index.rows, Query(r"Gearbox\s0x400", regex=True))) == []
    assert _names(search(index.rows, Query("Gearbox\n0x400"))) == []  # a pasted line break matches nothing


def test_the_fields_of_a_hit_are_worked_out_on_demand(index):
    hits = search(index.rows, Query("gear"))
    assert hits[0]._fields is None  # nothing computed for a result nobody looks at
    assert {field.label for field in hits[0].fields} == {"Message", "Signal", "Message comment", "Comment"}
    assert hits[0]._fields is not None


def test_a_regex_that_backtracks_forever_is_stopped_instead_of_freezing_the_search(tmp_path, monkeypatch):
    from can_toolbox.canlog import dbc_lookup

    dbc = tmp_path / "long.dbc"
    dbc.write_text(
        'VERSION ""\nNS_ :\nBS_:\nBU_: ECU\nBO_ 256 Engine: 8 ECU\n SG_ Rpm : 0|16@1+ (1,0) [0|100] "rpm" ECU\n'
        f'CM_ SG_ 256 Rpm "{"a" * 40}!";\n', encoding="utf-8")
    index = build_index([(str(dbc), 0)])
    monkeypatch.setattr(dbc_lookup, "MATCH_TIMEOUT", 0.05)
    import time

    start = time.perf_counter()
    with pytest.raises(QueryError, match="too long"):
        search(index.rows, Query("(a|aa)+$", regex=True))  # exponential in a backtracking engine
    assert time.perf_counter() - start < 5
    assert len(search(index.rows, Query("rpm"))) == 1  # an ordinary search is unaffected
