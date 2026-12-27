"""Log viewer driven through the real application window (offscreen Qt)."""

from __future__ import annotations

import json
import os
import time

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtCore")
import can  # noqa: E402
from PySide6.QtCore import QSettings, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from can_toolbox.ui.logview.trace import EXPAND_ROLE  # noqa: E402
from can_toolbox.ui.main_window import COMPARE_TOOL, MainWindow  # noqa: E402

pytestmark = pytest.mark.gui

_DBC = """VERSION ""
NS_ :
BS_:
BU_: ECU
BO_ 256 Engine: 8 ECU
 SG_ Rpm : 0|16@1+ (0.25,0) [0|16383] "rpm" ECU
 SG_ Gear : 16|3@1+ (1,0) [0|7] "" ECU
VAL_ 256 Gear 0 "Park" 1 "Drive" ;
"""


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def settings(tmp_path):
    return QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)


@pytest.fixture
def legacy(tmp_path):
    """An empty 0.8.0 store: a test never reads the preferences of the installed app."""
    return QSettings(str(tmp_path / "legacy.ini"), QSettings.Format.IniFormat)


@pytest.fixture
def log_files(tmp_path):
    dbc = tmp_path / "engine.dbc"
    dbc.write_text(_DBC, encoding="ascii")
    blf = tmp_path / "drive.blf"
    with can.BLFWriter(blf) as writer:
        for index in range(40):
            writer.on_message_received(can.Message(
                timestamp=1_700_000_000 + index * 0.01, arbitration_id=0x100, is_extended_id=False,
                data=bytes([0x40, 0x1F, index % 2, 0, 0, 0, 0, 0]), channel=0,
            ))
            writer.on_message_received(can.Message(
                timestamp=1_700_000_000.005 + index * 0.01, arbitration_id=0x18FF0001, is_extended_id=True,
                data=bytes([index]), channel=1, is_rx=False,
            ))
        writer.on_message_received(can.Message(timestamp=1_700_000_001, is_error_frame=True, channel=0))
    return blf, dbc


@pytest.fixture
def window(app, settings, legacy, log_files):
    settings.setValue("logview/dbc_assignments", json.dumps([[str(log_files[1]), 0]]))
    viewer = MainWindow(settings, legacy=legacy)
    _wait_for_decoding(viewer)
    yield viewer
    viewer.wait_for_workers()
    viewer.close()
    viewer.deleteLater()
    app.processEvents()


def _wait_for_decoding(viewer):
    """Signals decode on a worker: plotting from a test waits until the lane can exist."""
    plot = viewer.plot_signal

    def plot_and_wait(ref, quiet=False):
        plot(ref, quiet)
        wait_until(lambda: not viewer.is_decoding())

    viewer.plot_signal = plot_and_wait


def wait_until(condition, timeout=60):
    # QTest.qWait keeps the GIL while it waits, which starves the worker thread
    # importing and compiling the log engine; sleep releases it.
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    assert condition(), "Qt worker did not finish in time"


def _value(panel, row, column):
    """One cell of the signal panel, by row among all entries in display order."""
    entry = panel.signals.entries()[row]
    index = panel.model.index_of(entry).siblingAtColumn(column)
    return panel.model.data(index)


def _select_entry(panel, row):
    entry = panel.signals.entries()[row]
    panel.view.setCurrentIndex(panel.model.index_of(entry))


def _cell(window, row, column):
    return window.model.data(window.model.index(row, column))


def _move_cursor(window, seconds):
    """Cursor 1 moved by code, as a drag or a key would move it."""
    window.graph.set_cursor(seconds)
    window._cursor_moved(seconds)


def _load(window, path):
    window.open_log(str(path))
    wait_until(lambda: window.view is not None and not window.is_busy() and not window.is_decoding())


def test_trace_shows_one_row_per_message_at_cursor_1(window, log_files):
    _load(window, log_files[0])
    # Fixed position: channel 1 Engine, channel 1 error frames (extended), channel 2 18FF0001x.
    assert window.model.rowCount() == 3
    # A new log opens with cursor 1 on its last frame: every row shows its final frame.
    assert window.graph.cursor_time[0] == pytest.approx(1.0)
    assert [_cell(window, 0, c) for c in range(8)] == [
        "0.390", "1", "100", "Engine", "Rx", "CAN", "8", "40 1F 01 00 00 00 00 00",
    ]
    assert _cell(window, 2, 2) == "18FF0001x" and _cell(window, 2, 4) == "Tx" and _cell(window, 2, 1) == "2"
    assert _cell(window, 1, 3) == "Error Frame"
    assert "81 frames" in window.status_label.text() and "3 shown" in window.status_label.text()
    assert "drive.blf" in window.file_label.text() and "1 DBC" in window.file_label.text()

    _move_cursor(window, 0.0)
    assert _cell(window, 0, 0) == "0.000" and _cell(window, 0, 7).startswith("40 1F 00")
    # A message that has not appeared yet keeps its row, empty and greyed.
    assert _cell(window, 2, 2) == "18FF0001x" and _cell(window, 2, 0) == "" and _cell(window, 2, 7) == ""
    assert window.model.data(window.model.index(2, 2), Qt.ItemDataRole.ForegroundRole) is not None
    assert not window.model.has_signals(2) and window.model.data(window.model.index(2, 0), EXPAND_ROLE) is None


def test_expanding_a_row_lists_its_signals_and_follows_the_cursor(window, log_files):
    """Signals are rows under the frame, decoded when the row is expanded."""
    _load(window, log_files[0])
    model, trace = window.model, window.trace
    assert model.has_signals(0) and model.data(model.index(0, 0), EXPAND_ROLE) is False
    assert model.rowCount() == 3 and model.top_count() == 3

    assert model.expand(0)
    assert model.rowCount() == 5 and model.top_count() == 3
    assert model.is_expanded(0) and model.data(model.index(0, 0), EXPAND_ROLE) is True
    # The two signals are the rows right under the frame; the other frames moved down.
    assert [model.locate(model.index(row, 0)) for row in range(5)] == [(0, -1), (0, 0), (0, 1), (1, -1), (2, -1)]
    rows = {model.data(model.index(row, 3)): model.data(model.index(row, 7)) for row in (1, 2)}
    assert rows == {"Rpm": "2000 rpm", "Gear": "Drive (1)"}
    assert "raw 1 (0x1)" in model.data(model.index(2, 3), Qt.ItemDataRole.ToolTipRole)
    assert model.data(model.index(1, 0), EXPAND_ROLE) is None  # a signal row has no arrow

    # An error frame has no DBC message.
    assert not model.has_signals(1) and not model.expand(1) and model.rowCount() == 5

    # Moving the cursor swaps the frame under the row: expansion and selection stay.
    trace.setCurrentIndex(model.index(2, 0))
    resets = []
    model.modelReset.connect(lambda: resets.append(1))
    _move_cursor(window, 0.0)
    assert model.is_expanded(0) and trace.currentIndex() == model.index(2, 0)
    assert model.data(model.index(2, 7)) == "Park (0)" and not resets

    # "Set cursor here" puts cursor 1 on the frame a row shows.
    window.cursor_to_frame(model.top_index(2))
    assert window.graph.cursor_time[0] == pytest.approx(0.0)  # 18FF0001x has not appeared yet
    _move_cursor(window, 0.2)
    window.cursor_to_frame(model.top_index(2))
    assert window.graph.cursor_time[0] == pytest.approx(0.195)
    window.cursor_to_frame(model.index(1, 0))  # a signal row answers for its frame
    assert window.graph.cursor_time[0] == pytest.approx(0.19)

    window.expand_trace(True)
    wait_until(lambda: model.is_expanded(0))
    window.expand_trace(False)
    assert not model.is_expanded(0) and model.rowCount() == 3


def test_filters_find_and_time_display(window, log_files):
    _load(window, log_files[0])
    filters = window.filters
    filters.search_input.setText("engine")
    filters.search_input.returnPressed.emit()
    assert window.model.rowCount() == 1
    filters.search_input.clear()
    assert window.model.rowCount() == 3
    filters.set_channel(2)
    assert window.model.rowCount() == 1
    filters.set_channel(0)
    filters.set_errors(False)
    assert window.model.rowCount() == 2
    filters.set_direction("tx")
    assert window.model.rowCount() == 1
    filters.set_direction("all")
    assert filters.mode() == "fixed"

    filters.filter_button.setChecked(False)

    filters.search_input.setText("18FF0001x")
    filters.find_next_button.click()
    assert window.trace.currentIndex().row() == 1
    filters.filter_button.setChecked(False)
    filters.search_input.setText("100")
    filters.find_next_button.click()
    assert window.trace.currentIndex().row() == 0
    filters.find_prev_button.click()
    assert window.trace.currentIndex().row() == 0

    filters.time_input.setCurrentIndex(filters.time_input.findData("absolute"))
    assert ":" in _cell(window, 0, 0)


def test_statistics_and_log_info(window, log_files):
    _load(window, log_files[0])
    window.show()
    window.open_panel(window.statistics_dock)
    wait_until(lambda: window.statistics.rowCount() == 2)
    names = {window.statistics.item(r, 2).text(): r for r in range(2)}
    row = names["Engine"]
    assert window.statistics.item(row, 3).data(Qt.ItemDataRole.DisplayRole) == 40
    assert window.statistics.item(row, 6).data(Qt.ItemDataRole.DisplayRole) == pytest.approx(10.0)
    assert "Format: BLF" in window.info.toPlainText()


def test_bad_file_reports_error_and_vietnamese_labels(window, tmp_path):
    bogus = tmp_path / "broken.blf"
    bogus.write_bytes(b"not a log")
    window.open_log(str(bogus))
    wait_until(lambda: "Could not open the log" in window.status_label.text())
    assert window.view is None
    window._set_languages("vi", "gui")
    assert window.open_action.text() == "Mở log…"
    assert window.file_menu.title() == "File" and window.view_menu.title() == "Hiển thị"
    assert window.trace_dock.windowTitle() == "Trace"
    assert "Không mở được log" in window.status_label.text()
    assert window.model.headerData(3, Qt.Orientation.Horizontal) == "Tên"


def test_export_lives_in_tools_menu_after_the_viewer_entries(window):
    assert window.export_action not in window.file_menu.actions()
    entries = window.tools_menu.actions()
    # One Export: the selection is exported from the trace's right-click menu, through the same window.
    assert entries[0] is window.export_action
    assert entries[1] is window.dbc_lookup_action  # the DBC tools follow: Lookup here, Compare below
    assert entries[2].isSeparator() and entries[3] is window.compare_action
    assert window.export_action.shortcut().toString() == "Ctrl+E"


def test_graph_plots_signals_and_syncs_cursor_with_trace(window, log_files):
    from can_toolbox.ui.graphics import ref_from_mime, ref_to_mime

    _load(window, log_files[0])
    tree = window.signal_browser.tree
    assert tree.topLevelItemCount() == 1
    engine = tree.topLevelItem(0)
    assert engine.text(0).startswith("Engine  [100, CAN 1]")
    rpm_item, gear_item = engine.child(0), engine.child(1)
    tree.itemDoubleClicked.emit(rpm_item, 0)
    tree.setCurrentItem(gear_item)
    gear_item.setSelected(True)
    window.signal_browser.add_button.click()
    wait_until(lambda: not window.is_decoding())  # one rebuild, and one decode, for the whole selection
    assert [series.ref.signal for series in window.graph.series] == ["Rpm", "Gear"]
    window.plot_signal(rpm_item.data(0, Qt.ItemDataRole.UserRole))
    assert len(window.graph.series) == 2 and "already in the list" in window.status_label.text()

    # Cursor 1 drives the trace and the panel's sample-and-hold values.
    panel = window.signal_panel
    window.graph._cursors[0][0].setValue(0.01)
    assert _cell(window, 0, 0) == "0.010"
    assert _value(panel, 0, 1) == "2000 rpm"
    assert _value(panel, 1, 1) == "Drive"
    assert _value(panel, 1, 2) == "1"  # y carries the number behind the named value

    window.graph._cursors[0][0].setValue(0.0251)
    assert _cell(window, 0, 0) == "0.020"
    assert _value(panel, 1, 1) == "Park"

    window.cursors_action.setChecked(True)
    assert window.graph.measuring
    window.graph._cursors[1][0].setValue(0.1)
    assert window.graph.delta_label.text() == "t1 = 0.025 s   t2 = 0.100 s   Δt = 0.075 s"
    assert _value(panel, 0, 6) == "0"
    assert not panel.view.isColumnHidden(3) and not panel.view.isColumnHidden(6)

    tree.apply_filter("gear")
    assert not engine.isHidden() and rpm_item.isHidden() and not gear_item.isHidden()
    assert ref_from_mime(ref_to_mime(gear_item.data(0, Qt.ItemDataRole.UserRole))).signal == "Gear"

    _select_entry(panel, 0)
    window.graph.remove_selected()
    assert [series.ref.signal for series in window.graph.series] == ["Gear"]
    window.open_log(str(log_files[0]))  # reload keeps the list that still resolves
    wait_until(lambda: not window.is_busy() and window.graph.series
               and window.graph.series[0].ref.signal == "Gear")
    window.signals.clear()
    assert not window.graph.series and window.graph.placeholder.isVisibleTo(window.graph)


def _dialog(window, tmp_path, **extra):
    from can_toolbox.ui.logview.export_dialog import ExportDialog

    options = dict(
        settings=window._settings, duration=0.4, cursors=(0.3, 0.1), filtered_count=40,
        total_count=81, folder=str(tmp_path), base_name="cut", dbc_paths=(),
    )
    options.update(extra)
    return ExportDialog(window, window._binder, **options)


