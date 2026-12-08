"""A workspace whose logs are gone still opens: the rest is restored and the logs are listed as missing."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

pytest.importorskip("PySide6.QtCore")
from PySide6.QtWidgets import QApplication  # noqa: E402

from can_toolbox.canlog.bitrate import Bitrate  # noqa: E402
from tests.test_logview_window import (  # noqa: E402, F401  (fixtures and helpers)
    _load,
    app,
    legacy,
    log_files,
    settings,
    wait_until,
    window,
)

pytestmark = pytest.mark.gui


def _settled(viewer):
    for _ in range(3):
        QApplication.processEvents()
        wait_until(lambda: not viewer.is_busy() and not viewer.is_decoding())


def _saved_workspace(window, log_files, tmp_path):  # noqa: F811
    """A workspace with a DBC, a filter, a plotted signal and a group, saved next to ``drive.blf``."""
    from can_toolbox.canlog.refs import SignalRef

    _load(window, log_files[0])
    window.filters.search_input.setText("engine")
    window.filters.search_input.returnPressed.emit()
    window.plot_signal(SignalRef(1, 0x100, "Engine", "Gear"))
    window.signals.new_group("Powertrain")
    window.bitrates = {1: Bitrate(500_000)}
    path = tmp_path / "session.cantoolbox.json"
    window.save_workspace(path)
    assert path.is_file()
    return path


def _sources(path):
    document = json.loads(path.read_text(encoding="utf-8"))
    return document["measurement"]["sources"]


def test_the_title_names_the_open_workspace(window, log_files, tmp_path):  # noqa: F811
    assert window.windowTitle() == "CAN Toolbox"
    saved = _saved_workspace(window, log_files, tmp_path)
    assert window.windowTitle() == "CAN Toolbox | session"

    window.workspace_control.reset()
    assert window.windowTitle() == "CAN Toolbox"
    window.open_workspace(saved)
    _settled(window)
    assert window.windowTitle() == "CAN Toolbox | session"

    window.save_workspace(tmp_path / "drive.v2.cantoolbox.json")
    assert window.windowTitle() == "CAN Toolbox | drive.v2"


def test_a_workspace_without_its_logs_opens_with_everything_else(window, log_files, tmp_path):  # noqa: F811
    saved = _saved_workspace(window, log_files, tmp_path)
    stored = _sources(saved)
    expected_dbcs = list(window.dbc_assignments)
    log_files[0].unlink()  # the log is gone

    window.workspace_control.reset()
    window.open_workspace(saved)
    _settled(window)

    assert window.view is None and window.model.rowCount() == 0 and window.graph._plots == []
    assert window.dbc_assignments == expected_dbcs
    assert window.filters.search_input.text() == "engine"
    assert [entry.ref.signal for entry in window.signals.entries()] == ["Gear"]
    assert window.bitrates == {1: Bitrate(500_000)}
    assert [item.name for item in window.logs.missing] == [log_files[0].name]
    assert window.logs.missing[0].reason == "not_found" and not window.logs.entries
    assert window.workspace_control.path == saved and not window.is_dirty()
    assert "not found" in window.status_label.text()

    # Saving keeps the missing log exactly as it was stored.
    again = tmp_path / "again.cantoolbox.json"
    window.save_workspace(again)
    assert _sources(again) == stored


def test_a_present_log_opens_beside_a_missing_one(window, log_files, tmp_path):  # noqa: F811
    saved = _saved_workspace(window, log_files, tmp_path)
    document = json.loads(saved.read_text(encoding="utf-8"))
    ghost = dict(document["measurement"]["sources"][0], path=str(tmp_path / "ghost.blf"), enabled=False)
    document["measurement"]["sources"].append(ghost)
    saved.write_text(json.dumps(document), encoding="utf-8")

    window.workspace_control.reset()
    window.open_workspace(saved)
    wait_until(lambda: window.view is not None and not window.is_busy())
    _settled(window)

    assert [entry.name for entry in window.logs.entries] == [log_files[0].name]
    assert [item.name for item in window.logs.missing] == ["ghost.blf"]
    assert window.model.rowCount() > 0


def test_an_unreadable_log_is_a_missing_log_and_the_workspace_still_opens(window, log_files, tmp_path):  # noqa: F811
    saved = _saved_workspace(window, log_files, tmp_path)
    log_files[0].write_bytes(b"this is not a BLF file at all" * 50)

    window.workspace_control.reset()
    window.open_workspace(saved)
    wait_until(lambda: window.logs.missing and not window.is_busy())
    _settled(window)

    assert window.logs.missing[0].reason == "unreadable" and window.logs.missing[0].error
    assert window.filters.search_input.text() == "engine"
    assert [entry.ref.signal for entry in window.signals.entries()] == ["Gear"]
    assert window.workspace_control.path == saved and not window.is_dirty()


def test_closing_the_workspace_forgets_the_missing_logs(window, log_files, tmp_path):  # noqa: F811
    saved = _saved_workspace(window, log_files, tmp_path)
    shutil.move(log_files[0], tmp_path / "moved.blf")
    window.workspace_control.reset()
    window.open_workspace(saved)
    _settled(window)
    assert window.logs.missing
    window.workspace_control.reset()
    assert not window.logs.missing


# -- the Logs panel and Locate… ---------------------------------------------------------------------------------


def _open_with_log_gone(window, log_files, tmp_path):  # noqa: F811
    """A saved workspace whose log was moved to ``moved.blf``; the window has opened it with the log missing."""
    saved = _saved_workspace(window, log_files, tmp_path)
    document = json.loads(saved.read_text(encoding="utf-8"))
    source = document["measurement"]["sources"][0]
    source["offset_ns"] = 2_000_000
    saved.write_text(json.dumps(document), encoding="utf-8")
    moved = tmp_path / "moved.blf"
    shutil.move(log_files[0], moved)
    window.workspace_control.reset()
    window.open_workspace(saved)
    _settled(window)
    assert window.logs.missing
    return saved, moved


def test_the_logs_panel_lists_a_missing_log_that_cannot_be_ticked(window, log_files, tmp_path):  # noqa: F811
    from PySide6.QtCore import Qt

    from can_toolbox.ui.logview import logs_panel

    _open_with_log_gone(window, log_files, tmp_path)
    panel = window.logs_panel
    assert panel.table.rowCount() == 1
    assert panel.table.item(0, logs_panel.SOURCE_COLUMN).text() == log_files[0].name
    assert panel.table.item(0, 2).text() == "Not found"
    assert not panel.table.item(0, logs_panel.ACTIVE_COLUMN).flags() & Qt.ItemFlag.ItemIsUserCheckable
    panel.table.selectRow(0)
    assert [item.name for item in panel.selected_missing()] == [log_files[0].name] and not panel.selected_entries()


def test_locate_reads_the_file_with_what_the_workspace_stored(window, log_files, tmp_path):  # noqa: F811
    saved, moved = _open_with_log_gone(window, log_files, tmp_path)
    window.pins = []
    assert window.locate_source(window.logs.missing[0], str(moved)) is True
    wait_until(lambda: window.logs.entries and not window.is_busy())
    _settled(window)
    entry = window.logs.entries[0]
    assert entry.name == "moved.blf" and entry.offset_ns == 2_000_000 and entry.enabled
    assert not window.logs.missing and window.view is not None
    assert [series.ref.signal for series in window.graph.series] == ["Gear"]  # the stored signal list draws
    assert window.is_dirty()  # the workspace now names another file
    window.save_workspace(tmp_path / "relocated.cantoolbox.json")
    assert [Path(source["path"]).name for source in _sources(tmp_path / "relocated.cantoolbox.json")] == ["moved.blf"]


def test_pins_of_the_missing_log_follow_it(window, log_files, tmp_path):  # noqa: F811
    from can_toolbox.canlog.events import EventKey

    _load(window, log_files[0])
    window.pins = [EventKey(str(log_files[0]), 1, 0x100, 0)]
    window.reference = EventKey(str(log_files[0]), 1, 0x100, 0)
    saved = tmp_path / "pins.cantoolbox.json"
    window.save_workspace(saved)
    moved = tmp_path / "moved.blf"
    shutil.move(log_files[0], moved)
    window.workspace_control.reset()
    window.open_workspace(saved)
    _settled(window)
    assert [pin.source for pin in window.pins] == [str(log_files[0])]  # kept while the log is missing
    window.locate_source(window.logs.missing[0], str(moved))
    wait_until(lambda: window.logs.entries and not window.is_busy())
    _settled(window)
    assert [pin.source for pin in window.pins] == [str(moved)]
    assert window.reference.source == str(moved)


def test_locate_refuses_an_open_log_and_an_unsupported_file(window, log_files, tmp_path):  # noqa: F811
    saved, moved = _open_with_log_gone(window, log_files, tmp_path)
    missing = window.logs.missing[0]
    text = tmp_path / "notes.txt"
    text.write_text("x", encoding="utf-8")
    assert window.locate_source(missing, str(text)) is False
    assert window.locate_source(missing, str(tmp_path / "nothing.blf")) is False
    assert window.logs.missing == [missing] and not window.logs.entries
    # A log that is open already cannot be the target.
    _load(window, moved)
    assert window.locate_source(missing, str(moved)) is False
    assert "already open" in window.status_label.text()


def test_a_missing_log_that_was_off_is_located_switched_off(window, log_files, tmp_path):  # noqa: F811
    from can_toolbox.canlog.workspace import SourceEntry

    _load(window, log_files[0])
    other = tmp_path / "other.blf"
    shutil.copy(log_files[0], other)
    from can_toolbox.ui.logview.log_entries import MissingSource

    missing = MissingSource(SourceEntry(str(tmp_path / "gone.blf"), enabled=False, offset_ns=5))
    window.logs.add_missing(missing)
    assert window.locate_source(missing, str(other)) is True
    wait_until(lambda: window.logs.find(str(other)) is not None and not window.is_busy())
    _settled(window)
    located = window.logs.find(str(other))
    assert not located.enabled and located.offset_ns == 5
    assert window.logs.active is not None and window.logs.active.name == log_files[0].name  # still shown alone


def test_closing_a_missing_log_removes_it_from_the_saved_workspace(window, log_files, tmp_path):  # noqa: F811
    _open_with_log_gone(window, log_files, tmp_path)
    window.close_logs(list(window.logs.missing))
    assert not window.logs.missing
    out = tmp_path / "closed.cantoolbox.json"
    window.save_workspace(out)
    assert _sources(out) == []


def test_a_located_file_that_cannot_be_read_leaves_the_log_missing(window, log_files, tmp_path):  # noqa: F811
    saved, moved = _open_with_log_gone(window, log_files, tmp_path)
    broken = tmp_path / "broken.blf"
    broken.write_bytes(b"not a blf file" * 40)
    missing = window.logs.missing[0]
    assert window.locate_source(missing, str(broken)) is True
    wait_until(lambda: not window.is_busy() and window.logs.missing and window.logs.missing[0].error)
    _settled(window)
    item = window.logs.missing[0]
    assert item.source == missing.source and not window.logs.entries
    assert item.error.startswith("broken.blf: ")
    assert not window.source_control.reads.locating


def test_cancelling_a_workspace_load_drops_its_missing_logs(window, log_files, tmp_path):  # noqa: F811
    saved = _saved_workspace(window, log_files, tmp_path)
    document = json.loads(saved.read_text(encoding="utf-8"))
    document["measurement"]["sources"].append(
        dict(document["measurement"]["sources"][0], path=str(tmp_path / "ghost.blf")))
    saved.write_text(json.dumps(document), encoding="utf-8")
    window.workspace_control.reset()
    window.open_workspace(saved)
    assert window.logs.missing  # known at once, before the present log has been read
    window.source_control.cancel_load()
    _settled(window)
    assert not window.logs.missing and window.workspace_control.path is None


def test_sources_keep_their_order_around_a_missing_log(window, log_files, tmp_path):  # noqa: F811
    saved = _saved_workspace(window, log_files, tmp_path)
    copy_c = tmp_path / "c.blf"
    shutil.copy(log_files[0], copy_c)
    document = json.loads(saved.read_text(encoding="utf-8"))
    first = document["measurement"]["sources"][0]
    ghost = tmp_path / "b_ghost.blf"
    shutil.copy(log_files[0], ghost)  # exists for now: B is written, then moved away
    document["measurement"]["sources"] = [first, dict(first, path=str(ghost)), dict(first, path=str(copy_c))]
    saved.write_text(json.dumps(document), encoding="utf-8")
    moved = tmp_path / "b_moved.blf"
    shutil.move(ghost, moved)

    window.workspace_control.reset()
    window.open_workspace(saved)
    wait_until(lambda: len(window.logs.entries) == 2 and not window.is_busy())
    _settled(window)
    names = [source["path"] for source in _sources_of(window, tmp_path)]
    assert [Path(name).name for name in names] == [log_files[0].name, "b_ghost.blf", "c.blf"]

    window.locate_source(window.logs.missing[0], str(moved))
    wait_until(lambda: len(window.logs.entries) == 3 and not window.is_busy())
    _settled(window)
    assert [entry.name for entry in window.logs.entries] == [log_files[0].name, "b_moved.blf", "c.blf"]


def _sources_of(viewer, tmp_path):
    out = tmp_path / "order.cantoolbox.json"
    viewer.save_workspace(out)
    return _sources(out)


def test_a_missing_log_that_was_off_stays_off_when_nothing_is_on(window, log_files, tmp_path):  # noqa: F811
    from can_toolbox.canlog.workspace import SourceEntry
    from can_toolbox.ui.logview.log_entries import MissingSource

    missing = MissingSource(SourceEntry(str(tmp_path / "gone.blf"), enabled=False))
    window.logs.add_missing(missing)
    assert window.locate_source(missing, str(log_files[0])) is True
    wait_until(lambda: window.logs.entries and not window.is_busy())
    _settled(window)
    assert not window.logs.entries[0].enabled and window.view is None
