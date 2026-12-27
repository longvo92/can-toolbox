"""Dockable pieces of the log viewer: filter bar, trace view, signal browser, details."""

from __future__ import annotations

import json
import re
from collections import OrderedDict
from dataclasses import dataclass
from functools import partial

import numpy as np
from PySide6.QtCore import QEvent, QModelIndex, QPointF, QRect, QSettings, QSize, QStringListModel, Qt, Signal
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QColor,
    QDrag,
    QFontMetrics,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPolygonF,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCompleter,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from can_toolbox.ui import theme as app_theme
from can_toolbox.ui.logview.find_field import FindField
from can_toolbox.ui.logview.signal_tree import SignalTree
from can_toolbox.ui.logview.trace import (
    DATA_COLUMN,
    EXPAND_ROLE,
    NAME_COLUMN,
    SOURCE_COLUMN,
    RowRecord,
    column_alignment,
)
from can_toolbox.ui.widgets import (
    NoWheelComboBox,
    TextBinder,
    add_menu_heading,
    compact_rows,
    mark_invalid,
    regex_toggle,
)

TRACE_REGEX_KEY = "logview/trace/filter_regex"
TRACE_CASE_KEY = "logview/trace/filter_case"
TRACE_WORD_KEY = "logview/trace/filter_word"
SEARCH_HISTORY_KEY = "logview/trace/search_history"
SEARCH_HISTORY_LIMIT = 10
# The last term of a search: what the suggestions complete.
_LAST_TERM = re.compile(r"[^\s,;!()<>=]*$")
TRACE_FILTER_KEY = "logview/trace/search_filters"
TRACE_COLUMNS_KEY = "logview/trace/columns"
BROWSER_REGEX_KEY = "logview/browser/search_regex"
BROWSER_COLUMNS_KEY = "logview/browser/columns"

STATISTICS_COLUMNS = (
    "Chn", "ID", "Name", "Count", "First (s)", "Cycle min (ms)", "Cycle avg (ms)", "Cycle max (ms)",
)
CHANNEL_STATISTICS_COLUMNS = (
    "Chn", "Frames", "Frames/s avg", "Frames/s max (1 s)", "Errors", "Remote", "CAN FD", "BRS", "First (s)",
    "Last (s)", "Bitrate", "Bus load avg %", "Bus load max % (1 s)",
)
# The columns that hold an estimate, and the notes the statistics engine gives for a load it cannot compute.
LOAD_COLUMNS = (11, 12)
LOAD_TIP = "Estimated: bits per frame with stuffing; retransmissions and error frames are not in the log."
CHANNEL_NOTES = ("no bitrate", "no data bitrate for CAN FD BRS frames")


# Width of the arrow zone at the left of the Time column, and the indent of a signal row's name.
ARROW_WIDTH = 20
CHILD_INDENT = 16
# The gap between a trace cell's text and its column's edges (the header pads its text the same).
CELL_MARGIN = 8
# Name is as wide as its names need up to NAME_WIDTHS[1], and gives way to the raw bytes down to NAME_WIDTHS[0].
NAME_WIDTHS = (100, 200)  # at its least, eight data bytes still show on a 1366 px screen
# What the Data column keeps in view: the eight bytes of a classic CAN frame.
EIGHT_BYTES = "00 11 22 33 44 55 66 77"
# The search field's least width: in a row that has moved all it can into its menu, and otherwise.
SEARCH_WIDTHS = (120, 200)


class _ChoiceButton(QPushButton):
    """One half of a two-way choice: a click on the chosen one keeps it."""

    def nextCheckState(self) -> None:
        self.setChecked(True)


