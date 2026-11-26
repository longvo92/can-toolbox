"""The application window: a CANoe-style log viewer with dockable Trace and Graphics."""

from __future__ import annotations

import dataclasses
import datetime
import json
import math
import os
from functools import partial
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDockWidget,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from can_toolbox.canlog.workspace import OFFSET_LIMIT_S, PlottedSignal, SignalGroup, TraceDisplay
from can_toolbox.ui.logview.dialogs import (
    LOG_FILTER,
    LOG_SUFFIXES,
    WORKSPACE_FILTER,
    ChannelDialog,
    DbcDialog,
    GoToTimeDialog,
    default_channels,
)
from can_toolbox.ui.logview.export_dialog import ExportDialog
from can_toolbox.ui.logview.log_set import LogEntry, LogSet
from can_toolbox.ui.logview.logs_panel import LogsPanel
from can_toolbox.ui.logview.panels import (
    STATISTICS_COLUMNS,
    TRACE_COLUMNS_KEY,
    FilterBar,
    SignalBrowser,
    build_info_view,
    build_statistics_table,
    build_trace_view,
    fill_statistics,
    wrap_filter_bar,
)
from can_toolbox.ui.logview.signal_panel import SignalPanel
from can_toolbox.ui.logview.signal_set import SignalSet
from can_toolbox.ui.logview.tasks import Task, build_merged_view, decode_series, load_view, rebuild_view
from can_toolbox.ui.logview.trace import COLUMNS, TraceModel
from can_toolbox.ui.theme import icon as themed_icon
from can_toolbox.ui.theme import manager as theme_manager
from can_toolbox.ui.tool_windows import ToolWindow
from can_toolbox.ui.widgets import TextBinder

SETTINGS_PREFIX = "logview/"
# 4: the main toolbar, the filter toolbar and the Signal Values dock are gone, so
# an older saved layout must not be restored.
STATE_VERSION = 4
ZOOM_STEP = 1.6
RECENT_LOGS = 8
# Expanding more rows than this asks first: every one of them is decoded.
EXPAND_CONFIRM_ROWS = 100_000
# The largest offset the Logs panel accepts, in seconds (ten years).
# "0" turns off compiling the log kernels after the window shows (tests set it).
WARM_UP_ENV = "CAN_TOOLBOX_WARM_UP"
# "0" turns off the Save / Discard / Cancel question before the workspace is replaced (tests set it).
SAVE_PROMPT_ENV = "CAN_TOOLBOX_SAVE_PROMPT"


def _plotted(entry, drawn) -> PlottedSignal:
    """What a workspace stores: whether this signal is drawn, and its colour."""
    return PlottedSignal(entry.ref, entry in drawn, entry.color_index)


