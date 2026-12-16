"""Signal definitions: one file (Excel, CSV, YAML, JSON or TXT) read into one model."""

from __future__ import annotations

from pathlib import Path

import pytest

from can_toolbox.blf_mat import definition_dbc, definition_tables
from can_toolbox.blf_mat.definitions import (
    DEFINITION_SUFFIXES,
    FIELD_NOTES,
    FIELD_RULES,
    ConfigError,
    Definitions,
    Element,
    Interface,
    load_definitions,
    safe_name,
    write_definitions,
)

SAMPLE = Definitions((
    Interface("VehicleInputs", "input", (
        Element("VehicleSpeed", "single", "VehicleSpeedCAN", "Vehicle", "/10"),
        Element("Gear", "uint8", "GearCAN", value_map=((0.0, 1.0), (4.0, 2.0), (7.0, 3.0))),
        Element("Enable", "boolean", constant=1.0),
        Element("Spare"),
    )),
    Interface("VehicleOutputs", "output", (
        Element("Torque", "single", "TorqueCAN", formula="*2", value_map=((5.0, 6.0),)),
        Element("Limit", "int16", constant=-3.5),
    )),
))


def _same(left: Definitions, right: Definitions) -> None:
    assert left.interfaces == right.interfaces


@pytest.mark.parametrize("suffix", DEFINITION_SUFFIXES)
def test_every_format_round_trips_the_same_definitions(tmp_path, suffix):
    target = tmp_path / f"defs{suffix}"
    write_definitions(target, SAMPLE)
    loaded = load_definitions(target)
    _same(loaded, SAMPLE)
    assert loaded.source == target


def test_side_selects_the_interfaces_of_one_side():
    assert [interface.name for interface in SAMPLE.side("output")] == ["VehicleOutputs"]


def _yaml(tmp_path: Path, elements: str, extra: str = "") -> Path:
    path = tmp_path / "defs.yaml"
    path.write_text(f"{extra}interfaces:\n  - name: Bus\n    side: input\n    elements:\n{elements}", encoding="utf-8")
    return path


@pytest.mark.parametrize(("element", "message"), [
    ("      - {element: A, message: Msg}\n", "'message' needs a 'can_signal'"),
    ("      - {element: A, formula: '*2'}\n", "'formula' needs a 'can_signal'"),
    ("      - {element: A, value_map: {0: 1}}\n", "'value_map' needs a 'can_signal'"),
    ("      - {element: A, can_signal: S, constant: 1}\n", "'constant' cannot be combined with 'can_signal'"),
    ("      - {element: A, formula: '*2', constant: 1}\n", "'constant' cannot be combined with 'formula'"),
    ("      - {element: A, can_signal: S, status_mapping: {0: 1}}\n", "unknown key 'status_mapping'"),
    ("      - {element: A, value: 1}\n", "unknown key 'value'"),
    ("      - {element: A, can_signal: S, formula: \"__import__('os')\"}\n", "Invalid signal formula"),
    ("      - {element: A, can_signal: S, formula: '5'}\n", "must use the signal"),
    ("      - {element: A, can_signal: S, value_map: {0: x}}\n", "must be a number"),
    ("      - {element: '1A'}\n", "MATLAB identifier"),
    ("      - {element: A, dtype: string}\n", "unknown datatype"),
    ("      - {element: A}\n      - {element: a}\n", "already defined"),
])
def test_a_wrong_entry_is_refused_with_its_reason(tmp_path, element, message):
    with pytest.raises(ConfigError, match=message):
        load_definitions(_yaml(tmp_path, element))


@pytest.mark.parametrize("extra", ["version: 2\n", "input_mappings: []\n", "excel_skip_keywords: [x]\n"])
def test_documents_of_earlier_releases_are_refused(tmp_path, extra):
    with pytest.raises(ConfigError, match="version|unknown key"):
        load_definitions(_yaml(tmp_path, "      - {element: A}\n", extra))


def test_dtype_aliases_are_stored_normalized_and_disabled_entries_dropped(tmp_path):
    loaded = load_definitions(_yaml(
        tmp_path, "      - {element: A, dtype: float32}\n      - {element: B, enabled: false}\n"))
    assert loaded.interfaces[0].elements == (Element("A", "single"),)


