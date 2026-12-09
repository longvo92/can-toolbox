# ruff: noqa: F811  (fixtures imported from test_logview_window)
"""The Channels tab of Statistics: counts, rates and the estimated bus load per channel."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt  # noqa: E402

from can_toolbox.canlog.bitrate import Bitrate  # noqa: E402
from can_toolbox.canlog.busstats import channel_statistics  # noqa: E402
from tests.test_logview_window import (  # noqa: E402, F401  (fixtures)
    _load,
    app,
    legacy,
    log_files,
    settings,
    wait_until,
    window,
)

pytestmark = pytest.mark.gui

COLUMNS = ("Chn", "Frames", "Frames/s avg", "Frames/s max (1 s)", "Errors", "Remote", "CAN FD", "BRS", "First (s)",
           "Last (s)", "Bitrate", "Bus load avg %", "Bus load max % (1 s)")


def _show_channels(window) -> None:
    window.show()  # a docked panel is visible only with its window
    window.open_panel(window.statistics_dock)
    window.statistics_tabs.setCurrentWidget(window.channel_panel)
    wait_until(lambda: window.channel_statistics.rowCount() > 0 and window.channel_worker is not None
               and not window.channel_worker.isRunning())


def _cell(window, row: int, column: str):
    item = window.channel_statistics.item(row, COLUMNS.index(column))
    return item.data(Qt.ItemDataRole.DisplayRole) if item.data(Qt.ItemDataRole.DisplayRole) is not None else ""


def _rows(window) -> list[tuple]:
    table = window.channel_statistics
    return [tuple(table.item(row, column).text() for column in range(table.columnCount()))
            for row in range(table.rowCount())]


def test_the_tab_shows_what_the_engine_counts(window, log_files):
    _load(window, log_files[0])
    window.set_bitrates({1: Bitrate(500_000), 2: Bitrate(250_000)})
    _show_channels(window)
    expected = channel_statistics(window.view, window.effective_bitrates())
    table = window.channel_statistics
    assert table.rowCount() == len(expected) >= 2
    for row, stats in enumerate(expected):
        assert _cell(window, row, "Chn") == stats.channel
        assert _cell(window, row, "Frames") == stats.frames
        assert _cell(window, row, "Errors") == stats.error_frames
        assert _cell(window, row, "Frames/s max (1 s)") == stats.rate_max
        assert _cell(window, row, "Bus load avg %") == pytest.approx(stats.load_avg, abs=1e-3)
        assert _cell(window, row, "Bus load max % (1 s)") == pytest.approx(stats.load_max, abs=1e-3)
    assert _cell(window, 0, "Bitrate") == "500 kbit/s"
    assert window.statistics_tabs.tabText(0) == "Messages" and window.statistics_tabs.tabText(1) == "Channels"


def test_a_channel_without_a_bitrate_has_an_empty_load_and_a_tooltip(window, log_files):
    _load(window, log_files[0])
    _show_channels(window)
    table = window.channel_statistics
    for row in range(table.rowCount()):
        for column in ("Bus load avg %", "Bus load max % (1 s)"):
            item = table.item(row, COLUMNS.index(column))
            assert item.text() == "" and item.toolTip() == "no bitrate"
    header = table.horizontalHeaderItem(COLUMNS.index("Bus load avg %"))
    assert header.toolTip().startswith("Estimated:")


def test_typing_a_bitrate_updates_the_load(window, log_files):
    _load(window, log_files[0])
    _show_channels(window)
    assert _rows(window)[0][COLUMNS.index("Bus load avg %")] == ""
    window.set_bitrates({1: Bitrate(500_000)})
    wait_until(lambda: window.channel_worker is not None and not window.channel_worker.isRunning()
               and _rows(window)[0][COLUMNS.index("Bus load avg %")] != "")
    assert float(_rows(window)[0][COLUMNS.index("Bus load avg %")]) > 0


def test_the_trace_filter_does_not_change_the_channels_tab(window, log_files):
    _load(window, log_files[0])
    window.set_bitrates({1: Bitrate(500_000)})
    _show_channels(window)
    before = _rows(window)
    window.filters.search_input.setText("100")
    window.filters.search_input.returnPressed.emit()
    wait_until(lambda: not window.is_busy())
    assert window.model.rowCount() != 0 and not window._channels_dirty
    assert _rows(window) == before


def test_the_tab_is_not_computed_while_it_is_hidden(window, log_files):
    _load(window, log_files[0])
    window.show()
    window.open_panel(window.statistics_dock)
    window.statistics_tabs.setCurrentWidget(window.statistics)
    window.set_bitrates({1: Bitrate(500_000)})
    assert window.channel_statistics.rowCount() == 0 and window._channels_dirty
    window.statistics_tabs.setCurrentWidget(window.channel_panel)
    wait_until(lambda: window.channel_statistics.rowCount() > 0)


def test_the_bitrates_button_opens_the_dialog(window, log_files, monkeypatch):
    _load(window, log_files[0])
    opened = []
    monkeypatch.setattr(type(window), "edit_bitrates", lambda self: opened.append(True))
    window.channel_panel.bitrates_button.click()
    assert opened == [True]


def test_both_themes_render_the_tab(app, window, log_files, tmp_path):
    from can_toolbox.ui import theme as app_theme

    _load(window, log_files[0])
    window.set_bitrates({1: Bitrate(500_000, 2_000_000), 2: Bitrate(250_000)})
    _show_channels(window)
    window.resize(1300, 700)
    for mode in ("light", "dark"):
        app_theme.manager.apply(app, mode)
        for _ in range(20):
            app.processEvents()
        image = window.statistics_dock.grab()
        assert not image.isNull()
        image.save(str(tmp_path / f"channels_{mode}.png"))
    app_theme.manager.apply(app, "light")


def test_the_dbc_bitrate_feeds_the_load(app, settings, legacy, tmp_path, log_files):
    from tests.test_bitrate_window import _close, _window

    viewer = _window(app, settings, legacy, tmp_path, log_files)
    try:
        _show_channels(viewer)
        assert _rows(viewer)[0][COLUMNS.index("Bitrate")] == "500 / 2000 kbit/s"
        assert _cell(viewer, 0, "Bus load avg %") != ""
    finally:
        _close(app, viewer)


def _drawn(window):
    return [series.ref for _entry, series in window.graph.plotted]


def test_plot_bus_load_adds_a_percent_lane_and_follows_the_bitrate(window, log_files):
    from can_toolbox.canlog.refs import bus_load_ref

    _load(window, log_files[0])
    window.set_bitrates({1: Bitrate(500_000)})
    ref = bus_load_ref(1)
    assert any(entry.key == ref.key for entry in window.source.catalog())  # the Signal Browser offers it
    window.plot_signal(ref)
    wait_until(lambda: ref in _drawn(window))
    series = window.series_for(ref)
    assert series.unit == "%" and float(series.values.max()) > 0
    before = float(series.values.max())

    window.set_bitrates({1: Bitrate(250_000)})  # half the speed: twice the load
    wait_until(lambda: ref in _drawn(window) and float(window.series_for(ref).values.max()) != before)
    assert float(window.series_for(ref).values.max()) == pytest.approx(before * 2, rel=1e-6)

    window.set_bitrates({})  # no bitrate: the lane goes, the entry stays in the list
    wait_until(lambda: ref not in _drawn(window) and not window.is_decoding())
    assert window.signals.entry_for(ref) is not None
    assert "No bitrate for CAN 1" in window.status_label.text()
    assert not any(entry.key == ref.key for entry in window.source.catalog())

    window.set_bitrates({1: Bitrate(500_000)})  # back: the lane is drawn again
    wait_until(lambda: ref in _drawn(window))


def test_decoded_dbc_signals_survive_a_bitrate_change(window, log_files):
    from can_toolbox.canlog.refs import SignalRef

    _load(window, log_files[0])
    rpm = SignalRef(1, 0x100, "Engine", "Rpm")
    window.plot_signal(rpm)
    wait_until(lambda: window.series_for(rpm) is not None)
    series = window.series_for(rpm)
    window.set_bitrates({1: Bitrate(500_000)})
    assert window.series_for(rpm) is series


def test_the_channels_tab_menu_plots_the_bus_load(window, log_files):
    from can_toolbox.canlog.refs import bus_load_ref

    _load(window, log_files[0])
    window.set_bitrates({1: Bitrate(500_000)})
    _show_channels(window)
    seen = []

    def run(menu, _point):
        action = menu.actions()[0]
        seen.append((action.text(), action.isEnabled()))
        action.trigger()

    window._exec_lane_menu = run
    table = window.channel_statistics
    window._show_channel_menu(table.visualItemRect(table.item(0, 0)).center())
    assert seen == [("Plot Bus Load", True)]
    wait_until(lambda: bus_load_ref(1) in _drawn(window))
    # A channel without a bitrate offers it greyed out.
    seen.clear()
    window._show_channel_menu(table.visualItemRect(table.item(1, 0)).center())
    assert seen == [("Plot Bus Load", False)]


def test_a_bus_load_lane_is_saved_in_the_workspace(app, window, legacy, log_files, tmp_path):
    from PySide6.QtCore import QSettings

    from can_toolbox.canlog.refs import bus_load_ref
    from can_toolbox.canlog.workspace import load_workspace
    from tests.test_logview_window import MainWindow

    _load(window, log_files[0])
    window.set_bitrates({1: Bitrate(500_000)})
    ref = bus_load_ref(1)
    window.plot_signal(ref)
    wait_until(lambda: ref in _drawn(window))
    path = tmp_path / "bus.cantoolbox.json"
    window.save_workspace(path)
    assert [signal.ref for signal in load_workspace(path).graphics[0].signals] == [ref]

    other = MainWindow(QSettings(str(tmp_path / "other.ini"), QSettings.Format.IniFormat), legacy=legacy)
    try:
        other.open_workspace(path)
        wait_until(lambda: other.view is not None and not other.is_busy() and not other.is_decoding()
                   and ref in _drawn(other))
        assert other.bitrates == {1: Bitrate(500_000)}
    finally:
        other.wait_for_workers()
        other.close()
        other.deleteLater()
        app.processEvents()


def test_a_failed_count_clears_the_tab_and_says_why(window, log_files, monkeypatch):
    from can_toolbox.canlog import busstats

    _load(window, log_files[0])
    _show_channels(window)
    assert window.channel_statistics.rowCount() > 0

    def broken(view, bitrates):
        raise MemoryError("no room")

    monkeypatch.setattr(busstats, "channel_statistics", broken)
    window.set_bitrates({1: Bitrate(500_000)})
    wait_until(lambda: window.channel_statistics.rowCount() == 0 and "no room" in window.status_label.text())


def test_closing_the_last_log_empties_the_channels_tab(window, log_files):
    _load(window, log_files[0])
    _show_channels(window)
    window.close_logs(list(window.logs))
    wait_until(lambda: window.view is None and not window.is_busy())
    assert window.channel_statistics.rowCount() == 0


def test_closing_the_last_log_empties_both_tables_even_when_a_count_is_still_running(window, log_files, monkeypatch):
    import threading

    from PySide6.QtWidgets import QApplication

    from can_toolbox.canlog import busstats
    from can_toolbox.canlog.view import LogView

    gate = threading.Event()
    real_channels, real_messages = busstats.channel_statistics, LogView.statistics

    def channels(*args, **kwargs):
        gate.wait(30)
        return real_channels(*args, **kwargs)

    def messages(self):
        gate.wait(30)
        return real_messages(self)

    monkeypatch.setattr(busstats, "channel_statistics", channels)
    monkeypatch.setattr(LogView, "statistics", messages)
    window.show()
    window.open_panel(window.statistics_dock)
    window.statistics_tabs.setCurrentWidget(window.channel_panel)
    _load(window, log_files[0])
    window._refresh_statistics()
    wait_until(lambda: window.channel_worker is not None and window.stats_worker is not None)
    workers = (window.channel_worker, window.stats_worker)

    window.close_logs(list(window.logs))  # both counts are still waiting for the gate
    assert window.channel_worker is None and window.stats_worker is None
    gate.set()
    for worker in workers:
        worker.wait(10000)
    for _ in range(3):
        QApplication.processEvents()
    assert window.statistics.rowCount() == 0 and window.channel_statistics.rowCount() == 0
