"""Dockable pieces of the log viewer: filter bar, trace view, signal browser, details."""

from __future__ import annotations

import json
import re
from functools import partial

import numpy as np
from PySide6.QtCore import QPointF, QSettings, QSize, Qt, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPolygonF
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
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
from can_toolbox.ui.logview.signal_tree import SignalTree
from can_toolbox.ui.logview.trace import DATA_COLUMN, EXPAND_ROLE, NAME_COLUMN, SOURCE_COLUMN
from can_toolbox.ui.widgets import NoWheelComboBox, TextBinder, mark_invalid, regex_toggle

TRACE_REGEX_KEY = "logview/trace/filter_regex"
TRACE_COLUMNS_KEY = "logview/trace/columns"
BROWSER_REGEX_KEY = "logview/browser/search_regex"
BROWSER_COLUMNS_KEY = "logview/browser/columns"

STATISTICS_COLUMNS = (
    "Chn", "ID", "Name", "Count", "First (s)", "Cycle min (ms)", "Cycle avg (ms)", "Cycle max (ms)",
)


# Width of the arrow zone at the left of the Time column, and the indent of a signal row's name.
ARROW_WIDTH = 20
CHILD_INDENT = 16


class TraceDelegate(QStyledItemDelegate):
    """Draws the expand arrow of a frame row and indents the name of a signal row.

    Colours come from the active theme, so the trace follows a theme change at the next paint.
    """

    def paint(self, painter, option, index) -> None:
        model = index.model()
        if index.column() == NAME_COLUMN and model.locate(index)[1] >= 0:
            self._paint_signal_name(painter, option, index)
            return
        super().paint(painter, option, index)
        if index.column() == 0:
            expanded = index.data(EXPAND_ROLE)
            if expanded is not None:
                self._paint_arrow(painter, option.rect, bool(expanded))

    def _paint_arrow(self, painter, rect, expanded: bool) -> None:
        centre_x = rect.left() + ARROW_WIDTH / 2
        centre_y = rect.center().y() + 0.5
        if expanded:
            points = ((-4, -2), (4, -2), (0, 3))
        else:
            points = ((-2, -4), (3, 0), (-2, 4))
        polygon = QPolygonF([QPointF(centre_x + x, centre_y + y) for x, y in points])
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(app_theme.current_theme().chevron))
        painter.drawPolygon(polygon)
        painter.restore()

    def _paint_signal_name(self, painter, option, index) -> None:
        """Row background and selection as usual, then the name pushed right under its frame."""
        options = QStyleOptionViewItem(option)
        self.initStyleOption(options, index)
        text, options.text = options.text, ""
        style = options.widget.style() if options.widget is not None else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, options, painter, options.widget)
        rect = options.rect.adjusted(CHILD_INDENT + 4, 0, -4, 0)
        theme = app_theme.current_theme()
        selected = bool(options.state & QStyle.StateFlag.State_Selected)
        painter.save()
        painter.setPen(QColor(theme.text if selected else theme.muted_strong))
        painter.setFont(options.font)
        painter.drawText(rect, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                         options.fontMetrics.elidedText(text, Qt.TextElideMode.ElideRight, rect.width()))
        painter.restore()


class TraceView(QTableView):
    """The trace table: a frame row opens into its signals by arrow, double-click, Enter or the arrow keys."""

    # True while the view moves the selection by itself (a collapse took the selected signal row away).
    selection_is_automatic = False
    # Ctrl+C: the window owns the clipboard and the status line.
    copy_requested = Signal()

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
        super().setModel(model)
        model.children_removing.connect(self._select_frame_before_removal)

    def _arrow_hit(self, event) -> bool:
        index = self.indexAt(event.position().toPoint())
        return (index.isValid() and index.column() == 0 and index.data(EXPAND_ROLE) is not None
                and event.position().x() - self.columnViewportPosition(0) < ARROW_WIDTH)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._arrow_hit(event):
            index = self.indexAt(event.position().toPoint())
            self.model().toggle(self.model().locate(index)[0])
            self.setFocus()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            super().mouseDoubleClickEvent(event)
            return
        if not self._arrow_hit(event):  # a click on the arrow was a toggle already
            index = self.indexAt(event.position().toPoint())
            if index.isValid():
                self.model().toggle(self.model().locate(index)[0])
        event.accept()

    def keyPressEvent(self, event) -> None:
        if event.matches(QKeySequence.StandardKey.Copy):
            self.copy_requested.emit()
            event.accept()
            return
        model = self.model()
        index = self.currentIndex()
        if index.isValid() and not event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier:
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
    trace.setItemDelegateForColumn(0, TraceDelegate(trace))
    trace.setItemDelegateForColumn(NAME_COLUMN, TraceDelegate(trace))
    vertical = trace.verticalHeader()
    vertical.hide()
    vertical.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)  # millions of rows: never measure them
    vertical.setDefaultSectionSize(trace.fontMetrics().height() + 6)
    header = trace.horizontalHeader()
    # The data column takes the width that is left; the Source column, when shown, sits after it.
    header.setStretchLastSection(False)
    header.setSectionResizeMode(DATA_COLUMN, QHeaderView.ResizeMode.Stretch)
    header.setHighlightSections(False)
    for column, width in enumerate((150, 44, 90, 200, 56, 90, 40, 100, 140)):
        header.resizeSection(column, width)
    trace.setColumnHidden(SOURCE_COLUMN, True)
    return trace