class TraceView(QTableView):
    """The trace table: a frame row opens into its signals by arrow, double-click, Enter or the arrow keys."""

    # True while the view moves the selection by itself (a collapse took the selected signal row away).
    selection_is_automatic = False
    # Ctrl+C: the window owns the clipboard and the status line.
    copy_requested = Signal()
    # A double-click on a signal row, where ``activates_signals`` is set; elsewhere it toggles the frame.
    signal_activated = Signal(QModelIndex)
    activates_signals = False
    # Esc: drop the reference frame.
    reference_clear_requested = Signal()
    # The press that may turn into a drag of the selection (see mousePressEvent).
    _drag_press = None
    # The tooltip of a frame row's arrow; the window sets it in its language.
    arrow_tip = ""
    # False where another trace gives the columns their widths (the pinned strip).
    fits_columns = True
    _fitting = False

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        # The records of the rows drawn lately, at most two screens of them (row_record builds one).
        self._records: OrderedDict[int, RowRecord] = OrderedDict()
        app_theme.manager.changed.connect(self._drop_records)
        self._user_columns: set[int] = set()  # resized by hand: those widths are the user's
        self.horizontalHeader().sectionResized.connect(self._column_resized)

    # -- column widths -------------------------------------------------------------

    def fit_columns(self) -> None:
        """Time and Name take what their cells need, Data the room that is left, never less than eight bytes.

        With less room the table scrolls sideways. A column the user resized is not touched again.
        """
        model = self.model()
        if model is None or not self.fits_columns or self._fitting:
            return
        mono = QFontMetrics(model.mono_font())
        time = "00:00:00.000000" if model.absolute_time else "0000." + "0" * model.time_digits
        wanted = {0: ARROW_WIDTH + mono.horizontalAdvance(time) + 2 * CELL_MARGIN}
        eight = mono.horizontalAdvance(EIGHT_BYTES) + 2 * CELL_MARGIN
        others = sum(wanted.get(column, self.columnWidth(column)) if column not in self._user_columns
                     else self.columnWidth(column)
                     for column in self.visible_columns() if column not in (NAME_COLUMN, DATA_COLUMN))
        room = self.viewport().width() - others
        if model.view is None or not model.view.database:  # no DBC: nothing to read there but "Error Frame"
            wanted[NAME_COLUMN] = QFontMetrics(self.font()).horizontalAdvance("Error Frame") + 2 * CELL_MARGIN
        else:
            wanted[NAME_COLUMN] = min(max(room - eight, NAME_WIDTHS[0]), NAME_WIDTHS[1])
        name = (self.columnWidth(NAME_COLUMN) if NAME_COLUMN in self._user_columns else wanted[NAME_COLUMN])
        if self.isColumnHidden(NAME_COLUMN):
            name = 0
        wanted[DATA_COLUMN] = max(room - name, eight)
        self._fitting = True
        try:
            for column, width in wanted.items():
                if column not in self._user_columns and not self.isColumnHidden(column):
                    self.setColumnWidth(column, width)
        finally:
            self._fitting = False

    def _column_resized(self, column: int, old: int, new: int) -> None:
        if self._fitting:
            return
        if old and new:
            if self.fits_columns:
                self._user_columns.add(column)
        else:  # hidden or shown: the room for the others changed
            self.fit_columns()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.fit_columns()

    def selected_rows(self) -> np.ndarray:
        """Table rows of the selection, sorted, without building an index per row."""
        selection = self.selectionModel()
        parts = [np.arange(item.top(), item.bottom() + 1, dtype=np.int64) for item in selection.selection()] \
            if selection is not None else []
        return np.unique(np.concatenate(parts)) if parts else np.zeros(0, np.int64)

    def visible_columns(self) -> list[int]:
        """Column numbers in the order the user sees them, hidden ones left out."""
        header = self.horizontalHeader()
        columns = (header.logicalIndex(visual) for visual in range(header.count()))
        return [column for column in columns if not self.isColumnHidden(column)]

    def setModel(self, model) -> None:
        previous = self.model()
        if previous is not None:
            previous.children_removing.disconnect(self._select_frame_before_removal)
            for signal in self._change_signals(previous):
                signal.disconnect(self._drop_records)
            for signal in self._refit_signals(previous):
                signal.disconnect(self._refit)
        super().setModel(model)
        self._records.clear()
        model.children_removing.connect(self._select_frame_before_removal)
        for signal in self._change_signals(model):
            signal.connect(self._drop_records)
        for signal in self._refit_signals(model):
            signal.connect(self._refit)

    @staticmethod
    def _refit_signals(model) -> tuple:
        """What can change the widths: another log, DBC or time form."""
        return model.modelReset, model.layoutChanged, model.dataChanged

    def _refit(self, *_args) -> None:
        # A bound method, not a lambda: a lambda holds the view alive past its widgets and crashes the exit.
        self.fit_columns()

    @staticmethod
    def _change_signals(model) -> tuple:
        """The signals after which a row may say something else."""
        return (model.modelReset, model.layoutChanged, model.dataChanged, model.rowsInserted, model.rowsRemoved,
                model.rowsMoved)

    # -- painting ------------------------------------------------------------------

    def _drop_records(self, *_args) -> None:
        self._records.clear()
        self.viewport().update()

    def changeEvent(self, event) -> None:
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange, QEvent.Type.PaletteChange):
            self._records.clear()
        super().changeEvent(event)

    def _record(self, row: int) -> RowRecord:
        record = self._records.get(row)
        if record is None:
            record = self._records[row] = self.model().row_record(row)
            screen = self.viewport().height() // max(self.verticalHeader().defaultSectionSize(), 1) + 2
            while len(self._records) > 2 * screen:
                self._records.popitem(last=False)
        else:
            self._records.move_to_end(row)
        return record

    def paintEvent(self, event) -> None:
        """Draw the rows on screen from their records: asking the model cell by cell, as QTableView does, took three
        times as long. Selection, hit testing, keyboard and the header stay QTableView's."""
        model = self.model()
        if model is None or not model.rowCount():
            return
        area = event.rect()
        first = self.rowAt(area.top())
        if first < 0:
            return
        last = self.rowAt(area.bottom())
        last = model.rowCount() - 1 if last < 0 else last
        header = self.horizontalHeader()
        columns = []  # (logical column, x, width)
        for visual in range(header.count()):
            column = header.logicalIndex(visual)
            if not self.isColumnHidden(column):
                columns.append((column, self.columnViewportPosition(column), self.columnWidth(column)))
        columns = [(column, x, width) for column, x, width in columns if x <= area.right() and x + width > area.left()]
        theme = app_theme.current_theme()
        plain, muted = QColor(theme.text), QColor(theme.muted_strong)
        selected_back, alternate = QColor(theme.accent_soft), QColor(theme.alternate)
        font, mono = self.font(), model.mono_font()
        metrics, mono_metrics = QFontMetrics(font), QFontMetrics(mono)
        selection = self.selectionModel()
        left, total = -self.horizontalOffset(), header.length()
        alternating = self.alternatingRowColors()
        painter = QPainter(self.viewport())
        for row in range(first, last + 1):
            top, height = self.rowViewportPosition(row), self.rowHeight(row)
            record = self._record(row)
            selected = selection.isRowSelected(row, QModelIndex())
            back = selected_back if selected else record.background
            if back is None and alternating and row & 1:
                back = alternate
            if back is not None:
                painter.fillRect(left, top, total, height, back)
            # One baseline for both fonts, so a mono number sits level with the names beside it.
            baseline = top + (height + metrics.ascent() - metrics.descent()) // 2
            color = plain if selected or record.color is None else record.color
            for column, x, width in columns:
                text = record.texts[column]
                if column == NAME_COLUMN and record.signal:
                    painter.setFont(font)
                    painter.setPen(plain if selected else muted)
                    room = width - CHILD_INDENT - 2 * CELL_MARGIN
                    painter.drawText(x + CHILD_INDENT + CELL_MARGIN, baseline,
                                     metrics.elidedText(text, Qt.TextElideMode.ElideRight, room))
                elif text:
                    fixed = column in record.mono
                    painter.setFont(mono if fixed else font)
                    painter.setPen(color)
                    if column == DATA_COLUMN and record.changed:
                        self._paint_changed_bytes(painter, record, x, top, width, height, baseline, mono_metrics
                                                  if fixed else metrics, theme)
                    else:
                        self._paint_text(painter, column, text, x, width, baseline,
                                         mono_metrics if fixed else metrics)
                if column == 0:
                    if record.expanded is not None:
                        self._paint_arrow(painter, x, top, height, record.expanded, theme)
                    if record.reference:
                        size = max(height - 6, 8)
                        app_theme.icon("reference").paint(
                            painter, QRect(x + ARROW_WIDTH, top + (height - size) // 2, size, size))
        current = self.currentIndex()
        if self.hasFocus() and current.isValid() and first <= current.row() <= last:
            painter.setPen(QColor(theme.accent))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(left, self.rowViewportPosition(current.row()), total - 1,
                             self.rowHeight(current.row()) - 1)
        painter.end()

    def currentChanged(self, current, previous) -> None:
        super().currentChanged(current, previous)
        # Qt repaints the two current cells only; the focus frame runs round the whole row.
        for index in (previous, current):
            if index.isValid():
                row = index.row()
                self.viewport().update(0, self.rowViewportPosition(row), self.viewport().width(), self.rowHeight(row))

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)
        self.viewport().update()

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        self.viewport().update()

    @staticmethod
    def _paint_text(painter, column: int, text: str, x: int, width: int, baseline: int, metrics) -> None:
        room = width - 2 * CELL_MARGIN
        advance = metrics.horizontalAdvance(text)
        alignment = column_alignment(column)
        if advance > room:
            text = metrics.elidedText(text, Qt.TextElideMode.ElideRight, room)
            left = x + CELL_MARGIN
        elif alignment & int(Qt.AlignmentFlag.AlignRight):
            left = x + width - CELL_MARGIN - advance
        elif alignment & int(Qt.AlignmentFlag.AlignHCenter):
            left = x + (width - advance) // 2
        else:
            left = x + CELL_MARGIN
        painter.drawText(left, baseline, text)

    @staticmethod
    def _paint_changed_bytes(painter, record: RowRecord, x: int, top: int, width: int, height: int,
                             baseline: int, metrics, theme) -> None:
        """The data byte by byte, the ones that differ from the reference frame's on a highlight."""
        gap = metrics.horizontalAdvance(" ")
        position = x + CELL_MARGIN
        pen = painter.pen()
        painter.save()
        painter.setClipRect(x, top, width, height)
        changed = set(record.changed)
        for number, token in enumerate(record.texts[DATA_COLUMN].split(" ")):
            advance = metrics.horizontalAdvance(token)
            if number in changed:
                painter.fillRect(position - 1, top + 2, advance + 2, height - 4, QColor(theme.diff_bg))
                painter.setPen(QColor(theme.text))  # a highlighted byte is read on the highlight
            else:
                painter.setPen(pen)
            painter.drawText(position, baseline, token)
            position += advance + gap
        painter.restore()

    @staticmethod
    def _paint_arrow(painter, x: int, top: int, height: int, expanded: bool, theme) -> None:
        centre_x, centre_y = x + ARROW_WIDTH / 2, top + height / 2
        points = ((-4, -2), (4, -2), (0, 3)) if expanded else ((-2, -4), (3, 0), (-2, 4))
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(theme.chevron))
        painter.drawPolygon(QPolygonF([QPointF(centre_x + dx, centre_y + dy) for dx, dy in points]))
        painter.restore()


    def _arrow_hit(self, point) -> bool:
        index = self.indexAt(point)
        return (index.isValid() and index.column() == 0 and index.data(EXPAND_ROLE) is not None
                and point.x() - self.columnViewportPosition(0) < ARROW_WIDTH)

    def viewportEvent(self, event) -> bool:
        if event.type() == QEvent.Type.ToolTip and self.arrow_tip and self._arrow_hit(event.pos()):
            QToolTip.showText(event.globalPos(), self.arrow_tip, self.viewport())
            return True
        return super().viewportEvent(event)

    def mousePressEvent(self, event) -> None:
        self._drag_press = None
        if event.button() == Qt.MouseButton.LeftButton and self._arrow_hit(event.position().toPoint()):
            index = self.indexAt(event.position().toPoint())
            self.model().toggle(self.model().locate(index)[0])
            self.setFocus()
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and not event.modifiers() and self._on_selected_row(event):
            # A press on a selected row may start a drag of the selection, so the selection is left
            # alone until the mouse moves (a drag) or is released (a plain click). A press on any other
            # row keeps selecting, so dragging across a long trace still drag-selects.
            self._drag_press = QMouseEvent(event)
            event.accept()
            return
        super().mousePressEvent(event)

    def _on_selected_row(self, event) -> bool:
        index = self.indexAt(event.position().toPoint())
        selection = self.selectionModel()
        return index.isValid() and selection is not None and selection.isRowSelected(index.row())

    def mouseMoveEvent(self, event) -> None:
        press = self._drag_press
        if press is not None and event.buttons() & Qt.MouseButton.LeftButton:
            if (event.position().toPoint() - press.position().toPoint()).manhattanLength() \
                    >= QApplication.startDragDistance():
                self._drag_press = None
                mime = self.model().drag_mime(self.selected_rows())
                if mime is not None:
                    self._start_drag(mime)
                else:
                    super().mousePressEvent(press)  # nothing to drag (markers only): select as a click would
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        press, self._drag_press = self._drag_press, None
        if press is not None:
            # No drag happened: it was a click on a selected row after all.
            super().mousePressEvent(press)
        super().mouseReleaseEvent(event)

    def _start_drag(self, mime) -> None:
        """Drag ``mime`` out of the trace (its own method so a test can watch it)."""
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.exec(Qt.DropAction.CopyAction)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            super().mouseDoubleClickEvent(event)
            return
        if not self._arrow_hit(event.position().toPoint()):  # a click on the arrow was a toggle already
            index = self.indexAt(event.position().toPoint())
            if index.isValid() and self.model().marker_at(index) is None:
                position, child = self.model().locate(index)
                if child >= 0 and self.activates_signals:
                    self.signal_activated.emit(index)
                else:
                    self.model().toggle(position)
        event.accept()

    def event(self, event) -> bool:
        """Esc drops the reference frame while there is one, even where a window shortcut (Stop) also uses it."""
        if (event.type() == QEvent.Type.ShortcutOverride and event.key() == Qt.Key.Key_Escape
                and not event.modifiers() and getattr(self.model(), "reference_row", None) is not None):
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event) -> None:
        if event.matches(QKeySequence.StandardKey.Copy):
            self.copy_requested.emit()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape and not event.modifiers():
            self.reference_clear_requested.emit()
            event.accept()
            return
        model = self.model()
        index = self.currentIndex()
        if (index.isValid() and not event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
                and model.marker_at(index) is None):
            position, child = model.locate(index)
            key = event.key()
            if key == Qt.Key.Key_Right and child < 0:
                model.expand(position)
                event.accept()
                return
            if key == Qt.Key.Key_Left:
                if child >= 0:
                    self.select_frame(position)
                elif model.is_expanded(position):
                    model.collapse(position)
                event.accept()
                return
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                model.toggle(position)
                event.accept()
                return
        super().keyPressEvent(event)

    def select_frame(self, position: int) -> None:
        """Select the frame row at a top-level position and bring it into view."""
        index = self.model().top_index(position)
        self.setCurrentIndex(index)
        self.scrollTo(index)

    def _select_frame_before_removal(self, position: int, kept: int) -> None:
        """A selected signal row that is about to disappear hands the selection to its frame."""
        index = self.currentIndex()
        if index.isValid():
            current, child = self.model().locate(index)
            if current == position and child >= kept:
                # The frame is the same one the signal row stood for: the window must not
                # read this as the user choosing a row and move cursor 1.
                self.selection_is_automatic = True
                try:
                    self.setCurrentIndex(self.model().top_index(position))
                finally:
                    self.selection_is_automatic = False