def test_export_dialog_validates_the_range_formats_and_name(window, log_files, tmp_path):
    _load(window, log_files[0])
    dialog = _dialog(window, tmp_path)
    try:
        assert dialog.between.isChecked() and dialog.filtered_input.isChecked()
        assert dialog.selected_formats() == ("blf",)
        job = dialog.build()
        assert (job.request.start_s, job.request.end_s, job.request.filtered) == (0.1, 0.3, True)
        assert job.target("blf") == tmp_path / "cut.blf"

        dialog.custom.setChecked(True)
        dialog.start_input.setText("0.2")
        dialog.end_input.setText("0.1")
        with pytest.raises(ValueError, match="before its start"):
            dialog.build()
        dialog.end_input.setText("0.25")
        dialog.name_input.setText("  ")
        with pytest.raises(ValueError, match="name for the exported files"):
            dialog.build()
        dialog.name_input.setText("cut")
        dialog.format_inputs["blf"].setChecked(False)
        with pytest.raises(ValueError, match="at least one output format"):
            dialog.build()
        dialog.format_inputs["signals"].setChecked(True)
        with pytest.raises(ValueError, match="assigned in the viewer"):
            dialog.build()
        dialog.definitions_input.setText(str(tmp_path / "missing.yaml"))
        with pytest.raises(ValueError, match="does not exist"):
            dialog.build()
    finally:
        dialog.deleteLater()


def test_signal_formats_need_an_assigned_dbc(window, log_files, tmp_path):
    _load(window, log_files[0])
    dialog = _dialog(window, tmp_path)
    try:
        assert dialog.export_button.isEnabled() and not dialog.error_label.text()
        dialog.format_inputs["dataset"].setChecked(True)
        assert "assigned in the viewer" in dialog.error_label.text() and not dialog.export_button.isEnabled()
        dialog.format_inputs["dataset"].setChecked(False)
        assert dialog.export_button.isEnabled() and not dialog.error_label.text()
        for box in dialog.format_inputs.values():
            box.setChecked(False)
        assert not dialog.export_button.isEnabled()
    finally:
        dialog.deleteLater()


def test_export_writes_every_selected_format_from_one_cut(window, log_files, tmp_path):
    from can_toolbox.canlog import open_log

    _load(window, log_files[0])
    window.filters.search_input.setText("engine")
    window.filters.search_input.returnPressed.emit()
    # The export writes the channels as shown.
    dialog = _dialog(window, tmp_path, dbc_paths=((log_files[1], 0),))
    dialog.custom.setChecked(True)
    dialog.start_input.setText("0.2")
    dialog.end_input.setText("0.25")
    dialog.time_input.setCurrentIndex(1)
    for key in ("blf", "csv", "signals"):
        dialog.format_inputs[key].setChecked(True)
    job = dialog.build()
    dialog.deleteLater()

    window.start_export(job)
    wait_until(lambda: "Exported" in window.status_label.text())
    assert window.last_export.frames == 6  # Engine frames at 0.20 ... 0.25 s
    frames = open_log(tmp_path / "cut.blf").frames
    assert set(frames.channel.tolist()) == {1}
    assert frames.arbitration_id.tolist() == [0x100] * 6
    assert frames.seconds()[0] == pytest.approx(0.0, abs=1e-6)
    assert (tmp_path / "cut.csv").is_file()
    signals = tmp_path / "cut.mat"  # the name the user typed, with no format token
    assert signals.is_file()
    from scipy.io import loadmat

    scenario = loadmat(signals, simplify_cells=True)["Scenario"]
    assert scenario["Engine"]["Rpm"]["Data"].tolist() == [2000] * 6


def test_export_can_be_cancelled(window, log_files, tmp_path):
    _load(window, log_files[0])
    dialog = _dialog(window, tmp_path, base_name="cancel")
    job = dialog.build()
    dialog.deleteLater()
    window.start_export(job)
    window.source_control.cancel_load()
    wait_until(lambda: not window.is_busy())
    assert not list(tmp_path.glob("cancel*.tmp"))


