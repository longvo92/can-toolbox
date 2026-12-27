"""The signal panel beside the graph: groups, visibility and the values at the cursors."""

from __future__ import annotations

import json
from collections.abc import Callable

from PySide6.QtCore import (
    QAbstractItemModel,
    QEvent,
    QItemSelection,
    QItemSelectionModel,
    QMimeData,
    QModelIndex,
    QSettings,
    Qt,
    Signal,
)
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QHeaderView,
    QInputDialog,
    QMenu,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from can_toolbox.canlog.refs import SignalRef
from can_toolbox.canlog.workspace import LAYOUT_ONE_LANE, LAYOUT_SEPARATE, YRange
from can_toolbox.ui import theme as app_theme
from can_toolbox.ui.drop_preview import DropPreview, name_list
from can_toolbox.ui.graphics import MESSAGE_MIME, messages_from_mime, refs_from_mime, refs_to_mime
from can_toolbox.ui.logview.dialogs import YRangeDialog
from can_toolbox.ui.logview.signal_set import MAX_SIGNALS, Entry, Group, SignalSet
from can_toolbox.ui.settings_dialog import stat_digits
from can_toolbox.ui.widgets import TextBinder

COLUMNS = ("Signal", "Value", "y", "Value2", "Min", "Max", "Delta", "Mean", "Std")
CURSOR2_COLUMN = 3
DELTA_COLUMN = 6
# Off until the header menu turns them on: y (it mostly repeats Value) and the measured range's statistics.
OPTIONAL_COLUMNS = (2, 7, 8)
# The column set grew in 2.5; a layout saved for an older one cannot be restored.
HEADER_KEY = "graph/signal_header_v4"
LEGACY_HEADER_KEYS = ("graph/signal_header", "graph/signal_header_v2", "graph/signal_header_v3")
NAME_WIDTH = 200
# Set when the user drags the name column: that width wins over the automatic one.
USER_WIDTH_KEY = "graph/signal_name_user"
# The columns that give way, hidden in this order (each step at once) while the panel cannot show their numbers
# whole and keep the name readable. The values at the cursors are not here: they stay however narrow the panel is.
GIVE_WAY = ((4, 5), (8,), (7,), (2,), (DELTA_COLUMN,))
# The name keeps room for this many characters before a column gives way, and never less than NAME_HARD pixels.
NAME_CHARS = 12
NAME_HARD = 64
CHECK_WIDTH = 24
CELL_MARGIN = 12
MIME = "application/x-can-toolbox-signal"
GROUP_MIME = "application/x-can-toolbox-group"
EMPTY_VALUES = ("",) * 8


def _ask_y_range(parent, binder: TextBinder, low: float | None, high: float | None):
    """Ask for a fixed Y range; ``(low, high)`` or ``None`` when cancelled. The tests replace this."""
    dialog = YRangeDialog(parent, binder, low, high)
    try:
        return dialog.values() if dialog.exec() == QDialog.DialogCode.Accepted else None
    finally:
        dialog.deleteLater()


def build_y_range_menu(menu: QMenu, owner: Entry | Group, signals: SignalSet, graph, binder: TextBinder,
                       parent: QWidget | None = None) -> None:
    """Fill ``menu`` with the Y range commands of the lane of ``owner`` (a signal or a one-lane group).

    Shared by the signal list and by a right click in the lane, so both offer the same things.
    """
    tr = binder.tr
    y = owner.y_range
    shown = graph.lane_view_y(owner) if graph is not None else None

    def keep(mode: str, low: float | None, high: float | None) -> None:
        signals.set_y_range(owner, YRange(mode, low, high))
        if mode == "fixed" and graph is not None:
            graph.reapply_y_range(owner)  # also when the range is the stored one already: undo a Y zoom

    def choose_auto() -> None:
        keep("auto", y.low, y.high)
        if graph is not None:
            graph.fit_lane_y(owner)  # also when it was auto already: a manual Y zoom is undone

    def choose_fixed() -> None:
        low, high = (y.low, y.high) if y.stored else (shown if shown is not None else (None, None))
        answer = _ask_y_range(parent, binder, low, high)
        if answer is not None:
            keep("fixed", *answer)

    def store_current() -> None:
        if shown is not None and shown[0] < shown[1]:
            keep("fixed", *shown)

    auto_action = menu.addAction(tr("Auto"))
    auto_action.setCheckable(True)
    auto_action.setChecked(y.mode == "auto")
    auto_action.triggered.connect(lambda *_: choose_auto())
    fixed_action = menu.addAction(tr("Fixed…"))
    fixed_action.setCheckable(True)
    fixed_action.setChecked(y.mode == "fixed")
    fixed_action.triggered.connect(lambda *_: choose_fixed())
    menu.addSeparator()
    store_action = menu.addAction(tr("Store Current Scaling"))
    store_action.setEnabled(shown is not None)
    store_action.triggered.connect(lambda *_: store_current())
    restore_action = menu.addAction(tr("Restore"))
    restore_action.setEnabled(y.stored)
    restore_action.triggered.connect(lambda *_: keep("fixed", y.low, y.high))
    menu.addSeparator()
    default_action = menu.addAction(tr("Default All Y"))
    default_action.triggered.connect(lambda *_: signals.default_all_y())
    fit_action = menu.addAction(tr("Fit Y Including Fixed"))
    fit_action.setEnabled(shown is not None)
    fit_action.triggered.connect(lambda *_: graph.fit_lane_y(owner))


