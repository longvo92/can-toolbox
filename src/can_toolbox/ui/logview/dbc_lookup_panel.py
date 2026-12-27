"""The DBC Lookup panel: search every message and signal the DBC files of the window define, no log needed.

The files are the ones of the DBC Files list (:class:`DbcSet`); the panel never has a list of its own. The search
bar is a code editor's find bar: Match case, Whole word, Regular expression; the text is looked for in the names, the
ID, the comments, the unit, the value table, the nodes and the attributes. The engine is
:mod:`can_toolbox.canlog.dbc_lookup`, imported when the panel first needs it.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QKeySequence, QPalette, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QPushButton,
    QSplitter,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from can_toolbox.ui import theme as app_theme
from can_toolbox.ui.drop_preview import DropPreview
from can_toolbox.ui.logview.dbc_panel import split_dbc_urls
from can_toolbox.ui.logview.dbc_set import DbcSet
from can_toolbox.ui.logview.find_field import FindField
from can_toolbox.ui.logview.tasks import Task
from can_toolbox.ui.widgets import NoWheelComboBox, TextBinder

SPANS_ROLE = Qt.ItemDataRole.UserRole + 1
SEARCH_DELAY_MS = 120
# The columns, as (translation key, field label of the engine whose matches the cell highlights).
COLUMNS = (
    ("Signal", "Signal"), ("Message", "Message"), ("ID", "ID"), ("Unit", "Unit"), ("DBC file", None),
    ("Channel", None), ("Found in", None),
)
FIELD_ID_DEC = "ID (dec)"  # the engine's label (the engine is imported only when a search runs)
SHOWN_LABELS = {label for _key, label in COLUMNS if label} | {FIELD_ID_DEC}  # the ID column shows both forms
FOUND_IN_LIMIT = 2  # matches named in the "Found in" cell; the rest is counted


def channels_text(channels: tuple[int, ...], tr: Callable[..., str]) -> str:
    return ", ".join(tr("All channels") if channel == 0 else str(channel) for channel in channels)


class LookupModel(QAbstractTableModel):
    """The hits of a search: one row each, the engine's matches kept for the highlight."""

    def __init__(self, tr: Callable[..., str], parent=None) -> None:
        super().__init__(parent)
        self._tr = tr
        self.hits: list = []

    def set_hits(self, hits: list) -> None:
        self.beginResetModel()
        self.hits = hits
        self.endResetModel()

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.hits)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self._tr(COLUMNS[section][0])
        return None

    def retranslate(self) -> None:
        self.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, len(COLUMNS) - 1)
        if self.hits:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.hits) - 1, len(COLUMNS) - 1))

    def cell(self, row: int, column: int) -> tuple[str, tuple]:
        """The text of a cell and the spans in it the query matched."""
        from can_toolbox.canlog.text import one_line

        hit = self.hits[row]
        item = hit.row
        label = COLUMNS[column][1]
        if column == 4:
            return item.dbc, ()
        if column == 5:
            return channels_text(item.channels, self._tr), ()
        if column == 6:
            shown, spans = [], ()
            others = hit.elsewhere(SHOWN_LABELS)
            for number, found in enumerate(others[:FOUND_IN_LIMIT]):
                text = one_line(found.text)
                head = f"{self._tr(found.label)}: "
                if number == 0 and text == found.text:
                    spans = tuple((start + len(head), end + len(head)) for start, end in found.spans)
                shown.append(head + text)
            more = len(others) - FOUND_IN_LIMIT
            result = "  ·  ".join(shown) + (f"  (+{more})" if more > 0 else "")
            return result, spans
        text = {"Signal": item.signal, "Message": item.message, "ID": item.id_hex, "Unit": item.unit}[label]
        spans = hit.spans(label, text)
        if column == 2:  # the hex ID, then the decimal one: both are searched and both are highlighted
            decimal = str(item.frame_id)
            offset = len(text) + 3
            spans += tuple((start + offset, end + offset) for start, end in hit.spans(FIELD_ID_DEC, decimal))
            return f"{text}  ({decimal})", spans
        return text, spans

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return self.cell(index.row(), index.column())[0]
        if role == SPANS_ROLE:
            return self.cell(index.row(), index.column())[1]
        if role == Qt.ItemDataRole.ToolTipRole and index.column() == 4:
            return self.hits[index.row()].row.path
        return None


