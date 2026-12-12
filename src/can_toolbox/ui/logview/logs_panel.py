"""The Logs panel: the sources of the measurement, which are enabled, and what to do with each."""

from __future__ import annotations

import datetime
from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QMenu,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from can_toolbox.ui import theme as app_theme
from can_toolbox.ui.logview.log_entries import LogEntry, MissingSource
from can_toolbox.ui.logview.log_set import LogSet
from can_toolbox.ui.widgets import TextBinder, compact_rows

COLUMNS = ("Active", "Source", "Start", "End", "Offset", "Frames", "Channels", "Path")
ACTIVE_COLUMN = COLUMNS.index("Active")
SOURCE_COLUMN = COLUMNS.index("Source")
OFFSET_COLUMN = COLUMNS.index("Offset")
NUMBER_COLUMNS = tuple(COLUMNS.index(name) for name in ("Start", "End", "Offset", "Frames"))


def format_offset(offset_ns: int) -> str:
    """Seconds, without trailing zeros: ``0``, ``1.5``, ``-0.000001``."""
    text = f"{offset_ns / 1e9:.9f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def format_moment(entry: LogEntry, ns: int) -> str:
    """A time of the source (offset included) as the local date and time when the log has a start time."""
    frames = entry.log.frames
    if frames.start_time > 0:
        moment = datetime.datetime.fromtimestamp(frames.start_time + ns / 1e9)
        return moment.isoformat(sep=" ", timespec="milliseconds")
    return f"{ns / 1e9:.3f} s"


