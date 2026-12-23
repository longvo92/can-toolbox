"""DBC Lookup in the window: a find bar over the DBC Files list, results with highlight and detail, Add to Graph."""
# ruff: noqa: F811 - the window fixtures are imported from test_graph_view and requested by name

from __future__ import annotations

import pathlib

import pytest

pytest.importorskip("PySide6.QtCore")
from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl  # noqa: E402
from PySide6.QtGui import QDropEvent, QInputMethodEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from can_toolbox.ui import theme as app_theme  # noqa: E402
from can_toolbox.ui.logview.dbc_lookup_panel import SEARCH_DELAY_MS, DbcLookupPanel  # noqa: E402
from can_toolbox.ui.logview.dbc_set import DbcSet  # noqa: E402
from can_toolbox.ui.widgets import TextBinder  # noqa: E402
from tests.test_dbc_lookup import VEHICLE  # noqa: E402
from tests.test_graph_view import GEAR, app, legacy, long_log, settings, window  # noqa: E402, F401 - fixtures
from tests.test_logview_window import wait_until  # noqa: E402

pytestmark = pytest.mark.gui


def _settle(panel):
    """Wait for the index worker and let the queued signals through."""
    if panel.worker is not None:
        panel.worker.wait(10_000)
    QApplication.processEvents()
    QApplication.processEvents()


def _type(panel, text):
    panel.field.setText(text)
    panel.search()


def _names(panel):
    return [(hit.row.message, hit.row.signal) for hit in panel.model.hits]


@pytest.fixture
def dbc_file(tmp_path):
    path = tmp_path / "vehicle.dbc"
    path.write_text(VEHICLE, encoding="utf-8")
    return str(path)


@pytest.fixture
def panel(app, dbc_file):
    dbcs = DbcSet([(dbc_file, 0)])
    widget = DbcLookupPanel(dbcs, TextBinder("en"))
    widget.resize(900, 700)
    widget.show()
    widget.activate()
    _settle(widget)
    yield widget
    widget.close()
    widget.deleteLater()
    app.processEvents()


def test_without_a_dbc_file_the_panel_says_how_to_add_one(app):
    widget = DbcLookupPanel(DbcSet(), TextBinder("en"))
    widget.show()
    widget.activate()
    _settle(widget)
    assert "No DBC files" in widget.summary.text() and widget.model.rowCount() == 0
    assert widget.scope.count() == 1
    widget.close()


def test_opening_lists_everything_the_files_define(panel):
    assert _names(panel) == [("Gearbox", "Gear"), ("Gearbox", "Speed_Kph"), ("Body_Ext", "Door_Open"),
                             ("Empty_Msg", "")]
    assert panel.summary.text() == "Results: 4  ·  Messages: 3"
    assert [panel.scope.itemText(i) for i in range(panel.scope.count())] == ["All DBC files", "vehicle.dbc"]


def test_typing_filters_after_a_short_pause_and_selects_the_first_result(panel):
    panel.field.setText("door")
    assert panel._timer.isActive()  # not on every key: the search waits for the typing to pause
    panel.search()
    assert _names(panel) == [("Body_Ext", "Door_Open")]
    assert panel.current_row().signal == "Door_Open"
    assert panel.detail._values["receivers"].text() == "ECU"
    assert set(panel.detail._values) == {"length", "senders", "cycle", "position", "scaling", "range", "receivers",
                                         "multiplex", "attributes"}  # nothing the table already shows
    assert not panel.detail.values_box.isVisibleTo(panel)  # Door_Open has no value table


def test_enter_searches_at_once(panel):
    panel.field.setText("door")
    assert panel._timer.isActive() and len(panel.model.hits) == 4  # the pause has not run out yet
    QTest.keyClick(panel.field, Qt.Key.Key_Return)
    assert _names(panel) == [("Body_Ext", "Door_Open")] and not panel._timer.isActive()


