"""Colour tokens, the stylesheet built from them and the light/dark switch."""

from __future__ import annotations

import re
import tempfile
from dataclasses import dataclass, fields
from pathlib import Path
from string import Template

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QFontMetrics, QIcon, QPalette
from PySide6.QtWidgets import QApplication

from can_toolbox.app_paths import resource_path

MODES = ("system", "light", "dark")
# The first installed family wins; the sizes are 9 / 10 / 12 pt plus the title.
UI_FAMILIES = ("Segoe UI Variable Text", "Segoe UI")
MONO_FAMILIES = ("Cascadia Mono", "Consolas")
UI_POINT_SIZE = 10
MONO_POINT_SIZE = 9


@dataclass(frozen=True)
class Theme:
    """Every colour the app paints with; the stylesheet reads the string fields by name."""

    name: str
    window: str
    surface: str
    text: str
    heading: str
    muted: str
    muted_strong: str
    subtle: str
    border: str
    border_soft: str
    # Outline of fields and buttons: it has to stand out from the surface it sits on, which a separator need not.
    control_border: str
    # Hint text in an empty field.
    placeholder: str
    selection: str
    hover: str
    pressed: str
    chrome: str
    dock_title: str
    track: str
    grid_line: str
    scroll: str
    scroll_hover: str
    disabled_text: str
    disabled_soft: str
    disabled_bg: str
    field_disabled_bg: str
    field_disabled_border: str
    accent: str
    accent_hover: str
    accent_pressed: str
    accent_soft: str
    accent_tint: str
    accent_strong: str
    accent_disabled: str
    accent_text: str
    error: str
    # The toolbar's Stop button: filled with the error colour, and the text on it.
    error_hover: str
    error_text: str
    # Notices that need a look but stop nothing, such as logs that overlap in time.
    warning: str
    check_disabled: str
    chevron: str
    alternate: str
    # Group rows in the signal list: a band behind the whole row.
    group_row: str
    link: str
    code_bg: str
    # Graphics: pyqtgraph paints these itself, so they never reach the stylesheet.
    plot_bg: str
    plot_fg: str
    cursor_primary: str
    cursor_secondary: str
    # Markers on the graph, unless a marker has a colour of its own.
    marker: str
    # The background of a marker row in the chronological trace; the trace's text stays readable on it.
    marker_row: str
    # The bytes of a frame that differ from the reference frame's, in the trace's Data column.
    diff_bg: str
    # The text a find bar matched, in the results it filtered; the cell's text stays readable on it.
    find_match: str
    grid_alpha: float
    curves: tuple[str, ...]

    def tokens(self) -> dict[str, str]:
        return {f.name: getattr(self, f.name) for f in fields(self) if f.type == "str"}


LIGHT = Theme(
    name="light",
    window="#f3f5f8",
    surface="#ffffff",
    text="#182230",
    heading="#101828",
    muted="#526174",
    muted_strong="#42526a",
    subtle="#344054",
    border="#d6dce6",
    control_border="#7b8799",
    placeholder="#56677c",
    border_soft="#e2e8f0",
    selection="#e4e9ff",
    hover="#e9edf5",
    pressed="#dce3ee",
    chrome="#f5f7fb",
    dock_title="#f5f7fb",
    track="#e2e8f0",
    grid_line="#e2e8f0",
    scroll="#b7c2d1",
    scroll_hover="#8695ab",
    disabled_text="#8793a5",
    disabled_soft="#64748b",
    disabled_bg="#eef2f7",
    field_disabled_bg="#f3f5f8",
    field_disabled_border="#d6dce6",
    accent="#4655c7",
    accent_hover="#3847b5",
    accent_pressed="#303d9f",
    accent_soft="#e4e9ff",
    accent_tint="#f0f3ff",
    accent_strong="#3948b6",
    accent_disabled="#b4bce9",
    accent_text="#ffffff",
    error="#b3261e",
    error_hover="#9a1f18",
    error_text="#ffffff",
    warning="#855600",
    check_disabled="#9b9b9b",
    chevron="#344054",
    alternate="#f8fafd",
    group_row="#e9eef6",
    link="#3948b6",
    code_bg="#eef2f7",
    plot_bg="#ffffff",
    plot_fg="#526174",
    cursor_primary="#182230",
    cursor_secondary="#b85208",
    marker="#8e24aa",
    marker_row="#efdcf5",
    diff_bg="#ffe08a",
    find_match="#ffd866",
    grid_alpha=1.0,
    # Blue, orange, teal, violet first; every one is at least 4.5:1 on the plot, so the axis names read as text.
    curves=("#1d4ed8", "#b45309", "#007a63", "#7c3aed", "#be185d", "#0e7490", "#b91c1c", "#4d7c0f",
            "#92400e", "#15803d", "#4338ca", "#a21caf", "#0369a1", "#9d174d", "#854d0e", "#475569"),
)

