"""The Channel Mapping dialog: named sets of channel pairs, laid out like CANoe's Channel Mapping tab."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from can_toolbox.canlog.channel_map import (
    BUS_CAN,
    MAX_CHANNEL,
    MIN_CHANNEL,
    ChannelMapError,
    ChannelMapSet,
    ChannelPair,
    parse_pairs,
    validate_sets,
)
from can_toolbox.ui.widgets import TextBinder, dialog_buttons

_BUS, _SOURCE, _DESTINATION = range(3)


class ChannelMappingDialog(QDialog):
    """Create, copy, rename and delete channel mapping sets and edit the pairs of each.

    ``used`` counts, per set name, the logs that use it. After Save, :meth:`sets` holds the result,
    :meth:`renames` maps an old name to its new one and :meth:`removed` lists the names deleted.
    """

    def __init__(self, parent, binder: TextBinder, sets: Sequence[ChannelMapSet],
                 used: Mapping[str, int] | None = None) -> None:
        super().__init__(parent)
        self._tr = binder.tr
        self._used = dict(used or {})
        # Set name -> (source, destination) rows, in the order shown; ``_origin`` remembers each set's
        # name when the dialog opened (None for a new or copied set).
        self._pairs: dict[str, list[tuple[int, int]]] = {}
        self._origin: dict[str, str | None] = {}
        self._deleted: list[str] = []
        self._loading = False
        for mapping in sets:
            self._pairs[mapping.name] = [(pair.source, pair.destination) for pair in mapping.pairs]
            self._origin[mapping.name] = mapping.name
        self.setWindowTitle(self._tr("Channel Mapping"))
        self.resize(780, 400)

        left = QVBoxLayout()
        left.addWidget(QLabel(self._tr("Channel mapping sets")))
        self.set_list = QListWidget()
        left.addWidget(self.set_list, 1)
        self.new_button = QPushButton(self._tr("New"))
        self.copy_button = QPushButton(self._tr("Copy"))
        self.rename_button = QPushButton(self._tr("Rename"))
        self.delete_button = QPushButton(self._tr("Delete"))
        for button in (self.new_button, self.copy_button, self.rename_button, self.delete_button):
            left.addWidget(button)

        right = QVBoxLayout()
        right.addWidget(QLabel(self._tr("Channels of the selected set")))
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(
            [self._tr("Bus Type"), self._tr("Source Channel"), self._tr("Destination Channel")])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(_BUS, QHeaderView.ResizeMode.ResizeToContents)
        right.addWidget(self.table, 1)
        rows = QHBoxLayout()
        self.add_row_button = QPushButton(self._tr("Add Row"))
        self.remove_row_button = QPushButton(self._tr("Remove Row"))
        rows.addWidget(self.add_row_button)
        rows.addWidget(self.remove_row_button)
        rows.addStretch()
        right.addLayout(rows)
        quick = QHBoxLayout()
        self.quick_input = QLineEdit()
        self.quick_input.setPlaceholderText(self._tr("Quick entry, for example 1=3, 2=4"))
        self.quick_button = QPushButton(self._tr("Apply"))
        quick.addWidget(self.quick_input, 1)
        quick.addWidget(self.quick_button)
        right.addLayout(quick)
        hint = QLabel(self._tr("Channels a set does not list keep their number."))
        hint.setObjectName("hintLabel")
        right.addWidget(hint)

        body = QHBoxLayout()
        body.addLayout(left)
        body.addLayout(right, 1)
        layout = QVBoxLayout(self)
        layout.addLayout(body, 1)
        self.error_label = QLabel()
        self.error_label.setObjectName("errorLabel")
        self.error_label.setWordWrap(True)
        layout.addWidget(self.error_label)
        buttons = dialog_buttons(binder.language, QDialogButtonBox.StandardButton.Save,
                                 QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.set_list.currentItemChanged.connect(lambda *_args: self._show_pairs())
        self.new_button.clicked.connect(self.new_set)
        self.copy_button.clicked.connect(self.copy_set)
        self.rename_button.clicked.connect(self.rename_set)
        self.delete_button.clicked.connect(self.delete_set)
        self.add_row_button.clicked.connect(self.add_row)
        self.remove_row_button.clicked.connect(self.remove_row)
        self.quick_button.clicked.connect(self.apply_quick_entry)
        self.quick_input.returnPressed.connect(self.apply_quick_entry)
        self._fill_list(next(iter(self._pairs), None))

    # -- the sets ------------------------------------------------------------------

    def current_name(self) -> str | None:
        item = self.set_list.currentItem()
        return item.text() if item is not None else None

    def _fill_list(self, select: str | None) -> None:
        self.set_list.blockSignals(True)
        self.set_list.clear()
        self.set_list.addItems(list(self._pairs))
        self.set_list.blockSignals(False)
        names = list(self._pairs)
        self.set_list.setCurrentRow(names.index(select) if select in names else (0 if names else -1))
        self._show_pairs()

    def _enable_buttons(self) -> None:
        has_set = self.current_name() is not None
        for button in (self.copy_button, self.rename_button, self.delete_button, self.add_row_button,
                       self.remove_row_button, self.quick_button):
            button.setEnabled(has_set)
        self.quick_input.setEnabled(has_set)
        self.table.setEnabled(has_set)

    def _show_pairs(self) -> None:
        self._enable_buttons()
        self._loading = True
        self.table.setRowCount(0)
        name = self.current_name()
        for source, destination in self._pairs.get(name, []) if name is not None else []:
            self._append_row(source, destination)
        self._loading = False

    def _append_row(self, source: int, destination: int) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        bus = QTableWidgetItem(BUS_CAN)
        bus.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        self.table.setItem(row, _BUS, bus)
        for column, value in ((_SOURCE, source), (_DESTINATION, destination)):
            box = QSpinBox()
            box.setRange(MIN_CHANNEL, MAX_CHANNEL)
            box.setValue(value)
            box.valueChanged.connect(self._store_pairs)
            self.table.setCellWidget(row, column, box)

    def _store_pairs(self, *_args) -> None:
        """Keep what the table shows in the selected set."""
        name = self.current_name()
        if self._loading or name is None:
            return
        self._pairs[name] = [
            (self.table.cellWidget(row, _SOURCE).value(), self.table.cellWidget(row, _DESTINATION).value())
            for row in range(self.table.rowCount())
        ]
        self.error_label.clear()

    def _ask_name(self, title: str, default: str) -> str | None:
        text, accepted = QInputDialog.getText(self, title, self._tr("Name of the channel mapping:"), text=default)
        return text.strip() if accepted else None

    def _name_error(self, name: str, ignore: str | None = None) -> str:
        if not name:
            return self._tr("A channel mapping needs a name")
        if any(other.casefold() == name.casefold() for other in self._pairs if other != ignore):
            return self._tr("Two channel mappings are named '{name}'", name=name)
        return ""

    def _fresh_name(self, base: str) -> str:
        name, number = base, 1
        while self._name_error(name):
            number += 1
            name = f"{base} {number}"
        return name

    def _add_set(self, name: str, pairs: list[tuple[int, int]], origin: str | None) -> None:
        self._pairs[name] = pairs
        self._origin[name] = origin
        self._fill_list(name)

    def new_set(self) -> None:
        name = self._ask_name(self._tr("New Channel Mapping"), self._fresh_name(self._tr("Mapping")))
        if name is None:
            return
        if message := self._name_error(name):
            self.error_label.setText(message)
            return
        self.error_label.clear()
        self._add_set(name, [], None)

    def copy_set(self) -> None:
        current = self.current_name()
        if current is None:
            return
        name = self._ask_name(self._tr("Copy Channel Mapping"), self._fresh_name(f"{current} {self._tr('copy')}"))
        if name is None:
            return
        if message := self._name_error(name):
            self.error_label.setText(message)
            return
        self.error_label.clear()
        self._add_set(name, list(self._pairs[current]), None)

    def rename_set(self) -> None:
        current = self.current_name()
        if current is None:
            return
        name = self._ask_name(self._tr("Rename Channel Mapping"), current)
        if name is None or name == current:
            return
        if message := self._name_error(name, ignore=current):
            self.error_label.setText(message)
            return
        self.error_label.clear()
        renamed = {(name if key == current else key): value for key, value in self._pairs.items()}
        self._origin = {(name if key == current else key): value for key, value in self._origin.items()}
        self._pairs = renamed
        self._fill_list(name)

    def _confirm_delete(self, name: str, count: int) -> bool:
        answer = QMessageBox.question(
            self, self._tr("Delete Channel Mapping"),
            self._tr("{count} log(s) use '{name}'. Delete it and show their channels as logged?",
                     count=count, name=name))
        return answer == QMessageBox.StandardButton.Yes

    def delete_set(self) -> None:
        current = self.current_name()
        if current is None:
            return
        origin = self._origin.get(current)
        count = self._used.get(origin, 0) if origin is not None else 0
        if count and not self._confirm_delete(current, count):
            return
        if origin is not None:
            self._deleted.append(origin)
        del self._pairs[current]
        self._origin.pop(current, None)
        self.error_label.clear()
        self._fill_list(None)

    # -- the pairs -----------------------------------------------------------------

    def add_row(self) -> None:
        if self.current_name() is None:
            return
        taken = {self.table.cellWidget(row, _SOURCE).value() for row in range(self.table.rowCount())}
        source = next((number for number in range(MIN_CHANNEL, MAX_CHANNEL + 1) if number not in taken), MIN_CHANNEL)
        self._loading = True
        self._append_row(source, source)
        self._loading = False
        self._store_pairs()

    def remove_row(self) -> None:
        rows = sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True)
        if not rows and self.table.rowCount():
            rows = [self.table.rowCount() - 1]
        for row in rows:
            self.table.removeRow(row)
        self._store_pairs()

    def apply_quick_entry(self) -> None:
        """Replace the pairs of the selected set by the typed ones (``1=3, 2=4``)."""
        if self.current_name() is None:
            return
        try:
            pairs = parse_pairs(self.quick_input.text())
        except ChannelMapError as exc:
            self.error_label.setText(str(exc))
            return
        self._pairs[self.current_name()] = [(pair.source, pair.destination) for pair in pairs]
        self.quick_input.clear()
        self.error_label.clear()
        self._show_pairs()

    # -- the result ----------------------------------------------------------------

    def sets(self) -> tuple[ChannelMapSet, ...]:
        return tuple(ChannelMapSet(name, tuple(ChannelPair(source, destination) for source, destination in pairs))
                     for name, pairs in self._pairs.items())

    def renames(self) -> dict[str, str]:
        """Old name -> new name for the sets that were renamed."""
        return {origin: name for name, origin in self._origin.items() if origin is not None and origin != name}

    def removed(self) -> tuple[str, ...]:
        """Names (as they were when the dialog opened) of the sets that were deleted."""
        return tuple(self._deleted)

    def _accept(self) -> None:
        try:
            validate_sets(self.sets())
        except ChannelMapError as exc:
            self.error_label.setText(str(exc))
            return
        self.accept()