def test_text_the_input_method_is_still_composing_is_searched(panel):
    """A Windows keyboard that composes (Vietnamese Telex, Japanese, ...) leaves the typed letters as a preedit
    string: ``text()`` stays empty until they are committed, and the table kept listing everything."""
    panel.field.setFocus()
    QApplication.sendEvent(panel.field, QInputMethodEvent("door", []))
    assert panel.field.text() == "" and panel._timer.isActive()
    QTest.qWait(SEARCH_DELAY_MS * 3)
    assert _names(panel) == [("Body_Ext", "Door_Open")]
    commit = QInputMethodEvent()
    commit.setCommitString("door")
    QApplication.sendEvent(panel.field, commit)
    QTest.qWait(SEARCH_DELAY_MS * 3)
    assert panel.field.text() == "door" and _names(panel) == [("Body_Ext", "Door_Open")]
    panel.field.clear()
    QApplication.sendEvent(panel.field, QInputMethodEvent("do", []))
    QApplication.sendEvent(panel.field, QInputMethodEvent("", []))  # the composition was cancelled
    QTest.qWait(SEARCH_DELAY_MS * 3)
    assert panel.field.search_text() == "" and len(panel.model.hits) == 4


def test_composed_letters_go_at_the_cursor_and_a_new_text_ends_the_composition(panel):
    panel.field.setFocus()
    panel.field.setText("dr")
    panel.field.setCursorPosition(1)
    QApplication.sendEvent(panel.field, QInputMethodEvent("oo", []))
    assert panel.field.search_text() == "door"
    panel.field.setText("x")
    assert panel.field.search_text() == "x"


def test_a_search_that_fails_says_so_instead_of_keeping_the_old_list(panel, monkeypatch):
    import can_toolbox.canlog.dbc_lookup as engine

    def broken(rows, query):
        raise RuntimeError("boom")

    monkeypatch.setattr(engine, "search", broken)
    panel.field.setText("door")
    panel.search()
    assert "boom" in panel.summary.text() and panel.model.hits == []


def test_the_value_table_is_searched_and_shown_as_the_reason(panel):
    _type(panel, "reverse")
    assert _names(panel) == [("Gearbox", "Gear")]
    model = panel.model
    assert model.cell(0, 6)[0] == "Value table: 8 = Reverse"
    assert model.cell(0, 6)[1] == ((17, 24),)  # "Reverse" inside "Value table: 8 = Reverse"
    table = panel.detail.table
    assert table.rowCount() == 3
    background = app_theme.current_theme().find_match.lower()
    assert [table.item(row, 1).background().color().name() == background for row in range(3)] == [False, False, True]


def test_a_match_in_a_shown_column_is_highlighted_in_that_cell(panel):
    _type(panel, "door")
    assert panel.model.cell(0, 0) == ("Door_Open", ((0, 4),))
    assert panel.model.cell(0, 1) == ("Body_Ext", ())
    assert panel.model.cell(0, 6)[0] == ""  # nothing is hidden from the columns, so nothing to explain
    panel.table.resizeColumnToContents(0)
    image = panel.table.viewport().grab().toImage()
    match = app_theme.current_theme().find_match.lower()
    colours = {image.pixelColor(x, y).name() for x in range(image.width()) for y in range(0, 40)}
    assert match in colours


def test_the_three_toggles_work_like_an_editors(panel):
    _type(panel, "GEAR")
    assert len(panel.model.hits) == 2
    panel.field.match_case_button.setChecked(True)
    panel.search()
    assert panel.model.hits == []
    assert panel.summary.text() == "No results"
    panel.field.match_case_button.setChecked(False)
    panel.field.whole_word_button.setChecked(True)
    panel.search()
    assert _names(panel) == [("Gearbox", "Gear")]  # not the other signals of Gearbox
    panel.field.whole_word_button.setChecked(False)
    panel.field.regex_button.setChecked(True)
    _type(panel, r"^door_\w+$")
    assert _names(panel) == [("Body_Ext", "Door_Open")]


def test_a_bad_regular_expression_keeps_the_results_and_marks_the_field(panel):
    panel.field.regex_button.setChecked(True)
    _type(panel, "door")
    assert len(panel.model.hits) == 1
    _type(panel, "(door")
    assert panel.field.property("invalid") is True and panel.field.toolTip()
    assert panel.summary.text() == panel.field.toolTip() and len(panel.model.hits) == 1
    _type(panel, "door|gear")
    assert panel.field.property("invalid") is False and len(panel.model.hits) == 3


def test_a_toggle_changes_the_field_text_margin_so_the_text_never_runs_under_it(panel):
    field = panel.field
    assert field.textMargins().right() >= 3 * 22
    for button in (field.match_case_button, field.whole_word_button, field.regex_button):
        assert button.isCheckable() and button.toolTip()
    assert "Alt+C" in field.match_case_button.toolTip()
    assert field.whole_word_button.font().underline()


