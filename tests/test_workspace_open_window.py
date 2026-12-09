"""Opening a workspace in the real window: a merge that fails or is cancelled must not let Save overwrite the file."""

from __future__ import annotations

import threading

import pytest

pytest.importorskip("PySide6.QtCore")
from PySide6.QtWidgets import QFileDialog, QMessageBox  # noqa: E402

from can_toolbox.canlog.refs import SignalRef  # noqa: E402
from can_toolbox.canlog.workspace import load_workspace  # noqa: E402
from can_toolbox.ui.logview import source_control  # noqa: E402
from tests.test_logview_window import (  # noqa: E402, F401  (fixtures and helpers)
    app,
    legacy,
    log_files,
    settings,
    wait_until,
    window,
)
from tests.test_measurement_window import _settled, _two_logs  # noqa: E402

pytestmark = pytest.mark.gui

RPM = SignalRef(1, 0x100, "Engine", "Rpm")
GEAR = SignalRef(1, 0x100, "Engine", "Gear")


def _saved_pair(window, log_files, tmp_path, name, ref, marker, *, open_logs=True):  # noqa: F811
    """Two merged logs with one plotted signal and one marker, saved as ``<name>.cantoolbox.json``."""
    if open_logs:
        _two_logs(window, log_files, tmp_path)
    window.plot_signal(ref)
    assert window.marker_control.add_at(0.1, marker) is not None
    path = tmp_path / f"{name}.cantoolbox.json"
    assert window.save_workspace(path)
    return path


def _gated_build(monkeypatch):
    """Hold the merged-view build until the returned event is set; the build itself is the real one."""
    gate = threading.Event()
    real = source_control.build_merged_view

    def slow(measurement, assignments, task=None):
        gate.wait(30)
        return real(measurement, assignments, task)

    monkeypatch.setattr(source_control, "build_merged_view", slow)
    return gate


def _try_to_save(window, monkeypatch):  # noqa: F811
    """What the window's Save does with unsaved changes (the prompt's default answer), when the user names no file."""
    monkeypatch.setenv("CAN_TOOLBOX_SAVE_PROMPT", "1")
    asked = []
    monkeypatch.setattr(window.workspace_control, "ask_save_changes", lambda: QMessageBox.StandardButton.Save)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args, **kwargs: asked.append(args) or ("", ""))
    try:
        return window.workspace_control.confirm_discard(), asked
    finally:
        monkeypatch.setenv("CAN_TOOLBOX_SAVE_PROMPT", "0")  # so the fixture can close the window quietly


def test_a_failed_workspace_merge_leaves_the_file_untouched(window, log_files, tmp_path, monkeypatch):  # noqa: F811
    saved = _saved_pair(window, log_files, tmp_path, "pair", RPM, "First")
    before = saved.read_bytes()
    window.workspace_control.reset()

    def fail(*_args, **_kwargs):
        raise MemoryError("no memory")

    monkeypatch.setattr(source_control, "build_merged_view", fail)
    window.open_workspace(saved)
    _settled(window)

    control = window.workspace_control
    assert control.path is None and control.deferred is None and window.windowTitle() == "CAN Toolbox"
    assert "left unchanged" in window.status_label.text() and "no memory" in window.status_label.text()
    assert len(window.logs) == 2 and sum(entry.enabled for entry in window.logs) == 1
    assert control.is_dirty()

    allowed, asked = _try_to_save(window, monkeypatch)
    assert allowed is False and len(asked) == 1  # it asked for a name, and none was given
    assert saved.read_bytes() == before


def test_a_cancelled_workspace_merge_leaves_the_file_untouched(window, log_files, tmp_path, monkeypatch):  # noqa: F811
    saved = _saved_pair(window, log_files, tmp_path, "pair", RPM, "First")
    before = saved.read_bytes()
    window.workspace_control.reset()
    gate = _gated_build(monkeypatch)

    window.open_workspace(saved)
    wait_until(lambda: window.source_control.building)
    window.source_control.cancel_load()
    gate.set()
    _settled(window)

    control = window.workspace_control
    assert control.path is None and control.deferred is None and window.windowTitle() == "CAN Toolbox"
    assert "left unchanged" in window.status_label.text() and "cancelled" in window.status_label.text()
    allowed, asked = _try_to_save(window, monkeypatch)
    assert allowed is False and len(asked) == 1
    assert saved.read_bytes() == before


def test_closing_a_log_while_the_workspace_merge_is_built_detaches_it_from_its_file(window, log_files, tmp_path,  # noqa: F811
                                                                                     monkeypatch):
    saved = _saved_pair(window, log_files, tmp_path, "pair", RPM, "First")
    before = saved.read_bytes()
    window.workspace_control.reset()
    gate = _gated_build(monkeypatch)

    window.open_workspace(saved)
    wait_until(lambda: window.source_control.building)
    window.close_logs([window.logs.entries[1]])  # fewer than two logs are enabled now: no merged view will come
    control = window.workspace_control
    assert control.deferred is None and control.path is None and "left unchanged" in window.status_label.text()

    gate.set()
    _settled(window)
    assert control.path is None and control.deferred is None and len(window.logs) == 1
    allowed, asked = _try_to_save(window, monkeypatch)
    assert allowed is False and len(asked) == 1
    assert saved.read_bytes() == before


def test_a_merged_workspace_is_clean_only_once_its_view_is_restored(window, log_files, tmp_path, monkeypatch):  # noqa: F811
    saved = _saved_pair(window, log_files, tmp_path, "pair", RPM, "First")
    window.workspace_control.reset()
    gate = _gated_build(monkeypatch)

    window.open_workspace(saved)
    wait_until(lambda: window.source_control.building)
    control = window.workspace_control
    assert control.deferred is not None and control.is_dirty()  # the signals and markers are still to come
    assert control.path == saved

    gate.set()
    _settled(window)
    assert control.deferred is None and not control.is_dirty() and control.path == saved
    assert [entry.ref.signal for entry in window.signals.entries()] == ["Rpm"]


def test_opening_a_second_workspace_starts_from_a_clean_view(window, log_files, tmp_path):  # noqa: F811
    first = _saved_pair(window, log_files, tmp_path, "first", RPM, "First")
    window.signals.clear()
    window.marker_control.clear()
    second = _saved_pair(window, log_files, tmp_path, "second", GEAR, "Second", open_logs=False)
    window.workspace_control.reset()
    window.open_workspace(first)
    _settled(window)
    assert [entry.ref.signal for entry in window.signals.entries()] == ["Rpm"]
    assert [marker.name for marker in window.markers.user()] == ["First"]

    window.open_workspace(second)
    # The logs are still being read: nothing of the first workspace is left to be saved under the second one's name.
    current = window.workspace_control.current()
    assert current.graphics[0].signals == () and not current.markers.user()
    _settled(window)

    assert window.save_workspace(second)
    stored = load_workspace(second)
    assert [plotted.ref.signal for plotted in stored.graphics[0].signals] == ["Gear"]
    assert [marker.name for marker in stored.markers.user()] == ["Second"]