def test_export_example_writes_the_assigned_dbcs_and_fills_the_field(window, log_files, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog

    from can_toolbox.blf_mat.definitions import load_definitions

    _load(window, log_files[0])
    dialog = _dialog(window, tmp_path, dbc_paths=((log_files[1], 0),), use_definitions=False)
    try:
        assert not dialog.definitions_input.isEnabled() and not dialog.browse_button.isEnabled()
        # The suffix of the chosen kind is added to a name typed without one.
        monkeypatch.setattr(QFileDialog, "getSaveFileName",
                            lambda *args, **kwargs: (str(tmp_path / "mine"), "CSV (*.csv)"))
        dialog.example_button.click()
        written = tmp_path / "mine.csv"
        assert dialog.definitions_input.text() == str(written) and dialog.use_input.isChecked()
        assert dialog.definitions_input.isEnabled()
        interfaces = load_definitions(written).interfaces
        assert "Engine" in [interface.name for interface in interfaces]
    finally:
        dialog.deleteLater()


def test_unknown_names_are_asked_about_before_the_export(window, log_files, tmp_path, monkeypatch):
    from can_toolbox.ui.logview.export_dialog import ExportDialog

    _load(window, log_files[0])
    definitions = tmp_path / "defs.csv"
    definitions.write_text("Side,Interface,Data Element,CAN Signal\noutput,Bus,Typo,NoSuch\n", encoding="utf-8")
    dialog = _dialog(window, tmp_path, dbc_paths=((log_files[1], 0),), definitions=str(definitions))
    asked = []
    try:
        for key, box in dialog.format_inputs.items():
            box.setChecked(key == "signals")
        monkeypatch.setattr(ExportDialog, "_ask_unknown", lambda _self, check: asked.append(check) and False)
        dialog._accept()
        assert [item.element for item in asked[0].unknown] == ["Typo"]
        assert dialog.job is None and dialog.error_label.text() == "Nothing was exported."
        monkeypatch.setattr(ExportDialog, "_ask_unknown", lambda _self, check: True)
        dialog._accept()
        assert dialog.job.accept_unknown and dialog.job.definitions == definitions
    finally:
        dialog.deleteLater()


def test_the_unknown_names_box_lists_them_and_defaults_to_cancel(window, log_files, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from can_toolbox.blf_mat.definition_dbc import DefinitionCheck, UnknownReference

    _load(window, log_files[0])
    dialog = _dialog(window, tmp_path)
    seen = []

    def run(box):
        seen.append((box.text(), box.informativeText(), box.defaultButton().text()))
        return 0

    monkeypatch.setattr(QMessageBox, "exec", run)
    try:
        check = DefinitionCheck((UnknownReference("output", "Bus", "Typo", "NoSuch", "", "signal"),), ("bad.dbc",))
        assert dialog._ask_unknown(check) is False
        text, listed, default = seen[0]
        assert "1" in text and "Bus.Typo" in listed and "NoSuch" in listed and "bad.dbc" in listed
        assert default == "Cancel"
    finally:
        dialog.deleteLater()


def test_a_definitions_file_that_cannot_be_read_stops_in_the_dialog(window, log_files, tmp_path):
    _load(window, log_files[0])
    definitions = tmp_path / "defs.csv"
    definitions.write_text("Interface,Data Element\nBus,A\n", encoding="utf-8")
    dialog = _dialog(window, tmp_path, dbc_paths=((log_files[1], 0),), definitions=str(definitions))
    try:
        dialog.format_inputs["signals"].setChecked(True)
        dialog._accept()
        assert dialog.job is None and "Side" in dialog.error_label.text()
        dialog.use_input.setChecked(False)  # DBC names only: the file is kept and not read
        dialog._accept()
        assert dialog.job.definitions == definitions and not dialog.job.use_definitions
    finally:
        dialog.deleteLater()


def test_the_definitions_file_is_kept_in_the_window_and_the_workspace(window, log_files, tmp_path, monkeypatch):
    from can_toolbox.ui.logview.export_dialog import ExportDialog

    _load(window, log_files[0])
    definitions = tmp_path / "defs.csv"
    definitions.write_text("Side,Interface,Data Element\ninput,Bus,A\n", encoding="utf-8")

    from PySide6.QtWidgets import QDialog

    def export_with_definitions(dialog):
        dialog.definitions_input.setText(str(definitions))
        dialog._accept()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ExportDialog, "exec", export_with_definitions)
    monkeypatch.setattr(type(window), "start_export", lambda *args: None)
    window.export_log(window.logs.current)
    assert window.export_definitions == str(definitions) and window.export_use_definitions
    target = tmp_path / "run.cantoolbox.json"
    window.export_use_definitions = False
    assert window.workspace_control.save(target)
    assert window.workspace_control.new()
    assert window.export_definitions == "" and window.export_use_definitions
    window.workspace_control.open(target)
    wait_until(lambda: not window.is_busy())
    assert window.export_definitions == str(definitions) and not window.export_use_definitions


def test_workspace_restores_log_dbcs_trace_settings_and_plots(app, window, legacy, log_files, tmp_path):
    from can_toolbox.canlog.refs import SignalRef

    _load(window, log_files[0])
    window.filters.search_input.setText("engine")
    window.filters.search_input.returnPressed.emit()
    window.filters.set_direction("rx")
    window.filters.time_input.setCurrentIndex(window.filters.time_input.findData("absolute"))
    window.plot_signal(SignalRef(1, 0x100, "Engine", "Gear"))
    window.graph.restore_cursors(0.05, 0.2, True)
    window.save_workspace(tmp_path / "session.json")
    saved = tmp_path / "session.cantoolbox.json"
    assert saved.is_file() and "Workspace saved" in window.status_label.text()

    other = MainWindow(QSettings(str(tmp_path / "other.ini"), QSettings.Format.IniFormat), legacy=legacy)
    try:
        other.open_workspace(saved)
        wait_until(lambda: other.view is not None and not other.is_busy() and other.graph.series)
        assert other.dbc_assignments == [(str(log_files[1]), 0)]
        assert other.model.rowCount() == 1 and other.filters.search_input.text() == "engine"
        # The fixed trace follows the restored cursor 1.
        assert other.model.data(other.model.index(0, 7)).startswith("40 1F 01")
        assert other.filters.direction() == "rx"
        assert other.filters.time_mode() == "absolute"
        assert [series.ref.signal for series in other.graph.series] == ["Gear"]
        assert [entry.ref.signal for entry in other.signals.entries()] == ["Gear"]
        assert other.graph.cursor_time == [0.05, 0.2] and other.graph.measuring
        assert other.cursors_action.isChecked()

        missing = tmp_path / "missing.cantoolbox.json"
        missing.write_text(saved.read_text(encoding="utf-8").replace("drive.blf", "gone.blf"), encoding="utf-8")
        other.open_workspace(missing)
        assert "not found" in other.status_label.text()
        assert other.workspace_control.path == missing  # it opens, with the log listed as missing
        assert [item.name for item in other.logs.missing] == ["gone.blf"]
    finally:
        other.wait_for_workers()
        other.close()
        other.deleteLater()
        app.processEvents()


def test_default_screen_is_graphics_and_trace(window):
    """Everything else starts hidden and comes back from the View menu."""
    window.show()
    # Graphics is the work surface; the signal list shares the splitter with it
    assert window.centralWidget() is window.graph_tabs
    assert window.graph_tabs.currentWidget() is window.graph_splitter
    assert window.graph_splitter.widget(0) is window.signal_panel
    assert window.graph_splitter.widget(1) is window.graph
    assert not window.browser_dock.isVisible()
    assert window.trace_dock.isVisible() and not window.graph.toolbar.isHidden()
    # The trace is a dock of the main window, with its filter bar
    assert not window.trace_dock.isFloating() and window.trace_dock.isAncestorOf(window.trace_panel)
    assert window.filters.isAncestorOf(window.filters.search_input)
    assert window.trace_panel.isAncestorOf(window.filters)
    assert window.trace_dock.isAncestorOf(window.trace)
    hidden = {"Statistics": window.statistics_dock, "Log Info": window.info_dock}
    menu = {action.text(): action for action in window.view_menu.actions() if action.text()}
    assert {"Trace", *hidden} <= set(menu)
    assert menu["Trace"].isCheckable() and menu["Trace"].isChecked()
    menu["Trace"].trigger()
    assert not window.trace_dock.isVisible() and not menu["Trace"].isChecked()
    menu["Trace"].trigger()
    assert window.trace_dock.isVisible() and menu["Trace"].isChecked()
    window.trace_dock.close()  # its own close button: the View action follows
    assert not menu["Trace"].isChecked()
    window.find_action.trigger()  # Find in Trace brings the trace back
    assert window.trace_dock.isVisible() and menu["Trace"].isChecked()
    for title, dock in hidden.items():
        assert dock.isHidden(), f"{title} should start hidden"
        menu[title].trigger()
        assert not dock.isHidden()
        menu[title].trigger()
        assert dock.isHidden()
    window.hide()


def test_panels_open_in_place_from_the_trace(window, log_files):
    _load(window, log_files[0])
    window.show()
    panel = window.open_panel(window.statistics_dock)
    assert panel is window.statistics_dock
    assert not panel.isHidden() and panel.isFloating()  # a panel opens as a window of its own

    window.signal_search_action.trigger()
    assert window.browser_dock.isVisible() and window.browser_dock.isAncestorOf(window.signal_browser)
    window.browser_dock.close()
    window.hide()


def test_fit_x_covers_the_log_and_fit_y_follows_the_visible_window(window, log_files):
    from can_toolbox.canlog.refs import SignalRef

    _load(window, log_files[0])
    window.plot_signal(SignalRef(1, 0x100, "Engine", "Rpm"))
    window.show()
    duration = window.duration()
    assert duration == pytest.approx(1.0, abs=0.01)

    window.fit_x_action.trigger()
    low, high = window.graph.x_range()
    assert low <= 0.0 and high >= duration

    # Rpm is 2000 for the whole log, so Y fits around a constant line.
    window.fit_y_action.trigger()
    bottom, top = window.graph._plots[0].viewRange()[1]
    assert bottom < 2000 < top and (top - bottom) < 1000

    window.zoom_in_action.trigger()
    zoomed_low, zoomed_high = window.graph.x_range()
    assert (zoomed_high - zoomed_low) < (high - low)
    window.zoom_out_action.trigger()
    assert (window.graph.x_range()[1] - window.graph.x_range()[0]) == pytest.approx(high - low, rel=0.01)

    window.cursor_action.setChecked(False)
    assert not window.graph._cursors[0][0].isVisible()
    window.cursor_action.setChecked(True)
    assert window.graph._cursors[0][0].isVisible()
    window.hide()


def test_switching_a_cursor_on_brings_it_to_the_middle_of_the_view(window, log_files):
    from can_toolbox.canlog.refs import SignalRef

    _load(window, log_files[0])
    window.plot_signal(SignalRef(1, 0x100, "Engine", "Rpm"))
    window.show()
    window.graph._plots[0].setXRange(0.4, 0.8, padding=0)
    low, high = window.graph.x_range()
    centre = (low + high) / 2

    window.cursor_action.setChecked(False)
    window.cursor_action.setChecked(True)
    assert window.graph.cursor_time[0] == pytest.approx(centre)
    # The trace follows the cursor the way it follows a drag.
    assert _cell(window, 0, 0) == "0.390"

    window.cursors_action.setChecked(True)
    assert window.graph.cursor_time[1] == pytest.approx(centre + (high - low) / 10)
    assert window.graph.cursor_time[1] != window.graph.cursor_time[0]
    window.hide()


def test_cursor_width_setting_is_applied_to_the_cursor_lines(window, log_files, settings):
    from can_toolbox.ui.settings_dialog import DEFAULT_CURSOR_WIDTH, cursor_width

    assert cursor_width(settings) == DEFAULT_CURSOR_WIDTH
    assert window.graph.cursor_width() == DEFAULT_CURSOR_WIDTH
    _load(window, log_files[0])
    window.plot_signal(window.signal_browser.tree.topLevelItem(0).child(0)
                       .data(0, Qt.ItemDataRole.UserRole))

    def widths():
        return [line.pen.width() for lines in window.graph._cursors for line in lines]

    assert widths() == [DEFAULT_CURSOR_WIDTH, DEFAULT_CURSOR_WIDTH]
    window.graph.set_cursor_width(4)
    assert widths() == [4, 4]
    window.graph.set_cursor_width(9)  # clamped to the offered range
    assert window.graph.cursor_width() == 4
    settings.setValue("graph/cursor_width", 7)
    assert cursor_width(settings) == DEFAULT_CURSOR_WIDTH  # an unknown value falls back


def test_action_icons_follow_the_theme(window, app):
    from can_toolbox.ui import theme as app_theme

    assert not window.open_action.icon().isNull()
    light = window.fit_action.icon().pixmap(20, 20).toImage()
    try:
        app_theme.configure_appearance(app, "dark")
        dark = window.fit_action.icon().pixmap(20, 20).toImage()
        assert dark != light
    finally:
        app_theme.configure_appearance(app, "light")


def test_tools_open_in_their_own_windows_and_are_reused(window, app):
    compare = window.open_tool(COMPARE_TOOL)
    assert compare.isVisible() and compare.widget is window.compare_tab
    assert compare.windowTitle() == "DBC Compare"
    assert window.open_tool(COMPARE_TOOL) is compare
    assert set(window.open_tools()) == {compare.widget}
    compare.close()
    app.processEvents()


def test_dbc_compare_tool_settings_are_migrated_once(app, tmp_path):
    from PySide6.QtCore import QSettings

    from can_toolbox.ui.main_window import migrate_legacy_settings

    legacy = QSettings(str(tmp_path / "legacy.ini"), QSettings.Format.IniFormat)
    for key, value in (("gui_language", "vi"), ("report_language", "en"), ("input_mode", "files"),
                       ("last_old_folder", r"C:\old"), ("last_new_folder", r"C:\new"),
                       ("last_report_path", r"C:\r.xlsx"), ("report_path_is_explicit", True)):
        legacy.setValue(key, value)
    settings = QSettings(str(tmp_path / "new.ini"), QSettings.Format.IniFormat)
    viewer = MainWindow(settings, legacy=legacy)
    try:
        assert viewer.gui_language == "vi" and viewer._report_language == "en"
        tab = viewer.compare_tab
        assert tab._files_mode()
        assert (tab.old_input.text(), tab.new_input.text()) == (r"C:\old", r"C:\new")
        assert tab.output_input.text() == r"C:\r.xlsx"
    finally:
        viewer.close()
        viewer.deleteLater()
        app.processEvents()
    assert legacy.value("gui_language") == "vi"  # 0.8.0 keeps its own settings

    # Later changes are never overwritten by the legacy store.
    settings.setValue("gui_language", "en")
    migrate_legacy_settings(settings, legacy)
    assert settings.value("gui_language") == "en"


def test_window_layout_is_remembered(app, settings, legacy):
    first = MainWindow(settings, legacy=legacy)
    first.statistics_dock.show()
    first.close()
    first.deleteLater()
    app.processEvents()
    assert settings.value("window/state") is not None

    second = MainWindow(settings, legacy=legacy)
    try:
        assert not second.statistics_dock.isHidden()
    finally:
        second.close()
        second.deleteLater()
        app.processEvents()


def test_a_docked_panel_stays_docked_when_it_is_reopened(window):
    """Opening a panel never floats it."""
    window.show()
    panel = window.open_panel(window.statistics_dock)
    panel.setFloating(False)  # docked by the user: panels open floating at first
    assert not panel.isFloating()
    panel.hide()
    window.open_panel(window.statistics_dock)
    assert not panel.isHidden() and not panel.isFloating()
    window.hide()


def test_a_workspace_cannot_be_saved_while_a_log_is_loading(window, log_files):
    _load(window, log_files[0])
    assert window.save_workspace_action.isEnabled()
    window.open_log(str(log_files[0]))
    assert window.is_busy() and not window.save_workspace_action.isEnabled()
    # The action comes back with the rest of the controls, once the load reports in.
    wait_until(lambda: not window.is_busy() and window.save_workspace_action.isEnabled())


def test_file_menu_lists_recent_logs_and_drops_missing_ones(window, log_files, tmp_path):
    """Opening a log remembers it; the menu keeps the newest eight that still exist."""
    second = tmp_path / "second.blf"
    second.write_bytes(log_files[0].read_bytes())
    _load(window, log_files[0])
    _load(window, second)
    assert window.recent_logs() == [str(second), str(log_files[0])]
    assert [action.text() for action in window.recent_menu.actions()] == ["second.blf", "drive.blf"]

    # Opening a remembered log again moves it to the front instead of repeating it.
    _load(window, log_files[0])
    assert window.recent_logs() == [str(log_files[0]), str(second)]

    second.unlink()
    window._fill_recent_menu()
    assert window.recent_logs() == [str(log_files[0])]
    assert [action.text() for action in window.recent_menu.actions()] == ["drive.blf"]

    many = [tmp_path / f"log{index}.blf" for index in range(12)]
    for path in many:
        path.write_bytes(log_files[0].read_bytes())
        window._remember_log(str(path))
    assert len(window.recent_logs()) == 8
    assert window.recent_logs()[0] == str(many[-1])


def test_graph_toolbar_holds_the_window_actions_and_its_own(window, log_files):
    graph = window.graph
    names = [action.property("iconName") for action in graph.toolbar.actions() if action.property("iconName")]
    # Fit, Fit X and Fit Y are pressed often: three buttons, no drop-down.
    assert names == ["fit", "fit-x", "fit-y", "zoom-in", "zoom-out", "cursor-1", "cursor-2", "prev-change",
                     "next-change", "samples", "remove-plot"]
    assert not hasattr(graph, "fit_button")
    assert graph.toolbar.actions()[:3] == [window.fit_action, window.fit_x_action, window.fit_y_action]
    assert [action.text() for action in graph.image_button.menu().actions()] == ["Save Image…", "Copy Image"]
    assert not graph.clear_action.isEnabled()  # nothing plotted yet

    _load(window, log_files[0])
    tree = window.signal_browser.tree
    window.plot_signal(tree.topLevelItem(0).child(0).data(0, Qt.ItemDataRole.UserRole))
    assert graph.clear_action.isEnabled() and graph.next_change_action.isEnabled()


def test_cursor_jumps_to_the_next_value_change(window, log_files):
    _load(window, log_files[0])
    tree = window.signal_browser.tree
    gear = tree.topLevelItem(0).child(1).data(0, Qt.ItemDataRole.UserRole)
    window.plot_signal(gear)
    graph = window.graph
    series = graph.series[0]

    graph.set_cursor(0.0)
    assert graph.jump_to_change(forward=True)
    first = graph.cursor_time[0]
    assert first == pytest.approx(float(series.change_times()[1]))
    assert graph.jump_to_change(forward=True) and graph.cursor_time[0] > first
    assert graph.jump_to_change(forward=False) and graph.cursor_time[0] == pytest.approx(first)

    graph.set_cursor(float(series.change_times()[0]))
    assert not graph.jump_to_change(forward=False)  # nothing before the first sample
    graph.clear()
    assert not graph.jump_to_change(forward=True)  # nothing plotted


def test_line_width_setting_is_applied_to_the_curves(window, log_files, settings):
    from can_toolbox.ui.settings_dialog import DEFAULT_LINE_WIDTH, line_width

    assert line_width(settings) == DEFAULT_LINE_WIDTH
    assert window.graph.line_width() == DEFAULT_LINE_WIDTH
    _load(window, log_files[0])
    tree = window.signal_browser.tree
    window.plot_signal(tree.topLevelItem(0).child(0).data(0, Qt.ItemDataRole.UserRole))

    def pens():
        # The sample markers have no pen; their size follows the line width instead.
        return [item.opts["pen"].width() if item.opts["pen"] is not None else item.opts["symbolSize"]
                for plot in window.graph._plots for item in plot.listDataItems()]

    assert pens() == [DEFAULT_LINE_WIDTH, 3 + 2 * DEFAULT_LINE_WIDTH]
    window.graph.set_line_width(4)
    assert pens() == [4, 11]
    window.graph.set_line_width(9)  # clamped to the offered range
    assert window.graph.line_width() == 4
    settings.setValue("graph/line_width", 7)
    assert line_width(settings) == DEFAULT_LINE_WIDTH  # an unknown value falls back


def test_lane_is_named_on_its_axis_with_the_full_name_as_tooltip(window, log_files):
    _load(window, log_files[0])
    tree = window.signal_browser.tree
    window.plot_signal(tree.topLevelItem(0).child(0).data(0, Qt.ItemDataRole.UserRole))
    plot = window.graph._plots[0]
    assert plot.titleLabel.text == ""  # no title row: the lane is short
    axis = plot.getAxis("left")
    assert axis.labelText == ""  # the name is drawn by the axis itself, not by a pyqtgraph label
    assert axis.name_text == "Rpm" and axis.unit_shown == "[rpm]"
    assert axis.toolTip() == "Rpm (Engine, CAN 1) [rpm]"


def test_expand_all_counts_signals_in_the_background(window, log_files, monkeypatch):
    """No question and no decoding of every frame: a worker counts, the rows on screen decode when drawn."""
    from can_toolbox.canlog import database as database_module

    _load(window, log_files[0])
    decoded = []
    real = database_module.decode_frame
    monkeypatch.setattr(database_module, "decode_frame", lambda codec, data: decoded.append(1) or real(codec, data))
    window.expand_trace(True)
    wait_until(lambda: window.model.is_expanded(0))
    assert window.expand_worker is None and not window.model.is_expanded(1)  # the error frame has no signals
    assert "signal rows" in window.status_label.text()
    assert len(decoded) < 10  # one per class of frame, not per frame

    # Collapse All cancels a count that has not finished.
    window.expand_trace(True)
    assert window.expand_worker is not None
    window.expand_trace(False)
    assert window.expand_worker is None
    wait_until(lambda: not window._retired)
    assert not window.model.is_expanded(0)


def test_the_view_actions_expand_and_collapse_the_trace(window, log_files):
    _load(window, log_files[0])
    window.expand_all_action.trigger()
    wait_until(lambda: window.model.is_expanded(0))
    assert window.model.rowCount() == 5
    window.collapse_all_action.trigger()
    assert not window.model.is_expanded(0) and window.model.rowCount() == 3


def test_several_logs_stay_open_and_the_active_one_drives_the_window(window, log_files, tmp_path, app):
    """Opening a log adds it; the active one is what the trace and graph show."""
    from can_toolbox.canlog.refs import SignalRef

    second = tmp_path / "second.blf"
    with can.BLFWriter(second) as writer:
        for index in range(10):
            writer.on_message_received(can.Message(
                timestamp=1_700_000_100 + index * 0.01, arbitration_id=0x100, is_extended_id=False,
                data=bytes([0x20, 0x4E, index % 2, 0, 0, 0, 0, 0]), channel=0,
            ))
    _load(window, log_files[0])
    window.plot_signal(SignalRef(1, 0x100, "Engine", "Rpm"))
    first_entry = window.logs.active
    assert window.model.rowCount() == 3

    window.open_log(str(second))
    wait_until(lambda: not window.is_busy() and len(window.logs) == 2 and not window.is_decoding())
    assert [entry.name for entry in window.logs] == ["drive.blf", "second.blf"]
    assert window.logs.active.name == "second.blf"
    assert window.model.rowCount() == 1  # the trace follows the active log
    assert window.view is window.logs.active.view
    # The signal list is untouched; the series come from the log on screen.
    assert [entry.ref.signal for entry in window.signals.entries()] == ["Rpm"]
    assert window.series_for(SignalRef(1, 0x100, "Engine", "Rpm")).values[0] == 5000.0

    window.logs.set_active(first_entry)
    app.processEvents()
    assert window.model.rowCount() == 3
    assert window.series_for(SignalRef(1, 0x100, "Engine", "Rpm")).values[0] == 2000.0

    # The Logs panel lists them, and double-clicking one makes it active.
    panel = window.logs_panel
    assert panel.table.rowCount() == 2
    assert panel.table.item(1, 1).text() == "second.blf"
    assert panel.table.item(1, 5).text() == "10"
    panel.activate_requested.emit(window.logs.entries[1])
    app.processEvents()
    assert window.logs.active.name == "second.blf"

    window.close_logs([window.logs.active])
    assert [entry.name for entry in window.logs] == ["drive.blf"]
    assert window.logs.active is first_entry and window.model.rowCount() == 3
    window.close_logs(list(window.logs))
    assert window.logs.active is None and window.model.rowCount() == 0


def test_a_signal_missing_from_the_active_log_is_greyed_out(window, log_files, tmp_path, app):
    from can_toolbox.canlog.refs import SignalRef

    other = tmp_path / "other.blf"
    with can.BLFWriter(other) as writer:
        writer.on_message_received(can.Message(
            timestamp=1_700_000_200, arbitration_id=0x200, is_extended_id=False, data=b"\x01\x02", channel=0,
        ))
    _load(window, log_files[0])
    window.plot_signal(SignalRef(1, 0x100, "Engine", "Rpm"))
    window.open_log(str(other))
    wait_until(lambda: not window.is_busy() and len(window.logs) == 2 and not window.is_decoding())

    entry = window.signals.entries()[0]
    assert not len(window.series_for(entry.ref).time)  # the log carries no such frame
    assert not window.graph.series  # nothing to draw from this log
    index = window.signal_panel.model.index_of(entry)
    assert "not in this log" in window.signal_panel.model.data(index, Qt.ItemDataRole.ToolTipRole)


def test_one_dbc_set_applies_to_every_open_log(window, log_files, tmp_path, app):
    second = tmp_path / "second.blf"
    second.write_bytes(log_files[0].read_bytes())
    _load(window, log_files[0])
    window.open_log(str(second))
    wait_until(lambda: not window.is_busy() and len(window.logs) == 2)
    databases = {id(entry.view.database) for entry in window.logs}

    window.dbc_assignments = []
    window._save_assignments()
    from can_toolbox.canlog.database import LogDatabase

    window.logs.set_database(LogDatabase.load([]))
    assert all(not entry.view.database for entry in window.logs)
    assert len(databases) >= 1


def test_workspace_restores_every_log(window, log_files, tmp_path, legacy, app):
    second = tmp_path / "second.blf"
    second.write_bytes(log_files[0].read_bytes())
    _load(window, log_files[0])
    window.open_log(str(second))
    wait_until(lambda: not window.is_busy() and len(window.logs) == 2)
    window.logs.set_active(window.logs.entries[0])
    window.save_workspace(tmp_path / "multi.json")
    saved = tmp_path / "multi.cantoolbox.json"

    data = json.loads(saved.read_text(encoding="utf-8"))
    sources = data["measurement"]["sources"]
    assert data["version"] == 9 and [source["enabled"] for source in sources] == [True, False]

    other = MainWindow(QSettings(str(tmp_path / "other.ini"), QSettings.Format.IniFormat), legacy=legacy)
    try:
        other.open_workspace(saved)
        wait_until(lambda: not other.is_busy() and len(other.logs) == 2)
        assert [entry.name for entry in other.logs] == ["drive.blf", "second.blf"]
        assert other.logs.active.name == "drive.blf"
    finally:
        other.wait_for_workers()
        other.close()
        other.deleteLater()
        app.processEvents()


def test_find_continues_from_the_frame_of_a_selected_signal_row(window, log_files):
    """A signal row answers for its frame, so Find does not jump somewhere else."""
    _load(window, log_files[0])
    window.model.expand(0)
    window.trace.setCurrentIndex(window.model.index(1, 0))  # the first signal of the Engine frame
    assert window.model.locate(window.trace.currentIndex()) == (0, 0)
    window.filters.filter_button.setChecked(False)
    window.filters.search_input.setText("18FF0001")
    window._find(True)
    # The matching row, found from the selected frame on.
    assert window.model.locate(window.trace.currentIndex()) == (2, -1)
    window.filters.filter_button.setChecked(False)
    window.filters.search_input.setText("100")
    window._find(True)
    assert window.model.locate(window.trace.currentIndex()) == (0, -1)  # wraps round to the Engine row


def test_dropped_dbcs_reach_every_open_log(window, log_files, tmp_path, app):
    second = tmp_path / "second.blf"
    second.write_bytes(log_files[0].read_bytes())
    _load(window, log_files[0])
    window.open_log(str(second))
    wait_until(lambda: not window.is_busy() and len(window.logs) == 2)

    window.dbc_assignments = []
    window.apply_databases()
    assert all(not entry.view.database for entry in window.logs)
    window.dbc_assignments = [(str(log_files[1]), 0)]
    window.apply_databases()
    assert all(entry.view.database for entry in window.logs)


def test_a_batch_dropped_while_loading_keeps_its_order(window, log_files, tmp_path):
    names = []
    for index in range(2):
        path = tmp_path / f"queued{index}.blf"
        path.write_bytes(log_files[0].read_bytes())
        names.append(str(path))
    window.open_log(str(log_files[0]))  # busy from here
    window.open_logs(names)
    assert window.source_control.reads.queue == names
    wait_until(lambda: not window.is_busy() and len(window.logs) == 3)
    assert [entry.name for entry in window.logs] == ["drive.blf", "queued0.blf", "queued1.blf"]


def test_a_workspace_in_plot_mode_comes_back_drawing_the_same_signals(window, log_files, tmp_path, legacy, app):
    from can_toolbox.canlog.refs import SignalRef

    _load(window, log_files[0])
    window.plot_signal(SignalRef(1, 0x100, "Engine", "Rpm"))
    window.plot_signal(SignalRef(1, 0x100, "Engine", "Gear"))
    gear = window.signals.entries()[1]
    window.signal_panel.select_entries([gear])
    window.signal_panel.set_plot_mode(True)
    assert [series.ref.signal for series in window.graph.series] == ["Gear"]
    window.save_workspace(tmp_path / "plotmode.json")
    saved = tmp_path / "plotmode.cantoolbox.json"

    other = MainWindow(QSettings(str(tmp_path / "other.ini"), QSettings.Format.IniFormat), legacy=legacy)
    try:
        other.open_workspace(saved)
        wait_until(lambda: not other.is_busy() and len(other.signals.entries()) == 2 and other.graph.series)
        assert other.signal_panel.plot_mode
        assert [entry.ref.signal for entry in other.signals.visible_entries()] == ["Gear"]
        assert all(entry.visible for entry in other.signals.entries())  # every box ticked
        assert [series.ref.signal for series in other.graph.series] == ["Gear"]
    finally:
        other.wait_for_workers()
        other.close()
        other.deleteLater()
        app.processEvents()


def test_a_plot_mode_workspace_opens_in_a_window_already_in_plot_mode(window, log_files, tmp_path, legacy, app):
    """The rebuild clears the view selection, so the rows must come from the workspace."""
    from can_toolbox.canlog.refs import SignalRef

    _load(window, log_files[0])
    window.plot_signal(SignalRef(1, 0x100, "Engine", "Rpm"))
    window.plot_signal(SignalRef(1, 0x100, "Engine", "Gear"))
    window.signal_panel.set_plot_mode(True, [window.signals.entries()[1]])
    window.save_workspace(tmp_path / "plotmode2.json")
    saved = tmp_path / "plotmode2.cantoolbox.json"

    other = MainWindow(QSettings(str(tmp_path / "other2.ini"), QSettings.Format.IniFormat), legacy=legacy)
    try:
        other.plot_signal(SignalRef(1, 0x100, "Engine", "Rpm"))
        other.signal_panel.set_plot_mode(True)  # already in plot mode before the workspace opens
        other.open_workspace(saved)
        wait_until(lambda: not other.is_busy() and len(other.signals.entries()) == 2 and other.graph.series)
        assert other.signal_panel.plot_mode
        assert [entry.ref.signal for entry in other.signals.visible_entries()] == ["Gear"]
        assert [series.ref.signal for series in other.graph.series] == ["Gear"]
        assert [entry.ref.signal for entry in other.signal_panel.selected_entries()] == ["Gear"]
    finally:
        other.wait_for_workers()
        other.close()
        other.deleteLater()
        app.processEvents()


@pytest.fixture
def gappy_log(tmp_path, log_files):
    """Engine every 10 ms, with the frames from 0.10 s to 0.14 s missing."""
    blf = tmp_path / "gappy.blf"
    with can.BLFWriter(blf) as writer:
        for index in range(30):
            if 10 <= index <= 14:
                continue
            writer.on_message_received(can.Message(
                timestamp=1_700_000_000 + index * 0.01, arbitration_id=0x100, is_extended_id=False,
                data=bytes([index, 0, 0, 0, 0, 0, 0, 0]), channel=0,
            ))
    return blf


def _lane_items(graph, lane=0):
    import pyqtgraph as pg

    return [item for item in graph._plots[lane].listDataItems() if isinstance(item, pg.PlotDataItem)]


def test_graph_marks_samples_and_dashes_the_missed_ones(window, gappy_log, monkeypatch):
    from can_toolbox.ui import graphics

    window.show()
    window.resize(1400, 900)
    _load(window, gappy_log)
    rpm = window.signal_browser.tree.topLevelItem(0).child(0).data(0, Qt.ItemDataRole.UserRole)
    window.plot_signal(rpm)
    graph = window.graph
    QApplication.processEvents()
    series = graph.series[0]
    assert series.period == pytest.approx(0.01)
    assert series.gaps().tolist() == [9]

    curve, dashed, markers = _lane_items(graph)
    graph._plots[0].setXRange(0.0, 0.3, padding=0)
    QApplication.processEvents()
    # The solid curve breaks the hold over the gap, which the dashed item draws instead.
    assert curve.opts["pen"].style() == Qt.PenStyle.SolidLine
    assert curve.xData[9:12].tolist() == pytest.approx([0.09, 0.09, 0.15])
    assert curve.yData[9] == pytest.approx(9 * 0.25) and np.isnan(curve.yData[10])
    assert np.isfinite(np.delete(curve.yData, 10)).all()
    assert dashed.opts["pen"].style() == Qt.PenStyle.DashLine
    assert dashed.xData.tolist() == pytest.approx([0.09, 0.15, 0.15, 0.15])
    assert dashed.yData[:3].tolist() == pytest.approx([9 * 0.25, 9 * 0.25, 15 * 0.25])
    assert markers.xData.tolist() == pytest.approx(series.time.tolist())
    graph._plots[0].setXRange(0.045, 0.205, padding=0)
    QApplication.processEvents()
    assert markers.xData.tolist() == pytest.approx([0.05, 0.06, 0.07, 0.08, 0.09, 0.15, 0.16, 0.17, 0.18, 0.19, 0.2])

    # Too dense to read: no markers; switched off: none either, and the choice is kept.
    monkeypatch.setattr(graphics, "SAMPLE_GAP_FACTOR", 10_000)
    graph._refresh_lanes()
    assert len(markers.xData if markers.xData is not None else []) == 0
    monkeypatch.setattr(graphics, "SAMPLE_GAP_FACTOR", 2)
    graph.samples_action.trigger()
    assert not graph.show_samples() and len(markers.xData if markers.xData is not None else []) == 0
    assert window._settings.value("graph/show_samples", type=bool) is False
    graph.samples_action.trigger()
    assert graph.show_samples() and len(markers.xData) == 11


def test_dragged_cursor_snaps_to_samples_unless_shift_is_held(window, log_files, monkeypatch):
    from PySide6.QtWidgets import QApplication as QtApplication

    from can_toolbox.ui import graphics

    _load(window, log_files[0])
    tree = window.signal_browser.tree
    window.plot_signal(tree.topLevelItem(0).child(0).data(0, Qt.ItemDataRole.UserRole))
    graph = window.graph
    line = graph._cursors[0][0]

    line.moving = True  # what a mouse drag sets
    line.setValue(0.0251)
    assert graph.cursor_time[0] == pytest.approx(0.03) and line.value() == pytest.approx(0.03)
    assert _cell(window, 0, 0) == "0.030"  # the trace shows the Engine frame at 0.03 s

    monkeypatch.setattr(graphics.QApplication, "keyboardModifiers",
                        staticmethod(lambda: Qt.KeyboardModifier.ShiftModifier))
    line.setValue(0.0251)
    assert graph.cursor_time[0] == pytest.approx(0.0251)
    monkeypatch.setattr(graphics.QApplication, "keyboardModifiers", QtApplication.keyboardModifiers)
    line.moving = False

    # A value set from code (trace, workspace) is not moved.
    line.setValue(0.0123)
    assert graph.cursor_time[0] == pytest.approx(0.0123)

    # The arrow keys walk the lane the cursor was last dragged in, sample by sample.
    assert graph.next_sample_action.shortcut().toString() == "Right"
    assert graph.prev_sample_action.shortcut().toString() == "Left"
    graph.next_sample_action.trigger()
    assert graph.cursor_time[0] == pytest.approx(0.02)
    graph.next_sample_action.trigger()
    assert graph.cursor_time[0] == pytest.approx(0.03)
    assert _cell(window, 0, 0) == "0.030"
    graph.prev_sample_action.trigger()
    assert graph.cursor_time[0] == pytest.approx(0.02)

    # Stepping past the edge of the view pans it along.
    graph._plots[0].setXRange(0.0, 0.025, padding=0)
    graph.next_sample_action.trigger()
    low, high = graph.x_range()
    assert graph.cursor_time[0] == pytest.approx(0.03) and high == pytest.approx(0.03)
    assert high - low == pytest.approx(0.025)


def test_snapping_never_pulls_a_cursor_off_screen_or_onto_the_other(window, log_files):

    window.show()
    _load(window, log_files[0])
    tree = window.signal_browser.tree
    window.plot_signal(tree.topLevelItem(0).child(0).data(0, Qt.ItemDataRole.UserRole))
    graph = window.graph
    QApplication.processEvents()

    # Past the last sample (0.39 s) a drag places the cursor where the pointer is.
    graph._plots[0].setXRange(0.5, 0.9, padding=0)
    line = graph._cursors[0][0]
    line.moving = True
    line.setValue(0.7)
    line.moving = False
    assert graph.cursor_time[0] == pytest.approx(0.7)

    # Cursor 2 lands beside cursor 1, never on the same sample.
    graph._plots[0].setXRange(0.0, 0.01, padding=0)
    graph.set_cursor(0.0)
    window.cursors_action.setChecked(True)
    assert graph.cursor_time[1] != graph.cursor_time[0]
    window.cursor_action.setChecked(True)  # 2 Cursors off by choosing Cursor again

    # Real arrow keys on the plot step cursor 1; a hidden cursor stays put.
    graph._plots[0].setXRange(0.0, 0.4, padding=0)
    graph.set_cursor(0.1)
    graph.set_focus_ref(graph.series[0].ref)
    # The arrow keys are the sample actions' shortcuts; Log Info comes up after the load and an offscreen window
    # cannot be made the active one again, so the actions are run instead of key presses.
    assert graph.next_sample_action.shortcut().toString() == "Right"
    assert graph.prev_sample_action.shortcut().toString() == "Left"
    graph.next_sample_action.trigger()
    assert graph.cursor_time[0] == pytest.approx(0.11)
    graph.prev_sample_action.trigger()
    graph.prev_sample_action.trigger()
    assert graph.cursor_time[0] == pytest.approx(0.09)
    window.cursor_action.setChecked(False)
    assert not graph.step_sample(forward=True) and graph.cursor_time[0] == pytest.approx(0.09)


# -- every channel loads, old cache cleanup and warm-up ---------------------------------------


def _scope_dbc(window, log_files, channel):
    window.dbc_assignments = [(str(log_files[1]), channel)]


def _trace_channels(window) -> set[str]:
    return {_cell(window, row, 1) for row in range(window.model.rowCount())}


def test_a_log_loads_every_channel_whatever_the_dbc_covers(window, log_files):
    _scope_dbc(window, log_files, 2)
    _load(window, log_files[0])
    entry = window.logs.active
    assert set(window.view.frames.channel.tolist()) == {1, 2}
    assert len(window.view.frames) == 81
    assert _trace_channels(window) == {"1", "2"}
    assert entry.channel_summary() == "1, 2"
    assert "Channels:" not in window.info.toPlainText()
    assert "loaded" not in window.status_label.text()
    assert entry.log.channel_counts == {1: 41, 2: 40}


def test_a_dbc_assigned_after_opening_does_not_read_the_log_again(window, log_files):
    window.dbc_assignments = []
    _load(window, log_files[0])
    log = window.logs.active.log
    assert not window.view.database.assignments
    assert {entry.channel for entry in window.source.catalog()} == set()
    _scope_dbc(window, log_files, 1)
    window.apply_databases()
    wait_until(lambda: window.dbc_worker is None and not window.is_busy() and not window.is_decoding())
    assert window.logs.active.log is log
    assert len(window.view.frames) == 81
    assert [assignment.channel for assignment in window.view.database.assignments] == [1]
    assert {entry.channel for entry in window.source.catalog()} == {1}


def test_a_workspace_channel_choice_of_an_older_version_is_ignored_and_not_saved_again(window, log_files, tmp_path):
    _load(window, log_files[0])
    window.save_workspace(tmp_path / "old.json")
    saved = tmp_path / "old.cantoolbox.json"
    data = json.loads(saved.read_text(encoding="utf-8"))
    assert "channels" not in data["measurement"]["sources"][0]
    data["version"] = 6
    data["measurement"]["sources"][0]["channels"] = [1]
    saved.write_text(json.dumps(data), encoding="utf-8")

    window.open_workspace(saved)
    wait_until(lambda: not window.is_busy() and window.view is not None)
    assert set(window.view.frames.channel.tolist()) == {1, 2}
    assert "is ignored; every channel is loaded" in window.info.toPlainText()
    assert "CAN 1" in window.info.toPlainText()
    window.save_workspace(tmp_path / "again.json")
    stored = json.loads((tmp_path / "again.cantoolbox.json").read_text(encoding="utf-8"))
    assert "channels" not in stored["measurement"]["sources"][0]


def test_the_logs_menu_has_no_channels_action(window, log_files, monkeypatch):
    from PySide6.QtWidgets import QMenu

    from can_toolbox.ui.logview import logs_panel as logs_panel_module

    texts = []

    class ListingMenu(QMenu):
        def exec(self, *_args):
            texts.extend(action.text() for action in self.actions())
            return None

    monkeypatch.setattr(logs_panel_module, "QMenu", ListingMenu)
    _load(window, log_files[0])
    window.logs_panel.table.selectRow(0)
    window.logs_panel._show_menu(window.logs_panel.table.rect().center())
    assert texts and not any("Channels" in text for text in texts)
    assert any("Reload" in text for text in texts)


def test_settings_dialog_has_no_cache_widgets(window, app):
    from PySide6.QtWidgets import QCheckBox, QLabel, QPushButton

    from can_toolbox.ui import settings_dialog
    from can_toolbox.ui.settings_dialog import SettingsDialog

    dialog = SettingsDialog(window, window._binder, gui_language="en", report_language="gui", mode="system",
                            matlab="")
    try:
        dialog.show()
        app.processEvents()
        assert not any("cache" in name for name in dialog.__dict__)
        assert not any("cache" in key for key in dialog.values())
        texts = [widget.text() for kind in (QCheckBox, QLabel, QPushButton) for widget in dialog.findChildren(kind)]
        assert not any("cache" in text.lower() or "Log Loading" in text for text in texts)
    finally:
        dialog.deleteLater()
    assert not [name for name in vars(settings_dialog) if "cache" in name.lower() and not name.startswith("__")]


def _fake_cache(root):
    cache = root / "CAN Toolbox" / "cache"
    (cache / "abc123").mkdir(parents=True)
    (cache / "abc123" / "meta.json").write_text("{}", encoding="utf-8")
    return cache


def test_the_old_log_cache_is_removed_once_per_session(window, log_files, tmp_path, monkeypatch):
    cache = _fake_cache(tmp_path)
    monkeypatch.setattr("can_toolbox.app_paths.legacy_cache_directory", lambda: cache)
    window._remove_legacy_cache()
    first = window.cleanup_worker
    wait_until(lambda: first.isFinished() and not cache.exists())
    wait_until(lambda: "Removed the log cache of an earlier version" in window.info.toPlainText())
    assert str(cache) in window.info.toPlainText()
    window._remove_legacy_cache()
    assert window.cleanup_worker is first
    # Loading a log rewrites the info view; the start-up note stays in it.
    _load(window, log_files[0])
    assert "Removed the log cache of an earlier version" in window.info.toPlainText()


def test_a_failing_cache_cleanup_is_reported(window, tmp_path, monkeypatch):
    cache = _fake_cache(tmp_path)
    monkeypatch.setattr("can_toolbox.app_paths.legacy_cache_directory", lambda: cache)

    def broken(folder):
        raise PermissionError(5, "Access is denied")

    monkeypatch.setattr("can_toolbox.app_paths.remove_legacy_cache", broken)
    window._remove_legacy_cache()
    wait_until(lambda: "[!] Could not remove the old log cache" in window.info.toPlainText())
    assert cache.exists()


def test_no_cache_cleanup_message_when_there_is_no_old_cache(window, tmp_path, monkeypatch):
    monkeypatch.setattr("can_toolbox.app_paths.legacy_cache_directory", lambda: tmp_path / "CAN Toolbox" / "cache")
    window._remove_legacy_cache()
    wait_until(lambda: window.cleanup_worker.isFinished())
    window.wait_for_workers()
    assert "cache" not in window.info.toPlainText()


def test_kernels_warm_up_after_the_window_shows(window, monkeypatch, app, tmp_path):
    monkeypatch.setenv("CAN_TOOLBOX_WARM_UP", "1")
    # The same start also removes the old cache folder: never the real one.
    monkeypatch.setattr("can_toolbox.app_paths.legacy_cache_directory", lambda: tmp_path / "CAN Toolbox" / "cache")
    window._laid_out = False
    window.show()
    wait_until(lambda: window.warm_worker is not None and window.warm_worker.isFinished())
    assert "warm-up failed" not in window.info.toPlainText()


def test_a_dbc_change_keeps_every_log_as_read_and_the_active_one(window, log_files, tmp_path):
    second = tmp_path / "second.blf"
    second.write_bytes(log_files[0].read_bytes())
    _load(window, log_files[0])
    window.open_log(str(second))
    wait_until(lambda: not window.is_busy() and len(window.logs) == 2)
    window.logs.set_active(window.logs.entries[0])
    read = [entry.log for entry in window.logs]
    _scope_dbc(window, log_files, 2)
    window.apply_databases()
    wait_until(lambda: not window.is_busy() and not window.is_decoding())
    assert [entry.log for entry in window.logs] == read
    assert all(len(entry.view.frames) == 81 for entry in window.logs)
    assert all([a.channel for a in entry.view.database.assignments] == [2] for entry in window.logs)
    assert window.logs.active is window.logs.entries[0]
    assert window.logs.active.name == "drive.blf"


def test_a_dbc_change_during_a_load_reaches_that_log(window, log_files):
    _scope_dbc(window, log_files, 2)
    window.open_log(str(log_files[0]))
    window.open_logs([str(log_files[0])])
    assert window.source_control.reads.queue.count(str(log_files[0])) == 1
    window.source_control.reads.queue.clear()
    _scope_dbc(window, log_files, 0)
    wait_until(lambda: not window.is_busy() and window.view is not None and len(window.view.frames) == 81)
    assert [assignment.channel for assignment in window.view.database.assignments] == [0]


def test_closing_waits_for_a_running_warm_up(window, monkeypatch, app):
    import can_toolbox.canlog as canlog

    started = []

    def slow_warm_up():
        started.append(1)
        time.sleep(0.5)

    monkeypatch.setattr(canlog, "warm_up", slow_warm_up)
    window._warm_up()
    wait_until(lambda: started)
    window.close()
    assert window.warm_worker.isFinished()


def test_an_expanded_row_empties_when_the_cursor_moves_before_its_first_frame(window, log_files):
    _load(window, log_files[0])
    model, trace = window.model, window.trace
    model.expand(0)  # Engine, first sent at 0 s
    trace.setCurrentIndex(model.index(2, 0))  # its second signal
    assert model.rowCount() == 5
    _move_cursor(window, -0.5)
    assert model.rowCount() == 3  # the signal rows are gone: no frame yet
    assert model.locate(trace.currentIndex()) == (0, -1)  # the selection fell back to the frame
    _move_cursor(window, 1.0)
    # The row opens again with its signals.
    assert model.is_expanded(0) and model.rowCount() == 5 and model.data(model.index(2, 3)) == "Gear"

    # Find skips rows with no frame at the cursor.
    window.filters.set_errors(False)
    _move_cursor(window, 0.001)  # Engine is there, 18FF0001x not yet
    window.filters.filter_button.setChecked(False)
    window.filters.search_input.setText("18FF0001x")
    window._find(True)
    assert "No frame matches" in window.status_label.text()


# -- chronological trace ----------------------------------------------------------------
# The log holds, in time order: Engine at k * 10 ms and 18FF0001x at k * 10 ms + 5 ms for k = 0..39
# (positions 2k and 2k + 1), then an error frame at 1 s (position 80).


def _chronological(window, log_files):
    _load(window, log_files[0])
    window.filters.mode_input.setCurrentIndex(window.filters.mode_input.findData("chronological"))
    assert window.filters.mode() == "chronological"


def _selected(window):
    """``(position, child)`` of the selected trace row, or ``None``."""
    current = window.trace.currentIndex()
    return window.model.locate(current) if current.isValid() else None


def test_the_trace_switches_between_chronological_and_fixed_position(window, log_files):
    _load(window, log_files[0])
    assert window.filters.mode() == "fixed" and window._fixed is not None
    assert [window.filters.mode_input.itemText(index) for index in range(2)] == ["Chronological", "Fixed position"]

    window.model.expand(0)
    assert window.model.rowCount() == 5
    window.filters.mode_input.setCurrentIndex(window.filters.mode_input.findData("chronological"))
    # Every frame, in time order, all collapsed; the fixed index is not needed.
    assert window._fixed is None
    assert window.model.top_count() == window.model.rowCount() == 81
    assert "81 shown" in window.status_label.text()
    assert [_cell(window, 0, c) for c in (0, 2, 3)] == ["0.000", "100", "Engine"]
    assert [_cell(window, 1, c) for c in (0, 2, 3)] == ["0.005", "18FF0001x", ""]
    assert _cell(window, 80, 3) == "Error Frame"
    # Cursor 1 starts on the last frame, and the trace selects it.
    assert _selected(window) == (80, -1)

    window.filters.search_input.setText("engine")
    window.filters.search_input.returnPressed.emit()
    assert window.model.top_count() == 40 and "40 shown" in window.status_label.text()
    window.filters.search_input.clear()
    assert window.model.top_count() == 81

    window.model.expand(0)
    window.filters.mode_input.setCurrentIndex(window.filters.mode_input.findData("fixed"))
    assert window._fixed is not None and window.model.rowCount() == 3  # collapsed again, one row per message
    assert window.model.is_expanded(0) is False and "3 shown" in window.status_label.text()


def test_chronological_does_not_build_the_fixed_index(window, log_files, monkeypatch):
    _load(window, log_files[0])

    def refuse():
        raise AssertionError("fixed_index built in chronological mode")

    monkeypatch.setattr(window.view, "fixed_index", refuse)
    window.filters.mode_input.setCurrentIndex(window.filters.mode_input.findData("chronological"))
    window.filters.set_errors(False)
    assert window.model.top_count() == 80
    _move_cursor(window, 0.3)
    assert _selected(window) is not None


def test_chronological_rows_expand_into_their_signals(window, log_files):
    _chronological(window, log_files)
    model = window.model
    assert model.expand(4) and model.expand(0)  # two Engine frames
    assert model.rowCount() == 81 + 4
    assert model.locate(model.index(1, 0)) == (0, 0) and model.locate(model.index(6, 0)) == (4, -1)
    assert model.locate(model.index(8, 0)) == (4, 1)
    assert model.data(model.index(1, 3)) == "Rpm" and model.data(model.index(2, 7)) == "Park (0)"
    window.expand_trace(False)
    assert model.rowCount() == 81 and not model.is_expanded(0)
    window.expand_all_action.trigger()
    # Every Engine frame has two signals; the other frames have none.
    wait_until(lambda: model.rowCount() == 81 + 2 * 40)
    assert model.is_expanded(78)


def test_chronological_find_looks_at_every_frame(window, log_files):
    _chronological(window, log_files)
    window.filters.filter_button.setChecked(False)
    window.filters.search_input.setText("18FF0001x")
    window._find(True)
    assert _selected(window) == (1, -1) and window.graph.cursor_time[0] == pytest.approx(0.005, abs=1e-4)
    window._find(True)
    assert _selected(window) == (3, -1) and window.graph.cursor_time[0] == pytest.approx(0.015, abs=1e-4)
    window._find(False)
    assert _selected(window) == (1, -1)
    window._find(False)  # wraps round to the last one
    assert _selected(window) == (79, -1)
    window.filters.filter_button.setChecked(False)
    window.filters.search_input.setText("zzz")
    window._find(True)
    assert "No frame matches" in window.status_label.text()


def test_chronological_cursor_and_selection_follow_each_other_without_looping(window, log_files, monkeypatch):
    from can_toolbox.canlog.refs import SignalRef

    _chronological(window, log_files)
    window.plot_signal(SignalRef(1, 0x100, "Engine", "Gear"))  # a lane gives cursor 1 its line to drag
    set_cursor_calls, select_calls = [], []
    real_set_cursor, real_select = window.graph.set_cursor, window._select_trace_at_cursor

    def counting_set_cursor(seconds):
        set_cursor_calls.append(seconds)
        real_set_cursor(seconds)

    def counting_select(*args):
        select_calls.append(args)
        real_select(*args)

    monkeypatch.setattr(window.graph, "set_cursor", counting_set_cursor)
    monkeypatch.setattr(window, "_select_trace_at_cursor", counting_select)

    # Cursor 1 dragged: the last frame at or before it is selected, and the cursor is not set again.
    window.graph._cursors[0][0].setValue(0.0251)
    assert _selected(window) == (5, -1)  # 18FF0001x at 25 ms
    assert len(select_calls) == 1 and not set_cursor_calls
    window.graph._cursors[0][0].setValue(0.0249)
    assert _selected(window) == (4, -1) and len(select_calls) == 2 and not set_cursor_calls

    # A row chosen by the user: cursor 1 jumps to its frame; the trace is not asked to follow again.
    window.trace.setCurrentIndex(window.model.index(7, 0))
    assert window.graph.cursor_time[0] == pytest.approx(0.035, abs=1e-4)
    assert len(set_cursor_calls) == 1 and len(select_calls) == 2
    assert _selected(window) == (7, -1)

    # A signal row stands for its frame.
    window.model.expand(0)
    window.trace.setCurrentIndex(window.model.index(2, 0))
    assert _selected(window) == (0, 1) and window.graph.cursor_time[0] == pytest.approx(0.0)
    assert len(set_cursor_calls) == 2 and len(select_calls) == 2
    # Cursor 1 stays on that frame: its signal row stays selected.
    window.graph._cursors[0][0].setValue(0.001)
    assert _selected(window) == (0, 1) and len(select_calls) == 3 and len(set_cursor_calls) == 2
    # Past the end and before the start: the last and the first frame.
    window.graph._cursors[0][0].setValue(5.0)
    assert _selected(window) == (80, -1)
    window.graph._cursors[0][0].setValue(-1.0)
    assert _selected(window) == (0, -1)
    assert len(set_cursor_calls) == 2


def test_chronological_set_cursor_here_selects_the_row_asked_for(window, log_files):
    _chronological(window, log_files)
    window.cursor_to_frame(window.model.index(4, 0))
    assert window.graph.cursor_time[0] == pytest.approx(0.02, abs=1e-4) and _selected(window) == (4, -1)
    window.model.expand(0)
    window.cursor_to_frame(window.model.index(2, 0))  # the second signal of the first frame
    assert window.graph.cursor_time[0] == pytest.approx(0.0) and _selected(window) == (0, 1)


def test_a_new_filter_in_chronological_selects_the_frame_at_the_cursor_again(window, log_files):
    _chronological(window, log_files)
    _move_cursor(window, 0.0251)
    assert _selected(window) == (5, -1)
    window.filters.search_input.setText("engine")
    window.filters.search_input.returnPressed.emit()
    assert _selected(window) == (2, -1)  # the third Engine frame, at 20 ms


def test_workspace_keeps_the_trace_mode(app, window, legacy, log_files, tmp_path):
    _chronological(window, log_files)
    window.graph.restore_cursors(0.05, 0.2, False)
    window.save_workspace(tmp_path / "chrono.json")
    saved = tmp_path / "chrono.cantoolbox.json"
    data = json.loads(saved.read_text(encoding="utf-8"))
    assert data["version"] == 9 and data["trace"]["mode"] == "chronological"

    other = MainWindow(QSettings(str(tmp_path / "other.ini"), QSettings.Format.IniFormat), legacy=legacy)
    try:
        other.open_workspace(saved)
        wait_until(lambda: other.view is not None and not other.is_busy() and len(other.logs) == 1)
        assert other.filters.mode() == "chronological" and other.model.top_count() == 81
        assert other.model.locate(other.trace.currentIndex()) == (10, -1)  # Engine at 50 ms

        # A file from 2.4 has no mode: fixed position (its log is read again).
        del data["trace"]["mode"]
        saved.write_text(json.dumps(data), encoding="utf-8")
        other.open_workspace(saved)
        wait_until(lambda: other.view is not None and not other.is_busy() and len(other.logs) == 1
                   and other.filters.mode() == "fixed")
        assert other.model.rowCount() == 3
    finally:
        other.wait_for_workers()
        other.close()
        other.deleteLater()
        app.processEvents()


def test_the_mode_names_are_translated(window):
    window._set_languages("vi", "gui")
    assert [window.filters.mode_input.itemText(index) for index in range(2)] == ["Theo thời gian", "Vị trí cố định"]
    assert window.filters.mode_input.toolTip() == "Chế độ"


def test_collapsing_under_a_selected_signal_does_not_move_cursor_1(window, log_files):
    """The selection falls back to the frame by itself; that is not the user choosing a row."""
    _chronological(window, log_files)
    window.model.expand(0)
    window.trace.setCurrentIndex(window.model.index(1, 0))  # a signal of the Engine frame at position 0
    window.graph.set_cursor(0.5)
    window._cursor_moved(0.5)
    window.trace.setCurrentIndex(window.model.index(1, 0))
    window.graph.set_cursor(0.5)  # the user drags the cursor on; the signal row stays selected
    before = window.graph.cursor_time[0]
    window.model.collapse(0)
    assert _selected(window) == (0, -1)
    assert window.graph.cursor_time[0] == pytest.approx(before)


def _go_to_dialog(window, text="", *, duration=None, start_epoch=None):
    from can_toolbox.ui.logview.dialogs import GoToTimeDialog

    view = window.view
    return GoToTimeDialog(
        window, window._binder, window.duration() if duration is None else duration,
        view.frames.start_time if start_epoch is None else start_epoch, view.origin_ns, text,
    )


def _press_ok(dialog):
    from PySide6.QtWidgets import QDialogButtonBox

    dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()


def test_go_to_time_dialog_accepts_seconds_and_wall_clock_times(window, log_files):
    import datetime

    _load(window, log_files[0])
    view = window.view
    assert view.frames.start_time > 0 and window.duration() == pytest.approx(1.0)
    dialog = _go_to_dialog(window, "0,25")
    _press_ok(dialog)
    assert dialog.result() == dialog.DialogCode.Accepted and dialog.seconds() == pytest.approx(0.25)

    moment = datetime.datetime.fromtimestamp(view.frames.start_time + view.origin_ns / 1e9 + 0.25)
    for text in (moment.strftime("%H:%M:%S.%f"), moment.strftime("%Y-%m-%d %H:%M:%S.%f")):
        dialog = _go_to_dialog(window, text)
        _press_ok(dialog)
        assert dialog.result() == dialog.DialogCode.Accepted
        assert dialog.seconds() == pytest.approx(0.25, abs=1e-5)


def test_go_to_time_dialog_stays_open_with_a_message_for_a_bad_time(window, log_files):
    _load(window, log_files[0])
    cases = {
        "abc": "Not a time",
        "": "Not a time",
        "5": "outside the log",  # the log is 1 s long
        "-0.5": "outside the log",
        "1.000001": "outside the log",
    }
    for text, message in cases.items():
        dialog = _go_to_dialog(window, text)
        _press_ok(dialog)
        assert dialog.result() != dialog.DialogCode.Accepted, text
        assert message in dialog.error_label.text(), text
    # The edge itself is a valid time.
    dialog = _go_to_dialog(window, "1")
    _press_ok(dialog)
    assert dialog.result() == dialog.DialogCode.Accepted and dialog.seconds() == 1.0
    # A wrong entry is corrected in place and the message goes.
    dialog = _go_to_dialog(window, "7")
    _press_ok(dialog)
    assert dialog.error_label.text()
    dialog.time_input.setText("0.5")
    _press_ok(dialog)
    assert dialog.result() == dialog.DialogCode.Accepted and not dialog.error_label.text()


def test_go_to_time_dialog_says_when_the_log_has_no_start_time(window, log_files):
    _load(window, log_files[0])
    dialog = _go_to_dialog(window, "10:00:00", start_epoch=0.0)
    _press_ok(dialog)
    assert dialog.result() != dialog.DialogCode.Accepted and "no start time" in dialog.error_label.text()
    dialog = _go_to_dialog(window, "0.5", start_epoch=0.0)  # seconds never need one
    _press_ok(dialog)
    assert dialog.result() == dialog.DialogCode.Accepted


def test_go_to_time_dialog_error_is_translated(window, log_files):
    _load(window, log_files[0])
    window._binder.set_language("vi")
    try:
        dialog = _go_to_dialog(window, "nonsense")
        _press_ok(dialog)
        assert "Không đọc được thời điểm" in dialog.error_label.text()
    finally:
        window._binder.set_language("en")


def test_go_to_time_is_a_ctrl_g_action_in_the_view_menu(window, log_files):
    action = window.go_to_time_action
    assert action.shortcut().toString() == "Ctrl+G" and action in window.find_menu.actions()
    assert action.text() == "Go to Time…"
    assert not action.isEnabled()  # no log yet
    _load(window, log_files[0])
    assert action.isEnabled()
    window._binder.set_language("vi")
    try:
        assert action.text() == "Đi tới thời điểm…"
    finally:
        window._binder.set_language("en")


def _answer_go_to(monkeypatch, text, *, asked=None):
    """Make the Go to Time dialog answer ``text`` at once; ``asked`` collects what it offered."""
    from can_toolbox.ui.logview.dialogs import GoToTimeDialog

    def exec_(self):
        if asked is not None:
            asked.append(self.time_input.text())
        self.time_input.setText(text)
        self._accept()
        return self.result()

    monkeypatch.setattr(GoToTimeDialog, "exec", exec_)


def test_go_to_time_moves_cursor_1_and_the_fixed_position_trace(window, log_files, monkeypatch):
    _load(window, log_files[0])
    assert window.filters.mode() == "fixed"
    _answer_go_to(monkeypatch, "0.0251")
    window.go_to_time_action.trigger()
    assert window.graph.cursor_time[0] == pytest.approx(0.0251)
    assert _cell(window, 0, 0) == "0.020"  # every row shows its newest frame at or before the cursor
    assert window.graph.delta_label.text() == "t1 = 0.025 s"


def test_go_to_time_selects_the_frame_at_or_before_the_time_in_chronological_mode(window, log_files, monkeypatch):
    _chronological(window, log_files)
    _answer_go_to(monkeypatch, "0.0251")
    window.go_to_time_action.trigger()
    assert window.graph.cursor_time[0] == pytest.approx(0.0251)
    assert _selected(window) == (5, -1)  # 18FF0001x at 25 ms
    _answer_go_to(monkeypatch, "0.0249")
    window.go_to_time_action.trigger()
    assert _selected(window) == (4, -1)


def test_go_to_time_shows_cursor_1_again_and_updates_the_signal_values(window, log_files, monkeypatch):
    from can_toolbox.canlog.refs import SignalRef

    _load(window, log_files[0])
    window.plot_signal(SignalRef(1, 0x100, "Engine", "Gear"))
    window.cursor_action.trigger()  # switches Cursor off
    assert not window.cursor_action.isChecked()
    _answer_go_to(monkeypatch, "0.0251")
    window.go_to_time_action.trigger()
    assert window.cursor_action.isChecked() and window.graph.cursor_mode() == "one"
    assert _value(window.signal_panel, 0, 1) == "Park"  # frame 2 at 20 ms: Gear = 0
    _answer_go_to(monkeypatch, "0.035")
    window.go_to_time_action.trigger()
    assert _value(window.signal_panel, 0, 1) == "Drive"  # frame 3 at 30 ms: Gear = 1


def test_go_to_time_offers_the_last_answer_again_and_ignores_a_cancelled_dialog(window, log_files, monkeypatch):
    from can_toolbox.ui.logview.dialogs import GoToTimeDialog

    _load(window, log_files[0])
    asked = []
    _answer_go_to(monkeypatch, "0.3", asked=asked)
    window.go_to_time_action.trigger()
    window.go_to_time_action.trigger()
    assert asked == ["", "0.3"]
    before = window.graph.cursor_time[0]
    monkeypatch.setattr(GoToTimeDialog, "exec", lambda self: self.DialogCode.Rejected)
    window.go_to_time_action.trigger()
    assert window.graph.cursor_time[0] == before


# -- New Workspace and unsaved changes ----------------------------------------------


@pytest.fixture
def ask(window, monkeypatch):
    """Turn the Save / Discard / Cancel question on and answer it: set ``ask.answer``, read ``ask.asked``."""
    from PySide6.QtWidgets import QMessageBox

    class Answers:
        answer = QMessageBox.StandardButton.Cancel
        asked = 0

    answers = Answers()

    def fake_ask():
        answers.asked += 1
        return answers.answer

    monkeypatch.setenv("CAN_TOOLBOX_SAVE_PROMPT", "1")
    monkeypatch.setattr(window.workspace_control, "ask_save_changes", fake_ask)
    yield answers
    monkeypatch.setenv("CAN_TOOLBOX_SAVE_PROMPT", "0")  # so the fixture can close the window quietly


def _fill_workspace(window, log_files):
    from can_toolbox.canlog.refs import SignalRef

    _load(window, log_files[0])
    window.filters.search_input.setText("engine")
    window.filters.search_input.returnPressed.emit()
    window.plot_signal(SignalRef(1, 0x100, "Engine", "Gear"))


def test_a_fresh_window_is_clean_and_every_kind_of_edit_makes_it_dirty(window, log_files, tmp_path):
    from can_toolbox.canlog.refs import SignalRef

    assert not window.is_dirty()
    _load(window, log_files[0])
    assert window.is_dirty()  # a log is open that no workspace holds
    window.save_workspace(tmp_path / "state.json")
    assert not window.is_dirty()

    window.graph.set_cursor(0.3)
    assert not window.is_dirty()  # moving a cursor is not a change
    window.plot_signal(SignalRef(1, 0x100, "Engine", "Gear"))
    assert window.is_dirty()
    window.save_workspace(tmp_path / "state.json")
    window.filters.search_input.setText("diag")
    window.filters.search_input.returnPressed.emit()
    assert window.is_dirty()
    window.save_workspace(tmp_path / "state.json")
    window.dbc_assignments = []
    assert window.is_dirty()


def test_opening_a_workspace_leaves_the_window_clean(app, window, legacy, log_files, tmp_path):
    _fill_workspace(window, log_files)
    window.save_workspace(tmp_path / "session.json")
    saved = tmp_path / "session.cantoolbox.json"

    other = MainWindow(QSettings(str(tmp_path / "other.ini"), QSettings.Format.IniFormat), legacy=legacy)
    try:
        assert not other.is_dirty()
        other.open_workspace(saved)
        wait_until(lambda: other.view is not None and not other.is_busy() and other.graph.series)
        assert not other.is_dirty() and other.workspace_control.path == saved
        other.graph.set_cursor(0.1)
        assert not other.is_dirty()
    finally:
        other.wait_for_workers()
        other.close()
        other.deleteLater()
        app.processEvents()


def test_new_workspace_empties_the_session(window, log_files, ask, tmp_path):
    _fill_workspace(window, log_files)
    window.save_workspace(tmp_path / "keep.json")
    window.graph.restore_cursors(0.05, 0.2, True)
    ask.answer = None  # a clean workspace must not ask
    assert window.new_workspace()
    assert ask.asked == 0
    assert window.view is None and len(window.logs) == 0 and window.log_path == ""
    assert window.signals.entries() == [] and window.model.rowCount() == 0
    assert window.dbc_assignments == []
    assert json.loads(window._settings.value("logview/dbc_assignments", type=str)) == []
    assert window.filters.search_input.text() == "" and window.filters.direction() == "all"
    assert window.filters.mode() == "fixed" and window.filters.time_mode() == "relative"
    assert window.graph.cursor_time == [0.0, 0.0] and not window.graph.measuring
    assert window.workspace_control.path is None and not window.is_dirty()
    assert window.file_label.text().startswith("No log loaded") and "New workspace" in window.status_label.text()


def test_new_workspace_asks_before_dropping_changes(window, log_files, ask, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    answers = QMessageBox.StandardButton
    _fill_workspace(window, log_files)

    ask.answer = answers.Cancel
    assert not window.new_workspace() and ask.asked == 1
    assert window.view is not None and window.signals.entries()  # nothing was touched

    # Save, no file yet: Save As; cancelling that dialog cancels the whole action.
    ask.answer = answers.Save
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *_args, **_kwargs: ("", "")))
    assert not window.new_workspace() and window.view is not None
    target = tmp_path / "chosen.cantoolbox.json"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *_args, **_kwargs: (str(target), "")))
    assert window.new_workspace() and target.is_file() and window.view is None

    # Save with a known file writes it directly, no dialog.
    _fill_workspace(window, log_files)
    window.workspace_control.path = target
    target.unlink()
    monkeypatch.setattr(QFileDialog, "getSaveFileName",
                        staticmethod(lambda *_args, **_kwargs: pytest.fail("Save As must not open")))
    assert window.new_workspace() and target.is_file()

    ask.answer = answers.Discard
    _fill_workspace(window, log_files)
    before = ask.asked
    assert window.new_workspace() and ask.asked == before + 1 and window.view is None