DARK = Theme(
    name="dark",
    window="#14171c",
    surface="#1b1f26",
    text="#e6eaf0",
    heading="#f5f7fa",
    muted="#a4afbf",
    muted_strong="#c2ccda",
    subtle="#d4dce8",
    border="#323945",
    control_border="#778499",
    placeholder="#a4afbf",
    border_soft="#2b323d",
    selection="#303b60",
    hover="#29313e",
    pressed="#354052",
    chrome="#20252d",
    dock_title="#20252d",
    track="#2b323d",
    grid_line="#29313b",
    scroll="#465267",
    scroll_hover="#64748b",
    disabled_text="#6c788a",
    disabled_soft="#909db2",
    disabled_bg="#1b2028",
    field_disabled_bg="#191e25",
    field_disabled_border="#323945",
    accent="#929cff",
    accent_hover="#aab2ff",
    accent_pressed="#828ef5",
    accent_soft="#303b60",
    accent_tint="#232a42",
    accent_strong="#929cff",
    accent_disabled="#4b568b",
    accent_text="#121523",
    error="#f47067",
    error_hover="#f8908a",
    error_text="#101113",
    warning="#e3b341",
    check_disabled="#4d4d4d",
    chevron="#c6d0de",
    alternate="#181c23",
    group_row="#252c37",
    link="#aab2ff",
    code_bg="#252c37",
    plot_bg="#101419",
    plot_fg="#a4afbf",
    cursor_primary="#e6eaf0",
    cursor_secondary="#e0a040",
    marker="#d28cf0",
    marker_row="#42264e",
    diff_bg="#5e4700",
    find_match="#6b5200",
    grid_alpha=1.0,
    curves=("#60a5fa", "#fbbf24", "#34d399", "#c084fc", "#fb7185", "#22d3ee", "#f87171", "#a3e635",
            "#fb923c", "#4ade80", "#818cf8", "#e879f9", "#38bdf8", "#f472b6", "#bef264", "#aab6cc"),
)

THEMES = {theme.name: theme for theme in (LIGHT, DARK)}

