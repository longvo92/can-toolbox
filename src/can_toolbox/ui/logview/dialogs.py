"""Dialogs of the log viewer: DBC assignment and channel choice; Export has its own module."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from can_toolbox.canlog.timespec import NoStartTimeError, TimeFormatError, parse_time
from can_toolbox.ui.widgets import NoWheelComboBox, TextBinder, dialog_buttons

LOG_FILTER = (
    "CAN logs (*.blf *.asc *.mf4 *.trc *.log *.csv);;BLF (*.blf);;ASC (*.asc);;MDF4 (*.mf4);;"
    "PEAK trace (*.trc);;candump log (*.log);;CSV (*.csv)"
)
LOG_SUFFIXES = (".blf", ".asc", ".mf4", ".trc", ".log", ".csv")
WORKSPACE_FILTER = "CAN Toolbox workspace (*.cantoolbox.json)"
MAX_CHANNEL_CHOICES = 16
# Adding more logs than this, or more data, asks for a second look: every log is read into memory.
FOLDER_WARN_FILES = 20
FOLDER_WARN_BYTES = 1 << 30
# A folder with more logs than this is refused: the scan stops there instead of walking a whole drive.
FOLDER_SCAN_LIMIT = 5000


class AddFolderDialog(QDialog):
    """Pick a folder of logs to add to the measurement, with or without its subfolders.

    The dialog lists nothing it cannot open: it counts the readable log files, says how much data
    they hold and warns when that is a lot. OK stays disabled while the folder holds no log.
    """

    def __init__(self, parent, binder: TextBinder, start_dir: str = "", folder: str = "") -> None:
        super().__init__(parent)
        self._tr = binder.tr
        self._start_dir = start_dir
        self._files: tuple[Path, ...] = ()
        self._scanned: tuple[str, bool] | None = None
        self.setWindowTitle(self._tr("Add Folder"))
        self.resize(560, 220)
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        self.folder_input = QLineEdit(folder)
        self.folder_input.setPlaceholderText(self._tr("Folder with logs"))
        self.browse_button = QPushButton(self._tr("Browse…"))
        row.addWidget(self.folder_input, 1)
        row.addWidget(self.browse_button)
        layout.addLayout(row)
        self.subfolders_input = QCheckBox(self._tr("Include subfolders"))
        layout.addWidget(self.subfolders_input)
        self.summary_label = QLabel()
        self.summary_label.setWordWrap(True)
        layout.addWidget(self.summary_label)
        self.warning_label = QLabel()
        self.warning_label.setObjectName("warningLabel")
        self.warning_label.setWordWrap(True)
        layout.addWidget(self.warning_label)
        self.error_label = QLabel()
        self.error_label.setObjectName("errorLabel")
        self.error_label.setWordWrap(True)
        layout.addWidget(self.error_label)
        layout.addStretch(1)
        buttons = QDialogButtonBox()
        self.ok_button = buttons.addButton(QDialogButtonBox.StandardButton.Ok)
        self.ok_button.setText(self._tr("OK"))
        buttons.addButton(QDialogButtonBox.StandardButton.Cancel).setText(self._tr("Cancel"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.browse_button.clicked.connect(self._browse)
        # Scan when the folder is confirmed (Enter, leaving the box, Browse), not on every keystroke:
        # with subfolders a half-typed ``C:\\`` would walk a whole drive on the GUI thread.
        self.folder_input.editingFinished.connect(self._rescan)
        self.subfolders_input.toggled.connect(self._rescan)
        self._rescan()

    def accept(self) -> None:
        if self._scanned != (self.folder(), self.recursive()):
            self._rescan()
        if self._files:
            super().accept()

    def folder(self) -> str:
        return self.folder_input.text().strip()

    def recursive(self) -> bool:
        return self.subfolders_input.isChecked()

    def files(self) -> tuple[Path, ...]:
        """The log files that will be added, sorted by path."""
        return self._files

    def _browse(self) -> None:
        start = self.folder() or self._start_dir
        chosen = QFileDialog.getExistingDirectory(self, self._tr("Add Folder"), start)
        if chosen:
            self.folder_input.setText(chosen)

    def _rescan(self, *_args) -> None:
        from can_toolbox.canlog.reader import find_logs

        self._files = ()
        self._scanned = (self.folder(), self.recursive())
        self.warning_label.clear()
        self.error_label.clear()
        folder = self.folder()
        if not folder:
            self.summary_label.setText(self._tr("Choose a folder."))
        else:
            try:
                QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
                try:
                    listing = find_logs(folder, self.recursive(), FOLDER_SCAN_LIMIT)
                finally:
                    QApplication.restoreOverrideCursor()
            except NotADirectoryError:
                self.summary_label.setText(self._tr("Not a folder."))
            except OSError as exc:
                self.summary_label.setText(self._tr("Cannot read the folder: {error}", error=exc.strerror or exc))
            else:
                if listing.truncated:
                    self.summary_label.setText(self._tr("More than {limit} log files: choose a narrower folder.",
                                                        limit=FOLDER_SCAN_LIMIT))
                    self.error_label.setText("")
                    self.ok_button.setEnabled(False)
                    return
                self._files = listing.files
                megabytes = f"{listing.total_bytes / 1e6:,.1f}"
                if listing.files:
                    self.summary_label.setText(self._tr("{count} log files, {size} MB", count=len(listing.files),
                                                        size=megabytes))
                else:
                    self.summary_label.setText(self._tr("No log files in this folder."))
                if len(listing.files) > FOLDER_WARN_FILES or listing.total_bytes > FOLDER_WARN_BYTES:
                    self.warning_label.setText(self._tr(
                        "That is a lot of data: every log is read into memory, and merging them needs "
                        "more again. Consider adding fewer logs."))
                if listing.errors:
                    self.error_label.setText("\n".join(self._tr("Could not read {error}", error=error)
                                                       for error in listing.errors[:5]))
        self.ok_button.setEnabled(bool(self._files))


class DbcDialog(QDialog):
    """Assign DBC files to bus channels."""

    def __init__(self, parent, assignments: list[tuple[str, int]], binder: TextBinder, start_dir: str) -> None:
        super().__init__(parent)
        self._tr = binder.tr
        self._start_dir = start_dir
        self.setWindowTitle(self._tr("DBC Databases"))
        self.resize(640, 320)
        layout = QVBoxLayout(self)
        hint = QLabel(self._tr("A DBC assigned to a channel wins over one assigned to all channels."))
        hint.setObjectName("hintLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        # The file name is what tells DBCs apart; the folder comes last, in grey.
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels([self._tr("DBC file"), self._tr("Channel"), self._tr("Folder")])
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().hide()
        layout.addWidget(self.table)
        row = QHBoxLayout()
        self.add_button = QPushButton(self._tr("Add…"))
        self.remove_button = QPushButton(self._tr("Remove"))
        row.addWidget(self.add_button)
        row.addWidget(self.remove_button)
        row.addStretch()
        layout.addLayout(row)
        buttons = dialog_buttons(binder.language, QDialogButtonBox.StandardButton.Save,
                                 QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.add_button.clicked.connect(self._add)
        self.remove_button.clicked.connect(self._remove)
        for path, channel in assignments:
            self.add_row(path, channel)

    def add_row(self, path: str, channel: int = 0) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        item = QTableWidgetItem(Path(path).name)
        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        item.setToolTip(path)
        item.setData(Qt.ItemDataRole.UserRole, path)
        self.table.setItem(row, 0, item)
        folder = QTableWidgetItem(str(Path(path).parent))
        folder.setFlags(folder.flags() & ~Qt.ItemFlag.ItemIsEditable)
        folder.setToolTip(path)
        self.table.setItem(row, 2, folder)
        combo = NoWheelComboBox()
        combo.addItem(self._tr("All channels"), 0)
        for number in range(1, MAX_CHANNEL_CHOICES + 1):
            combo.addItem(f"CAN {number}", number)
        combo.setCurrentIndex(max(combo.findData(channel), 0))
        self.table.setCellWidget(row, 1, combo)

    def _add(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, self._tr("Add DBC files"), self._start_dir, "DBC (*.dbc)")
        for path in paths:
            self.add_row(path)

    def _remove(self) -> None:
        for row in sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True):
            self.table.removeRow(row)

    def assignments(self) -> list[tuple[str, int]]:
        return [
            (str(self.table.item(row, 0).data(Qt.ItemDataRole.UserRole)),
             int(self.table.cellWidget(row, 1).currentData()))
            for row in range(self.table.rowCount())
        ]


def default_channels(assignments) -> frozenset[int] | None:
    """Channels a log loads unless the user chose: those with a DBC, or all of them.

    ``None`` (every channel) when no DBC is assigned or one covers all channels.
    Frames that name no bus (channel 0) are always kept.
    """
    channels = {int(channel) for _path, channel in assignments}
    if not channels or 0 in channels:
        return None
    return frozenset(channels | {0})


class ChannelDialog(QDialog):
    """Pick the channels of one log to keep in memory; the others are not read into memory."""

    def __init__(self, parent, binder: TextBinder, name: str, counts: dict[int, int],
                 loaded: frozenset[int] | None, default: frozenset[int] | None,
                 logged_as: dict[int, tuple[int, ...]] | None = None) -> None:
        """``counts`` and ``loaded`` are destination channels; ``logged_as`` says which logged channels a
        channel mapping moved onto a destination that differs from them."""
        super().__init__(parent)
        self._tr = binder.tr
        self._default = default
        self.setWindowTitle(self._tr("Channels of {name}", name=name))
        layout = QVBoxLayout(self)
        hint = QLabel(self._tr("Only the checked channels are loaded into the trace, the graph and Export."))
        hint.setObjectName("hintLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.boxes: dict[int, QCheckBox] = {}
        for number, count in sorted(counts.items()):
            label = f"CAN {number}" if number else self._tr("No channel")
            moved = (logged_as or {}).get(number)
            if moved:
                label = self._tr("{channel} (logged as {logged})", channel=label,
                                 logged=", ".join(str(channel) for channel in moved))
            box = QCheckBox(self._tr("{channel}  ({count} frames)", channel=label, count=f"{count:,}"))
            box.setChecked(loaded is None or number in loaded)
            self.boxes[number] = box
            layout.addWidget(box)
        row = QHBoxLayout()
        self.default_button = QPushButton(self._tr("Channels with a DBC"))
        self.default_button.setToolTip(self._tr("The default: channels that have a DBC, or all when none is scoped"))
        self.all_button = QPushButton(self._tr("All"))
        row.addWidget(self.default_button)
        row.addWidget(self.all_button)
        row.addStretch()
        layout.addLayout(row)
        self.error_label = QLabel()
        self.error_label.setObjectName("errorLabel")
        layout.addWidget(self.error_label)
        buttons = dialog_buttons(binder.language, QDialogButtonBox.StandardButton.Save,
                                 QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.default_button.clicked.connect(lambda: self._check(default))
        self.all_button.clicked.connect(lambda: self._check(None))

    def _check(self, channels: frozenset[int] | None) -> None:
        for number, box in self.boxes.items():
            box.setChecked(channels is None or number in channels)

    def checked(self) -> frozenset[int]:
        return frozenset(number for number, box in self.boxes.items() if box.isChecked())

    def choice(self) -> frozenset[int] | None:
        """The explicit choice, or ``None`` when it equals the default."""
        checked = self.checked()
        if self._default is None:
            return None if checked == frozenset(self.boxes) else checked
        if checked == frozenset(self.boxes) & self._default:
            return None
        return checked

    def _accept(self) -> None:
        if self.boxes and not self.checked():
            self.error_label.setText(self._tr("Check at least one channel."))
            return
        self.accept()


class GoToTimeDialog(QDialog):
    """Ask for a time inside the log: seconds from the first frame, a time of day or a date and time."""

    def __init__(self, parent, binder: TextBinder, duration: float, start_epoch: float,
                 origin_ns: int, text: str = "") -> None:
        super().__init__(parent)
        self._tr = binder.tr
        self._duration = float(duration)
        self._start_epoch = float(start_epoch)
        self._origin_ns = int(origin_ns)
        self._seconds = 0.0
        self.setWindowTitle(self._tr("Go to Time"))
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(self._tr("Time")))
        self.time_input = QLineEdit(text)
        self.time_input.setPlaceholderText("12.5   |   12:34:56.789   |   2024-05-01 12:34:56.789")
        layout.addWidget(self.time_input)
        hint = QLabel(self._tr("Seconds from the first frame (0 to {duration} s), a time of day, "
                               "or a date and time.", duration=f"{self._duration:.6f}"))
        hint.setObjectName("hintLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        # The message sits right under the box so a wrong entry is read where it was typed.
        self.error_label = QLabel()
        self.error_label.setObjectName("errorLabel")
        self.error_label.setWordWrap(True)
        layout.addWidget(self.error_label)
        buttons = QDialogButtonBox()
        buttons.addButton(QDialogButtonBox.StandardButton.Ok).setText(self._tr("OK"))
        buttons.addButton(QDialogButtonBox.StandardButton.Cancel).setText(self._tr("Cancel"))
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.time_input.setFocus()
        self.time_input.selectAll()

    def text(self) -> str:
        return self.time_input.text().strip()

    def seconds(self) -> float:
        """The time chosen, in seconds from the first frame; valid after the dialog was accepted."""
        return self._seconds

    def _error(self, text: str) -> None:
        self.error_label.setText(text)

    def _accept(self) -> None:
        try:
            seconds = parse_time(self.text(), self._start_epoch, self._origin_ns)
        except NoStartTimeError:
            self._error(self._tr("This log has no start time: use seconds from the first frame."))
            return
        except TimeFormatError:
            self._error(self._tr("Not a time. Use seconds (12.5), HH:MM:SS.ffffff or "
                                 "YYYY-MM-DD HH:MM:SS.ffffff."))
            return
        if not 0.0 <= seconds <= self._duration:
            self._error(self._tr("The time is outside the log: it runs from 0 to {duration} s.",
                                 duration=f"{self._duration:.6f}"))
            return
        self._seconds = seconds
        self.error_label.clear()
        self.accept()