def test_an_empty_window_without_a_file_never_asks(window, ask):
    window.filters.search_input.setText("engine")  # dirty by the numbers, but nothing worth saving
    assert window.new_workspace() and ask.asked == 0


def test_a_signal_list_left_after_closing_the_log_is_not_dropped_without_asking(window, log_files, ask):
    from PySide6.QtWidgets import QMessageBox

    _fill_workspace(window, log_files)
    window.close_logs(list(window.logs))
    wait_until(lambda: not window.is_busy())
    assert window.view is None and len(window.signals) == 1
    before = ask.asked
    assert not window.new_workspace() and ask.asked == before + 1 and len(window.signals) == 1  # cancelled
    ask.answer = QMessageBox.StandardButton.Discard
    assert window.new_workspace() and not len(window.signals)


def test_opening_a_workspace_asks_before_replacing_unsaved_changes(window, log_files, ask, tmp_path):
    from PySide6.QtWidgets import QMessageBox

    _fill_workspace(window, log_files)
    window.save_workspace(tmp_path / "other.json")
    other = tmp_path / "other.cantoolbox.json"
    window.filters.search_input.setText("diag")
    window.filters.search_input.returnPressed.emit()

    ask.answer = QMessageBox.StandardButton.Cancel
    window.open_workspace(other)
    assert ask.asked == 1 and window.filters.search_input.text() == "diag"  # still the edited state

    ask.answer = QMessageBox.StandardButton.Discard
    window.open_workspace(other)
    wait_until(lambda: not window.is_busy() and window.filters.search_input.text() == "engine")
    assert ask.asked == 2 and not window.is_dirty()