STYLESHEET = Template("""
QMainWindow, QDialog, QWidget#workspaceContent, QWidget#workspaceViewport {
    background-color: $window;
}
QWidget {
    font-family: 'Segoe UI Variable Text', 'Segoe UI', sans-serif;
    font-size: 10pt;
    color: $text;
}
QLabel#appTitle {
    font-size: 17pt;
    font-weight: 600;
    color: $heading;
}
QLabel#appSubtitle {
    color: $muted;
    font-size: 9pt;
}
QLabel#versionBadge {
    color: $accent;
    background: $accent_soft;
    border-radius: 8px;
    padding: 0 8px;
    font-size: 9pt;
    font-weight: 600;
}
QLineEdit {
    background: $surface;
    border: 1px solid $control_border;
    border-radius: 6px;
    padding: 4px 8px;
    selection-background-color: $selection;
}
QLineEdit:focus {
    border: 1px solid $accent;
}
QLineEdit[invalid="true"], QLineEdit[invalid="true"]:focus {
    border: 1px solid $error;
}
QLineEdit:disabled {
    background: $field_disabled_bg;
    color: $disabled_soft;
    border-color: $field_disabled_border;
}
QPushButton {
    background: $surface;
    border: 1px solid $control_border;
    border-radius: 6px;
    padding: 4px 16px;
}
QPushButton:hover { background: $hover; }
QPushButton:pressed { background: $pressed; }
QPushButton:focus { border-color: $accent; }
QPushButton:disabled { color: $disabled_text; background: $disabled_bg; }
QToolButton {
    background: $surface;
    border: 1px solid $control_border;
    border-radius: 6px;
    padding: 4px 24px 4px 16px;
}
QToolButton:hover { background: $hover; }
QToolButton:pressed, QToolButton:checked { background: $pressed; }
QToolButton:focus { border-color: $accent; }
QToolButton:disabled { color: $disabled_text; background: $disabled_bg; }
QToolButton[active="true"] { border: 1px solid $accent; }
QToolButton#findToggle {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 4px;
    padding: 0;
    font-size: 9pt;
    font-weight: 600;
}
QToolButton#findToggle:hover { background: $hover; }
QToolButton#findToggle:checked {
    background: $accent_tint;
    border: 1px solid $accent;
}
QToolButton#findToggle:focus { border: 1px solid $accent; }
QToolButton::menu-indicator {
    subcontrol-origin: padding;
    subcontrol-position: right center;
    right: 8px;
}
QPushButton#linkButton {
    border: 1px solid transparent;
    background: transparent;
    color: $accent;
    padding: 0 8px;
    text-decoration: underline;
}
QPushButton#missingButton {
    border: 1px solid transparent;
    background: transparent;
    color: $warning;
    padding: 0 8px;
    text-decoration: underline;
}
QPushButton#linkButton:focus, QPushButton#missingButton:focus { border-color: $accent; }
/* Tabs of every kind are quiet: the chosen one is underlined, never marked by colour alone. */
QTabWidget::pane {
    border: none;
    border-top: 1px solid $border_soft;
}
QTabBar {
    background: transparent;
    qproperty-drawBase: 0;
}
QTabBar::tab {
    background: transparent;
    border: none;
    border-bottom: 2px solid transparent;
    padding: 4px 12px;
    color: $muted_strong;
}
QTabBar::tab:selected {
    border-bottom: 2px solid $accent;
    color: $text;
    font-weight: 600;
}
QTabBar::tab:hover:!selected { background: $hover; }
QTabBar::tab:selected:focus { border-bottom-width: 3px; }
QToolButton#graphAddButton, QToolButton#detailButton {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 0;
}
QToolButton#graphAddButton:hover, QToolButton#detailButton:hover { background: $hover; }
QToolButton#graphAddButton:pressed, QToolButton#detailButton:pressed,
QToolButton#detailButton:checked { background: $pressed; }
QToolButton#graphAddButton:focus, QToolButton#detailButton:focus { border-color: $accent; }
QToolButton#filterMenuButton { padding: 0 20px 0 8px; }
QToolButton#filterMoreButton { padding: 0 6px; }
QToolButton#filterMoreButton::menu-indicator { image: none; width: 0; }
QLabel#dockTitle { color: $subtle; font-weight: 600; }
QToolButton#dockFloatButton, QToolButton#dockCloseButton {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 0 3px;
}
QToolButton#dockFloatButton:hover, QToolButton#dockCloseButton:hover { background: $hover; }
QToolButton#dockFloatButton:pressed, QToolButton#dockCloseButton:pressed { background: $pressed; }
QToolButton#dockFloatButton:focus, QToolButton#dockCloseButton:focus { border-color: $accent; }
QPushButton#compactButton {
    padding: 4px 0;
}
QPushButton#compactButton:checked {
    background: $accent_soft;
    border: 1px solid $accent;
    border-bottom: 3px solid $accent;
}
QPushButton#primaryButton {
    background: $accent;
    border: 1px solid $accent;
    color: $accent_text;
    font-weight: 600;
    padding: 4px 24px;
}
QPushButton#primaryButton:hover { background: $accent_hover; border-color: $accent_hover; }
QPushButton#primaryButton:pressed { background: $accent_pressed; border-color: $accent_pressed; }
QPushButton#primaryButton:focus { border-color: $text; }
QPushButton#primaryButton:disabled { background: $accent_disabled; border-color: $accent_disabled; color: $hover; }
QGroupBox#sectionCard {
    background: $surface;
    border: 1px solid $border_soft;
    border-radius: 8px;
}
QLabel#sectionTitle {
    color: $subtle;
    font-weight: 600;
}
QCheckBox {
    spacing: 8px;
    font-weight: 400;
}
QCheckBox:disabled { color: $disabled_soft; }
QLabel#runStatus {
    color: $subtle;
    font-weight: 600;
    font-size: 9pt;
}
QProgressBar {
    background: $track;
    border: none;
    border-radius: 4px;
    max-height: 8px;
    text-align: center;
}
QProgressBar::chunk {
    background: $accent;
    border-radius: 4px;
}
QTextEdit#logView {
    background: $surface;
    color: $subtle;
    border: 1px solid $border_soft;
    border-radius: 8px;
    font-family: 'Cascadia Mono', 'Consolas', monospace;
    font-size: 9pt;
    padding: 8px;
}
QTextBrowser {
    background: $surface;
    border: 1px solid $border_soft;
    border-radius: 8px;
    padding: 8px;
}
QMenuBar {
    background: $surface;
    border: none;
}
QMenuBar::item {
    background: transparent;
    padding: 4px 8px;
    border-radius: 6px;
}
QMenuBar::item:selected { background: $hover; }
QMenuBar::item:disabled { color: $disabled_soft; }
QMenu {
    background: $surface;
    border: 1px solid $border;
    border-radius: 6px;
    padding: 4px;
}
QMenu::item {
    padding: 4px 24px;
    border-radius: 4px;
}
QMenu::item:selected { background: $accent_soft; }
QStatusBar {
    background: $window;
    border-top: 1px solid $border_soft;
    color: $muted_strong;
}
QMainWindow::separator {
    background: $window;
    width: 4px;
    height: 4px;
}
QMainWindow::separator:hover { background: $accent; }
QHeaderView {
    background: $chrome;
    border: none;
}
QHeaderView::section {
    background: $chrome;
    border: none;
    border-bottom: 1px solid $border_soft;
    padding: 4px 8px;
    font-weight: 600;
    color: $muted;
}
/* The sort arrow sits above the text: a number column's header text reaches the right edge. */
QHeaderView::down-arrow, QHeaderView::up-arrow {
    subcontrol-origin: padding;
    subcontrol-position: top center;
    width: 8px;
    height: 8px;
}
QTableCornerButton::section {
    background: $surface;
    border: none;
    border-bottom: 1px solid $border_soft;
}
QComboBox {
    background: $surface;
    border: 1px solid $control_border;
    border-radius: 6px;
    padding: 4px 28px 4px 8px;
}
QComboBox:focus { border: 1px solid $accent; }
QComboBox:disabled { color: $disabled_soft; background: $field_disabled_bg; }
QComboBox QAbstractItemView {
    background: $surface;
    border: 1px solid $border;
    selection-background-color: $accent_soft;
    selection-color: $text;
}
QLabel#hintLabel {
    color: $muted;
    font-size: 9pt;
}
/* What releasing a drag would do: framed in the accent, or the error colour when it would do nothing. */
QFrame#dropPreview {
    background: transparent;
    border: 2px dashed $accent;
    border-radius: 6px;
}
QFrame#dropPreview[rejected="true"] {
    border-color: $error;
}
QLabel#dropPreviewText {
    color: $text;
    background: $surface;
    border: 1px solid $border;
    border-radius: 6px;
    padding: 8px 12px;
}
QLabel#errorLabel {
    color: $error;
}
QLabel#warningLabel {
    color: $warning;
}
QToolBar {
    background: $chrome;
    border: none;
    border-bottom: 1px solid $border_soft;
    padding: 4px 8px;
    spacing: 4px;
}
QToolBar::separator {
    background: $border;
    width: 1px;
    margin: 4px 4px;
}
QToolBar QToolButton {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 4px;
}
QToolBar QToolButton:hover { background: $hover; }
QToolBar QToolButton:pressed {
    background: $pressed;
    border-color: $control_border;
}
/* What is switched on stands out in the accent. */
QToolBar QToolButton:checked {
    background: $accent_soft;
    border-color: $accent;
}
/* The signal list: rows as dense as the font allows. */
QTreeView#signalTree::item { padding: 0; }
QTreeView#signalTree QHeaderView::section { padding: 2px 6px; }
QToolBar QToolButton:focus { border-color: $accent; }
QToolBar QToolButton:disabled { background: transparent; }
/* The button to what does not fit: wide enough to hit and outlined, so it is seen. */
QToolBar QToolButton#qt_toolbar_ext_button {
    width: 16px;
    min-width: 16px;
    border-color: $control_border;
    background: $surface;
}
QToolBar QToolButton::menu-button {
    border: none;
    width: 12px;
}
QToolBar QToolButton::menu-indicator { right: 2px; }
QDockWidget {
    titlebar-close-icon: none;
    titlebar-normal-icon: none;
}
QDockWidget::title {
    background: $dock_title;
    color: $subtle;
    font-weight: 600;
    padding: 4px 8px;
}
QPlainTextEdit {
    background: $surface;
    border: 1px solid $border_soft;
    border-radius: 6px;
    padding: 4px 8px;
    font-family: 'Cascadia Mono', 'Consolas', monospace;
    font-size: 9pt;
}
QPlainTextEdit:focus { border: 1px solid $accent; }
QScrollArea#workspaceScroll {
    background: $window;
    border: none;
}
QScrollArea#workspaceScroll QScrollBar:vertical {
    background: $window;
    width: 10px;
}
QScrollArea#workspaceScroll QScrollBar::handle:vertical {
    background: $scroll;
    min-height: 28px;
    border-radius: 4px;
}
QScrollArea#workspaceScroll QScrollBar::handle:vertical:hover { background: $scroll_hover; }
QScrollArea#workspaceScroll QScrollBar::add-line:vertical,
QScrollArea#workspaceScroll QScrollBar::sub-line:vertical { height: 0; }
QScrollArea#workspaceScroll QScrollBar::add-page:vertical,
QScrollArea#workspaceScroll QScrollBar::sub-page:vertical { background: transparent; }
QTableView, QTreeView, QTreeWidget, QTableWidget {
    background: $surface;
    alternate-background-color: $alternate;
    selection-background-color: $accent_soft;
    selection-color: $text;
    gridline-color: $grid_line;
    outline: none;
}
QTableView, QTreeView, QListWidget {
    border: 1px solid $border_soft;
    border-radius: 6px;
}
QListWidget { background: $surface; }
QDockWidget QTableView, QDockWidget QTreeView, QDockWidget QListWidget {
    border: 1px solid transparent;
    border-radius: 0;
}
/* Keyboard focus is always visible. */
QTableView:focus, QTreeView:focus, QListWidget:focus,
QDockWidget QTableView:focus, QDockWidget QTreeView:focus, QDockWidget QListWidget:focus {
    border: 1px solid $accent;
}
QTableView::item:selected, QTreeView::item:selected, QTreeWidget::item:selected,
QTableWidget::item:selected, QListWidget::item:selected {
    background: $accent_soft;
    color: $text;
}
QHeaderView::section:hover { background: $hover; }
QScrollBar:vertical {
    background: transparent;
    width: 11px;
    margin: 0;
}
QScrollBar:horizontal {
    background: transparent;
    height: 11px;
    margin: 0;
}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {
    background: $scroll;
    border-radius: 4px;
    min-height: 28px;
    min-width: 28px;
    margin: 2px;
}
QScrollBar::handle:hover { background: $scroll_hover; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; width: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QSplitter::handle {
    background: $border_soft;
}
QSplitter::handle:hover { background: $accent; }
QDialog#commandPalette {
    background: $surface;
    border: 1px solid $control_border;
}
QListWidget#paletteResults {
    border: none;
}
QLineEdit#commandSearchField {
    background: $surface;
    border: 1px solid $border_soft;
    border-radius: 6px;
    color: $subtle;
    padding: 0 8px;
}
QLineEdit#commandSearchField:hover { border: 1px solid $control_border; }
/* The popup's field is laid over the search field and is as low as it: no vertical padding, or the text is cut. */
QLineEdit#paletteField {
    padding: 0 8px;
}
QToolTip {
    background: $surface;
    color: $text;
    border: 1px solid $border;
    padding: 4px 8px;
}
QMenu::separator {
    height: 1px;
    background: $border_soft;
    margin: 4px 8px;
}
/* Radio buttons keep the Fusion indicator: it follows the palette in both themes,
   and a stylesheet one cannot draw the inner dot without an image. */
QRadioButton { spacing: 8px; }
QStatusBar::item { border: none; }
QStatusBar QLabel { color: $subtle; }
QDockWidget::close-button, QDockWidget::float-button {
    border: none;
    background: transparent;
    padding: 0;
}
""")


