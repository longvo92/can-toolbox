"""Dialogs of the log viewer: DBC assignment and channel choice; Export has its own module."""

from __future__ import annotations

import math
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
from can_toolbox.ui.widgets import TextBinder

LOG_FILTER = (
    "CAN logs (*.blf *.asc *.mf4 *.trc *.log *.csv);;BLF (*.blf);;ASC (*.asc);;MDF4 (*.mf4);;"
    "PEAK trace (*.trc);;candump log (*.log);;CSV (*.csv)"
)
LOG_SUFFIXES = (".blf", ".asc", ".mf4", ".trc", ".log", ".csv")
WORKSPACE_FILTER = "CAN Toolbox workspace (*.cantoolbox.json)"
# The key group of the log viewer in QSettings.
SETTINGS_PREFIX = "logview/"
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


class YRangeDialog(QDialog):
    """Ask for the fixed Y range of a lane: two numbers, the minimum below the maximum."""

    def __init__(self, parent, binder: TextBinder, low: float | None = None, high: float | None = None) -> None:
        super().__init__(parent)
        self._tr = binder.tr
        self._range: tuple[float, float] | None = None
        self.setWindowTitle(self._tr("Fixed Y Range"))
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(self._tr("Minimum")))
        self.low_input = QLineEdit("" if low is None else f"{low:.6g}")
        layout.addWidget(self.low_input)
        layout.addWidget(QLabel(self._tr("Maximum")))
        self.high_input = QLineEdit("" if high is None else f"{high:.6g}")
        layout.addWidget(self.high_input)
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
        self.low_input.setFocus()
        self.low_input.selectAll()

    def values(self) -> tuple[float, float]:
        """``(low, high)`` chosen; valid after the dialog was accepted."""
        return self._range

    def _accept(self) -> None:
        try:
            low, high = float(self.low_input.text().strip()), float(self.high_input.text().strip())
        except ValueError:
            self.error_label.setText(self._tr("Enter two numbers."))
            return
        if not (math.isfinite(low) and math.isfinite(high)) or low >= high:
            self.error_label.setText(self._tr("The minimum must be a number below the maximum."))
            return
        self._range = (low, high)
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


class MissingFilesDialog(QDialog):
    """DBC files and logs a workspace names that are no longer there: pick a replacement or drop each one.

    Nothing is searched on its own. **Locate…** takes any file (a replacement DBC may have another name),
    **Find in folder…** proposes files of the same name from a folder the user picks and shows them before
    anything is used, **Remove** drops the entry. The dialog ends with ``choice``: ``"open"`` (apply the
    replacements), ``"skip"`` (go on with the files still missing) or ``"cancel"``.
    """

    REMOVED = object()

    def __init__(self, parent, items, binder: TextBinder, *, opening: bool = True) -> None:
        super().__init__(parent)
        self._tr = binder.tr
        self.items = list(items)
        self.choice = "cancel"
        self._decision: list[object | None] = [None] * len(self.items)  # a path, REMOVED or None (still missing)
        self.setWindowTitle(self._tr("Files not found"))
        self.resize(780, 340)
        layout = QVBoxLayout(self)
        hint = QLabel(self._tr("These files are named by the workspace but are not at their old place. "
                               "Pick a replacement for each, or remove it."))
        hint.setObjectName("hintLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.table = QTableWidget(len(self.items), 4)
        self.table.setHorizontalHeaderLabels([self._tr("Type"), self._tr("File"), self._tr("Old folder"),
                                              self._tr("Replacement")])
        header = self.table.horizontalHeader()
        for column in (0, 1):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        layout.addWidget(self.table)
        row = QHBoxLayout()
        self.locate_button = QPushButton(self._tr("Locate…"))
        self.folder_button = QPushButton(self._tr("Find in folder…"))
        self.remove_button = QPushButton(self._tr("Remove"))
        for button in (self.locate_button, self.folder_button, self.remove_button):
            row.addWidget(button)
        row.addStretch()
        layout.addLayout(row)
        buttons = QDialogButtonBox()
        self.open_button = buttons.addButton(self._tr("Open") if opening else self._tr("Apply"),
                                             QDialogButtonBox.ButtonRole.AcceptRole)
        self.skip_button = buttons.addButton(self._tr("Skip"), QDialogButtonBox.ButtonRole.ActionRole)
        self.skip_button.setVisible(opening)
        self.cancel_button = buttons.addButton(self._tr("Cancel"), QDialogButtonBox.ButtonRole.RejectRole)
        layout.addWidget(buttons)
        self.locate_button.clicked.connect(self._locate)
        self.folder_button.clicked.connect(self._find_in_folder)
        self.remove_button.clicked.connect(self._remove)
        self.open_button.clicked.connect(lambda: self._finish("open"))
        self.skip_button.clicked.connect(lambda: self._finish("skip"))
        self.cancel_button.clicked.connect(lambda: self._finish("cancel"))
        for index, item in enumerate(self.items):
            self.table.setItem(index, 0, self._cell(self._tr("DBC") if item.kind == "dbc" else self._tr("Log")))
            self.table.setItem(index, 1, self._cell(item.name, item.path))
            self.table.setItem(index, 2, self._cell(str(Path(item.path).parent), item.path))
            self._show(index)
        if self.items:
            self.table.selectRow(0)

    @staticmethod
    def _cell(text: str, tooltip: str = "") -> QTableWidgetItem:
        cell = QTableWidgetItem(text)
        cell.setToolTip(tooltip)
        return cell

    def _show(self, index: int) -> None:
        decision = self._decision[index]
        if decision is None:
            text = self._tr("Not found")
        elif decision is self.REMOVED:
            text = self._tr("Removed")
        else:
            text = str(decision)
        self.table.setItem(index, 3, self._cell(text, "" if decision in (None, self.REMOVED) else str(decision)))

    def _current(self) -> int:
        return self.table.currentRow()

    # File choosers: separate methods so tests can answer them without a native dialog.
    def _pick_file(self, item) -> str:
        start = str(Path(item.path).parent) if Path(item.path).parent.is_dir() else ""
        kind = "DBC (*.dbc)" if item.kind == "dbc" else LOG_FILTER
        path, _ = QFileDialog.getOpenFileName(self, self._tr("Locate {name}", name=item.name), start, kind)
        return path

    def _pick_folder(self) -> str:
        return QFileDialog.getExistingDirectory(self, self._tr("Find in folder…"))

    def locate(self, index: int, path: str) -> None:
        self._decision[index] = path
        self._show(index)

    def remove(self, index: int) -> None:
        self._decision[index] = self.REMOVED
        self._show(index)

    def _locate(self) -> None:
        index = self._current()
        if index >= 0 and (path := self._pick_file(self.items[index])):
            self.locate(index, path)

    def _remove(self) -> None:
        if self._current() >= 0:
            self.remove(self._current())

    def _find_in_folder(self) -> None:
        from can_toolbox.canlog.missing import match_by_name

        folder = self._pick_folder()
        if not folder:
            return
        pending = [item for index, item in enumerate(self.items) if self._decision[index] is None]
        found = match_by_name(pending, folder)
        for index, item in enumerate(self.items):
            if self._decision[index] is None and item in found:
                self.locate(index, found[item])

    def _finish(self, choice: str) -> None:
        self.choice = choice
        self.accept() if choice != "cancel" else self.reject()

    def replacements(self) -> list:
        """The decisions made so far; entries still missing are not in the list."""
        from can_toolbox.canlog.missing import Replacement

        return [Replacement(item, None if decision is self.REMOVED else str(decision))
                for item, decision in zip(self.items, self._decision) if decision is not None]
