"""DBC Compare tab: baseline inputs, pairing dialogs, workers and report export."""

from __future__ import annotations

import json
import os
from functools import partial
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QThread, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..dbc_compare.core.discovery import collect_dbc_files
from ..dbc_compare.core.ecu import EcuNodeCache, scan_ecu_inputs, validate_ecu_map
from ..dbc_compare.core.models import ComparisonResult, Diagnostic, RoutingPair
from ..dbc_compare.core.routing import normalize_routing_pairs
from ..dbc_compare.i18n import translate
from ..dbc_compare.pipeline import compare_inputs
from ..dbc_compare.report.excel import default_report_path, write_excel_report
from .ecu_focus import EcuFocusDialog
from .widgets import (
    DropLineEdit,
    NoWheelComboBox,
    TextBinder,
    dialog_buttons,
    scrollable,
    section,
)

_SETTINGS_PREFIX = "compare/"


class CompareWorker(QThread):
    log = Signal(str)
    compared = Signal(object)
    failed = Signal(str)

    def __init__(
        self,
        old_folder: Path,
        new_folder: Path,
        pair_map: dict[str, str | None] | None = None,
        include_unchanged: bool = False,
        ecu_map: dict[str, str] | None = None,
        focus_nodes: set[str] | None = None,
        *,
        ignore_routed: bool = False,
        routing_pairs: tuple[RoutingPair, ...] = (),
    ) -> None:
        super().__init__()
        self.old_folder = old_folder
        self.new_folder = new_folder
        self.pair_map = pair_map
        self.include_unchanged = include_unchanged
        self.ecu_map = dict(ecu_map or {})
        self.focus_nodes = set(focus_nodes or ())
        self.ignore_routed = ignore_routed
        self.routing_pairs = tuple(routing_pairs)

    def run(self) -> None:
        try:
            self.log.emit("Discovering and parsing DBC files...")
            result = compare_inputs(
                self.old_folder,
                self.new_folder,
                include_unchanged=self.include_unchanged,
                ecu_map=self.ecu_map,
                focus_nodes=self.focus_nodes,
                pair_map=self.pair_map,
                ignore_routed=self.ignore_routed,
                routing_pairs=self.routing_pairs,
                progress=self.log.emit,
            )
            self.compared.emit(result)
        except Exception as exc:
            self.failed.emit(str(exc))


class ExportWorker(QThread):
    log = Signal(str)
    completed = Signal(object, object)
    failed = Signal(str)

    def __init__(self, result: ComparisonResult, output_path: Path, *, language: str = "en") -> None:
        super().__init__()
        self.result = result
        self.output_path = output_path
        self.language = language

    def run(self) -> None:
        try:
            self.log.emit("Writing Excel report...")
            write_excel_report(self.result, self.output_path, language=self.language)
            self.completed.emit(self.output_path, dict(self.result.summary(),
                completeness=self.result.completeness, parse_error_count=len(self.result.diagnostics)))
        except Exception as exc:
            self.failed.emit(str(exc))


class EcuDiscoveryWorker(QThread):
    loaded = Signal(object, object)
    failed = Signal(str)

    def __init__(self, old_path: Path, new_path: Path, cache: EcuNodeCache | None = None) -> None:
        super().__init__()
        self.old_path = old_path
        self.new_path = new_path
        self.cache = cache
        self.diagnostics: list[Diagnostic] = []

    def run(self) -> None:
        try:
            old, new, self.diagnostics = scan_ecu_inputs(self.old_path, self.new_path, cache=self.cache)
            self.loaded.emit(old, new)
        except Exception as exc:
            self.failed.emit(str(exc))