class _LogsTable(QTableWidget):
    """The table, with Delete and Backspace as the shortcut of Close / Remove."""

    delete_pressed = Signal()

    def keyPressEvent(self, event) -> None:
        if (event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace)
                and self.state() != QAbstractItemView.State.EditingState):
            self.delete_pressed.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class LogsPanel(QWidget):
    """One row per source. Tick a log to merge it into the measurement; double-click shows it alone."""

    activate_requested = Signal(object)
    enabled_requested = Signal(object, bool)
    enable_all_requested = Signal()
    disable_requested = Signal(list)
    offset_requested = Signal(object, str)
    export_requested = Signal(object)
    reload_requested = Signal(object)
    # A missing log (``MissingSource``) the user wants to point at a file.
    locate_requested = Signal(object)
    # Logs and missing logs to close.
    close_requested = Signal(list)

    def __init__(self, logs: LogSet, binder: TextBinder, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._binder = binder
        self.logs = logs
        # Notes per source about the merged view (overlaps, no start time): ``{entry: [(kind, text)]}``.
        self.notes: Callable[[], dict] = dict
        self._refreshing = False
        self.table = _LogsTable(0, len(COLUMNS))
        self.table.verticalHeader().hide()
        compact_rows(self.table)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(len(COLUMNS) - 1, QHeaderView.ResizeMode.Stretch)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.table)

        self.table.itemDoubleClicked.connect(self._activate_item)
        self.table.itemChanged.connect(self._item_changed)
        self.table.customContextMenuRequested.connect(self._show_menu)
        self.table.delete_pressed.connect(self._close_selected)
        logs.changed.connect(self.refresh)
        logs.view_changed.connect(self.refresh)
        app_theme.manager.changed.connect(self._theme_changed)  # a bound method: dropped with the widget
        self.update_language()

    # -- contents ------------------------------------------------------------------

    def update_language(self) -> None:
        self.table.setHorizontalHeaderLabels([self._binder.tr(column) for column in COLUMNS])
        self.refresh()

    def _theme_changed(self, _theme=None) -> None:
        self.refresh()

    def refresh(self) -> None:
        """Rebuild the rows; a log shown on its own is the bold one, a log with a note is in the warning colour."""
        self._refreshing = True
        try:
            self._fill()
        finally:
            self._refreshing = False

    def _fill(self) -> None:
        active = self.logs.active
        notes = self.notes()
        warning = QBrush(QColor(app_theme.manager.theme.warning))
        self.table.setRowCount(len(self.logs) + len(self.logs.missing))
        for row, entry in enumerate(self.logs):
            first, last = entry.time_span()
            texts = {
                "Source": entry.name,
                "Start": format_moment(entry, first + entry.offset_ns),
                "End": format_moment(entry, last + entry.offset_ns),
                "Offset": format_offset(entry.offset_ns),
                "Frames": f"{entry.frames:,}",
                "Channels": entry.channel_summary(),
                "Path": entry.path,
            }
            marks = notes.get(entry, [])
            for column, name in enumerate(COLUMNS):
                item = self.table.item(row, column)
                if item is None:
                    item = QTableWidgetItem()
                    self.table.setItem(row, column, item)
                item.setData(Qt.ItemDataRole.UserRole, entry)
                flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
                if column == ACTIVE_COLUMN:
                    flags |= Qt.ItemFlag.ItemIsUserCheckable
                    item.setCheckState(Qt.CheckState.Checked if entry.enabled else Qt.CheckState.Unchecked)
                else:
                    item.setText(texts[name])
                    if column == OFFSET_COLUMN:
                        flags |= Qt.ItemFlag.ItemIsEditable
                item.setFlags(flags)
                font = app_theme.mono_font() if column in NUMBER_COLUMNS else item.font()
                if column in NUMBER_COLUMNS:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                font.setBold(entry is active)
                item.setFont(font)
                item.setForeground(warning if marks else QBrush())
                if marks:
                    item.setToolTip("\n".join(text for _kind, text in marks))
                else:
                    item.setToolTip(entry.path if column != ACTIVE_COLUMN else "")
        for row, missing in enumerate(self.logs.missing, len(self.logs)):
            self._fill_missing(row, missing)
        self.table.resizeColumnsToContents()

    def _fill_missing(self, row: int, missing: MissingSource) -> None:
        """A workspace source that is not open: what the workspace stored, greyed out, and why it is not open."""
        tr = self._binder.tr
        source = missing.source
        reason = tr("Cannot read") if missing.reason == "unreadable" else tr("Not found")
        texts = {
            "Source": missing.name,
            "Start": reason,
            "Offset": format_offset(source.offset_ns),
            "Path": source.path,
        }
        grey = QBrush(QColor(app_theme.manager.theme.disabled_text))
        tooltip = source.path if not missing.error else f"{source.path}\n{missing.error}"
        for column, name in enumerate(COLUMNS):
            item = self.table.item(row, column)
            if item is None:
                item = QTableWidgetItem()
                self.table.setItem(row, column, item)
            item.setData(Qt.ItemDataRole.UserRole, missing)
            flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
            if column == ACTIVE_COLUMN:
                item.setCheckState(Qt.CheckState.Checked if source.enabled else Qt.CheckState.Unchecked)
            else:
                item.setText(texts.get(name, ""))
            item.setFlags(flags)
            font = app_theme.mono_font() if column in NUMBER_COLUMNS else item.font()
            if column in NUMBER_COLUMNS:
                item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            font.setBold(False)
            item.setFont(font)
            item.setForeground(grey)
            item.setToolTip(tooltip)

    def _selected(self) -> list:
        rows = sorted({index.row() for index in self.table.selectedIndexes()})
        chosen = []
        for row in rows:
            item = self.table.item(row, SOURCE_COLUMN)
            entry = item.data(Qt.ItemDataRole.UserRole) if item else None
            if entry is not None:
                chosen.append(entry)
        return chosen

    def selected_entries(self) -> list[LogEntry]:
        return [entry for entry in self._selected() if isinstance(entry, LogEntry)]

    def selected_missing(self) -> list[MissingSource]:
        return [entry for entry in self._selected() if isinstance(entry, MissingSource)]

    # -- actions -------------------------------------------------------------------

    def _item_changed(self, item) -> None:
        if self._refreshing:
            return
        entry = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(entry, LogEntry):
            return
        if item.column() == ACTIVE_COLUMN:
            self.enabled_requested.emit(entry, item.checkState() == Qt.CheckState.Checked)
        elif item.column() == OFFSET_COLUMN:
            self.offset_requested.emit(entry, item.text())

    def _activate_item(self, item) -> None:
        entry = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(entry, MissingSource):
            self.locate_requested.emit(entry)
            return
        if entry is None or item.column() == ACTIVE_COLUMN:
            return
        if item.column() == OFFSET_COLUMN:
            self.table.editItem(item)
            return
        self.activate_requested.emit(entry)

    def _close_selected(self) -> None:
        """Close the open logs of the selection and remove its missing ones (the Close / Remove menu item)."""
        chosen = self.selected_entries() + self.selected_missing()
        if chosen:
            self.close_requested.emit(chosen)

    def _show_menu(self, point) -> None:
        entries = self.selected_entries()
        missing = self.selected_missing()
        tr = self._binder.tr
        menu = QMenu(self)
        locate_action = None
        if missing and not entries:
            locate_action = menu.addAction(tr("Locate…"))
            locate_action.setEnabled(len(missing) == 1)
            menu.addSeparator()
        activate_action = menu.addAction(tr("Enable only this"))
        activate_action.setEnabled(len(entries) == 1)
        enable_all_action = menu.addAction(tr("Enable All"))
        enable_all_action.setEnabled(len(self.logs) > 0)
        disable_action = menu.addAction(tr("Disable"))
        disable_action.setEnabled(any(entry.enabled for entry in entries))
        menu.addSeparator()
        export_action = menu.addAction(tr("Export…"))
        export_action.setEnabled(len(entries) == 1)
        reload_action = menu.addAction(tr("Reload"))
        reload_action.setEnabled(len(entries) == 1)
        # A log that is not open cannot be closed: for a selection of only those the item says Remove.
        close_action = menu.addAction(tr("Remove") if missing and not entries else tr("Close"))
        close_action.setEnabled(bool(entries or missing))

        chosen = menu.exec(self.table.viewport().mapToGlobal(point))
        if chosen is None:
            return
        if chosen is locate_action and locate_action is not None:
            self.locate_requested.emit(missing[0])
        elif chosen is activate_action:
            self.activate_requested.emit(entries[0])
        elif chosen is enable_all_action:
            self.enable_all_requested.emit()
        elif chosen is disable_action:
            self.disable_requested.emit(entries)
        elif chosen is export_action:
            self.export_requested.emit(entries[0])
        elif chosen is reload_action:
            self.reload_requested.emit(entries[0])
        elif chosen is close_action:
            self._close_selected()
