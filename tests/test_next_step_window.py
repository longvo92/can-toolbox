"""The next step and the status bar summary in the real window: no premature success, no popup after a load."""

from __future__ import annotations

import os
import shutil
import threading

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
import can  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from can_toolbox.canlog.refs import SignalRef  # noqa: E402
from tests.test_logview_window import (  # noqa: E402,F401  (fixtures)
    _load,
    app,
    legacy,
    log_files,
    settings,
    wait_until,
    window,
)

pytestmark = pytest.mark.gui


def _dbc(path, message_id=256, name="Engine", length=8):
    path.write_text(f'VERSION ""\nNS_ :\nBS_:\nBU_: ECU\nBO_ {message_id} {name}: {length} ECU\n'
                    ' SG_ Value : 0|8@1+ (1,0) [0|255] "" ECU\n', encoding="ascii")
    return path


def _settle(window):  # noqa: F811
    wait_until(lambda: not window.is_busy() and window.dbc_worker is None and not window.is_decoding())


def _record(window, monkeypatch):  # noqa: F811
    """Every guidance state the graph on screen is given, in order."""
    states = []
    draw = window.graph.set_guidance

    def record(state):
        states.append(state.state)
        draw(state)

    monkeypatch.setattr(window.graph, "set_guidance", record)
    return states


def _gate_dbc_loads(monkeypatch):
    """Each DBC load on a worker waits for its own event."""
    from can_toolbox.canlog.database import LogDatabase

    gates = []
    load = LogDatabase.load

    def slow(cls, assignments, **_options):
        if threading.current_thread() is not threading.main_thread():
            gate = threading.Event()
            gates.append(gate)
            gate.wait(30)
        return load(assignments)

    monkeypatch.setattr(LogDatabase, "load", classmethod(slow))
    return gates


def _press(button, key=Qt.Key.Key_Return):
    assert button.focusPolicy() & Qt.FocusPolicy.TabFocus
    QTest.keyClick(button, key)


def test_before_a_log_the_assigned_dbc_is_kept_and_a_log_is_asked_for(window, monkeypatch):  # noqa: F811
    asked = []
    monkeypatch.setattr(window, "_choose_log", lambda: asked.append("log"))
    assert window.graph.guidance.state == "no_log" and "DBC" in window.graph.placeholder.text()
    assert window.summary_button.isHidden() and window.warnings_button.isHidden()
    _press(window.graph.next_button)
    assert asked == ["log"] and window.dbc_assignments


def test_a_load_shows_a_summary_inline_and_opens_no_panel(window, log_files):  # noqa: F811
    window.show()
    _load(window, log_files[0])
    _settle(window)
    assert window.info_dock.isHidden()
    assert window.summary_button.text() == "1 log · CAN 1, 2 · 81 frames"
    assert window.graph.guidance.state == "matches" and "expand its Trace row" in window.graph.placeholder.text()
    window._search_frames("Engine")  # a Trace filter does not change what is open
    assert len(window.view.rows) == 40 and window.summary_button.text() == "1 log · CAN 1, 2 · 81 frames"
    window.logs_dock.close()
    _press(window.summary_button, Qt.Key.Key_Space)
    QApplication.processEvents()
    assert not window.logs_dock.isHidden()


def test_a_slow_dbc_never_shows_success_and_a_superseded_load_changes_nothing(window, log_files, tmp_path,  # noqa: F811
                                                                              monkeypatch):
    window.dbc_assignments = []
    _load(window, log_files[0])
    assert window.graph.guidance.state == "raw" and window.graph.guidance.action == "add_dbc"
    gates = _gate_dbc_loads(monkeypatch)
    states = _record(window, monkeypatch)
    window.add_dbcs([_dbc(tmp_path / "first.dbc")])
    wait_until(lambda: len(gates) == 1)
    assert window.graph.guidance.state == "dbc_loading" and not window.graph.busy_bar.isHidden()
    assert window.graph.next_button.isHidden() and window.model.rowCount()  # the raw Trace stays usable
    first = window.dbc_worker
    window.add_dbcs([_dbc(tmp_path / "second.dbc", name="Other")])
    wait_until(lambda: len(gates) == 2)
    gates[0].set()
    wait_until(lambda: not first.isRunning())
    QApplication.processEvents()
    assert window.graph.guidance.state == "dbc_loading" and "matches" not in states
    gates[1].set()
    _settle(window)
    assert window.graph.guidance.state == "matches" and window.graph.busy_bar.isHidden()


def test_a_broken_dbc_is_named_and_never_shows_success(window, log_files, tmp_path, monkeypatch):  # noqa: F811
    broken = tmp_path / "broken.dbc"
    broken.write_text("BO_ this is not a database\n", encoding="ascii")
    window.dbc_assignments = []
    _load(window, log_files[0])
    states = _record(window, monkeypatch)
    window.add_dbcs([broken])
    _settle(window)
    state = window.graph.guidance
    assert (state.state, state.action, state.secondary) == ("dbc_problem", "dbc_files", "")
    assert "broken.dbc" in window.graph.placeholder.text() and "matches" not in states
    window.add_dbcs([log_files[1]])  # the good one beside it still decodes
    _settle(window)
    state = window.graph.guidance
    assert (state.state, state.secondary) == ("dbc_problem", "add_signals")