def test_the_scope_searches_all_files_or_one(tmp_path, app, dbc_file):
    other = tmp_path / "other.dbc"
    other.write_text(VEHICLE.replace("Gearbox", "Engine"), encoding="utf-8")
    widget = DbcLookupPanel(DbcSet([(dbc_file, 1), (str(other), 2)]), TextBinder("en"))
    widget.show()
    widget.activate()
    _settle(widget)
    _type(widget, "gear")
    assert {hit.row.dbc for hit in widget.model.hits} == {"vehicle.dbc", "other.dbc"}  # Gear signal in both
    widget.scope.setCurrentIndex(widget.scope.findData(str(other)))
    assert {hit.row.dbc for hit in widget.model.hits} == {"other.dbc"}
    assert widget.model.cell(0, 5)[0] == "2"
    widget.close()


def test_a_changed_dbc_list_is_read_again(tmp_path, panel, dbc_file):
    other = tmp_path / "other.dbc"
    other.write_text(VEHICLE.replace("Gearbox", "Engine"), encoding="utf-8")
    panel._dbcs.add([str(other)], 0)
    _settle(panel)
    assert panel.scope.count() == 3
    assert any(hit.row.message == "Engine" for hit in panel.model.hits)
    panel._dbcs.remove([(str(other), 0)])
    _settle(panel)
    assert panel.scope.count() == 2


def test_a_file_that_cannot_be_read_is_named_and_the_others_still_listed(tmp_path, app, dbc_file):
    broken = tmp_path / "broken.dbc"
    broken.write_text("BO_ nonsense", encoding="utf-8")
    widget = DbcLookupPanel(DbcSet([(str(broken), 0), (dbc_file, 0)]), TextBinder("en"))
    widget.show()
    widget.activate()
    _settle(widget)
    assert widget.errors.isVisibleTo(widget) and "broken.dbc" in widget.errors.text()
    assert len(widget.model.hits) == 4
    widget.close()


def test_add_to_graph_follows_the_log_and_says_why_not(panel):
    refs = []
    panel.plot_requested.connect(refs.append)
    _type(panel, "gear")
    panel.table.selectRow(0)
    assert not panel.plot_button.isEnabled() and panel.plot_note.text() == "No log is open."
    panel.request_plot()
    assert refs == []
    panel.plot_blocker = lambda ref: None
    panel.refresh_plot_state()
    assert panel.plot_button.isEnabled() and panel.plot_note.text() == ""
    panel.request_plot()
    (ref,) = refs
    assert (ref.message, ref.signal, ref.follows) == ("Gearbox", "Gear", True)
    _type(panel, "empty")
    panel.table.selectRow(0)
    assert not panel.plot_button.isEnabled()  # a message without signals has nothing to draw


def test_the_rows_are_copied_as_text(panel, app):
    _type(panel, "speed")
    panel.table.selectRow(0)
    panel.copy_rows()
    assert app.clipboard().text() == "Speed_Kph\tGearbox\t0x400\tkm/h\tvehicle.dbc"


def test_a_dropped_dbc_goes_to_the_dbc_files_list(panel, tmp_path):
    dropped = []
    panel.files_dropped.connect(dropped.append)
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(tmp_path / "new.dbc")), QUrl.fromLocalFile(str(tmp_path / "log.blf"))])
    event = QDropEvent(QPointF(10, 10), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                       Qt.KeyboardModifier.NoModifier)
    panel.dropEvent(event)
    assert dropped == [[str(tmp_path / "new.dbc")]]


def test_the_language_follows_the_window(panel):
    panel.show()
    _type(panel, "reverse")
    panel._binder.set_language("vi")
    panel.update_language()
    assert panel.model.headerData(0, Qt.Orientation.Horizontal) == "Signal"
    assert panel.model.headerData(6, Qt.Orientation.Horizontal) == "Tìm thấy ở"
    assert panel.model.cell(0, 6)[0].startswith("Value table:")
    assert panel.summary.text() == "Kết quả: 1  ·  Message: 1"
    assert panel.field.match_case_button.toolTip().startswith("Phân biệt hoa thường")
    assert panel.scope.itemText(0) == "Tất cả file DBC"


