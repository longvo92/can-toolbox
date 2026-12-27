"""Ctrl+K: the window's own commands, recent logs and DBC signals, filtered by a few words."""

from __future__ import annotations

import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets")
import shiboken6  # noqa: E402 - comes with PySide6, so only after the skip
from PySide6.QtCore import QSettings, Qt  # noqa: E402
from PySide6.QtGui import QAction, QKeySequence  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLineEdit  # noqa: E402

from can_toolbox.canlog.signals import CatalogEntry  # noqa: E402
from can_toolbox.ui.logview.command_palette import CommandPalette, PaletteItem, match, signal_items  # noqa: E402
from can_toolbox.ui.main_window import MainWindow  # noqa: E402

pytestmark = pytest.mark.gui


def closed(widget) -> bool:
    """The popup deletes itself when it closes."""
    return not shiboken6.isValid(widget) or not widget.isVisible()


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, tmp_path):
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    legacy = QSettings(str(tmp_path / "legacy.ini"), QSettings.Format.IniFormat)
    main = MainWindow(settings, legacy=legacy)
    main.resize(1200, 800)
    main.show()
    app.processEvents()
    yield main
    main.close()
    main.deleteLater()
    app.processEvents()


def by_label(items, label: str) -> PaletteItem:
    return next(item for item in items if item.label == label)


def test_ctrl_k_is_taken_by_the_palette_only(window):
    owners = [action for action in window.findChildren(QAction)
              if QKeySequence("Ctrl+K") in action.shortcuts()]
    assert owners == [window.palette_action]


def test_it_lists_the_menus_with_their_path_and_shortcut_and_the_graph_actions(window):
    items = window.command_items()
    open_log = by_label(items, "Open Log…")
    assert "File" in open_log.hint and "Ctrl+O" in open_log.hint
    assert not by_label(items, "Export…").enabled  # nothing is open: greyed, it does not run
    assert "Graphics" in by_label(items, "Fit").hint
    hex_id = [item for item in items if item.label == "Hex"]
    assert [item.hint for item in hex_id] == ["Trace ▸ Display ▸ ID", "Trace ▸ Display ▸ Data"]
    labels = [item.label for item in items]
    assert "ID" not in labels and "Command Palette…" not in labels  # headings and itself are not commands


def test_a_new_menu_action_and_a_recent_log_appear_by_themselves(window, tmp_path):
    window.file_menu.addAction("Make Coffee")
    log = tmp_path / "drive.blf"
    log.write_bytes(b"")
    window._remember_log(str(log))
    items = window.command_items()
    assert "File" in by_label(items, "Make Coffee").hint
    assert "Recent Logs" in by_label(items, "drive.blf").hint


def item(label: str, hint: str = "") -> PaletteItem:
    return PaletteItem(label, hint, lambda: None)


def test_matching_ignores_case_and_accents_and_takes_words_in_any_order():
    items = [item("Mở log", "Tệp"), item("Export", "File"), item("Đồ thị", "Xem")]
    assert [found.label for found in match(items, "log MO")] == ["Mở log"]
    assert [found.label for found in match(items, "do THI")] == ["Đồ thị"]
    assert [found.label for found in match(items, "file exp")] == ["Export"]
    assert match(items, "nothing") == []


def test_a_name_that_starts_with_the_query_comes_first_and_at_most_fifty_show():
    items = [item("Add Marker"), item("Marker List"), *[item(f"Signal {number}") for number in range(80)]]
    assert [found.label for found in match(items, "mark")] == ["Marker List", "Add Marker"]
    assert len(match(items, "signal")) == 50 and len(match(items, "")) == 50


def test_typing_stays_quick_with_twenty_thousand_signals(app, window):
    catalog = [CatalogEntry(1, 0x100 + number, f"Msg{number}", 1,
                            tuple(f"Signal_{number}_{index}" for index in range(20))) for number in range(1000)]
    items = signal_items(catalog, lambda ref: None)
    assert len(items) == 20_000
    palette = CommandPalette(window, items, str)
    taken = []
    for query in ("s", "si", "signal_99", "msg7 _3", "zzz"):
        start = time.perf_counter()
        palette.refresh(query)
        taken.append(time.perf_counter() - start)
    assert max(taken) < 0.05, taken
    palette.close()


def open_palette(app, window) -> CommandPalette:
    QTest.keyClick(window, Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier)
    app.processEvents()
    palettes = window.findChildren(CommandPalette)
    return next(palette for palette in palettes if not closed(palette))


