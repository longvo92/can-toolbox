"""Explore sample data: the shipped log and DBC open offline, stay apart from the user's data, and can be left."""

from __future__ import annotations

import json
import os
import sys

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from can_toolbox import app_paths  # noqa: E402
from can_toolbox.ui.main_window import MainWindow  # noqa: E402
from tests.test_logview_window import (  # noqa: E402,F401  (fixtures)
    app,
    legacy,
    log_files,
    settings,
    wait_until,
)

pytestmark = pytest.mark.gui


@pytest.fixture
def local(tmp_path, monkeypatch):
    folder = tmp_path / "local"
    monkeypatch.setenv("LOCALAPPDATA", str(folder))
    return folder / "CAN Toolbox" / "sample"


@pytest.fixture
def window(app, settings, legacy, local):  # noqa: F811
    """A fresh window: nothing assigned, nothing open."""
    viewer = MainWindow(settings, legacy=legacy)
    yield viewer
    viewer.wait_for_workers()
    viewer.close()
    viewer.deleteLater()
    app.processEvents()


def _settle(window):
    wait_until(lambda: not window.is_busy() and window.dbc_worker is None and not window.is_decoding())


def _explore(window):
    window.graph.other_button.click()
    _settle(window)


def _plotted(window):
    return [entry.ref.signal for entry in window.signals.entries()]


def _stored(settings, key):  # noqa: F811
    return str(settings.value(key, ""))


def test_explore_opens_the_sample_with_two_signals_and_stores_none_of_its_paths(window, settings, local):  # noqa: F811
    assert window.graph.other_button.text() == "Explore sample data"
    _explore(window)

    assert _plotted(window) == ["VehSpeed", "EngSpeed"]
    assert len(window.view.frames) == 11_520 and window.model.rowCount() == 6
    state = window.logs.current
    units = {entry.ref.signal: state.series[entry.ref].unit for entry in window.signals.entries()}
    assert units == {"VehSpeed": "km/h", "EngSpeed": "rpm"}
    assert window.sample_button.isVisibleTo(window) and "Sample data" in window.sample_button.text()
    assert not window.workspace_control.is_dirty()
    for key in ("logview/last_log", "logview/recent", "logview/dbc_assignments"):
        assert "city_drive" not in _stored(settings, key) and "vehicle.dbc" not in _stored(settings, key), key


@pytest.mark.parametrize("how", ["open_log", "open_logs", "add_logs"])
def test_opening_a_real_log_leaves_no_sample_frames_dbc_or_signals(window, log_files, how):  # noqa: F811
    _explore(window)

    argument = str(log_files[0]) if how == "open_log" else [str(log_files[0])]
    getattr(window, how)(argument)
    _settle(window)

    assert [entry.path for entry in window.logs] == [str(log_files[0])]
    assert window.dbc_assignments == [] and _plotted(window) == []
    assert len(window.view.frames) == 81 and not window.sample_button.isVisibleTo(window)


def test_a_dbc_the_user_added_to_the_sample_stays_and_close_empties_the_session(window, settings, log_files):  # noqa: F811
    window.export_definitions = "mine.yaml"
    _explore(window)
    window.add_dbcs([str(log_files[1])])
    _settle(window)
    window.workspace_control.mark_clean()

    window.sample_button.click()

    assert not len(window.logs) and window.view is None and _plotted(window) == []
    assert window.dbc_assignments == [(str(log_files[1]), 0)]
    assert json.loads(_stored(settings, "logview/dbc_assignments")) == [[str(log_files[1]), 0]]
    assert window.export_definitions == "mine.yaml"
    assert not window.sample_button.isVisibleTo(window)


def test_the_sample_is_kept_when_the_user_cancels_leaving_it(window, log_files, monkeypatch):  # noqa: F811
    _explore(window)
    monkeypatch.setattr(window.workspace_control, "confirm_discard", lambda: False)

    window.open_log(str(log_files[0]))
    _settle(window)

    assert len(window.view.frames) == 11_520 and window.sample_control.active()


def test_a_saved_sample_workspace_reopens_after_a_restart(app, window, settings, legacy, local, tmp_path,  # noqa: F811
                                                          monkeypatch):
    bundle = tmp_path / "_MEI123"  # a one-file exe unpacks here, and the folder is gone after the run
    (bundle / "sample").mkdir(parents=True)
    for name in app_paths.SAMPLE_FILES:
        (bundle / "sample" / name).write_bytes((app_paths._SOURCE_ROOT / "examples" / "sample" / name).read_bytes())
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(bundle), raising=False)
    monkeypatch.setattr(app_paths, "resource_path", lambda name: app_paths._SOURCE_ROOT / "resources" / name)
    _explore(window)
    saved = tmp_path / "mine.cantoolbox.json"
    assert window.workspace_control.save(saved)
    assert "_MEI" not in saved.read_text(encoding="utf-8")
    for name in app_paths.SAMPLE_FILES:
        (local / name).unlink()

    restarted = MainWindow(settings, legacy=legacy)
    try:
        assert "_MEI" not in "".join(_stored(settings, key) for key in settings.allKeys())
        restarted.workspace_control.open(saved)
        _settle(restarted)
        assert _plotted(restarted) == ["VehSpeed", "EngSpeed"]
        assert len(restarted.view.frames) == 11_520 and not restarted.logs.missing
        assert restarted.sample_button.isVisibleTo(restarted)
    finally:
        restarted.wait_for_workers()
        restarted.close()
        restarted.deleteLater()


def test_a_missing_sample_file_is_reported_and_nothing_is_assigned(window, tmp_path, monkeypatch):
    monkeypatch.setattr(app_paths, "sample_source", lambda name: tmp_path / "gone" / name)

    window.graph.other_button.click()

    assert window.dbc_assignments == [] and not len(window.logs)
    assert "Cannot open the sample data" in window.status_label.text()
    assert "city_drive.blf" in window.graph.placeholder.text().replace("\u200b", "")


def test_the_sample_is_offered_only_on_an_empty_session(window, log_files):  # noqa: F811
    window.dbc_assignments = [(str(log_files[1]), 0)]
    assert not window.graph.other_button.isVisibleTo(window.graph)
    window.dbc_assignments = []
    assert window.graph.other_button.isVisibleTo(window.graph)
