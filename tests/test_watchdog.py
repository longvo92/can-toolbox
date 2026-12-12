"""The stall watchdog: what it records, what it refuses to guess, and where only the app turns it on."""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from can_toolbox.app_paths import stall_log_path  # noqa: E402
from can_toolbox.ui.watchdog import MAX_BYTES, StallWatchdog, Tracker  # noqa: E402

pytestmark = pytest.mark.gui

_SRC = Path(__file__).resolve().parents[1] / "src" / "can_toolbox"


def block_the_ui_for_a_while() -> None:
    time.sleep(0.4)  # releases the GIL, like the slow C++ calls that freeze a window


def _threads() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name == "ui-watchdog" and t.is_alive()]


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def _pump(app, seconds: float, done=lambda: False) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        app.processEvents()
        if done():
            return True
        time.sleep(0.01)
    return done()


def _entries(path: Path) -> list[str]:
    if not path.is_file():
        return []
    return [block for block in path.read_text(encoding="utf-8").split("\n\n") if block.strip()]


@pytest.fixture
def running(app, tmp_path):
    watchdog = StallWatchdog(tmp_path / "ui-stalls.log")
    watchdog.start()
    _pump(app, 0.3)
    yield watchdog
    watchdog.stop()


def test_the_log_is_in_the_local_app_data_folder(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert stall_log_path() == tmp_path / "CAN Toolbox" / "ui-stalls.log"


def test_a_stall_has_the_stack_seen_while_it_lasted():
    tracker = Tracker(100.0)
    assert tracker.poll(100.05, lambda: "S") == []
    for now in (100.1, 100.15, 100.2, 100.25, 100.3):
        tracker.poll(now, lambda: "S")
    tracker.beat(100.4)
    [(gap, stack)] = tracker.poll(100.41, lambda: "T")
    assert stack == "S" and gap == pytest.approx(0.4)
    assert tracker.poll(100.46, lambda: "T") == []


def test_a_late_watchdog_gives_no_stack():
    tracker = Tracker(100.0)
    assert tracker.poll(100.5, lambda: "S") == []  # woke 500 ms late
    tracker.beat(100.6)
    [(gap, stack)] = tracker.poll(100.61, lambda: "S")
    assert stack is None and gap == pytest.approx(0.6)


def test_a_stall_never_seen_has_no_stack():
    tracker = Tracker(100.0)
    tracker.beat(100.4)  # the GIL was held: no wake-up during the stall
    [(_gap, stack)] = tracker.poll(100.41, lambda: "S")
    assert stack is None


def test_short_gaps_and_sleep_are_ignored():
    tracker = Tracker(100.0)
    for now in (100.15, 100.3, 3700.0):  # the last one: the PC slept
        tracker.beat(now)
    assert tracker.poll(3700.01, lambda: "S") == []


def test_a_blocked_ui_is_logged_with_the_function(app, running):
    before = len(_entries(running.path))
    block_the_ui_for_a_while()
    assert _pump(app, 5.0, lambda: len(_entries(running.path)) > before)
    _pump(app, 0.3)
    # a busy machine can add an entry of its own: exactly one is ours
    [entry] = [e for e in _entries(running.path)[before:] if "in block_the_ui_for_a_while" in e]
    assert "UI stalled" in entry
    assert "time.sleep" not in entry  # no source text


def test_a_quiet_ui_logs_nothing(app, running):
    before = len(_entries(running.path))
    _pump(app, 1.0)
    # short hitches of a shared runner or a busy PC are real stalls; a long one here would be a bug
    long = [e for e in _entries(running.path)[before:] if int(e.split("UI stalled ")[1].split()[0]) >= 1000]
    assert long == []


def test_an_unwritable_log_is_reported_once_and_does_not_raise(app, tmp_path):
    folder = tmp_path / "taken"
    folder.mkdir()  # a folder where the file should be
    watchdog = StallWatchdog(folder)
    reported = []
    watchdog.failed.connect(reported.append)
    watchdog.start()
    try:
        _pump(app, 0.3)
        block_the_ui_for_a_while()
        assert _pump(app, 5.0, lambda: bool(reported))
        block_the_ui_for_a_while()
        _pump(app, 1.0)
        assert len(reported) == 1
    finally:
        watchdog.stop()


def test_a_full_log_moves_aside(tmp_path):
    path = tmp_path / "ui-stalls.log"
    path.write_text("x" * MAX_BYTES, encoding="utf-8")
    StallWatchdog(path)._write(0.3, None)
    assert (tmp_path / "ui-stalls.log.1").stat().st_size == MAX_BYTES
    assert "stack unavailable" in path.read_text(encoding="utf-8")


def test_stop_leaves_no_thread(app, tmp_path):
    others = len(_threads())
    watchdog = StallWatchdog(tmp_path / "log")
    watchdog.start()
    assert len(_threads()) == others + 1
    watchdog.stop()
    assert len(_threads()) == others


def test_only_the_app_entry_point_turns_it_on():
    """Tests and scripts open windows too: they must never write the user's log."""
    users = [path.relative_to(_SRC).as_posix() for path in _SRC.rglob("*.py")
             if "StallWatchdog(" in path.read_text(encoding="utf-8") and path.name != "watchdog.py"]
    assert users == [os.path.join("ui", "app.py").replace(os.sep, "/")]