def test_tools_opens_the_lookup_on_the_dbc_files_of_the_window(window):
    assert window.dbc_lookup_action in window.tools_menu.actions()
    window.dbc_lookup_action.trigger()
    panel = window.dbc_lookup
    assert window.lookup_window.isVisible() and window.lookup_window.isMaximized()
    _settle(panel)
    assert [(hit.row.message, hit.row.signal) for hit in panel.model.hits] == [("Engine", "Rpm"), ("Engine", "Gear")]
    window.add_dbcs([])  # no change
    assert panel.scope.count() == 2


def test_add_to_graph_draws_the_signal_of_the_open_log(window):
    window.dbc_lookup_action.trigger()
    panel = window.dbc_lookup
    _settle(panel)
    _type(panel, "gear")
    panel.table.selectRow(0)
    assert panel.plot_button.isEnabled()
    panel.request_plot()
    wait_until(lambda: not window.is_decoding())
    assert [entry.ref.signal for entry in window.signals.entries()] == [GEAR.signal]
    assert window.signals.entries()[0].ref.follows


def test_add_to_graph_is_off_for_a_message_that_is_not_in_the_log(window, tmp_path):
    other = tmp_path / "other.dbc"
    other.write_text(VEHICLE, encoding="utf-8")
    window.add_dbcs([str(other)])
    window.dbc_lookup_action.trigger()
    panel = window.dbc_lookup
    _settle(panel)
    _type(panel, "gear")
    row = next(number for number, hit in enumerate(panel.model.hits) if hit.row.message == "Gearbox")
    panel.table.selectRow(row)
    assert not panel.plot_button.isEnabled() and panel.plot_note.text() == "This message is not in the open log."


def test_the_lookup_never_blocks_a_window_without_a_log(app, settings, legacy):
    from can_toolbox.ui.main_window import MainWindow

    viewer = MainWindow(settings, legacy=legacy)
    viewer.show()
    viewer.dbc_lookup_action.trigger()
    assert viewer.lookup_window.isVisible() and "No DBC files" in viewer.dbc_lookup.summary.text()
    assert viewer.lookup_window.focusWidget() is viewer.dbc_lookup.field  # the focus it takes once the window is active
    viewer.wait_for_workers()
    viewer.close()
    viewer.deleteLater()
    app.processEvents()




def test_a_panel_nobody_opened_reads_no_dbc_file(app, dbc_file):
    widget = DbcLookupPanel(DbcSet([(dbc_file, 0)]), TextBinder("en"))
    widget.show()  # a floating dock is shown for a moment while the window is built
    widget.hide()
    widget._dbcs.add([dbc_file.replace("vehicle", "other")], 0)
    QApplication.processEvents()
    assert widget.worker is None and widget._index is None
    widget.close()


def test_the_value_table_has_its_own_titled_pane_and_marks_the_match(panel):
    _type(panel, "gear")
    panel.table.selectRow(0)
    detail = panel.detail
    assert detail.values_box.isVisibleTo(panel) and detail.table_title.text() == "Value table  (3)"
    assert detail.table.rowCount() == 3 and detail.table.item(2, 1).text() == "Reverse"
    left, right = detail.splitter.sizes()
    assert right > left  # the value table gets the wider pane


def test_a_decimal_id_match_is_named_in_found_in(panel):
    _type(panel, "1024")
    assert len(panel.model.hits) == 2
    text, spans = panel.model.cell(0, 2)
    assert text == "0x400  (1024)" and spans == ((8, 12),)  # highlighted in the ID column ...
    assert panel.model.cell(0, 6)[0] == ""  # ... so Found in does not repeat it