_ASSETS: dict[tuple[str, str], Path] = {}


def _installed_families() -> list[str]:
    return QFontDatabase.families()


def mono_font() -> QFont:
    """The one fixed-pitch font of the trace, the log views and every number column."""
    installed = _installed_families()
    for family in MONO_FAMILIES:
        if family in installed:
            font = QFont(family)
            break
    else:
        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
    font.setPointSize(MONO_POINT_SIZE)
    return font


def row_height() -> int:
    """The one compact row height of tables and lists: the trace's."""
    ui = QFont()
    ui.setFamilies(list(UI_FAMILIES))
    ui.setPointSize(UI_POINT_SIZE)
    # The tree views reach 20 px on their own (their check box); the tables follow.
    return max(QFontMetrics(ui).height(), QFontMetrics(mono_font()).height()) + 3


def tinted_asset(name: str, color: str) -> Path | None:
    """A bundled SVG recoloured for a theme, written once per colour.

    Qt stylesheets can only point at files, so the copy lives in a temporary folder.
    """
    source = resource_path(name)
    if not source.is_file():
        return None
    key = (name, color)
    cached = _ASSETS.get(key)
    if cached is not None:
        return cached
    try:
        text = source.read_text(encoding="utf-8")
        target = Path(tempfile.gettempdir()) / "can_toolbox_assets" / f"{Path(name).stem}-{color.lstrip('#')}.svg"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(re.sub(r'stroke="#[0-9a-fA-F]{3,8}"', f'stroke="{color}"', text), encoding="utf-8")
    except OSError:
        return None
    _ASSETS[key] = target
    return target