def build_statistics_table() -> QTableWidget:
    table = QTableWidget(0, len(STATISTICS_COLUMNS))
    table.verticalHeader().hide()
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSortingEnabled(True)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    return table


def build_info_view() -> QPlainTextEdit:
    info = QPlainTextEdit()
    info.setReadOnly(True)
    return info


def fill_statistics(table: QTableWidget, stats) -> None:
    from can_toolbox.canlog.view import format_key

    table.setSortingEnabled(False)
    table.setRowCount(len(stats))
    for row, item in enumerate(stats):
        values = (item.channel, format_key(item.key), item.name, item.count, item.first_s,
                  item.cycle_min_ms, item.cycle_avg_ms, item.cycle_max_ms)
        for column, value in enumerate(values):
            cell = QTableWidgetItem()
            if isinstance(value, (int, float)):
                cell.setData(Qt.ItemDataRole.DisplayRole, round(value, 3) if isinstance(value, float) else value)
            else:
                cell.setText("" if value is None else str(value))
            table.setItem(row, column, cell)
    table.setSortingEnabled(True)
    table.resizeColumnsToContents()


def wrap_filter_bar(bar: QWidget) -> QScrollArea:
    """Keep the filter row one line: a narrow window scrolls it instead of growing."""
    area = QScrollArea()
    area.setObjectName("filterScroll")
    area.setWidget(bar)
    area.setWidgetResizable(True)
    area.setFrameShape(QScrollArea.Shape.NoFrame)
    area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    area.setFixedHeight(bar.sizeHint().height() + 12)
    return area


