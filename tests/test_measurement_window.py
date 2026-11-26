"""Several enabled logs in one measurement, in the real window: merging, graph state, overlaps, workspaces."""

from __future__ import annotations

import json

import pytest

pytest.importorskip("PySide6.QtCore")
import can  # noqa: E402
from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from can_toolbox.ui.main_window import MainWindow  # noqa: E402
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

EPOCH = 1_700_000_000


def _settled(viewer):
    """Every worker is done and its result delivered (a finished thread may still have signals queued)."""
    for _ in range(3):
        QApplication.processEvents()
        wait_until(lambda: not viewer.is_busy() and not viewer.is_decoding())


def _write_blf(path, start: float, count: int = 10, channel: int = 0, arbitration_id: int = 0x200):
    with can.BLFWriter(path) as writer:
        for index in range(count):
            writer.on_message_received(can.Message(
                timestamp=start + index * 0.01, arbitration_id=arbitration_id, is_extended_id=False,
                data=bytes([index]), channel=channel,
            ))
    return path


def _two_logs(window, log_files, tmp_path, *, start=EPOCH + 5, channel=1):  # noqa: F811
    """drive.blf shown, ``other.blf`` added beside it and merged (so two sources are enabled)."""
    other = _write_blf(tmp_path / "other.blf", start, channel=channel)
    _load(window, log_files[0])
    window.add_logs([str(other)])
    _settled(window)
    return window.logs.entries[0], window.logs.entries[1]


def _close(a, b, places=6):
    return a == pytest.approx(b, abs=10 ** -places)


def test_adding_a_log_merges_it_with_the_enabled_ones(window, log_files, tmp_path):  # noqa: F811
    first, second = _two_logs(window, log_files, tmp_path)
    assert first.enabled and second.enabled and window.logs.merging and window.logs.active is None
    assert window.logs.current is window.logs.merged
    assert len(window.view.frames) == len(first.log.frames) + len(second.log.frames)
    # drive.blf has three (channel, id) rows; other.blf adds one on CAN 2.
    assert window.model.rowCount() == 4
    assert window.file_label.text().startswith("2 logs merged") or "2" in window.file_label.text()

    window.set_source_enabled(second, False)
    _settled(window)
    assert window.logs.active is first and window.model.rowCount() == 3 and window.view is first.view
    window.set_source_enabled(second, True)
    _settled(window)
    assert window.logs.current is window.logs.merged and window.model.rowCount() == 4


def test_ticking_keeps_the_zoom_and_cursors_while_enable_only_this_restores_each_logs_own(window, log_files, tmp_path):  # noqa: F811
    other = _write_blf(tmp_path / "other.blf", EPOCH + 5, channel=1)
    _load(window, log_files[0])
    window.graph.set_x_range(0.1, 0.5)
    window.graph.set_cursor(0.3)
    window.add_logs([str(other)])
    _settled(window)
    first, second = window.logs.entries

    low, high = window.graph.x_range()
    assert _close(low, 0.1) and _close(high, 0.5) and _close(window.graph.cursor_time[0], 0.3)

    window.graph.set_x_range(0.2, 0.9)  # the merged view is zoomed on its own now
    window.enable_only(first)  # a switch, not a setting: the log comes back as it was left
    _settled(window)
    assert window.logs.active is first
    assert _close(window.graph.x_range()[0], 0.1) and _close(window.graph.x_range()[1], 0.5)
    window.enable_all()
    _settled(window)
    assert window.logs.current is window.logs.merged
    assert _close(window.graph.x_range()[0], 0.1)  # the enabled logs were merged again from where it looked
    window.graph.set_x_range(0.2, 0.9)
    window.set_source_enabled(second, False)
    _settled(window)
    assert _close(window.graph.x_range()[0], 0.2) and _close(window.graph.x_range()[1], 0.9)
    window.set_source_enabled(second, True)
    _settled(window)
    assert _close(window.graph.x_range()[0], 0.2)

    window.set_source_offset(second, 1_000_000_000)
    _settled(window)
    assert second.offset_ns == 1_000_000_000 and _close(window.graph.x_range()[0], 0.2)
    window.set_merge_mode("timestamp_only")
    _settled(window)
    assert window.logs.merge_mode == "timestamp_only" and _close(window.graph.x_range()[0], 0.2)