@pytest.mark.parametrize("message_id, channel, state", [
    (256, 1, "matches"),
    (256, 2, "no_match"),  # the message is on CAN 1, the DBC on CAN 2
    (2147483648 + 256, 0, "no_match"),  # extended 0x100 is not the standard 0x100 of the log
    (2147483648 + 0x18FF0001, 2, "matches"),
])
def test_a_match_counts_the_channel_and_the_id_format(window, log_files, tmp_path, message_id, channel, state):  # noqa: F811
    window.dbc_assignments = [(str(_dbc(tmp_path / "other.dbc", message_id)), channel)]
    _load(window, log_files[0])
    _settle(window)
    assert window.graph.guidance.state == state


def test_hidden_signals_and_a_new_graphics_tab_say_how_to_plot(window, log_files):  # noqa: F811
    _load(window, log_files[0])
    _settle(window)
    window.plot_signal(SignalRef(1, 0x100, "Engine", "Rpm"))
    _settle(window)
    assert window.graph.series and window.graph.empty_area.isHidden()
    window.signals.set_visible(window.signals.entries()[0], False)
    assert window.graph.guidance.state == "hidden" and not window.graph.empty_area.isHidden()
    window.pages.add()
    assert window.graph.guidance.state == "matches" and window.graph.guidance.action == "add_signals"


def test_a_replacement_log_without_a_listed_signal_warns_while_log_info_is_closed(window, log_files, tmp_path):  # noqa: F811
    _load(window, log_files[0])
    _settle(window)
    window.plot_signal(SignalRef(1, 0x100, "Engine", "Rpm"))
    other = tmp_path / "other.blf"
    with can.BLFWriter(other) as writer:
        writer.on_message_received(can.Message(timestamp=1_700_000_000, arbitration_id=0x200, data=b"\0",
                                               is_extended_id=False, channel=0))
    _load(window, other)
    _settle(window)
    assert window.graph.guidance.state == "no_match" and window.info_dock.isHidden()
    assert not window.warnings_button.isHidden() and "Rpm" in window.warnings_button.toolTip()
    _press(window.warnings_button, Qt.Key.Key_Space)
    assert not window.info_dock.isHidden() and "Rpm" in window.info.toPlainText()


def test_cancel_and_retry_and_a_failed_read(window, log_files, tmp_path, monkeypatch):  # noqa: F811
    bad = tmp_path / "bad.blf"
    bad.write_bytes(b"not a log")
    window.open_log(str(log_files[0]))
    assert window.graph.guidance.state == "reading" and not window.graph.busy_bar.isHidden()
    window.cancel_button.click()
    _settle(window)
    assert (window.graph.guidance.state, window.graph.guidance.action) == ("cancelled", "retry")
    _press(window.graph.next_button)
    _settle(window)
    assert window.graph.guidance.state == "matches" and window.view is not None

    window.open_log(str(bad))
    _settle(window)
    state = window.graph.guidance
    assert (state.state, state.action, state.secondary) == ("matches", "add_signals", "retry")
    assert "bad.blf" in window.graph.placeholder.text() and "drive.blf" not in window.graph.placeholder.text()
    assert not window.warnings_button.isHidden() and "bad.blf" in window.warnings_button.toolTip()
    assert window.summary_button.text().startswith("1 log ·")  # the failed file is not counted

    window.close_logs(list(window.logs))
    window.open_log(str(bad))
    _settle(window)
    state = window.graph.guidance
    assert (state.state, state.action, state.secondary) == ("failed", "retry", "open_log")


def test_rapidly_replaced_logs_end_on_the_last_one(window, log_files, tmp_path, monkeypatch):  # noqa: F811
    second = tmp_path / "second.blf"
    shutil.copy(log_files[0], second)
    window.open_log(str(log_files[0]))
    window.open_log(str(second))  # queued behind the first
    assert "1 of 2" in window.graph.placeholder.text()
    wait_until(lambda: window.view is not None and window.log_path == str(second) and not window.is_busy())
    _settle(window)
    assert window.graph.guidance.state == "matches"
    assert window.summary_button.text() == "1 log · CAN 1, 2 · 81 frames"


def test_the_summary_follows_the_active_logs(window, log_files, tmp_path):  # noqa: F811
    second = tmp_path / "second.blf"
    shutil.copy(log_files[0], second)
    _load(window, log_files[0])
    window.add_logs([str(second)])
    _settle(window)
    wait_until(lambda: window.logs.merged is not None and window.logs.current is window.logs.merged)
    assert window.summary_button.text() == "2 logs · CAN 1, 2 · 162 frames"
    first, other = list(window.logs)
    window.set_source_enabled(other, False)
    _settle(window)
    assert window.summary_button.text() == "1 log · CAN 1, 2 · 81 frames"
    window.set_source_enabled(first, False)
    _settle(window)
    assert window.summary_button.text() == "0 logs active"
    assert (window.graph.guidance.state, window.graph.guidance.action) == ("no_active", "show_logs")
    window.set_source_enabled(first, True)
    _settle(window)
    assert window.summary_button.text() == "1 log · CAN 1, 2 · 81 frames"
    window.close_logs(list(window.logs))
    assert window.summary_button.isHidden() and window.graph.guidance.state == "no_log"


def test_a_remembered_log_is_not_named_before_anything_is_open(app, settings, legacy, log_files):  # noqa: F811
    from can_toolbox.ui.main_window import MainWindow

    settings.setValue("logview/last_log", str(log_files[0]))
    viewer = MainWindow(settings, legacy=legacy)
    try:
        assert viewer.file_label.text().startswith("No log loaded")
        assert viewer.reload_action.isEnabled()  # the last log is still one step away
    finally:
        viewer.wait_for_workers()
        viewer.close()
        viewer.deleteLater()
        app.processEvents()
