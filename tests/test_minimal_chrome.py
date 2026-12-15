"""The quiet chrome: Start/Stop at the end of the toolbar, one row height, numbers to the right."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtCore import QSettings, Qt  # noqa: E402
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtWidgets import QApplication, QRadioButton, QSizePolicy, QSpinBox, QTableWidget  # noqa: E402

from can_toolbox.canlog.busstats import ChannelStats  # noqa: E402
from can_toolbox.ui import theme as app_theme  # noqa: E402
from can_toolbox.ui.logview import panels  # noqa: E402
from can_toolbox.ui.main_window import MainWindow  # noqa: E402

pytestmark = pytest.mark.gui


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, tmp_path):
    app_theme.configure_appearance(app, "light")
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    legacy = QSettings(str(tmp_path / "legacy.ini"), QSettings.Format.IniFormat)
    main = MainWindow(settings, legacy=legacy)
    main.resize(1400, 800)
    main.show()
    app.processEvents()
    yield main
    main.close()
    main.deleteLater()
    app.processEvents()


def test_start_is_the_last_toolbar_item_at_the_right_end(app, window):
    bar, button = window.main_toolbar, window.measure_button
    assert button.objectName() == "measureButton"
    widgets = [bar.widgetForAction(action) for action in bar.actions()]
    assert widgets[-1] is button
    assert widgets[-2].sizePolicy().horizontalPolicy() == QSizePolicy.Policy.Expanding
    assert button.geometry().right() >= bar.width() - 24


def test_start_keeps_its_text_when_the_toolbar_shows_icons_only(app, window):
    window.resize(900, 700)
    app.processEvents()
    assert window.main_toolbar.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonIconOnly
    assert window.measure_button.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonTextBesideIcon
    assert not window.measure_button.icon().isNull()


def test_the_button_says_it_is_measuring_while_stop_is_its_action(app, window):
    button = window.measure_button
    assert button.property("measuring") is False
    button.removeAction(button.defaultAction())
    button.setDefaultAction(window.stop_action)
    assert button.property("measuring") is True
    button.removeAction(window.stop_action)
    button.setDefaultAction(window.start_action)
    assert button.property("measuring") is False


def test_every_table_has_the_trace_row_height(app, window):
    height = app_theme.row_height()
    assert window.trace.verticalHeader().defaultSectionSize() == height
    for table in (window.statistics, window.channel_statistics, window.detail_panel.signals,
                  window.logs_panel.table, window.markers_panel.table):
        assert table.verticalHeader().defaultSectionSize() == height, table


def test_statistics_numbers_are_right_aligned_in_the_mono_font_and_text_is_not(app):
    panel = panels.ChannelStatisticsPanel()
    table = panel.table
    row = ChannelStats(channel=1, frames=1200, rate_avg=10.5, rate_max=12, error_frames=0, remote_frames=0,
                       fd_frames=0, brs_frames=0, first_s=0.0, last_s=1.5, bitrate=None, load_avg=None,
                       load_max=None, note="no bitrate")
    panels.fill_channel_statistics(table, [row], str)
    right = Qt.AlignmentFlag.AlignRight
    mono = app_theme.mono_font().family()
    for column in range(table.columnCount()):  # every channel figure is a number
        item = table.item(0, column)
        assert Qt.AlignmentFlag(item.textAlignment()) & right, column
        assert item.font().family() == mono, column
    assert isinstance(table, QTableWidget)
    messages = panels.build_statistics_table()
    values = [panels._shown(value) for value in (1, "0x100", "Engine", 12, 0.0, 9.5, 10.0, 10.5)]
    panels._fill_table(messages, [(1, 256)], [values])
    for column in (0, 3, 4, 5, 6, 7):
        assert Qt.AlignmentFlag(messages.item(0, column).textAlignment()) & right, column
    assert messages.item(0, 1).font().family() == mono  # the ID is hex text: mono, at the left
    for column in (1, 2):
        assert not Qt.AlignmentFlag(messages.item(0, column).textAlignment()) & right, column


def test_an_unchecked_radio_button_and_a_spin_box_have_a_visible_outline_in_dark(app):
    app_theme.configure_appearance(app, "dark")
    edge = QColor(app_theme.current_theme().control_border).rgb()
    ring = QColor(app_theme.current_theme().disabled_soft).rgb()
    try:
        for widget, colour in ((QRadioButton(), ring), (QSpinBox(), edge)):
            widget.resize(80, 26)
            image = widget.grab().toImage()
            pixels = {image.pixel(x, y) for x in range(image.width()) for y in range(image.height())}
            assert colour in pixels, type(widget).__name__
    finally:
        app_theme.configure_appearance(app, "light")


def test_the_view_menu_brings_back_a_hidden_main_toolbar(app, window):
    toggle = window.main_toolbar.toggleViewAction()
    assert toggle in window.view_menu.actions()
    toggle.trigger()
    app.processEvents()
    assert not window.main_toolbar.isVisible()
    assert not toggle.isChecked()
    toggle.trigger()
    app.processEvents()
    assert window.main_toolbar.isVisible()
    assert toggle.isChecked()