def icon(name: str, theme: Theme | None = None, *, color: str | None = None) -> QIcon:
    """A toolbar icon from ``resources/icons``, stroked in the theme's text colour or in ``color``."""
    chosen = theme or current_theme()
    path = tinted_asset(f"icons/{name}.svg", color or chosen.text)
    return QIcon(str(path)) if path is not None else QIcon()


def _indicator_rules(theme: Theme) -> str:
    """Combo arrow and check mark: bundled SVGs, tinted so both themes stay readable."""
    rules = ""
    arrow = tinted_asset("chevron-down.svg", theme.chevron)
    if arrow is not None:
        rules += Template("""
QComboBox::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 25px;
    border: none;
}
QComboBox::down-arrow {
    image: url("$arrow");
    width: 10px;
    height: 6px;
}
""").substitute(arrow=arrow.as_posix())
    up = tinted_asset("chevron-up.svg", theme.chevron)
    if arrow is not None and up is not None:
        # Fusion's own spin box outline vanishes on the dark surface: draw it like the other fields.
        rules += Template("""
QSpinBox {
    background: $surface;
    border: 1px solid $control_border;
    border-radius: 6px;
    padding: 3px 26px 3px 6px;
}
QSpinBox:focus { border-color: $accent; }
QSpinBox::up-button, QSpinBox::down-button {
    subcontrol-origin: border;
    width: 22px;
    border: none;
    background: transparent;
}
QSpinBox::up-button { subcontrol-position: top right; }
QSpinBox::down-button { subcontrol-position: bottom right; }
QSpinBox::up-button:hover, QSpinBox::down-button:hover { background: $hover; }
QSpinBox::up-arrow { image: url("$up"); width: 10px; height: 6px; }
QSpinBox::down-arrow { image: url("$down"); width: 10px; height: 6px; }
""").substitute(up=up.as_posix(), down=arrow.as_posix(), **theme.tokens())
    check = tinted_asset("checkbox-check.svg", theme.accent_text)
    if check is not None:
        rules += Template("""
QCheckBox::indicator, QListWidget::indicator, QTreeView::indicator {
    width: 15px;
    height: 15px;
    border: 1px solid $disabled_soft;
    border-radius: 4px;
    background-color: $surface;
}
QCheckBox::indicator:unchecked:hover, QListWidget::indicator:unchecked:hover, QTreeView::indicator:unchecked:hover {
    border-color: $accent;
    background-color: $accent_tint;
}
QCheckBox::indicator:checked, QListWidget::indicator:checked, QTreeView::indicator:checked {
    border-color: $accent_strong;
    background-color: $accent_strong;
    image: url("$check");
}
QCheckBox::indicator:indeterminate, QListWidget::indicator:indeterminate,
QTreeView::indicator:indeterminate {
    border-color: $accent_strong;
    background-color: $accent_soft;
}
QCheckBox::indicator:focus {
    border: 2px solid $accent;
}
QCheckBox::indicator:disabled, QListWidget::indicator:disabled, QTreeView::indicator:disabled {
    border-color: $check_disabled;
    background-color: $field_disabled_bg;
}
QCheckBox::indicator:checked:disabled, QListWidget::indicator:checked:disabled, QTreeView::indicator:checked:disabled {
    border-color: $disabled_soft;
    background-color: $disabled_soft;
}
QRadioButton::indicator {
    width: 15px;
    height: 15px;
    border: 1px solid $disabled_soft;
    border-radius: 8px;
    background-color: $surface;
}
QRadioButton::indicator:unchecked:hover { border-color: $accent; background-color: $accent_tint; }
/* A thick ring leaves a dot: the choice reads without its colour. */
QRadioButton::indicator:checked { width: 7px; height: 7px; border: 5px solid $accent_strong; }
QRadioButton::indicator:unchecked:focus { width: 13px; height: 13px; border: 2px solid $accent; }
QRadioButton::indicator:disabled { border-color: $check_disabled; background-color: $field_disabled_bg; }
QRadioButton::indicator:checked:disabled { border-color: $disabled_soft; }
""").substitute(check=check.as_posix(), **theme.tokens())
    return rules