def build_trace_view(model) -> TraceView:
    """CANoe-style trace: one row per frame, expandable into its decoded signals.

    A table, not a tree: only the rows on screen are ever asked for, so a trace of millions of frames
    builds as fast as a short one.
    """
    trace = TraceView()
    trace.setObjectName("traceView")
    trace.setModel(model)
    trace.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    trace.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
    trace.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    trace.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerItem)
    trace.setAlternatingRowColors(True)
    trace.setWordWrap(False)
    trace.setShowGrid(False)
    trace.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    vertical = trace.verticalHeader()
    vertical.hide()
    vertical.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)  # millions of rows: never measure them
    vertical.setMinimumSectionSize(1)
    vertical.setDefaultSectionSize(app_theme.row_height())
    header = trace.horizontalHeader()
    # The data column takes the width that is left; the Source column, when shown, sits after it.
    header.setStretchLastSection(False)
    header.setHighlightSections(False)
    trace._fitting = True  # these are the starting widths, not the user's
    for column, width in enumerate((112, 40, 80, 120, 36, 72, 40, 180, 140)):
        header.resizeSection(column, width)
    trace.setColumnHidden(SOURCE_COLUMN, True)
    trace._fitting = False
    return trace


def build_statistics_table() -> QTableWidget:
    table = QTableWidget(0, len(STATISTICS_COLUMNS))
    table.verticalHeader().hide()
    compact_rows(table)
    table.setProperty("textColumns", [1, 2])  # ID and Name
    table.setProperty("monoColumns", [1])
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSortingEnabled(True)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    return table