def test_closing_the_window_asks_before_dropping_unsaved_changes(window, log_files, ask):
    from PySide6.QtWidgets import QMessageBox

    _fill_workspace(window, log_files)
    ask.answer = QMessageBox.StandardButton.Cancel
    assert not window.close() and ask.asked == 1  # the close was ignored
    assert window.view is not None
    ask.answer = QMessageBox.StandardButton.Discard
    assert window.close() and ask.asked == 2


def test_the_save_question_stays_off_when_the_environment_says_so(window, log_files, monkeypatch):
    monkeypatch.setattr(window.workspace_control, "ask_save_changes", lambda: pytest.fail("must not ask"))
    monkeypatch.setenv("CAN_TOOLBOX_SAVE_PROMPT", "0")
    _fill_workspace(window, log_files)
    assert window.is_dirty() and window.confirm_discard_workspace()


def test_new_workspace_waits_for_a_running_load(window, log_files):
    _load(window, log_files[0])
    assert window.new_workspace_action.isEnabled()
    window.open_log(str(log_files[0]))
    assert window.is_busy() and not window.new_workspace_action.isEnabled()
    assert not window.new_workspace()
    wait_until(lambda: not window.is_busy() and window.new_workspace_action.isEnabled())


# -- trace display options ----------------------------------------------------------