def test_keyboard_opens_filters_runs_and_closes(app, window):
    window.activateWindow()
    app.processEvents()
    field = QLineEdit(window)
    field.show()
    field.setFocus()
    app.processEvents()
    palette = open_palette(app, window)
    assert palette.field.hasFocus()
    ran = []
    palette.items = [PaletteItem("Alpha", "", lambda: ran.append("a")), PaletteItem("Alpine", "", lambda: ran.append("b")),
                     PaletteItem("Beta", "", lambda: ran.append("c"), enabled=False)]
    QTest.keyClicks(palette.field, "alp")
    assert palette.results.count() == 2
    QTest.keyClick(palette.field, Qt.Key.Key_Down)
    QTest.keyClick(palette.field, Qt.Key.Key_Return)
    app.processEvents()
    assert ran == ["b"] and closed(palette)

    palette = open_palette(app, window)
    palette.items = [PaletteItem("Beta", "", lambda: ran.append("c"), enabled=False)]
    palette.refresh("")
    QTest.keyClick(palette.field, Qt.Key.Key_Return)
    app.processEvents()
    assert ran == ["b"] and not closed(palette)  # a greyed command does not run
    QTest.keyClick(palette.field, Qt.Key.Key_Escape)
    app.processEvents()
    assert closed(palette) and field.hasFocus()


def test_a_signal_is_plotted_on_the_page_on_screen(window):
    plotted = []
    window.plot_signal = lambda ref, quiet=False: plotted.append(ref)
    catalog = [CatalogEntry(1, 0x100, "Engine", 1, ("Rpm",))]
    items = signal_items(catalog, window.plot_signal)
    assert items[0].label == "Rpm" and "Engine" in items[0].hint
    items[0].run()
    assert plotted[0].signal == "Rpm" and plotted[0].follows


def _search_field(window):
    return window.command_search.field


def test_the_search_field_sits_in_the_middle_of_the_menu_row(app, window):
    window.resize(2000, 800)
    app.processEvents()
    app.processEvents()
    bar, field = window.menuBar(), _search_field(window)
    assert field.parent() is bar and field.isVisible() and field.isReadOnly()
    assert bar.rect().contains(field.geometry())
    last_menu = max(bar.actionGeometry(action).right() for action in bar.actions())
    assert field.x() > last_menu  # right of the last menu
    assert abs(field.geometry().center().x() - bar.width() // 2) <= 2  # and centred when the menus leave room
    assert field.placeholderText() == "Search commands (Ctrl+K)"
    assert field.toolTip() == "Command Palette… (Ctrl+K)"


def test_a_narrow_window_hides_the_field_and_ctrl_k_still_opens_under_the_menu_bar(app, window):
    window.setMinimumWidth(0)
    window.resize(300, 800)
    app.processEvents()
    app.processEvents()
    assert not _search_field(window).isVisible()
    palette = window.open_command_palette()
    app.processEvents()
    assert palette.isVisible() and palette.field.hasFocus()
    top = window.mapToGlobal(window.menuBar().rect().bottomLeft()).y()
    assert palette.y() >= top - 1
    palette.close()


def test_the_palette_lays_its_field_over_the_search_field_with_the_list_below(app, window):
    window.move(100, 100)  # a popup never opens above the top of the screen
    window.resize(1400, 800)
    app.processEvents()
    app.processEvents()
    anchor = _search_field(window)
    palette = window.open_command_palette()
    app.processEvents()
    assert palette.field.mapToGlobal(palette.field.rect().topLeft()) == anchor.mapToGlobal(anchor.rect().topLeft())
    assert palette.field.size() == anchor.size()
    assert palette.results.mapToGlobal(palette.results.rect().topLeft()).y() >= \
        anchor.mapToGlobal(anchor.rect().bottomLeft()).y()
    assert palette.field.hasFocus()
    palette.close()


def test_a_click_on_the_search_field_opens_the_palette(app, window):
    window.resize(1400, 800)
    app.processEvents()
    app.processEvents()
    QTest.mouseClick(_search_field(window), Qt.MouseButton.LeftButton)
    app.processEvents()
    palettes = [child for child in window.findChildren(CommandPalette) if child.isVisible()]
    assert len(palettes) == 1
    palettes[0].close()


def test_the_typed_text_fits_in_the_popup_field(window, app):
    palette = window.open_command_palette()
    app.processEvents()
    field = palette.field
    metrics = field.fontMetrics()
    assert field.height() >= metrics.height() + 2  # the line and a frame fit: nothing is cut above or below
    QTest.keyClicks(field, "Type")
    assert field.text() == "Type"
    assert palette.field.contentsRect().height() >= metrics.height()
    palette.close()