def stylesheet(theme: Theme) -> str:
    return STYLESHEET.substitute(theme.tokens()) + _indicator_rules(theme)


def palette(theme: Theme) -> QPalette:
    """Keep styled widgets and their native subcontrols on the same palette."""
    base = QApplication.style().standardPalette()
    for role, color in (
        (QPalette.ColorRole.Window, theme.window),
        (QPalette.ColorRole.Base, theme.surface),
        (QPalette.ColorRole.AlternateBase, theme.window),
        (QPalette.ColorRole.Button, theme.surface),
        (QPalette.ColorRole.WindowText, theme.text),
        (QPalette.ColorRole.Text, theme.text),
        (QPalette.ColorRole.ButtonText, theme.text),
        (QPalette.ColorRole.PlaceholderText, theme.placeholder),
        (QPalette.ColorRole.Highlight, theme.accent),
        (QPalette.ColorRole.HighlightedText, theme.accent_text),
        (QPalette.ColorRole.ToolTipBase, theme.surface),
        (QPalette.ColorRole.ToolTipText, theme.text),
    ):
        base.setColor(role, QColor(color))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        base.setColor(QPalette.ColorGroup.Disabled, role, QColor(theme.disabled_soft))
    return base


def system_theme(app: QApplication) -> Theme:
    """What the desktop asks for right now; light when Qt cannot tell."""
    hints = app.styleHints()
    scheme = hints.colorScheme() if hasattr(hints, "colorScheme") else Qt.ColorScheme.Unknown
    return DARK if scheme == Qt.ColorScheme.Dark else LIGHT


class ThemeManager(QObject):
    """Applies a theme to the application and tells the widgets that paint themselves."""

    changed = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self._mode = "system"
        self._theme = LIGHT
        self._connected = False

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def theme(self) -> Theme:
        return self._theme

    def apply(self, app: QApplication, mode: str = "system") -> Theme:
        self._mode = mode if mode in MODES else "system"
        app.setStyle("Fusion")
        theme = THEMES.get(self._mode) or system_theme(app)
        self._theme = theme
        app.setPalette(palette(theme))
        app.setStyleSheet(stylesheet(theme))
        if not self._connected:
            hints = app.styleHints()
            if hasattr(hints, "colorSchemeChanged"):
                hints.colorSchemeChanged.connect(lambda _scheme: self._follow_system(app))
            self._connected = True
        self.changed.emit(theme)
        return theme

    def _follow_system(self, app: QApplication) -> None:
        if self._mode == "system":
            self.apply(app, "system")


manager = ThemeManager()


def configure_appearance(app: QApplication, mode: str = "system") -> Theme:
    """Entry point used by the app, the smoke script and the tests."""
    return manager.apply(app, mode)


def current_theme() -> Theme:
    return manager.theme
