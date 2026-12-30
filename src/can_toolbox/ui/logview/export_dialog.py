"""One Export window for the open log: a cut, the formats to write and the definitions."""

from __future__ import annotations

import dataclasses
import math
from pathlib import Path

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from can_toolbox.ui.logview.dialogs import DEFINITIONS_FILTER, SETTINGS_PREFIX
from can_toolbox.ui.logview.tasks import Task
from can_toolbox.ui.widgets import NoWheelComboBox, TextBinder, ask_question, scrollable, section

# A cut up to this many frames has its channels counted at once; a larger one by a worker, so typing a range
# never waits for the log.
COUNT_INLINE_FRAMES = 100_000
# Counts still running: a QThread must not be destroyed meanwhile, even when its window is.
_COUNTING: set[Task] = set()


class _ChannelCount(Task):
    def release(self) -> None:
        # A bound slot avoids capturing this task (and its log arrays) in its own signal.
        self.wait()
        _COUNTING.discard(self)


def finish_channel_counts() -> None:
    """Join any remaining counts once the GUI event loop has stopped."""
    for task in tuple(_COUNTING):
        task.cancelled.set()
        task.wait()
        _COUNTING.discard(task)


# The kinds "Export example…" offers: the save-dialog filter and the suffix it stands for.
EXAMPLE_KINDS = (
    ("Excel (*.xlsx)", ".xlsx"),
    ("CSV (*.csv)", ".csv"),
    ("YAML (*.yaml)", ".yaml"),
    ("JSON (*.json)", ".json"),
    ("TXT (*.txt)", ".txt"),
)
# Unknown names shown in the question itself; the rest are under its details.
UNKNOWN_SHOWN = 10
NEEDS_DBC = "MAT signals and Simulink Dataset need a DBC file assigned in the viewer."
# Checkbox key, label key, decodes signals.
FORMAT_ROWS = (
    ("blf", "BLF (*.blf)", False),
    ("asc", "ASC (*.asc)", False),
    ("mf4", "MF4 (*.mf4)", False),
    ("csv", "CSV (*.csv)", False),
    ("mat", "MAT frames (*.mat)", False),
    ("signals", "MAT signals (*.mat)", True),
    ("dataset", "Simulink Dataset (*.mat)", True),
)


