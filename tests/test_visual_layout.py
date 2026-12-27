"""Window layout details: column defaults, row heights, bar heights and dock titles."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
from PySide6.QtCore import QSettings, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from can_toolbox.ui.logview.signal_panel import HEADER_KEY  # noqa: E402
from can_toolbox.ui.logview.window import LogViewerWindow  # noqa: E402

pytestmark = pytest.mark.gui


@pytest.fixture()
def window(tmp_path):
    QApplication.instance() or QApplication([])
    settings = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    settings.setValue("graph/signal_header_v3", b"old")
    window = LogViewerWindow(settings)
    window.resize(1600, 900)
    window.show()
    QApplication.processEvents()
    yield window
    window.close()


def test_signal_list_takes_a_share_of_the_graphics_tab_not_most_of_it(window):
    # The Trace is docked beside Graphics, so the tab is narrower than the window: the list keeps its own width.
    window.signals.new_group("Speed")  # an empty list takes no width at all
    QApplication.processEvents()
    sizes = window.pages.current.splitter.sizes()
    assert 0.15 <= sizes[0] / sum(sizes) <= 0.32


def test_y_column_is_hidden_and_the_old_header_state_dropped(window):
    view = window.pages.current.panel.view
    assert view.isColumnHidden(2) and not view.isColumnHidden(1)
    assert window._settings.value("graph/signal_header_v3") is None
    view.setColumnHidden(2, False)
    window.pages.current.panel._save_header()
    assert window._settings.value(HEADER_KEY) is not None


def test_trace_headers_follow_their_cells(window):
    model = window.trace.model()
    for column in range(model.columnCount()):
        align = model.headerData(column, Qt.Orientation.Horizontal, Qt.ItemDataRole.TextAlignmentRole)
        assert align & int(Qt.AlignmentFlag.AlignVCenter)


def test_search_bar_widgets_share_one_height(window):
    bar = window.filters
    height = bar.search_input.sizeHint().height()
    for widget in (bar.filter_button, bar.find_next_button, bar.filters_button, bar.mode_input):
        assert widget.maximumHeight() == height
    assert bar.search_input.maximumWidth() == 420


def test_a_tabbed_dock_shows_its_name_once(window):
    def pump():
        for _ in range(3):  # the title bars follow on a later pass of the event loop
            QApplication.processEvents()

    def named(dock):
        title = dock.titleBarWidget().findChild(QLabel, "dockTitle")
        return title.isVisibleTo(dock)

    assert window.logs_dock.titleBarWidget() is None  # floating: the system title
    for dock in (window.statistics_dock, window.info_dock):
        window.open_panel(dock)
        dock.setFloating(False)
    pump()
    assert named(window.statistics_dock)  # alone: its own title
    window.tabifyDockWidget(window.statistics_dock, window.info_dock)
    pump()
    assert not named(window.statistics_dock)
    window.info_dock.setFloating(True)
    pump()
    assert window.info_dock.titleBarWidget() is None
    assert named(window.statistics_dock)  # alone now
    window.info_dock.setFloating(False)
    window.tabifyDockWidget(window.statistics_dock, window.info_dock)
    pump()
    assert not named(window.info_dock)