class HighlightDelegate(QStyledItemDelegate):
    """Draws the text of a cell with the matched parts on the theme's find colour."""

    def paint(self, painter, option, index) -> None:
        spans = index.data(SPANS_ROLE)
        if not spans:
            super().paint(painter, option, index)
            return
        item = QStyleOptionViewItem(option)
        self.initStyleOption(item, index)
        text = item.text
        item.text = ""
        widget = item.widget
        style = widget.style() if widget is not None else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, item, painter, widget)
        margin = style.pixelMetric(QStyle.PixelMetric.PM_FocusFrameHMargin, item, widget) + 1
        rect = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, item, widget).adjusted(margin, 0, -margin, 0)
        theme = app_theme.current_theme()
        metrics = item.fontMetrics
        selected = bool(item.state & QStyle.StateFlag.State_Selected)
        normal = item.palette.color(QPalette.ColorRole.HighlightedText if selected else QPalette.ColorRole.Text)
        baseline = rect.top() + (rect.height() + metrics.ascent() - metrics.descent()) // 2
        painter.save()
        painter.setClipRect(rect)
        painter.setFont(item.font)
        position, left = 0, rect.left()
        for start, end in sorted(spans):
            start, end = max(start, position), min(end, len(text))
            if end <= start:
                continue
            before = text[position:start]
            painter.setPen(normal)
            painter.drawText(left, baseline, before)
            left += metrics.horizontalAdvance(before)
            found = text[start:end]
            width = metrics.horizontalAdvance(found)
            painter.fillRect(left, rect.top() + 2, width, rect.height() - 4, QColor(theme.find_match))
            painter.setPen(QColor(theme.text))
            painter.drawText(left, baseline, found)
            left += width
            position = end
        painter.setPen(normal)
        painter.drawText(left, baseline, text[position:])
        painter.restore()