class ExportDialog(QDialog):
    """Range, formats, definitions and output of one export run."""

    def __init__(
        self,
        parent: QWidget,
        binder: TextBinder,
        *,
        settings: QSettings,
        duration: float,
        cursors: tuple[float, float] | None,
        filtered_count: int,
        total_count: int,
        folder: str,
        base_name: str,
        dbc_paths: tuple[tuple[Path, int], ...] = (),
        definitions: str = "",
        use_definitions: bool = True,
        selection=None,
        view=None,
    ) -> None:
        super().__init__(parent)
        # Frame-table rows picked in the trace: they replace the range and the filter.
        self._selection = selection
        # The log view the cut is taken from: the summary counts its frames and channels.
        self._view = view
        # (cut, {channel: frames} or the error text) of the last count, and the one a worker is on.
        self._counted: tuple | None = None
        self._counter: Task | None = None
        self._counter_cut: tuple | None = None
        self._closed = False
        self._binder = binder
        self._tr = binder.tr
        self._settings = settings
        self._cursors = cursors
        self._dbc_paths = dbc_paths
        self.job = None
        tr = self._tr
        self.setWindowTitle(tr("Export Log"))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        # The cards scroll on a short screen; the summary, the errors and the buttons stay in view.
        content = QWidget()
        cards = QVBoxLayout(content)
        cards.setContentsMargins(0, 0, 0, 0)
        cards.setSpacing(12)
        cards.addWidget(self._range_card(duration, cursors, filtered_count, total_count))
        cards.addWidget(self._format_card())
        self.definitions_card = self._definitions_card(definitions, use_definitions)
        cards.addWidget(self.definitions_card)
        self.definitions_card.setVisible(False)
        cards.addWidget(self._output_card(folder, base_name))
        cards.addStretch()
        scroll = scrollable(content)
        scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # Tab goes to the fields, not to the area around them
        layout.addWidget(scroll, 1)
        self._content = content

        self.summary_label = QLabel()
        self.summary_label.setObjectName("exportSummary")
        self.summary_label.setWordWrap(True)
        layout.addWidget(self.summary_label)

        self.error_label = QLabel()
        self.error_label.setObjectName("errorLabel")
        self.error_label.setWordWrap(True)
        layout.addWidget(self.error_label)

        buttons = QDialogButtonBox()
        self.export_button = buttons.addButton(tr("Export"), QDialogButtonBox.ButtonRole.AcceptRole)
        self.export_button.setObjectName("primaryButton")
        buttons.addButton(tr("Cancel"), QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.export_button.setDefault(True)  # only now that it is in the dialog does Enter reach it
        self._restore()
        # Connected last: every widget the handler touches exists by now.
        for box in self.format_inputs.values():
            box.toggled.connect(self._update_enabled)
        self.use_input.toggled.connect(self._update_enabled)
        for choice in (self.whole, self.between, self.custom, self.filtered_input):
            choice.toggled.connect(self._update_summary)
        for field in (self.start_input, self.end_input):
            field.textChanged.connect(self._update_summary)
        self._update_enabled()
        self._fit_to_screen()

    def _fit_to_screen(self) -> None:
        """As tall as the cards shown need, but never taller than the screen; the rest scrolls."""
        self._content.layout().activate()
        wanted = self._content.sizeHint()
        screen = self.screen().availableGeometry()
        chrome = 2 * 16 + 3 * 12 + 80  # margins, spacing, the summary, the error line and the buttons
        self.resize(min(max(720, wanted.width() + 2 * 16 + 24), screen.width() - 80),
                    min(wanted.height() + chrome, screen.height() - 80))

    # -- cards ---------------------------------------------------------------------

    def _range_card(self, duration, cursors, filtered_count, total_count) -> QWidget:
        tr = self._tr
        card, grid = section(self._binder, "Range")
        self.whole = QRadioButton(tr("Whole log ({duration} s)", duration=f"{duration:.3f}"))
        self.between = QRadioButton(tr("Between graph cursors"))
        self.custom = QRadioButton(tr("From / to (s)"))
        self.start_input = QLineEdit("0")
        self.end_input = QLineEdit(f"{duration:.6f}")
        if cursors is not None:
            low, high = sorted(cursors)
            self.between.setText(tr("Between graph cursors ({start} – {end} s)",
                                    start=f"{low:.6f}", end=f"{high:.6f}"))
            self.start_input.setText(f"{low:.6f}")
            self.end_input.setText(f"{high:.6f}")
        self.between.setEnabled(cursors is not None)
        (self.between if cursors is not None else self.whole).setChecked(True)
        custom_row = QHBoxLayout()
        custom_row.addWidget(self.custom)
        custom_row.addWidget(self.start_input)
        custom_row.addWidget(QLabel("–"))
        custom_row.addWidget(self.end_input)
        grid.addWidget(self.whole, 0, 0, 1, 2)
        grid.addWidget(self.between, 1, 0, 1, 2)
        grid.addLayout(custom_row, 2, 0, 1, 2)
        self.filtered_input = QCheckBox(tr("Only frames shown in the trace ({shown} of {total})",
                                           shown=f"{filtered_count:,}", total=f"{total_count:,}"))
        self.filtered_input.setChecked(filtered_count != total_count)
        grid.addWidget(self.filtered_input, 3, 0, 1, 2)
        if self._selection is not None:
            self.whole.setText(tr("{count} selected frames", count=f"{len(self._selection):,}"))
            self.whole.setChecked(True)
            for widget in (self.between, self.custom, self.start_input, self.end_input, self.filtered_input):
                widget.setEnabled(False)

        options = QFormLayout()
        self.time_input = NoWheelComboBox()
        self.time_input.addItem(tr("Keep original times"), False)
        self.time_input.addItem(tr("Start at 0"), True)
        options.addRow(tr("Time base"), self.time_input)
        grid.addLayout(options, 4, 0, 1, 2)
        return card

    def _format_card(self) -> QWidget:
        card, grid = section(self._binder, "Output formats")
        self.format_inputs: dict[str, QCheckBox] = {}
        for index, (key, label, needs_signals) in enumerate(FORMAT_ROWS):
            box = QCheckBox(self._tr(label))
            box.setProperty("needsSignals", needs_signals)
            grid.addWidget(box, index // 2, index % 2)
            self.format_inputs[key] = box
        self.format_inputs["blf"].setChecked(True)
        hint = self._binder.widget(
            QLabel, "MAT signals and Simulink Dataset decode the cut with the DBC files assigned in the viewer.",
        )
        hint.setObjectName("hintLabel")
        hint.setWordWrap(True)
        grid.addWidget(hint, (len(FORMAT_ROWS) + 1) // 2, 0, 1, 2)
        return card

    def _definitions_card(self, definitions: str, use_definitions: bool) -> QWidget:
        card, grid = section(self._binder, "Signal definitions")
        self.dbc_label = QLabel()
        self.dbc_label.setObjectName("hintLabel")
        self.dbc_label.setWordWrap(True)
        self.dbc_label.setText(self._tr(
            "DBC files: {count} assigned in the Log Viewer", count=len(self._dbc_paths),
        ))
        grid.addWidget(self.dbc_label, 0, 0, 1, 4)
        self.use_input = self._binder.widget(QCheckBox, "Use a definitions file")
        self.use_input.setChecked(use_definitions)
        grid.addWidget(self.use_input, 1, 0, 1, 4)
        self.definitions_input = QLineEdit(str(Path(definitions)) if definitions else "")
        self.definitions_input.setPlaceholderText(self._tr("Optional: Excel, CSV, YAML, JSON or TXT"))
        self.browse_button = self._path_row(grid, 2, "Definitions file", self.definitions_input, DEFINITIONS_FILTER)
        buttons = QHBoxLayout()
        self.example_button = self._binder.widget(QPushButton, "Export example…")
        buttons.addStretch()
        buttons.addWidget(self.example_button)
        grid.addLayout(buttons, 3, 0, 1, 4)
        self.example_button.clicked.connect(self._export_example)
        return card

    def _output_card(self, folder: str, base_name: str) -> QWidget:
        card, grid = section(self._binder, "Output")
        self.folder_input = QLineEdit(folder)
        self.name_input = QLineEdit(base_name)
        self._path_row(grid, 0, "Output folder", self.folder_input, "")
        label = self._binder.widget(QLabel, "File name")
        label.setBuddy(self.name_input)
        grid.addWidget(label, 1, 0)
        grid.addWidget(self.name_input, 1, 1, 1, 3)
        return card

    def _path_row(self, grid: QGridLayout, row: int, key: str, field: QLineEdit, filters: str) -> QPushButton:
        label = self._binder.widget(QLabel, key)
        label.setBuddy(field)
        self._binder.bind(field.setAccessibleName, key)
        browse = self._binder.widget(QPushButton, "Browse…")
        browse.clicked.connect(lambda: self._browse(field, filters))
        grid.addWidget(label, row, 0)
        grid.addWidget(field, row, 1, 1, 2)
        grid.addWidget(browse, row, 3)
        return browse

    # -- behaviour -----------------------------------------------------------------

    def _browse(self, field: QLineEdit, filters: str) -> None:
        if filters:
            path, _ = QFileDialog.getOpenFileName(self, self._tr("Select File"), field.text().strip(), filters)
        else:
            path = QFileDialog.getExistingDirectory(self, self._tr("Select Folder"), field.text().strip())
        if path:
            field.setText(str(Path(path)))

    def selected_formats(self) -> tuple[str, ...]:
        return tuple(key for key, box in self.format_inputs.items() if box.isChecked())

    def _needs_signals(self) -> bool:
        return any(box.isChecked() for box in self.format_inputs.values() if box.property("needsSignals"))

    def _update_enabled(self, *_args) -> None:
        """Keep the Export button, the warning and the definitions row in step with the choices."""
        for widget in (self.definitions_input, self.browse_button):
            widget.setEnabled(self.use_input.isChecked())
        # Raw formats read no definitions: the card is out of the way, what it holds is kept.
        if self.definitions_card.isHidden() == self._needs_signals():
            self.definitions_card.setVisible(self._needs_signals())
            if self.isVisible():
                self._fit_to_screen()
        missing = self._needs_signals() and not self._dbc_paths
        self.export_button.setEnabled(bool(self.selected_formats()) and not missing)
        if missing:
            self.error_label.setText(self._tr(NEEDS_DBC))
        elif self.error_label.text():
            self.error_label.clear()
        self._update_summary()

    def _cut_range(self) -> tuple[float | None, float | None]:
        """The chosen start and end in seconds (None: open); raises ValueError with a message for the user."""
        if self._selection is not None:
            return None, None  # exactly the selected frames: no range, no filter
        if self.between.isChecked() and self._cursors is not None:
            return tuple(sorted(self._cursors))
        if not self.custom.isChecked():
            return None, None
        try:
            start, end = float(self.start_input.text()), float(self.end_input.text())
            if not (math.isfinite(start) and math.isfinite(end)):  # float() reads "nan" and "inf"
                raise ValueError
        except ValueError:
            raise ValueError(self._tr("Enter the range in seconds, for example 1.5 and 12.")) from None
        if end < start:
            raise ValueError(self._tr("The end of the range is before its start."))
        return start, end

    def _update_summary(self, *_args) -> None:
        """One line saying what Export will write: how much of the log, from which channels, as what."""
        tr = self._tr
        names = [tr(label).split(" (*")[0] for key, label, _signals in FORMAT_ROWS
                 if self.format_inputs[key].isChecked()]
        try:
            start, end = self._cut_range()
        except ValueError as exc:
            self.summary_label.setText(str(exc))
            return
        if self._selection is not None:
            parts = [tr("{count} selected frames", count=f"{len(self._selection):,}")]
        else:
            parts = [tr("Whole log") if start is None else tr("{start} – {end} s", start=f"{start:.3f}",
                                                              end=f"{end:.3f}")]
            if self.filtered_input.isChecked():
                parts.append(tr("trace filter applied"))
        if self._view is not None:
            parts.extend(self._cut_parts(start, end))
        parts.append(", ".join(names) if names else tr("no format chosen"))
        self.summary_label.setText(tr("Export: {summary}", summary=" · ".join(parts)))

    def _cut_parts(self, start: float | None, end: float | None) -> list[str]:
        """How many frames the cut holds, picked as the export picks them, and on which channels."""
        from can_toolbox.canlog import export

        tr = self._tr
        if self._selection is not None:
            cut, rows = ("selection",), self._selection
        else:
            request = export.ExportRequest(start_s=start, end_s=end, filtered=self.filtered_input.isChecked())
            cut, rows = (start, end, request.filtered), export.range_rows(self._view, request)
        parts = [tr("{count} frames", count=f"{len(rows):,}")]
        if self._counted is None or self._counted[0] != cut:
            if len(rows) > COUNT_INLINE_FRAMES:
                self._count_later(cut, rows)
                return [*parts, tr("counting channels…")]
            self._counted = cut, export.channel_counts(self._view.frames.channel, rows)
        counts = self._counted[1]
        if isinstance(counts, str):
            return [*parts, tr("channels not counted: {error}", error=counts)]
        if channels := ", ".join(f"CAN {channel}" for channel in counts if channel):
            parts.append(channels)
        if counts.get(0):
            parts.append(tr("{count} frames on unknown channel", count=f"{counts[0]:,}"))
        return parts

    def _count_later(self, cut: tuple, rows) -> None:
        """Count ``rows`` on a worker. One runs at a time: when it ends the summary asks for what is chosen then."""
        if self._closed or self._counter is not None:
            return
        from can_toolbox.canlog import export

        channel = self._view.frames.channel
        task = _ChannelCount(lambda _task: export.channel_counts(channel, rows))
        # Bound methods: Qt drops them with this window, should it go before the count is in.
        task.succeeded.connect(self._channels_counted)
        task.failed.connect(self._channels_counted)  # the error text in place of the counts
        task.finished.connect(task.release, Qt.ConnectionType.QueuedConnection)
        self._counter, self._counter_cut = task, cut
        _COUNTING.add(task)
        task.start()

    def _channels_counted(self, counts) -> None:
        if self._closed:
            return
        self._counted = self._counter_cut, counts
        self._counter = None
        self._update_summary()

    def done(self, result: int) -> None:
        self._closed = True
        if self._counter is not None:
            self._counter.cancelled.set()
            self._counter = None
        super().done(result)

    def _export_example(self) -> None:
        from can_toolbox.blf_mat.definition_dbc import example_definitions
        from can_toolbox.blf_mat.definitions import write_definitions

        start = self.definitions_input.text().strip() or str(
            Path(self.folder_input.text().strip() or ".") / "signal_definitions.xlsx")
        filters = ";;".join(label for label, _suffix in EXAMPLE_KINDS)
        path, chosen = QFileDialog.getSaveFileName(self, self._tr("Export example…"), start, filters)
        if not path:
            return
        target = Path(path)
        kinds = dict(EXAMPLE_KINDS)
        if target.suffix.lower() not in (*kinds.values(), ".yml"):
            target = target.with_name(target.name + kinds.get(chosen, ".xlsx"))
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            write_definitions(target, example_definitions([dbc for dbc, _channel in self._dbc_paths]), self._tr)
        except (OSError, RuntimeError, ValueError) as exc:
            self.error_label.setText(str(exc))
            return
        finally:
            QApplication.restoreOverrideCursor()
        self.use_input.setChecked(True)
        self.definitions_input.setText(str(target))
        self.error_label.setText(self._tr("Example written: {name}", name=target.name))

    # -- result --------------------------------------------------------------------

    def build(self):
        """The validated :class:`ExportJob`; raises ValueError with a message for the user."""
        from can_toolbox.canlog.export import ExportJob, ExportRequest

        formats = self.selected_formats()
        if not formats:
            raise ValueError(self._tr("Choose at least one output format."))
        start, end = self._cut_range()
        folder = Path(self.folder_input.text().strip() or ".")
        name = self.name_input.text().strip()
        if not name:
            raise ValueError(self._tr("Choose a name for the exported files."))
        text = self.definitions_input.text().strip()
        definitions = Path(text) if text else None
        use = self.use_input.isChecked()
        if self._needs_signals():
            if use and definitions is not None and not definitions.is_file():
                raise ValueError(self._tr("{label} does not exist: {path}",
                                          label=self._tr("Definitions file"), path=definitions))
            if not self._dbc_paths:
                raise ValueError(self._tr(NEEDS_DBC))
        request = ExportRequest(start_s=start, end_s=end,
                                filtered=self._selection is None and self.filtered_input.isChecked(),
                                rebase=bool(self.time_input.currentData()),
                                rows=self._selection)
        return ExportJob(
            request=request,
            formats=formats,
            folder=folder,
            base_name=name,
            dbc_paths=self._dbc_paths,
            definitions=definitions,
            use_definitions=use,
            matlab=str(self._settings.value("matlab/executable", "", type=str)).strip(),
        )

    def _confirm_replace(self, paths) -> bool:
        files = "\n".join(str(path) for path in paths)
        answer = ask_question(
            self, self._tr, self.windowTitle(),
            self._tr("These files exist and will be replaced:\n{files}\nReplace them?", files=files),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        return answer == QMessageBox.StandardButton.Yes

    def _unknown_lines(self, check) -> list[str]:
        sides = {"input": "Input", "output": "Output"}
        reasons = {
            "signal": "CAN Signal not found",
            "message": "Message not found",
            "signal_in_message": "CAN Signal not in that Message",
        }
        lines = []
        for item in check.unknown:
            named = item.signal + (f" ({item.message})" if item.message else "")
            lines.append(f"{self._tr(sides[item.side])} {item.interface}.{item.element}: {named} – "
                         f"{self._tr(reasons[item.reason])}")
        return lines

    def _ask_unknown(self, check) -> bool:
        """List the names no DBC has and ask whether to export anyway; the tests replace this."""
        lines = self._unknown_lines(check)
        shown = lines[:UNKNOWN_SHOWN]
        if len(lines) > len(shown):
            shown.append(self._tr("… and {count} more", count=len(lines) - len(shown)))
        if check.skipped_dbcs:
            shown.append(self._tr("DBC files that could not be read: {files}", files=", ".join(check.skipped_dbcs)))
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(self.windowTitle())
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(self._tr("{count} element(s) name a CAN Signal or Message the DBC files do not have. "
                             "They will hold 0. Export anyway?", count=len(lines)))
        box.setInformativeText("\n".join(shown))
        if len(lines) > UNKNOWN_SHOWN:
            box.setDetailedText("\n".join(lines))
        proceed = box.addButton(self._tr("Continue"), QMessageBox.ButtonRole.AcceptRole)
        cancel = box.addButton(self._tr("Cancel"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        return box.clickedButton() is proceed

    def _check_definitions(self, job):
        """``job``, accepting the unknown names when the user says so; ``None`` to stop in the dialog."""
        from can_toolbox.canlog.export import load_job_definitions

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            _definitions, check = load_job_definitions(job)
        except (OSError, RuntimeError, ValueError) as exc:
            self.error_label.setText(str(exc))
            return None
        finally:
            QApplication.restoreOverrideCursor()
        if not check.unknown:
            return job
        if not self._ask_unknown(check):
            self.error_label.setText(self._tr("Nothing was exported."))
            return None
        return dataclasses.replace(job, accept_unknown=True)

    def _accept(self) -> None:
        try:
            job = self.build()
        except ValueError as exc:
            self.error_label.setText(str(exc))
            return
        if job.signal_formats:
            job = self._check_definitions(job)
            if job is None:
                return
        existing = [path for path in job.candidate_paths() if path.exists()]
        if existing:
            if not self._confirm_replace(existing):
                self.error_label.setText(self._tr("Nothing was exported."))
                return
            job = dataclasses.replace(job, overwrite=True)
        self.job = job
        self._save()
        self.accept()

    # -- settings ------------------------------------------------------------------

    def _restore(self) -> None:
        stored = self._settings.value(SETTINGS_PREFIX + "export_formats", [])
        names = [stored] if isinstance(stored, str) else list(stored or [])
        if names:
            for key, box in self.format_inputs.items():
                box.setChecked(key in names)

    def _save(self) -> None:
        self._settings.setValue(SETTINGS_PREFIX + "export_formats", list(self.selected_formats()))
        self._settings.setValue(SETTINGS_PREFIX + "export_folder", self.folder_input.text().strip())