class ChannelStatisticsPanel(QWidget):
    """The Channels tab of Statistics: one row per channel and a button for the bitrates behind the load."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        top.setContentsMargins(6, 4, 6, 0)
        self.hint = QLabel()
        self.hint.setObjectName("hintLabel")
        self.hint.setWordWrap(True)
        self.bitrates_button = QPushButton()
        top.addWidget(self.hint, 1)
        top.addWidget(self.bitrates_button)
        layout.addLayout(top)
        self.table = QTableWidget(0, len(CHANNEL_STATISTICS_COLUMNS))
        self.table.verticalHeader().hide()
        compact_rows(self.table)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSortingEnabled(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.sortByColumn(0, Qt.SortOrder.AscendingOrder)  # the channels in order until a header is clicked
        layout.addWidget(self.table)

    def update_language(self, tr) -> None:
        self.hint.setText(tr("Every frame of the log on screen counts; the trace filter does not apply."))
        self.bitrates_button.setText(tr("Bitrates…"))
        self.table.setHorizontalHeaderLabels([tr(column) for column in CHANNEL_STATISTICS_COLUMNS])
        for column in LOAD_COLUMNS:
            self.table.horizontalHeaderItem(column).setToolTip(tr(LOAD_TIP))


def format_bitrate(bitrate) -> str:
    """``500 kbit/s`` or ``500 / 2000 kbit/s`` (nominal / data); empty without a bitrate."""
    if bitrate is None:
        return ""
    data = "" if bitrate.data is None else f" / {bitrate.data / 1000:g}"
    return f"{bitrate.nominal / 1000:g}{data} kbit/s"


@dataclass
class _Filled:
    """What :func:`_fill_table` last wrote into a table, kept on the table itself."""

    keys: list  # one per row of data, in the order given (the table may be sorted differently)
    cells: list[list[QTableWidgetItem]]
    shown: list[list[tuple]]  # (type, value, tooltip) of each cell
    widest: list[int]  # per column, the widest text the column was sized for


def _shown(value, tip: str = "") -> tuple:
    if isinstance(value, float):
        value = round(value, 3)
    elif not isinstance(value, int):
        value = "" if value is None else str(value)
    return type(value), value, tip


def _style_columns(table: QTableWidget) -> None:
    """Numbers to the right in the mono font, text to the left; the headers follow their column."""
    text, mono = table.property("textColumns") or [], table.property("monoColumns") or []
    font = app_theme.mono_font()
    right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
    for column in range(table.columnCount()):
        number = column not in text
        header = table.horizontalHeaderItem(column)
        if header is not None and number:
            header.setTextAlignment(right)
        for row in range(table.rowCount()):
            cell = table.item(row, column)
            if number:
                cell.setTextAlignment(right)
            if number or column in mono:
                cell.setFont(font)


def _write(cell: QTableWidgetItem, shown: tuple) -> None:
    kind, value, tip = shown
    if kind is str:
        cell.setText(value)
    else:
        cell.setData(Qt.ItemDataRole.DisplayRole, value)
    cell.setToolTip(tip)


def _fill_table(table: QTableWidget, keys: list, rows: list[list[tuple]]) -> None:
    """Show ``rows`` (of :func:`_shown` values, one list per key). The same keys as last time keep their cells and only
    the values that changed are written, so the sort, the selection and the scroll position stay; other keys build the
    table anew and size its columns."""
    filled: _Filled | None = getattr(table, "_filled", None)
    table._filled = None  # a fill that fails half way is done over
    if filled is not None and filled.keys == keys and table.rowCount() == len(keys):
        _update_table(table, filled, rows)
    else:
        filled = _build_table(table, keys, rows)
    table._filled = filled


def _text_width(metrics: QFontMetrics, shown: tuple) -> int:
    return metrics.horizontalAdvance(str(shown[1]))


def _build_table(table: QTableWidget, keys: list, rows: list[list[tuple]]) -> _Filled:
    table.setSortingEnabled(False)
    table.setRowCount(len(rows))
    cells = []
    for row, values in enumerate(rows):
        cells.append([])
        for column, shown in enumerate(values):
            cell = QTableWidgetItem()
            _write(cell, shown)
            table.setItem(row, column, cell)
            cells[row].append(cell)
    _style_columns(table)  # before the sort moves the rows
    table.setSortingEnabled(True)
    table.resizeColumnsToContents()
    metrics = table.fontMetrics()
    widest = [max((_text_width(metrics, values[column]) for values in rows), default=0)
              for column in range(table.columnCount())]
    return _Filled(keys, cells, rows, widest)


def _update_table(table: QTableWidget, filled: _Filled, rows: list[list[tuple]]) -> None:
    changed = [(row, column) for row, values in enumerate(rows) for column, shown in enumerate(values)
               if shown != filled.shown[row][column]]
    if not changed:
        return
    metrics = table.fontMetrics()
    outgrown = set()  # columns where a new value is wider than any the column was sized for
    table.setSortingEnabled(False)
    for row, column in changed:
        _write(filled.cells[row][column], rows[row][column])
        width = _text_width(metrics, rows[row][column])
        if width > filled.widest[column]:
            filled.widest[column] = width
            outgrown.add(column)
    table.setSortingEnabled(True)  # sorts again by the header's column
    for column in sorted(outgrown):
        table.resizeColumnToContents(column)
    filled.shown = rows


def fill_channel_statistics(table: QTableWidget, rows, tr) -> None:
    cells = []
    for item in rows:
        values = (item.channel, item.frames, item.rate_avg, item.rate_max, item.error_frames, item.remote_frames,
                  item.fd_frames, item.brs_frames, item.first_s, item.last_s, format_bitrate(item.bitrate),
                  item.load_avg, item.load_max)
        row = []
        for column, value in enumerate(values):
            tip = ""
            if column in LOAD_COLUMNS and value is None and item.note:
                tip = tr(item.note) if item.note in CHANNEL_NOTES else item.note
            if column == 10 and item.bitrate is not None:
                tip = item.bitrate.origin
            row.append(_shown(value, tip))
        cells.append(row)
    _fill_table(table, [item.channel for item in rows], cells)


def build_info_view() -> QPlainTextEdit:
    info = QPlainTextEdit()
    info.setReadOnly(True)
    return info


def fill_statistics(table: QTableWidget, stats) -> None:
    from can_toolbox.canlog.view import format_key

    rows = [[_shown(value) for value in (item.channel, format_key(item.key), item.name, item.count, item.first_s,
                                         item.cycle_min_ms, item.cycle_avg_ms, item.cycle_max_ms)] for item in stats]
    _fill_table(table, [(item.channel, item.key) for item in stats], rows)


class _FilterScroll(QScrollArea):
    """Tells its filter bar how much room there is."""

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.widget().fit(self.viewport().width())


def wrap_filter_bar(bar: FilterBar) -> QScrollArea:
    """Keep the filter row one line: what does not fit goes into its "more" menu, and only then it scrolls."""
    area = _FilterScroll()
    area.setObjectName("filterScroll")
    area.setWidget(bar)
    area.setWidgetResizable(True)
    area.setFrameShape(QScrollArea.Shape.NoFrame)
    area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    area.setFixedHeight(bar.sizeHint().height() + 12)
    return area


class TokenCompleter(QCompleter):
    """Completes the last term of a search; what was typed before it stays."""

    def splitPath(self, path: str) -> list[str]:
        return [_LAST_TERM.search(path).group(0)]

    def pathFromIndex(self, index) -> str:
        field = self.widget()
        before = _LAST_TERM.sub("", field.text()) if isinstance(field, QLineEdit) else ""
        return before + super().pathFromIndex(index)


class FilterBar(QWidget):
    """The trace's one search field, its Show menu and the display modes; owns no log state.

    The field holds either a frame query or a signal condition (`canlog.search` decides). In **Filter**
    mode Enter applies it to the trace; in **Find** mode Enter and ◀ ▶ step through the matches instead.
    """

    filter_changed = Signal()
    condition_changed = Signal()
    mode_changed = Signal()
    time_mode_changed = Signal()
    find_requested = Signal(bool)
    follow_toggled = Signal(bool)
    error_changed = Signal()  # the field was marked invalid, or the mark was taken off

    def __init__(self, binder: TextBinder, parent: QWidget | None = None, *,
                 settings: QSettings | None = None) -> None:
        super().__init__(parent)
        self._binder = binder
        self._settings = settings
        self._last_query = None  # the last frame query that parsed, kept while a new regex is invalid
        self._condition_error: str | None = None
        self._field_error = ""  # what the search field is marked with
        self._enabled = True
        self._applied = ""  # the text last submitted: what filters the trace, whatever is typed since
        self._channels: list[int] = []
        self._sources: list[tuple[int, str]] = []
        self._source_keys: dict[int, str] = {}  # key (the log's path) of each source index, so a pick survives
        self._channel = 0
        self._source: int | None = None
        self._direction = "all"
        self._errors = True

        self.kind_label = QLabel()
        self.kind_label.setObjectName("hintLabel")
        # One find bar like a code editor's: Match case, Whole word and Regular expression inside the field.
        self.search_input = FindField(binder, clearable=True)
        self.search_input.setMinimumWidth(SEARCH_WIDTHS[1])
        self.search_input.setMaximumWidth(420)
        self.regex_button = self.search_input.regex_button
        self.case_button = self.search_input.match_case_button
        self.word_button = self.search_input.whole_word_button
        if settings is not None:
            self.regex_button.setChecked(settings.value(TRACE_REGEX_KEY, False, type=bool))
            self.case_button.setChecked(settings.value(TRACE_CASE_KEY, False, type=bool))
            self.word_button.setChecked(settings.value(TRACE_WORD_KEY, False, type=bool))
        self.filter_button = _ChoiceButton()
        self.filter_button.setObjectName("compactButton")
        self.filter_button.setCheckable(True)
        self.filter_button.setMinimumWidth(58)
        self.filter_button.setChecked(True if settings is None else settings.value(TRACE_FILTER_KEY, True, type=bool))
        self.find_button = _ChoiceButton()
        self.find_button.setObjectName("compactButton")
        self.find_button.setCheckable(True)
        self.find_button.setMinimumWidth(48)
        self.find_button.setChecked(not self.filter_button.isChecked())
        self._words = QStringListModel(self)
        self.completer = TokenCompleter(self._words, self)
        self.completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.search_input.setCompleter(self.completer)
        self._history = QStringListModel(self)
        self.history_completer = QCompleter(self._history, self)
        self.history_completer.setCompletionMode(QCompleter.CompletionMode.UnfilteredPopupCompletion)
        self.history_completer.setWidget(self.search_input)
        self.history_completer.activated[str].connect(self.search_input.setText)
        self._history.setStringList(self.history())
        self.search_input.installEventFilter(self)
        self.find_prev_button = QPushButton("◀")
        self.find_next_button = QPushButton("▶")
        for button in (self.find_prev_button, self.find_next_button):
            button.setObjectName("compactButton")
            button.setFixedWidth(30)
        self.filters_button = QToolButton()
        self.filters_button.setObjectName("filterMenuButton")
        self.filters_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.filters_menu = QMenu(self.filters_button)
        self.filters_button.setMenu(self.filters_menu)
        self._focus_later: QWidget | None = None  # the control that had the focus when the bar was disabled
        self.mode_input = NoWheelComboBox()
        self.mode_input.setSizeAdjustPolicy(NoWheelComboBox.SizeAdjustPolicy.AdjustToContents)
        self.mode_input.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)  # its longest text, never cut
        self.mode_input.addItem("Chronological", "chronological")
        self.mode_input.addItem("Fixed position", "fixed")
        # Fixed position is the CANoe default: one row per message, however long the log.
        self.mode_input.setCurrentIndex(1)
        self.time_input = NoWheelComboBox()
        self.time_input.setSizeAdjustPolicy(NoWheelComboBox.SizeAdjustPolicy.AdjustToContents)
        self.time_input.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)  # its longest text, never cut
        self.time_input.addItem("Relative", "relative")
        self.time_input.addItem("Absolute", "absolute")
        self.time_input.addItem("Δt to reference", "reference")
        self.set_reference_available(False)
        # While an online measurement runs: keep the newest frame in view (shown only then).
        self.follow_button = QPushButton()
        self.follow_button.setObjectName("compactButton")
        self.follow_button.setCheckable(True)
        self.follow_button.setMinimumWidth(58)
        self.follow_button.setVisible(False)
        self._follow_available = False
        # The controls a narrow row has no room for: the search, its mode and the trace mode always stay.
        self.more_action = QAction(self)
        self.more_action.setProperty("iconName", "overflow")
        self.more_action.setIcon(app_theme.icon("overflow"))
        self.more_menu = QMenu(self)
        self.more_menu.aboutToShow.connect(self._fill_more_menu)
        self.more_action.setMenu(self.more_menu)
        self.more_button = QToolButton()
        self.more_button.setObjectName("filterMoreButton")
        self.more_button.setDefaultAction(self.more_action)
        self.more_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.more_button.setVisible(False)
        self._time_menu = QMenu(self.more_menu)
        self._hidden_steps = 0  # how many of _steps() are in the menu
        self._room: int | None = None

        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 3, 6, 3)
        layout.setSpacing(5)
        layout.addWidget(self.kind_label)
        layout.addWidget(self.search_input, 100)  # grows to its maximum before the stretch takes the rest
        layout.addWidget(self.filter_button)
        layout.addWidget(self.find_button)
        layout.addWidget(self.find_prev_button)
        layout.addWidget(self.find_next_button)
        layout.addSpacing(8)
        layout.addWidget(self.filters_button)
        layout.addSpacing(8)
        for key, widget in (("Mode", self.mode_input), ("Time", self.time_input)):
            binder.bind(widget.setAccessibleName, key)
            binder.bind(widget.setToolTip, key)
            layout.addWidget(widget)
        layout.addWidget(self.follow_button)
        layout.addStretch(1)
        layout.addWidget(self.more_button)

        self.search_input.returnPressed.connect(self._submit)
        self.search_input.textChanged.connect(self._text_changed)
        self.regex_button.toggled.connect(self._regex_toggled)
        self.case_button.toggled.connect(partial(self._option_toggled, TRACE_CASE_KEY))
        self.word_button.toggled.connect(partial(self._option_toggled, TRACE_WORD_KEY))
        self.filter_button.toggled.connect(self._filter_toggled)
        self.find_button.toggled.connect(lambda on: self.filter_button.setChecked(not on))
        self.find_next_button.clicked.connect(partial(self.find_requested.emit, True))
        self.find_prev_button.clicked.connect(partial(self.find_requested.emit, False))
        self.mode_input.currentIndexChanged.connect(self.mode_changed)
        self.time_input.currentIndexChanged.connect(self.time_mode_changed)
        self.follow_button.toggled.connect(self.follow_toggled)
        self.update_language()
        self._level_heights()

    def _level_heights(self) -> None:
        """One height for the whole bar: the search field's."""
        height = self.search_input.sizeHint().height()
        for widget in (self.filter_button, self.find_button, self.find_prev_button, self.find_next_button,
                       self.filters_button, self.mode_input, self.time_input, self.follow_button, self.more_button):
            widget.setFixedHeight(height)

    # -- a narrow row --------------------------------------------------------------

    def _steps(self) -> tuple:
        """What moves into the menu, first to go first. A Show button with filters on is the last to go."""
        show, how = (self.filters_button,), (self.filter_button, self.find_button)
        return ((self.time_input,), (self.find_prev_button, self.find_next_button), (self.follow_button,),
                *((how, show) if self.filters_button.property("active") else (show, how)))

    def _show_steps(self, hidden: int) -> None:
        for number, widgets in enumerate(self._steps()):
            for widget in widgets:
                available = widget is not self.follow_button or self._follow_available
                widget.setVisible(available and number >= hidden)
        self.more_button.setVisible(hidden > 0)
        self._hidden_steps = hidden

    def _too_wide(self) -> bool:
        self.layout().invalidate()
        return self.layout().minimumSize().width() > self._room

    def fit(self, room: int | None = None) -> None:
        """Show as many controls as ``room`` pixels hold (the last room given, without one)."""
        if room is not None:
            self._room = room
        if self._room is None:
            return
        self.search_input.setMinimumWidth(SEARCH_WIDTHS[1])
        self._show_steps(self._hidden_steps)
        while self._too_wide() and self._hidden_steps < len(self._steps()):
            self._show_steps(self._hidden_steps + 1)
        while self._hidden_steps:  # more room: bring back what fits again
            self._show_steps(self._hidden_steps - 1)
            if self._too_wide():
                self._show_steps(self._hidden_steps + 1)
                break
        if self._too_wide():
            self.search_input.setMinimumWidth(SEARCH_WIDTHS[0])

    def _fill_more_menu(self) -> None:
        """The hidden controls as menu items, in the order the row shows them."""
        tr = self._binder.tr
        menu = self.more_menu
        menu.clear()

        def item(text: str, on: bool | None, enabled: bool, run) -> None:
            action = menu.addAction(text)
            if on is not None:
                action.setCheckable(True)
                action.setChecked(on)
            action.setEnabled(enabled)
            action.triggered.connect(run)

        if self.filter_button.isHidden():
            for button in (self.filter_button, self.find_button):
                item(button.text(), button.isChecked(), button.isEnabled(), lambda _on, b=button: b.setChecked(True))
        if self.find_next_button.isHidden():
            for text, button in (("Find Previous", self.find_prev_button), ("Find Next", self.find_next_button)):
                item(tr(text), None, button.isEnabled(), lambda _on, b=button: b.click())
        if self._follow_available and self.follow_button.isHidden():
            item(self.follow_button.text(), self.follow_button.isChecked(), True, self.follow_button.setChecked)
        if self.filters_button.isHidden():
            self.filters_menu.setTitle(self.filters_button.text())
            self.filters_menu.setEnabled(self.filters_button.isEnabled())
            menu.addMenu(self.filters_menu)
        if self.time_input.isHidden():
            times = self._time_menu
            times.clear()
            times.setTitle(tr("Time"))
            times.setEnabled(self.time_input.isEnabled())
            for index in range(self.time_input.count()):
                action = times.addAction(self.time_input.itemText(index))
                action.setCheckable(True)
                action.setChecked(index == self.time_input.currentIndex())
                action.setEnabled(self.time_input.model().item(index).isEnabled())
                action.triggered.connect(lambda _on, i=index: self.time_input.setCurrentIndex(i))
            menu.addMenu(times)

    def set_follow_available(self, available: bool) -> None:
        """Follow is offered only while a measurement runs."""
        self._follow_available = available
        self._show_steps(self._hidden_steps)
        self.fit()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        # The theme's style sheet changes the field's height after the bar was built.
        if event.type() == QEvent.Type.StyleChange and hasattr(self, "more_button"):
            self._level_heights()
            self.fit()

    # -- the search text -------------------------------------------------------------

    def search(self) -> str:
        return self.search_input.text()

    def kind(self) -> str:
        """``"none"``, ``"frames"`` or ``"condition"``: what the text means with the ``.*`` toggle as set."""
        from can_toolbox.canlog.search import classify

        return classify(self.search_input.text(), regex=self.regex_button.isChecked())

    def filters_on(self) -> bool:
        return self.filter_button.isChecked()

    def _applied_kind(self) -> str:
        from can_toolbox.canlog.search import classify

        return classify(self._applied, regex=self.regex_button.isChecked())

    def frame_text(self) -> str:
        """The frame query the trace is filtered by ("" while the applied text is a condition or Filter is off).

        Text typed but not yet submitted with Enter does not count: the trace never carries a half-typed query.
        """
        return self._applied if self.filters_on() and self._applied_kind() == "frames" else ""

    def condition_text(self) -> str:
        """The signal condition the trace is filtered by ("" while the applied text is a query or Filter is off)."""
        return self._applied if self.filters_on() and self._applied_kind() == "condition" else ""

    def set_search(self, text: str, regex: bool | None = None) -> None:
        """Type ``text`` and apply it as Enter would (the window's tests and the workspace use this)."""
        if regex is not None:
            self.regex_button.setChecked(regex)
        self.search_input.setText(text)
        self._submit()

    def set_query(self, text: str, keep_options: bool = False) -> None:
        """Filter by the frame query ``text`` in one pass, leaving the saved toggle preferences alone.

        The toggles are cleared (a query from a menu means what it says) unless ``keep_options``: refining the
        applied text keeps Match case and Whole word, which are part of what that text means.
        """
        keep = (self.case_button.isChecked(), self.word_button.isChecked()) if keep_options else (False, False)
        for widget, apply in ((self.search_input, lambda: self.search_input.setText(text)),
                              (self.regex_button, lambda: self.regex_button.setChecked(False)),
                              (self.case_button, lambda: self.case_button.setChecked(keep[0])),
                              (self.word_button, lambda: self.word_button.setChecked(keep[1]))):
            widget.blockSignals(True)
            apply()
            widget.blockSignals(False)
        self._update_kind()
        self._show_errors()
        if self.filters_on():
            self._submit()
        else:
            self._remember_search()
            self.set_filter_mode()

    def set_words(self, words) -> None:
        """The names the search field suggests."""
        words = list(words)
        if words != self._words.stringList():
            self._words.setStringList(words)

    def history(self) -> list[str]:
        """The last searches submitted, newest first."""
        if self._settings is None:
            return []
        try:
            stored = json.loads(self._settings.value(SEARCH_HISTORY_KEY, "[]", type=str))
            return [str(text) for text in stored][:SEARCH_HISTORY_LIMIT]
        except (ValueError, TypeError):
            return []

    def _remember_search(self) -> None:
        text = self.search_input.text().strip()
        if not text or self._settings is None:
            return
        recent = [text] + [other for other in self.history() if other != text]
        self._settings.setValue(SEARCH_HISTORY_KEY, json.dumps(recent[:SEARCH_HISTORY_LIMIT]))
        self._history.setStringList(recent[:SEARCH_HISTORY_LIMIT])

    def eventFilter(self, watched, event) -> bool:
        # The empty field offers the history: on Down, or a click.
        if watched is self.search_input and not self.search_input.text() and self._history.rowCount() and (
                event.type() == QEvent.Type.MouseButtonPress
                or (event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Down)):
            self.history_completer.complete()
        return super().eventFilter(watched, event)

    def set_filter_mode(self) -> None:
        self.filter_button.setChecked(True)

    def _submit(self) -> None:
        self._remember_search()
        if self.filters_on():
            self._emit_filters()
        else:
            self.find_requested.emit(True)

    def _emit_filters(self) -> None:
        self._applied = self.search_input.text()
        self.filter_changed.emit()
        self.condition_changed.emit()

    def _text_changed(self, text: str) -> None:
        self._update_kind()
        self._show_errors()
        if not text and self.filters_on():
            self._emit_filters()

    def _regex_toggled(self, checked: bool) -> None:
        if self._settings is not None:
            self._settings.setValue(TRACE_REGEX_KEY, checked)
        self._update_kind()
        self._show_errors()
        if self.filters_on() and self.search_input.text().strip():
            self._emit_filters()

    def _option_toggled(self, key: str, checked: bool) -> None:
        """Match case and Whole word: kept as a preference, and a filtering bar applies them at once."""
        if self._settings is not None:
            self._settings.setValue(key, checked)
        if self.filters_on() and self.search_input.text().strip():
            self._emit_filters()

    def _filter_toggled(self, checked: bool) -> None:
        self.find_button.setChecked(not checked)
        self._enable_steps()
        if self._settings is not None:
            self._settings.setValue(TRACE_FILTER_KEY, checked)
        if self.search_input.text().strip():
            self._emit_filters()

    def _update_kind(self) -> None:
        tr = self._binder.tr
        kind = self.kind()
        self.kind_label.setText({"frames": "ID", "condition": "ƒ"}.get(kind, ""))
        tip = {"frames": "Searching frames by ID, range, message or signal name",
               "condition": "Searching by a condition on signal values"}.get(kind)
        self.kind_label.setToolTip(tr(tip) if tip else "")
        self.kind_label.setVisible(kind != "none")

    def _regex_error(self) -> str | None:
        """Why the text is not a valid regular expression, or ``None`` (also with regex off)."""
        if not self.regex_button.isChecked():
            return None
        text = self.search_input.text().strip()
        try:
            # What a search compiles: Whole word wraps the pattern, which a global flag such as (?i) cannot survive.
            re.compile(rf"(?<!\w)(?:{text})(?!\w)" if self.word_button.isChecked() else text)
        except re.error as error:
            return str(error)
        return None

    def _show_errors(self) -> str | None:
        error = self._regex_error()
        shown = error or self._condition_error or ""
        mark_invalid(self.search_input, shown or None)
        if shown != self._field_error:
            self._field_error = shown
            self.error_changed.emit()
        return error

    def field_error(self) -> str:
        """Why the text in the search field cannot be used (``""`` when it can)."""
        return self._field_error

    def clear_search(self) -> None:
        """Take the search, a query or a condition, off the Trace."""
        self.search_input.setText("")  # an emptied field applies itself while Filter is on
        if self._applied:
            self._emit_filters()

    def clear_filters(self) -> None:
        """Every restriction off in one pass: the search (in Find mode it restricts nothing and stays) and the
        Show menu."""
        self._channel, self._source, self._direction, self._errors = 0, None, "all", True
        self._rebuild_menu()
        if self.filters_on():
            self.search_input.blockSignals(True)
            self.search_input.setText("")
            self.search_input.blockSignals(False)
            self._update_kind()
            self._show_errors()
            self._emit_filters()
        else:
            self.filter_changed.emit()

    def set_condition_error(self, message: str | None) -> None:
        """The signal condition controller reports why the condition cannot be used; ``None`` clears it."""
        self._condition_error = message
        self._show_errors()

    def current_filter(self):
        """The filter the controls describe; an invalid regex keeps the previous frame query."""
        from can_toolbox.canlog.view import FrameFilter, FrameQuery, QueryError

        text = self.frame_text()
        if not text:
            self._last_query = FrameQuery()
        else:
            try:
                self._last_query = FrameQuery.parse(text, regex=self.regex_button.isChecked(),
                                                    match_case=self.case_button.isChecked(),
                                                    whole_word=self.word_button.isChecked())
            except QueryError:
                if self._last_query is None:
                    self._last_query = FrameQuery()
        return FrameFilter(
            query=self._last_query,
            channels=frozenset({self._channel}) if self._channel else frozenset(),
            sources=frozenset() if self._source is None else frozenset({self._source}),
            direction=self._direction,
            include_errors=self._errors,
        )

    # -- the Filters menu --------------------------------------------------------------

    def channel(self) -> int:
        return self._channel

    def direction(self) -> str:
        return self._direction

    def errors(self) -> bool:
        return self._errors

    def source(self) -> int | None:
        return self._source

    def has_sources(self) -> bool:
        return len(self._sources) >= 2

    def set_channel(self, channel: int) -> None:
        self._set_filter("_channel", int(channel))

    def set_direction(self, direction: str) -> None:
        self._set_filter("_direction", direction)

    def set_errors(self, errors: bool) -> None:
        self._set_filter("_errors", bool(errors))

    def set_source(self, source: int | None) -> None:
        self._set_filter("_source", source)

    def _set_filter(self, name: str, value) -> None:
        if getattr(self, name) == value:
            return
        setattr(self, name, value)
        self._rebuild_menu()
        self.filter_changed.emit()

    def _rebuild_menu(self) -> None:
        tr = self._binder.tr
        menu = self.filters_menu
        menu.clear()
        sections = [("Channel", [(tr("All"), 0)] + [(f"CAN {channel}", channel) for channel in self._channels],
                     self._channel, self.set_channel)]
        if self.has_sources():
            sections.append(("Source", [(tr("All"), None)] + [(name, index) for index, name in self._sources],
                             self._source, self.set_source))
        sections.append(("Direction", [(tr("All"), "all"), (tr("Rx"), "rx"), (tr("Tx"), "tx")],
                         self._direction, self.set_direction))
        for title, items, current, setter in sections:
            add_menu_heading(menu, tr(title))
            group = QActionGroup(menu)
            group.setExclusive(True)
            for text, value in items:
                action = menu.addAction(text)
                action.setCheckable(True)
                action.setChecked(value == current)
                action.triggered.connect(partial(setter, value))
                group.addAction(action)
        menu.addSeparator()
        self.errors_action = menu.addAction(tr("Show error frames"))
        self.errors_action.setCheckable(True)
        self.errors_action.setChecked(self._errors)
        self.errors_action.toggled.connect(self.set_errors)
        changed = sum((self._channel != 0, self._source is not None, self._direction != "all", not self._errors))
        self.filters_button.setText(tr("Show") + (f" ({changed})" if changed else ""))
        self.filters_button.setProperty("active", bool(changed))
        self.filters_button.style().unpolish(self.filters_button)
        self.filters_button.style().polish(self.filters_button)
        self.fit()  # "Show (2)" is wider than "Show"

    def populate_channels(self, channels) -> None:
        self._channels = [int(channel) for channel in channels]
        if self._channel and self._channel not in self._channels:
            self._channel = 0
        self._rebuild_menu()

    def populate_sources(self, sources) -> None:
        """Offer the logs of a merged view as ``(index, name, key)``; shown only with two or more.

        The log picked before (found again by its ``key``, not its index, which changes when logs are
        closed or reordered) stays picked while it is still among them.
        """
        sources = list(sources)
        previous = self._source_keys.get(self._source)
        self._source_keys = {int(index): key for index, _name, key in sources}
        self._sources = [(int(index), name) for index, name, _key in sources]
        wanted = next((index for index, key in self._source_keys.items() if key == previous), None)
        self._source = wanted if len(sources) >= 2 else None
        self._rebuild_menu()

    # -- the rest ----------------------------------------------------------------------------

    def mode(self) -> str:
        """``"fixed"`` (one row per message at the cursor) or ``"chronological"`` (every frame)."""
        return str(self.mode_input.currentData())

    def time_mode(self) -> str:
        return str(self.time_input.currentData())

    def set_controls_enabled(self, enabled: bool) -> None:
        widgets = (self.search_input, self.regex_button, self.filter_button, self.find_button,
                   self.filters_button, self.mode_input, self.time_input, self.more_button)
        focused = self.window().focusWidget()
        if not enabled and focused in widgets:
            # Disabling the focused control would pass the focus along the row and scroll it out of place.
            self._focus_later = focused
            focused.clearFocus()
        for widget in widgets:
            widget.setEnabled(enabled)
        if enabled and self._focus_later is not None:
            if focused is None:  # nothing else was chosen meanwhile
                self._focus_later.setFocus()
            self._focus_later = None
        self._enabled = enabled
        self._enable_steps()

    def _enable_steps(self) -> None:
        """◀ ▶ belong to Find."""
        for button in (self.find_prev_button, self.find_next_button):
            button.setEnabled(self._enabled and not self.filter_button.isChecked())

    def restore_display_modes(self, mode: str, time_mode: str) -> None:
        """The workspace's trace mode and time display, applied before the log is read."""
        for combo, value in ((self.mode_input, mode), (self.time_input, time_mode)):
            index = combo.findData(value)
            if index >= 0:
                combo.setCurrentIndex(index)

    def filter_regex(self) -> bool:
        return self.regex_button.isChecked()

    def filter_case(self) -> bool:
        return self.case_button.isChecked()

    def filter_word(self) -> bool:
        return self.word_button.isChecked()

    def set_reference_available(self, available: bool) -> None:
        """Δt to reference can be chosen only while there is a reference frame."""
        item = self.time_input.model().item(self.time_input.findData("reference"))
        if item is not None:
            item.setEnabled(available)

    def restore_filters(self, text: str, channel: int, direction: str, errors: bool, regex: bool = False,
                        match_case: bool = False, whole_word: bool = False) -> None:
        """Set the search and the Filters menu without filtering; the toggles are part of what the text means.

        The toggles are set without touching the saved preferences, and the last good query is
        dropped so an invalid restored pattern cannot show the previous session's filter.
        """
        # A workspace stores a search that was applied, so Filter is on again (the preference is kept).
        widgets = (self.search_input, self.regex_button, self.case_button, self.word_button, self.filter_button,
                   self.find_button)
        for widget in widgets:
            widget.blockSignals(True)
        try:
            self.regex_button.setChecked(regex)
            self.case_button.setChecked(match_case)
            self.word_button.setChecked(whole_word)
            self.filter_button.setChecked(True)
            self.find_button.setChecked(False)
            self.search_input.setText(text)
        finally:
            for widget in widgets:
                widget.blockSignals(False)
        self._enable_steps()
        self._applied = text
        self._channel = int(channel)
        self._direction = direction if direction in ("all", "rx", "tx") else "all"
        self._errors = bool(errors)
        self._last_query = None
        self._condition_error = None
        self._update_kind()
        self._rebuild_menu()
        self._show_errors()

    def update_language(self) -> None:
        tr = self._binder.tr
        self.filter_button.setText(tr("Filter"))
        self.find_button.setText(tr("Find"))
        self.find_button.setToolTip(tr("Enter and ◀ ▶ step through the matches; the trace keeps every frame."))
        self.filter_button.setToolTip(tr("The search filters the trace."))
        self.mode_input.setItemText(0, tr("Chronological"))
        self.mode_input.setItemText(1, tr("Fixed position"))
        self.time_input.setItemText(0, tr("Relative"))
        self.time_input.setItemText(1, tr("Absolute"))
        self.time_input.setItemText(2, tr("Δt to reference"))
        self.search_input.setPlaceholderText(tr("IDs, message or signal names, or a condition: 100, 200-2FF, Engine, EngSpeed > 3000"))
        self.search_input.setAccessibleName(tr("Search"))
        self.follow_button.setText(tr("Follow"))
        self.follow_button.setToolTip(tr("Keep the newest frame in view while measuring"))
        self.more_action.setText(tr("More controls"))
        self.more_action.setToolTip(tr("More controls"))
        self.more_button.setAccessibleName(tr("More controls"))
        self._update_kind()
        self._rebuild_menu()