class DetailView(QWidget):
    """What the DBC says about the selected row: the message and the signal on the left, and, big on the right,
    the value table (hidden for a signal that has none)."""

    # Only what the results table does not show already: its Signal, Message, ID, Unit and DBC file are not repeated.
    ROWS = (
        ("Length", "length"), ("Sender", "senders"), ("Cycle time", "cycle"), ("Position", "position"),
        ("Factor / Offset", "scaling"), ("Range", "range"), ("Receiver", "receivers"), ("Multiplexing", "multiplex"),
        ("Attribute", "attributes"),
    )

    def __init__(self, binder: TextBinder, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._binder = binder
        self._hit = None
        self._row = None
        self._matched: set[tuple[str, str]] = set()
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(2)
        grid.setColumnStretch(1, 1)
        self._keys: dict[str, QLabel] = {}
        self._values: dict[str, QLabel] = {}
        for number, (key, name) in enumerate(self.ROWS):
            title = binder.widget(QLabel, key)
            title.setObjectName("hintLabel")
            value = QLabel()
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            value.setWordWrap(True)
            grid.addWidget(title, number, 0, Qt.AlignmentFlag.AlignTop)
            grid.addWidget(value, number, 1)
            self._keys[name], self._values[name] = title, value
        self.comments = QLabel()
        self.comments.setWordWrap(True)
        self.comments.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        info = QWidget()
        info_layout = QVBoxLayout(info)
        info_layout.setContentsMargins(0, 0, 0, 0)
        info_layout.setSpacing(6)
        info_layout.addLayout(grid)
        info_layout.addWidget(self.comments)
        info_layout.addStretch(1)

        self.table_title = QLabel()
        self.table_title.setObjectName("sectionTitle")
        self.table = QTableWidget(0, 2)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(app_theme.row_height())
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.table.setColumnWidth(0, 80)
        binder.bind(lambda text: self.table.setHorizontalHeaderItem(0, QTableWidgetItem(text)), "Value")
        binder.bind(lambda text: self.table.setHorizontalHeaderItem(1, QTableWidgetItem(text)), "Name")
        self.values_box = QWidget()
        values_layout = QVBoxLayout(self.values_box)
        values_layout.setContentsMargins(0, 0, 0, 0)
        values_layout.setSpacing(4)
        values_layout.addWidget(self.table_title)
        values_layout.addWidget(self.table, 1)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(info)
        self.splitter.addWidget(self.values_box)
        self.splitter.setStretchFactor(0, 2)
        self.splitter.setStretchFactor(1, 3)
        self.splitter.setSizes([340, 520])
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.splitter)
        self.show_hit(None)

    def show_hit(self, hit) -> None:
        self._hit = hit
        self._row = None if hit is None else hit.row
        self._matched = set() if hit is None else {(found.label, found.text) for found in hit.fields}
        row = self._row
        tr = self._binder.tr
        if row is None:
            for name in self._values:
                self._set(name, "")
            self.comments.setText("")
            self.table.setRowCount(0)
            self.values_box.hide()
            return
        self._set("length", f"{row.length} {tr('bytes')}" + (f"  ·  {tr('extended')}" if row.extended else ""))
        self._set("senders", ", ".join(row.senders))
        self._set("cycle", f"{row.cycle_time} ms" if row.cycle_time else "")
        if row.signal:
            order = tr("Intel (little endian)") if "little" in row.byte_order else tr("Motorola (big endian)")
            kind = tr("float") if row.is_float else tr("signed") if row.signed else tr("unsigned")
            self._set("position", f"{tr('start bit')} {row.start}, {row.size} {tr('bits')}  ·  {order}  ·  {kind}")
            self._set("scaling", f"{row.scale:g} / {row.offset:g}")
            low = "" if row.minimum is None else f"{row.minimum:g}"
            high = "" if row.maximum is None else f"{row.maximum:g}"
            self._set("range", f"[{low} … {high}]" if low or high else "")
        else:
            for name in ("position", "scaling", "range"):
                self._set(name, "")
        self._set("receivers", ", ".join(row.receivers))
        self._set("multiplex", row.multiplex)
        self._set("attributes", "\n".join(f"{name} = {value}" for name, value in row.attributes))
        parts = [f"{tr('Message comment')}: {row.message_comment}" if row.message_comment else "",
                 f"{tr('Comment')}: {row.comment}" if row.comment else ""]
        self.comments.setText("\n".join(part for part in parts if part))
        self._fill_table(row)

    def _fill_table(self, row) -> None:
        theme = app_theme.current_theme()
        highlight, text_color = QColor(theme.find_match), QColor(theme.text)
        self.table_title.setText(f"{self._binder.tr('Value table')}  ({len(row.choices)})")
        self.table.setRowCount(len(row.choices))
        self.values_box.setVisible(bool(row.choices))
        first = None
        for number, (value, name) in enumerate(row.choices):
            matched = ("Value table", f"{value} = {name}") in self._matched
            for column, text in enumerate((str(value), name)):
                item = QTableWidgetItem(text)
                if matched:
                    item.setBackground(highlight)
                    item.setForeground(text_color)
                    if first is None:
                        first = item
                self.table.setItem(number, column, item)
        if first is not None:
            self.table.scrollToItem(first)

    def _set(self, name: str, text: str) -> None:
        self._values[name].setText(text)
        self._values[name].setVisible(bool(text))
        self._keys[name].setVisible(bool(text))

    def retranslate(self) -> None:
        self.show_hit(self._hit)


