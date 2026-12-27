# ruff: noqa: F811  (fixtures imported from test_logview_window)
"""What a stress test of the real window found: each test drives the window the way the bug was met."""

from __future__ import annotations

import threading

import can
import pytest

pytest.importorskip("PySide6.QtCore")
from PySide6.QtGui import QKeySequence  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox  # noqa: E402

from can_toolbox.canlog.trace_sort import ID, TIME  # noqa: E402
from tests.test_logview_window import (  # noqa: E402,F401  (fixtures and helpers)
    _dialog,
    _load,
    app,
    legacy,
    log_files,
    settings,
    wait_until,
    window,
)

pytestmark = pytest.mark.gui

EPOCH = 1_700_000_000


def _settled(viewer):
    for _ in range(3):
        QApplication.processEvents()
        wait_until(lambda: not viewer.is_busy() and not viewer.is_decoding() and viewer.sort_control.worker is None
                   and viewer.dbc_worker is None)


def _chronological(viewer):
    viewer.filters.mode_input.setCurrentIndex(viewer.filters.mode_input.findData("chronological"))
    _settled(viewer)


def _write(path, count, *, ids=(0x100,), start=EPOCH):
    """``count`` time stamps 10 ms apart, one frame of every ID at each."""
    with can.BLFWriter(path) as writer:
        for index in range(count):
            for arbitration_id in ids:
                writer.on_message_received(can.Message(timestamp=start + index * 0.01, arbitration_id=arbitration_id,
                                                       is_extended_id=False, data=bytes(8), channel=0))
    return path


def _selected(viewer):
    """(ID, row of the frame table) of the frame selected in the trace."""
    row = viewer.model.frame_row(viewer.model.frame_position(viewer.trace.currentIndex()))
    return int(viewer.view.frames.arbitration_id[row]), row


# -- the trace ---------------------------------------------------------------------------


def test_expand_all_keeps_a_frame_near_the_end_on_screen(window, tmp_path):
    _load(window, _write(tmp_path / "long.blf", 2000))
    window.resize(1200, 700)
    window.show()
    _chronological(window)
    window.graph.set_cursor(window.duration())
    window._cursor_moved(window.duration())
    selected = _selected(window)
    window.expand_trace(True)
    wait_until(lambda: window.expand_worker is None)
    assert _selected(window) == selected
    shown = window.trace.visualRect(window.trace.currentIndex())
    assert window.trace.viewport().rect().contains(shown.center())


def test_sorting_keeps_the_selected_frame_among_frames_with_its_time_stamp(window, tmp_path):
    _load(window, _write(tmp_path / "ties.blf", 50, ids=(0x100, 0x200, 0x300)))
    _chronological(window)
    window.trace.setCurrentIndex(window.model.top_index(30))  # the first of three frames at 0.1 s
    selected = _selected(window)
    assert selected[0] == 0x100
    for column in (ID, ID, TIME):
        window.sort_control.header_clicked(column)
        _settled(window)
        assert _selected(window) == selected
    window.filters.set_search("100")
    _settled(window)
    assert _selected(window) == selected
    window.filters.set_search("200-300")  # the frame is gone: the last one at the cursor, as ever
    _settled(window)
    assert _selected(window)[0] == 0x300


def test_reloading_keeps_the_search_field_focused_and_the_filter_row_in_place(window, log_files):
    _load(window, log_files[0])
    window.resize(900, 600)
    window.show()
    QApplication.processEvents()
    field, bar = window.filters.search_input, window.filter_area.horizontalScrollBar()
    window.filter_area.setFixedWidth(150)  # narrower than moving controls into the menu can make the row
    QApplication.processEvents()
    assert bar.maximum() > 0, "the row must be too wide for this test"
    field.setFocus()
    window.reload_action.trigger()
    _settled(window)
    assert field.window().focusWidget() is field and bar.value() == 0

    bar.setValue(bar.maximum())
    window.find_action.trigger()
    assert bar.value() == 0


def test_the_statistics_tab_says_when_the_trace_filter_leaves_frames_out(window, log_files):
    _load(window, log_files[0])
    tabs = window.statistics_tabs
    assert tabs.tabText(0) == "Messages" and tabs.tabToolTip(0) == ""
    window.filters.set_search("100")
    _settled(window)
    assert tabs.tabText(0) == "Messages (filtered)" and "40 of 81" in tabs.tabToolTip(0)
    window.filters.set_search("")
    _settled(window)
    assert tabs.tabText(0) == "Messages"

    window.filters.set_search("100")
    _settled(window)
    window.close_logs(list(window.logs.entries))
    _settled(window)
    assert window.view is None and tabs.tabText(0) == "Messages" and tabs.tabToolTip(0) == ""


def test_the_mode_and_time_lists_are_wide_enough_for_their_texts(window):
    window.show()
    for language in ("en", "vi"):
        window._binder.set_language(language) if hasattr(window._binder, "set_language") else None
        QApplication.processEvents()
        for combo in (window.filters.mode_input, window.filters.time_input):
            assert combo.width() >= combo.sizeHint().width()


# -- the graph and its cursors -----------------------------------------------------------


