# ruff: noqa: F811  (fixtures imported from test_logview_window)
"""An online measurement in the window, on python-can's virtual bus (no hardware): Start, the growing trace and
statistics, Follow, what is disabled meanwhile, Stop opening the capture's BLF, and closing while it runs."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
can = pytest.importorskip("can")

from PySide6.QtWidgets import QApplication  # noqa: E402

from can_toolbox.canlog.live import HardwareChannel, HardwareConfig  # noqa: E402
from tests.test_logview_window import MainWindow, app, legacy, settings, wait_until  # noqa: E402, F401

pytestmark = pytest.mark.gui

_DBC = """VERSION ""
NS_ :
BS_:
BU_: ECU
BO_ 256 Engine: 8 ECU
 SG_ Rpm : 0|16@1+ (1,0) [0|16383] "rpm" ECU
BO_ 512 Brake: 8 ECU
 SG_ Pressure : 0|8@1+ (1,0) [0|255] "bar" ECU
"""


@pytest.fixture
def online(app, settings, legacy, tmp_path, monkeypatch):
    """A window whose hardware is one virtual channel, a sender on the same bus and a capture folder in tmp_path."""
    monkeypatch.setenv("CAN_TOOLBOX_VIRTUAL_BUS", "1")
    name = f"online-{tmp_path.name}"
    window = MainWindow(settings, legacy=legacy)
    window.set_hardware(HardwareConfig((HardwareChannel(1, "virtual", name, bitrate=500_000),)),
                        str(tmp_path / "captures"))
    sender = can.Bus(interface="virtual", channel=name)
    yield window, sender, tmp_path
    sender.shutdown()
    if window.is_online():
        window.stop_measurement()
    wait_until(lambda: not window.is_busy())
    window.wait_for_workers()
    window.close()
    window.deleteLater()


def _send(sender, count: int, arbitration_id: int = 0x100, start: int = 0) -> None:
    for index in range(count):
        sender.send(can.Message(arbitration_id=arbitration_id, is_extended_id=False,
                                data=[(start + index) & 0xFF, (start + index) >> 8, 0, 0, 0, 0, 0, 0]))


def _pump(window, condition, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    assert condition()


def test_start_shows_frames_as_they_arrive_and_stop_opens_the_capture(online):
    window, sender, tmp_path = online
    window.filters.mode_input.setCurrentIndex(0)  # chronological
    window.start_measurement()
    assert window.is_online() and window.is_busy() and window.stop_action.isEnabled()
    assert not window.start_action.isEnabled() and not window.filters.follow_button.isHidden()
    assert window.measure_button.defaultAction() is window.stop_action
    _send(sender, 50)
    _pump(window, lambda: window.model.top_count() == 50)
    _send(sender, 25, 0x200)
    _pump(window, lambda: window.model.top_count() == 75)
    assert "Online" in window.status_label.text() and "75 frames" in window.status_label.text()
    window.stop_measurement()
    assert not window.is_online()
    wait_until(lambda: not window.is_busy() and window.view is not None and not window.view.__class__.__name__ == "LiveView")
    files = list((tmp_path / "captures").glob("capture_*.blf"))
    assert len(files) == 1
    assert len(window.logs) == 1 and Path(window.logs.entries[0].path) == files[0]
    assert len(window.view.frames) == 75 and window.model.top_count() == 75
    assert window.filters.follow_button.isHidden()
    assert window.measure_button.defaultAction() is window.start_action


def test_fixed_position_shows_one_row_per_message(online):
    window, sender, _ = online
    window.filters.mode_input.setCurrentIndex(1)
    window.start_measurement()
    _send(sender, 30, 0x100)
    _send(sender, 30, 0x200)
    _pump(window, lambda: window.model.top_count() == 2 and len(window.view.frames) == 60)
    window.stop_measurement()


def test_what_changes_the_open_logs_waits_for_stop(online):
    window, sender, _ = online
    window.start_measurement()
    for action in (window.open_action, window.add_logs_action, window.add_folder_action, window.export_action,
                   window.new_workspace_action, window.open_workspace_action,
                   window.start_action):
        assert not action.isEnabled(), action.text()
    assert window.filters.search_input.isEnabled() and window.signal_panel.isEnabled()
    window.open_logs(["nothing.blf"])
    assert "Stop the measurement" in window.status_label.text()
    window.stop_measurement()


def test_scrolling_up_leaves_follow_and_the_button_takes_it_up_again(online):
    window, sender, _ = online
    window.filters.mode_input.setCurrentIndex(0)
    window.start_measurement()
    _send(sender, 400)
    _pump(window, lambda: window.model.top_count() == 400)
    assert window._online.follow
    bar = window.trace.verticalScrollBar()
    bar.setValue(0)
    window._trace_scrolled()
    _pump(window, lambda: not window._online.follow)
    assert not window.filters.follow_button.isChecked()
    window.filters.follow_button.setChecked(True)
    assert window._online.follow
    window.stop_measurement()


def test_closing_the_window_while_measuring_finishes_the_file(online, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: asked.append(args[2]) or QMessageBox.StandardButton.Yes)
    window, sender, tmp_path = online
    window.start_measurement()
    _send(sender, 20)
    _pump(window, lambda: len(window.view.frames) == 20)
    window.close()
    assert asked and not window.is_online()
    files = list((tmp_path / "captures").glob("capture_*.blf"))
    assert len(files) == 1 and not list((tmp_path / "captures").glob("*.tmp"))
    from can_toolbox.canlog.reader import open_log

    assert len(open_log(files[0]).frames) == 20


def _dbc(tmp_path):
    dbc = tmp_path / "engine.dbc"
    dbc.write_text(_DBC, encoding="ascii")
    return dbc


def test_a_signal_added_while_measuring_is_drawn_from_the_window(online):
    from can_toolbox.canlog.refs import SignalRef

    window, sender, tmp_path = online
    window.dbc_assignments = [(str(_dbc(tmp_path)), 0)]
    window.start_measurement()
    _send(sender, 40)
    _pump(window, lambda: len(window.view.frames) == 40)
    window._online._statistics()  # the catalog follows the messages seen so far
    assert [entry.message for entry in window.signal_browser._catalog] == ["Engine"]
    ref = SignalRef(1, 0x100, "Engine", "Rpm")
    window.plot_signal(ref)
    state = window.logs.current
    assert ref in state.series and len(state.series[ref].time) == 40
    window._online._graph()
    assert window.graph is not None
    window.stop_measurement()


def test_a_dbc_set_while_measuring_names_the_messages(online):
    window, sender, tmp_path = online
    window.start_measurement()
    _send(sender, 10)
    _pump(window, lambda: len(window.view.frames) == 10)
    assert window.signal_browser._catalog == []
    window.dbc_assignments = [(str(_dbc(tmp_path)), 0)]
    window.apply_databases()
    _pump(window, lambda: window.dbc_worker is None)  # a DBC not parsed yet loads off the GUI thread
    assert [entry.message for entry in window.signal_browser._catalog] == ["Engine"]
    window.stop_measurement()


def test_a_failing_refresh_is_reported_and_stops_the_measurement_when_it_repeats(online, monkeypatch):
    window, sender, tmp_path = online
    window.start_measurement()
    monkeypatch.setattr(type(window.view), "extend", lambda self, frames: 1 / 0)
    for _ in range(5):
        window._online._tick()
    assert not window.is_online()
    assert any("live display failed" in note for note in window._session_notes)


def test_a_capture_without_a_file_opens_nothing(online, monkeypatch):
    from can_toolbox.canlog import live

    window, sender, tmp_path = online
    window.start_measurement()
    _send(sender, 5)
    _pump(window, lambda: len(window.view.frames) == 5)
    real = live.Capture.stop

    def stop(self):
        result = real(self)
        result.path.unlink()  # a file that never got finalized
        return result

    monkeypatch.setattr(live.Capture, "stop", stop)
    window.stop_measurement()
    assert not len(window.logs) and "without a file" in window.status_label.text()


def test_keyboard_scrolling_leaves_follow(online):
    window, sender, _ = online
    window.filters.mode_input.setCurrentIndex(0)
    window.start_measurement()
    _send(sender, 400)
    _pump(window, lambda: window.model.top_count() == 400)
    window.trace.verticalScrollBar().setValue(0)  # what Up / PageUp / Ctrl+Home do: no actionTriggered
    _pump(window, lambda: not window._online.follow)
    window.stop_measurement()


def test_a_configuration_that_cannot_start_says_so_and_changes_nothing(online, monkeypatch):
    window, sender, tmp_path = online
    window.set_hardware(HardwareConfig(), str(tmp_path))
    called = []
    monkeypatch.setattr(window, "edit_hardware", lambda: called.append(True))
    window.start_measurement()
    assert called and not window.is_online() and window.view is None


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _paced(window, clock):
    """A running measurement whose ticks are run by hand, on ``clock``."""
    window.start_measurement()
    online = window._online
    online._timer.stop()
    online._clock = clock
    online._graphed = online._counted = clock()
    return online


def _run(online, clock, cost: float = 0.0, monkeypatch=None) -> int:
    """One timer tick that takes ``cost`` seconds; the delay planned for the next one, in ms."""
    real = type(online)._tick

    def tick(self):
        clock.now += cost
        real(self)

    monkeypatch.setattr(type(online), "_tick", tick)
    online._timer.stop()
    online._run()
    assert not online._timer.isActive()  # planned after the screen has been painted, not before
    for _ in range(3):
        QApplication.processEvents()
    monkeypatch.undo()
    return online._timer.interval() if online._timer.isActive() else 0


def test_the_next_tick_waits_as_long_as_the_last_one_took(online, monkeypatch):
    window, _, _ = online
    clock = _Clock()
    measurement = _paced(window, clock)
    assert _run(measurement, clock, 0.005, monkeypatch) == 66  # a cheap tick keeps about 15 Hz
    assert _run(measurement, clock, 0.2, monkeypatch) == 200
    assert _run(measurement, clock, 0.005, monkeypatch) == 66  # and it recovers
    window.stop_measurement()


def test_the_paint_of_a_tick_counts_as_its_cost(online, monkeypatch):
    from PySide6.QtWidgets import QWidget

    window, _, _ = online
    clock = _Clock()
    measurement = _paced(window, clock)

    class Slow(QWidget):
        def paintEvent(self, event) -> None:
            clock.now += 0.3

    slow = Slow()
    slow.show()
    QApplication.processEvents()
    real = type(measurement)._tick
    monkeypatch.setattr(type(measurement), "_tick", lambda self: (slow.update(), real(self)))
    measurement._run()
    for _ in range(3):
        QApplication.processEvents()
    assert measurement._timer.interval() >= 300
    slow.deleteLater()
    window.stop_measurement()


def test_the_graph_and_statistics_follow_elapsed_time(online, monkeypatch):
    window, _, _ = online
    clock = _Clock()
    measurement = _paced(window, clock)
    ran = []
    monkeypatch.setattr(measurement, "_graph", lambda: ran.append("graph"))
    monkeypatch.setattr(measurement, "_statistics", lambda: ran.append("statistics"))
    for _ in range(15):  # about one second of quick ticks
        clock.now += 0.066
        measurement._tick()
    assert ran.count("graph") == 5 and ran.count("statistics") == 1
    ran.clear()
    for _ in range(5):  # slow ticks: the graph is drawn by the time passed, not every third tick
        clock.now += 0.5
        measurement._tick()
    assert ran.count("graph") == 5 and ran.count("statistics") == 2
    window.stop_measurement()


def test_no_tick_is_planned_after_stop(online, monkeypatch):
    window, _, _ = online
    measurement = _paced(window, _Clock())
    measurement._run()
    window.stop_measurement()  # before the planning after the paint has run
    for _ in range(3):
        QApplication.processEvents()
    assert not measurement._timer.isActive()
    measurement._run()
    for _ in range(3):
        QApplication.processEvents()
    assert not measurement._timer.isActive()


def test_a_tick_that_raises_still_plans_the_next_one(online, monkeypatch):
    window, _, _ = online
    measurement = _paced(window, _Clock())

    def broken(status):
        raise RuntimeError("the status line")

    monkeypatch.setattr(measurement, "_status", broken)
    with pytest.raises(RuntimeError):
        measurement._run()
    for _ in range(3):
        QApplication.processEvents()
    assert measurement._timer.isActive()
    window.stop_measurement()