class DbcLookupPanel(QWidget):
    """Search the DBC files of the DBC Files list: all of them or one, with a find bar."""

    plot_requested = Signal(object)  # a following SignalRef
    add_requested = Signal()
    files_dropped = Signal(list)
    files_refused = Signal(list)  # the names of the files dropped with them that are not DBC files

    title_key = "DBC Lookup"

    def __init__(self, dbcs: DbcSet, binder: TextBinder, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self._dbcs = dbcs
        self._binder = binder
        self._index = None
        self._signature: tuple = ()
        self._dirty = True
        self._active = False  # the window has opened the panel at least once: only then are the files read
        self._generation = 0
        self.worker: Task | None = None
        self._retired: list[Task] = []  # cancelled reads still running: a QThread must not be destroyed meanwhile
        # The window sets this: why ``ref`` cannot be drawn now (a translation key), or None when it can.
        self.plot_blocker: Callable[[object], str | None] = lambda ref: "No log is open."
        self._summary_state: tuple = ("empty",)
        # The window sets this: what dropping (.dbc files, other names) here would do -> (lines, anything changes).
        self.describe_drop: Callable[[list, list], tuple[list[str], bool]] | None = None
        self._drop_overlay = DropPreview(self)
        self._takes_files = False

        self.scope = NoWheelComboBox()
        self.scope.setMinimumWidth(180)
        binder.bind(self.scope.setAccessibleName, "Search in")
        self.add_button = binder.widget(QPushButton, "Add DBC…")
        self.field = FindField(binder)
        binder.bind(self.field.setPlaceholderText, "Find in DBC files")
        binder.bind(self.field.setAccessibleName, "Find in DBC files")
        self.summary = QLabel()
        self.summary.setObjectName("hintLabel")
        self.summary.setWordWrap(True)
        self.errors = QLabel()
        self.errors.setObjectName("errorLabel")
        self.errors.setWordWrap(True)
        self.errors.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.errors.hide()

        self.model = LookupModel(binder.tr)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setItemDelegate(HighlightDelegate(self.table))
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(app_theme.row_height())
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header = self.table.horizontalHeader()
        header.setStretchLastSection(True)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for column, width in enumerate((150, 150, 80, 60, 110, 90)):
            self.table.setColumnWidth(column, width)
        self.detail = DetailView(binder)

        self.plot_button = binder.widget(QPushButton, "Add to Graph")
        self.plot_button.setEnabled(False)
        self.copy_button = binder.widget(QPushButton, "Copy")
        self.plot_note = QLabel()
        self.plot_note.setObjectName("hintLabel")

        top = QHBoxLayout()
        top.setSpacing(6)
        top.addWidget(binder.widget(QLabel, "Search in"))
        top.addWidget(self.scope, 1)
        top.addWidget(self.add_button)
        actions = QHBoxLayout()
        actions.setSpacing(6)
        actions.addWidget(self.plot_note, 1)
        actions.addWidget(self.copy_button)
        actions.addWidget(self.plot_button)
        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.addWidget(self.table)
        self.splitter.addWidget(self.detail)
        self.splitter.setStretchFactor(0, 2)
        self.splitter.setStretchFactor(1, 3)
        self.splitter.setChildrenCollapsible(False)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)
        layout.addLayout(top)
        layout.addWidget(self.field)
        layout.addWidget(self.summary)
        layout.addWidget(self.errors)
        layout.addWidget(self.splitter, 1)
        layout.addLayout(actions)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(SEARCH_DELAY_MS)
        self._timer.timeout.connect(self.search)
        self.field.changed.connect(self._timer.start)
        self.field.returnPressed.connect(self.search)  # Enter does not wait for the pause
        self.scope.currentIndexChanged.connect(lambda _index: self.search())
        self.table.selectionModel().selectionChanged.connect(lambda *_args: self._selection_changed())
        self.table.doubleClicked.connect(lambda _index: self.request_plot())
        self.table.customContextMenuRequested.connect(self._context_menu)
        self.plot_button.clicked.connect(self.request_plot)
        self.copy_button.clicked.connect(self.copy_rows)
        self.add_button.clicked.connect(self.add_requested)
        QShortcut(QKeySequence.StandardKey.Copy, self.table, self.copy_rows, context=Qt.ShortcutContext.WidgetShortcut)
        dbcs.changed.connect(self._dbcs_changed)
        self._set_summary("empty")

    # -- the index -----------------------------------------------------------------------------------------------

    def activate(self) -> None:
        """The panel is on screen for the user (the window calls this): read the files if they changed. Until
        then nothing is read, so a window that never opens DBC Lookup never parses a DBC for it."""
        self._active = True
        if self._dirty or self._files_signature() != self._signature:
            self.reload()
        self.refresh_plot_state()

    def _dbcs_changed(self) -> None:
        self._dirty = True
        if self._active and self.isVisible():
            self.reload()

    def _files_signature(self) -> tuple:
        state = []
        for path, channel in self._dbcs.assignments:
            try:
                info = os.stat(path)
                # The inode and the change time tell a replaced file that kept its size and its time stamp.
                state.append((path, channel, info.st_mtime_ns, info.st_size, info.st_ino, info.st_ctime_ns))
            except OSError:
                state.append((path, channel, None, None, None, None))
        return tuple(state)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._active:  # a file edited on disk since the index was built counts as a change
            self.activate()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == event.Type.ActivationChange and self.isActiveWindow():
            self.refresh_plot_state()

    def reload(self) -> None:
        """Read the DBC files again on a worker; the results of an older read are dropped."""
        from can_toolbox.canlog.dbc_lookup import build_index

        self._dirty = False
        self._signature = self._files_signature()
        assignments = tuple(self._dbcs.assignments)
        self._generation += 1
        generation = self._generation
        self._retire_worker()
        if not assignments:
            self._finished(generation, build_index(()))
            return
        self._set_summary("loading")
        worker = Task(lambda task: build_index(assignments, cancelled=task.cancelled.is_set))
        worker.succeeded.connect(lambda index, number=generation: self._finished(number, index))
        worker.failed.connect(lambda error, number=generation: self._failed(number, error))
        self.worker = worker
        worker.start()

    def _retire_worker(self) -> None:
        old = self.worker
        if old is not None and old.isRunning():
            old.cancelled.set()
            self._retired.append(old)
            old.finished.connect(lambda task=old: self._retired.remove(task) if task in self._retired else None)

    def workers(self) -> list[Task]:
        """The reads that may still be running, the current one and the cancelled ones: the window waits for them."""
        return [worker for worker in (self.worker, *self._retired) if worker is not None]

    def _failed(self, generation: int, error: str) -> None:
        if generation == self._generation:
            self._finished(generation, None, error)

    def _finished(self, generation: int, index, error: str = "") -> None:
        if generation != self._generation:
            return
        from can_toolbox.canlog.dbc_lookup import LookupIndex

        self._index = index if index is not None else LookupIndex(errors=(error,))
        self._fill_scope()
        errors = self._index.errors
        self.errors.setVisible(bool(errors))
        self.errors.setText("\n".join(errors))
        self.search()

    def _fill_scope(self) -> None:
        keep = self.scope.currentData()
        self.scope.blockSignals(True)
        self.scope.clear()
        files = self._index.files
        self.scope.addItem(self._binder.tr("All DBC files"), None)
        for file in files:
            self.scope.addItem(file.name, file.path)
            self.scope.setItemData(self.scope.count() - 1, file.path, Qt.ItemDataRole.ToolTipRole)
        found = self.scope.findData(keep) if keep is not None else 0
        self.scope.setCurrentIndex(max(found, 0))
        self.scope.blockSignals(False)

    # -- searching -----------------------------------------------------------------------------------------------

    def search(self) -> None:
        """Run the find bar's query over the files of the scope."""
        from can_toolbox.canlog.dbc_lookup import QueryError, search

        self._timer.stop()
        index = self._index
        if index is None:
            return
        path = self.scope.currentData()
        rows = index.rows_of(None if path is None else [path])
        try:
            hits = search(rows, self.field.query())
        except QueryError as error:
            self.field.set_error(str(error))
            self._set_summary("error", str(error))
            return
        except Exception as error:  # a failed search must never leave the previous list standing as its answer
            logging.getLogger(__name__).exception("DBC Lookup search failed")
            self.field.set_error(None)
            self.model.set_hits([])
            self._set_summary("error", self._binder.tr("Search failed: {error}", error=str(error) or type(error).__name__))
            self._selection_changed()
            return
        self.field.set_error(None)
        previous = self._selected_key()
        self.model.set_hits(hits)
        self._restore_selection(previous)
        if not self._dbcs.assignments:
            self._set_summary("empty")
        elif not hits:
            self._set_summary("none")
        else:
            messages = len({(hit.row.file, hit.row.key) for hit in hits})
            self._set_summary("results", len(hits), messages)
        self._selection_changed()

    def _selected_key(self):
        row = self.current_row()
        return None if row is None else (row.path, row.key, row.signal)

    def _restore_selection(self, key) -> None:
        if key is not None:
            for number, hit in enumerate(self.model.hits):
                if (hit.row.path, hit.row.key, hit.row.signal) == key:
                    self.table.selectRow(number)
                    return
        if self.model.hits:
            self.table.selectRow(0)

    def _set_summary(self, state: str, *values) -> None:
        self._summary_state = (state, *values)
        self._show_summary()

    def _show_summary(self) -> None:
        tr = self._binder.tr
        state, *values = self._summary_state
        text = {
            "empty": lambda: tr("No DBC files. Add one with Add DBC… or drop it here."),
            "loading": lambda: tr("Reading the DBC files…"),
            "none": lambda: tr("No results"),
            "error": lambda: values[0],
            "results": lambda: tr("Results: {count}  ·  Messages: {messages}", count=values[0], messages=values[1]),
        }[state]()
        self.summary.setText(text)

    # -- the selection -------------------------------------------------------------------------------------------

    def selected_hits(self) -> list:
        rows = sorted({index.row() for index in self.table.selectionModel().selectedRows()})
        return [self.model.hits[row] for row in rows if row < len(self.model.hits)]

    def current_row(self):
        hits = self.selected_hits()
        return hits[0].row if hits else None

    def _selection_changed(self) -> None:
        hits = self.selected_hits()
        self.detail.show_hit(hits[0] if hits else None)
        self.refresh_plot_state()

    def _ref_of(self, row):
        from can_toolbox.canlog.refs import SignalRef

        return SignalRef(0, row.key, row.message, row.signal).follow()

    def refresh_plot_state(self) -> None:
        """Add to Graph is on when the selected signal is in the open log; otherwise the note says why not."""
        row = self.current_row()
        if row is None or not row.signal:
            self.plot_button.setEnabled(False)
            self.plot_note.setText("")
            return
        reason = self.plot_blocker(self._ref_of(row))
        self.plot_button.setEnabled(reason is None)
        self.plot_note.setText("" if reason is None else self._binder.tr(reason))

    def request_plot(self) -> None:
        row = self.current_row()
        if row is not None and row.signal and self.plot_button.isEnabled():
            self.plot_requested.emit(self._ref_of(row))

    # -- copying -------------------------------------------------------------------------------------------------

    def _context_menu(self, point: QPoint) -> None:
        row = self.current_row()
        if row is None:
            return
        tr = self._binder.tr
        menu = QMenu(self)
        entries = [
            (tr("Copy Signal Name"), lambda: self._copy_text(row.signal), bool(row.signal)),
            (tr("Copy Message Name"), lambda: self._copy_text(row.message), True),
            (tr("Copy ID (hex)"), lambda: self._copy_text(row.id_hex), True),
            (tr("Copy ID (dec)"), lambda: self._copy_text(str(row.frame_id)), True),
            (tr("Copy"), self.copy_rows, True),
        ]
        for text, action, enabled in entries:
            menu.addAction(text, action).setEnabled(enabled)
        if row.signal:
            menu.addSeparator()
            plot = menu.addAction(tr("Add to Graph"), self.request_plot)
            plot.setEnabled(self.plot_button.isEnabled())
        menu.exec(self.table.viewport().mapToGlobal(point))

    @staticmethod
    def _copy_text(text: str) -> None:
        QGuiApplication.clipboard().setText(text)

    def copy_rows(self) -> None:
        """The selected rows as tab separated text: signal, message, ID, unit, DBC file."""
        lines = [f"{hit.row.signal}\t{hit.row.message}\t{hit.row.id_hex}\t{hit.row.unit}\t{hit.row.dbc}"
                 for hit in self.selected_hits()]
        if lines:
            self._copy_text("\n".join(lines))

    # -- dropping, language ------------------------------------------------------------------------------------

    def dragEnterEvent(self, event) -> None:
        files, others = split_dbc_urls(event.mimeData())
        if not files:
            return
        self._takes_files = True
        if self.describe_drop is not None:
            lines, self._takes_files = self.describe_drop(files, others)
            self._drop_overlay.show_lines(lines, not self._takes_files)
        # Accepted even when nothing changes: only then do the moves come here to be refused.
        event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:
        if split_dbc_urls(event.mimeData())[0] and self._takes_files:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:
        paths, others = split_dbc_urls(event.mimeData())
        self._drop_overlay.clear()
        if paths:
            event.acceptProposedAction()
            self.files_dropped.emit(paths)
            if others:
                self.files_refused.emit(others)

    def update_language(self) -> None:
        self.model.retranslate()
        if self._index is not None:
            self._fill_scope()
        self._show_summary()
        self.refresh_plot_state()
        self.detail.retranslate()
        mark = self._binder.tr
        self.scope.setItemText(0, mark("All DBC files"))