def test_the_display_menu_changes_the_trace_and_the_workspace_keeps_it(app, window, legacy, log_files, tmp_path):
    from can_toolbox.canlog.workspace import TraceDisplay

    _load(window, log_files[0])
    assert window.model.index(0, 2).data() == "100" and window._display_actions[("id_hex", True)].isChecked()
    window._display_actions[("id_hex", False)].trigger()
    window._display_actions[("symbolic", False)].trigger()
    assert window.model.index(0, 2).data() == "256"
    assert window.model.display == TraceDisplay(id_hex=False, data_hex=True, symbolic=False)
    assert not window._display_actions[("id_hex", True)].isChecked()
    window.save_workspace(tmp_path / "display.json")

    other = MainWindow(QSettings(str(tmp_path / "other.ini"), QSettings.Format.IniFormat), legacy=legacy)
    try:
        other.open_workspace(tmp_path / "display.cantoolbox.json")
        wait_until(lambda: other.view is not None and not other.is_busy())
        assert other.model.display == window.model.display
        assert other._display_actions[("id_hex", False)].isChecked()
        assert other.model.index(0, 2).data() == "256"
        assert not other.is_dirty()
    finally:
        other.wait_for_workers()
        other.close()
        other.deleteLater()
        app.processEvents()


def test_new_workspace_restores_the_default_display(window, log_files):
    from can_toolbox.canlog.workspace import TraceDisplay

    _load(window, log_files[0])
    window._display_actions[("data_hex", False)].trigger()
    assert window.new_workspace()
    assert window.model.display == TraceDisplay() and window._display_actions[("data_hex", True)].isChecked()