def test_an_overlap_on_the_same_channel_is_reported_in_the_status_the_panel_and_its_tooltip(window, log_files, tmp_path):  # noqa: F811
    first, second = _two_logs(window, log_files, tmp_path, start=EPOCH + 0.1, channel=0)  # CAN 1 in both
    notes = window.merge_notes()
    assert [kind for kind, _text in notes] == ["overlap"] and "CAN 1" in notes[0][1]
    assert not window.merge_label.isHidden() and "CAN 1" in window.merge_label.text()
    assert window.merge_label.objectName() == "warningLabel"
    panel = window.logs_panel
    assert "Overlaps other.blf" in panel.table.item(0, 1).toolTip()
    assert "Overlaps drive.blf" in panel.table.item(1, 1).toolTip()

    window.set_source_offset(second, 5_000_000_000)  # moved clear of the other log
    _settled(window)
    assert window.merge_notes() == [] and window.merge_label.isHidden()
    assert "Overlaps" not in panel.table.item(1, 1).toolTip()


def test_a_log_without_a_start_time_is_marked_and_left_out_of_a_date_time_merge(window, log_files, tmp_path):  # noqa: F811
    first, second = _two_logs(window, log_files, tmp_path, channel=3)
    object.__setattr__(second.log.frames, "start_time", 0.0)  # as if the file carried no date
    window.set_merge_mode("timestamp_only")
    _settled(window)
    assert window.merge_notes() == []
    window.set_merge_mode("date_time")
    _settled(window)
    assert [kind for kind, _text in window.merge_notes()] == ["no_start_time"]
    assert len(window.view.frames) == len(first.log.frames)  # the undated log is not in the merge
    assert "timestamp" in window.logs_panel.table.item(1, 1).toolTip().lower().replace(" ", "")


def test_offsets_are_typed_in_seconds_and_refused_when_they_are_not_numbers(window, log_files, tmp_path):  # noqa: F811
    first, second = _two_logs(window, log_files, tmp_path)
    window.set_source_offset_text(second, "1,5")
    _settled(window)
    assert second.offset_ns == 1_500_000_000
    assert window.logs_panel.table.item(1, 4).text() == "1.5"
    window.set_source_offset_text(second, "soon")
    _settled(window)
    assert second.offset_ns == 1_500_000_000 and "soon" in window.status_label.text()
    window.set_source_offset_text(second, "1e30")  # beyond what the time axis can hold
    _settled(window)
    assert second.offset_ns == 1_500_000_000


def test_the_signal_list_survives_a_rebuild_of_the_merged_view(window, log_files, tmp_path):  # noqa: F811
    from can_toolbox.canlog.refs import SignalRef

    first, second = _two_logs(window, log_files, tmp_path)
    window.plot_signal(SignalRef(1, 0x100, "Engine", "Rpm"))
    _settled(window)
    assert len(window.signals.entries()) == 1
    window.set_source_offset(second, 2_000_000_000)
    _settled(window)
    assert [entry.ref.signal for entry in window.signals.entries()] == ["Rpm"]
    assert len(window.series_for(SignalRef(1, 0x100, "Engine", "Rpm")).time) == 40


def test_a_stale_build_is_dropped_when_the_settings_change_again(window, log_files, tmp_path):  # noqa: F811
    first, second = _two_logs(window, log_files, tmp_path)
    window.logs.merge_mode = "timestamp_only"
    window._request_build()
    window.logs.merge_mode = "date_time"
    window._request_build()  # the second request supersedes the first, whichever one the worker started
    _settled(window)
    assert not window._build_pending
    assert window.logs.merged.view.log.frames.start_time == pytest.approx(first.log.frames.start_time)


def test_the_workspace_keeps_enabled_logs_offsets_and_merge_mode(window, log_files, tmp_path, legacy):  # noqa: F811
    first, second = _two_logs(window, log_files, tmp_path)
    window.set_source_offset(second, 250_000_000)
    _settled(window)
    window.set_merge_mode("timestamp_only")
    _settled(window)
    window.save_workspace(tmp_path / "pair.json")
    saved = tmp_path / "pair.cantoolbox.json"
    data = json.loads(saved.read_text(encoding="utf-8"))["measurement"]
    assert data["merge_mode"] == "timestamp_only" and [s["enabled"] for s in data["sources"]] == [True, True]
    assert [s["offset_ns"] for s in data["sources"]] == [0, 250_000_000]

    other = MainWindow(QSettings(str(tmp_path / "other.ini"), QSettings.Format.IniFormat), legacy=legacy)
    try:
        other.open_workspace(saved)
        wait_until(lambda: len(other.logs) == 2)
        _settled(other)
        assert other.logs.merging and other.logs.merge_mode == "timestamp_only"
        assert [entry.offset_ns for entry in other.logs] == [0, 250_000_000]
        assert other.logs.current is other.logs.merged and len(other.view.frames) == len(window.view.frames)
        assert other.merge_timestamp_action.isChecked() and not other.merge_date_time_action.isChecked()
    finally:
        other.wait_for_workers()
        other._mark_clean()
        other.close()
        other.deleteLater()