def test_txt_reports_the_line_that_is_wrong(tmp_path):
    bad = tmp_path / "defs.txt"
    bad.write_text("[input]\nBus.Value: single\n    nonsense = 1\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="defs.txt:3: unknown option"):
        load_definitions(bad)
    bad.write_text("Bus.Value: single\n", encoding="utf-8")
    with pytest.raises(ConfigError, match=r"defs.txt:1: .*\[input\] or \[output\]"):
        load_definitions(bad)


def _inputs_only() -> Definitions:
    return Definitions((Interface("Bus", "input", (Element("A"),)),))


@pytest.mark.parametrize("suffix", [".yaml", ".json", ".txt"])
def test_text_formats_leave_every_field_to_fill_in(tmp_path, suffix):
    path = tmp_path / f"defs{suffix}"
    write_definitions(path, _inputs_only())
    text = path.read_text(encoding="utf-8")
    for key in ("can_signal", "message", "formula", "value_map", "constant", "enabled"):
        assert key in text
    assert "output" in text  # a place to add the other side
    assert load_definitions(path).interfaces == _inputs_only().interfaces  # blanks are not elements


@pytest.mark.parametrize("suffix", [".yaml", ".json"])
def test_the_blank_output_entry_is_filled_in_place(tmp_path, suffix):
    path = tmp_path / f"defs{suffix}"
    write_definitions(path, _inputs_only())
    text = path.read_text(encoding="utf-8")
    blank_name, blank_element = ('name: \'\'', 'element: \'\'') if suffix == ".yaml" else (
        '"name": ""', '"element": ""')
    assert text.count(blank_name) == 1
    text = text.replace(blank_name, blank_name[:-2] + ("Out" if suffix == ".yaml" else '"Out"'))
    text = text.replace(blank_element, blank_element[:-2] + ("B" if suffix == ".yaml" else '"B"'))
    path.write_text(text, encoding="utf-8")
    assert load_definitions(path).side("output") == (Interface("Out", "output", (Element("B"),)),)


def test_a_half_filled_blank_entry_is_refused(tmp_path):
    with pytest.raises(ConfigError, match="element name"):
        load_definitions(_yaml(tmp_path, "      - {element: '', can_signal: S}\n"))


def test_an_empty_file_and_an_unknown_suffix_are_refused(tmp_path):
    empty = tmp_path / "defs.yaml"
    empty.write_text("interfaces: []\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="no signal definitions"):
        load_definitions(empty)
    other = tmp_path / "defs.ini"
    other.write_text("x", encoding="utf-8")
    with pytest.raises(ConfigError, match=r"\.csv"):
        load_definitions(other)
    with pytest.raises(ConfigError, match="does not exist"):
        load_definitions(tmp_path / "gone.yaml")


def test_safe_name_makes_unique_matlab_names():
    used: set[str] = set()
    assert safe_name("1st signal", used) == "Signal_1st_signal"
    assert safe_name("Speed", used) == "Speed" and safe_name("speed", used) == "speed_2"
    assert len(safe_name("x" * 80, used)) == 63


# -- tables: Excel and CSV -----------------------------------------------------------


def test_columns_are_read_by_name_and_notes_columns_are_ignored(tmp_path):
    from tests.workbooks import write_workbook

    path = write_workbook(tmp_path / "defs.xlsx", {"Inputs": [
        ["Notes", "Data Element", "CAN Signal", "Interface", "Value Map"],
        ["keep", "Gear", "GearCAN", "Bus", "4=2"],
        ["only a note", "", "", "", ""],
    ]})
    assert load_definitions(path).interfaces == (
        Interface("Bus", "input", (Element("Gear", can_signal="GearCAN", value_map=((4.0, 2.0),)),)),)


@pytest.mark.parametrize("value_map", ["4:2", "4", "4=2=1"])
def test_a_value_map_is_written_as_can_equals_model_only(tmp_path, value_map):
    path = tmp_path / "defs.csv"
    path.write_text(f"Side,Interface,Data Element,CAN Signal,Value Map\ninput,Bus,Gear,GearCAN,{value_map}\n",
                    encoding="utf-8")
    with pytest.raises(ConfigError, match="CAN=model|must be a number"):
        load_definitions(path)


def test_rows_the_user_adds_in_excel_keep_their_text(tmp_path):
    from openpyxl import load_workbook

    path = tmp_path / "defs.xlsx"
    write_definitions(path, SAMPLE)
    book = load_workbook(path)
    for name in ("Inputs", "Outputs"):
        sheet = book[name]
        titles = [cell.value for cell in sheet[1]]
        for title in ("Formula", "Value Map"):
            column = sheet.cell(row=1, column=titles.index(title) + 1).column_letter
            assert sheet.column_dimensions[column].number_format == "@"


@pytest.mark.parametrize(("rows", "message"), [
    ([["Interface", "CAN Signal"], ["Bus", "S"]], "needs the columns Interface, Data Element"),
    ([["Interface", "Data Element", "Message", "message"], ["Bus", "A", "", ""]], "column 'Message' twice"),
    ([["Interface", "Data Element"], ["Bus", ""]], r"\[Inputs\]:2: "),
])
def test_a_wrong_sheet_says_where(tmp_path, rows, message):
    from tests.workbooks import write_workbook

    path = write_workbook(tmp_path / "defs.xlsx", {"Inputs": rows})
    with pytest.raises(ConfigError, match=message):
        load_definitions(path)


def test_a_workbook_without_inputs_or_outputs_sheet_is_refused(tmp_path):
    from tests.workbooks import write_workbook

    path = write_workbook(tmp_path / "defs.xlsx", {"Sheet1": [["Interface"], ["Bus"]]})
    with pytest.raises(ConfigError, match="'Inputs' or an 'Outputs' sheet"):
        load_definitions(path)


def test_csv_with_semicolons_and_quoted_value_maps_is_read(tmp_path):
    path = tmp_path / "defs.csv"
    path.write_text('Side;Interface;Data Element;CAN Signal;Value Map\nInputs;Bus;Gear;GearCAN;"0=1; 4=2"\n',
                    encoding="utf-8")
    assert load_definitions(path).interfaces[0].elements[0].value_map == ((0.0, 1.0), (4.0, 2.0))


def test_csv_is_written_for_excel_and_refused_in_another_encoding(tmp_path):
    path = tmp_path / "defs.csv"
    write_definitions(path, SAMPLE)
    assert path.read_bytes().startswith(b"\xef\xbb\xbfSide,Interface,")
    path.write_bytes("Side,Interface,Data Element\ninput,Bus,Đo\n".encode("utf-16"))
    with pytest.raises(ConfigError, match="CSV UTF-8"):
        load_definitions(path)


def test_csv_needs_a_side(tmp_path):
    path = tmp_path / "defs.csv"
    path.write_text("Interface,Data Element\nBus,A\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="needs the columns Side"):
        load_definitions(path)
    path.write_text("Side,Interface,Data Element\nboth,Bus,A\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="'input' or 'output'"):
        load_definitions(path)


def test_a_sheet_past_the_excel_row_limit_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(definition_tables, "EXCEL_MAX_ROWS", 3)
    with pytest.raises(ConfigError, match="row limit"):
        write_definitions(tmp_path / "big.xlsx", SAMPLE)
    assert not (tmp_path / "big.xlsx").exists()


# -- notes for the person filling the file in --------------------------------------------


def test_a_workbook_explains_every_column_and_the_rules(tmp_path):
    from openpyxl import load_workbook

    path = tmp_path / "defs.xlsx"
    write_definitions(path, SAMPLE)
    book = load_workbook(path)
    assert book.sheetnames == ["Inputs", "Outputs", "Help"] and book.active.title == "Inputs"
    assert all(cell.comment is not None for cell in book["Inputs"][1])
    text = "\n".join(str(cell.value) for row in book["Help"].iter_rows() for cell in row if cell.value)
    for title, _key, note in FIELD_NOTES:
        assert title in text and note in text
    for rule in FIELD_RULES:
        assert rule in text
    _same(load_definitions(path), SAMPLE)  # the Help sheet is not read


@pytest.mark.parametrize("suffix", [".yaml", ".txt"])
def test_formats_with_comments_explain_every_key_and_the_rules(tmp_path, suffix):
    path = tmp_path / f"defs{suffix}"
    write_definitions(path, SAMPLE)
    comments = "\n".join(line for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("#"))
    for _title, key, note in FIELD_NOTES:
        assert f"# {key}: {note}" in comments
    for rule in FIELD_RULES:
        assert rule in comments


@pytest.mark.parametrize("suffix", [".yaml", ".txt", ".xlsx"])
def test_the_notes_follow_the_translator(tmp_path, suffix):
    path = tmp_path / f"defs{suffix}"
    write_definitions(path, SAMPLE, tr=lambda text: f"<{text}>")
    if suffix == ".xlsx":
        from openpyxl import load_workbook

        written = str(load_workbook(path)["Help"]["B2"].value)
    else:
        written = path.read_text(encoding="utf-8")
    assert f"<{FIELD_NOTES[0][2]}>" in written
    _same(load_definitions(path), SAMPLE)


def test_every_note_has_a_vietnamese_text():
    from can_toolbox.i18n import VI

    missing = [text for text in (*(note for _title, _key, note in FIELD_NOTES), *FIELD_RULES) if text not in VI]
    assert not missing


# -- against the DBCs ------------------------------------------------------------------


def _dbc(path: Path, message: str, frame_id: int) -> Path:
    path.write_text(
        'VERSION ""\nNS_ :\nBS_:\nBU_: ECU\n'
        f"BO_ {frame_id} {message}: 8 ECU\n"
        ' SG_ Flag : 0|1@1+ (1,0) [0|1] "" ECU\n'
        ' SG_ Speed : 8|16@1+ (0.1,0) [0|6553] "km/h" ECU\n'
        ' SG_ Offset : 24|16@1- (1,0) [-32768|32767] "" ECU\n',
        encoding="ascii",
    )
    return path


def test_unknown_names_are_listed_for_both_sides(tmp_path):
    dbc = _dbc(tmp_path / "a.dbc", "Msg", 256)
    bad = tmp_path / "bad.dbc"
    bad.write_text("BO_ not a database", encoding="ascii")
    definitions = Definitions((
        Interface("In", "input", (
            Element("A", can_signal="speed", message="msg"),
            Element("B", can_signal="Nope"),
            Element("C"),
        )),
        Interface("Out", "output", (
            Element("D", can_signal="Speed", message="Other"),
            Element("E", constant=1.0),
        )),
    ))
    check = definition_dbc.check_references(definitions, [dbc, bad])
    assert [(item.side, item.element, item.reason) for item in check.unknown] == [
        ("input", "B", "signal"), ("output", "D", "message")]
    assert check.skipped_dbcs == ("bad.dbc",)
    other = _dbc(tmp_path / "b.dbc", "Other", 512)
    other.write_text(other.read_text().replace("SG_ Speed", "SG_ Rpm"), encoding="ascii")
    check = definition_dbc.check_references(definitions, [dbc, other])
    assert [item.reason for item in check.unknown] == ["signal", "signal_in_message"]
    with pytest.raises(RuntimeError, match="No DBC"):
        definition_dbc.check_references(definitions, [bad])


def test_the_example_lists_every_signal_of_every_dbc(tmp_path):
    first = _dbc(tmp_path / "a.dbc", "Msg", 256)
    second = _dbc(tmp_path / "b.dbc", "Msg", 512)
    example = definition_dbc.example_definitions([first, second])
    assert [(interface.name, interface.side) for interface in example.interfaces] == [
        ("Msg", "input"), ("Msg_2", "input")]
    assert example.interfaces[0].elements == (
        Element("Flag", "boolean", "Flag", "Msg"),
        Element("Speed", "double", "Speed", "Msg"),
        Element("Offset", "int16", "Offset", "Msg"),
    )
    for suffix in (".xlsx", ".csv", ".yaml", ".json", ".txt"):
        target = tmp_path / f"example{suffix}"
        write_definitions(target, example)
        _same(load_definitions(target), example)
    one, two = tmp_path / "one.csv", tmp_path / "two.csv"
    write_definitions(one, example)
    write_definitions(two, definition_dbc.example_definitions([first, second]))
    assert one.read_bytes() == two.read_bytes()


def test_without_a_dbc_the_example_is_a_few_sample_rows(tmp_path):
    example = definition_dbc.example_definitions([])
    target = tmp_path / "sample.txt"
    write_definitions(target, example)
    _same(load_definitions(target), example)
    assert {interface.side for interface in example.interfaces} == {"input", "output"}


EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "blf"


def test_the_shipped_examples_load_and_agree():
    loaded = [load_definitions(EXAMPLES / f"signal_definitions.example{suffix}")
              for suffix in (".yaml", ".csv", ".txt")]
    assert loaded[0].interfaces == loaded[1].interfaces == loaded[2].interfaces
    assert {interface.side for interface in loaded[0].interfaces} == {"input", "output"}


@pytest.mark.parametrize("error", ["#N/A", "#REF!", "#NAME?", "#VALUE!"])
def test_an_excel_error_in_a_cell_is_refused_not_read_as_blank(tmp_path, error):
    from tests.workbooks import write_workbook

    path = write_workbook(tmp_path / "defs.xlsx", {"Inputs": [
        ["Interface", "Data Element", "CAN Signal", "Notes"],
        ["Bus", "A", "S", "#N/A"],  # a column that is not read may hold anything
        ["Bus", "B", error, ""],
    ]})
    with pytest.raises(ConfigError, match=r"\[Inputs\]:3: .*CAN Signal"):
        load_definitions(path)


@pytest.mark.parametrize(("value", "kept"), [
    ("", True), ("TRUE", True), ("yes", True), ("1", True),
    ("FALSE", False), ("No", False), ("0", False),
])
def test_enabled_reads_the_usual_words(tmp_path, value, kept):
    path = tmp_path / "defs.csv"
    path.write_text(f"Side,Interface,Data Element,Enabled\ninput,Bus,A,\ninput,Bus,B,{value}\n", encoding="utf-8")
    assert [element.name for element in load_definitions(path).interfaces[0].elements] == ["A", "B"][:1 + kept]


@pytest.mark.parametrize("value", ["OFF", "FLASE", "N"])
def test_another_word_in_enabled_is_refused(tmp_path, value):
    path = tmp_path / "defs.csv"
    path.write_text(f"Side,Interface,Data Element,Enabled\ninput,Bus,A,{value}\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="defs.csv:2: Enabled must be TRUE or FALSE"):
        load_definitions(path)