def test_the_timestamp_decimals_default_to_three_and_come_from_settings(app, settings, legacy, log_files):
    from can_toolbox.ui.settings_dialog import TIME_DIGITS_KEY

    viewer = MainWindow(settings, legacy=legacy)
    try:
        assert viewer.model.time_digits == 3 and viewer._time_digits_actions[3].isChecked()
    finally:
        viewer.close()
        viewer.deleteLater()
    settings.setValue(TIME_DIGITS_KEY, 9)
    viewer = MainWindow(settings, legacy=legacy)
    try:
        _load(viewer, log_files[0])
        assert viewer.model.time_digits == 9
        assert len(viewer.model.index(0, 0).data().split(".")[1]) == 9
        settings.setValue(TIME_DIGITS_KEY, 5)  # not a choice: the default applies
        fresh = MainWindow(settings, legacy=legacy)
        assert fresh.model.time_digits == 3
        fresh.close()
        fresh.deleteLater()
    finally:
        viewer.wait_for_workers()
        viewer.close()
        viewer.deleteLater()
        app.processEvents()


def _save_settings(window, monkeypatch, **choices):
    """Open Settings, pick ``choices`` (combo name -> value) and press Save."""
    from PySide6.QtWidgets import QDialog

    from can_toolbox.ui.settings_dialog import SettingsDialog

    def accept(dialog):
        for name, value in choices.items():
            combo = getattr(dialog, name)
            index = combo.findData(value)
            assert index >= 0, (name, value)
            combo.setCurrentIndex(index)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(SettingsDialog, "exec", accept)
    window.settings_action.trigger()


def test_settings_apply_the_trace_and_graph_options_to_the_open_window(window, log_files, monkeypatch):
    from can_toolbox.ui.settings_dialog import LINE_WIDTH_KEY, TIME_DIGITS_KEY

    _load(window, log_files[0])
    window.new_graphics_action.trigger()
    assert len(window.pages.pages) == 2
    _save_settings(window, monkeypatch, time_digits_input="9", line_width_input="3",
                   id_format_input="dec", values_input="numeric")
    assert window.model.time_digits == 9 and window.pinned_panel.model.time_digits == 9
    assert [page.graph.time_digits() for page in window.pages.pages] == [9, 9]
    assert [page.graph.line_width() for page in window.pages.pages] == [3, 3]
    assert window._settings.value(TIME_DIGITS_KEY, type=int) == 9
    assert window._settings.value(LINE_WIDTH_KEY, type=int) == 3
    display = window.model.display
    assert not display.id_hex and display.data_hex and not display.symbolic
    assert window.pinned_panel.model.display == display
    assert window._display_actions[("id_hex", False)].isChecked()  # the trace's right-click menu agrees
    # What the trace menu chose is what Settings shows next, and Save leaves it alone.
    window._display_actions[("data_hex", False)].trigger()
    _save_settings(window, monkeypatch)
    assert not window.model.display.data_hex and not window.model.display.id_hex


def test_cancelling_settings_changes_nothing(window, log_files, monkeypatch):
    from PySide6.QtWidgets import QDialog

    from can_toolbox.ui.settings_dialog import LINE_WIDTH_KEY, TIME_DIGITS_KEY, SettingsDialog

    _load(window, log_files[0])
    display, width = window.model.display, window.graph.line_width()

    def change_and_cancel(dialog):
        dialog.id_format_input.setCurrentIndex(dialog.id_format_input.findData("dec"))
        dialog.line_width_input.setCurrentIndex(dialog.line_width_input.findData("4"))
        dialog.time_digits_input.setCurrentIndex(dialog.time_digits_input.findData("9"))
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(SettingsDialog, "exec", change_and_cancel)
    window.settings_action.trigger()
    assert window.model.display == display and window.graph.line_width() == width
    assert window.model.time_digits == 3 and window._time_digits_actions[3].isChecked()
    assert not window._settings.contains(LINE_WIDTH_KEY) and not window._settings.contains(TIME_DIGITS_KEY)


def _titles(menu):
    return [action.text() for action in menu.actions() if not action.isSeparator()]


def test_the_view_menu_holds_commands_and_the_options_are_in_settings(window):
    assert _titles(window.view_menu) == [
        "Trace", "Logs", "Markers", "DBC Files", "Statistics", "Log Info", "Signal Browser", "Reset Panel Layout",
        "Expand All", "Collapse All", "Cursor", "2 Cursors", "Graphics", "Find", "Marker Actions", "Undo Remove",
    ]
    assert _titles(window.graphics_menu) == ["Fit X", "Fit Y", "Default All Y"]
    assert _titles(window.find_menu) == ["Find in Trace", "Find Next", "Find Previous", "Go to Time…",
                                         "Clear Trace Filters"]
    assert _titles(window.marker_menu) == ["New Marker…", "Add Marker at Cursor", "Next Marker", "Previous Marker"]
    assert window.signal_browser_action.isCheckable() and not window.signal_browser_action.isChecked()
    assert window.signal_browser_action.icon().isNull()  # an icon would hide the tick


def test_signal_browser_is_ticked_like_the_other_panels(window, log_files):
    window.show()
    window.signal_browser_action.trigger()
    assert window.browser_dock.isVisible() and window.signal_browser_action.isChecked()
    window.browser_dock.close()
    assert not window.signal_browser_action.isChecked()
    window.open_log(str(log_files[0]))
    # A panel can be shown or hidden while a log loads, this one like the others.
    assert window.is_busy() and window.signal_browser_action.isEnabled()
    wait_until(lambda: not window.is_busy())
    window.hide()


def test_add_logs_and_add_folder_are_beside_open_log_in_the_file_menu(window):
    assert _titles(window.file_menu)[:3] == ["Open Log…", "Add Logs…", "Add Folder…"]
    assert window.add_logs_action not in window.measurement_menu.actions()
    assert window.add_folder_action not in window.measurement_menu.actions()


def test_the_command_search_still_finds_the_options(window, log_files):
    _load(window, log_files[0])
    items = {(item.label, item.hint.split("    ")[0]): item for item in window.command_items()}
    assert ("Dec", "Trace ▸ Display ▸ ID") in items and ("Dec", "Trace ▸ Display ▸ Data") in items
    items[("3 px", "Settings ▸ Line Width")].run()
    assert window.graph.line_width() == 3
    assert any(path == "Settings ▸ Timestamp Decimals" for _title, path in items)


# -- copy and export selection ------------------------------------------------------


def _select_rows(window, *rows):
    from PySide6.QtCore import QItemSelection, QItemSelectionModel

    selection = QItemSelection()
    for row in rows:
        index = window.model.index(row, 0)
        selection.select(index, index.siblingAtColumn(7))
    window.trace.selectionModel().select(
        selection, QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows)