class LogViewerWindow(QMainWindow):
    """Trace, graphics and signal browser around one open log.

    Tools that are not the viewer (DBC Compare, BLF → MAT) live in their own
    windows; see :class:`can_toolbox.ui.main_window.MainWindow`.
    """

    busy_changed = Signal(bool)

    def __init__(
        self,
        settings: QSettings,
        *,
        gui_language: str = "en",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._binder = TextBinder(gui_language)
        self.logs = LogSet(self)
        self.worker: Task | None = None
        self._queue: list[str] = []
        self.stats_worker: Task | None = None
        self.warm_worker: Task | None = None
        self.cleanup_worker: Task | None = None
        # Start-up notes (warm-up, old cache), kept so the info view still shows them after a log loads.
        self._session_notes: list[str] = []
        # The logs of the folder being added, and the ones among them that could not be read.
        self._batch_paths: set[str] = set()
        self._batch_failed: list[tuple[str, str]] = []
        # What to say about a folder once the merged view of it is on screen (that view sets its own status).
        self._batch_status: tuple[str, dict] | None = None
        # True while the worker builds a merged view.
        self._building = False
        # Sources of the workspace that were not found: kept so saving does not drop them from the file.
        self._missing_sources: list = []
        # Channels the user chose per log path; a log not listed loads the default.
        self.channel_choices: dict[str, frozenset[int]] = {}
        # The DBC set the running load was started with.
        self._loading_dbcs: list[tuple[str, int]] = []
        # Superseded statistics threads stay referenced until they finish; a
        # QThread destroyed while running aborts the process.
        self._retired: list[Task] = []
        self._stats_dirty = True
        self._loaded_summary: dict[str, str] = {}
        self.last_export = None
        # Background decoding of the signal list: one worker at a time.
        self.decode_worker: Task | None = None
        self._decode_queue: list = []
        self._decoding: set = set()
        self._fixed = None  # FixedIndex of the trace; only built in fixed position
        # Set while the window moves the trace selection itself, so that it is not taken for the user's.
        self._syncing_trace = False
        # What Go to Time last accepted, offered again the next time in this session.
        self._go_to_text = ""
        self._closing = False
        self._pending_workspace = None
        # Channel mapping a log was just asked to take (by path) and the logs to map again from memory.
        self._requested_mapping: dict[str, str | None] = {}
        self._rebuild_paths: set[str] = set()
        self._loading_setup: tuple[int, str | None] = (0, None)
        self._requested_offset: dict[str, int] = {}
        # Logs read for Add Logs / Add Folder: enabled beside the others instead of alone.
        self._add_also: set[str] = set()
        # The merged view is built on the one worker, after loads; a change asks for another build and
        # a result older than the last request is dropped.
        self._build_pending = False
        self._build_generation = 0
        self._build_dbcs: list = []
        # Zoom and cursors a change of settings hands on to the view that replaces the one on screen.
        self._inherited: tuple | None = None
        # Finishes a workspace once its merged view exists.
        self._deferred_workspace = None
        self._pending_workspace_path: Path | None = None
        # The workspace file opened or saved in this session, and what it held then (see is_dirty).
        self._workspace_path: Path | None = None
        self._saved_workspace = None
        self._engine_log: list[str] = []
        self._status: tuple[str, dict] = ("Open a BLF, ASC or MF4 log.", {})
        self._restored_layout = False
        self._laid_out = False
        self.log_path = settings.value(SETTINGS_PREFIX + "last_log", "", type=str)
        self.dbc_assignments: list[tuple[str, int]] = self._load_assignments()

        self.setWindowTitle("CAN Toolbox")
        self.resize(1280, 860)
        self.setMinimumSize(880, 600)
        self.setAcceptDrops(True)
        self._build_actions()
        self._build_widgets()
        self._build_docks()
        self._build_status_bar()
        self._build_menus()
        self._build_extra_menus()
        self._wire_events()
        self._update_language()
        self._set_controls_enabled()
        self._restore_window_state()
        self._mark_clean()

    # -- construction --------------------------------------------------------------

    def _build_widgets(self) -> None:
        from can_toolbox.ui.graphics import GraphPanel

        self.signals = SignalSet(self)
        self.model = TraceModel(self)
        self.trace = build_trace_view(self.model)
        self._restore_trace_columns()
        self.statistics = build_statistics_table()
        self.info = build_info_view()
        from can_toolbox.ui.settings_dialog import (
            SHOW_SAMPLES_KEY,
            cursor_width,
            line_width,
            show_samples,
            time_digits,
        )

        self.graph = GraphPanel(self._binder, actions=self.graph_actions)
        self.model.set_time_digits(time_digits(self._settings))
        self.graph.set_line_width(line_width(self._settings))
        self.graph.set_cursor_width(cursor_width(self._settings))
        self.graph.set_show_samples(show_samples(self._settings))
        self.graph.samples_toggled.connect(lambda shown: self._settings.setValue(SHOW_SAMPLES_KEY, shown))
        self.signal_panel = SignalPanel(self.signals, self._binder, self._settings)
        self.signal_browser = SignalBrowser(self._binder, settings=self._settings)
        self.logs_panel = LogsPanel(self.logs, self._binder)
        self.logs_panel.notes = self.merge_entry_notes
        self.filters = FilterBar(self._binder, settings=self._settings)
        # Graphics is the work surface every dock arranges itself around. Without a
        # real central widget Qt hands the leftover width to the dock areas, which
        # leaves dead space beside the panels. The signal list shares it, as in a
        # CANoe Graphics window.
        self.graph_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.graph_splitter.setObjectName("graphSplitter")
        self.graph_splitter.addWidget(self.signal_panel)
        self.graph_splitter.addWidget(self.graph)
        self.graph_splitter.setStretchFactor(0, 1)
        self.graph_splitter.setStretchFactor(1, 3)
        self.graph_splitter.setSizes([360, 900])
        self.setCentralWidget(self.graph_splitter)

        # The filter bar belongs to the trace it filters, not to the window.
        self.trace_panel = QWidget()
        trace_layout = QVBoxLayout(self.trace_panel)
        trace_layout.setContentsMargins(0, 0, 0, 0)
        trace_layout.setSpacing(0)
        trace_layout.addWidget(wrap_filter_bar(self.filters))
        trace_layout.addWidget(self.trace, 1)

    def _build_actions(self) -> None:
        self.open_action = self._action("Open Log…", "Ctrl+O", icon="open")
        self.reload_action = self._action("Reload", "F5", icon="reload")
        self.dbc_action = self._action("DBC Files…", icon="dbc")
        self.export_action = self._action("Export…", "Ctrl+E", icon="export")
        self.export_selection_action = self._action("Export Selection…")
        self.new_workspace_action = self._action("New Workspace", "Ctrl+N")
        self.open_workspace_action = self._action("Open Workspace…")
        self.save_workspace_action = self._action("Save Workspace…", "Ctrl+S")
        self.quit_action = self._action("Quit", "Ctrl+Q")
        self.channel_mapping_action = self._action("Channel Mapping…")
        self.merge_date_time_action = self._action("Merge by Date/Time", checkable=True)
        self.merge_timestamp_action = self._action("Merge by Time Stamp Only", checkable=True)
        self.merge_date_time_action.setChecked(True)
        self.add_logs_action = self._action("Add Logs…")
        self.add_folder_action = self._action("Add Folder…")
        self.fit_action = self._action("Fit", "Ctrl+0", icon="fit")
        self.fit_x_action = self._action("Fit X", "Ctrl+Shift+X", icon="fit-x")
        self.fit_y_action = self._action("Fit Y", "Ctrl+Shift+Y", icon="fit-y")
        self.zoom_in_action = self._action("Zoom In", "Ctrl++", icon="zoom-in")
        self.zoom_out_action = self._action("Zoom Out", "Ctrl+-", icon="zoom-out")
        self.cursor1_action = self._action("Cursor 1", icon="cursor-1", checkable=True)
        self.cursor1_action.setChecked(True)
        self.cursor2_action = self._action("Cursor 2", icon="cursor-2", checkable=True)
        # Ctrl+. one cursor, Ctrl+, two; pressing the mode already on hides the cursors.
        self.cursor_mode_one_action = self._action("One cursor", "Ctrl+.")
        self.cursor_mode_two_action = self._action("Two cursors", "Ctrl+,")
        self.go_to_time_action = self._action("Go to Time…", "Ctrl+G")
        self.statistics_action = self._action("Statistics", icon="statistics")
        self.info_action = self._action("Log Info", icon="info")
        self.signal_search_action = self._action("Signal search…", icon="search")
        self.signal_browser_action = self._action("Signal Browser")
        self.graph_actions = (self.fit_action, self.fit_x_action, self.fit_y_action,
                              self.zoom_in_action, self.zoom_out_action,
                              self.cursor1_action, self.cursor2_action)

    def _action(self, key: str, shortcut: str = "", *, icon: str = "", checkable: bool = False) -> QAction:
        action = QAction(self)
        self._binder.bind(action.setText, key)
        self._binder.bind(action.setToolTip, key)
        if shortcut:
            action.setShortcut(shortcut)
        if icon:
            action.setProperty("iconName", icon)
            action.setIcon(themed_icon(icon))
        action.setCheckable(checkable)
        return action

    def _theme_changed(self, _theme=None) -> None:
        self._update_icons()

    def _update_icons(self) -> None:
        """Re-tint every toolbar icon after a theme change."""
        for action in self.findChildren(QAction):
            name = action.property("iconName")
            if name:
                action.setIcon(themed_icon(str(name)))

    def _dock(self, key: str, widget: QWidget, area, object_name: str) -> QDockWidget:
        dock = QDockWidget(self)
        dock.setObjectName(object_name)
        self._binder.bind(dock.setWindowTitle, key)
        dock.setWidget(widget)
        self.addDockWidget(area, dock)
        return dock

    def _build_docks(self) -> None:
        # The side columns own their corners, so the browser keeps the full height
        # while Graphics and Trace stack beside it.
        for corner in (Qt.Corner.TopLeftCorner, Qt.Corner.BottomLeftCorner):
            self.setCorner(corner, Qt.DockWidgetArea.LeftDockWidgetArea)
        for corner in (Qt.Corner.TopRightCorner, Qt.Corner.BottomRightCorner):
            self.setCorner(corner, Qt.DockWidgetArea.RightDockWidgetArea)
        self.browser_window = ToolWindow(self, self.signal_browser, self._binder,
                                         settings=self._settings, key="signals")
        self.browser_window.hide()
        self.trace_dock = self._dock("Trace", self.trace_panel, Qt.DockWidgetArea.BottomDockWidgetArea, "traceDock")
        self.logs_dock = self._dock("Logs", self.logs_panel,
                                    Qt.DockWidgetArea.BottomDockWidgetArea, "logsDock")
        self.statistics_dock = self._dock("Statistics", self.statistics,
                                          Qt.DockWidgetArea.BottomDockWidgetArea, "statisticsDock")
        self.info_dock = self._dock("Log Info", self.info, Qt.DockWidgetArea.BottomDockWidgetArea, "logInfoDock")
        for dock in (self.statistics_dock, self.info_dock):
            self.splitDockWidget(self.trace_dock, dock, Qt.Orientation.Horizontal)
        # Logs shares the trace's corner as a tab, the way a second trace would.
        self.tabifyDockWidget(self.trace_dock, self.logs_dock)
        self.trace_dock.raise_()
        # A minimal first screen: toolbar, Graphics and Trace. Everything else is
        # one click away in View, or from the trace's own context menu.
        # Logs is a tab beside the trace from the start; the rest open on demand.
        self.panel_docks = (self.statistics_dock, self.info_dock)
        for dock in self.panel_docks:
            dock.hide()
        self._apply_default_dock_sizes()

    def _apply_default_dock_sizes(self) -> None:
        """Graphics keeps the centre; the browser is a narrow column, the trace wide.

        Dock sizes only stick once the window has a size of its own, so this runs
        again from :meth:`showEvent` unless a saved layout was restored.
        """
        # resizeDocks accepts docks of one area at a time.
        self.resizeDocks([self.trace_dock, self.statistics_dock, self.info_dock], [760, 340, 340],
                         Qt.Orientation.Horizontal)
        self.resizeDocks([self.trace_dock], [320], Qt.Orientation.Vertical)

    def _build_status_bar(self) -> None:
        self.status_label = QLabel()
        self.status_label.setObjectName("runStatus")
        self.file_label = QLabel()
        self.file_label.setObjectName("hintLabel")
        self.file_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.mapping_label = QLabel()
        self.mapping_label.setObjectName("hintLabel")
        self.mapping_label.hide()
        self.merge_label = QLabel()
        self.merge_label.setObjectName("warningLabel")
        self.merge_label.hide()
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setTextVisible(False)
        self.progress.setMaximumWidth(220)
        self.progress.hide()
        self.cancel_button = self._binder.widget(QPushButton, "Cancel")
        self.cancel_button.hide()
        bar = self.statusBar()
        bar.addWidget(self.status_label, 1)
        bar.addPermanentWidget(self.merge_label)
        bar.addPermanentWidget(self.mapping_label)
        bar.addPermanentWidget(self.file_label)
        bar.addPermanentWidget(self.progress)
        bar.addPermanentWidget(self.cancel_button)

    def _build_menus(self) -> None:
        self.file_menu = self.menuBar().addMenu("")
        self._binder.bind(self.file_menu.setTitle, "File")
        for action in (self.open_action, self.reload_action):
            self.file_menu.addAction(action)
        self.recent_menu = QMenu(self.file_menu)
        self._binder.bind(self.recent_menu.setTitle, "Recent Logs")
        self.file_menu.addMenu(self.recent_menu)
        self._fill_recent_menu()
        self.file_menu.addSeparator()
        self.file_menu.addAction(self.dbc_action)
        self.file_menu.addSeparator()
        for action in (self.new_workspace_action, self.open_workspace_action, self.save_workspace_action):
            self.file_menu.addAction(action)
        self.file_menu.addSeparator()
        self.file_menu.addAction(self.export_action)
        self.file_menu.addAction(self.export_selection_action)
        self.file_menu.addSeparator()
        self.file_menu.addAction(self.quit_action)

        self.view_menu = self.menuBar().addMenu("")
        self._binder.bind(self.view_menu.setTitle, "View")
        for dock, key in ((self.trace_dock, "Trace"), (self.logs_dock, "Logs"),
                          (self.statistics_dock, "Statistics"), (self.info_dock, "Log Info")):
            action = dock.toggleViewAction()
            self._binder.bind(action.setText, key)
            self.view_menu.addAction(action)
        self.view_menu.addAction(self.signal_browser_action)
        self.view_menu.addSeparator()
        for action in self.graph_actions:
            self.view_menu.addAction(action)
        self.view_menu.addAction(self.cursor_mode_one_action)
        self.view_menu.addAction(self.cursor_mode_two_action)
        self.view_menu.addAction(self.go_to_time_action)
        self.view_menu.addSeparator()
        self._build_display_menu()
        self.view_menu.addMenu(self.display_menu)

        self.measurement_menu = self.menuBar().addMenu("")
        self._binder.bind(self.measurement_menu.setTitle, "Measurement")
        from PySide6.QtGui import QActionGroup

        merge_group = QActionGroup(self)
        for action in (self.merge_date_time_action, self.merge_timestamp_action):
            merge_group.addAction(action)
            self.measurement_menu.addAction(action)
        self.measurement_menu.addSeparator()
        self.measurement_menu.addAction(self.add_logs_action)
        self.measurement_menu.addAction(self.add_folder_action)
        self.measurement_menu.addSeparator()
        self.measurement_menu.addAction(self.channel_mapping_action)

    def _build_display_menu(self) -> None:
        """Hex or decimal IDs and data bytes, symbolic or numeric signal values: one choice each."""
        from PySide6.QtGui import QActionGroup

        self.display_menu = QMenu(self)
        self._binder.bind(self.display_menu.setTitle, "Display")
        self._display_actions: dict[tuple[str, bool], QAction] = {}
        for field, title, choices in (
            ("id_hex", "ID", (("Hex", True), ("Dec", False))),
            ("data_hex", "Data", (("Hex", True), ("Dec", False))),
            ("symbolic", "Signal values", (("Symbolic", True), ("Numeric", False))),
        ):
            self._binder.bind(self.display_menu.addSection("").setText, title)
            group = QActionGroup(self)
            for key, value in choices:
                action = self._action(key, checkable=True)
                action.setChecked(getattr(self.model.display, field) == value)
                group.addAction(action)
                self.display_menu.addAction(action)
                self._display_actions[(field, value)] = action
                action.triggered.connect(partial(self._display_chosen, field, value))

    def _display_chosen(self, field: str, value: bool, _checked: bool = False) -> None:
        self._set_display(dataclasses.replace(self.model.display, **{field: value}))

    def _set_display(self, display: TraceDisplay) -> None:
        """Show IDs, data and values this way, and tick the menu to match."""
        self.model.set_display(display)
        for (field, value), action in self._display_actions.items():
            action.setChecked(getattr(display, field) == value)

    def _build_extra_menus(self) -> None:
        """Hook: menus the application shell appends after File and View."""

    def _update_extra_language(self) -> None:
        """Hook: retranslate what the application shell owns."""

    def _wire_events(self) -> None:
        self.open_action.triggered.connect(self._choose_log)
        self.reload_action.triggered.connect(self._reload_shown)
        self.dbc_action.triggered.connect(self._edit_dbcs)
        self.export_action.triggered.connect(self._export)
        self.export_selection_action.triggered.connect(self.export_selection)
        self.trace.copy_requested.connect(self.copy_trace_selection)
        self.new_workspace_action.triggered.connect(self.new_workspace)
        self.open_workspace_action.triggered.connect(self._choose_workspace)
        self.save_workspace_action.triggered.connect(self._save_workspace_as)
        self.quit_action.triggered.connect(self.close)
        self.channel_mapping_action.triggered.connect(self.edit_channel_mappings)
        self.cancel_button.clicked.connect(self._cancel_load)
        self.filters.filter_changed.connect(self._apply_filter)
        self.filters.mode_changed.connect(self._apply_filter)
        self.filters.time_mode_changed.connect(self._apply_time_mode)
        self.filters.find_requested.connect(self._find)
        self.filters.expand_requested.connect(self.expand_trace)
        self.logs.view_changed.connect(self._show_current_view)
        self.logs.view_changing.connect(self._remember_graph_state)
        self.add_logs_action.triggered.connect(self._choose_added_logs)
        self.add_folder_action.triggered.connect(self._choose_added_folder)
        self.merge_date_time_action.triggered.connect(lambda: self.set_merge_mode("date_time"))
        self.merge_timestamp_action.triggered.connect(lambda: self.set_merge_mode("timestamp_only"))
        self.logs_panel.activate_requested.connect(self.enable_only)
        self.logs_panel.enabled_requested.connect(self.set_source_enabled)
        self.logs_panel.enable_all_requested.connect(self.enable_all)
        self.logs_panel.disable_requested.connect(self.disable_sources)
        self.logs_panel.offset_requested.connect(self.set_source_offset_text)
        self.logs_panel.export_requested.connect(self.export_log)
        self.logs_panel.reload_requested.connect(self.reload_log)
        self.logs_panel.channels_requested.connect(self.choose_channels)
        self.logs_panel.mapping_requested.connect(self.set_source_mapping)
        self.logs_panel.close_requested.connect(self.close_logs)
        self.trace.customContextMenuRequested.connect(self._show_trace_menu)
        self.trace.selectionModel().currentRowChanged.connect(self._trace_moved)
        self.statistics_dock.visibilityChanged.connect(lambda _visible: self._refresh_statistics())
        self.signal_browser.plot_requested.connect(self.plot_signal)
        self.signal_browser.add_selected.connect(self._plot_selected)
        self.signal_browser_action.triggered.connect(self._open_signal_browser)
        self.signals.changed.connect(self._signals_changed)
        # A selection change redraws the graph but must never rebuild the panel.
        self.signals.selection_changed.connect(self._refresh_graph)
        self.signal_panel.add_requested.connect(self._open_signal_browser)
        self.signal_panel.focus_changed.connect(self.graph.set_focus_ref)
        self.graph.remove_requested.connect(self._remove_selected_signals)
        self.graph.clear_requested.connect(self.signals.clear)
        self.graph.range_changed.connect(self.signal_panel.set_range)
        self.graph.signal_dropped.connect(self._plot_refs)
        self.graph.cursor_moved.connect(self._cursor_moved)
        self.graph.cursors_changed.connect(self._update_signal_values)
        self.graph.measuring_changed.connect(self._measuring_changed)
        self.fit_action.triggered.connect(self.graph.fit)
        self.fit_x_action.triggered.connect(self.graph.fit_x)
        self.fit_y_action.triggered.connect(self.graph.fit_y)
        self.zoom_in_action.triggered.connect(lambda: self.graph.zoom(ZOOM_STEP))
        self.zoom_out_action.triggered.connect(lambda: self.graph.zoom(1 / ZOOM_STEP))
        self.cursor1_action.toggled.connect(lambda shown: self.graph.set_cursor_visible(0, shown))
        self.cursor2_action.toggled.connect(self.graph.set_measuring)
        self.cursor_mode_one_action.triggered.connect(lambda: self.set_cursor_mode("one"))
        self.cursor_mode_two_action.triggered.connect(lambda: self.set_cursor_mode("two"))
        self.go_to_time_action.triggered.connect(self._choose_go_to_time)
        self.statistics_action.triggered.connect(lambda: self.open_panel(self.statistics_dock))
        self.info_action.triggered.connect(lambda: self.open_panel(self.info_dock))
        self.signal_search_action.triggered.connect(self._open_signal_search)
        theme_manager.changed.connect(self._theme_changed)  # a bound method: dropped with the window

    # -- the open logs -------------------------------------------------------------

    @property
    def view(self):
        """Frames on screen (one log, or the enabled logs merged), or ``None`` when there are none."""
        state = self.logs.current
        return state.view if state is not None else None

    @property
    def source(self):
        """Signal decoder of what is on screen."""
        state = self.logs.current
        return state.signal_source() if state is not None else None

    # -- language ------------------------------------------------------------------

    def _tr(self, key: str, **parameters: object) -> str:
        return self._binder.tr(key, **parameters)

    @property
    def gui_language(self) -> str:
        return self._binder.language

    def set_gui_language(self, gui_language: str) -> None:
        self._binder.language = gui_language
        self._update_language()

    def _update_language(self) -> None:
        self._binder.set_language(self._binder.language)
        tr = self._tr
        self.filters.update_language()
        self.model.headers = [tr(column) for column in COLUMNS]
        self.model.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, len(COLUMNS) - 1)
        self.statistics.setHorizontalHeaderLabels([tr(column) for column in STATISTICS_COLUMNS])
        self._update_file_label()
        self.graph.set_languages()
        self.signal_panel.update_language()
        self.signal_browser.update_language()
        key, parameters = self._status
        self._set_status(key, **parameters)
        self._update_extra_language()

    # -- state ---------------------------------------------------------------------

    def is_busy(self) -> bool:
        return bool(self.worker and self.worker.isRunning())

    def stop_workers(self) -> None:
        for worker in (self.worker, self.stats_worker, self.warm_worker, self.cleanup_worker,
                       self.decode_worker, *self._retired):
            if worker and worker.isRunning():
                worker.cancelled.set()
                worker.wait(5000)

    def wait_for_workers(self, timeout_ms: int = 5000) -> None:
        for worker in (self.worker, self.stats_worker, self.warm_worker, self.cleanup_worker,
                       self.decode_worker, *self._retired):
            if worker:
                worker.wait(timeout_ms)

    def _set_status(self, key: str, **parameters: object) -> None:
        self._status = (key, parameters)
        self.status_label.setText(self._tr(key, **parameters))

    def _update_file_label(self) -> None:
        dbcs = len(self.dbc_assignments)
        enabled = len(self.logs.enabled_entries())
        if enabled >= 2:
            name = self._tr("{count} logs merged", count=enabled)
        else:
            name = Path(self.log_path).name if self.log_path else self._tr("No log loaded")
        self.file_label.setText(self._tr("{log}  ·  {count} DBC file(s)", log=name, count=dbcs))
        self.file_label.setToolTip(self.log_path)
        mapped = [entry for entry in self.logs
                  if entry.enabled and (mapping := self.logs.mapping_named(entry.mapping)) is not None
                  and not mapping.is_identity()]
        self.mapping_label.setVisible(bool(mapped))
        self.mapping_label.setText(self._tr("Channel mappings active"))
        self.mapping_label.setToolTip(", ".join(f"{entry.name}: {entry.mapping}" for entry in mapped))

    def _set_controls_enabled(self) -> None:
        loaded = self.view is not None
        busy = self.is_busy()
        self.open_action.setEnabled(not busy)
        self.reload_action.setEnabled(not busy and bool(self.log_path) and Path(self.log_path).is_file())
        self.dbc_action.setEnabled(not busy)
        self.channel_mapping_action.setEnabled(not busy)
        self.export_action.setEnabled(loaded and not busy)
        self.export_selection_action.setEnabled(loaded and not busy)
        self.new_workspace_action.setEnabled(not busy)
        self.open_workspace_action.setEnabled(not busy)
        self.save_workspace_action.setEnabled(loaded and not busy)
        self.filters.set_controls_enabled(loaded and not busy)
        self.signal_browser.set_controls_enabled(loaded and not busy)
        for action in self.graph_actions:
            action.setEnabled(loaded and not busy)
        self.signal_panel.setEnabled(loaded and not busy)
        for action in (self.statistics_action, self.info_action, self.signal_search_action,
                       self.go_to_time_action):
            action.setEnabled(loaded and not busy)

    # -- recent logs ---------------------------------------------------------------

    def recent_logs(self) -> list[str]:
        """The last logs that were opened, newest first; missing files are dropped."""
        raw = self._settings.value(SETTINGS_PREFIX + "recent", "[]", type=str)
        try:
            paths = [str(path) for path in json.loads(raw)]
        except (ValueError, TypeError):
            return []
        return [path for path in paths if Path(path).is_file()][:RECENT_LOGS]

    def _remember_log(self, path: str) -> None:
        recent = [path] + [other for other in self.recent_logs() if other != path]
        self._settings.setValue(SETTINGS_PREFIX + "recent", json.dumps(recent[:RECENT_LOGS]))
        self._fill_recent_menu()

    def _fill_recent_menu(self) -> None:
        self.recent_menu.clear()
        recent = self.recent_logs()
        self.recent_menu.setEnabled(bool(recent))
        for path in recent:
            action = self.recent_menu.addAction(Path(path).name)
            action.setToolTip(path)
            action.triggered.connect(partial(self.open_log, path))

    def _load_assignments(self) -> list[tuple[str, int]]:
        raw = self._settings.value(SETTINGS_PREFIX + "dbc_assignments", "[]", type=str)
        try:
            items = json.loads(raw)
            return [(str(path), int(channel)) for path, channel in items]
        except (ValueError, TypeError):
            return []

    def _save_assignments(self) -> None:
        self._settings.setValue(SETTINGS_PREFIX + "dbc_assignments", json.dumps(self.dbc_assignments))

    def _restore_window_state(self) -> None:
        geometry = self._settings.value("window/geometry")
        if geometry:
            self.restoreGeometry(geometry)
        state = self._settings.value("window/state")
        self._restored_layout = bool(state) and self.restoreState(state, STATE_VERSION)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._laid_out:
            self._laid_out = True
            if not self._restored_layout:
                self._apply_default_dock_sizes()
            if os.environ.get(WARM_UP_ENV, "1") != "0":
                QTimer.singleShot(0, self._warm_up)
                QTimer.singleShot(0, self._remove_legacy_cache)

    def _warm_up(self) -> None:
        """Compile the log kernels in the background so the first log opens without that wait."""
        if self.warm_worker is not None:
            return
        from can_toolbox.canlog import warm_up

        self.warm_worker = Task(lambda _task: warm_up())
        self.warm_worker.failed.connect(
            lambda message: self._add_session_note(f"[!] Kernel warm-up failed: {message}"))
        self.warm_worker.start()

    def _remove_legacy_cache(self) -> None:
        """Delete the log cache an earlier version wrote, once per session, off the GUI thread."""
        if self.cleanup_worker is not None:
            return
        from can_toolbox.app_paths import legacy_cache_directory, remove_legacy_cache

        folder = legacy_cache_directory()
        self.cleanup_worker = Task(lambda _task: str(folder) if remove_legacy_cache(folder) else "")
        self.cleanup_worker.succeeded.connect(self._legacy_cache_removed)
        self.cleanup_worker.failed.connect(
            lambda message: self._add_session_note(
                f"[!] {self._tr('Could not remove the old log cache: {message}', message=message)}"))
        self.cleanup_worker.start()

    def _legacy_cache_removed(self, folder: str) -> None:
        if folder:
            self._add_session_note(self._tr("Removed the log cache of an earlier version ({path})", path=folder))

    def _add_session_note(self, note: str) -> None:
        """Show a start-up note now and keep it for every later refresh of the info view."""
        self._session_notes.append(note)
        self.info.appendPlainText(note)

    def _save_window_state(self) -> None:
        self._settings.setValue("window/geometry", self.saveGeometry())
        self._settings.setValue("window/state", self.saveState(STATE_VERSION))

    def open_panel(self, dock: QDockWidget) -> QDockWidget:
        """Statistics, Log Info and Signal Values open as their own window.

        A panel the user has docked stays docked; only a hidden one floats.
        """
        if dock.isHidden():
            if not dock.property("openedBefore"):
                # First time: a panel the user has never placed opens as a window.
                dock.setFloating(True)
                dock.resize(640, 360)
                dock.move(self.geometry().center() - dock.rect().center())
            dock.setProperty("openedBefore", True)
            dock.show()
        dock.raise_()
        dock.activateWindow()
        return dock

    def _open_signal_search(self) -> None:
        self._open_signal_browser()
        self.signal_browser.search_input.setFocus()

    def _show_trace_menu(self, point) -> None:
        index = self.trace.indexAt(point)
        menu = QMenu(self)
        tr = self._tr
        plot_action = menu.addAction(tr("Plot signals of this message"))
        cursor_action = menu.addAction(tr("Set cursor here"))
        plot_action.setEnabled(index.isValid() and self.source is not None)
        cursor_action.setEnabled(index.isValid())
        menu.addSeparator()
        # Ctrl+C is the trace's own key: a window-wide shortcut would also take it from the text fields.
        copy_action = menu.addAction(tr("Copy") + "\tCtrl+C")
        export_rows_action = menu.addAction(tr("Export Selection…"))
        selected = bool(self.trace.selectionModel().hasSelection())
        copy_action.setEnabled(selected)
        export_rows_action.setEnabled(selected and not self.is_busy())
        menu.addSeparator()
        expand_action = menu.addAction(tr("Expand All"))
        collapse_action = menu.addAction(tr("Collapse All"))
        menu.addSeparator()
        menu.addMenu(self.display_menu)
        menu.addSeparator()
        for action in (self.statistics_action, self.info_action, self.signal_search_action):
            menu.addAction(action)
        chosen = menu.exec(self.trace.viewport().mapToGlobal(point))
        if chosen is plot_action:
            self._plot_message(index)
        elif chosen is cursor_action:
            self.cursor_to_frame(index)
        elif chosen is copy_action:
            self.copy_trace_selection()
        elif chosen is export_rows_action:
            self.export_selection()
        elif chosen is expand_action:
            self.expand_trace(True)
        elif chosen is collapse_action:
            self.expand_trace(False)

    def copy_trace_selection(self) -> None:
        """Ctrl+C in the trace: the selected rows as tab-separated text, with a header line."""
        from PySide6.QtWidgets import QApplication

        from can_toolbox.ui.logview.trace import COPY_LIMIT, CopyTooLarge

        rows = self.trace.selected_rows()
        if not len(rows):
            self._set_status("Select rows in the trace first.")
            return
        try:
            text = self.model.copy_text(rows, self.trace.visible_columns())
        except CopyTooLarge as exc:
            self._set_status("Too many rows to copy: {count} (the limit is {limit}).",
                             count=f"{exc.count:,}", limit=f"{COPY_LIMIT:,}")
            return
        QApplication.clipboard().setText(text)
        self._set_status("Copied {count} rows.", count=f"{len(rows):,}")

    def export_selection(self) -> None:
        """Export only the frames selected in the trace; a signal row stands for its frame."""
        if self.view is None or self.is_busy():
            return
        frames = self.model.frame_rows_at(self.trace.selected_rows())
        if not len(frames):
            self._set_status("Select frames in the trace first.")
            return
        self.export_log(self.logs.current, selection=frames)

    def expand_trace(self, expanded: bool) -> None:
        """Expand or collapse every filtered frame; a huge trace asks first."""
        if self.view is None:
            return
        rows = self.model.top_count()
        if expanded and rows > EXPAND_CONFIRM_ROWS:
            reply = QMessageBox.question(
                self,
                self._tr("Expand All"),
                self._tr("Expanding {count} rows can take a while. Continue?", count=f"{rows:,}"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return
        if expanded:
            self.model.expand_all()
        else:
            self.model.collapse_all()
        # The selection stays on its row; the rows around it moved, so bring it back into view.
        current = self.trace.currentIndex()
        if current.isValid():
            self.trace.scrollTo(current, QAbstractItemView.ScrollHint.PositionAtCenter)

    def _plot_message(self, index) -> None:
        """Plot every signal of the message under the cursor, as CANoe's trace does."""
        from can_toolbox.canlog.decode import frame_keys
        from can_toolbox.canlog.refs import SignalRef

        if self.source is None or not index.isValid():
            return
        row = self.model.frame_row(self.model.locate(index)[0])
        frames = self.view.frames
        key = int(frame_keys(frames.take([row]))[0])
        channel = int(frames.channel[row])
        for entry in self.source.catalog():
            if entry.key == key and entry.channel == channel:
                for name in entry.signals:
                    self.plot_signal(SignalRef(channel, key, entry.message, name), quiet=True)
                return
        self._set_status("No DBC message for this frame.")

    def duration(self) -> float:
        """Seconds from the first frame to the last, 0 without a log."""
        view = self.view
        if view is None or not len(view.order):
            return 0.0
        return (int(view.frames.time_ns[view.order[-1]]) - view.origin_ns) / 1e9

    def _measuring_changed(self, enabled: bool) -> None:
        self.cursor2_action.blockSignals(True)
        self.cursor2_action.setChecked(enabled)
        self.cursor2_action.blockSignals(False)

    # -- loading -------------------------------------------------------------------

    def _choose_log(self) -> None:
        from PySide6.QtWidgets import QFileDialog

        start = str(Path(self.log_path).parent) if self.log_path else ""
        paths, _ = QFileDialog.getOpenFileNames(self, self._tr("Open CAN log"), start, LOG_FILTER)
        if paths:
            self.open_logs(paths)

    def _assignments(self):
        from can_toolbox.canlog.database import DbcAssignment

        return [DbcAssignment(Path(path), channel) for path, channel in self.dbc_assignments]

    def open_logs(self, paths) -> None:
        """Open several logs: one worker at a time, in the order they were given."""
        queued = []
        for path in paths:
            # A log already waiting is read once, at its first place in the queue.
            if path and str(Path(path)) not in queued and str(Path(path)) not in self._queue:
                queued.append(str(Path(path)))
        if not queued:
            return
        if self.is_busy():
            # A load is running: the whole batch keeps its order behind it.
            self._queue.extend(queued)
            return
        self._queue.extend(queued[1:])
        self.open_log(queued[0])

    def open_log(self, path: str) -> None:
        """Read a log, or rebuild its view from what is in memory when only its mapping changed."""
        if not path:
            return
        if self.is_busy():
            self._queue.append(str(Path(path)))
            return
        self.log_path = str(Path(path))
        self._settings.setValue(SETTINGS_PREFIX + "last_log", self.log_path)
        self._remember_log(self.log_path)
        self._update_file_label()
        assignments = self._assignments()
        self._loading_dbcs = list(self.dbc_assignments)
        log_path = Path(self.log_path)
        channels = self.read_channels(self.log_path)
        offset_ns, mapping_name = self._source_setup(self.log_path)
        mapping = self.logs.mapping_named(mapping_name)
        self._loading_setup = (offset_ns, mapping.name if mapping else None)
        known = self.logs.find(self.log_path)
        if self.log_path in self._rebuild_paths and known is not None and known.log.channels == channels:
            # Same channels read from the file: map the frames in memory again, do not read the file.
            log = known.log
            work = lambda task: rebuild_view(log, assignments, task, channel_map=mapping, offset_ns=offset_ns)  # noqa: E731
            status = "Applying the channel mapping to {name}…"
        else:
            work = lambda task: load_view(log_path, assignments, task, channels=channels, channel_map=mapping,  # noqa: E731
                                          offset_ns=offset_ns)
            status = "Reading {name}…"
        self._rebuild_paths.discard(self.log_path)
        self._retire_worker()
        self.worker = Task(work)
        self.worker.progress.connect(self.progress.setValue)
        self.worker.succeeded.connect(self._on_loaded)
        self.worker.failed.connect(self._on_failed)
        self.worker.finished.connect(partial(self._on_worker_finished, self.worker))
        self.progress.setValue(0)
        self.progress.show()
        self.cancel_button.show()
        self._set_status(status, name=log_path.name)
        self.worker.start()
        self.busy_changed.emit(True)
        self._set_controls_enabled()

    def _source_setup(self, path: str) -> tuple[int, str | None]:
        """Offset and channel mapping name of a log: a change just asked for, the open source's, or the one
        a workspace being opened gives it."""
        key = str(Path(path))
        known = self.logs.find(path)
        if known is not None:
            return (self._requested_offset.get(key, known.offset_ns),
                    self._requested_mapping.get(key, known.mapping))
        pending = self._pending_workspace
        for source in pending.sources if pending is not None else ():
            if str(Path(source.path)) == key:
                return source.offset_ns, source.mapping
        return 0, None

    def channels_for(self, path: str) -> frozenset[int] | None:
        """Channels to load for ``path``: the user's choice, else those with a DBC (``None`` = all)."""
        chosen = self.channel_choices.get(str(Path(path)))
        return chosen if chosen is not None else default_channels(self.dbc_assignments)

    def read_channels(self, path: str) -> frozenset[int] | None:
        """Channels to read from the file (as logged) so that ``channels_for`` (as shown) is loaded."""
        chosen = self.channels_for(path)
        mapping = self.logs.mapping_named(self._source_setup(path)[1])
        return chosen if chosen is None or mapping is None else mapping.sources_for(chosen)

    def choose_channels(self, entry) -> None:
        """Ask which channels of one log to load, then load them."""
        if entry is None or self.is_busy():
            return
        log = entry.log
        counts = dict(log.channel_counts) or {channel: len(entry.view.frames) for channel in entry.channels()}
        loaded = log.channels
        logged_as: dict[int, tuple[int, ...]] = {}
        mapping = self.logs.mapping_named(entry.mapping)
        if mapping is not None:
            # The dialog speaks of the channels as shown: the destinations of the logged ones.
            landed: dict[int, list[int]] = {}
            shown: dict[int, int] = {}
            for channel, count in counts.items():
                destination = mapping.destination(channel) if channel else 0
                shown[destination] = shown.get(destination, 0) + count
                landed.setdefault(destination, []).append(channel)
            logged_as = {destination: tuple(sorted(sources)) for destination, sources in landed.items()
                         if sources != [destination]}
            counts = shown
            loaded = None if loaded is None else frozenset(mapping.destination(c) if c else 0 for c in loaded)
        dialog = ChannelDialog(self, self._binder, entry.name, counts, loaded,
                               default_channels(self.dbc_assignments), logged_as)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            choice = dialog.choice()
        finally:
            dialog.deleteLater()
        self.set_channel_choice(entry, choice)

    def set_channel_choice(self, entry, choice: frozenset[int] | None) -> None:
        """Remember the channels of one log (``None``: the default) and reload it if that changes them."""
        key = str(Path(entry.path))
        if choice is None:
            self.channel_choices.pop(key, None)
        else:
            self.channel_choices[key] = frozenset(choice)
        if self.read_channels(entry.path) != entry.log.channels:
            self.open_log(entry.path)

    def set_source_mapping(self, entry, name: str | None) -> None:
        """Apply the channel mapping set ``name`` (``None``: channels as logged) to one log.

        The file is read again only when the channels to read change; otherwise the frames in
        memory are mapped again in the background and the graph keeps its zoom and cursors.
        """
        name = name or None
        if entry is None or self.is_busy() or name == entry.mapping:
            self.logs_panel.refresh()
            return
        key = str(Path(entry.path))
        self._requested_mapping[key] = name
        self._rebuild_paths.add(key)
        self.open_logs([entry.path])

    def edit_channel_mappings(self) -> None:
        """Open the Channel Mapping dialog and apply what it returns to the open logs."""
        if self.is_busy():
            return
        from collections import Counter

        from can_toolbox.ui.logview.channel_map_dialog import ChannelMappingDialog

        used = Counter(entry.mapping for entry in self.logs if entry.mapping)
        dialog = ChannelMappingDialog(self, self._binder, self.logs.mapping_sets, used)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            sets, renames, removed = dialog.sets(), dialog.renames(), dialog.removed()
        finally:
            dialog.deleteLater()
        self.apply_mapping_sets(sets, renames, removed)

    def apply_mapping_sets(self, sets, renames=None, removed=()) -> None:
        """Replace the channel mapping sets; logs that used a renamed set follow it, those that used a
        deleted one go back to their logged channels, and every log whose pairs changed is mapped again."""
        renames, removed = dict(renames or {}), set(removed)
        old = {mapping.name: mapping for mapping in self.logs.mapping_sets}
        new = {mapping.name: mapping for mapping in sets}
        self.logs.mapping_sets = list(sets)
        redo: list[str] = []
        for entry in self.logs:
            if entry.mapping is None:
                continue
            name = None if entry.mapping in removed else renames.get(entry.mapping, entry.mapping)
            before = old.get(entry.mapping)
            after = new.get(name) if name is not None else None
            if name is not None and after is None:
                name = None
            same = (before.pairs if before else ()) == (after.pairs if after else ())
            if same:
                entry.mapping = name
            else:
                self._requested_mapping[str(Path(entry.path))] = name
                self._rebuild_paths.add(str(Path(entry.path)))
                redo.append(entry.path)
        self.logs.changed.emit()
        self._update_file_label()
        self.open_logs(redo)

    # -- the measurement -----------------------------------------------------------

    def enable_only(self, entry) -> None:
        """Show one log on its own, with the zoom and cursors it had (the old *Set Active*)."""
        if entry is None or self.is_busy():
            self.logs_panel.refresh()
            return
        self._inherited = None
        self.logs.set_active(entry)
        self._update_file_label()

    def enable_all(self) -> None:
        if self.is_busy() or not len(self.logs):
            return
        self._snapshot_graph_state()
        self.logs.enable_all()
        self._enabled_changed()

    def disable_sources(self, entries) -> None:
        if self.is_busy():
            self.logs_panel.refresh()
            return
        self._snapshot_graph_state()
        self.logs.set_enabled_only([entry for entry in self.logs.enabled_entries() if entry not in set(entries)])
        self._enabled_changed()

    def set_source_enabled(self, entry, enabled: bool) -> None:
        """Tick or untick a log: the enabled logs are merged, and the zoom and cursors stay."""
        if entry is None or self.is_busy() or entry.enabled == enabled:
            self.logs_panel.refresh()
            return
        self._snapshot_graph_state()
        self.logs.set_enabled(entry, enabled)
        self._enabled_changed()

    def _enabled_changed(self) -> None:
        self._update_file_label()
        if self.logs.merging:
            self._request_build()
        elif self.logs.current is not None:
            self._show_current_view()  # a single log shows at once, with the zoom it inherits

    def set_merge_mode(self, mode: str) -> None:
        """Merge by date/time or by time stamp only; with several enabled logs the view is built again."""
        if mode == self.logs.merge_mode:
            return
        if self.is_busy():
            self.merge_date_time_action.setChecked(self.logs.merge_mode == "date_time")
            self.merge_timestamp_action.setChecked(self.logs.merge_mode != "date_time")
            return
        self.logs.merge_mode = mode
        self.merge_date_time_action.setChecked(mode == "date_time")
        self.merge_timestamp_action.setChecked(mode != "date_time")
        if self.logs.merging:
            self._snapshot_graph_state()
            self._request_build()

    def set_source_offset_text(self, entry, text: str) -> None:
        """Offset in seconds as typed in the Logs panel (a decimal comma is fine, negative too)."""
        try:
            seconds = float(text.strip().replace(",", "."))
            if not math.isfinite(seconds) or abs(seconds) > OFFSET_LIMIT_S:
                raise ValueError(text)
        except ValueError:
            self._set_status("The offset is a number of seconds, for example 1.5 or -0.25: {text}", text=text.strip())
            self.logs_panel.refresh()
            return
        self.set_source_offset(entry, round(seconds * 1e9))

    def set_source_offset(self, entry, offset_ns: int) -> None:
        """Shift one log in time; its own view and, when enabled with others, the merged view follow."""
        if entry is None or self.is_busy() or offset_ns == entry.offset_ns:
            self.logs_panel.refresh()
            return
        key = str(Path(entry.path))
        self._requested_offset[key] = offset_ns
        self._rebuild_paths.add(key)
        if entry.enabled:
            self._snapshot_graph_state()
        self.open_logs([entry.path])

    def _request_build(self) -> None:
        """Ask for the merged view of the enabled logs; it is built once the worker is free."""
        self._queue_build()
        if self._build_pending and not self.is_busy():
            self._start_build()

    def _queue_build(self) -> None:
        """Note that the merged view is out of date; the worker builds it when it is free (never between
        the files of a batch)."""
        if not self.logs.merging:
            self._build_pending = False
            return
        self._build_generation += 1
        self._build_pending = True

    def _abandon_merge(self) -> None:
        """A merged build was cancelled or failed: show one log again instead of a merge that is not there.

        The enabled logs would otherwise stay ticked and labelled merged while the trace, statistics and
        Export still covered only the log that was on screen.
        """
        self._build_pending = False
        self._deferred_workspace = None
        self._inherited = None
        self._batch_status = None
        enabled = self.logs.enabled_entries()
        if len(enabled) < 2:
            return
        shown = self.logs.current if isinstance(self.logs.current, LogEntry) else None
        self.logs.set_enabled_only([shown if shown in enabled else enabled[0]])
        self._update_file_label()
        self.logs_panel.refresh()

    def _start_build(self) -> None:
        if not self.logs.merging or self._pending_workspace is not None:
            if not self.logs.merging:
                self._build_pending = False
            return
        self._build_pending = False
        generation = self._build_generation
        measurement = self.logs.measurement()
        assignments = self._assignments()
        self._build_dbcs = list(self.dbc_assignments)
        self._retire_worker()
        self.worker = Task(lambda task: build_merged_view(measurement, assignments, task))
        self.worker.progress.connect(self.progress.setValue)
        self.worker.succeeded.connect(lambda view: self._on_built(generation, view))
        self.worker.failed.connect(self._on_build_failed)
        self.worker.finished.connect(partial(self._on_worker_finished, self.worker))
        self.progress.setValue(0)
        self.progress.show()
        self.cancel_button.show()
        self._set_status("Merging {count} logs…", count=len(self.logs.enabled_entries()))
        self._building = True
        self.worker.start()
        self.busy_changed.emit(True)
        self._set_controls_enabled()

    def _on_built(self, generation: int, view) -> None:
        if generation != self._build_generation or not self.logs.merging:
            return  # the enabled logs changed while this was built; the newer build follows
        if self._build_dbcs != self.dbc_assignments:
            from can_toolbox.canlog.database import LogDatabase

            view.set_database(LogDatabase.load(self._assignments()))
        if self.logs.current is not None and self._inherited is None:
            self._snapshot_graph_state()
        self.logs.set_merged_view(view)
        if self._deferred_workspace is not None:
            workspace, self._deferred_workspace = self._deferred_workspace, None
            self._restore_view_settings(workspace)
            self._mark_clean()
        if self._batch_status is not None:
            status, self._batch_status = self._batch_status, None
            self._set_status(status[0], **status[1])
        if view.log.warnings or view.log.issues:
            self.open_panel(self.info_dock)

    def _on_build_failed(self, message: str) -> None:
        self._abandon_merge()
        self._set_status("Could not merge the logs: {error}", error=message)

    def merge_notes(self) -> list[tuple[str, str]]:
        """Time overlaps and logs without a start time in the merged view on screen, as ``(kind, text)``.

        Empty unless the merged view is shown and still matches the open logs.
        """
        state = self.logs.merged
        if state is None or self.logs.current is not state or not self.logs.merging:
            return []
        measured = state.view.log
        sources = measured.measurement.sources
        if len(sources) != len(self.logs.entries) or any(
                source.log is not entry.log for source, entry in zip(sources, self.logs.entries)):
            return []
        names = [entry.name for entry in self.logs.entries]
        origin = state.view.origin_ns
        notes = []
        for item in measured.overlaps:
            notes.append(("overlap", self._tr(
                "Time overlap on CAN {channel}: {first} and {second} ({start}–{end} s)",
                channel=item.channel, first=names[item.first], second=names[item.second],
                start=f"{(item.start_ns - origin) / 1e9:.3f}", end=f"{(item.end_ns - origin) / 1e9:.3f}")))
        for issue in measured.issues:
            notes.append(("no_start_time", self._tr(
                "{name} has no absolute start time and is not merged by date/time", name=names[issue.source])))
        return notes

    def merge_entry_notes(self) -> dict:
        """The same findings per log, worded for the Logs panel: ``{entry: [(kind, text)]}``."""
        state = self.logs.merged
        if not self.merge_notes():
            return {}
        measured = state.view.log
        entries = self.logs.entries
        origin = state.view.origin_ns
        found: dict = {}
        for item in measured.overlaps:
            span = (f"{(item.start_ns - origin) / 1e9:.3f}", f"{(item.end_ns - origin) / 1e9:.3f}")
            for mine, other in ((item.first, item.second), (item.second, item.first)):
                found.setdefault(entries[mine], []).append(("overlap", self._tr(
                    "Overlaps {other} on CAN {channel} from {start} s to {end} s",
                    other=entries[other].name, channel=item.channel, start=span[0], end=span[1])))
        for issue in measured.issues:
            found.setdefault(entries[issue.source], []).append(("no_start_time", self._tr(
                "No absolute start time: not merged by date/time. Choose Measurement → Merge by Time Stamp Only.")))
        return found

    def _update_merge_notice(self) -> None:
        """The first overlap or missing start time in the status bar, ``(+N more)`` for the rest."""
        notes = self.merge_notes()
        if not notes:
            self.merge_label.hide()
            return
        text = notes[0][1] + (self._tr(" (+{count} more)", count=len(notes) - 1) if len(notes) > 1 else "")
        self.merge_label.setText(text)
        self.merge_label.setToolTip("\n".join(note for _kind, note in notes))
        self.merge_label.show()

    # -- adding logs ---------------------------------------------------------------

    def _choose_added_logs(self) -> None:
        from PySide6.QtWidgets import QFileDialog

        start = str(Path(self.log_path).parent) if self.log_path else ""
        paths, _ = QFileDialog.getOpenFileNames(self, self._tr("Add Logs…"), start, LOG_FILTER)
        if paths:
            self.add_logs(paths)

    def _choose_added_folder(self, folder: str = "") -> None:
        """Ask for a folder of logs (pre-filled when one was dropped) and add what it holds."""
        from can_toolbox.ui.logview.dialogs import AddFolderDialog

        start = str(Path(self.log_path).parent) if self.log_path else ""
        dialog = AddFolderDialog(self, self._binder, start, folder if isinstance(folder, str) else "")
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            files = [str(path) for path in dialog.files()]
        finally:
            dialog.deleteLater()
        self.add_logs(files, batch=True)

    def add_logs(self, paths, batch: bool = False) -> None:
        """Add logs to the measurement and enable them beside the ones already enabled.

        A ``batch`` (a folder) is reported as a whole when it is done: logs that could not be read are
        listed in Log Info, and the new logs are ordered by when they start.
        """
        fresh = []
        for path in paths:
            known = self.logs.find(path)
            if known is not None:
                if not known.enabled and not self.is_busy():
                    self.logs.set_enabled(known, True)
                continue
            fresh.append(str(Path(path)))
        if fresh:
            self._add_also.update(fresh)
            if batch:
                if not self._batch_paths:
                    self._batch_failed = []  # a folder added while another still loads adds to its report
                self._batch_paths.update(fresh)
            self.open_logs(fresh)
        if self.logs.merging:
            self._snapshot_graph_state()
            self._request_build()

    def _on_loaded(self, loaded) -> None:
        view = loaded.view
        if self.logs.current is not None:
            # The window binds what is on screen again below; it keeps its zoom and
            # cursors whether it or another log was (re)loaded.
            self._remember_graph_state()
        if self._loading_dbcs != self.dbc_assignments:
            # The DBCs changed while this log was read: give it the current set,
            # and read it again if that changes which channels it should hold.
            from can_toolbox.canlog.database import LogDatabase

            view.set_database(LogDatabase.load(self._assignments()))
            if self.read_channels(self.log_path) != loaded.log.channels and self.log_path not in self._queue:
                self._queue.insert(0, self.log_path)
        offset_ns, mapping_name = self._loading_setup
        self._requested_mapping.pop(self.log_path, None)
        self._requested_offset.pop(self.log_path, None)
        also = self.log_path in self._add_also
        self._add_also.discard(self.log_path)
        entry = self.logs.add(self.log_path, loaded, offset_ns=offset_ns, mapping=mapping_name, exclusive=not also)
        self._settings.setValue(SETTINGS_PREFIX + "last_logs", json.dumps(self.logs.paths()))
        # A reload of the log already shown changes no current state, so bind again here.
        self._show_current_view()
        if entry.enabled and self.logs.merging:
            self._queue_build()
        if self._pending_workspace is not None and not self._queue:
            workspace, self._pending_workspace = self._pending_workspace, None
            path, self._pending_workspace_path = self._pending_workspace_path, None
            self._apply_workspace(workspace)
            self._workspace_path = path
            self._mark_clean()
        if view.log.warnings or view.database.errors:
            self.open_panel(self.info_dock)

    def _show_current_view(self) -> None:
        """Bind the trace, the graph and the panels to what is on screen: one log, or the merged logs."""
        view = self.view
        if view is None:
            self._loaded_summary = {}
            self.model.set_rows(None, None)
            self.signal_browser.populate([])
            self._refresh_graph()
            self._update_file_label()
            self._update_merge_notice()
            self._set_controls_enabled()
            return
        state = self.logs.current
        active = self.logs.active
        shown = active or next(iter(self.logs.enabled_entries()), None)
        if shown is not None:
            self.log_path = shown.path
        if self._inherited is not None:
            # A change of settings: the new view opens where the old one was looking.
            state.graph_state, self._inherited = self._inherited, None
        self._show_graph_state(state)
        self._loaded_summary = {"count": f"{len(view.frames):,}", "duration": f"{self.duration():.3f}"}
        if active is not None and active.is_channel_subset():
            self._loaded_summary["channels"] = active.channel_summary()
        self._populate_channels()
        self._stats_dirty = True
        self._apply_filter()
        self._show_info()
        self._reset_signals()
        self._update_file_label()
        self._update_merge_notice()

    def _show_graph_state(self, entry) -> None:
        """Bounds of the log on the time axis, then what the graph showed for it last, or its end.

        A log opens like CANoe: the last seconds on screen and cursor 1 on the
        last frame, so the fixed trace starts with the final state.
        """
        from can_toolbox.ui.settings_dialog import fit_limit_s, initial_window_s

        duration = entry.duration
        self.graph.set_time_bounds(duration, fit_limit_s(self._settings))
        if entry.graph_state is not None:
            x_range, first, second, measure = entry.graph_state
            self.graph.set_x_range(*x_range)
            self.graph.restore_cursors(first, second, measure)
            return
        self.graph.show_initial(initial_window_s(self._settings))
        self.graph.set_cursor(duration)

    def _remember_graph_state(self) -> None:
        state = self.logs.current
        if state is not None:
            state.graph_state = (self.graph.x_range(), *self.graph.cursor_time, self.graph.measuring)

    def _snapshot_graph_state(self) -> None:
        """Hand the zoom and cursors on to whichever view is shown next (a settings change, not a switch)."""
        self._remember_graph_state()
        state = self.logs.current
        self._inherited = state.graph_state if state is not None else None

    def apply_graph_settings(self) -> None:
        """The fit limit changed in Settings: bound the time axis again."""
        from can_toolbox.ui.settings_dialog import fit_limit_s, time_digits

        self.graph.set_time_bounds(self.duration(), fit_limit_s(self._settings))
        self.model.set_time_digits(time_digits(self._settings))

    def set_cursor_mode(self, mode: str) -> None:
        """Ctrl+. shows cursor 1 alone, Ctrl+, both; asking for the mode already on hides both."""
        if self.graph.cursor_mode() == mode:
            mode = "none"
        first, second = {"one": (True, False), "two": (True, True), "none": (False, False)}[mode]
        # Cursor 2 first: hiding it before cursor 1 moves keeps the trace on cursor 1.
        self.cursor2_action.setChecked(second)
        self.cursor1_action.setChecked(first)

    def _choose_go_to_time(self) -> None:
        """Ctrl+G: ask for a time and put cursor 1 there, with the view centred on it."""
        view = self.view
        if view is None:
            return
        dialog = GoToTimeDialog(self, self._binder, self.duration(), view.frames.start_time,
                                view.origin_ns, self._go_to_text)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            self._go_to_text = dialog.text()
            seconds = dialog.seconds()
        finally:
            dialog.deleteLater()
        if not self.cursor1_action.isChecked():
            self.cursor1_action.setChecked(True)  # shows cursor 1 through the graph
        self.graph.go_to(seconds)
        self._update_signal_values()

    def _on_failed(self, message: str) -> None:
        self._pending_workspace = None
        self._pending_workspace_path = None
        # A mapping that was asked for but not applied: the Logs panel shows what the log really has.
        self._requested_mapping.pop(self.log_path, None)
        self._requested_offset.pop(self.log_path, None)
        self._add_also.discard(self.log_path)
        self._rebuild_paths.discard(self.log_path)
        if self.log_path in self._batch_paths:
            self._batch_failed.append((self.log_path, message))
        self.logs_panel.refresh()
        self._set_status("Could not open the log: {error}", error=message)

    def _retire_worker(self) -> None:
        """Keep a worker that is still running alive until it ends: it must never be dropped mid-run."""
        old = self.worker
        if old is not None and old.isRunning():
            old.cancelled.set()
            self._retired.append(old)
            old.finished.connect(lambda: self._retired.remove(old) if old in self._retired else None)

    def _on_worker_finished(self, worker=None) -> None:
        if worker is not None and worker is not self.worker:
            return  # a worker that another one has already replaced; the newer one carries on
        self._building = False
        self.progress.hide()
        self.cancel_button.hide()
        self.busy_changed.emit(False)
        self._set_controls_enabled()
        if self._queue:
            self.open_log(self._queue.pop(0))
        else:
            self._finish_batch()
            if self._build_pending:
                self._start_build()

    def _finish_batch(self) -> None:
        """A folder was added: order its logs by start, list the unreadable ones and say what happened."""
        if not self._batch_paths:
            return
        paths, failed = self._batch_paths, self._batch_failed
        self._batch_paths, self._batch_failed = set(), []
        added = [entry for entry in self.logs.entries if str(Path(entry.path)) in paths]
        if len(added) > 1:
            from can_toolbox.canlog.measurement import Source, start_order

            ordered = [added[index] for index in start_order([Source(entry.log) for entry in added])]
            slots = iter(ordered)
            members = set(added)
            self.logs.reorder([next(slots) if entry in members else entry for entry in self.logs.entries])
            if self.logs.merging:
                self._build_generation += 1
                self._build_pending = True
        for path, error in failed:
            self._add_session_note(f"[!] {self._tr('Could not read {path}: {error}', path=path, error=error)}")
        if failed:
            status = ("Added {count} logs; {failed} could not be read (see Log Info).",
                      {"count": len(added), "failed": len(failed)})
        else:
            status = ("Added {count} logs.", {"count": len(added)})
        if self._build_pending:
            self._batch_status = status
        else:
            self._set_status(status[0], **status[1])
        if self.view is not None:
            self._show_info()

    def _cancel_load(self) -> None:
        was_building = self._building and bool(self.worker and self.worker.isRunning())
        self._queue.clear()
        self._requested_mapping.clear()
        self._requested_offset.clear()
        self._add_also.clear()
        self._rebuild_paths.clear()
        self._batch_paths.clear()
        self._batch_failed = []
        self._batch_status = None
        self._build_pending = False
        self._pending_workspace = None
        self._pending_workspace_path = None
        self._deferred_workspace = None
        self._inherited = None
        self.logs_panel.refresh()
        if self.worker and self.worker.isRunning():
            self.worker.cancelled.set()
            if was_building:
                self._abandon_merge()
            self._set_status("Cancelled.")

    def _populate_channels(self) -> None:
        import numpy as np

        self.filters.populate_channels([channel for channel in np.unique(self.view.frames.channel) if channel])
        names = [entry.name for entry in self.logs.entries]
        self.model.source_names = names
        members = getattr(self.view.log, "members", ())
        self.filters.populate_sources([(index, names[index], self.logs.entries[index].path)
                                       for index in members if index < len(names)])

    # -- trace columns -------------------------------------------------------------

    def _restore_trace_columns(self) -> None:
        """Hide the trace columns the user hid last time (the Source column starts hidden)."""
        try:
            hidden = set(json.loads(self._settings.value(TRACE_COLUMNS_KEY, json.dumps(["Source"]), type=str)))
        except (ValueError, TypeError):
            hidden = {"Source"}
        for column, name in enumerate(COLUMNS):
            self.trace.setColumnHidden(column, column > 0 and name in hidden)
        header = self.trace.horizontalHeader()
        header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header.customContextMenuRequested.connect(self._show_trace_header_menu)

    def _show_trace_header_menu(self, point) -> None:
        from PySide6.QtWidgets import QMenu

        header = self.trace.horizontalHeader()
        menu = QMenu(self)
        for column in range(1, len(COLUMNS)):
            action = menu.addAction(self.model.headers[column])
            action.setCheckable(True)
            action.setChecked(not self.trace.isColumnHidden(column))
            action.setData(column)
        chosen = menu.exec(header.mapToGlobal(point))
        if chosen is None:
            return
        self.set_trace_column_visible(int(chosen.data()), chosen.isChecked())

    def set_trace_column_visible(self, column: int, visible: bool) -> None:
        self.trace.setColumnHidden(column, not visible)
        hidden = [name for index, name in enumerate(COLUMNS) if self.trace.isColumnHidden(index)]
        self._settings.setValue(TRACE_COLUMNS_KEY, json.dumps(hidden))

    def _show_info(self) -> None:
        view = self.view
        frames = view.frames
        entry = self.logs.active
        lines = self._info_head(view, entry)
        if frames.start_time > 0:
            start = datetime.datetime.fromtimestamp(frames.start_time + view.origin_ns / 1e9)
            lines.append(f"{self._tr('Start')}: {start.isoformat(sep=' ', timespec='milliseconds')}")
        for assignment in view.database.assignments:
            scope = self._tr("All channels") if not assignment.channel else f"CAN {assignment.channel}"
            lines.append(f"DBC [{scope}]: {Path(assignment.path).name}  ({assignment.path})")
        if entry is not None and entry.log.channels is not None:
            lines.append(f"{self._tr('Channels')}: {entry.channel_summary()}")
        if entry is not None and entry.mapping:
            lines.append(f"{self._tr('Channel Mapping')}: {entry.mapping}")
        lines += [f"[!] {warning}" for warning in view.log.warnings]
        lines += [f"[!] {text}" for _kind, text in self.merge_notes()]
        lines += [f"[DBC] {error}" for error in view.database.errors]
        lines += self._session_notes
        self.info.setPlainText("\n".join(lines))

    def _info_head(self, view, entry) -> list[str]:
        """The lines that open Log Info: the file of one log, or the logs merged into the view."""
        frames = view.frames
        if entry is not None:
            log = entry.log
            return [
                f"{self._tr('File')}: {log.path}",
                f"{self._tr('Format')}: {log.format}",
                f"{self._tr('Frames')}: {len(frames):,}",
                f"{self._tr('Memory')}: {frames.nbytes / 1e6:.1f} MB",
            ]
        measured = view.log
        sources = measured.measurement.sources
        mode = self._tr("by date/time" if self.logs.merge_mode == "date_time" else "by time stamp only")
        lines = [
            f"{self._tr('Sources')}: {len(measured.members)} ({self._tr('merged')} {mode})",
            f"{self._tr('Frames')}: {len(frames):,}",
            f"{self._tr('Memory')}: {frames.nbytes / 1e6:.1f} MB",
        ]
        for index in measured.members:
            source = sources[index]
            when = (datetime.datetime.fromtimestamp(source.start_time).isoformat(sep=" ", timespec="milliseconds")
                    if source.has_start_time else self._tr("no start time"))
            lines.append(f"  {Path(source.path).name} — {source.log.format}, "
                         f"{len(source.log.frames):,} {self._tr('frames')}, {when}")
        return lines

    def _edit_dbcs(self) -> None:
        start = str(Path(self.dbc_assignments[-1][0]).parent) if self.dbc_assignments else ""
        dialog = DbcDialog(self, self.dbc_assignments, self._binder, start)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            self.dbc_assignments = dialog.assignments()
        finally:
            dialog.deleteLater()
        self._save_assignments()
        self._update_file_label()
        self.apply_databases()

    def apply_databases(self) -> None:
        """Give every open log the current DBC set and redraw what is on screen."""
        if not len(self.logs):
            return
        from can_toolbox.canlog.database import LogDatabase

        # One database for every open log; a DBC scoped to a channel still
        # decodes only that channel.
        self.logs.set_database(LogDatabase.load(self._assignments()))
        self._stats_dirty = True
        self._apply_filter()
        self._show_info()
        self._reset_signals()
        # A log loaded with the channels that have a DBC follows a new DBC set.
        stale = [entry.path for entry in self.logs if self.read_channels(entry.path) != entry.log.channels]
        self.open_logs(stale)

    # -- export --------------------------------------------------------------------

    def _export(self) -> None:
        self.export_log(self.logs.current)

    def export_log(self, entry, selection=None) -> None:
        """Export one open log, or the merged logs when ``entry`` is the merged state; the cursors apply
        only to what is on screen.

        ``selection`` is a set of frame-table rows (from the trace) that replaces range and filter.
        """
        if entry is None or self.is_busy():
            return
        view = entry.view
        merged = entry is self.logs.merged
        first = next(iter(self.logs.enabled_entries()), None)
        log_path = Path(first.path if merged and first is not None else entry.path)
        active = entry is self.logs.current
        folder = self._settings.value(SETTINGS_PREFIX + "export_folder", "", type=str)
        duration = entry.duration
        cursors = tuple(self.graph.cursor_time) if active and self.graph.measuring and self.graph.series \
            else None
        dialog = ExportDialog(
            self, self._binder, settings=self._settings, duration=duration,
            cursors=cursors,
            filtered_count=len(view.rows), total_count=len(view.order),
            folder=folder or str(log_path.parent), base_name="merged_cut" if merged else f"{log_path.stem}_cut",
            dbc_paths=tuple((Path(path), int(channel)) for path, channel in self.dbc_assignments),
            loaded_channels=entry.channel_summary() if not merged and entry.is_channel_subset() else "",
            selection=selection, mapping_sets=tuple(self.logs.mapping_sets),
        )
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            job = dialog.job
        finally:
            dialog.deleteLater()
        self.start_export(job, view)

    def start_export(self, job, view=None) -> None:
        """Run one export job off the GUI thread; the engine log goes to Log Info."""
        from can_toolbox.canlog.export import run_export

        view = self.view if view is None else view
        self._retire_worker()
        self.worker = Task(lambda task: run_export(
            view, job, progress=task.report, cancel=task.cancelled.is_set,
            log_callback=self._engine_log.append,
        ))
        self._engine_log = []
        self.worker.progress.connect(self.progress.setValue)
        self.worker.succeeded.connect(self._on_exported)
        self.worker.failed.connect(lambda message: self._set_status("Export failed: {error}", error=message))
        self.worker.finished.connect(partial(self._on_worker_finished, self.worker))
        self.progress.setValue(0)
        self.progress.show()
        self.cancel_button.show()
        self._set_status("Exporting {name}…", name=job.base_name)
        self.worker.start()
        self.busy_changed.emit(True)
        self._set_controls_enabled()

    def _on_exported(self, result) -> None:
        self.last_export = result
        self._set_status("Exported {count} frames to {count_files} file(s).",
                         count=f"{result.frames:,}", count_files=len(result.files))
        lines = [*self._engine_log, *(f"[!] {warning}" for warning in result.warnings)]
        if lines:
            self.info.appendPlainText("\n".join(str(line) for line in lines))

    # -- open logs -----------------------------------------------------------------

    def reload_log(self, entry) -> None:
        """Read one log from disk again; the others keep what they hold."""
        if entry is None or self.is_busy():
            return
        self.open_log(entry.path)

    def _reload_shown(self) -> None:
        """F5: read the log on screen again, or every enabled log when they are merged."""
        if self.is_busy():
            return
        entries = self.logs.enabled_entries()
        if len(entries) >= 2:
            self.open_logs([entry.path for entry in entries])
        else:
            self.reload_log(self.logs.active)

    def close_logs(self, entries) -> None:
        """Close logs; the newest of the rest becomes active, or nothing is shown."""
        self.logs.close(list(entries))
        self._settings.setValue(SETTINGS_PREFIX + "last_logs", json.dumps(self.logs.paths()))
        if self.logs.current is None:
            self._show_current_view()
        elif self.logs.merging:
            self._request_build()
        self._update_file_label()

    # -- workspace -----------------------------------------------------------------

    def current_workspace(self):
        from can_toolbox.canlog.workspace import SourceEntry, Workspace

        drawn = set(self.signals.visible_entries())
        return Workspace(
            sources=tuple(
                SourceEntry(
                    path=entry.path, enabled=entry.enabled, offset_ns=entry.offset_ns, mapping=entry.mapping,
                    channels=(tuple(sorted(self.channel_choices[str(Path(entry.path))]))
                              if str(Path(entry.path)) in self.channel_choices else None),
                )
                for entry in self.logs
            ) + tuple(source for source in self._missing_sources if self.logs.find(source.path) is None),
            merge_mode=self.logs.merge_mode,
            mapping_sets=tuple(self.logs.mapping_sets),
            dbcs=tuple(self.dbc_assignments),
            filter=self.filters.filter_input.text(),
            channel=int(self.filters.channel_input.currentData() or 0),
            direction=self.filters.direction_input.currentData(),
            errors=self.filters.errors_input.isChecked(),
            mode=self.filters.mode(),
            time=self.filters.time_mode(),
            signals=tuple(_plotted(entry, drawn) for entry in self.signals.root),
            groups=tuple(
                SignalGroup(group.name, tuple(_plotted(entry, drawn) for entry in group.entries), group.expanded)
                for group in self.signals.groups
            ),
            cursors=tuple(self.graph.cursor_time),
            measure=self.graph.measuring,
            plot_mode=self.signal_panel.plot_mode,
            display=self.model.display,
            filter_regex=self.filters.filter_regex(),
        )

    @staticmethod
    def _comparable(workspace):
        """A workspace without its cursors: moving or adding a cursor is not a change worth saving."""
        return dataclasses.replace(workspace, cursors=(0.0, 0.0), measure=False)

    def _mark_clean(self) -> None:
        """Take the current state as the saved one."""
        self._saved_workspace = self._comparable(self.current_workspace())

    def is_dirty(self) -> bool:
        """Whether the workspace differs from what was last opened, saved or started empty.

        Computed on demand (closing, New, Open), not on every edit.
        """
        return self._comparable(self.current_workspace()) != self._saved_workspace

    def _ask_save_changes(self):
        """The Save / Discard / Cancel question; the tests replace this."""
        buttons = QMessageBox.StandardButton
        return QMessageBox.question(
            self,
            self._tr("Unsaved Workspace"),
            self._tr("The workspace has unsaved changes. Save them first?"),
            buttons.Save | buttons.Discard | buttons.Cancel,
            buttons.Save,
        )

    def confirm_discard_workspace(self) -> bool:
        """Ask what to do with unsaved changes before they are replaced; ``False`` means stop.

        Nothing is asked for a clean workspace, or for an empty session that has no file.
        """
        if os.environ.get(SAVE_PROMPT_ENV, "1") == "0":
            return True
        if self._workspace_path is None and self.view is None:
            return True
        if self._pending_workspace is not None:
            return True  # a workspace is still loading: the window holds a half-built state, not worth saving
        if not self.is_dirty():
            return True
        choice = self._ask_save_changes()
        if choice == QMessageBox.StandardButton.Discard:
            return True
        if choice != QMessageBox.StandardButton.Save:
            return False
        if self._workspace_path is not None:
            return self.save_workspace(self._workspace_path)
        return self._save_workspace_as()

    def new_workspace(self) -> bool:
        """Start an empty session after the unsaved changes are dealt with; ``False`` when stopped."""
        if self.is_busy() or not self.confirm_discard_workspace():
            return False
        self._reset_workspace()
        self._set_status("New workspace.")
        return True

    def _reset_workspace(self) -> None:
        """Back to the state of a fresh window: no logs, signals, DBCs or trace settings."""
        self._queue.clear()
        self._pending_workspace = None
        self._pending_workspace_path = None
        self.signals.clear()
        self.signal_panel.set_plot_mode(False, [])
        self.logs.clear()
        self._missing_sources = []
        self.logs.merge_mode = "date_time"
        self.logs.mapping_sets = []
        self._requested_mapping.clear()
        self._requested_offset.clear()
        self._add_also.clear()
        self._rebuild_paths.clear()
        self._build_pending = False
        self._deferred_workspace = None
        self._inherited = None
        self.merge_date_time_action.setChecked(True)
        self.dbc_assignments = []
        self._save_assignments()
        self.channel_choices = {}
        self.filters.restore_display_modes("fixed", "relative")
        self._set_display(TraceDisplay())
        self.filters.restore_filters("", 0, "all", True, False)
        self.graph.restore_cursors(0.0, 0.0, False)
        self.log_path = ""
        self._session_notes = []
        self.info.clear()
        self._update_file_label()
        self._show_current_view()
        self._workspace_path = None
        self._mark_clean()

    def _save_workspace_as(self) -> bool:
        """Ask where to save; ``False`` when the dialog is cancelled or the save fails."""
        from PySide6.QtWidgets import QFileDialog

        from can_toolbox.canlog.workspace import SUFFIX

        start = str(self._workspace_path or "") or self._settings.value(
            SETTINGS_PREFIX + "last_workspace", "", type=str)
        if not start and self.log_path:
            start = str(Path(self.log_path).with_name(Path(self.log_path).stem + SUFFIX))
        path, _ = QFileDialog.getSaveFileName(self, self._tr("Save Workspace…"), start, WORKSPACE_FILTER)
        return bool(path) and self.save_workspace(Path(path))

    def save_workspace(self, path: Path) -> bool:
        from can_toolbox.canlog.workspace import SUFFIX, save_workspace

        if not path.name.endswith(SUFFIX):
            path = path.with_name(path.name.removesuffix(".json") + SUFFIX)
        try:
            save_workspace(path, self.current_workspace())
        except OSError as exc:
            self._set_status("Cannot save the workspace: {error}", error=exc)
            return False
        self._settings.setValue(SETTINGS_PREFIX + "last_workspace", str(path))
        self._workspace_path = path
        self._mark_clean()
        self._set_status("Workspace saved: {name}", name=path.name)
        return True

    def _choose_workspace(self) -> None:
        from PySide6.QtWidgets import QFileDialog

        start = self._settings.value(SETTINGS_PREFIX + "last_workspace", "", type=str)
        path, _ = QFileDialog.getOpenFileName(self, self._tr("Open Workspace…"), start, WORKSPACE_FILTER)
        if path:
            self.open_workspace(Path(path))

    def open_workspace(self, path: Path) -> None:
        from can_toolbox.canlog.workspace import WorkspaceError, load_workspace

        if self.is_busy():
            return
        try:
            workspace = load_workspace(path)
        except WorkspaceError as exc:
            self._set_status("Cannot open the workspace: {error}", error=exc)
            return
        if not self.confirm_discard_workspace():
            return
        self._settings.setValue(SETTINGS_PREFIX + "last_workspace", str(path))
        # From here the window no longer matches the file it came from: if this workspace does not
        # open, a later Save must ask where to write instead of overwriting that file.
        self._workspace_path = None
        self.dbc_assignments = list(workspace.dbcs)
        self._save_assignments()
        self.channel_choices = {str(Path(source.path)): frozenset(source.channels)
                                for source in workspace.sources if source.channels is not None}
        self.filters.restore_display_modes(workspace.mode, workspace.time)
        self._set_display(workspace.display)
        present = [source for source in workspace.sources if Path(source.path).is_file()]
        if not present:
            self._update_file_label()
            first = workspace.sources[0].path if workspace.sources else ""
            self._set_status("The workspace log was not found: {path}", path=first)
            return
        missing = [source for source in workspace.sources if source not in present]
        self._pending_workspace = workspace
        self._pending_workspace_path = path
        self.logs.clear()
        self._missing_sources = missing
        for source in missing:
            self._add_session_note(f"[!] {self._tr('Not found: {paths}', paths=source.path)}")
        if missing:
            self._set_status("Not found: {paths}", paths=", ".join(source.path for source in missing))
        self.logs.merge_mode = workspace.merge_mode
        self.logs.mapping_sets = list(workspace.mapping_sets)
        self.open_logs([source.path for source in present])

    def _apply_workspace(self, workspace) -> None:
        """Restore trace settings, the signal list and the cursors once the logs are loaded."""
        by_path = {str(Path(entry.path)): entry for entry in self.logs}
        for source in workspace.sources:
            entry = by_path.get(str(Path(source.path)))
            if entry is not None:
                entry.offset_ns, entry.mapping = source.offset_ns, source.mapping
        enabled = [by_path[str(Path(source.path))] for source in workspace.sources
                   if source.enabled and str(Path(source.path)) in by_path]
        self.logs.set_enabled_only(enabled)
        self.merge_date_time_action.setChecked(workspace.merge_mode == "date_time")
        self.merge_timestamp_action.setChecked(workspace.merge_mode != "date_time")
        for note in workspace.notes:
            self._add_session_note(note)
        if self.logs.merging:
            # The signal list is restored against the merged view, once it is built.
            self._deferred_workspace = workspace
            self._request_build()
            return
        self._restore_view_settings(workspace)

    def _restore_view_settings(self, workspace) -> None:
        """The trace settings, signal list and cursors of a workspace, for the view that is on screen."""
        self.filters.restore_filters(workspace.filter, workspace.channel, workspace.direction, workspace.errors,
                                     workspace.filter_regex)
        self._apply_filter()
        self.signals.clear()
        missing: list[str] = []

        def restore(plotted, group) -> None:
            self.signals.add(plotted.ref, group, visible=plotted.visible, color_index=plotted.color)
            if not self._in_log(plotted.ref):
                missing.append(plotted.ref.signal)

        for stored in workspace.groups:
            group = self.signals.new_group(stored.name)
            group.expanded = stored.expanded
            for plotted in stored.signals:
                restore(plotted, group)
        for plotted in workspace.signals:
            restore(plotted, None)
        if workspace.plot_mode:
            # The checkboxes mean nothing in plot mode, so hand the panel the
            # rows that were drawn; a rebuild must not be able to lose them.
            drawn = [entry for entry in self.signals.entries() if entry.visible]
            self.signal_panel.set_plot_mode(True, drawn)
        else:
            self.signal_panel.set_plot_mode(False, [])
        self._refresh_graph()
        self.graph.restore_cursors(*workspace.cursors, workspace.measure)
        self._cursor_moved(workspace.cursors[0])
        if missing:
            self._set_status("Workspace opened; not found in this log: {signals}", signals=", ".join(missing))

    # -- trace ---------------------------------------------------------------------

    def current_filter(self):
        return self.filters.current_filter()

    def _apply_filter(self, *_args) -> None:
        """Filter the log and list it again: every frame, or one row per message at cursor 1.

        A new filter or mode collapses every expanded row.
        """
        if self.view is None:
            return
        self.view.apply(self.filters.current_filter())
        if self.filters.mode() == "fixed":
            # One row per channel and ID, showing its newest frame at cursor 1, as CANoe's
            # fixed-position trace: a long log costs one row per message, not per frame.
            self._fixed = self.view.fixed_index()
            self.model.set_rows(self.view, *self._fixed.rows_at(self._cursor_ns()))
        else:
            # Every filtered frame, in time order. Nothing here depends on how many there are.
            self._fixed = None
            self.model.set_rows(self.view, self.view.rows)
            self._select_trace_at_cursor()
        self._stats_dirty = True
        self._refresh_statistics()
        shown = self.model.top_count()
        if "channels" in self._loaded_summary:
            self._set_status("{count} frames, {duration} s  ·  {shown} shown  ·  channels {channels} loaded",
                             shown=f"{shown:,}", **self._loaded_summary)
        elif self._loaded_summary:
            self._set_status("{count} frames, {duration} s  ·  {shown} shown", shown=f"{shown:,}",
                             **self._loaded_summary)

    def _apply_time_mode(self, *_args) -> None:
        self.model.set_absolute_time(self.filters.time_mode() == "absolute")

    def _find(self, forward: bool) -> None:
        from can_toolbox.canlog.view import FrameQuery

        if self.view is None or self.model.rows is None:
            return
        query = FrameQuery.parse(self.filters.find_input.text())
        selected = self.trace.currentIndex()
        current = self.model.locate(selected)[0] if selected.isValid() else -1
        # Fixed position skips the rows that show no frame at the cursor yet.
        where = self.model.present if self.filters.mode() == "fixed" else None
        position = self.view.find(query, current, forward, rows=self.model.rows, where=where)
        if position < 0:
            self._set_status("No frame matches {query}.", query=self.filters.find_input.text())
            return
        index = self.model.top_index(position)
        self.trace.setCurrentIndex(index)
        self.trace.scrollTo(index, QAbstractItemView.ScrollHint.PositionAtCenter)

    def _refresh_statistics(self) -> None:
        if self.view is None or not self._stats_dirty or not self.statistics_dock.isVisible():
            return
        if self.stats_worker and self.stats_worker.isRunning():
            old = self.stats_worker
            old.cancelled.set()
            self._retired.append(old)
            old.finished.connect(lambda: self._retired.remove(old) if old in self._retired else None)
        self._stats_dirty = False
        view = self.view
        self.stats_worker = Task(lambda _task: view.statistics())
        self.stats_worker.succeeded.connect(lambda stats: fill_statistics(self.statistics, stats))
        self.stats_worker.start()

    # -- graphics ------------------------------------------------------------------

    def _reset_signals(self) -> None:
        """Rebuild the catalog for the active log and DBCs; keep the signal list as it is."""
        source = self.source
        self.signal_browser.populate(source.catalog() if source is not None else [])
        self._refresh_graph()

    def series_for(self, ref):
        """The decoded series for ``ref`` in the active log, or ``None`` (not in it, or not decoded yet).

        Never decodes: :meth:`_request_decode` does that on a worker thread.
        """
        state = self.logs.current
        return state.series.get(ref) if state is not None else None

    def is_decoding(self) -> bool:
        return bool(self._decoding or self._decode_queue)

    def _in_log(self, ref) -> bool:
        source = self.source
        return source is not None and source.has_signal(ref)

    def _request_decode(self) -> None:
        """Decode every signal in the list the active log has not decoded yet, checked or not."""
        entry = self.logs.current
        if entry is None:
            return
        wanted = [item.ref for item in self.signals.entries()
                  if item.ref not in entry.series and item.ref not in self._decoding
                  and item.ref not in self._decode_queue]
        self._decode_queue.extend(dict.fromkeys(wanted))
        self._start_decode()

    def _start_decode(self) -> None:
        if (self.decode_worker is not None and self.decode_worker.isRunning()) or not self._decode_queue:
            return
        entry = self.logs.current
        if entry is None:
            self._decode_queue.clear()
            return
        refs, self._decode_queue = list(self._decode_queue), []
        source = entry.signal_source()
        self._decoding = set(refs)
        worker = Task(lambda task: decode_series(source, refs, task))
        worker.succeeded.connect(lambda result: self._on_decoded(entry, source, *result))
        worker.failed.connect(lambda message: self._on_decode_failed(entry, source, refs, message))
        worker.finished.connect(self._decode_finished)
        self.decode_worker = worker
        worker.start()

    def _on_decoded(self, entry, source, decoded: dict, errors: dict) -> None:
        # A reload or a DBC change replaced the source meanwhile: this result is stale.
        if entry not in self.logs.states() or entry.source is not source:
            return
        entry.series.update(decoded)
        if errors:
            ref, error = next(iter(errors.items()))
            self._set_status("Cannot decode {signal}: {error}", signal=ref.signal, error=error)
        if entry is self.logs.current:
            self._refresh_graph()

    def _on_decode_failed(self, entry, source, refs, message: str) -> None:
        if entry not in self.logs.states() or entry.source is not source:
            return  # the log changed under the worker; the new source decodes again
        # Mark the batch as done so it is not queued again and again.
        for ref in refs:
            entry.series.setdefault(ref, None)
        self._set_status("Cannot decode signals: {error}", error=message)
        if entry is self.logs.current:
            self._refresh_graph()

    def _decode_finished(self) -> None:
        self._decoding = set()
        if self._closing:
            return
        # Whatever the stale result left undecoded is asked for again.
        self._request_decode()

    def _signals_changed(self) -> None:
        self._refresh_graph()

    def _refresh_graph(self) -> None:
        """Draw the visible entries that this log has decoded, in list order; decode the rest.

        The lanes that stay keep their plots, the time range and the cursors.
        """
        plots = []
        for entry in self.signals.visible_entries():
            series = self.series_for(entry.ref)
            # A signal the active log never carries has no lane of its own.
            if series is not None and len(series.time):
                plots.append((entry, series))
        self.graph.show_entries(plots)
        self.signal_panel.set_view_state(self.series_for, self._is_pending, tuple(self.graph.cursor_time),
                                         self.graph.measuring, self.graph.x_range())
        self._set_controls_enabled()
        self._request_decode()

    def _is_pending(self, ref) -> bool:
        return ref in self._decoding or ref in self._decode_queue

    def _update_signal_values(self) -> None:
        self.signal_panel.set_view_state(self.signal_panel.series_for, self.signal_panel.pending,
                                         tuple(self.graph.cursor_time), self.graph.measuring, self.graph.x_range())

    def _remove_selected_signals(self) -> None:
        entries = self.signal_panel.selected_entries()
        groups = self.signal_panel.selected_groups()
        if entries:
            self.signals.remove(entries)
        for group in groups:
            self.signals.delete_group(group)

    def _open_signal_browser(self) -> None:
        self.browser_window.show()
        self.browser_window.raise_()
        self.browser_window.activateWindow()

    def plot_signal(self, ref, quiet: bool = False) -> None:
        """Add ``ref`` to the signal list, in the group the panel has selected."""
        if self.view is None:
            return
        if self.signals.entry_for(ref) is not None:
            if not quiet:
                self._set_status("{signal} is already in the list.", signal=ref.signal)
            return
        if not self._in_log(ref):
            if not quiet:
                self._set_status("Cannot plot {signal}: not in this log", signal=ref.signal)
            return
        # The row shows at once; its lane follows when the worker has decoded it.
        self.signals.add(ref, self.signal_panel.current_group())

    def _plot_refs(self, refs) -> None:
        for ref in refs:
            self.plot_signal(ref)

    def _plot_selected(self) -> None:
        self._plot_refs(self.signal_browser.selected_refs())

    def _cursor_ns(self, seconds: float | None = None) -> int:
        seconds = self.graph.cursor_time[0] if seconds is None else seconds
        return self.view.origin_ns + int(round(seconds * 1e9))

    def _cursor_moved(self, seconds: float) -> None:
        """Cursor 1 drives the trace.

        Fixed position: every row shows its newest frame at or before the cursor. Chronological: the
        last frame at or before it is the selected row.
        """
        if self.view is None:
            return
        if self.filters.mode() == "fixed":
            if self._fixed is not None:
                self.model.update_rows(*self._fixed.rows_at(self._cursor_ns(seconds)))
            return
        self._select_trace_at_cursor(seconds)

    def _select_trace_at_cursor(self, seconds: float | None = None) -> None:
        """Chronological: select the last frame at or before cursor 1 and scroll it to the middle."""
        if self.view is None or not self.model.top_count():
            return
        position = self.view.position_at_time(self._cursor_ns(seconds))
        current = self.trace.currentIndex()
        # A signal row of that frame stays selected: it already stands for the frame.
        keep = current.isValid() and self.model.locate(current)[0] == position
        index = current if keep else self.model.top_index(position)
        self._syncing_trace = True
        try:
            self.trace.setCurrentIndex(index)
            self.trace.scrollTo(index, QAbstractItemView.ScrollHint.PositionAtCenter)
        finally:
            self._syncing_trace = False

    def _trace_moved(self, current, _previous=None) -> None:
        """Chronological: choosing a row (a frame, or one of its signals) puts cursor 1 on that frame."""
        if (self.view is None or not current.isValid() or self._syncing_trace
                or self.trace.selection_is_automatic or self.filters.mode() != "chronological"):
            return
        row = self.model.frame_row(self.model.locate(current)[0])
        # set_cursor does not echo cursor_moved, so the trace is not asked to follow again.
        self.graph.set_cursor((int(self.view.frames.time_ns[row]) - self.view.origin_ns) / 1e9)

    def cursor_to_frame(self, index) -> None:
        """Put cursor 1 on the frame a trace row shows."""
        if self.view is None or not index.isValid():
            return
        position = self.model.locate(index)[0]
        if not self.model.is_present(position):
            return
        row = self.model.frame_row(position)
        seconds = (int(self.view.frames.time_ns[row]) - self.view.origin_ns) / 1e9
        self.graph.set_cursor(seconds)
        if self.filters.mode() == "fixed":
            self._cursor_moved(seconds)
        else:
            # The row asked for is the one selected, even when other frames share its time stamp.
            self._syncing_trace = True
            try:
                self.trace.setCurrentIndex(index)
            finally:
                self._syncing_trace = False
        self._update_signal_values()

    # -- drag & drop ---------------------------------------------------------------

    def dragEnterEvent(self, event) -> None:
        urls = event.mimeData().urls() if event.mimeData().hasUrls() else []
        paths = [Path(url.toLocalFile()) for url in urls if url.isLocalFile()]
        if any(path.is_dir() or path.suffix.lower() in LOG_SUFFIXES + (".dbc",)
               or path.name.endswith(".cantoolbox.json") for path in paths):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        workspaces = [path for path in paths if path.name.endswith(".cantoolbox.json")]
        if workspaces:
            self.open_workspace(workspaces[0])
            event.acceptProposedAction()
            return
        dbcs = [str(path) for path in paths if path.suffix.lower() == ".dbc"]
        logs = [str(path) for path in paths if path.suffix.lower() in LOG_SUFFIXES]
        folders = [str(path) for path in paths if path.is_dir()]
        if dbcs:
            known = {path for path, _ in self.dbc_assignments}
            self.dbc_assignments += [(path, 0) for path in dbcs if path not in known]
            self._save_assignments()
            self._update_file_label()
        if logs:
            self.open_logs(logs)
        elif dbcs:
            self.apply_databases()
        if folders:
            event.acceptProposedAction()
            # The dialog asks about subfolders and counts the logs; it opens once the drop has ended, so
            # the program that dragged the folder is not held up by a modal dialog.
            QTimer.singleShot(0, lambda folder=folders[0]: self._choose_added_folder(folder))
            return
        event.acceptProposedAction()

    # -- shutdown ------------------------------------------------------------------

    def closeEvent(self, event) -> None:
        self._save_window_state()
        self._closing = True
        self._decode_queue.clear()
        if self.is_busy():
            self.stop_workers()
        for worker in (self.decode_worker, self.stats_worker):
            # A QThread destroyed while it runs aborts the process: stop it and wait.
            if worker is not None and worker.isRunning():
                worker.cancelled.set()
                worker.wait()
        if self.warm_worker is not None:
            # Compiling cannot be interrupted, and a QThread destroyed while it
            # runs aborts the process: let it finish.
            self.warm_worker.wait()
        if self.cleanup_worker is not None:
            # Deleting a folder cannot be interrupted either.
            self.cleanup_worker.wait()
        event.accept()
