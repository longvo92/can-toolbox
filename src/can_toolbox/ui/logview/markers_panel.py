"""The Markers panel and the dialog that names, colours and times one marker."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QKeyEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QColorDialog,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from can_toolbox.canlog.markers import MarkerOrigin, MarkerSet
from can_toolbox.ui import theme as app_theme
from can_toolbox.ui.widgets import TextBinder, compact_rows

COLUMNS = ("Show", "Name", "Time (s)", "Group", "Comment", "Origin")
SHOW_COLUMN = 0
TIME_COLUMN = 2
ID_ROLE = Qt.ItemDataRole.UserRole
TIME_LIMIT_S = 1e9


@dataclass(frozen=True)
class MarkerFields:
    """What the marker dialog collected; ``color`` is ``None`` for the theme's colour."""

    name: str
    seconds: float
    color: str | None
    comment: str
    group: str


class MarkerDialog(QDialog):
    """Create or edit a marker: name, time, colour, group and comment."""

    def __init__(self, parent, binder: TextBinder, marker=None, seconds: float = 0.0, *,
                 seconds_of: Callable[[int], float] | None = None) -> None:
        super().__init__(parent)
        tr = binder.tr
        self._color: str | None = None if marker is None else marker.color
        self.setWindowTitle(tr("New Marker") if marker is None else tr("Edit Marker"))
        self.name_input = QLineEdit("" if marker is None else marker.name)
        self.name_input.setPlaceholderText(tr("Marker"))
        self.time_input = QDoubleSpinBox()
        self.time_input.setDecimals(6)
        self.time_input.setRange(-TIME_LIMIT_S, TIME_LIMIT_S)
        self.time_input.setSuffix(" s")
        if marker is not None and seconds_of is not None:
            seconds = seconds_of(marker.time_ns)
        self.time_input.setValue(seconds)
        # A locked marker keeps its time; the other fields stay editable.
        self.time_input.setEnabled(marker is None or not marker.locked)
        self.group_input = QLineEdit("" if marker is None else marker.group)
        self.comment_input = QPlainTextEdit("" if marker is None else marker.comment)
        self.comment_input.setFixedHeight(72)
        self.color_button = QPushButton()
        self.color_button.clicked.connect(self._choose_color)
        self.reset_button = QPushButton(tr("Theme colour"))
        self.reset_button.clicked.connect(self._reset_color)
        colors = QHBoxLayout()
        colors.addWidget(self.color_button, 1)
        colors.addWidget(self.reset_button)
        self._tr = tr
        self._show_color()

        form = QFormLayout()
        form.addRow(tr("Name"), self.name_input)
        form.addRow(tr("Time"), self.time_input)
        form.addRow(tr("Colour"), colors)
        form.addRow(tr("Group"), self.group_input)
        form.addRow(tr("Comment"), self.comment_input)
        buttons = QDialogButtonBox()
        buttons.addButton(QDialogButtonBox.StandardButton.Ok).setText(tr("OK"))
        buttons.addButton(QDialogButtonBox.StandardButton.Cancel).setText(tr("Cancel"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)
        self.name_input.setFocus()

    def _show_color(self) -> None:
        # The swatch is data the user picked, not an app colour: it takes the chosen value as it is.
        if self._color is None:
            self.color_button.setText(self._tr("Theme colour"))
            self.color_button.setStyleSheet("")
        else:
            self.color_button.setText(self._color)
            self.color_button.setStyleSheet(f"border-left: 14px solid {self._color};")

    def _choose_color(self) -> None:
        chosen = QColorDialog.getColor(QColor(self._color or app_theme.manager.theme.marker), self, self._tr("Colour"))
        if chosen.isValid():
            self._color = chosen.name().upper()
            self._show_color()

    def _reset_color(self) -> None:
        self._color = None
        self._show_color()

    def set_color(self, color: str | None) -> None:
        """Pick the colour without the colour dialog (tests, scripts)."""
        self._color = color
        self._show_color()

    def fields(self) -> MarkerFields:
        return MarkerFields(
            name=self.name_input.text().strip(),
            seconds=float(self.time_input.value()),
            color=self._color,
            comment=self.comment_input.toPlainText(),
            group=self.group_input.text().strip(),
        )


class MarkersPanel(QWidget):
    """One row per marker: show or hide it, jump to it, edit it, measure between two."""

    go_to_requested = Signal(int)
    edit_requested = Signal(int)
    delete_requested = Signal(list)
    visible_requested = Signal(list, bool)
    measure_requested = Signal(int, int)
    new_requested = Signal()
    delete_all_requested = Signal()
    show_all_requested = Signal()

    def __init__(self, binder: TextBinder, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._binder = binder
        self._refreshing = False
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.verticalHeader().hide()
        compact_rows(self.table)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(COLUMNS.index("Comment"), QHeaderView.ResizeMode.Stretch)

        self.new_button = binder.widget(QPushButton, "New…")
        self.edit_button = binder.widget(QPushButton, "Edit…")
        self.delete_button = binder.widget(QPushButton, "Delete")
        self.delete_all_button = binder.widget(QPushButton, "Delete All")
        self.show_all_button = binder.widget(QPushButton, "Show All")
        self.measure_button = binder.widget(QPushButton, "Measure Δt")
        buttons = QHBoxLayout()
        for button in (self.new_button, self.edit_button, self.delete_button, self.delete_all_button,
                       self.show_all_button, self.measure_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(buttons)
        layout.addWidget(self.table)

        self.table.itemDoubleClicked.connect(self._double_clicked)
        self.table.itemChanged.connect(self._item_changed)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        self.new_button.clicked.connect(self.new_requested)
        self.edit_button.clicked.connect(self._edit)
        self.delete_button.clicked.connect(self._delete)
        self.delete_all_button.clicked.connect(self.delete_all_requested)
        self.show_all_button.clicked.connect(self.show_all_requested)
        self.measure_button.clicked.connect(self._measure)
        self.update_language()

    def update_language(self) -> None:
        self.table.setHorizontalHeaderLabels([self._binder.tr(column) for column in COLUMNS])

    # -- contents ------------------------------------------------------------------

    def set_markers(self, markers: MarkerSet, seconds_of: Callable[[int], float],
                    source_name: Callable[[int | None], str]) -> None:
        """List ``markers``; ``seconds_of`` maps a marker's ns to the graph's seconds, ``source_name`` a source index to a name."""
        selected = set(self.selected_ids())
        self._refreshing = True
        try:
            self.table.setRowCount(len(markers))
            mono = app_theme.mono_font()
            for row, marker in enumerate(markers.markers):
                user = marker.origin is MarkerOrigin.USER
                cells = (
                    "", marker.name, f"{seconds_of(marker.time_ns):.6f}", marker.group,
                    marker.comment.replace("\n", " "), self._binder.tr("User") if user else source_name(marker.source),
                )
                for column, text in enumerate(cells):
                    item = QTableWidgetItem(text)
                    item.setData(ID_ROLE, marker.id)
                    flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
                    if column == SHOW_COLUMN:
                        flags |= Qt.ItemFlag.ItemIsUserCheckable
                        item.setCheckState(Qt.CheckState.Checked if marker.visible else Qt.CheckState.Unchecked)
                    item.setFlags(flags)
                    if column == TIME_COLUMN:
                        item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                        item.setFont(mono)
                    self.table.setItem(row, column, item)
                if marker.id in selected:
                    self.table.selectRow(row)
        finally:
            self._refreshing = False
        self._update_buttons()

    def selected_ids(self) -> list[int]:
        rows = sorted({index.row() for index in self.table.selectionModel().selectedRows()})
        return [int(self.table.item(row, 1).data(ID_ROLE)) for row in rows]

    def _update_buttons(self) -> None:
        count = len(self.selected_ids())
        self.edit_button.setEnabled(count == 1)
        self.delete_button.setEnabled(count > 0)
        self.measure_button.setEnabled(count == 2)

    # -- actions -------------------------------------------------------------------

    def _double_clicked(self, item) -> None:
        self.go_to_requested.emit(int(item.data(ID_ROLE)))

    def _item_changed(self, item) -> None:
        if self._refreshing or item.column() != SHOW_COLUMN:
            return
        self.visible_requested.emit([int(item.data(ID_ROLE))], item.checkState() == Qt.CheckState.Checked)

    def _edit(self) -> None:
        ids = self.selected_ids()
        if len(ids) == 1:
            self.edit_requested.emit(ids[0])

    def _delete(self) -> None:
        ids = self.selected_ids()
        if ids:
            self.delete_requested.emit(ids)

    def _measure(self) -> None:
        ids = self.selected_ids()
        if len(ids) == 2:
            self.measure_requested.emit(ids[0], ids[1])

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self._delete()
            return
        super().keyPressEvent(event)
