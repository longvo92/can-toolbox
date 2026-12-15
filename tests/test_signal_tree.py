"""The Signal Browser tree and the trace filter: descriptions, regex search and tooltips."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

pytest.importorskip("PySide6.QtWidgets")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import can  # noqa: E402
from PySide6.QtCore import QSettings, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from can_toolbox.canlog.database import DbcAssignment, LogDatabase  # noqa: E402
from can_toolbox.canlog.reader import LogFile, frames_from_messages  # noqa: E402
from can_toolbox.canlog.signals import CatalogEntry, SignalSource  # noqa: E402
from can_toolbox.canlog.view import FrameFilter, LogView  # noqa: E402
from can_toolbox.ui.logview.panels import (  # noqa: E402
    BROWSER_COLUMNS_KEY,
    BROWSER_REGEX_KEY,
    TRACE_REGEX_KEY,
    FilterBar,
    SignalBrowser,
)
from can_toolbox.ui.logview.signal_tree import DESCRIPTION_COLUMN, SIGNAL_COLUMN, SignalTree  # noqa: E402
from can_toolbox.ui.logview.trace import DATA_COLUMN, NAME_COLUMN, TraceModel  # noqa: E402
from can_toolbox.ui.widgets import TextBinder  # noqa: E402

pytestmark = pytest.mark.gui

_DBC = """VERSION ""
NS_ :
BS_:
BU_: ECU
BO_ 256 Engine: 8 ECU
 SG_ Rpm : 0|16@1+ (0.25,0) [0|16383] "rpm" ECU
 SG_ Gear : 16|3@1+ (1,0) [0|7] "" ECU
BO_ 512 Brake: 2 ECU
 SG_ Pressure : 0|12@1+ (0.1,0) [0|200] "bar" ECU