class EcuPairingDialog(QDialog):
    """Pair renamed ECU nodes while retaining original routing in the report."""

    def __init__(
        self,
        parent,
        old_nodes: list[str],
        new_nodes: list[str],
        previous: dict[str, str] | None = None,
        *,
        language: str = "en",
    ) -> None:
        super().__init__(parent)
        self._tr = partial(translate, language)
        self.setWindowTitle(self._tr("ECU Node Pairing"))
        self.resize(680, 460)
        self._pair_map: dict[str, str] = {}
        self._old_nodes = set(old_nodes)
        self._new_nodes = set(new_nodes)
        layout = QVBoxLayout(self)
        hint = QLabel(self._tr(
            "Pair only the nodes you want to rename. Leave the rest at "
            "Keep original name. Selected renames must use different NEW nodes. "
            "Pairing applies across the selected baselines; original names remain in the report."
        ))
        hint.setObjectName("hintLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.table = QTableWidget(len(old_nodes), 2)
        self.table.setHorizontalHeaderLabels([self._tr("OLD ECU Node"), self._tr("NEW ECU Node")])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for row, old_node in enumerate(old_nodes):
            self.table.setItem(row, 0, QTableWidgetItem(old_node))
            combo = NoWheelComboBox()
            combo.addItem(self._tr("— Keep original name —"), None)
            for new_node in new_nodes:
                combo.addItem(new_node, new_node)
            if previous and previous.get(old_node) in new_nodes:
                combo.setCurrentIndex(combo.findData(previous[old_node]))
            self.table.setCellWidget(row, 1, combo)
        layout.addWidget(self.table)
        counts = QLabel(self._tr("{old} OLD node(s) · {new} NEW node(s)", old=len(old_nodes), new=len(new_nodes)))
        counts.setObjectName("hintLabel")
        layout.addWidget(counts)
        buttons = dialog_buttons(
            language, QDialogButtonBox.StandardButton.Save, QDialogButtonBox.StandardButton.Cancel,
        )
        buttons.accepted.connect(self._on_save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _on_save(self) -> None:
        pair_map: dict[str, str] = {}
        for row in range(self.table.rowCount()):
            old_node = self.table.item(row, 0).text()
            new_node = self.table.cellWidget(row, 1).currentData()
            if new_node is not None and new_node != old_node:
                pair_map[old_node] = new_node
        try:
            validate_ecu_map(pair_map, self._old_nodes, self._new_nodes)
        except ValueError as exc:
            QMessageBox.warning(self, self._tr("Invalid ECU Pairing"), str(exc))
            return
        self._pair_map = pair_map
        self.accept()

    def pair_map(self) -> dict[str, str]:
        return dict(self._pair_map)


class RoutingPairsDialog(QDialog):
    """Join the node names one gateway ECU has on different buses (IVC_P with IVC_D)."""

    def __init__(
        self,
        parent,
        nodes: list[str],
        previous: tuple[RoutingPair, ...] = (),
        *,
        language: str = "en",
    ) -> None:
        super().__init__(parent)
        self._tr = partial(translate, language)
        self.setWindowTitle(self._tr("Routing Node Pairs"))
        self.resize(620, 420)
        self._pairs: tuple[RoutingPair, ...] = ()
        # Saved pairs outlive the baselines, so keep their nodes selectable when absent.
        self._nodes = sorted(set(nodes) | {node for pair in previous for node in pair})
        layout = QVBoxLayout(self)
        hint = QLabel(self._tr(
            "Pair the node names one ECU has on different buses. A message the ECU receives "
            "in one DBC and sends with the same name in another DBC of the folder is a routed "
            "copy. Nodes with the same name on both buses are joined without a pair."
        ))
        hint.setObjectName("hintLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels([self._tr("ECU Node"), self._tr("Same ECU on another bus")])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for pair in previous:
            self.add_row(pair)
        layout.addWidget(self.table)
        row_buttons = QHBoxLayout()
        self.add_button = QPushButton(self._tr("Add Pair"))
        self.remove_button = QPushButton(self._tr("Remove Pair"))
        self.add_button.clicked.connect(lambda: self.add_row())
        self.remove_button.clicked.connect(self._remove_selected)
        row_buttons.addWidget(self.add_button)
        row_buttons.addWidget(self.remove_button)
        row_buttons.addStretch()
        layout.addLayout(row_buttons)
        buttons = dialog_buttons(
            language, QDialogButtonBox.StandardButton.Save, QDialogButtonBox.StandardButton.Cancel,
        )
        buttons.accepted.connect(self._on_save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def add_row(self, pair: RoutingPair | None = None) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        for column in range(2):
            combo = NoWheelComboBox()
            combo.addItem(self._tr("— Select node —"), None)
            for node in self._nodes:
                combo.addItem(node, node)
            if pair is not None:
                combo.setCurrentIndex(combo.findData(pair[column]))
            self.table.setCellWidget(row, column, combo)

    def _remove_selected(self) -> None:
        rows = sorted({index.row() for index in self.table.selectionModel().selectedRows()}, reverse=True)
        for row in rows or [self.table.rowCount() - 1]:
            if row >= 0:
                self.table.removeRow(row)

    def _on_save(self) -> None:
        pairs = []
        for row in range(self.table.rowCount()):
            nodes = [self.table.cellWidget(row, column).currentData() for column in range(2)]
            if nodes == [None, None]:
                continue  # An untouched new row is not a pair.
            if None in nodes:
                QMessageBox.warning(
                    self, self._tr("Invalid Routing Pair"), self._tr("Select a node on both sides of each pair."),
                )
                return
            pairs.append(nodes)
        try:
            self._pairs = normalize_routing_pairs(pairs)
        except ValueError as exc:
            QMessageBox.warning(self, self._tr("Invalid Routing Pair"), str(exc))
            return
        self.accept()

    def pairs(self) -> tuple[RoutingPair, ...]:
        return self._pairs


class ManualPairingDialog(QDialog):
    """Lets the user choose which new-baseline file each old-baseline file pairs with.

    The chosen pairing is returned via pair_map() after Save.
    """

    def __init__(
        self,
        parent,
        old_folder: Path,
        new_folder: Path,
        previous: dict[str, str | None] | None = None,
        *,
        language: str = "en",
    ) -> None:
        super().__init__(parent)
        self._tr = partial(translate, language)
        self.setWindowTitle(self._tr("Manual DBC Pairing"))
        self.resize(780, 520)
        self._pair_map: dict[str, str | None] = {}

        old_files = sorted(collect_dbc_files(old_folder))
        new_files = sorted(collect_dbc_files(new_folder))

        layout = QVBoxLayout(self)
        hint = QLabel(self._tr(
            "Pick the new-baseline file for each old-baseline file. Old files set to "
            "\"— Removed (no pair) —\" are reported as removed; new files not selected "
            "in any pair are reported as added."
        ))
        hint.setObjectName("hintLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        counts = QLabel(self._tr("{old} old file(s)  ·  {new} new file(s)", old=len(old_files), new=len(new_files)))
        counts.setObjectName("hintLabel")
        layout.addWidget(counts)

        self.table = QTableWidget(len(old_files), 2)
        self.table.setHorizontalHeaderLabels([self._tr("Old Baseline DBC"), self._tr("New Baseline DBC")])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)

        for row, old_rel in enumerate(old_files):
            old_item = QTableWidgetItem(old_rel)
            old_item.setToolTip(old_rel)
            self.table.setItem(row, 0, old_item)

            combo = NoWheelComboBox()
            combo.addItem(self._tr("— Removed (no pair) —"), None)
            for new_rel in new_files:
                combo.addItem(new_rel, new_rel)
            # Restore the previously saved choice; otherwise default to the
            # same relative path, mirroring auto pairing.
            if previous is not None and old_rel in previous:
                target = previous[old_rel]
            elif old_rel in new_files:
                target = old_rel
            else:
                target = None
            if target is not None and target in new_files:
                combo.setCurrentIndex(1 + new_files.index(target))
            self.table.setCellWidget(row, 1, combo)

        layout.addWidget(self.table)

        buttons = dialog_buttons(
            language, QDialogButtonBox.StandardButton.Save, QDialogButtonBox.StandardButton.Cancel,
        )
        buttons.accepted.connect(self._on_save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _on_save(self) -> None:
        pair_map: dict[str, str | None] = {}
        used_new: dict[str, str] = {}
        duplicates: list[str] = []
        for row in range(self.table.rowCount()):
            old_rel = self.table.item(row, 0).text()
            new_rel = self.table.cellWidget(row, 1).currentData()
            pair_map[old_rel] = new_rel
            if new_rel:
                if new_rel in used_new:
                    duplicates.append(self._tr(
                        "{file} (paired with {first} and {second})",
                        file=new_rel, first=used_new[new_rel], second=old_rel,
                    ))
                else:
                    used_new[new_rel] = old_rel
        if duplicates:
            QMessageBox.warning(
                self,
                self._tr("Duplicate Pairing"),
                self._tr("Each new DBC file can only be paired once:") + "\n" + "\n".join(duplicates),
            )
            return
        self._pair_map = pair_map
        self.accept()

    def pair_map(self) -> dict[str, str | None]:
        return dict(self._pair_map)


class CompareTab(QWidget):
    """Compare two DBC files or baseline folders and export an Excel report."""

    title_key = "DBC Compare"
    subtitle_key = "Compare DBC baselines. Review message and signal changes in Excel."
    busy_changed = Signal(bool)

    def __init__(
        self,
        settings: QSettings,
        *,
        gui_language: str = "en",
        report_language: str = "gui",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.worker: CompareWorker | None = None
        self.export_worker: ExportWorker | None = None
        self.ecu_worker: EcuDiscoveryWorker | None = None
        # Kept for the window's lifetime so reopening an ECU dialog does not parse unchanged files.
        self._ecu_cache: EcuNodeCache = {}
        self._pending_output_path: Path | None = None
        self.last_report: Path | None = None
        self._settings = settings
        self._binder = TextBinder(gui_language)
        self._report_language = report_language
        self._pending_report_language = "en"
        self._status = ("Ready to compare", {})

        self.old_input = DropLineEdit()
        self.new_input = DropLineEdit()
        self.input_mode = NoWheelComboBox()
        self.input_mode.addItem("Folders", "folders")
        self.input_mode.addItem("Files", "files")
        self._bind_text(self.input_mode.setAccessibleName, "Input Type")
        self.output_input = QLineEdit()
        self.run_button = self._text_widget(QPushButton, "Run Compare")
        self.manual_pair_button = self._text_widget(QPushButton, "Manual Pairing…")
        self.ecu_pair_button = self._text_widget(QPushButton, "ECU Pairing…")
        self.open_button = self._text_widget(QPushButton, "Open Report")
        self.focus_checkbox = self._text_widget(QCheckBox, "ECU Focus")
        self.focus_button = self._text_widget(QPushButton, "Select ECUs…")
        self.focus_hint = QLabel()
        self.focus_hint.setWordWrap(True)
        self.focus_hint.setObjectName("hintLabel")
        self._focus_nodes: set[str] = set()
        self._ecu_load_mode = "pairing"  # "pairing" | "focus" | "routing"
        self.routing_checkbox = self._text_widget(QCheckBox, "Ignore Routed Messages")
        self.routing_button = self._text_widget(QPushButton, "Routing Pairs…")
        self.routing_hint = QLabel()
        self.routing_hint.setWordWrap(True)
        self.routing_hint.setObjectName("hintLabel")
        self._routing_pairs: tuple[RoutingPair, ...] = ()
        self.progress = QProgressBar()
        self.log_view = QTextEdit()
        self.run_status = QLabel()
        self.run_status.setObjectName("runStatus")
        self.run_status.setWordWrap(True)

        # Manual pairing saved from the Manual Pairing dialog, plus the folder
        # inputs it was built for; invalidated when either folder changes.
        self._saved_pair_map: dict[str, str | None] | None = None
        self._saved_pair_folders: tuple[str, str] | None = None
        self._saved_ecu_map: dict[str, str] = {}
        self._saved_ecu_inputs: tuple[str, str, str] | None = None
        self._ecu_load_inputs: tuple[str, str, str] | None = None

        self.chk_include_unchanged = self._text_widget(QCheckBox, "Include Unchanged")
        self._bind_text(
            self.chk_include_unchanged.setToolTip,
            "Include unchanged messages and signals within the current ECU scope."
        )

        self._build_layout()
        self._wire_events()
        self._restore_paths()
        self._update_language()

    @property
    def _gui_language(self) -> str:
        return self._binder.language

    def set_languages(self, gui_language: str, report_language: str) -> None:
        self._report_language = report_language
        self._binder.language = gui_language
        self._update_language()

    def is_busy(self) -> bool:
        return any(worker and worker.isRunning() for worker in self._workers())

    def stop_workers(self) -> None:
        """Detach and stop running threads before Qt destroys them.

        Otherwise the app crashes with "QThread destroyed while running".
        """
        for worker in self._workers():
            if worker and worker.isRunning():
                worker.disconnect()
                worker.terminate()
                worker.wait(3000)

    def wait_for_workers(self, timeout_ms: int = 5000) -> None:
        for worker in self._workers():
            if worker:
                worker.wait(timeout_ms)

    def _workers(self) -> tuple[QThread | None, ...]:
        return (self.worker, self.export_worker, self.ecu_worker)

    def _tr(self, key: str, **parameters: object) -> str:
        return self._binder.tr(key, **parameters)

    def _bind_text(self, setter, key: str) -> None:
        self._binder.bind(setter, key)

    def _text_widget(self, widget_type, key: str):
        return self._binder.widget(widget_type, key)

    def _setting_key(self, name: str) -> str:
        return _SETTINGS_PREFIX + name

    def _update_language(self) -> None:
        self._binder.set_language(self._binder.language)
        self.input_mode.setItemText(self.input_mode.findData("folders"), self._tr("Folders"))
        self.input_mode.setItemText(self.input_mode.findData("files"), self._tr("Files"))
        self._update_input_labels()
        self._update_focus_controls()
        self._update_routing_controls()
        status, parameters = self._status
        self._set_status(status, **parameters)

    def _set_status(self, key: str, **parameters: object) -> None:
        self._status = (key, parameters)
        if "status" in parameters:
            parameters = {**parameters, "status": self._tr(parameters["status"])}
        self.run_status.setText(self._tr(key, **parameters))

    def _build_layout(self) -> None:
        # Baselines and report settings follow the comparison workflow.
        input_group, form = section(self._binder, "Baselines")

        mode_label = self._text_widget(QLabel, "Input Type")
        mode_label.setBuddy(self.input_mode)
        form.addWidget(mode_label, 0, 0)
        self.input_mode.setMinimumWidth(140)
        form.addWidget(self.input_mode, 0, 1, alignment=Qt.AlignmentFlag.AlignLeft)

        old_label = self.old_label = QLabel()
        old_label.setBuddy(self.old_input)
        form.addWidget(old_label, 1, 0)
        form.addWidget(self.old_input, 1, 1)
        old_button = self._text_widget(QPushButton, "Browse")
        old_button.clicked.connect(lambda: self._choose_baseline(self.old_input))
        form.addWidget(old_button, 1, 2)

        new_label = self.new_label = QLabel()
        new_label.setBuddy(self.new_input)
        form.addWidget(new_label, 2, 0)
        form.addWidget(self.new_input, 2, 1)
        new_button = self._text_widget(QPushButton, "Browse")
        new_button.clicked.connect(lambda: self._choose_baseline(self.new_input))
        form.addWidget(new_button, 2, 2)

        pairing_row = QHBoxLayout()
        pairing_row.setSpacing(8)
        pairing_hint = self.pairing_hint = QLabel()
        pairing_hint.setObjectName("hintLabel")
        pairing_hint.setWordWrap(True)
        pairing_row.addWidget(pairing_hint, 1)
        pairing_row.addWidget(self.manual_pair_button)
        pairing_row.addWidget(self.ecu_pair_button)
        form.addLayout(pairing_row, 3, 0, 1, 3)

        report_group, report_form = section(self._binder, "Report")
        output_label = self._text_widget(QLabel, "Report Path (optional)")
        output_label.setBuddy(self.output_input)
        self._bind_text(self.output_input.setAccessibleName, "Report Path (optional)")
        report_form.addWidget(output_label, 0, 0)
        self._path_labels = (old_label, new_label, output_label)
        report_form.addWidget(self.output_input, 0, 1)
        output_button = self._text_widget(QPushButton, "Browse")
        self._bind_text(output_button.setAccessibleName, "Browse report output path")
        output_button.clicked.connect(self._choose_report)
        report_form.addWidget(output_button, 0, 2)
        report_form.addWidget(self.chk_include_unchanged, 1, 0, 1, 3)
        self._browse_buttons = (old_button, new_button, output_button)

        focus_row = QHBoxLayout()
        focus_row.setSpacing(12)
        focus_row.addWidget(self.focus_checkbox)
        focus_row.addWidget(self.focus_button)
        focus_row.addStretch()
        report_form.addLayout(focus_row, 2, 0, 1, 3)
        report_form.addWidget(self.focus_hint, 3, 0, 1, 3)

        routing_row = QHBoxLayout()
        routing_row.setSpacing(12)
        routing_row.addWidget(self.routing_checkbox)
        routing_row.addWidget(self.routing_button)
        routing_row.addStretch()
        report_form.addLayout(routing_row, 4, 0, 1, 3)
        report_form.addWidget(self.routing_hint, 5, 0, 1, 3)
        self._bind_text(
            self.routing_checkbox.setToolTip,
            "Folders only: hide a message a gateway ECU receives in one DBC and sends again "
            "in another DBC. The original message stays in the report."
        )
        self._bind_text(
            self.routing_button.setToolTip,
            "Pair the node names one gateway ECU has on different buses."
        )

        # Action buttons
        self.run_button.setObjectName("primaryButton")
        self._bind_text(
            self.run_button.setToolTip,
            "Compare two DBC files directly in Files mode. In Folders mode, use saved manual "
            "mapping, including Removed rows; otherwise use automatic matching. "
            "Saved ECU pairing applies in either mode."
        )
        self._bind_text(
            self.manual_pair_button.setToolTip,
            "Choose which new-baseline file each old-baseline file is compared against."
        )
        self._bind_text(
            self.ecu_pair_button.setToolTip,
            "Pair renamed ECU nodes to avoid routing changes caused only by node renaming."
        )
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addWidget(self.run_status, 1)
        buttons.addWidget(self.open_button)
        buttons.addWidget(self.run_button)

        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.hide()
        self.open_button.setEnabled(False)
        self.log_view.setObjectName("logView")
        self.log_view.setReadOnly(True)
        self._bind_text(self.log_view.setPlaceholderText, "Comparison progress and results will appear here.")
        self.log_view.setMinimumHeight(120)
        # Let the log fill the remaining space without forcing its size hint
        # onto the height-for-width layout of the scroll area.
        self.log_view.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)

        log_label = self._text_widget(QLabel, "Execution Log")
        log_label.setObjectName("hintLabel")

        # Keep actions outside the scroll area, including at the minimum size.
        baseline_content = QWidget()
        baseline_layout = QVBoxLayout(baseline_content)
        baseline_layout.setContentsMargins(0, 0, 0, 0)
        baseline_layout.setSpacing(10)
        baseline_layout.addWidget(input_group)
        baseline_layout.addWidget(report_group)
        baseline_layout.addWidget(log_label)
        baseline_layout.addWidget(self.log_view, 1)
        workspace = scrollable(baseline_content)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 10, 0, 0)
        layout.setSpacing(10)
        layout.addWidget(workspace)
        layout.addWidget(self.progress)
        layout.addLayout(buttons)

        focus_order = (
            self.input_mode,
            self.old_input, old_button, self.new_input, new_button,
            self.manual_pair_button, self.ecu_pair_button, self.output_input, output_button,
            self.chk_include_unchanged, self.focus_checkbox, self.focus_button,
            self.routing_checkbox, self.routing_button,
            self.run_button, self.open_button,
        )
        for first, second in zip(focus_order, focus_order[1:]):
            QWidget.setTabOrder(first, second)

    def _set_actions_enabled(self, enabled: bool) -> None:
        self.run_button.setEnabled(enabled)
        self.manual_pair_button.setEnabled(enabled and not self._files_mode())
        self.ecu_pair_button.setEnabled(enabled)
        self.input_mode.setEnabled(enabled)
        self.focus_checkbox.setEnabled(enabled)
        self._update_focus_controls()
        self._update_routing_controls()
        self.chk_include_unchanged.setEnabled(enabled)
        for control in (self.old_input, self.new_input, self.output_input, *self._browse_buttons):
            control.setEnabled(enabled)
        self.busy_changed.emit(not enabled)

    def _wire_events(self) -> None:
        self.run_button.clicked.connect(self._run_compare)
        self.manual_pair_button.clicked.connect(self._open_manual_pairing)
        self.ecu_pair_button.clicked.connect(self._open_ecu_pairing)
        self.input_mode.currentIndexChanged.connect(self._on_input_mode_changed)
        self.open_button.clicked.connect(self._open_report)
        self.old_input.textChanged.connect(self._invalidate_saved_pairing)
        self.new_input.textChanged.connect(self._invalidate_saved_pairing)
        for field in (self.old_input, self.new_input):
            field.textChanged.connect(self._update_output_hint)
            field.textChanged.connect(self._clear_focus)
        self.focus_checkbox.toggled.connect(self._toggle_focus)
        self.focus_button.clicked.connect(self._open_ecu_focus)
        self.routing_checkbox.toggled.connect(self._toggle_routing)
        self.routing_button.clicked.connect(self._open_routing_pairs)

    def _current_folder_inputs(self) -> tuple[str, str]:
        return (self.old_input.text().strip(), self.new_input.text().strip())

    def _current_inputs(self) -> tuple[str, str, str]:
        return (*self._current_folder_inputs(), self.input_mode.currentData())

    def _files_mode(self) -> bool:
        return self.input_mode.currentData() == "files"

    def _on_input_mode_changed(self) -> None:
        self._clear_saved_pairing()
        self._clear_focus()
        self._update_input_labels()

    def _update_input_labels(self) -> None:
        files = self._files_mode()
        self.old_label.setText(self._tr("Old Baseline DBC" if files else "Old Baseline Folder"))
        self.new_label.setText(self._tr("New Baseline DBC" if files else "New Baseline Folder"))
        self.old_input.setAccessibleName(self.old_label.text())
        self.new_input.setAccessibleName(self.new_label.text())
        for field in (self.old_input, self.new_input):
            field.set_files_mode(files, self._gui_language)
        for side, button in zip(("old", "new"), self._browse_buttons[:2]):
            button.setAccessibleName(self._tr(f"Browse {side} baseline {'dbc' if files else 'folder'}"))
        label_width = max(label.sizeHint().width() for label in self._path_labels)
        for label in self._path_labels:
            label.setFixedWidth(label_width)
        self.manual_pair_button.setEnabled(self.run_button.isEnabled() and not files)
        self._update_routing_controls()
        self.pairing_hint.setText(self._tr(
            "The selected DBC files are compared directly."
            if files else "Automatic DBC pairing by default."
        ))
        self._update_output_hint()

    def _clear_focus(self) -> None:
        self._focus_nodes.clear()
        self._update_focus_controls()

    def _toggle_focus(self, enabled: bool) -> None:
        self._update_focus_controls()
        if enabled:
            self._open_ecu_focus()

    def _update_focus_controls(self) -> None:
        enabled = self.focus_checkbox.isChecked()
        self.focus_button.setEnabled(enabled and self.run_button.isEnabled())
        self.focus_hint.setVisible(enabled)
        names = ", ".join(sorted(self._focus_nodes))
        self.focus_hint.setText(names or self._tr("Select at least one ECU node for focus"))
        self.focus_hint.setToolTip(names)

    def _routing_active(self) -> bool:
        return self.routing_checkbox.isChecked() and not self._files_mode()

    def _toggle_routing(self, enabled: bool) -> None:
        self._settings.setValue(self._setting_key("ignore_routed"), bool(enabled))
        self._update_routing_controls()

    def _update_routing_controls(self) -> None:
        idle = self.run_button.isEnabled()
        folders = not self._files_mode()
        self.routing_checkbox.setEnabled(idle and folders)
        self.routing_button.setEnabled(idle and folders)
        self.routing_hint.setVisible(self._routing_active())
        names = ", ".join(f"{first} <-> {second}" for first, second in self._routing_pairs)
        self.routing_hint.setText(names or self._tr("No routing pairs: only nodes with the same name are joined."))
        self.routing_hint.setToolTip(names)

    def _clear_saved_pairing(self) -> None:
        had_pairing = self._saved_pair_map is not None or bool(self._saved_ecu_map)
        self._saved_pair_map = None
        self._saved_pair_folders = None
        self._saved_ecu_map = {}
        self._saved_ecu_inputs = None
        if had_pairing:
            self._log("Baseline input changed — saved DBC and ECU pairing discarded.")

    def _invalidate_saved_pairing(self) -> None:
        if (
            self._saved_pair_folders and self._saved_pair_folders != self._current_folder_inputs()
        ) or (
            self._saved_ecu_inputs and self._saved_ecu_inputs != self._current_inputs()
        ):
            self._clear_saved_pairing()

    def _open_manual_pairing(self) -> bool:
        """Open the pairing dialog; returns True if a pairing was saved."""
        if self._files_mode():
            return False
        old_text, new_text = self._current_folder_inputs()
        # Guard empty text explicitly: Path("") is ".", which is_dir() accepts.
        if not old_text or not new_text or not Path(old_text).is_dir() or not Path(new_text).is_dir():
            QMessageBox.warning(self, self._tr("Invalid Input"), self._tr("Select valid old and new baseline folders first."))
            return False
        old_folder = Path(old_text)
        new_folder = Path(new_text)

        previous = self._saved_pair_map if self._saved_pair_folders == self._current_folder_inputs() else None
        try:
            dialog = ManualPairingDialog(
                self, old_folder, new_folder, previous=previous, language=self._gui_language,
            )
        except OSError as exc:
            QMessageBox.critical(self, self._tr("Load Failed"), self._tr("Unable to scan folders: {error}", error=exc))
            return False

        previous_status = self.run_status.text()
        self.run_status.setText(self._tr("Editing DBC pairing…"))
        try:
            accepted = dialog.exec() == QDialog.DialogCode.Accepted
        finally:
            self.run_status.setText(previous_status)
        if not accepted:
            return False

        self._saved_pair_map = dialog.pair_map()
        self._saved_pair_folders = self._current_folder_inputs()
        paired = sum(1 for new_rel in self._saved_pair_map.values() if new_rel)
        unpaired = len(self._saved_pair_map) - paired
        if unpaired:
            self._log(
                f"Manual pairing saved: {paired} pair(s), {unpaired} old file(s) marked Removed"
            )
        else:
            self._log(
                f"Manual pairing saved: {paired} pair(s) — Run Compare will use it"
            )
        return True

    def _validated_baselines(self) -> tuple[Path, Path] | None:
        old_text, new_text = self._current_folder_inputs()
        paths = (Path(old_text), Path(new_text))
        if self._files_mode():
            valid = all(path.is_file() and path.suffix.lower() == ".dbc" for path in paths)
            message = "Select valid old and new DBC files."
        else:
            valid = all(path.is_dir() for path in paths)
            message = "Select valid old and new baseline folders."
        # Empty text must not be accepted as Path(""), which points to cwd.
        if not old_text or not new_text or not valid:
            QMessageBox.warning(self, self._tr("Invalid Input"), self._tr(message))
            return None
        return paths

    def _open_ecu_pairing(self) -> None:
        self._scan_ecu_nodes("pairing")

    def _open_ecu_focus(self) -> None:
        self._scan_ecu_nodes("focus")

    def _open_routing_pairs(self) -> None:
        self._scan_ecu_nodes("routing")

    def _scan_ecu_nodes(self, mode: str) -> None:
        paths = self._validated_baselines()
        if paths is None:
            return
        self._ecu_load_inputs = self._current_inputs()
        self._ecu_load_mode = mode
        self._set_actions_enabled(False)
        self.open_button.setEnabled(False)
        self.progress.setRange(0, 0)
        self.progress.show()
        self._set_status("Loading ECU nodes…")
        self.ecu_worker = EcuDiscoveryWorker(*paths, cache=self._ecu_cache)
        self.ecu_worker.loaded.connect(self._on_ecu_nodes_loaded)
        self.ecu_worker.failed.connect(self._ecu_load_failed)
        self.ecu_worker.start()

    def _finish_ecu_loading(self) -> None:
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.progress.hide()
        self._set_actions_enabled(True)
        self.open_button.setEnabled(self.last_report is not None)
        self._set_status("Ready to compare")

    def _on_ecu_nodes_loaded(self, old_nodes: list[str], new_nodes: list[str]) -> None:
        if self._ecu_load_inputs != self._current_inputs():
            self._finish_ecu_loading()
            return
        previous = (
            self._saved_ecu_map if self._saved_ecu_inputs == self._current_inputs() else {}
        )
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.progress.hide()
        self._set_status({
            "focus": "Selecting focus ECUs…",
            "routing": "Editing routing pairs…",
        }.get(self._ecu_load_mode, "Editing ECU pairing…"))
        try:
            diagnostics = self.ecu_worker.diagnostics if self.ecu_worker else []
            if diagnostics:
                for entry in diagnostics:
                    self._log(f"Parse error: {entry.side} {entry.path}: {entry.reason}")
                QMessageBox.warning(self, self._tr("Some DBC files could not be read"), self._tr(
                    "{count} DBC file(s) were skipped. Only nodes from readable files are listed. See log for details.",
                    count=len(diagnostics),
                ))
            if self._ecu_load_mode == "routing":
                dialog = RoutingPairsDialog(
                    self, sorted(set(old_nodes) | set(new_nodes)), self._routing_pairs,
                    language=self._gui_language,
                )
                if dialog.exec() == QDialog.DialogCode.Accepted:
                    self._routing_pairs = dialog.pairs()
                    self._settings.setValue(
                        self._setting_key("routing_pairs"), json.dumps([list(pair) for pair in self._routing_pairs]),
                    )
                    self._update_routing_controls()
                    self._log(f"Routing pairs saved: {len(self._routing_pairs)} pair(s).")
            elif self._ecu_load_mode == "focus":
                # A previous node can disappear when the files change on disk.
                self._focus_nodes.intersection_update(set(old_nodes) | set(new_nodes))
                dialog = EcuFocusDialog(
                    self, old_nodes, new_nodes, previous, self._focus_nodes, language=self._gui_language,
                )
                if dialog.exec() == QDialog.DialogCode.Accepted:
                    self._focus_nodes = dialog.selected_nodes()
            else:
                dialog = EcuPairingDialog(self, old_nodes, new_nodes, previous=previous, language=self._gui_language)
                if dialog.exec() == QDialog.DialogCode.Accepted:
                    self._saved_ecu_map = dialog.pair_map()
                    self._saved_ecu_inputs = self._current_inputs()
                    if previous != self._saved_ecu_map:
                        self._clear_focus()
                    self._log(f"ECU pairing saved: {len(self._saved_ecu_map)} renamed node pair(s).")
        finally:
            self._finish_ecu_loading()

    def _ecu_load_failed(self, message: str) -> None:
        self._finish_ecu_loading()
        self._log(f"Unable to load ECU nodes: {message}")
        QMessageBox.critical(self, self._tr("ECU Load Failed"), message)

    def _choose_baseline(self, target: QLineEdit) -> None:
        if self._files_mode():
            path, _ = QFileDialog.getOpenFileName(
                self, self._tr("Select Baseline DBC"), target.text().strip(), self._tr("DBC files (*.dbc)")
            )
        else:
            path = QFileDialog.getExistingDirectory(self, self._tr("Select Baseline Folder"))
        if path:
            # Qt hands back forward slashes; normalize to the native separator so
            # every path field reads the same way.
            target.setText(str(Path(path)))

    def _choose_report(self) -> None:
        suggested_path = self.output_input.text().strip()
        if not suggested_path:
            suggested_path = str(self._automatic_report_path() or "")
        path, _ = QFileDialog.getSaveFileName(
            self, self._tr("Save Excel Report"), suggested_path, self._tr("Excel (*.xlsx)")
        )
        if path:
            if not path.lower().endswith(".xlsx"):
                path += ".xlsx"
            self.output_input.setText(str(Path(path)))

    def _automatic_report_path(self) -> Path | None:
        old, new = self._current_folder_inputs()
        if old and new:
            return default_report_path(Path(old), Path(new))
        return None

    def _update_output_hint(self) -> None:
        automatic = self._automatic_report_path()
        if automatic is not None:
            hint = self._tr("Automatic: {path}", path=automatic)
        else:
            hint = self._tr("Automatic: beside NEW as compared_<old>_vs_<new>.xlsx")
        self.output_input.setPlaceholderText(hint)
        self.output_input.setToolTip(hint)

    def _complete_manual_pairing(self) -> dict[str, str | None] | None:
        """Honor saved mappings for these inputs, including explicit Removed rows."""
        pair_map = self._saved_pair_map
        if (
            not self._files_mode()
            and pair_map is not None
            and self._saved_pair_folders == self._current_folder_inputs()
        ):
            return pair_map
        return None

    def _run_compare(self) -> None:
        # A saved manual DBC mapping overrides automatic file pairing.
        pair_map = self._complete_manual_pairing()
        self._start_compare(pair_map=pair_map)

    def _start_compare(self, pair_map: dict[str, str | None] | None) -> None:
        paths = self._validated_baselines()
        if paths is None:
            return
        old_folder, new_folder = paths
        if self._files_mode():
            pair_map = None
        output_text = self.output_input.text().strip()
        output_path = Path(output_text) if output_text else default_report_path(old_folder, new_folder)
        if output_path.suffix.lower() != ".xlsx":
            QMessageBox.warning(self, self._tr("Invalid Output"), self._tr("Report path must end with .xlsx."))
            return

        focus_nodes = self._focus_nodes if self.focus_checkbox.isChecked() else set()
        if self.focus_checkbox.isChecked() and not focus_nodes:
            QMessageBox.warning(self, self._tr("ECU Focus"), self._tr("Select at least one ECU node for focus"))
            return

        self._pending_output_path = output_path
        self._pending_report_language = (
            self._gui_language if self._report_language == "gui" else self._report_language
        )
        self.log_view.clear()
        pairing = (
            "direct file comparison" if self._files_mode()
            else "manual pairing" if pair_map is not None else "auto pairing"
        )
        ecu_map = self._saved_ecu_map if self._saved_ecu_inputs == self._current_inputs() else {}
        mode = ", include unchanged" if self.chk_include_unchanged.isChecked() else ", changes only"
        self._log(f"Starting comparison ({pairing}{mode})...")
        if ecu_map:
            self._log(f"Using {len(ecu_map)} ECU node pair(s).")
        ignore_routed = self._routing_active()
        if ignore_routed:
            self._log(f"Ignoring routed messages ({len(self._routing_pairs)} routing pair(s)).")
        self.progress.setRange(0, 0)
        self.progress.show()
        self._set_status("Comparing baselines…")
        self._set_actions_enabled(False)
        self.open_button.setEnabled(False)
        self.worker = CompareWorker(
            old_folder, new_folder, pair_map,
            include_unchanged=self.chk_include_unchanged.isChecked(),
            ecu_map=ecu_map,
            focus_nodes=focus_nodes,
            ignore_routed=ignore_routed,
            routing_pairs=self._routing_pairs,
        )
        self.worker.log.connect(self._log)
        self.worker.compared.connect(self._on_compared)
        self.worker.failed.connect(self._failed)
        self.worker.start()

    def _on_compared(self, result: ComparisonResult) -> None:
        if result.ignore_routed:
            self._log(
                f"Routed messages: {len(result.routed_messages)} found, "
                f"{result.routed_messages_ignored} with changes hidden."
            )
        self._set_status("Writing Excel report…")
        self.export_worker = ExportWorker(
            result, self._pending_output_path, language=self._pending_report_language,
        )
        self.export_worker.log.connect(self._log)
        self.export_worker.completed.connect(self._completed)
        self.export_worker.failed.connect(self._failed)
        self.export_worker.start()

    def _restore_paths(self) -> None:
        # Older sessions may have stored forward-slash paths; normalize on load
        # so all three fields use the native separator.
        key = self._setting_key
        mode_index = self.input_mode.findData(self._settings.value(key("input_mode"), "folders"))
        self.input_mode.setCurrentIndex(max(0, mode_index))
        if val := self._settings.value(key("last_old_folder")):
            self.old_input.setText(str(Path(str(val))))
        if val := self._settings.value(key("last_new_folder")):
            self.new_input.setText(str(Path(str(val))))
        report_path_is_explicit = self._settings.value(key("report_path_is_explicit"), False, type=bool)
        if report_path_is_explicit and (val := self._settings.value(key("last_report_path"))):
            self.output_input.setText(str(Path(str(val))))
        self._routing_pairs = self._stored_routing_pairs()
        self.routing_checkbox.setChecked(self._settings.value(key("ignore_routed"), False, type=bool))

    def _stored_routing_pairs(self) -> tuple[RoutingPair, ...]:
        stored = self._settings.value(self._setting_key("routing_pairs"), "")
        if not stored:
            return ()
        try:
            return normalize_routing_pairs(json.loads(str(stored)))
        except (TypeError, ValueError) as exc:
            self._log(f"Saved routing pairs ignored (unreadable): {exc}")
            return ()

    def _save_paths(self) -> None:
        key = self._setting_key
        self._settings.setValue(key("input_mode"), self.input_mode.currentData())
        self._settings.setValue(key("last_old_folder"), self.old_input.text())
        self._settings.setValue(key("last_new_folder"), self.new_input.text())
        self._settings.setValue(key("last_report_path"), self.output_input.text())
        self._settings.setValue(key("report_path_is_explicit"), bool(self.output_input.text().strip()))

    def _completed(self, report_path: Path, summary: dict) -> None:
        self.progress.setRange(0, 1)
        self.progress.setValue(1)
        self.progress.hide()
        self._set_actions_enabled(True)
        self.open_button.setEnabled(True)
        self.last_report = report_path
        status = "Report incomplete" if summary.get("completeness") == "Incomplete" else "Report ready"
        self._set_status(
            "{status} · {changes} changes · {errors} file errors",
            status=status, changes=summary["Total Changes"], errors=summary.get("parse_error_count", 0),
        )
        self._log(f"Report generated: {report_path}")
        self._log(f"Total changes: {summary['Total Changes']}")
        self._save_paths()

    def _failed(self, message: str) -> None:
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.progress.hide()
        self._set_actions_enabled(True)
        self._set_status("Comparison failed — see log")
        self._log(f"Failed: {message}")
        QMessageBox.critical(self, self._tr("Comparison Failed"), message)

    def _open_report(self) -> None:
        if self.last_report and self.last_report.exists():
            os.startfile(self.last_report)
        else:
            QMessageBox.information(
                self, self._tr("Report Not Found"), self._tr("The report file no longer exists. Run the comparison again.")
            )

    def _log(self, message: str) -> None:
        self.log_view.append(message)