def test_a_second_change_while_the_first_read_runs_keeps_the_old_thread_alive_and_shows_the_newest(
        tmp_path, app, dbc_file):
    import threading

    from can_toolbox.canlog import dbc_lookup

    gate = threading.Event()
    real = dbc_lookup.build_index

    def slow(assignments, *, cancelled=None, progress=None):
        gate.wait(10)
        return real(assignments, cancelled=cancelled, progress=progress)

    other = tmp_path / "other.dbc"
    other.write_text(VEHICLE.replace("Gearbox", "Engine"), encoding="utf-8")
    dbcs = DbcSet([(dbc_file, 0)])
    widget = DbcLookupPanel(dbcs, TextBinder("en"))
    widget.show()
    dbc_lookup.build_index = slow
    try:
        widget.activate()
        first = widget.worker
        dbcs.add([str(other)], 0)  # a second change while the first read is still waiting
        assert first.isRunning() and first in widget.workers() and widget.worker is not first
        gate.set()
        for task in widget.workers():
            task.wait(10_000)
        QApplication.processEvents()
        QApplication.processEvents()
    finally:
        dbc_lookup.build_index = real
        gate.set()
    assert widget.scope.count() == 3  # the newest list: both files
    assert widget._retired == []  # the old thread is forgotten once it ended
    widget.close()


def test_closing_the_window_waits_for_a_lookup_that_is_still_reading(window, tmp_path):
    import threading

    from can_toolbox.canlog import dbc_lookup

    gate = threading.Event()
    real = dbc_lookup.build_index
    dbc_lookup.build_index = lambda *args, **kwargs: (gate.wait(10), real(*args, **kwargs))[1]
    try:
        window.dbc_lookup_action.trigger()
        worker = window.dbc_lookup.worker
        assert worker is not None and worker.isRunning()
        threading.Timer(0.3, gate.set).start()
        window.close()
        assert not worker.isRunning()  # closing waited for it instead of destroying a running thread
    finally:
        dbc_lookup.build_index = real
        gate.set()


def test_the_selection_survives_removing_a_file_listed_before_it(tmp_path, app, dbc_file):
    first = tmp_path / "first.dbc"
    first.write_text(VEHICLE.replace("Gearbox", "Engine"), encoding="utf-8")
    dbcs = DbcSet([(str(first), 0), (dbc_file, 0)])
    widget = DbcLookupPanel(dbcs, TextBinder("en"))
    widget.show()
    widget.activate()
    _settle(widget)
    _type(widget, "door")
    widget.table.selectRow(1)  # Door_Open of vehicle.dbc, the second file
    assert widget.current_row().path == dbc_file
    dbcs.remove([(str(first), 0)])
    _settle(widget)
    assert widget.current_row().path == dbc_file and widget.current_row().signal == "Door_Open"
    widget.close()


def test_the_id_column_carries_the_decimal_id_so_the_details_do_not_repeat_it(panel):
    _type(panel, "speed")
    assert panel.model.cell(0, 2)[0] == "0x400  (1024)"
    panel.table.selectRow(0)
    assert panel.detail._values["length"].text() == "8 bytes"
    _type(panel, "ext")
    panel.table.selectRow(0)
    assert panel.detail._values["length"].text() == "8 bytes  ·  extended"


def test_the_lookup_is_a_window_of_its_own_not_a_dock(window):
    assert window.lookup_window.centralWidget() is window.dbc_lookup
    assert window.lookup_window.parent() is None  # an owned window would sit above the viewer for good
    assert not hasattr(window, "lookup_dock")
    assert window.lookup_window.windowTitle() == "DBC Lookup"
    window.dbc_lookup_action.trigger()
    assert window.lookup_window.isMaximized()
    window.dbc_lookup.field.setText("gear")
    window.lookup_window.close()
    assert window.lookup_window.isHidden() and window.dbc_lookup.field.text() == "gear"
    window.dbc_lookup_action.trigger()
    assert window.lookup_window.isVisible() and window.dbc_lookup.field.text() == "gear"


def test_a_dbc_replaced_with_the_same_size_and_time_stamp_is_read_again(tmp_path, app, dbc_file):
    import os

    widget = DbcLookupPanel(DbcSet([(dbc_file, 0)]), TextBinder("en"))
    widget.show()
    widget.activate()
    _settle(widget)
    before = widget._signature
    stat = os.stat(dbc_file)
    text = pathlib.Path(dbc_file).read_text(encoding="utf-8")
    replacement = tmp_path / "replacement.dbc"
    replacement.write_text(text.replace("Gearbox", "Gearbax"), encoding="utf-8")  # same length
    os.utime(replacement, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    os.replace(replacement, dbc_file)  # a new file under the old name, with the old size and modification time
    assert os.stat(dbc_file).st_size == stat.st_size and os.stat(dbc_file).st_mtime_ns == stat.st_mtime_ns
    assert widget._files_signature() != before
    widget.close()