def test_ctrl_c_copies_the_selected_rows_with_a_header(window, log_files):
    from PySide6.QtTest import QTest

    _chronological(window, log_files)
    window.model.expand(0)  # the first Engine frame and its signals
    _select_rows(window, 0, 1, 2, 3)
    assert window.trace.selected_rows().tolist() == [0, 1, 2, 3]
    QApplication.clipboard().setText("before")
    QTest.keyClick(window.trace, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    lines = QApplication.clipboard().text().split("\n")
    assert lines[0] == "Time\tChn\tID\tName\tDir\tType\tDLC\tData"
    assert lines[1].split("\t")[:4] == ["0.000", "1", "100", "Engine"]
    assert lines[2].split("\t")[3] == "Rpm" and lines[3].split("\t")[3] == "Gear"  # signal rows are copied too
    assert lines[4].split("\t")[2] == "18FF0001x" and len(lines) == 5
    assert "Copied 4 rows" in window.status_label.text()


def test_copy_follows_the_hidden_columns_and_the_display_options(window, log_files):
    _chronological(window, log_files)
    window.trace.setColumnHidden(1, True)
    window._display_actions[("id_hex", False)].trigger()
    _select_rows(window, 0)
    window.copy_trace_selection()
    lines = QApplication.clipboard().text().split("\n")
    assert lines[0] == "Time\tID\tName\tDir\tType\tDLC\tData"
    assert lines[1].split("\t")[1] == "256"


def test_copy_with_nothing_selected_or_too_much_selected_says_so(window, log_files, monkeypatch):
    from can_toolbox.ui.logview import trace as trace_module

    _chronological(window, log_files)
    window.trace.clearSelection()
    QApplication.clipboard().setText("kept")
    window.copy_trace_selection()
    assert QApplication.clipboard().text() == "kept" and "Select rows" in window.status_label.text()
    monkeypatch.setattr(trace_module, "COPY_LIMIT", 2)
    _select_rows(window, 0, 1, 2)
    window.copy_trace_selection()
    assert QApplication.clipboard().text() == "kept" and "Too many rows to copy: 3" in window.status_label.text()


def test_the_trace_selects_several_rows(window, log_files):
    _chronological(window, log_files)
    _select_rows(window, 1, 2, 5)
    assert window.trace.selected_rows().tolist() == [1, 2, 5]
    assert window.trace.selectionMode().name == "ExtendedSelection"


def test_the_export_dialog_for_a_selection_ignores_range_and_filter(window, log_files, tmp_path):
    import numpy as np

    _load(window, log_files[0])
    rows = np.asarray([5, 1, 9])
    dialog = _dialog(window, tmp_path, selection=rows)
    try:
        assert "3 selected frames" in dialog.whole.text() and dialog.whole.isChecked()
        assert not any(widget.isEnabled() for widget in (dialog.between, dialog.custom, dialog.start_input,
                                                         dialog.end_input, dialog.filtered_input))
        request = dialog.build().request
        assert request.start_s is None and request.end_s is None and not request.filtered
        assert request.rows.tolist() == [5, 1, 9]
    finally:
        dialog.deleteLater()


def test_export_selection_writes_only_the_selected_frames(window, log_files, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QDialog

    from can_toolbox.canlog import open_log
    from can_toolbox.ui.logview.export_dialog import ExportDialog

    _chronological(window, log_files)
    window.model.expand(0)
    # Table rows 0-2 are the first Engine frame and its two signal rows, row 3 the first 18FF0001x frame.
    _select_rows(window, 1, 2, 3)
    monkeypatch.setattr(ExportDialog, "exec", lambda self: self._accept() or QDialog.DialogCode.Accepted)
    window.export_selection()
    wait_until(lambda: "Exported" in window.status_label.text())
    frames = open_log(tmp_path / "drive_cut.blf").frames
    assert frames.arbitration_id.tolist() == [0x100, 0x18FF0001]
    assert window.last_export.frames == 2


def test_export_selection_needs_a_selection(window, log_files, monkeypatch):
    from can_toolbox.ui.logview.export_dialog import ExportDialog

    _chronological(window, log_files)
    window.trace.clearSelection()
    monkeypatch.setattr(ExportDialog, "exec", lambda self: pytest.fail("no dialog without a selection"))
    window.export_selection()
    assert "Select frames" in window.status_label.text()


# -- workspace regressions from review -------------------------------------------


def test_a_workspace_with_missing_logs_never_overwrites_the_previous_file(window, log_files, tmp_path, monkeypatch):
    from can_toolbox.canlog.workspace import SourceEntry, Workspace, save_workspace

    monkeypatch.setenv("CAN_TOOLBOX_SAVE_PROMPT", "1")
    _load(window, log_files[0])
    first = tmp_path / "a.cantoolbox.json"
    window.save_workspace(first)
    saved = first.read_text(encoding="utf-8")
    broken = tmp_path / "b.cantoolbox.json"
    save_workspace(broken, Workspace(sources=(SourceEntry(str(tmp_path / "gone.blf")),), filter="abc"))
    window.open_workspace(broken)
    assert "not found" in window.status_label.text()
    assert window.workspace_control.path == broken and not window.is_dirty()  # it opened: Save goes to b, not a
    assert window.filters.search_input.text() == "abc"
    assert window.confirm_discard_workspace() is True
    assert first.read_text(encoding="utf-8") == saved


def test_nothing_is_saved_while_a_workspace_is_still_loading(window, log_files, monkeypatch):
    monkeypatch.setenv("CAN_TOOLBOX_SAVE_PROMPT", "1")
    _load(window, log_files[0])
    window.workspace_control.pending = object()
    monkeypatch.setattr(window.workspace_control, "ask_save_changes", lambda: pytest.fail("a half-loaded state is not offered"))
    assert window.confirm_discard_workspace() is True
    window.workspace_control.pending = None


def test_the_regex_toggle_is_part_of_the_workspace(window, log_files, tmp_path):
    from can_toolbox.canlog.workspace import load_workspace

    _load(window, log_files[0])
    window.filters.regex_button.setChecked(True)
    window.filters.set_search("^(Engine|Brake)")
    saved = window.current_workspace()
    assert saved.filter_regex is True
    window.save_workspace(tmp_path / "r.cantoolbox.json")
    window.filters.regex_button.setChecked(False)
    assert window.is_dirty()
    window.open_workspace(tmp_path / "r.cantoolbox.json")
    wait_until(lambda: window.workspace_control.pending is None and not window.is_busy())
    assert window.filters.regex_button.isChecked() and window.filters.search_input.text() == "^(Engine|Brake)"
    assert load_workspace(tmp_path / "r.cantoolbox.json").filter_regex is True
    assert not window.is_dirty()
    window.new_workspace()
    assert not window.filters.regex_button.isChecked()


def test_an_invalid_regex_in_a_workspace_does_not_keep_the_previous_filter(window, log_files):
    _load(window, log_files[0])
    window.filters.set_search("Engine")
    assert window.filters.current_filter().query
    window.filters.restore_filters("(", 0, "all", True, True)
    assert window.filters.search_input.property("invalid")
    assert not window.filters.current_filter().query


def test_open_logs_are_sources_of_one_measurement_with_one_enabled(window, log_files, tmp_path):
    import shutil

    _load(window, log_files[0])
    second = tmp_path / "second.blf"
    shutil.copy(log_files[0], second)
    window.open_log(str(second))
    wait_until(lambda: len(window.logs) == 2 and not window.is_busy() and not window.is_decoding())
    first, last = window.logs.entries
    assert (first.enabled, last.enabled) == (False, True) and window.logs.active is last
    measurement = window.logs.measurement()
    assert measurement.enabled() == (1,) and [source.log for source in measurement.sources] == [first.log, last.log]
    window.logs.set_active(first)
    assert window.logs.measurement().enabled() == (0,) and (first.enabled, last.enabled) == (True, False)
    assert window.view.frames is first.log.frames  # one enabled source is shown as read


def _engine_log(path, channel, raw=0x1F40):
    """Ten Engine frames on one channel (0 is CAN 1)."""
    with can.BLFWriter(path) as writer:
        for index in range(10):
            writer.on_message_received(can.Message(
                timestamp=1_700_000_200 + index * 0.01, arbitration_id=0x100, is_extended_id=False,
                data=bytes([raw & 0xFF, raw >> 8, 0, 0, 0, 0, 0, 0]), channel=channel,
            ))
    return path


def test_a_plotted_signal_follows_its_message_to_another_channel(window, log_files, tmp_path):
    """Plotted from a log with Engine on CAN 1, the signal is still drawn when Engine was logged on CAN 2."""
    from can_toolbox.canlog.refs import SignalRef

    _load(window, log_files[0])
    window.plot_signal(SignalRef(1, 0x100, "Engine", "Rpm").follow())
    ref = window.signals.entries()[0].ref
    assert ref.follows
    assert window.series_for(ref).channel == 1

    window.close_logs(list(window.logs))
    _load(window, _engine_log(tmp_path / "can2.blf", channel=1, raw=0x4E20))
    wait_until(lambda: window.series_for(ref) is not None)
    series = window.series_for(ref)
    assert series.channel == 2 and series.values[0] == 5000.0
    assert series.label == "Rpm (Engine, CAN 2)"
    assert [entry.ref for entry in window.signals.entries()] == [ref]


def test_a_signal_stored_on_two_channels_is_restored_once_and_follows(window, log_files, tmp_path):
    from dataclasses import replace

    from can_toolbox.canlog.refs import SignalRef
    from can_toolbox.canlog.workspace import GraphicsPage, PlottedSignal

    _load(window, log_files[0])
    pinned = [PlottedSignal(SignalRef(channel, 0x100, "Engine", "Rpm")) for channel in (1, 2)]
    workspace = replace(window.current_workspace(), graphics=(GraphicsPage(signals=tuple(pinned)),))
    window.workspace_control.restore_view_settings(workspace)
    assert [entry.ref for entry in window.signals.entries()] == [SignalRef(1, 0x100, "Engine", "Rpm").follow()]
    assert "was stored for several channels" in window.info.toPlainText()


def test_a_workspace_page_with_more_than_twenty_signals_ticks_the_first_twenty(window, log_files):
    from dataclasses import replace

    from can_toolbox.canlog.refs import SignalRef
    from can_toolbox.canlog.workspace import GraphicsPage, PlottedSignal, SignalGroup
    from can_toolbox.ui.logview.signal_set import MAX_SIGNALS

    _load(window, log_files[0])
    loose = tuple(PlottedSignal(SignalRef(1, 0x100, "Engine", f"S{number}")) for number in range(3))
    grouped = tuple(PlottedSignal(SignalRef(1, 0x100, "Engine", f"G{number}")) for number in range(22))
    late = SignalGroup("Late", (PlottedSignal(SignalRef(1, 0x100, "Engine", "Late")),))
    page = GraphicsPage(groups=(SignalGroup("First", grouped), late), signals=loose)
    workspace = replace(window.current_workspace(), graphics=(page,))
    rebuilds = []
    window.signals.changed.connect(lambda: rebuilds.append(True))
    window.workspace_control.restore_view_settings(workspace)
    assert len(rebuilds) <= 2, "one rebuild for the page (and one for plot mode), not one per signal"
    names = [entry.ref.signal for entry in window.signals.entries()]
    assert names == [f"G{number}" for number in range(22)] + ["Late", "S0", "S1", "S2"]  # all of them listed
    assert [entry.ref.signal for entry in window.signals.visible_entries()] == names[:MAX_SIGNALS]
    assert [entry.visible for entry in window.signals.entries()] == [True] * MAX_SIGNALS + [False] * 6
    assert [group.name for group in window.signals.groups] == ["First", "Late"]
    assert "was stored for several channels" not in window.info.toPlainText()


def test_export_asks_before_replacing_a_file(window, log_files, tmp_path, monkeypatch):
    from can_toolbox.ui.logview.export_dialog import ExportDialog

    _load(window, log_files[0])
    old = tmp_path / "cut.csv"
    old.write_text("old", encoding="ascii")
    dialog = _dialog(window, tmp_path)
    try:
        for key, box in dialog.format_inputs.items():
            box.setChecked(key == "csv")
        monkeypatch.setattr(ExportDialog, "_confirm_replace", lambda _self, _paths: False)
        dialog._accept()
        assert dialog.job is None and dialog.error_label.text() == "Nothing was exported."
        monkeypatch.setattr(ExportDialog, "_confirm_replace", lambda _self, _paths: True)
        dialog._accept()
        assert dialog.job.overwrite
        assert old.read_text(encoding="ascii") == "old"  # the dialog writes nothing itself
    finally:
        dialog.deleteLater()


def test_open_folder_link_follows_the_last_export(window, log_files, tmp_path, monkeypatch):
    from PySide6.QtGui import QDesktopServices

    from can_toolbox.canlog.export import JobResult

    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile()))
    assert window.open_folder_button.isHidden()
    window._engine_log = []
    window._on_exported(JobResult(1, (tmp_path / "cut.csv",), ()))
    assert not window.open_folder_button.isHidden()
    window.open_folder_button.click()
    assert opened == [tmp_path.as_posix()]
    _load(window, log_files[0])
    assert window.open_folder_button.isHidden()


def test_signals_past_twenty_are_listed_unticked_and_the_window_says_so(window, log_files):
    from can_toolbox.canlog.refs import SignalRef
    from can_toolbox.ui.logview.signal_set import MAX_SIGNALS

    _load(window, log_files[0])
    for number in range(MAX_SIGNALS):
        window.signals.add(SignalRef(1, 0x100, "Engine", f"S{number}"))
    window._set_status("Ready")
    extra = window.signals.add(SignalRef(1, 0x100, "Engine", "Extra"))
    assert extra is not None and not extra.visible and len(window.signals) == MAX_SIGNALS + 1
    assert "at most 20 signals" in window.status_label.text()
    assert "at most 20 signals" in window.graph.delta_label.text()
    wait_until(lambda: window.decode_worker is None or not window.decode_worker.isRunning())
    QApplication.processEvents()
    assert "at most 20 signals" in window.graph.delta_label.text(), "a finished decode wiped the warning"
    assert extra.ref not in window.logs.current.series and extra.ref not in window._decode_queue