def test_cursors_never_stay_beyond_the_end_of_a_shorter_view(window, tmp_path):
    long, short = _write(tmp_path / "long.blf", 500), _write(tmp_path / "short.blf", 50)
    _load(window, long)
    window.add_logs([str(short)])
    _settled(window)
    window.graph.set_cursor_mode("two")
    window.graph.restore_cursors(4.5, 4.0, True)
    entry = window.logs.entries[0]
    window.set_source_enabled(entry, False)
    _settled(window)
    assert window.duration() < 1
    assert max(window.graph.cursor_time) <= window.duration()
    window.set_source_enabled(entry, True)
    _settled(window)
    assert window.duration() > 4


def test_ctrl_equals_zooms_in_like_ctrl_plus(window):
    keys = window.zoom_in_action.shortcuts()
    assert keys[0] == QKeySequence("Ctrl++") and QKeySequence("Ctrl+=") in keys


# -- export ------------------------------------------------------------------------------


def test_the_span_between_the_cursors_is_offered_on_an_empty_graphics_tab(window, log_files, monkeypatch):
    from can_toolbox.ui.logview.export_dialog import ExportDialog

    _load(window, log_files[0])
    window.graph.set_cursor_mode("two")
    window.graph.restore_cursors(0.1, 0.3, True)
    window.new_graphics_action.trigger()
    assert not window.graph.series and window.graph.measuring
    seen = []
    monkeypatch.setattr(ExportDialog, "exec",
                        lambda dialog: seen.append((dialog.between.isEnabled(), dialog._cursors))
                        or QDialog.DialogCode.Rejected)
    window.export_action.trigger()
    assert seen[0][0] and sorted(seen[0][1]) == pytest.approx([0.1, 0.3])


@pytest.mark.parametrize("text", ["nan", "inf", "-inf"])
def test_the_export_range_refuses_what_is_not_a_number(window, log_files, tmp_path, text):
    _load(window, log_files[0])
    dialog = _dialog(window, tmp_path)
    try:
        dialog.custom.setChecked(True)
        for start, end in ((text, "0.2"), ("0.1", text)):
            dialog.start_input.setText(start)
            dialog.end_input.setText(end)
            with pytest.raises(ValueError, match="range in seconds"):
                dialog.build()
    finally:
        dialog.deleteLater()


# -- DBC files ---------------------------------------------------------------------------


def test_a_dbc_that_cannot_be_read_is_marked_and_the_good_one_still_decodes(window, log_files, tmp_path):
    from tests.test_dbc_panel_window import _node

    bad = tmp_path / "bad.dbc"
    bad.write_text("not a dbc {{{", encoding="ascii")
    _load(window, log_files[0])
    window.add_dbcs([str(bad)])
    _settled(window)
    button = window.dbc_errors_button
    assert not button.isHidden() and "1" in button.text() and "bad.dbc" in button.toolTip()
    rows = {(_node(window, "All channels").child(row).text(0)): _node(window, "All channels").child(row)
            for row in range(2)}
    assert set(rows) == {"engine.dbc", "bad.dbc  (Cannot be read)"}
    assert "Invalid syntax" in rows["bad.dbc  (Cannot be read)"].toolTip(0)
    assert [entry.message for entry in window.source.catalog()] == ["Engine"]

    window.remove_dbcs([(str(bad), 0)])
    _settled(window)
    assert button.isHidden() and _node(window, "All channels").child(0).text(0) == "engine.dbc"


def test_a_dbc_that_cannot_be_read_is_marked_when_a_log_is_opened(window, log_files, tmp_path):
    bad = tmp_path / "bad.dbc"
    bad.write_text("not a dbc {{{", encoding="ascii")
    window.dbc_assignments = [(str(bad), 0)]
    _load(window, log_files[0])
    _settled(window)
    assert not window.dbc_errors_button.isHidden()


# -- speed -------------------------------------------------------------------------------


def test_opening_a_log_sorts_its_frames_by_message_once_and_not_on_the_ui_thread(window, log_files, monkeypatch):
    from can_toolbox.canlog import decode

    threads = []
    real = decode.rows_by_message

    def counted(table):
        threads.append(threading.current_thread() is threading.main_thread())
        return real(table)

    for module in ("can_toolbox.canlog.view", "can_toolbox.canlog.signals"):
        monkeypatch.setattr(f"{module}.rows_by_message", counted, raising=False)
    window.filters.set_search("Rpm > 1")
    _load(window, log_files[0])
    _settled(window)
    assert [entry.message for entry in window.source.catalog()] == ["Engine"]
    window.apply_databases()  # another DBC set changes names, not which frames belong together
    _settled(window)
    window.source.catalog()
    assert threads == [False]


# -- questions ---------------------------------------------------------------------------


def test_the_buttons_of_a_question_are_in_the_gui_language(app, monkeypatch):
    from can_toolbox.i18n import translate
    from can_toolbox.ui.widgets import ask_question

    buttons = QMessageBox.StandardButton
    texts = {}

    def run(box):
        texts.update({button: box.button(button).text() for button in buttons if box.button(button) is not None})
        assert box.defaultButton() is box.button(buttons.Save)
        return buttons.Discard.value

    monkeypatch.setattr(QMessageBox, "exec", run)
    answer = ask_question(None, lambda key: translate("vi", key), "t", "x",
                          buttons.Save | buttons.Discard | buttons.Cancel, buttons.Save)
    assert answer == buttons.Discard
    assert texts == {buttons.Save: "Lưu", buttons.Discard: "Bỏ qua", buttons.Cancel: "Hủy"}