CM_ BO_ 256 "Engine data
sent every 10 ms";
CM_ SG_ 256 Rpm "Crankshaft speed,
filtered";
"""


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def settings(tmp_path):
    return QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)


@pytest.fixture
def view(tmp_path):
    dbc = tmp_path / "car.dbc"
    dbc.write_text(_DBC, encoding="ascii")
    messages = [can.Message(timestamp=1.0, arbitration_id=0x100, is_extended_id=False, data=bytes(8), channel=0),
                can.Message(timestamp=1.1, arbitration_id=0x200, is_extended_id=False, data=bytes(2), channel=0)]
    log = LogFile(Path("x.blf"), frames_from_messages(messages), "BLF")
    view = LogView(log, LogDatabase.load([DbcAssignment(dbc)]))
    view.apply(FrameFilter())
    return view


@pytest.fixture
def catalog(view):
    return SignalSource(view).catalog()


@pytest.fixture
def browser(app, settings, catalog):
    widget = SignalBrowser(TextBinder("en"), settings=settings)
    widget.populate(catalog)
    yield widget
    widget.deleteLater()
    app.processEvents()


def _visible(tree: SignalTree) -> dict[str, list[str]]:
    """Visible message rows with their visible signals."""
    shown = {}
    for index in range(tree.topLevelItemCount()):
        parent = tree.topLevelItem(index)
        if not parent.isHidden():
            shown[parent.text(SIGNAL_COLUMN).split("  [")[0]] = [
                parent.child(child).text(SIGNAL_COLUMN)
                for child in range(parent.childCount()) if not parent.child(child).isHidden()
            ]
    return shown


# -- Signal Browser: descriptions ----------------------------------------------------


def test_the_tree_shows_descriptions_on_one_line_with_the_original_as_tooltip(browser):
    tree = browser.tree
    engine = tree.topLevelItem(1)
    assert engine.text(SIGNAL_COLUMN).startswith("Engine")
    assert engine.text(DESCRIPTION_COLUMN) == "Engine data sent every 10 ms"
    assert engine.toolTip(DESCRIPTION_COLUMN) == "Engine data\nsent every 10 ms"
    rpm, gear = engine.child(0), engine.child(1)
    assert rpm.text(DESCRIPTION_COLUMN) == "Crankshaft speed, filtered"
    assert rpm.toolTip(DESCRIPTION_COLUMN) == "Crankshaft speed,\nfiltered"
    assert gear.text(DESCRIPTION_COLUMN) == "" and gear.toolTip(DESCRIPTION_COLUMN) == ""
    assert [tree.headerItem().text(column) for column in (0, 1)] == ["Signal", "Description"]
    assert not tree.isHeaderHidden()


def test_a_catalog_without_descriptions_still_fills_the_tree(app):
    tree = SignalTree()
    tree.populate([CatalogEntry(1, 0x100, "Engine", 5, ("Rpm", "Gear"))])
    parent = tree.topLevelItem(0)
    assert parent.text(DESCRIPTION_COLUMN) == "" and parent.child(1).text(DESCRIPTION_COLUMN) == ""
    tree.deleteLater()


def test_search_matches_names_and_descriptions_case_insensitively(browser):
    browser.search_input.setText("CRANKSHAFT")
    assert _visible(browser.tree) == {"Engine": ["Rpm"]}  # only the signal whose description hit
    browser.search_input.setText("sent every")
    assert _visible(browser.tree) == {"Engine": ["Rpm", "Gear"]}  # a message hit shows all its signals
    browser.search_input.setText("pressure")
    assert _visible(browser.tree) == {"Brake": ["Pressure"]}
    browser.search_input.setText("")
    assert set(_visible(browser.tree)) == {"Brake", "Engine"}


def test_the_description_column_hides_and_is_remembered(app, settings, catalog):
    first = SignalBrowser(TextBinder("en"), settings=settings)
    first.populate(catalog)
    assert first.tree.description_visible()  # shown by default
    first.tree.set_description_visible(False)
    first.tree.description_toggled.emit(False)
    assert settings.value(BROWSER_COLUMNS_KEY, type=str) == "[]"
    second = SignalBrowser(TextBinder("en"), settings=settings)
    assert not second.tree.description_visible()
    second.tree.set_description_visible(True)
    second.tree.description_toggled.emit(True)
    assert SignalBrowser(TextBinder("en"), settings=settings).tree.description_visible()
    for widget in (first, second):
        widget.deleteLater()


# -- Signal Browser: regex -----------------------------------------------------------


def test_regex_search_filters_by_name_or_description(browser):
    browser.regex_button.setChecked(True)
    browser.search_input.setText(r"^(rpm|gear)$")
    assert _visible(browser.tree) == {"Engine": ["Rpm", "Gear"]}
    browser.search_input.setText(r"^Pres\w+$")
    assert _visible(browser.tree) == {"Brake": ["Pressure"]}
    browser.search_input.setText(r"speed,\s+filtered")  # matches the one-line description
    assert _visible(browser.tree) == {"Engine": ["Rpm"]}


def test_an_invalid_regex_outlines_the_field_and_keeps_the_previous_result(browser):
    browser.regex_button.setChecked(True)
    browser.search_input.setText("^brake")
    before = _visible(browser.tree)
    assert before == {"Brake": ["Pressure"]}
    browser.search_input.setText("^brake(")
    assert browser.search_input.property("invalid") is True
    assert "missing )" in browser.search_input.toolTip()
    assert _visible(browser.tree) == before  # never filtered to nothing
    browser.search_input.setText("^eng")
    assert browser.search_input.property("invalid") is False
    assert _visible(browser.tree) == {"Engine": ["Rpm", "Gear"]}


def test_the_search_regex_state_is_remembered(app, settings, catalog):
    browser = SignalBrowser(TextBinder("en"), settings=settings)
    browser.regex_button.setChecked(True)
    assert settings.value(BROWSER_REGEX_KEY, type=bool) is True
    assert SignalBrowser(TextBinder("en"), settings=settings).regex_button.isChecked()
    browser.deleteLater()


# -- Trace filter regex --------------------------------------------------------------


@pytest.fixture
def bar(app, settings):
    widget = FilterBar(TextBinder("en"), settings=settings)
    yield widget
    widget.deleteLater()
    app.processEvents()


def test_the_trace_filter_regex_toggle_changes_the_syntax(bar, view):
    bar.set_search("^eng")
    assert view.apply(bar.current_filter()).tolist() == []  # substring syntax: no name contains "^eng"
    bar.regex_button.setChecked(True)
    assert view.apply(bar.current_filter()).tolist() == [0]
    bar.set_search(r"^2\d\d$")  # the ID text of Brake
    assert view.apply(bar.current_filter()).tolist() == [1]


def test_an_invalid_trace_regex_keeps_the_previous_filter(bar, view):
    bar.regex_button.setChecked(True)
    bar.set_search("^eng")
    assert view.apply(bar.current_filter()).tolist() == [0]
    bar.set_search("^eng(")
    frame_filter = bar.current_filter()
    assert bar.search_input.property("invalid") is True and "missing )" in bar.search_input.toolTip()
    assert view.apply(frame_filter).tolist() == [0]  # the previous result stays
    bar.set_search("brake")
    assert bar.search_input.property("invalid") is False
    assert view.apply(bar.current_filter()).tolist() == [1]


def test_the_trace_regex_state_is_remembered(app, settings):
    bar = FilterBar(TextBinder("en"), settings=settings)
    bar.regex_button.setChecked(True)
    assert settings.value(TRACE_REGEX_KEY, type=bool) is True
    other = FilterBar(TextBinder("en"), settings=settings)
    assert other.regex_button.isChecked()
    bar.deleteLater()
    other.deleteLater()


# -- Trace tooltips ------------------------------------------------------------------


def test_trace_tooltips_show_the_dbc_comments(app, view):
    model = TraceModel()
    model.set_rows(view, view.rows)
    model.expand(0)
    tip = Qt.ItemDataRole.ToolTipRole
    assert model.index(0, NAME_COLUMN).data(tip) == "Engine data\nsent every 10 ms"
    assert model.index(3, NAME_COLUMN).data(Qt.ItemDataRole.DisplayRole) == "Brake"
    assert model.index(3, NAME_COLUMN).data(tip) is None  # Brake has no comment
    rpm = model.index(1, NAME_COLUMN)
    assert rpm.data(Qt.ItemDataRole.DisplayRole) == "Rpm"
    lines = rpm.data(tip).split("\n")
    assert lines[0].startswith("Rpm: 0") and lines[1:] == ["Crankshaft speed,", "filtered"]
    gear_tip = model.index(2, DATA_COLUMN)  # a signal without a comment keeps its one-line tooltip
    assert model.index(2, NAME_COLUMN).data(Qt.ItemDataRole.DisplayRole) == "Gear"
    assert "\n" not in (gear_tip.data(tip) or "")


# -- Signal Browser: copy ----------------------------------------------------------------


def _select_brake_rpm_gear(tree):
    brake, engine = tree.topLevelItem(0), tree.topLevelItem(1)
    engine.setExpanded(True)
    for item in (engine.child(1), brake, engine.child(0)):  # selected out of order
        item.setSelected(True)


def test_ctrl_c_copies_the_selected_signal_and_message_names_in_list_order(browser):
    from PySide6.QtTest import QTest

    tree = browser.tree
    _select_brake_rpm_gear(tree)
    QApplication.clipboard().clear()
    QTest.keyClick(tree, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    assert QApplication.clipboard().text() == "Brake\nRpm\nGear"


def test_the_browser_menu_copies_names_or_whole_rows(browser):
    tree = browser.tree
    _select_brake_rpm_gear(tree)
    texts = []
    browser._exec_menu = lambda menu, _point: texts.append([a.text() for a in menu.actions()]) or next(
        action for action in menu.actions() if action.text() == "Copy Name")
    browser._show_menu(tree.visualItemRect(tree.topLevelItem(0)).center())
    assert texts[0][:2] == ["Copy Name", "Copy"]
    assert QApplication.clipboard().text() == "Brake\nRpm\nGear"

    browser._exec_menu = lambda menu, _point: next(action for action in menu.actions() if action.text() == "Copy")
    browser._show_menu(tree.visualItemRect(tree.topLevelItem(0)).center())
    rows = [line.split("\t") for line in QApplication.clipboard().text().splitlines()]
    assert rows[0][0].startswith("Brake  [") and rows[1] == ["Rpm", "Crankshaft speed, filtered"]
    assert rows[2] == ["Gear", ""]
    tree.set_description_visible(False)  # a hidden column is not copied
    browser._show_menu(tree.visualItemRect(tree.topLevelItem(0)).center())
    assert QApplication.clipboard().text().splitlines()[1:] == ["Rpm", "Gear"]


def test_the_browser_menu_copies_nothing_without_a_selection(browser):
    browser._exec_menu = lambda menu, _point: next(action for action in menu.actions() if action.text() == "Copy")
    QApplication.clipboard().setText("before")
    browser._show_menu(browser.tree.rect().center())
    assert QApplication.clipboard().text() == "before"


# -- Add to Graph from a message ---------------------------------------------------------


def test_a_selected_message_stands_for_all_its_signals(browser):
    tree = browser.tree
    brake, engine = tree.topLevelItem(0), tree.topLevelItem(1)
    engine.setSelected(True)
    assert [ref.signal for ref in tree.selected_refs()] == ["Rpm", "Gear"]
    # a signal of the same message too: no duplicate, and the order is the list's
    engine.setExpanded(True)
    engine.child(1).setSelected(True)
    brake.setSelected(True)
    assert [ref.signal for ref in tree.selected_refs()] == ["Pressure", "Rpm", "Gear"]


def test_a_message_adds_the_signals_a_search_hides_too(browser):
    tree = browser.tree
    tree.apply_filter("rpm")
    engine = next(tree.topLevelItem(i) for i in range(tree.topLevelItemCount())
                  if tree.topLevelItem(i).text(SIGNAL_COLUMN).startswith("Engine"))
    assert engine.child(1).isHidden()  # Gear does not match
    engine.setSelected(True)
    assert [ref.signal for ref in tree.selected_refs()] == ["Rpm", "Gear"]