def series_tooltip(series, tr) -> str:
    """``Rpm (Engine, CAN 1)``, and for a message on several channels which others carry it."""
    if not series.other_channels:
        return series.label
    others = ", ".join(f"CAN {channel}" for channel in series.other_channels)
    return series.label + "\n" + tr("Also on {channels}: assign its DBC to one channel to choose.", channels=others)


def draw_limit_lines(signals: SignalSet, added: int, tr) -> list[str]:
    """For a drop preview: what of ``added`` new signals would be listed without being drawn."""
    if added and signals.plot_mode:
        return [tr("Only the signals selected in the list are drawn")]
    extra = added - signals.room()
    if extra <= 0:
        return []
    return [tr("A Graphics tab draws at most {count} signals; {extra} will be listed, not drawn",
               count=MAX_SIGNALS, extra=extra)]


class SignalTreeModel(QAbstractItemModel):
    """Two levels: groups, then the signals in them; loose signals sit at the root."""

    def __init__(self, signals: SignalSet, parent=None) -> None:
        super().__init__(parent)
        self.signals = signals
        self.headers = list(COLUMNS)
        # (value, y, value2, min, max, delta, mean, std) per entry, filled by the panel.
        self.values: dict[int, tuple[str, ...]] = {}
        self.missing: set[int] = set()
        # The tooltip of each entry with a series: the channel drawn and the other channels of its message.
        self.labels: dict[int, str] = {}
        self._theme = app_theme.current_theme()
        self.mono = app_theme.mono_font()
        # Translates a tooltip; the panel hands in its binder's.
        self.translate = lambda key, **_parameters: key

    # -- structure -----------------------------------------------------------------

    def rowCount(self, parent=QModelIndex()) -> int:
        if not parent.isValid():
            return len(self.signals.groups) + len(self.signals.root)
        owner = parent.internalPointer()
        return len(owner.entries) if isinstance(owner, Group) else 0

    def columnCount(self, parent=QModelIndex()) -> int:
        return len(self.headers)

    def index(self, row: int, column: int, parent=QModelIndex()) -> QModelIndex:
        if not self.hasIndex(row, column, parent):
            return QModelIndex()
        if not parent.isValid():
            groups = self.signals.groups
            item = groups[row] if row < len(groups) else self.signals.root[row - len(groups)]
            return self.createIndex(row, column, item)
        owner = parent.internalPointer()
        return self.createIndex(row, column, owner.entries[row])

    def parent(self, index: QModelIndex) -> QModelIndex:  # noqa: A003 - Qt's name
        if not index.isValid():
            return QModelIndex()
        item = index.internalPointer()
        if isinstance(item, Group):
            return QModelIndex()
        group = self.signals.group_of(item)
        if group is None:
            return QModelIndex()
        return self.createIndex(self.signals.groups.index(group), 0, group)

    def item(self, index: QModelIndex):
        return index.internalPointer() if index.isValid() else None

    def index_of(self, item) -> QModelIndex:
        if isinstance(item, Group):
            return self.createIndex(self.signals.groups.index(item), 0, item)
        group = self.signals.group_of(item)
        if group is None:
            row = len(self.signals.groups) + self.signals.root.index(item)
            return self.createIndex(row, 0, item)
        return self.createIndex(group.entries.index(item), 0, item)

    # -- data ----------------------------------------------------------------------

    def headerData(self, section: int, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.headers[section]
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.TextAlignmentRole and section:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        item = index.internalPointer()
        column = index.column()
        if isinstance(item, Group):
            if role == Qt.ItemDataRole.DisplayRole and column == 0:
                # A group that draws its signals over each other in one lane says so.
                return f"{item.name}  ({len(item.entries)})" + (
                    "  ≡" if item.layout == LAYOUT_ONE_LANE else "")
            if role == Qt.ItemDataRole.ToolTipRole and column == 0 and item.layout == LAYOUT_ONE_LANE:
                return self.translate("Drawn in one lane")
            if role == Qt.ItemDataRole.CheckStateRole and column == 0:
                return self._group_check_state(item)
            if role == Qt.ItemDataRole.BackgroundRole:
                # The whole row is tinted, so a group reads as a band, not a line.
                return QBrush(QColor(self._theme.group_row))
            if role == Qt.ItemDataRole.FontRole and column == 0:
                font = QFont()
                font.setBold(True)
                return font
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            if column == 0:
                return item.ref.signal
            return self.values.get(id(item), EMPTY_VALUES)[column - 1]
        if role == Qt.ItemDataRole.CheckStateRole and column == 0:
            if self.signals.plot_mode:
                return Qt.CheckState.Checked  # the selection decides instead
            return Qt.CheckState.Checked if item.visible else Qt.CheckState.Unchecked
        if role == Qt.ItemDataRole.ForegroundRole and column == 0:
            if id(item) in self.missing:
                return QColor(self._theme.disabled_text)
            curves = self._theme.curves
            return QColor(curves[item.color_index % len(curves)])
        if role == Qt.ItemDataRole.ToolTipRole:
            if id(item) in self.missing:
                return f"{item.ref.label} — not in this log"
            label = self.labels.get(id(item), item.ref.label)
            value = self.values.get(id(item), EMPTY_VALUES)[column - 1] if column else ""
            # A narrow panel cuts the value: the whole one is here.
            return f"{item.ref.signal}: {value}\n{label}" if value else label
        if role == Qt.ItemDataRole.TextAlignmentRole and column:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.FontRole and column:
            return self.mono
        if role == Qt.ItemDataRole.UserRole:
            return item.ref
        return None

    def _group_check_state(self, group: Group):
        if self.signals.plot_mode:
            return Qt.CheckState.Checked
        if not group.entries:
            return Qt.CheckState.Unchecked
        visible = sum(entry.visible for entry in group.entries)
        if visible == len(group.entries):
            return Qt.CheckState.Checked
        return Qt.CheckState.Unchecked if visible == 0 else Qt.CheckState.PartiallyChecked

    def setData(self, index: QModelIndex, value, role=Qt.ItemDataRole.CheckStateRole) -> bool:
        if not index.isValid() or role != Qt.ItemDataRole.CheckStateRole or index.column():
            return False
        if self.signals.plot_mode:
            return False  # ticking a box means nothing while the selection decides
        checked = Qt.CheckState(value) == Qt.CheckState.Checked
        item = index.internalPointer()
        if isinstance(item, Group):
            self.signals.set_group_visible(item, checked)
        else:
            self.signals.set_visible(item, checked)
        return True

    def flags(self, index: QModelIndex):
        if not index.isValid():
            return Qt.ItemFlag.ItemIsDropEnabled
        flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsDragEnabled
        if not index.column() and not self.signals.plot_mode:
            flags |= Qt.ItemFlag.ItemIsUserCheckable
        if isinstance(index.internalPointer(), Group):
            flags |= Qt.ItemFlag.ItemIsDropEnabled
        return flags

    def apply_theme(self, theme) -> None:
        self._theme = theme
        self.refresh()

    def refresh(self) -> None:
        top = self.index(0, 0)
        if self.rowCount():
            self.dataChanged.emit(top, self.index(self.rowCount() - 1, self.columnCount() - 1),
                                  [Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ForegroundRole])
        for row, group in enumerate(self.signals.groups):
            if group.entries:
                parent = self.createIndex(row, 0, group)
                self.dataChanged.emit(self.index(0, 0, parent),
                                      self.index(len(group.entries) - 1, self.columnCount() - 1, parent))

    # -- drag & drop ---------------------------------------------------------------

    def supportedDropActions(self):
        return Qt.DropAction.MoveAction | Qt.DropAction.CopyAction

    def mimeTypes(self) -> list[str]:
        return [MIME, GROUP_MIME, MESSAGE_MIME]

    def mimeData(self, indexes):
        """The selected signals; with only group headers selected, the group names in list order."""
        items = [index.internalPointer() for index in indexes if index.column() == 0]
        entries = [item for item in items if isinstance(item, Entry)]
        groups = [group for group in self.signals.groups if group in items]
        if groups and not entries:
            data = QMimeData()
            data.setData(GROUP_MIME, json.dumps([group.name for group in groups]).encode())
            return data
        return refs_to_mime([entry.ref for entry in entries])

    def _drop_groups(self, data, row: int, parent) -> bool:
        """Reorder dragged groups; only a drop between top-level rows (or below them all) counts."""
        if parent.isValid():
            return False
        try:
            names = json.loads(bytes(data.data(GROUP_MIME)).decode())
        except ValueError:
            return False
        groups = [group for name in names if isinstance(name, str) and (group := self.signals.group_named(name))]
        if not groups:
            return False
        position = len(self.signals.groups) if row < 0 else min(row, len(self.signals.groups))
        self.beginResetModel()
        try:
            self.signals.move_groups(groups, position)
        finally:
            self.endResetModel()
        return True

    @staticmethod
    def _message_refs(drop) -> list[SignalRef]:
        return [SignalRef(drop.channel, drop.key, drop.message, name).follow() for name in drop.signals]

    def describe_drop(self, data) -> list[str]:
        """What :meth:`dropMimeData` will do with signals or messages dragged in from outside the list."""
        tr = self.translate
        lines = []
        planned: set = set()
        for drop in messages_from_mime(data):
            fresh = [ref for ref in self._message_refs(drop)
                     if ref not in planned and self.signals.entry_for(ref) is None]
            planned.update(fresh)
            lines.append(tr("Add {count} signals of {message} as a group", count=len(fresh), message=drop.message)
                         if fresh else tr("All signals of {message} are already in the list.", message=drop.message))
        refs = [ref for ref in dict.fromkeys(refs_from_mime(data)) if ref not in planned]
        new = [ref.signal for ref in refs if self.signals.entry_for(ref) is None]
        known = [ref.signal for ref in refs if self.signals.entry_for(ref) is not None]
        if new:
            lines.append(tr("Add to the signal list: {names}", names=name_list(new, tr)))
        if known:
            lines.append(tr("Move in the list: {names}", names=name_list(known, tr)))
        return lines + draw_limit_lines(self.signals, len(planned) + len(new), tr)

    def dropMimeData(self, data, action, row, _column, parent) -> bool:
        if data.hasFormat(GROUP_MIME):
            return self._drop_groups(data, row, parent)
        refs = refs_from_mime(data)
        drops = messages_from_mime(data)
        if drops:
            self.beginResetModel()
            try:
                for drop in drops:
                    self.signals.add_message(drop.message, self._message_refs(drop))
            finally:
                self.endResetModel()
        if not refs:
            return bool(drops)
        owner = parent.internalPointer() if parent.isValid() else None
        group = owner if isinstance(owner, Group) else self.signals.group_of(owner) if owner else None
        known = [entry for ref in refs if (entry := self.signals.entry_for(ref))]
        position = None if row < 0 else row
        if position is not None and group is None:
            # Top-level rows count the groups first; the root list does not.
            position = max(0, position - len(self.signals.groups))
        self.beginResetModel()
        try:
            with self.signals.batch():
                if known:
                    self.signals.move(known, group, position)
                for ref in refs:
                    if self.signals.entry_for(ref) is None:
                        self.signals.add(ref, group)
        finally:
            self.endResetModel()
        return True


class SignalPanel(QWidget):
    """The list beside the graph: groups, visibility checkboxes and cursor values."""

    add_requested = Signal()
    focus_changed = Signal(object)

    def __init__(self, signals: SignalSet, binder: TextBinder, settings: QSettings,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._binder = binder
        self._settings = settings
        self.signals = signals
        self.series_for: Callable[[object], object] | None = None
        self.pending: Callable[[object], bool] | None = None
        self.graph = None  # the GraphPanel, set by the window: the Y Range menu reads the lane's view
        self._cursors = (0.0, 0.0)
        self._measuring = False
        self._range = (0.0, 0.0)

        self.model = SignalTreeModel(signals, self)
        self.model.translate = binder.tr
        self.view = QTreeView(self)
        self.view.setModel(self.model)
        self.view.setUniformRowHeights(True)
        self.view.setAlternatingRowColors(True)
        self.view.setAllColumnsShowFocus(True)
        self.view.setRootIsDecorated(True)
        self.view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.view.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.view.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.view.setAcceptDrops(True)
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._show_menu)
        self.view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        # Ctrl+C copies the selected names; the view's own copy would take only the current cell.
        self.view.installEventFilter(self)

        header = self.view.header()
        # The panel sizes the value columns itself (_fit_columns); the name column is the one the user drags.
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(CHECK_WIDTH)
        header.resizeSection(0, NAME_WIDTH)
        self._fitting = False  # true while the panel itself resizes a column
        self._user_width = False
        self._widest: dict[int, tuple[int, int]] = {}  # per value column, so live values do not make the name jump
        self._squeezed: set[int] = set()  # hidden for lack of room only: still part of the user's choice
        self._saving = False  # true while those are shown again for the header to be saved
        for column in OPTIONAL_COLUMNS:
            self.view.setColumnHidden(column, True)
        self.setMinimumWidth(260)
        header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header.customContextMenuRequested.connect(self._show_header_menu)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.view)

        signals.changed.connect(self._rebuild)
        # A model reset collapses every group in the view: whoever resets (a drop does, inside its own reset) gets
        # the groups back as the user left them, and what the user opens or closes is remembered in the group.
        self._restoring = False
        self.model.modelReset.connect(self._restore_expansion)
        self.view.expanded.connect(lambda index: self._expanded_by_user(index, True))
        self.view.collapsed.connect(lambda index: self._expanded_by_user(index, False))
        self.view.selectionModel().selectionChanged.connect(self._selection_changed)
        app_theme.manager.changed.connect(self.model.apply_theme)
        self.update_language()
        self._restore_header()
        self._apply_measure_columns()
        self.view.viewport().installEventFilter(self)
        self._drop_overlay = DropPreview(self.view)

    # -- state ---------------------------------------------------------------------

    def set_series_lookup(self, lookup: Callable[[object], object] | None,
                          pending: Callable[[object], bool] | None = None) -> None:
        """``lookup(ref)`` returns the series for a signal, or ``None`` if the log has none;
        ``pending(ref)`` says it is still being decoded, so it is not greyed out yet."""
        self.series_for = lookup
        self.pending = pending
        self.refresh_values()

    def set_cursors(self, first: float, second: float, measuring: bool, *, refresh: bool = True) -> None:
        self._cursors = (first, second)
        if measuring != self._measuring:
            self._measuring = measuring
            self._apply_measure_columns()
        if refresh:
            self.refresh_values()

    def set_view_state(self, lookup, pending, cursors: tuple[float, float], measuring: bool,
                       time_range: tuple[float, float]) -> None:
        """Series lookup, cursors and time range at once: one recomputation instead of three."""
        self.series_for = lookup
        self.pending = pending
        self._range = time_range
        self.set_cursors(*cursors, measuring)

    def set_range(self, low: float, high: float) -> None:
        if (low, high) == self._range:  # already worked out for this range (set_view_state)
            return
        self._range = (low, high)
        self.refresh_values()

    def _restore_expansion(self) -> None:
        self._restoring = True
        try:
            for row, group in enumerate(self.signals.groups):
                self.view.setExpanded(self.model.index(row, 0), group.expanded)
        finally:
            self._restoring = False

    def _expanded_by_user(self, index, expanded: bool) -> None:
        owner = index.internalPointer() if index.isValid() else None
        if not self._restoring and isinstance(owner, Group):
            owner.expanded = expanded

    def _rebuild(self) -> None:
        self._widest.clear()
        self.model.beginResetModel()
        self.model.endResetModel()  # modelReset puts the groups back open or closed
        # Resetting the model clears the view's selection without saying so, which
        # would make the next Ctrl+click start from nothing. Put it back silently.
        chosen = self.signals.selection()
        if chosen:
            selection_model = self.view.selectionModel()
            blocked = selection_model.blockSignals(True)
            try:
                self.select_entries(chosen)
            finally:
                selection_model.blockSignals(blocked)
        self.refresh_values()

    def refresh_values(self) -> None:
        """Recompute the value columns; min and max follow the cursors or the view."""
        first, second = self._cursors
        low, high = (min(first, second), max(first, second)) if self._measuring else self._range
        values: dict[int, tuple[str, ...]] = {}
        missing: set[int] = set()
        labels: dict[int, str] = {}
        for entry in self.signals.entries():
            series = self.series_for(entry.ref) if self.series_for else None
            # No samples means the active log does not carry this signal.
            if series is None or not len(series.time):
                if series is not None or not (self.pending and self.pending(entry.ref)):
                    missing.add(id(entry))
                values[id(entry)] = EMPTY_VALUES
                continue
            labels[id(entry)] = series_tooltip(series, self._binder.tr)
            start = series.value_at(first)
            delta = ""
            if self._measuring:
                stop = series.value_at(second)
                if start is not None and stop is not None:
                    delta = f"{stop - start:.6g}"
            extrema = series.extrema(low, high) if high > low else None
            statistics = series.mean_std(low, high) if high > low else None
            digits = stat_digits(self._settings)
            values[id(entry)] = (
                series.text_at(first),
                # y is the plain number behind Value, which may read as a named value.
                f"{start:.6g}" if start is not None else "",
                series.text_at(second) if self._measuring else "",
                f"{extrema[0]:.6g}" if extrema else "",
                f"{extrema[1]:.6g}" if extrema else "",
                delta,
                f"{statistics[0]:.{digits}f}" if statistics else "",
                f"{statistics[1]:.{digits}f}" if statistics else "",
            )
        self.model.values = values
        self.model.missing = missing
        self.model.labels = labels
        self.model.refresh()
        self._fit_columns()

    # -- column widths -------------------------------------------------------------

    def _natural_width(self, column: int, metrics: QFontMetrics, limit: int) -> int:
        """Wide enough for every number; a named value may be cut at ``limit`` so it does not push the name out."""
        texts = [row[column - 1] for row in self.model.values.values()]
        numbers = max((metrics.horizontalAdvance(text) for text in texts if text[:1] in tuple("-+0123456789")),
                      default=0)
        widest = max((metrics.horizontalAdvance(text) for text in texts), default=0)
        seen_numbers, seen_widest = self._widest.get(column, (0, 0))
        numbers, widest = max(numbers, seen_numbers), max(widest, seen_widest)
        self._widest[column] = numbers, widest
        # Qt's sectionSizeHint is 0 for a hidden section: a squeezed column would look narrow enough to come back.
        header = self.view.header().sectionSizeFromContents(column).width()
        return max(numbers + CELL_MARGIN, min(widest + CELL_MARGIN, limit), header)

    def _chosen(self, column: int) -> bool:
        """The column is part of the user's choice, whether or not there is room for it right now."""
        return column in self._squeezed or not self.view.isColumnHidden(column)

    def _fit_columns(self) -> None:
        """Give the value columns what they need and the name the rest. When that leaves the name too little, whole
        columns give way (never a cut number) until it fits again; a name width the user dragged stays."""
        total = self.view.viewport().width()
        if not self.view.isVisible() or total <= 0 or self._saving:
            return
        metrics = QFontMetrics(self.model.mono)
        columns = [column for column in range(1, len(COLUMNS)) if self._chosen(column)]
        widths = {column: self._natural_width(column, metrics, total // 3) for column in columns}
        if self._user_width:
            keep = self.view.header().sectionSize(0)
        else:
            text = QFontMetrics(self.view.font()).horizontalAdvance("n") * NAME_CHARS
            keep = self.view.indentation() + CHECK_WIDTH + text + CELL_MARGIN
        squeezed: set[int] = set()
        for step in GIVE_WAY:
            if keep + sum(width for column, width in widths.items() if column not in squeezed) <= total:
                break
            squeezed.update(column for column in step if column in widths)
        for column in squeezed:
            del widths[column]
        if not self._user_width:
            widths[0] = max(total - sum(widths.values()), NAME_HARD)
        self._squeeze(squeezed)
        self._resize_sections(widths)

    def _squeeze(self, columns: set[int]) -> None:
        """Hide ``columns`` for lack of room and bring back the ones that were hidden for it before."""
        fitting, self._fitting = self._fitting, True
        try:
            for column in self._squeezed - columns:
                self.view.setColumnHidden(column, False)
            for column in columns:
                self.view.setColumnHidden(column, True)
            self._squeezed = set(columns)
        finally:
            self._fitting = fitting

    def _resize_sections(self, widths: dict[int, int]) -> None:
        header = self.view.header()
        self._fitting = True
        try:
            for column, width in widths.items():
                if header.sectionSize(column) != width:
                    header.resizeSection(column, width)
        finally:
            self._fitting = False

    def _apply_measure_columns(self) -> None:
        """Value2 and Delta only mean something while measuring."""
        for column in (CURSOR2_COLUMN, DELTA_COLUMN):
            self._squeezed.discard(column)
            self.view.setColumnHidden(column, not self._measuring)
        self._fit_columns()

    def update_language(self) -> None:
        self.model.headers = [self._binder.tr(column) for column in COLUMNS]
        self.model.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, len(COLUMNS) - 1)

    # -- selection -----------------------------------------------------------------

    def selected_entries(self) -> list[Entry]:
        items = [self.model.item(index) for index in self.view.selectedIndexes() if index.column() == 0]
        return [item for item in items if isinstance(item, Entry)]

    def selected_groups(self) -> list[Group]:
        items = [self.model.item(index) for index in self.view.selectedIndexes() if index.column() == 0]
        return [item for item in items if isinstance(item, Group)]

    def _selected_in_order(self) -> list[Entry | Group]:
        """The selected rows as the list shows them: each group, then its signals, then the loose signals."""
        chosen = {id(self.model.item(index)) for index in self.view.selectedIndexes() if index.column() == 0}
        rows: list[Entry | Group] = []
        for group in self.signals.groups:
            rows.extend(item for item in (group, *group.entries) if id(item) in chosen)
        rows.extend(entry for entry in self.signals.root if id(entry) in chosen)
        return rows

    def selected_names(self) -> list[str]:
        """The names of the selected rows: a signal's name, a group's name."""
        return [item.name if isinstance(item, Group) else item.ref.signal for item in self._selected_in_order()]

    def selected_rows(self) -> list[list[str]]:
        """The visible columns of every selected row as shown, in the order the header shows them."""
        header = self.view.header()
        columns = [header.logicalIndex(visual) for visual in range(header.count())]
        columns = [column for column in columns if self._chosen(column)]
        rows = []
        for item in self._selected_in_order():
            index = self.model.index_of(item)
            rows.append([str(self.model.data(index.siblingAtColumn(column)) or "") for column in columns])
        return rows

    def copy_names(self) -> None:
        """The selected names to the clipboard, one per line; nothing selected leaves the clipboard alone."""
        names = self.selected_names()
        if names:
            QApplication.clipboard().setText("\n".join(names))

    def copy_rows(self) -> None:
        """The selected rows to the clipboard, tab-separated, one per line (pastes into a spreadsheet)."""
        rows = self.selected_rows()
        if rows:
            QApplication.clipboard().setText("\n".join("\t".join(row) for row in rows))

    def eventFilter(self, watched, event) -> bool:
        if watched is self.view.viewport() and event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            self._widest.clear()
            self._fit_columns()
        # A move within the list shows where it lands; what comes from outside is also said in words.
        if watched is self.view.viewport() and event.type() == QEvent.Type.DragEnter \
                and event.source() is not self.view and (lines := self.model.describe_drop(event.mimeData())):
            self._drop_overlay.show_lines(lines)
        if watched is self.view and event.type() == QEvent.Type.KeyPress \
                and event.matches(QKeySequence.StandardKey.Copy):
            self.copy_names()
            return True
        return super().eventFilter(watched, event)

    def current_group(self) -> Group | None:
        """Where Add Signals… puts what it adds."""
        groups = self.selected_groups()
        if groups:
            return groups[0]
        entries = self.selected_entries()
        return self.signals.group_of(entries[0]) if entries else None

    def _selection_changed(self, *_args) -> None:
        entries = self.selected_entries()
        self.signals.set_selection(entries)
        self.focus_changed.emit(entries[0].ref if entries else None)

    @property
    def plot_mode(self) -> bool:
        return self.signals.plot_mode

    def set_plot_mode(self, enabled: bool, entries=None) -> None:
        """CANoe's Ctrl+click behaviour: the selection is what the graph shows.

        Turning it on ticks every checkbox and stops them doing anything, so the
        two ways of choosing lanes never fight over the same rows. ``entries``
        names the rows to draw when the caller knows them — a workspace being
        reopened — instead of reading a selection the rebuild may have cleared.
        """
        chosen = self.selected_entries() if entries is None else list(entries)
        self.signals.set_plot_mode(enabled, chosen)
        if enabled and chosen:
            self.select_entries(chosen)

    def select_groups(self, groups) -> None:
        """Select these group rows, e.g. after they moved."""
        selection = QItemSelection()
        for group in groups:
            index = self.model.index_of(group)
            selection.select(index, index.siblingAtColumn(len(COLUMNS) - 1))
        mode = QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows
        self.view.selectionModel().select(selection, mode)

    def select_entries(self, entries) -> None:
        """Select these rows, e.g. the ones a workspace had plotted."""
        selection = QItemSelection()
        for entry in entries:
            index = self.model.index_of(entry)
            selection.select(index, index.siblingAtColumn(len(COLUMNS) - 1))
        mode = QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows
        self.view.selectionModel().select(selection, mode)

    # -- menus ---------------------------------------------------------------------

    def _show_header_menu(self, point) -> None:
        menu = QMenu(self)
        for column in range(1, len(COLUMNS)):
            action = menu.addAction(self.model.headers[column])
            action.setCheckable(True)
            action.setChecked(self._chosen(column))
            action.setData(column)
        chosen = menu.exec(self.view.header().mapToGlobal(point))
        if chosen is not None:
            self._squeezed.discard(int(chosen.data()))
            self.view.setColumnHidden(int(chosen.data()), not chosen.isChecked())
            self._fit_columns()
            self._save_header()

    def _show_menu(self, point) -> None:
        tr = self._binder.tr
        entries = self.selected_entries()
        groups = self.selected_groups()
        menu = QMenu(self)
        copy_names_action = menu.addAction(tr("Copy Name"))
        copy_names_action.setShortcut(QKeySequence(QKeySequence.StandardKey.Copy))  # shown only: the view takes it
        copy_names_action.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
        copy_rows_action = menu.addAction(tr("Copy"))
        for action in (copy_names_action, copy_rows_action):
            action.setEnabled(bool(entries or groups))
        menu.addSeparator()
        add_action = menu.addAction(tr("Add Signals…"))
        new_group_action = menu.addAction(tr("New Group"))
        rename_action = menu.addAction(tr("Rename"))
        rename_action.setEnabled(len(groups) == 1)
        delete_action = menu.addAction(tr("Delete"))
        delete_action.setEnabled(bool(entries or groups))

        layouts = {}
        if groups:
            menu.addSeparator()
            layout_menu = menu.addMenu(tr("Layout"))
            current = {group.layout for group in groups}
            for layout, key in ((LAYOUT_SEPARATE, "Separate Lanes"), (LAYOUT_ONE_LANE, "One Lane")):
                action = layout_menu.addAction(tr(key))
                action.setCheckable(True)
                action.setChecked(current == {layout})
                layouts[action] = layout

        y_owner = self._y_range_owner(entries, groups)
        y_menu = menu.addMenu(tr("Y Range"))
        y_menu.setEnabled(y_owner is not None)
        if y_owner is not None:
            build_y_range_menu(y_menu, y_owner, self.signals, self.graph, self._binder, self)

        shifts = {}
        if groups:
            menu.addSeparator()
            for where, key in (("up", "Move Up"), ("down", "Move Down"),
                               ("top", "Move to Top"), ("bottom", "Move to Bottom")):
                action = menu.addAction(tr(key))
                # Off at the edge: the move would change nothing.
                action.setEnabled(self.signals.shifted_groups(groups, where) != self.signals.groups)
                shifts[action] = where
            menu.addSeparator()

        move_menu = menu.addMenu(tr("Move to Group"))
        move_menu.setEnabled(bool(entries))
        move_targets = {}
        for group in self.signals.groups:
            move_targets[move_menu.addAction(group.name)] = group
        move_menu.addSeparator()
        to_root_action = move_menu.addAction(tr("No group"))

        menu.addSeparator()
        plot_mode_action = menu.addAction(tr("Ctrl+click plot mode"))
        plot_mode_action.setCheckable(True)
        plot_mode_action.setChecked(self.plot_mode)
        menu.addSeparator()
        expand_action = menu.addAction(tr("Expand All"))
        collapse_action = menu.addAction(tr("Collapse All"))

        chosen = self._exec_menu(menu, self.view.viewport().mapToGlobal(point))
        if chosen is None:
            return
        if chosen is copy_names_action:
            self.copy_names()
        elif chosen is copy_rows_action:
            self.copy_rows()
        elif chosen is add_action:
            self.add_requested.emit()
        elif chosen is new_group_action:
            self._new_group(entries)
        elif chosen is rename_action:
            self._rename_group(groups[0])
        elif chosen is delete_action:
            self._delete(entries, groups)
        elif chosen in layouts:
            for group in groups:
                self.signals.set_layout(group, layouts[chosen])
            self.select_groups(groups)
        elif chosen in shifts:
            self.signals.shift_groups(groups, shifts[chosen])
            self.select_groups(groups)
        elif chosen in move_targets:
            self.signals.move(entries, move_targets[chosen])
        elif chosen is to_root_action:
            self.signals.move(entries, None)
        elif chosen is plot_mode_action:
            self.set_plot_mode(chosen.isChecked())
        elif chosen is expand_action:
            self._set_all_expanded(True)
        elif chosen is collapse_action:
            self._set_all_expanded(False)

    def _y_range_owner(self, entries, groups) -> Entry | Group | None:
        """What a Y range belongs to: one signal of its own lane, or one group drawn as a single lane."""
        if len(groups) == 1 and not entries:
            return groups[0] if groups[0].layout == LAYOUT_ONE_LANE else None
        if len(entries) == 1 and not groups:
            group = self.signals.group_of(entries[0])
            return None if group is not None and group.layout == LAYOUT_ONE_LANE else entries[0]
        return None

    def _exec_menu(self, menu: QMenu, position):
        """Run the context menu and return the chosen action; the tests replace this."""
        return menu.exec(position)

    def _new_group(self, entries) -> None:
        name, accepted = QInputDialog.getText(self, self._binder.tr("New Group"), self._binder.tr("Group name"),
                                              text=self._binder.tr("Group"))
        if not accepted or not name.strip():
            return
        group = self.signals.new_group(name.strip())
        if entries:
            self.signals.move(entries, group)

    def _rename_group(self, group: Group) -> None:
        name, accepted = QInputDialog.getText(self, self._binder.tr("Rename"), self._binder.tr("Group name"),
                                              text=group.name)
        if accepted and name.strip():
            self.signals.rename_group(group, name.strip())

    def _delete(self, entries, groups) -> None:
        if entries:
            self.signals.remove(entries)
        for group in groups:
            self.signals.delete_group(group)

    def _set_all_expanded(self, expanded: bool) -> None:
        for group in self.signals.groups:
            group.expanded = expanded
        for row in range(len(self.signals.groups)):
            self.view.setExpanded(self.model.index(row, 0), expanded)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self._delete(self.selected_entries(), self.selected_groups())
            event.accept()
            return
        super().keyPressEvent(event)

    # -- header state --------------------------------------------------------------

    def _restore_header(self) -> None:
        # A layout saved for an older column set cannot describe the new one.
        for key in LEGACY_HEADER_KEYS:
            self._settings.remove(key)
        state = self._settings.value(HEADER_KEY)
        if state:
            self.view.header().restoreState(state)
        # A layout saved before the panel fitted its columns: a name width other than the default was dragged.
        dragged = bool(state) and self.view.header().sectionSize(0) != NAME_WIDTH
        self._user_width = self._settings.value(USER_WIDTH_KEY, dragged, type=bool)
        self.view.header().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)  # restoreState brings the old modes back
        self.view.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        self.view.header().sectionResized.connect(self._section_resized)
        self.view.header().sectionMoved.connect(lambda *_args: self._save_header())

    def _section_resized(self, column: int, _old: int, _new: int) -> None:
        if self._fitting:
            return
        if column == 0:
            self._user_width = True
        self._save_header()

    def _save_header(self) -> None:
        # Saved with the columns that only gave way for lack of room shown: the choice is the user's.
        # Showing them can bring a scroll bar in, and the resize that follows must not hide them mid-save.
        squeezed, self._saving = set(self._squeezed), True
        try:
            self._squeeze(set())
            self._settings.setValue(HEADER_KEY, self.view.header().saveState())
            self._squeeze(squeezed)
        finally:
            self._saving = False
        self._settings.setValue(USER_WIDTH_KEY, self._user_width)