class FilterBar(QWidget):
    """Trace filter, display mode and find controls; owns no log state."""

    filter_changed = Signal()
    mode_changed = Signal()
    time_mode_changed = Signal()
    find_requested = Signal(bool)
    expand_requested = Signal(bool)

    def __init__(self, binder: TextBinder, parent: QWidget | None = None, *,
                 settings: QSettings | None = None) -> None:
        super().__init__(parent)
        self._binder = binder
        self._settings = settings
        self._last_query = None  # the last filter text that parsed, kept while a new regex is invalid
        self.filter_input = QLineEdit()
        self.filter_input.setClearButtonEnabled(True)
        self.filter_input.setMinimumWidth(170)
        self.regex_button = regex_toggle(binder)
        if settings is not None:
            self.regex_button.setChecked(settings.value(TRACE_REGEX_KEY, False, type=bool))
        self.channel_input = NoWheelComboBox()
        self.source_input = NoWheelComboBox()
        self.direction_input = NoWheelComboBox()
        for key, value in (("All", "all"), ("Rx", "rx"), ("Tx", "tx")):
            self.direction_input.addItem(key, value)
        self.errors_input = QCheckBox()
        self.errors_input.setChecked(True)
        self.mode_input = NoWheelComboBox()
        self.mode_input.setMinimumWidth(130)
        self.mode_input.addItem("Chronological", "chronological")
        self.mode_input.addItem("Fixed position", "fixed")
        # Fixed position is the CANoe default: one row per message, however long the log.
        self.mode_input.setCurrentIndex(1)
        self.time_input = NoWheelComboBox()
        self.time_input.setMinimumWidth(110)
        self.time_input.addItem("Relative", "relative")
        self.time_input.addItem("Absolute", "absolute")
        self.find_input = QLineEdit()
        self.find_input.setClearButtonEnabled(True)
        self.find_input.setMinimumWidth(110)
        binder.bind(self.filter_input.setPlaceholderText, "IDs, ranges or names: 100, 200-2FF, 18FF00x, Engine")
        binder.bind(self.find_input.setPlaceholderText, "ID or name")
        self.find_prev_button = QPushButton("◀")
        self.find_next_button = QPushButton("▶")
        binder.bind(self.find_prev_button.setToolTip, "Find previous")
        binder.bind(self.find_next_button.setToolTip, "Find next")
        self.expand_button = QPushButton("+")
        self.collapse_button = QPushButton("−")
        binder.bind(self.expand_button.setToolTip, "Expand All")
        binder.bind(self.collapse_button.setToolTip, "Collapse All")
        # Square buttons: the bar is long enough without them taking button width.
        for button in (self.find_prev_button, self.find_next_button,
                       self.expand_button, self.collapse_button):
            button.setObjectName("compactButton")
            button.setFixedWidth(30)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 3, 6, 3)
        layout.setSpacing(5)
        # The fields with a placeholder name themselves; the combos get a label.
        self._add_labeled(layout, "Filter", self.filter_input, 3, labelled=False)
        layout.addWidget(self.regex_button)
        self._add_labeled(layout, "Channel", self.channel_input)
        self.source_label = self._add_labeled(layout, "Source", self.source_input)
        # Key (the log's path) of each source index on offer, so a pick survives a new order.
        self._source_keys: dict[int, str] = {}
        self.populate_sources([])
        self._add_labeled(layout, "Direction", self.direction_input)
        layout.addWidget(self.errors_input)
        layout.addSpacing(8)
        self._add_labeled(layout, "Mode", self.mode_input, labelled=False)
        self._add_labeled(layout, "Time", self.time_input, labelled=False)
        layout.addSpacing(8)
        self._add_labeled(layout, "Find", self.find_input, 2, labelled=False)
        layout.addWidget(self.find_prev_button)
        layout.addWidget(self.find_next_button)
        layout.addSpacing(8)
        layout.addWidget(self.expand_button)
        layout.addWidget(self.collapse_button)

        self.filter_input.returnPressed.connect(self.filter_changed)
        self.filter_input.textChanged.connect(lambda text: self.filter_changed.emit() if not text else None)
        self.filter_input.textChanged.connect(lambda _text: self._show_regex_error())
        self.regex_button.toggled.connect(self._regex_toggled)
        for combo in (self.channel_input, self.source_input, self.direction_input):
            combo.currentIndexChanged.connect(self.filter_changed)
        self.errors_input.toggled.connect(self.filter_changed)
        self.mode_input.currentIndexChanged.connect(self.mode_changed)
        self.time_input.currentIndexChanged.connect(self.time_mode_changed)
        self.find_input.returnPressed.connect(partial(self.find_requested.emit, True))
        self.find_next_button.clicked.connect(partial(self.find_requested.emit, True))
        self.find_prev_button.clicked.connect(partial(self.find_requested.emit, False))
        self.expand_button.clicked.connect(partial(self.expand_requested.emit, True))
        self.collapse_button.clicked.connect(partial(self.expand_requested.emit, False))
        self.update_language()

    def _add_labeled(self, layout: QHBoxLayout, key: str, widget: QWidget, stretch: int = 0, *,
                     labelled: bool = True) -> QLabel | None:
        """Add ``widget`` with its name, as a label or only as a tooltip; returns the label."""
        self._binder.bind(widget.setAccessibleName, key)
        label = None
        if labelled:
            label = self._binder.widget(QLabel, key)
            label.setBuddy(widget)
            layout.addWidget(label)
        else:
            self._binder.bind(widget.setToolTip, key)
        layout.addWidget(widget, stretch)
        return label

    # -- state ---------------------------------------------------------------------

    def _regex_error(self) -> str | None:
        """Why the filter text is not a valid regular expression, or ``None`` (also with regex off)."""
        if not self.regex_button.isChecked():
            return None
        try:
            re.compile(self.filter_input.text().strip())
        except re.error as error:
            return str(error)
        return None

    def _show_regex_error(self) -> str | None:
        error = self._regex_error()
        mark_invalid(self.filter_input, error)
        return error

    def _regex_toggled(self, checked: bool) -> None:
        if self._settings is not None:
            self._settings.setValue(TRACE_REGEX_KEY, checked)
        self._show_regex_error()
        self.filter_changed.emit()

    def current_filter(self):
        """The filter the controls describe; an invalid regex keeps the previous text filter."""
        from can_toolbox.canlog.view import FrameFilter, FrameQuery

        if self._show_regex_error() is None:
            self._last_query = FrameQuery.parse(self.filter_input.text(), regex=self.regex_button.isChecked())
        elif self._last_query is None:
            self._last_query = FrameQuery()
        channel = int(self.channel_input.currentData() or 0)
        source = self.source_input.currentData()
        return FrameFilter(
            query=self._last_query,
            channels=frozenset({channel}) if channel else frozenset(),
            sources=frozenset() if source is None else frozenset({int(source)}),
            direction=self.direction_input.currentData(),
            include_errors=self.errors_input.isChecked(),
        )

    def mode(self) -> str:
        """``"fixed"`` (one row per message at the cursor) or ``"chronological"`` (every frame)."""
        return str(self.mode_input.currentData())

    def time_mode(self) -> str:
        return str(self.time_input.currentData())

    def populate_channels(self, channels) -> None:
        self.channel_input.blockSignals(True)
        self.channel_input.clear()
        self.channel_input.addItem(self._binder.tr("All"), 0)
        for channel in channels:
            self.channel_input.addItem(f"CAN {int(channel)}", int(channel))
        self.channel_input.blockSignals(False)

    def populate_sources(self, sources) -> None:
        """Offer the logs of a merged view as ``(index, name, key)``; shown only with two or more.

        The log picked before (found again by its ``key``, not its index, which changes when logs are
        closed or reordered) stays picked while it is still among them.
        """
        sources = list(sources)
        previous = self._source_keys.get(self.source_input.currentData())
        self._source_keys = {int(index): key for index, _name, key in sources}
        self.source_input.blockSignals(True)
        self.source_input.clear()
        self.source_input.addItem(self._binder.tr("All"), None)
        for index, name, _key in sources:
            self.source_input.addItem(name, int(index))
        wanted = next((index for index, key in self._source_keys.items() if key == previous), None)
        found = self.source_input.findData(wanted) if wanted is not None else 0
        self.source_input.setCurrentIndex(max(found, 0))
        self.source_input.blockSignals(False)
        visible = len(sources) >= 2
        self.source_input.setVisible(visible)
        if self.source_label is not None:
            self.source_label.setVisible(visible)

    def set_controls_enabled(self, enabled: bool) -> None:
        for widget in (self.filter_input, self.regex_button, self.channel_input, self.source_input,
                       self.direction_input,
                       self.errors_input, self.mode_input, self.time_input, self.find_input, self.find_prev_button,
                       self.find_next_button, self.expand_button, self.collapse_button):
            widget.setEnabled(enabled)

    def restore_display_modes(self, mode: str, time_mode: str) -> None:
        """The workspace's trace mode and time display, applied before the log is read."""
        for combo, value in ((self.mode_input, mode), (self.time_input, time_mode)):
            index = combo.findData(value)
            if index >= 0:
                combo.setCurrentIndex(index)

    def filter_regex(self) -> bool:
        return self.regex_button.isChecked()

    def restore_filters(self, text: str, channel: int, direction: str, errors: bool, regex: bool = False) -> None:
        """Set the filter controls without filtering; ``regex`` is part of what the text means.

        The ``.*`` toggle is set without touching the saved preference, and the last good query is
        dropped so an invalid restored pattern cannot show the previous session's filter.
        """
        widgets = (self.channel_input, self.direction_input, self.errors_input, self.filter_input,
                   self.regex_button)
        for widget in widgets:
            widget.blockSignals(True)
        try:
            self.regex_button.setChecked(regex)
            self.filter_input.setText(text)
            self.channel_input.setCurrentIndex(max(self.channel_input.findData(channel), 0))
            self.direction_input.setCurrentIndex(max(self.direction_input.findData(direction), 0))
            self.errors_input.setChecked(errors)
        finally:
            for widget in widgets:
                widget.blockSignals(False)
        self._last_query = None
        self._show_regex_error()

    def update_language(self) -> None:
        tr = self._binder.tr
        self.errors_input.setText(tr("Errors"))
        for index, key in enumerate(("All", "Rx", "Tx")):
            self.direction_input.setItemText(index, tr(key))
        self.mode_input.setItemText(0, tr("Chronological"))
        self.mode_input.setItemText(1, tr("Fixed position"))
        self.time_input.setItemText(0, tr("Relative"))
        self.time_input.setItemText(1, tr("Absolute"))
        if self.channel_input.count():
            self.channel_input.setItemText(0, tr("All"))
        if self.source_input.count():
            self.source_input.setItemText(0, tr("All"))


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
        layout.addWidget(self.add_button)

        self.search_input.textChanged.connect(lambda _text: self._apply_filters())
        self.regex_button.toggled.connect(self._regex_toggled)
        self.tree.description_toggled.connect(self._save_columns)
        self.channel_input.currentIndexChanged.connect(lambda _index: self._apply_filters())
        self.message_input.currentIndexChanged.connect(lambda _index: self._apply_filters())
        self.tree.signal_activated.connect(self.plot_requested)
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

    def selected_refs(self):
        return self.tree.selected_refs()

    def set_controls_enabled(self, enabled: bool) -> None:
        for widget in (self.search_input, self.regex_button, self.add_button, self.channel_input,
                       self.message_input):
            widget.setEnabled(enabled)