class SignalBrowser(QWidget):
    """Searchable catalog of decodable signals, in its own window.

    Double-click, Add, or drag a selection onto the graph or the signal panel.
    """

    plot_requested = Signal(object)
    add_selected = Signal()

    title_key = "Signal Browser"
    subtitle_key = "Pick signals from the open log and add them to the graph."

    def __init__(self, binder: TextBinder, parent: QWidget | None = None, *,
                 settings: QSettings | None = None) -> None:
        super().__init__(parent)
        self._binder = binder
        self._settings = settings
        self._catalog: list = []
        self.search_input = QLineEdit()
        self.search_input.setClearButtonEnabled(True)
        binder.bind(self.search_input.setPlaceholderText, "Search signals")
        binder.bind(self.search_input.setAccessibleName, "Search signals")
        self.channel_input = NoWheelComboBox()
        binder.bind(self.channel_input.setAccessibleName, "Channel")
        self.message_input = NoWheelComboBox()
        binder.bind(self.message_input.setAccessibleName, "Message")
        for combo in (self.channel_input, self.message_input):
            combo.setMinimumWidth(130)
        self.regex_button = regex_toggle(binder)
        self.tree = SignalTree()
        self.tree.translate = binder.tr
        self.hint_label = binder.widget(
            QLabel, "Double-click or drag a signal to plot it, or use the button on its row (Enter).")
        self.hint_label.setObjectName("hintLabel")
        self.hint_label.setWordWrap(True)
        binder.bind(lambda text: self.tree.headerItem().setText(0, text), "Signal")
        binder.bind(lambda text: self.tree.headerItem().setText(1, text), "Description")
        if settings is not None:
            self.regex_button.setChecked(settings.value(BROWSER_REGEX_KEY, False, type=bool))
            self.tree.set_description_visible("description" in self._saved_columns())
        self.add_button = binder.widget(QPushButton, "Add to Graph")

        filters = QHBoxLayout()
        filters.setSpacing(6)
        filters.addWidget(binder.widget(QLabel, "Channel"))
        filters.addWidget(self.channel_input)
        filters.addWidget(binder.widget(QLabel, "Message"))
        filters.addWidget(self.message_input, 1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)
        search = QHBoxLayout()
        search.setSpacing(6)
        search.addWidget(self.search_input, 1)
        search.addWidget(self.regex_button)
        layout.addLayout(search)
        layout.addLayout(filters)
        layout.addWidget(self.tree, 1)
        layout.addWidget(self.hint_label)
        layout.addWidget(self.add_button)

        self.search_input.textChanged.connect(lambda _text: self._apply_filters())
        self.regex_button.toggled.connect(self._regex_toggled)
        self.tree.description_toggled.connect(self._save_columns)
        self.channel_input.currentIndexChanged.connect(lambda _index: self._apply_filters())
        self.message_input.currentIndexChanged.connect(lambda _index: self._apply_filters())
        self.tree.signal_activated.connect(self.plot_requested)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._show_menu)
        self.add_button.clicked.connect(self.add_selected)
        self._fill_filter_choices()

    def sizeHint(self):
        """A narrow column: the tree's own hint would claim a third of the window."""
        return QSize(320, 560)

    def populate(self, catalog) -> None:
        self._catalog = list(catalog)
        self._fill_filter_choices()
        self.tree.populate(self._catalog)
        self._apply_filters()

    def _fill_filter_choices(self) -> None:
        tr = self._binder.tr
        for combo, values in (
            (self.channel_input, sorted({entry.channel for entry in self._catalog})),
            (self.message_input, sorted({entry.message for entry in self._catalog}, key=str.casefold)),
        ):
            previous = combo.currentData()
            combo.blockSignals(True)
            combo.clear()
            combo.addItem(tr("All"), None)
            for value in values:
                combo.addItem(f"CAN {value}" if combo is self.channel_input else str(value), value)
            combo.setCurrentIndex(max(combo.findData(previous), 0))
            combo.blockSignals(False)

    def _saved_columns(self) -> list[str]:
        """The optional columns the user left visible; the Description column by default."""
        if self._settings is None:
            return ["description"]
        try:
            columns = json.loads(self._settings.value(BROWSER_COLUMNS_KEY, '["description"]', type=str))
        except ValueError:
            return ["description"]
        return [str(column) for column in columns] if isinstance(columns, list) else ["description"]

    def _save_columns(self, description_visible: bool) -> None:
        if self._settings is not None:
            self._settings.setValue(BROWSER_COLUMNS_KEY, json.dumps(["description"] if description_visible else []))

    def _regex_toggled(self, checked: bool) -> None:
        if self._settings is not None:
            self._settings.setValue(BROWSER_REGEX_KEY, checked)
        self._apply_filters()

    def _apply_filters(self) -> None:
        """Filter the tree; an invalid regex marks the field and keeps what was shown before."""
        try:
            self.tree.apply_filter(self.search_input.text(),
                                   channel=self.channel_input.currentData(),
                                   message=self.message_input.currentData(),
                                   regex=self.regex_button.isChecked())
        except re.error as error:
            mark_invalid(self.search_input, str(error))
            return
        mark_invalid(self.search_input, None)

    def update_language(self) -> None:
        self._fill_filter_choices()

    def _show_menu(self, point) -> None:
        tr = self._binder.tr
        menu = QMenu(self)
        names_action = menu.addAction(tr("Copy Name"))
        names_action.setShortcut(QKeySequence(QKeySequence.StandardKey.Copy))  # shown only: the tree takes the key
        names_action.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
        rows_action = menu.addAction(tr("Copy"))
        selected = bool(self.tree.selectedItems())
        names_action.setEnabled(selected)
        rows_action.setEnabled(selected)
        chosen = self._exec_menu(menu, self.tree.viewport().mapToGlobal(point))
        if chosen is names_action:
            self.tree.copy_names()
        elif chosen is rows_action:
            self.tree.copy_rows()

    def _exec_menu(self, menu: QMenu, position):
        """Run the context menu and return the chosen action; the tests replace this."""
        return menu.exec(position)

    def selected_refs(self):
        return self.tree.selected_refs()

    def set_controls_enabled(self, enabled: bool) -> None:
        for widget in (self.search_input, self.regex_button, self.add_button, self.channel_input,
                       self.message_input):
            widget.setEnabled(enabled)
