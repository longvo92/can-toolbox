"""The application window: a CANoe-style log viewer with dockable Trace and Graphics."""

from __future__ import annotations

import dataclasses
import datetime
import json
import math
import os
from functools import partial
from pathlib import Path

from PySide6.QtCore import QSettings, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QDockWidget,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSplitter,
    QTabWidget,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from can_toolbox.canlog.bitrate import Bitrate, resolve_bitrates
from can_toolbox.canlog.events import MAX_PINS, EventKey
from can_toolbox.canlog.markers import MarkerSet
from can_toolbox.canlog.workspace import OFFSET_LIMIT_S, PlottedSignal, SignalGroup, TraceDisplay
from can_toolbox.ui.logview.condition_control import ConditionController
from can_toolbox.ui.logview.dbc_panel import DbcPanel
from can_toolbox.ui.logview.dbc_set import DbcSet
from can_toolbox.ui.logview.detail_panel import DetailPanel
from can_toolbox.ui.logview.dialogs import (
    LOG_FILTER,
    LOG_SUFFIXES,
    WORKSPACE_FILTER,
    GoToTimeDialog,
    MissingFilesDialog,
)
from can_toolbox.ui.logview.export_dialog import ExportDialog
from can_toolbox.ui.logview.graph_pages import GraphPage, GraphPages
from can_toolbox.ui.logview.log_set import LogEntry, LogSet, MissingSource
from can_toolbox.ui.logview.logs_panel import LogsPanel
from can_toolbox.ui.logview.marker_control import MarkerController
from can_toolbox.ui.logview.markers_panel import MarkersPanel
from can_toolbox.ui.logview.panels import (
    STATISTICS_COLUMNS,
    TRACE_COLUMNS_KEY,
    ChannelStatisticsPanel,
    FilterBar,
    SignalBrowser,
    build_info_view,
    build_statistics_table,
    build_trace_view,
    fill_channel_statistics,
    fill_statistics,
    wrap_filter_bar,
)
from can_toolbox.ui.logview.pins import PinnedPanel
from can_toolbox.ui.logview.recent import RecentFiles
from can_toolbox.ui.logview.signal_panel import SignalPanel, build_y_range_menu
from can_toolbox.ui.logview.signal_set import SignalSet
from can_toolbox.ui.logview.sort_control import TraceSortController
from can_toolbox.ui.logview.tasks import Task, build_merged_view, decode_series, load_view, rebuild_view
from can_toolbox.ui.logview.trace import COLUMNS, TraceModel
from can_toolbox.ui.logview.trace_layout import MARKER_ROW
from can_toolbox.ui.theme import icon as themed_icon
from can_toolbox.ui.theme import manager as theme_manager
from can_toolbox.ui.tool_windows import ToolWindow
from can_toolbox.ui.widgets import TextBinder, add_menu_heading

SETTINGS_PREFIX = "logview/"
DETAIL_VISIBLE_KEY = "logview/trace/detail_visible"
# 5: Logs and DBC Files in a left column, Statistics / Log Info / Markers one tab group
# right of the trace, so an older saved layout must not be restored.
_LOADING_DBC = "Loading the DBC files…"
STATE_VERSION = 5
LEFT_COLUMN_WIDTH = 260
# Narrower than this: the left column (260) + signal list (260) + a usable graph no longer fit.
COLLAPSE_WIDTH = 1200
AUTO_COLLAPSED_KEY = "logview/layout/auto_collapsed"
ZOOM_STEP = 1.6
RECENT_LOGS = 8
# Narrower than this the main toolbar shows icons only, so it never needs a second row.
TOOLBAR_TEXT_WIDTH = 1000
# The largest offset the Logs panel accepts, in seconds (ten years).
# "0" turns off compiling the log kernels after the window shows (tests set it).
WARM_UP_ENV = "CAN_TOOLBOX_WARM_UP"
# "0" turns off the Save / Discard / Cancel question before the workspace is replaced (tests set it).
SAVE_PROMPT_ENV = "CAN_TOOLBOX_SAVE_PROMPT"
# "0" opens a workspace without asking about the files it cannot find (tests set it; the question stays testable).
MISSING_PROMPT_ENV = "CAN_TOOLBOX_MISSING_PROMPT"


def _plotted(entry, drawn) -> PlottedSignal:
    """What a workspace stores: whether this signal is drawn, and its colour."""
    return PlottedSignal(entry.ref, entry in drawn, entry.color_index, entry.y_range)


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
        self.channel_worker: Task | None = None
        self.warm_worker: Task | None = None
        self.cleanup_worker: Task | None = None
        # The DBC set loading off the GUI thread; the counter tells a superseded load from the current one.
        self.dbc_worker: Task | None = None
        self._dbc_generation = 0
        self._status_before_dbc: tuple[str, dict] = ("", {})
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
        # The DBC set the running load was started with.
        self._loading_dbcs: list[tuple[str, int]] = []
        # Superseded statistics threads stay referenced until they finish; a
        # QThread destroyed while running aborts the process.
        self._retired: list[Task] = []
        self._stats_dirty = True
        # The channel statistics do not follow the trace filter: only another view, DBC or bitrate redoes them.
        self._channels_dirty = True
        self._loaded_summary: dict[str, str] = {}
        self.last_export = None
        # Background decoding of the signal list: one worker at a time.
        self.decode_worker: Task | None = None
        # Counts the signals of every frame for Expand All, off the GUI thread.
        self.expand_worker: Task | None = None
        self._decode_queue: list = []
        self._decoding: set = set()
        self._fixed = None  # FixedIndex of the trace; only built in fixed position
        # Set while the window moves the trace selection itself, so that it is not taken for the user's.
        self._syncing_trace = False
        # What Go to Time last accepted, offered again the next time in this session.
        self._go_to_text = ""
        self._closing = False
        self._pending_workspace = None
        # Logs to shift again from memory (an offset change) instead of reading the file.
        self._rebuild_paths: set[str] = set()
        self._loading_offset = 0
        self._requested_offset: dict[str, int] = {}
        # Logs read for Add Logs / Add Folder: enabled beside the others instead of alone.
        self._add_also: set[str] = set()
        # Missing logs being pointed at a file: ``{new path: MissingSource}`` until that file is read.
        self._locating: dict[str, MissingSource] = {}
        # True while the read in progress is a Locate; if its missing log is removed meanwhile, the result is dropped.
        self._loading_locate = False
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
        self._pending_replaced = False  # the workspace being opened had missing files replaced
        # The workspace file opened or saved in this session, and what it held then (see is_dirty).
        self._workspace_path: Path | None = None
        self._saved_workspace = None
        # The bus bitrate the user typed per channel; a DBC's own are read from the DBC (effective_bitrates).
        self.bitrates: dict[int, Bitrate] = {}
        self._engine_log: list[str] = []
        self._status: tuple[str, dict] = ("Open a BLF, ASC or MF4 log.", {})
        self._restored_layout = False
        self._laid_out = False
        self.log_path = settings.value(SETTINGS_PREFIX + "last_log", "", type=str)
        self.dbcs = DbcSet(self._load_assignments(), self)

        self._update_title()
        self.resize(1280, 860)
        self.setMinimumSize(880, 600)
        self.setAcceptDrops(True)
        self._build_actions()
        self._build_widgets()
        self._build_docks()
        self._build_status_bar()
        self._build_menus()
        self._build_toolbar()
        self._build_extra_menus()
        self._wire_events()
        self._update_language()
        self._set_controls_enabled()
        self._compact: bool | None = None
        self._auto_hidden: set[str] = set()
        self._restore_window_state()
        self._mark_clean()

    # -- construction --------------------------------------------------------------

    def _build_widgets(self) -> None:
        self.model = TraceModel(self)
        self.trace = build_trace_view(self.model)
        self.trace.activates_signals = True
        self._restore_trace_columns()
        self.statistics = build_statistics_table()
        self.channel_panel = ChannelStatisticsPanel()
        self.channel_statistics = self.channel_panel.table
        self.info = build_info_view()
        from can_toolbox.ui.settings_dialog import time_digits

        self.model.set_time_digits(time_digits(self._settings))
        self.signal_browser = SignalBrowser(self._binder, settings=self._settings)
        self.logs_panel = LogsPanel(self.logs, self._binder)
        self.dbc_panel = DbcPanel(self.dbcs, self.logs, self._binder)
        self.dbc_panel.open_channels = lambda: {channel for entry in self.logs for channel in entry.channels()}
        self.markers_panel = MarkersPanel(self._binder)
        self.pins: list[EventKey] = []
        self.reference: EventKey | None = None
        self.pinned_panel = PinnedPanel(self._binder)
        self.detail_panel = DetailPanel(self._binder)
        self.marker_control = MarkerController(self)
        self.logs_panel.notes = self.merge_entry_notes
        self.filters = FilterBar(self._binder, settings=self._settings)
        self.condition = ConditionController(self)
        self._online = None  # the OnlineMeasurement, created on the first Start
        self.sort_control = TraceSortController(self)
        # Graphics is the work surface every dock arranges itself around. Without a
        # real central widget Qt hands the leftover width to the dock areas, which
        # leaves dead space beside the panels. The signal list shares it, as in a
        # CANoe Graphics window.
        self.graph_tabs = QTabWidget()
        self.graph_tabs.setObjectName("graphTabs")
        self.pages = GraphPages(self.graph_tabs, self._make_page, self._binder)
        self.setCentralWidget(self.graph_tabs)

        # The filter bar belongs to the trace it filters, not to the window.
        self.trace_panel = QWidget()
        trace_layout = QVBoxLayout(self.trace_panel)
        trace_layout.setContentsMargins(0, 0, 0, 0)
        trace_layout.setSpacing(0)
        trace_layout.addWidget(wrap_filter_bar(self.filters))
        # The pinned events sit above the trace and show only while something is pinned.
        self.trace_splitter = QSplitter(Qt.Orientation.Vertical)
        self.trace_splitter.setObjectName("traceSplitter")
        self.trace_splitter.addWidget(self.pinned_panel)
        self.trace_splitter.addWidget(self.trace)
        self.trace_splitter.addWidget(self.detail_panel)
        self.trace_splitter.setStretchFactor(0, 0)
        self.trace_splitter.setStretchFactor(1, 1)
        self.trace_splitter.setStretchFactor(2, 0)
        self.trace_splitter.setCollapsible(1, False)
        # The Detail view under the trace is off until the user turns it on.
        self.detail_panel.setVisible(self._settings.value(DETAIL_VISIBLE_KEY, False, type=bool))
        trace_layout.addWidget(self.trace_splitter, 1)

    def _build_actions(self) -> None:
        self.open_action = self._action("Open Log…", "Ctrl+O", icon="open")
        self.reload_action = self._action("Reload", "F5", icon="reload")
        self.add_dbc_action = self._action("Add DBC…", icon="dbc")
        self._recent_logs = RecentFiles(self._settings, SETTINGS_PREFIX + "recent", RECENT_LOGS)
        self._recent_workspaces = RecentFiles(self._settings, SETTINGS_PREFIX + "recent_workspaces", RECENT_LOGS)
        self.dbc_action = self._action("DBC Files…", icon="dbc")
        self.export_action = self._action("Export…", "Ctrl+E", icon="export")
        self.export_selection_action = self._action("Export Selection…")
        self.new_workspace_action = self._action("New Workspace", "Ctrl+N")
        self.open_workspace_action = self._action("Open Workspace…")
        self.save_workspace_action = self._action("Save Workspace…", "Ctrl+S")
        self.quit_action = self._action("Quit", "Ctrl+Q")
        self.bitrates_action = self._action("Bitrates…")
        self.hardware_action = self._action("Hardware Configuration…")
        self.merge_date_time_action = self._action("Merge by Date/Time", checkable=True)
        self.merge_timestamp_action = self._action("Merge by Time Stamp Only", checkable=True)
        self.merge_date_time_action.setChecked(True)
        self.add_logs_action = self._action("Add Logs…")
        self.add_folder_action = self._action("Add Folder…")
        self.start_action = self._action("Start Measurement", "F9", icon="start")
        self.stop_action = self._action("Stop Measurement", icon="stop")
        self._binder.bind(self.start_action.setIconText, "Start")
        self._binder.bind(self.stop_action.setIconText, "Stop")
        self.stop_action.setShortcuts([QKeySequence(Qt.Key.Key_Escape), QKeySequence("Shift+F9")])
        self.stop_action.setEnabled(False)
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
        self.default_all_y_action = self._action("Default All Y")
        self.statistics_action = self._action("Statistics", icon="statistics")
        self.info_action = self._action("Log Info", icon="info")
        self.signal_search_action = self._action("Signal search…", icon="search")
        self.signal_browser_action = self._action("Signal Browser", icon="signals")
        self._binder.bind(self.signal_browser_action.setIconText, "Add Signals")
        self.new_graphics_action = self._action("New Graphics", "Ctrl+T", icon="graph-add")
        self._binder.bind(self.new_graphics_action.setToolTip, "New Graphics (Ctrl+T)")
        self.detail_action = self._action("Detail View", checkable=True)
        self.expand_all_action = self._action("Expand All")
        self.collapse_all_action = self._action("Collapse All")
        # The search field's own keys: focus it, and step through the matches while Filter is off.
        self.find_action = self._action("Find in Trace", "Ctrl+F")
        self.find_next_action = self._action("Find Next", "F3")
        self.find_previous_action = self._action("Find Previous", "Shift+F3")
        self.new_marker_action = self._action("New Marker…", icon="marker")
        # M works while the graph has the focus, so typing an m in a text field adds nothing.
        self.add_marker_action = self._action("Add Marker at Cursor", "M")
        self.add_marker_action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.next_marker_action = self._action("Next Marker", "Alt+Right")
        self.previous_marker_action = self._action("Previous Marker", "Alt+Left")
        self.graph_actions = (self.fit_action, self.fit_x_action, self.fit_y_action,
                              self.zoom_in_action, self.zoom_out_action,
                              self.cursor1_action, self.cursor2_action)
        # They live on the graph toolbar only; registering them here keeps their shortcuts window-wide.
        for action in self.graph_actions:
            self.addAction(action)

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

    # -- Graphics pages --------------------------------------------------------------

    @property
    def graph(self):
        """The plot of the Graphics tab on screen."""
        return self.pages.current.graph

    @property
    def signals(self):
        """The signal list of the Graphics tab on screen."""
        return self.pages.current.signals

    @property
    def signal_panel(self):
        return self.pages.current.panel

    @property
    def graph_splitter(self):
        return self.pages.current.splitter

    def _make_page(self) -> GraphPage:
        from can_toolbox.ui.graphics import GraphPanel
        from can_toolbox.ui.settings_dialog import cursor_width, line_width, show_samples

        signals = SignalSet(self)
        graph = GraphPanel(self._binder, actions=self.graph_actions)
        graph.set_line_width(line_width(self._settings))
        graph.set_cursor_width(cursor_width(self._settings))
        graph.set_show_samples(show_samples(self._settings))
        panel = SignalPanel(signals, self._binder, self._settings)
        panel.graph = graph
        # The signal list shares the tab with the graph, as in a CANoe Graphics window.
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setObjectName("graphSplitter")
        splitter.addWidget(panel)
        splitter.addWidget(graph)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 4)
        splitter.setSizes([240, 960])
        page = GraphPage(signals, panel, graph, splitter)
        self._wire_page(page)
        return page

    def _wire_page(self, page: GraphPage) -> None:
        """Connect one page to the window. Handlers read the page on screen through the properties above, so
        nothing here binds a method of a particular page except where the page owns the signal."""
        graph = page.graph
        graph.samples_toggled.connect(self._samples_toggled)
        page.signals.changed.connect(lambda: self._signals_changed(page))
        # A selection change redraws the graph but must never rebuild the panel.
        page.signals.selection_changed.connect(lambda: self._signals_changed(page))
        page.panel.add_requested.connect(self._open_signal_browser)
        graph.next_step_requested.connect(self._next_step)
        page.panel.focus_changed.connect(graph.set_focus_ref)
        graph.remove_requested.connect(self._remove_selected_signals)
        graph.clear_requested.connect(page.signals.clear)
        graph.range_changed.connect(page.panel.set_range)
        graph.signal_dropped.connect(self._plot_refs)
        graph.messages_dropped.connect(self._plot_messages)
        graph.cursor_moved.connect(self._cursor_moved)
        graph.cursors_changed.connect(self._update_signal_values)
        graph.measuring_changed.connect(self._measuring_changed)
        graph.lane_menu_requested.connect(self._show_lane_menu)
        graph.addAction(self.add_marker_action)
        graph.marker_add_requested.connect(lambda *args: self.marker_control.add_at(*args))
        graph.marker_moved.connect(lambda *args: self.marker_control.moved(*args))
        graph.marker_move_refused.connect(lambda *args: self.marker_control.refused(*args))
        graph.marker_menu_requested.connect(lambda *args: self.marker_control.show_menu(*args))
        control = getattr(self, "marker_control", None)
        if control is not None:
            graph.set_markers(control._marks())
        if getattr(self, "dbcs", None) is not None and hasattr(self, "logs"):
            graph.set_next_step(self._next_step_name())

    def _samples_toggled(self, shown: bool) -> None:
        from can_toolbox.ui.settings_dialog import SHOW_SAMPLES_KEY

        self._settings.setValue(SHOW_SAMPLES_KEY, shown)
        for page in self.pages.pages:
            page.graph.set_show_samples(shown)

    def _page_shown(self, previous, page: GraphPage) -> None:
        """Another Graphics tab came to the front: it takes over the time range, the cursors and the markers."""
        from can_toolbox.ui.settings_dialog import fit_limit_s

        graph = page.graph
        graph.set_time_bounds(self.duration(), fit_limit_s(self._settings))
        if previous is not None:
            old = previous.graph
            graph.set_x_range(*old.x_range())
            first_shown = old.cursor_mode() in ("one", "two")
            if (graph.cursor_mode() in ("one", "two")) != first_shown:
                # Not set_cursor_visible: showing a cursor there would centre it and move the trace.
                graph.blockSignals(True)
                graph.set_cursor_visible(0, first_shown)
                graph.blockSignals(False)
            graph.restore_cursors(*old.cursor_time, old.measuring)
            self._cursor_moved(graph.cursor_time[0])
            self.cursor1_action.blockSignals(True)
            self.cursor1_action.setChecked(first_shown)
            self.cursor1_action.blockSignals(False)
        control = getattr(self, "marker_control", None)
        if control is not None:
            graph.set_markers(control._marks())
        page.stale = False
        self._refresh_graph()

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
        left, bottom = Qt.DockWidgetArea.LeftDockWidgetArea, Qt.DockWidgetArea.BottomDockWidgetArea
        self.trace_dock = self._dock("Trace", self.trace_panel, bottom, "traceDock")
        # What the session is made of sits in a left column, beside the trace rather than over it.
        self.logs_dock = self._dock("Logs", self.logs_panel, left, "logsDock")
        self.dbc_dock = self._dock("DBC Files", self.dbc_panel, left, "dbcDock")
        self.splitDockWidget(self.logs_dock, self.dbc_dock, Qt.Orientation.Vertical)
        self.markers_dock = self._dock("Markers", self.markers_panel, bottom, "markersDock")
        # Statistics: the messages of the log, and the channels with their estimated bus load.
        self.statistics_tabs = QTabWidget()
        self.statistics_tabs.addTab(self.statistics, "")
        self.statistics_tabs.addTab(self.channel_panel, "")
        self._binder.bind(lambda text: self.statistics_tabs.setTabText(0, text), "Messages")
        self._binder.bind(lambda text: self.statistics_tabs.setTabText(1, text), "Channels")
        self.statistics_dock = self._dock("Statistics", self.statistics_tabs,
                                          Qt.DockWidgetArea.BottomDockWidgetArea, "statisticsDock")
        self.info_dock = self._dock("Log Info", self.info, Qt.DockWidgetArea.BottomDockWidgetArea, "logInfoDock")
        # One tab group right of the trace; hidden until asked for.
        self.splitDockWidget(self.trace_dock, self.statistics_dock, Qt.Orientation.Horizontal)
        self.tabifyDockWidget(self.statistics_dock, self.info_dock)
        self.tabifyDockWidget(self.info_dock, self.markers_dock)
        self.panel_docks = (self.statistics_dock, self.info_dock, self.markers_dock)
        for dock in self.panel_docks:
            dock.hide()
        # The docks a small window collapses (see _apply_compact).
        self.side_docks = (self.logs_dock, self.dbc_dock, *self.panel_docks)
        for dock in self.side_docks:
            dock.toggleViewAction().triggered.connect(partial(self._dock_chosen, dock.objectName()))
        self._apply_default_dock_sizes()
        self._titles_timer = QTimer(self)
        self._titles_timer.setSingleShot(True)
        self._titles_timer.timeout.connect(self._sync_dock_titles)
        self.tabifiedDockWidgetActivated.connect(lambda _dock: self._queue_dock_titles())
        for dock in self.findChildren(QDockWidget):
            dock.topLevelChanged.connect(lambda _floating: self._queue_dock_titles())
            dock.visibilityChanged.connect(lambda _shown: self._queue_dock_titles())
        self._sync_dock_titles()

    def _queue_dock_titles(self) -> None:
        # Never inside the signal: Qt is still moving the dock, and changing its title bar re-enters that code.
        self._titles_timer.start(0)

    def _sync_dock_titles(self) -> None:
        """A tabbed dock has its name on the tab: hide its title bar so the name shows once."""
        if QApplication.mouseButtons() != Qt.MouseButton.NoButton:
            self._titles_timer.start(100)  # a dock is being dragged: wait for the drop
            return
        for dock in self.findChildren(QDockWidget):
            tabbed = not dock.isFloating() and any(not other.isHidden() for other in self.tabifiedDockWidgets(dock))
            bar = dock.titleBarWidget()
            if tabbed and bar is None:
                dock.setTitleBarWidget(QWidget(dock))
            elif not tabbed and bar is not None:
                dock.setTitleBarWidget(None)
                bar.deleteLater()

    def _apply_default_dock_sizes(self) -> None:
        """Graphics keeps the centre; Logs and DBC Files are a narrow column, the trace is wide.

        Dock sizes only stick once the window has a size of its own, so this runs
        again from :meth:`showEvent` unless a saved layout was restored.
        """
        # resizeDocks accepts docks of one area at a time.
        self.resizeDocks([self.logs_dock], [LEFT_COLUMN_WIDTH], Qt.Orientation.Horizontal)
        self.resizeDocks([self.trace_dock, self.statistics_dock], [760, 340], Qt.Orientation.Horizontal)
        self.resizeDocks([self.trace_dock], [320], Qt.Orientation.Vertical)

    def _dock_chosen(self, name: str, _shown: bool = False) -> None:
        """The user showed or hid a side dock: it is theirs now, widening must not undo that."""
        self._auto_hidden.discard(name)

    def _apply_compact(self, width: int) -> None:
        """A narrow window collapses the side docks; widening it again brings back the ones it collapsed.

        Only crossing the threshold acts, so a dock opened by hand in a small window stays.
        """
        compact = width < COLLAPSE_WIDTH
        if compact == self._compact:
            return
        self._compact = compact
        if compact:
            for dock in self.side_docks:
                if not dock.isHidden() and not dock.isFloating():
                    self._auto_hidden.add(dock.objectName())
                    dock.hide()
        else:
            for dock in self.side_docks:
                if dock.objectName() in self._auto_hidden:
                    dock.show()
            self._auto_hidden.clear()

    def _build_status_bar(self) -> None:
        self.status_label = QLabel()
        self.status_label.setObjectName("runStatus")
        self.file_label = QLabel()
        self.file_label.setObjectName("hintLabel")
        self.file_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.merge_label = QLabel()
        self.merge_label.setObjectName("warningLabel")
        self.merge_label.hide()
        # IDs the assigned DBCs do not describe; a click filters the trace to them.
        self._undescribed: list[int] = []
        self.undescribed_button = QPushButton()
        self.undescribed_button.setObjectName("linkButton")
        self.undescribed_button.setFlat(True)
        self.undescribed_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.undescribed_button.hide()
        self.undescribed_button.clicked.connect(self._show_undescribed)
        # DBC files and logs the workspace names that are not there; a click offers to locate them.
        self.missing_button = QPushButton()
        self.missing_button.setObjectName("missingButton")
        self.missing_button.setFlat(True)
        self.missing_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.missing_button.hide()
        self.missing_button.clicked.connect(self.resolve_missing_files)
        # After an export: the folder it wrote to.
        self.export_folder: Path | None = None
        self.open_folder_button = self._binder.widget(QPushButton, "Open folder")
        self.open_folder_button.setObjectName("linkButton")
        self.open_folder_button.setFlat(True)
        self.open_folder_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_folder_button.hide()
        self.open_folder_button.clicked.connect(self._open_export_folder)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setTextVisible(False)
        self.progress.setMaximumWidth(220)
        self.progress.hide()
        self.cancel_button = self._binder.widget(QPushButton, "Cancel")
        self.cancel_button.hide()
        bar = self.statusBar()
        bar.addWidget(self.status_label, 1)
        bar.addPermanentWidget(self.undescribed_button)
        bar.addPermanentWidget(self.missing_button)
        bar.addPermanentWidget(self.merge_label)
        bar.addPermanentWidget(self.open_folder_button)
        bar.addPermanentWidget(self.file_label)
        bar.addPermanentWidget(self.progress)
        bar.addPermanentWidget(self.cancel_button)

    def _build_toolbar(self) -> None:
        """The daily steps, left to right: open, define, plot, export, measure."""
        bar = QToolBar(self)
        bar.setObjectName("mainToolBar")
        self._binder.bind(bar.setWindowTitle, "Main Toolbar")
        bar.setMovable(False)
        bar.setIconSize(QSize(16, 16))
        bar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        for action in (self.open_action, self.add_dbc_action, self.signal_browser_action, self.export_action):
            bar.addAction(action)
        bar.addSeparator()
        # One button: Start, or Stop while a measurement runs.
        self.measure_button = QToolButton()
        self.measure_button.setDefaultAction(self.start_action)
        self.measure_button.setToolButtonStyle(bar.toolButtonStyle())
        self.measure_button.setIconSize(bar.iconSize())
        bar.addWidget(self.measure_button)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, bar)
        self.main_toolbar = bar

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if getattr(self, "_laid_out", False):
            self._apply_compact(event.size().width())
        bar = getattr(self, "main_toolbar", None)
        if bar is not None:
            style = (Qt.ToolButtonStyle.ToolButtonIconOnly if event.size().width() < TOOLBAR_TEXT_WIDTH
                     else Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            bar.setToolButtonStyle(style)
            self.measure_button.setToolButtonStyle(style)

    def _update_search_help(self) -> None:
        """The names the search field suggests and the status link for IDs without a DBC."""
        view = self.view
        if view is None or self.is_online():
            self._undescribed = []
            if view is None:
                self.filters.set_words([])
        else:
            from can_toolbox.canlog.search import search_words

            self.filters.set_words(search_words(view.database))
            # With no DBC at all every ID would count.
            self._undescribed = view.undescribed_keys() if self.dbc_assignments else []
        self._label_undescribed()

    def _label_undescribed(self) -> None:
        keys = self._undescribed
        self.undescribed_button.setVisible(bool(keys))
        if keys:
            from can_toolbox.canlog.view import format_key

            self.undescribed_button.setText(self._tr("{count} IDs without a DBC", count=len(keys)))
            self.undescribed_button.setToolTip(", ".join(format_key(key) for key in keys[:20])
                                               + (" …" if len(keys) > 20 else ""))

    def _show_undescribed(self) -> None:
        from can_toolbox.canlog.view import format_key

        self._search_frames(" ".join(format_key(key) for key in self._undescribed))

    def _search_frames(self, text: str) -> None:
        """Filter the trace by the frame query ``text``."""
        self.filters.set_query(text)

    def _filter_message(self, index, hide: bool) -> None:
        """Show only, or hide, the message of the frame under ``index``."""
        from can_toolbox.canlog.table import FLAG_EXTENDED
        from can_toolbox.canlog.view import format_key

        position = self.model.frame_position(index)
        if position is None:
            return
        row = self.model.frame_row(position)
        frames = self.view.frames
        key = int(frames.arbitration_id[row]) | (0x80000000 if int(frames.flags[row]) & FLAG_EXTENDED else 0)
        term = format_key(key)
        if hide:
            applied = "" if self.filters.filter_regex() else self.filters.frame_text().strip()
            self._search_frames(f"{applied} !{term}".strip())
        else:
            self._search_frames(term)

    def _next_step_name(self) -> str:
        return "open_log" if self.view is None else "add_dbc" if not self.dbc_assignments else "add_signals"

    def _update_next_step(self) -> None:
        """The empty graph offers the one thing to do next."""
        step = self._next_step_name()
        for page in self.pages.pages:
            page.graph.set_next_step(step)

    def _next_step(self, step: str) -> None:
        if step == "open_log":
            self._choose_log()
        elif step == "add_dbc":
            self._add_dbc_dialog(0)
        else:
            self._open_signal_browser()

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
        self.file_menu.addAction(self.add_dbc_action)
        self.file_menu.addSeparator()
        for action in (self.new_workspace_action, self.open_workspace_action):
            self.file_menu.addAction(action)
        self.recent_workspaces_menu = QMenu(self.file_menu)
        self._binder.bind(self.recent_workspaces_menu.setTitle, "Recent Workspaces")
        self.file_menu.addMenu(self.recent_workspaces_menu)
        self._fill_recent_workspaces()
        self.file_menu.addAction(self.save_workspace_action)
        self.file_menu.addSeparator()
        self.file_menu.addAction(self.quit_action)

        self.view_menu = self.menuBar().addMenu("")
        self._binder.bind(self.view_menu.setTitle, "View")
        for dock, key in ((self.trace_dock, "Trace"), (self.logs_dock, "Logs"),
                          (self.markers_dock, "Markers"), (self.dbc_dock, "DBC Files"),
                          (self.statistics_dock, "Statistics"), (self.info_dock, "Log Info")):
            action = dock.toggleViewAction()
            self._binder.bind(action.setText, key)
            self.view_menu.addAction(action)
        self.view_menu.addAction(self.signal_browser_action)
        self.view_menu.addAction(self.new_graphics_action)
        self.view_menu.addAction(self.detail_action)
        self.view_menu.addSeparator()
        for action in (self.expand_all_action, self.collapse_all_action, self.find_action,
                       self.find_next_action, self.find_previous_action):
            self.view_menu.addAction(action)
        self.view_menu.addSeparator()
        self.view_menu.addAction(self.cursor_mode_one_action)
        self.view_menu.addAction(self.cursor_mode_two_action)
        self.view_menu.addAction(self.default_all_y_action)
        self.view_menu.addAction(self.go_to_time_action)
        self.view_menu.addSeparator()
        for action in (self.new_marker_action, self.add_marker_action, self.next_marker_action,
                       self.previous_marker_action):
            self.view_menu.addAction(action)
        self.view_menu.addSeparator()
        self._build_display_menu()
        self.view_menu.addMenu(self.display_menu)

        self.measurement_menu = self.menuBar().addMenu("")
        self._binder.bind(self.measurement_menu.setTitle, "Measurement")
        from PySide6.QtGui import QActionGroup

        self.measurement_menu.addAction(self.start_action)
        self.measurement_menu.addAction(self.stop_action)
        self.measurement_menu.addSeparator()
        merge_group = QActionGroup(self)
        for action in (self.merge_date_time_action, self.merge_timestamp_action):
            merge_group.addAction(action)
            self.measurement_menu.addAction(action)
        self.measurement_menu.addSeparator()
        self.measurement_menu.addAction(self.add_logs_action)
        self.measurement_menu.addAction(self.add_folder_action)
        self.measurement_menu.addSeparator()
        self.measurement_menu.addAction(self.bitrates_action)
        self.measurement_menu.addSeparator()
        self.measurement_menu.addAction(self.hardware_action)

        # The viewer owns the export actions; the shell appends its own tools (DBC Compare…) to this menu.
        self.tools_menu = self.menuBar().addMenu("")
        self._binder.bind(self.tools_menu.setTitle, "Tools")
        self.tools_menu.addAction(self.export_action)
        self.tools_menu.addAction(self.export_selection_action)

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
            self._binder.bind(add_menu_heading(self.display_menu).setText, title)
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
        self.pinned_panel.model.set_display(display)
        self._refresh_detail()
        for (field, value), action in self._display_actions.items():
            action.setChecked(getattr(display, field) == value)

    def _build_extra_menus(self) -> None:
        """Hook: menus the application shell appends after File and View."""

    def _update_extra_language(self) -> None:
        """Hook: retranslate what the application shell owns."""

    def _wire_events(self) -> None:
        self.open_action.triggered.connect(self._choose_log)
        self.reload_action.triggered.connect(self._reload_shown)
        self.dbc_action.triggered.connect(self.show_dbc_panel)
        self.add_dbc_action.triggered.connect(lambda: self._add_dbc_dialog(0))
        self.dbcs.changed.connect(self._dbcs_changed)
        self.export_action.triggered.connect(self._export)
        self.export_selection_action.triggered.connect(self.export_selection)
        self.trace.copy_requested.connect(self.copy_trace_selection)
        self.trace.signal_activated.connect(self._plot_trace_signal)
        self.new_workspace_action.triggered.connect(self.new_workspace)
        self.open_workspace_action.triggered.connect(self._choose_workspace)
        self.save_workspace_action.triggered.connect(self._save_workspace_as)
        self.quit_action.triggered.connect(self.close)
        self.bitrates_action.triggered.connect(self.edit_bitrates)
        self.hardware_action.triggered.connect(self.edit_hardware)
        self.cancel_button.clicked.connect(self._cancel_load)
        self.filters.filter_changed.connect(self._apply_filter)
        self.filters.mode_changed.connect(self._apply_filter)
        self.filters.time_mode_changed.connect(self._apply_time_mode)
        self.filters.find_requested.connect(self._find)
        self.expand_all_action.triggered.connect(lambda: self.expand_trace(True))
        self.collapse_all_action.triggered.connect(lambda: self.expand_trace(False))
        self.find_action.triggered.connect(self._focus_search)
        self.find_next_action.triggered.connect(lambda: self._find(True))
        self.find_previous_action.triggered.connect(lambda: self._find(False))
        self.logs.view_changed.connect(self._show_current_view)
        self.logs.view_changing.connect(self._remember_graph_state)
        self.add_logs_action.triggered.connect(self._choose_added_logs)
        self.start_action.triggered.connect(self.start_measurement)
        self.stop_action.triggered.connect(self.stop_measurement)
        self.filters.follow_toggled.connect(self._follow_toggled)
        self.trace.verticalScrollBar().valueChanged.connect(self._trace_scrolled)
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
        self.logs_panel.close_requested.connect(self.close_logs)
        self.dbc_panel.add_requested.connect(self._add_dbc_dialog)
        self.dbc_panel.remove_requested.connect(self.remove_dbcs)
        self.dbc_panel.assign_requested.connect(self.assign_dbcs)
        self.dbc_panel.files_dropped.connect(self.add_dbcs)
        self.dbc_panel.locate_requested.connect(self._locate_dbc_dialog)
        self.logs_panel.locate_requested.connect(self._locate_dialog)
        self.trace.customContextMenuRequested.connect(self._show_trace_menu)
        self.trace.selectionModel().currentRowChanged.connect(self._trace_moved)
        self.detail_action.setChecked(not self.detail_panel.isHidden())
        self.detail_action.toggled.connect(self.set_detail_visible)
        self.trace.selectionModel().currentRowChanged.connect(lambda *_: self._refresh_detail())
        self.model.dataChanged.connect(lambda *_: self._refresh_detail())
        self.model.modelReset.connect(self._refresh_detail)
        self.model.layoutChanged.connect(lambda *_: self._refresh_detail())
        self.statistics_dock.visibilityChanged.connect(lambda _visible: self._refresh_statistics())
        self.statistics_tabs.currentChanged.connect(lambda _index: self._refresh_channel_statistics())
        self.channel_panel.bitrates_button.clicked.connect(self.edit_bitrates)
        self.channel_statistics.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.channel_statistics.customContextMenuRequested.connect(self._show_channel_menu)
        self.signal_browser.plot_requested.connect(self.plot_signal)
        self.signal_browser.add_selected.connect(self._plot_selected)
        self.signal_browser_action.triggered.connect(self._open_signal_browser)
        self.pages.current_changed.connect(self._page_shown)
        self.new_graphics_action.triggered.connect(lambda: self.pages.add())
        self.pages.add_button.setDefaultAction(self.new_graphics_action)
        self.fit_action.triggered.connect(lambda: self.graph.fit())
        self.fit_x_action.triggered.connect(lambda: self.graph.fit_x())
        self.fit_y_action.triggered.connect(lambda: self.graph.fit_y())
        self.default_all_y_action.triggered.connect(lambda: self.signals.default_all_y())
        self.zoom_in_action.triggered.connect(lambda: self.graph.zoom(ZOOM_STEP))
        self.zoom_out_action.triggered.connect(lambda: self.graph.zoom(1 / ZOOM_STEP))
        self.cursor1_action.toggled.connect(lambda shown: self.graph.set_cursor_visible(0, shown))
        self.cursor2_action.toggled.connect(lambda shown: self.graph.set_measuring(shown))
        self.cursor_mode_one_action.triggered.connect(lambda: self.set_cursor_mode("one"))
        self.cursor_mode_two_action.triggered.connect(lambda: self.set_cursor_mode("two"))
        self.go_to_time_action.triggered.connect(self._choose_go_to_time)
        self._wire_markers()
        self._wire_pins()
        self.statistics_action.triggered.connect(lambda: self.open_panel(self.statistics_dock))
        self.info_action.triggered.connect(lambda: self.open_panel(self.info_dock))
        self.signal_search_action.triggered.connect(self._open_signal_search)
        theme_manager.changed.connect(self._theme_changed)  # a bound method: dropped with the window

    def _wire_markers(self) -> None:
        control, panel = self.marker_control, self.markers_panel
        self.new_marker_action.triggered.connect(lambda: control.new_dialog())
        self.add_marker_action.triggered.connect(control.add_at_cursor)
        self.next_marker_action.triggered.connect(lambda: control.step(True))
        self.previous_marker_action.triggered.connect(lambda: control.step(False))
        panel.go_to_requested.connect(control.go_to)
        panel.edit_requested.connect(control.edit_dialog)
        panel.delete_requested.connect(control.delete)
        panel.visible_requested.connect(control.set_visible)
        panel.measure_requested.connect(control.measure)
        panel.new_requested.connect(lambda: control.new_dialog())
        panel.delete_all_requested.connect(control.delete_all)
        panel.show_all_requested.connect(control.show_all)

    def _wire_pins(self) -> None:
        panel = self.pinned_panel
        panel.jump_requested.connect(self.jump_to_pinned)
        panel.unpin_requested.connect(self.unpin)
        panel.unpin_all_requested.connect(self.unpin_all)
        self.trace.reference_clear_requested.connect(self.clear_reference)
        panel.trace.reference_clear_requested.connect(self.clear_reference)

    # -- the reference frame -------------------------------------------------------

    def set_reference_at(self, index) -> None:
        """Make the frame of a trace row the reference: Time can read Δt to it, Data shows what changed."""
        from can_toolbox.canlog.events import event_key

        if self.view is None or not index.isValid():
            return
        position = self.model.frame_position(index)
        if position is None or not self.model.is_present(position):
            return
        self.reference = event_key(self.view, self.model.frame_row(position))
        self._refresh_reference()

    def clear_reference(self) -> None:
        if self.reference is not None:
            self.reference = None
            self._refresh_reference()

    def _refresh_reference(self, restoring: bool = False) -> None:
        """Find the reference frame in the view on screen. Without it Δt is unavailable, and times go back to relative."""
        from can_toolbox.canlog.events import find_event

        view = self.view
        row = find_event(view, self.reference) if view is not None and self.reference is not None else None
        self.model.set_reference(row)
        self.pinned_panel.model.set_reference(row)
        self.filters.set_reference_available(row is not None)
        # While a workspace loads, the frame may sit in a log that is not read yet: judge it once all are.
        waiting = self._pending_workspace is not None and not restoring
        if view is not None and row is None and not waiting and self.filters.time_mode() == "reference":
            self.filters.restore_display_modes(self.filters.mode(), "relative")
            self._apply_time_mode()
            message = "The reference frame is not in this view; times are relative again."
            self._add_session_note("[!] " + self._tr(message))  # the status line is soon replaced by the load status
            self._set_status(message)

    # -- pinned events -------------------------------------------------------------

    def pin_selection(self) -> None:
        """Pin the frames selected in the trace (a signal row stands for its frame)."""
        from can_toolbox.canlog.events import event_key

        if self.view is None:
            return
        rows = self.model.frame_rows_at(self.trace.selected_rows())
        added = 0
        for row in rows.tolist():
            key = event_key(self.view, row)
            if key in self.pins:
                continue
            if len(self.pins) >= MAX_PINS:
                self._set_status("At most {limit} events can be pinned.", limit=MAX_PINS)
                break
            self.pins.append(key)
            added += 1
        if added:
            self._refresh_pins()

    def unpin_selection(self) -> None:
        """Unpin the selected trace frames that are pinned."""
        if self.view is None:
            return
        self.unpin(self._pinned_in(self.model.frame_rows_at(self.trace.selected_rows())))

    def _pinned_in(self, frames) -> list[int]:
        """Numbers of the pins that name one of ``frames`` (rows of the frame table).

        Looks each pin up instead of keying every frame, so a selection of millions costs the pins only.
        """
        from can_toolbox.canlog.events import find_event

        selected = set(frames.tolist())
        return [number for number, pin in enumerate(self.pins) if find_event(self.view, pin) in selected]

    def unpin(self, numbers) -> None:
        drop = set(numbers)
        if drop:
            self.pins = [pin for number, pin in enumerate(self.pins) if number not in drop]
            self._refresh_pins()

    def unpin_all(self) -> None:
        self.unpin(range(len(self.pins)))

    def _refresh_pins(self) -> None:
        """Find every pin in the view on screen and list the ones it holds; the panel hides when none is pinned."""
        from can_toolbox.canlog.events import find_event

        view = self.view
        if view is None or not self.pins:
            self.pinned_panel.set_pins(None, [], len(self.pins))
            return
        resolved = []
        for number, pin in enumerate(self.pins):
            row = find_event(view, pin)
            if row is not None:
                resolved.append((number, row))
        self.pinned_panel.set_pins(view, resolved, len(self.pins) - len(resolved))
        self._sync_pinned_trace()

    def _sync_pinned_trace(self) -> None:
        """The strip is a second trace: it shows the columns, display and times the trace shows."""
        panel = self.pinned_panel
        for column in range(len(COLUMNS)):
            panel.trace.setColumnHidden(column, self.trace.isColumnHidden(column))
            panel.trace.setColumnWidth(column, self.trace.columnWidth(column))
        model = panel.model
        model.source_names = self.model.source_names
        model.headers = self.model.headers
        model.set_time_digits(self.model.time_digits)
        model.set_display(self.model.display)
        model.set_time_mode(self.model.time_mode)
        model.set_reference(self.model.reference_row)

    def jump_to_pinned(self, row: int) -> None:
        """A pinned frame was chosen: cursor 1 and the graph go there, and the trace selects it if it shows it."""
        import numpy as np

        view = self.view
        if view is None:
            return
        time_ns = int(view.frames.time_ns[row])
        seconds = (time_ns - view.origin_ns) / 1e9
        if not self.cursor1_action.isChecked():
            self.cursor1_action.setChecked(True)
        self.graph.go_to(seconds)
        self._cursor_moved(seconds)
        self._update_signal_values()
        if self.filters.mode() != "chronological":
            return
        position = int(np.searchsorted(view.row_times, time_ns, side="left"))
        while position < len(view.rows) and int(view.row_times[position]) == time_ns:
            if int(view.rows[position]) == row:
                index = self.model.top_index(self.sort_control.trace_position(position))
                self._syncing_trace = True
                try:
                    self.trace.setCurrentIndex(index)
                    self.trace.scrollTo(index, QAbstractItemView.ScrollHint.PositionAtCenter)
                finally:
                    self._syncing_trace = False
                return
            position += 1
        self._set_status("The pinned frame is hidden by the trace filter.")

    @property
    def markers(self) -> MarkerSet:
        """The markers on the graph: the user's and the ones read from the log."""
        return self.marker_control.markers

    def markers_changed(self) -> None:
        """The marker set changed: the trace shows the visible ones as rows in chronological mode."""
        if self.view is not None and self.filters.mode() == "chronological" and self.sort_control.sort.natural:
            self.model.set_markers(self.markers.visible())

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
        if state is None:
            return None
        if state.source is None:
            state.signal_source(self.effective_bitrates(state.view))
        return state.source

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
        self._label_undescribed()
        self.model.headers = [tr(column) for column in COLUMNS]
        self.model.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, len(COLUMNS) - 1)
        self.pinned_panel.model.headers = self.model.headers
        self.pinned_panel.model.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, len(COLUMNS) - 1)
        self.pinned_panel.update_language()
        self.detail_panel.update_language()
        self.statistics.setHorizontalHeaderLabels([tr(column) for column in STATISTICS_COLUMNS])
        self.channel_panel.update_language(tr)
        self._channels_dirty = True
        self._refresh_channel_statistics()
        self._update_file_label()
        for page in self.pages.pages:
            page.graph.set_languages()
            page.panel.update_language()
        self.pages.retitle()
        self.signal_browser.update_language()
        self.markers_panel.update_language()
        self.dbc_panel.update_language()
        self.marker_control.set_markers(self.marker_control.markers)
        key, parameters = self._status
        self._set_status(key, **parameters)
        self._update_extra_language()

    # -- state ---------------------------------------------------------------------

    def is_busy(self) -> bool:
        return bool((self.worker and self.worker.isRunning()) or self.is_online())

    def is_online(self) -> bool:
        """True while an online measurement (a live capture) runs."""
        return self._online is not None and self._online.running

    def _blocked_online(self) -> bool:
        """Say so and return True when a measurement runs: what changes the open logs waits for Stop."""
        if self.is_online():
            self._set_status("Stop the measurement first.")
            return True
        return False

    def start_measurement(self) -> None:
        """Measurement → Start Measurement (F9): read the configured CAN interfaces and show the frames as they come."""
        if self._online is None:
            from can_toolbox.ui.logview.measurement_control import OnlineMeasurement

            self._online = OnlineMeasurement(self)
        self._online.start()

    def stop_measurement(self) -> None:
        """Measurement → Stop Measurement (Esc, Shift+F9): finish the capture file and open it as a log."""
        if self.is_online():
            self._online.stop()

    def _online_started(self, state) -> None:
        self.logs.set_live(state)
        self.filters.follow_button.blockSignals(True)
        self.filters.follow_button.setChecked(True)
        self.filters.follow_button.blockSignals(False)
        self.filters.follow_button.setVisible(True)
        self.busy_changed.emit(True)
        self._set_controls_enabled()

    def _online_stopped(self) -> None:
        self.logs.set_live(None)
        self.filters.follow_button.setVisible(False)
        self.busy_changed.emit(self.is_busy())
        self._set_controls_enabled()

    def scroll_trace_to_end(self) -> None:
        self.trace.scrollToBottom()

    def _follow_toggled(self, on: bool) -> None:
        if self.is_online():
            self._online.follow = on
            if on:
                self.scroll_trace_to_end()

    def _trace_scrolled(self, *_args) -> None:
        """The user moved the scroll bar: leave Follow, or take it up again at the bottom."""
        if not self.is_online():
            return
        bar = self.trace.verticalScrollBar()
        QTimer.singleShot(0, lambda: self._set_follow(bar.value() >= bar.maximum()))

    def _set_follow(self, on: bool) -> None:
        if self.is_online() and self._online.follow != on:
            self._online.follow = on
            self.filters.follow_button.blockSignals(True)
            self.filters.follow_button.setChecked(on)
            self.filters.follow_button.blockSignals(False)

    def stop_workers(self) -> None:
        self._cancel_dbc_load()
        if self.is_online():
            self._online.stop(open_log=False)
        for worker in (self.worker, self.stats_worker, self.channel_worker, self.warm_worker, self.cleanup_worker,
                       self.decode_worker, self.expand_worker, self.condition.worker, self.sort_control.worker, self.dbc_worker,
                       *self._retired):
            if worker and worker.isRunning():
                worker.cancelled.set()
                worker.wait(5000)

    def wait_for_workers(self, timeout_ms: int = 5000) -> None:
        for worker in (self.worker, self.stats_worker, self.channel_worker, self.warm_worker, self.cleanup_worker,
                       self.decode_worker, self.expand_worker, self.condition.worker, self.sort_control.worker, self.dbc_worker,
                       *self._retired):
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
        self._refresh_missing_button()

    def _missing_files(self):
        """The DBC files and logs this window names that are not files (from its own state, not the workspace file)."""
        from can_toolbox.canlog.missing import MissingFile

        items = [MissingFile("dbc", path, int(channel)) for path, channel in self.dbc_assignments
                 if not Path(path).is_file()]
        return items + [MissingFile("log", item.path) for item in self.logs.missing if item.reason == "not_found"]

    def _refresh_missing_button(self) -> None:
        items = self._missing_files()
        self.missing_button.setVisible(bool(items))
        self.missing_button.setText(self._tr("Missing files: {count}", count=len(items)))
        paths = os.linesep.join(item.path for item in items)
        self.missing_button.setToolTip(self._tr("Click to locate the files this workspace needs.") + os.linesep + paths)

    def _ask_missing_files(self, items, *, opening: bool):
        """The dialog for files that are not there: the replacements chosen (an empty list to go on without),
        or ``None`` to stop. The tests replace this."""
        if os.environ.get(MISSING_PROMPT_ENV, "1") == "0":
            return []
        dialog = MissingFilesDialog(self, items, self._binder, opening=opening)
        try:
            dialog.exec()
            choice, replacements = dialog.choice, dialog.replacements()
        finally:
            dialog.deleteLater()
        if choice == "cancel":
            return None
        return replacements if choice == "open" else []

    def resolve_missing_files(self) -> None:
        """Offer to locate the DBC files and logs that are missing now and apply the answer to the open window."""
        items = self._missing_files()
        if not items or self.is_busy():
            return
        replacements = self._ask_missing_files(items, opening=False)
        if not replacements:
            return
        dbc_changed = False
        located: list[tuple[MissingSource, str]] = []
        for replacement in replacements:
            item = replacement.item
            if item.kind == "dbc":
                if replacement.path is None:
                    self.dbcs.remove([(item.path, item.channel)])
                else:
                    self.dbcs.replace((item.path, item.channel), replacement.path)
                dbc_changed = True
            elif replacement.path is None:
                self.logs.forget_missing([item.path])
            elif (missing := self.logs.find_missing(item.path)) is not None:
                located.append((missing, replacement.path))
        if dbc_changed:
            self.apply_databases()
        if located:
            self.locate_sources(located)
        self._update_file_label()

    def _set_controls_enabled(self) -> None:
        loaded = self.view is not None
        working = bool(self.worker and self.worker.isRunning())
        online = self.is_online()
        busy = working or online
        self.open_action.setEnabled(not busy)
        self.reload_action.setEnabled(not busy and bool(self.log_path) and Path(self.log_path).is_file())
        self.dbc_action.setEnabled(not working)
        self.dbc_panel.set_editable(not working)
        self.bitrates_action.setEnabled(loaded and not busy)
        self.export_action.setEnabled(loaded and not busy)
        self.export_selection_action.setEnabled(loaded and not busy)
        self.new_workspace_action.setEnabled(not busy)
        self.open_workspace_action.setEnabled(not busy)
        self.save_workspace_action.setEnabled(loaded and not busy)
        # While a measurement runs the search, the signal list and the graph stay usable: they act on the capture.
        self.filters.set_controls_enabled(loaded and not working)
        self.signal_browser.set_controls_enabled(loaded and not working)
        for action in self.graph_actions:
            action.setEnabled(loaded and not working)
        self.signal_panel.setEnabled(loaded and not working)
        for action in (self.statistics_action, self.info_action, self.signal_search_action,
                       self.go_to_time_action, self.default_all_y_action):
            action.setEnabled(loaded and not working)
        self.start_action.setEnabled(not busy)
        self.stop_action.setEnabled(online)
        self.add_dbc_action.setEnabled(not working)
        self.signal_browser_action.setEnabled(not working)
        self._update_search_help()
        self.recent_menu.setEnabled(not busy and bool(self.recent_logs()))
        self.recent_workspaces_menu.setEnabled(not busy and bool(self._recent_workspaces.paths()))
        measure = self.stop_action if online else self.start_action
        if self.measure_button.defaultAction() is not measure:
            self.measure_button.removeAction(self.measure_button.defaultAction())
            self.measure_button.setDefaultAction(measure)
        for action in (self.hardware_action, self.add_logs_action, self.add_folder_action, self.merge_date_time_action,
                       self.merge_timestamp_action, self.expand_all_action, self.collapse_all_action):
            action.setEnabled(not online)

    # -- recent logs ---------------------------------------------------------------

    def recent_logs(self) -> list[str]:
        """The last logs that were opened, newest first; missing files are dropped."""
        return self._recent_logs.paths()

    def _remember_log(self, path: str) -> None:
        self._recent_logs.remember(path)
        self._fill_recent_menu()

    def _fill_recent_menu(self) -> None:
        self._recent_logs.fill(self.recent_menu, self.open_log)

    def _fill_recent_workspaces(self) -> None:
        self._recent_workspaces.fill(self.recent_workspaces_menu,
                                     lambda path: self.open_workspace(Path(path)))

    def _remember_workspace(self, path: Path) -> None:
        self._recent_workspaces.remember(str(path))
        self._fill_recent_workspaces()

    @property
    def dbc_assignments(self) -> list[tuple[str, int]]:
        """The DBC files and their channels, in priority order; the one place that holds them is :attr:`dbcs`."""
        return list(self.dbcs.assignments)

    @dbc_assignments.setter
    def dbc_assignments(self, value) -> None:
        self.dbcs.set(value)

    def _dbcs_changed(self) -> None:
        """Every change of the DBC list is stored; applying it to the open logs stays an explicit step."""
        self._save_assignments()
        self._update_file_label()
        self._update_next_step()

    def add_dbcs(self, paths, channel: int = 0) -> None:
        """Assign DBC files to a channel (0: all) and decode the open logs with them."""
        paths = [str(path) for path in paths]
        refused = self.dbcs.add(paths, channel)
        if refused:
            self._set_status("{name} is already assigned to {channel}.", name=Path(refused[0]).name,
                             channel=self._channel_name(channel))
        if len(refused) < len(paths):
            self.apply_databases()

    def remove_dbcs(self, items) -> None:
        self.dbcs.remove(items)
        self.apply_databases()

    def assign_dbc(self, item, channel: int) -> None:
        self.assign_dbcs([item], channel)

    def assign_dbcs(self, items, channel: int) -> None:
        """Move DBC files to a channel; the open logs are decoded again once, not per file."""
        moved = False
        for item in items:
            if self.dbcs.assign(item, channel):
                moved = True
            elif tuple(item) in self.dbcs.assignments and int(item[1]) != channel:
                self._set_status("{name} is already assigned to {channel}.", name=Path(item[0]).name,
                                 channel=self._channel_name(channel))
        if moved:
            self.apply_databases()

    def locate_dbc(self, item, new_path: str) -> None:
        if self.dbcs.replace(item, new_path):
            self.apply_databases()
        elif tuple(item) in self.dbcs.assignments:
            self._set_status("{name} is already assigned to {channel}.", name=Path(new_path).name,
                             channel=self._channel_name(int(item[1])))

    def _channel_name(self, channel: int) -> str:
        return self._tr("All channels") if not channel else f"CAN {channel}"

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
        # Stored with the state: a window closed while small must not start a wide session without them.
        stored = str(self._settings.value(AUTO_COLLAPSED_KEY, "", type=str))
        self._auto_hidden = set(stored.split()) if self._restored_layout else set()
        self._sync_dock_titles()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._laid_out:
            self._laid_out = True
            if not self._restored_layout:
                self._apply_default_dock_sizes()
            self._apply_compact(self.width())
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
        self._settings.setValue(AUTO_COLLAPSED_KEY, " ".join(sorted(self._auto_hidden)))

    def open_panel(self, dock: QDockWidget) -> QDockWidget:
        """Show a panel where it lives and bring its tab to the front."""
        dock.show()
        dock.raise_()
        if dock.isFloating():
            dock.activateWindow()
        return dock

    def _show_log_notes(self) -> None:
        """A log with warnings brings Log Info up on its own: without taking the front from another tab, and not
        into a window too narrow for it."""
        if self.info_dock.isHidden() and not self._compact:
            self.info_dock.show()

    def _open_signal_search(self) -> None:
        self._open_signal_browser()
        self.signal_browser.search_input.setFocus()

    def _show_trace_menu(self, point) -> None:
        index = self.trace.indexAt(point)
        menu = QMenu(self)
        tr = self._tr
        marker = self.model.marker_at(index)
        pin_action = unpin_action = reference_action = clear_reference_action = None
        if self.view is not None and index.isValid() and marker is None:
            from can_toolbox.canlog.events import event_key

            frames = self.model.frame_rows_at(self.trace.selected_rows())
            # More frames than pins can exist always include an unpinned one: no need to key them all.
            pinned = set(self.pins)
            if any(event_key(self.view, row) not in pinned for row in frames[:MAX_PINS + 1].tolist()):
                pin_action = menu.addAction(tr("Pin"))
            if self.pins and self._pinned_in(frames):
                unpin_action = menu.addAction(tr("Unpin"))
            if pin_action or unpin_action:
                menu.addSeparator()
            reference_action = menu.addAction(tr("Set as Reference"))
            reference_action.setEnabled(frames.size > 0)
            if self.reference is not None:
                clear_reference_action = menu.addAction(tr("Clear Reference"))
            menu.addSeparator()
        edit_marker_action = menu.addAction(tr("Edit Marker…")) if marker is not None else None
        if edit_marker_action is not None:
            edit_marker_action.setEnabled(not marker.locked)
            menu.addSeparator()
        plot_signal_action = None
        if index.isValid() and marker is None and self.source is not None and self.model.locate(index)[1] >= 0:
            plot_signal_action = menu.addAction(tr("Plot this signal"))
        plot_action = menu.addAction(tr("Plot signals of this message"))
        cursor_action = menu.addAction(tr("Set cursor here"))
        only_action = menu.addAction(tr("Show only this message"))
        hide_action = menu.addAction(tr("Hide this message"))
        message_row = False
        if self.view is not None and index.isValid() and marker is None:
            from can_toolbox.canlog.table import FLAG_ERROR

            position = self.model.frame_position(index)
            message_row = position is not None and not int(
                self.view.frames.flags[self.model.frame_row(position)]) & FLAG_ERROR
        only_action.setEnabled(message_row)
        hide_action.setEnabled(message_row)
        plot_action.setEnabled(index.isValid() and self.source is not None and marker is None)
        cursor_action.setEnabled(index.isValid())
        menu.addSeparator()
        # Ctrl+C is the trace's own key: a window-wide shortcut would also take it from the text fields.
        copy_action = menu.addAction(tr("Copy") + "\tCtrl+C")
        export_rows_action = menu.addAction(tr("Export Selection…"))
        selected = bool(self.trace.selectionModel().hasSelection())
        copy_action.setEnabled(selected)
        export_rows_action.setEnabled(selected and not self.is_busy())
        menu.addSeparator()
        menu.addAction(self.expand_all_action)
        menu.addAction(self.collapse_all_action)
        menu.addSeparator()
        menu.addMenu(self.display_menu)
        menu.addAction(self.detail_action)
        menu.addSeparator()
        for action in (self.statistics_action, self.info_action, self.signal_search_action):
            menu.addAction(action)
        chosen = menu.exec(self.trace.viewport().mapToGlobal(point))
        if chosen is not None and chosen is reference_action:
            self.set_reference_at(index)
        elif chosen is not None and chosen is clear_reference_action:
            self.clear_reference()
        elif chosen is not None and chosen is pin_action:
            self.pin_selection()
        elif chosen is not None and chosen is unpin_action:
            self.unpin_selection()
        elif chosen is edit_marker_action and chosen is not None:
            self.marker_control.edit_dialog(marker.id)
        elif chosen is not None and chosen is plot_signal_action:
            self._plot_trace_signal(index)
        elif chosen is plot_action:
            self._plot_message(index)
        elif chosen is not None and chosen in (only_action, hide_action):
            self._filter_message(index, hide=chosen is hide_action)
        elif chosen is cursor_action:
            self.cursor_to_frame(index)
        elif chosen is copy_action:
            self.copy_trace_selection()
        elif chosen is export_rows_action:
            self.export_selection()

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
        """Expand or collapse every filtered frame.

        Expanding counts the signals of every frame on a worker (one decode per kind of frame, not per
        frame), so a long trace neither freezes the window nor asks first; the rows on screen decode as
        they are drawn. Collapse All, a new filter or another Expand All cancels a count in progress.
        """
        if self.view is None:
            return
        self._cancel_expand()
        if not expanded:
            self.model.collapse_all()
            self._show_current_row()
            return
        from can_toolbox.canlog.database import signal_counts

        view, rows = self.view, self.model.rows
        if rows is None:
            return
        self._set_status("Expanding {count} rows…", count=f"{len(rows):,}")
        worker = Task(lambda task: signal_counts(view.frames, rows, view.database, task.cancelled.is_set))
        worker.succeeded.connect(lambda counts: self._on_expanded(worker, view, rows, counts))
        worker.failed.connect(lambda message: self._on_expand_failed(worker, message))
        self.expand_worker = worker
        worker.start()

    def _cancel_expand(self) -> None:
        """Stop a count in progress; the thread is kept alive until it ends."""
        old = self.expand_worker
        self.expand_worker = None
        if old is not None and old.isRunning():
            old.cancelled.set()
            self._retired.append(old)
            old.finished.connect(lambda: self._retired.remove(old) if old in self._retired else None)

    def _on_expanded(self, worker, view, rows, counts) -> None:
        # A new filter, reload or Collapse All happened meanwhile: the counts belong to rows no longer shown.
        # Fixed mode keeps its positions (one per message) while the cursor moves other frames under them.
        if worker is not self.expand_worker or self.view is not view or self.model.rows is None:
            return
        if self.model.rows is not rows and not (self._fixed is not None and len(self.model.rows) == len(rows)):
            return
        self._finish_expand(worker)
        self.model.expand_all(counts, rows)
        self._set_status("Expanded {count} signal rows.", count=f"{int(counts.sum()):,}")
        self._show_current_row()

    def _on_expand_failed(self, worker, message: str) -> None:
        if worker is not self.expand_worker:
            return
        self._finish_expand(worker)
        self._set_status("Cannot expand: {error}", error=message)

    def _finish_expand(self, worker) -> None:
        """The count is over; the thread may still be leaving run(), so it is kept until it has finished."""
        self.expand_worker = None
        if worker.isRunning():
            self._retired.append(worker)
            worker.finished.connect(lambda: self._retired.remove(worker) if worker in self._retired else None)

    # -- the Detail view ------------------------------------------------------------

    def set_detail_visible(self, visible: bool) -> None:
        """Show or hide the Detail view under the trace; the choice is remembered."""
        self.detail_panel.setVisible(visible)
        self.detail_action.setChecked(visible)
        self._settings.setValue(DETAIL_VISIBLE_KEY, visible)
        if visible:
            if self.trace_splitter.sizes()[2] < 80:
                total = sum(self.trace_splitter.sizes())
                sizes = self.trace_splitter.sizes()
                sizes[2] = max(160, total // 3)
                sizes[1] = max(total - sizes[0] - sizes[2], 80)
                self.trace_splitter.setSizes(sizes)
            self._refresh_detail()

    def _refresh_detail(self) -> None:
        """Show what the current trace row stands for: a frame with its signals, a marker, or nothing."""
        panel = self.detail_panel
        if panel.isHidden():
            return
        index = self.trace.currentIndex()
        view = self.view
        if view is None or self.model.rows is None or not index.isValid():
            panel.clear()
            return
        marker = self.model.marker_at(index)
        if marker is not None:
            start = view.frames.start_time
            panel.show_marker(marker, self.marker_control.seconds_of(marker.time_ns),
                              start + marker.time_ns / 1e9 if start > 0 else None)
            return
        position = self.model.frame_position(index)
        if position is None or not self.model.is_present(position):
            panel.clear()  # fixed position: that message has not appeared at the cursor yet
            return
        from can_toolbox.canlog.detail import describe_frame

        detail = describe_frame(view, self.model.frame_row(position))
        names = self.model.source_names
        panel.show_frame(detail, names[detail.source] if 0 <= detail.source < len(names) else "", self.model.display)

    def _show_current_row(self) -> None:
        # The selection stays on its row; the rows around it moved, so bring it back into view.
        current = self.trace.currentIndex()
        if current.isValid():
            self.trace.scrollTo(current, QAbstractItemView.ScrollHint.PositionAtCenter)

    def _plot_trace_signal(self, index) -> None:
        """Plot the one signal of a signal row (double-click, or its right-click menu)."""
        position, child = self.model.locate(index)
        signals = self.model.signals_at(position)
        if 0 <= child < len(signals):
            self._plot_message(index, only=signals[child].name)

    def _plot_message(self, index, only: str | None = None) -> None:
        """Plot every signal of the message under the cursor, as CANoe's trace does."""
        from can_toolbox.canlog.decode import frame_keys
        from can_toolbox.canlog.refs import SignalRef

        if self.source is None or not index.isValid():
            return
        position = self.model.frame_position(index)
        if position is None:
            return
        row = self.model.frame_row(position)
        frames = self.view.frames
        key = int(frame_keys(frames.take([row]))[0])
        channel = int(frames.channel[row])
        for entry in self.source.catalog():
            if entry.key == key and entry.channel == channel:
                for name in entry.signals if only is None else (only,):
                    # One signal asked for by name: say why if it is not added.
                    self.plot_signal(SignalRef(channel, key, entry.message, name).follow(), quiet=only is None)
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
        if self._blocked_online():
            return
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
        """Read a log, or rebuild its view from what is in memory when only its offset changed."""
        if not path:
            return
        if self.is_busy():
            self._queue.append(str(Path(path)))
            return
        self.open_folder_button.hide()
        self.log_path = str(Path(path))
        self._loading_locate = self.log_path in self._locating
        self._settings.setValue(SETTINGS_PREFIX + "last_log", self.log_path)
        self._remember_log(self.log_path)
        self._update_file_label()
        assignments = self._assignments()
        self._loading_dbcs = list(self.dbc_assignments)
        log_path = Path(self.log_path)
        offset_ns = self._source_offset(self.log_path)
        self._loading_offset = offset_ns
        known = self.logs.find(self.log_path)
        if self.log_path in self._rebuild_paths and known is not None:
            # Shift the frames in memory again, do not read the file.
            log = known.log
            work = lambda task: rebuild_view(log, assignments, task, offset_ns=offset_ns)  # noqa: E731
            status = "Applying the offset to {name}…"
        else:
            work = lambda task: load_view(log_path, assignments, task, offset_ns=offset_ns)  # noqa: E731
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

    def _source_offset(self, path: str) -> int:
        """Offset of a log: a change just asked for, the open source's, or the one a workspace being opened
        gives it."""
        key = str(Path(path))
        known = self.logs.find(path)
        if known is not None:
            return self._requested_offset.get(key, known.offset_ns)
        located = self._locating.get(key)
        if located is not None:
            return located.source.offset_ns
        pending = self._pending_workspace
        for source in pending.sources if pending is not None else ():
            if str(Path(source.path)) == key:
                return source.offset_ns
        return 0

    def bus_channels(self, view=None) -> list[int]:
        """The channels (as shown) of the frames of ``view`` (default: on screen), 0 ("no channel") included."""
        view = self.view if view is None else view
        if view is None:
            return []
        if hasattr(view, "channel_bits"):  # a live capture: counted as the frames arrive
            return sorted(view.channel_bits)
        import numpy as np

        return np.unique(view.frames.channel).tolist()

    def effective_bitrates(self, view=None) -> dict[int, Bitrate]:
        """The bitrate of every channel of ``view`` (default: on screen) that has one: the user's, else the DBC's."""
        view = self.view if view is None else view
        if view is None:
            return {}
        resolved = resolve_bitrates(self.bus_channels(view), self.bitrates, view.database.bitrates)
        if self.is_online() and view is self._online.view:
            resolved.update(self._online.bitrates)  # the interface runs at what the hardware configuration says
        return resolved

    def edit_bitrates(self) -> None:
        """Measurement → Bitrates…: ask for the bus bitrate of every channel on screen."""
        if self.view is None or self.is_busy():
            return
        from can_toolbox.ui.logview.bitrate_dialog import BitrateDialog

        channels = self.bus_channels()
        declared = resolve_bitrates(channels, {}, self.view.database.bitrates)
        dialog = BitrateDialog(self, self._binder, channels, self.bitrates, declared)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            chosen = dialog.bitrates()
        finally:
            dialog.deleteLater()
        self.set_bitrates(chosen)

    def hardware_config(self):
        """The CAN interface channels a live capture reads (empty when none is set up or the stored text cannot be
        read; :meth:`hardware_problem` says which)."""
        return self._stored_hardware()[0]

    def hardware_problem(self) -> str:
        """Why the stored hardware configuration cannot be used, or an empty string."""
        return self._stored_hardware()[1]

    def _stored_hardware(self):
        from can_toolbox.canlog.live import HardwareConfig

        text = str(self._settings.value("live/hardware", "") or "")
        if not text:
            return HardwareConfig(), ""
        try:
            return HardwareConfig.from_json(text), ""
        except ValueError as exc:
            return HardwareConfig(), str(exc)

    def capture_folder(self) -> str:
        """Where capture files are written (``live/capture_dir``; Documents/CAN Toolbox/Captures by default)."""
        stored = str(self._settings.value("live/capture_dir", "") or "")
        if stored:
            return stored
        from PySide6.QtCore import QStandardPaths

        documents = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        return str(Path(documents) / "CAN Toolbox" / "Captures")

    def set_hardware(self, config, capture_dir: str) -> None:
        self._settings.setValue("live/hardware", config.to_json())
        self._settings.setValue("live/capture_dir", capture_dir)

    def edit_hardware(self) -> None:
        """Measurement → Hardware Configuration…: which interface channel feeds which CAN n of a capture."""
        from can_toolbox.canlog.live import virtual_bus_enabled
        from can_toolbox.ui.logview.hardware_dialog import HardwareDialog

        problem = self.hardware_problem()
        notice = (self._binder.tr("The stored hardware configuration cannot be used ({reason}); OK replaces it.")
                  .format(reason=problem) if problem else "")
        dialog = HardwareDialog(self, self._binder, self.hardware_config(), self.capture_folder(),
                                allow_virtual=virtual_bus_enabled(), notice=notice)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            self.set_hardware(dialog.config(), dialog.capture_dir())
        finally:
            dialog.deleteLater()

    def set_bitrates(self, bitrates: dict[int, Bitrate]) -> None:
        """Replace the bitrates typed by the user (channels not on screen keep theirs)."""
        shown = set(self.bus_channels())
        kept = {channel: bitrate for channel, bitrate in self.bitrates.items() if channel not in shown}
        new = {**kept, **bitrates}
        if new != self.bitrates:
            self.bitrates = new
            self._bitrates_changed()

    def _bitrates_changed(self) -> None:
        """What depends on the bitrates is shown again with the new ones: the statistics and the bus-load lanes."""
        from can_toolbox.canlog.refs import BUS_KEY

        self._channels_dirty = True
        self._refresh_channel_statistics()
        for state in self.logs.states():
            source = state.source
            if source is None:
                continue
            bitrates = self.effective_bitrates(state.view)
            if source.bitrates != bitrates:
                source.bitrates = bitrates
                source.bitrate_generation += 1
                # Only the bus series depend on them; every decoded signal stays.
                for ref in [ref for ref in state.series if ref.key == BUS_KEY]:
                    del state.series[ref]
        if self.view is not None:
            lost = [entry.ref for entry in self.signals.entries()
                    if entry.ref.key == BUS_KEY and not self._in_log(entry.ref)]
            self._reset_signals()
            if lost:
                self._set_status("No bitrate for CAN {channel}: its bus load is not drawn",
                                 channel=lost[0].channel)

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
        if self._blocked_online():
            return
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
            self._show_log_notes()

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
        if self._blocked_online():
            return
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

    def _discard_dropped_locate(self) -> bool:
        """True when the read that just ended was a Locate whose missing log was removed meanwhile."""
        if not self._loading_locate or self.log_path in self._locating:
            return False
        self._loading_locate = False
        self._requested_offset.pop(self.log_path, None)
        self._add_also.discard(self.log_path)
        self._set_status("Removed {name}", name=Path(self.log_path).name)
        return True

    def _on_loaded(self, loaded) -> None:
        if self._discard_dropped_locate():
            return
        view = loaded.view
        if self.logs.current is not None:
            # The window binds what is on screen again below; it keeps its zoom and
            # cursors whether it or another log was (re)loaded.
            self._remember_graph_state()
        if self._loading_dbcs != self.dbc_assignments:
            # The DBCs changed while this log was read: give it the current set.
            from can_toolbox.canlog.database import LogDatabase

            view.set_database(LogDatabase.load(self._assignments()))
        offset_ns = self._loading_offset
        self._requested_offset.pop(self.log_path, None)
        also = self.log_path in self._add_also
        self._add_also.discard(self.log_path)
        located = self._locating.pop(self.log_path, None)
        # A located log keeps what the workspace stored: enabled beside the others, or off when it was off.
        enabled = None if located is None else bool(located.source.enabled)
        entry = self.logs.add(self.log_path, loaded, offset_ns=offset_ns, exclusive=not also,
                              enabled=enabled)
        if located is not None:
            self._relocated(located, self.log_path)
        # A reload of the log already shown changes no current state, so bind again here.
        self._show_current_view()
        if entry.enabled and self.logs.merging:
            self._queue_build()
        if not self._queue:
            self._finish_pending_workspace()
        if view.log.warnings or view.database.errors:
            self._show_log_notes()

    def _relocated(self, missing: MissingSource, path: str) -> None:
        """A missing log was read from ``path``: it is no longer missing, and pins and the reference follow it."""
        old = str(Path(missing.path))
        self.logs.forget_missing([old])
        self.logs.replace_in_order(old, path)
        self.pins = [dataclasses.replace(key, source=path) if str(Path(key.source)) == old else key
                     for key in self.pins]
        if self.reference is not None and str(Path(self.reference.source)) == old:
            self.reference = dataclasses.replace(self.reference, source=path)
        self._refresh_pins()
        self._refresh_reference()
        self._set_status("Located {name}", name=Path(path).name)

    def locate_source(self, missing: MissingSource, path: str) -> bool:
        """Read ``path`` in place of a log of the workspace that is missing, with the offset and enabled state the
        workspace stored. False (with the reason in the status) when it cannot be used."""
        return self.locate_sources([(missing, path)]) == 1

    def locate_sources(self, pairs: list[tuple[MissingSource, str]]) -> int:
        """Locate several missing logs with one read. Each usable path is read in place of its missing log; the
        others leave the reason in the status. Returns how many paths were accepted."""
        from can_toolbox.canlog.reader import SUPPORTED_SUFFIXES

        if self.is_busy():
            self._set_status("Wait for the running task to finish.")
            return 0
        keys: list[str] = []
        for missing, path in pairs:
            key = str(Path(path))
            if not Path(path).is_file():
                self._set_status("Not found: {paths}", paths=key)
            elif Path(path).suffix.lower() not in SUPPORTED_SUFFIXES:
                self._set_status("Unsupported log format: {name}", name=Path(path).name)
            elif self.logs.find(key) is not None or key in self._locating:
                self._set_status("{name} is already open.", name=Path(path).name)
            else:
                self._locating[key] = missing
                keys.append(key)
        if keys:
            self.open_logs(keys)
        return len(keys)

    def _locate_dialog(self, missing: MissingSource) -> None:
        from PySide6.QtWidgets import QFileDialog

        start = str(Path(missing.path).parent) if Path(missing.path).parent.is_dir() else ""
        path, _ = QFileDialog.getOpenFileName(self, self._tr("Locate {name}", name=missing.name), start, LOG_FILTER)
        if path:
            self.locate_source(missing, path)

    def _finish_pending_workspace(self) -> None:
        """The last log of a workspace being opened was read (or failed): restore everything else."""
        if self._pending_workspace is None:
            return
        workspace, self._pending_workspace = self._pending_workspace, None
        path, self._pending_workspace_path = self._pending_workspace_path, None
        self._apply_workspace(workspace)
        self._workspace_path = path
        self._update_title()
        self._mark_clean()
        if self._pending_replaced:
            self._pending_replaced = False
            self._saved_workspace = None  # replaced paths are a change: Save writes them
        if not self.logs.entries and self.logs.missing:
            gone = all(item.reason == "not_found" for item in self.logs.missing)
            self._set_status("Workspace opened; logs not found: {paths}" if gone
                             else "Workspace opened; logs not open: {paths}",
                             paths=", ".join(item.path for item in self.logs.missing))

    def _show_current_view(self) -> None:
        """Bind the trace, the graph and the panels to what is on screen: one log, or the merged logs."""
        view = self.view
        self._update_next_step()
        if view is None:
            self._loaded_summary = {}
            self.sort_control.request(None, ())
            self.model.set_rows(None, None)
            self.channel_statistics.setRowCount(0)
            self.signal_browser.populate([])
            self._refresh_graph()
            self.marker_control.refresh_view()
            self._refresh_pins()
            self._refresh_reference()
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
        self.marker_control.refresh_view()
        self._loaded_summary = {"count": f"{len(view.frames):,}", "duration": f"{self.duration():.3f}"}
        self._populate_channels()
        self._stats_dirty = True
        self._channels_dirty = True
        self.condition.view_changed()
        self._apply_filter()
        self._show_info()
        self._reset_signals()
        self._update_file_label()
        self._update_merge_notice()
        # Last, so what they report (a reference that is gone) is not overwritten by the load status.
        self._refresh_pins()
        self._refresh_reference()
        self._refresh_detail()
        self._update_search_help()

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
        from can_toolbox.ui.settings_dialog import cursor_width, fit_limit_s, line_width, time_digits

        for page in self.pages.pages:
            page.graph.set_line_width(line_width(self._settings))
            page.graph.set_cursor_width(cursor_width(self._settings))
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

    def _show_lane_menu(self, owner, point) -> None:
        """A right click in a lane: the Y range commands of that lane."""
        if self.is_busy():
            return
        menu = QMenu(self)
        menu.setTitle(self._binder.tr("Y Range"))
        build_y_range_menu(menu, owner, self.signals, self.graph, self._binder, self)
        menu.addSeparator()
        menu.addAction(self.graph.clear_action)
        self._exec_lane_menu(menu, point)
        menu.deleteLater()

    def _exec_lane_menu(self, menu: QMenu, point) -> None:
        """Run the lane menu (its actions act on their own); the tests replace this."""
        menu.exec(point)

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
        if self._discard_dropped_locate():
            self.logs_panel.refresh()
            return
        located = self._locating.pop(self.log_path, None)
        if located is not None:
            # Still missing; the error belongs to the file just chosen, not to the stored path.
            error = f"{Path(self.log_path).name}: {message}"
            self.logs.add_missing(dataclasses.replace(located, error=error))
        pending = self._pending_workspace
        if pending is not None:
            # A log of a workspace that cannot be read is a missing log: the workspace still opens.
            key = str(Path(self.log_path))
            stored = next((source for source in pending.sources if str(Path(source.path)) == key), None)
            if stored is not None:
                self.logs.add_missing(MissingSource(stored, "unreadable", message))
                self._add_session_note(
                    f"[!] {self._tr('Could not read {path}: {error}', path=self.log_path, error=message)}")
        else:
            self._pending_workspace_path = None
        # An offset that was asked for but not applied: the Logs panel shows what the log really has.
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
            self._finish_pending_workspace()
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
        self._requested_offset.clear()
        self._add_also.clear()
        self._locating.clear()
        self._rebuild_paths.clear()
        self._batch_paths.clear()
        self._batch_failed = []
        self._batch_status = None
        self._build_pending = False
        if self._pending_workspace is not None:
            self.logs.set_missing([])  # the half-opened workspace is dropped, its missing logs with it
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

        if self.is_online():
            self.filters.populate_channels([channel for channel in self.bus_channels() if channel])
            self.model.source_names = []
            self.filters.populate_sources([])
            return
        self.filters.populate_channels([channel for channel in np.unique(self.view.frames.channel) if channel])
        # Source indexes are those of the view's measurement: every open log in a merged view, but only
        # the one log in a view built from a single log.
        measurement = getattr(self.view.log, "measurement", None)
        if measurement is not None:
            paths = [str(source.path) for source in measurement.sources]
        else:
            paths = [entry.path for entry in self.logs.entries]
        names = [Path(path).name for path in paths]
        self.model.source_names = names
        members = getattr(self.view.log, "members", ())
        self.filters.populate_sources([(index, names[index], paths[index]) for index in members if index < len(names)])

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
        self.pinned_panel.trace.setColumnHidden(column, not visible)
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
        if self.marker_control.log_marker_count():
            count = self.marker_control.log_marker_count()
            lines.append(f"{self._tr('Markers')}: " + self._tr("{count} from the log", count=count))
        lines += [f"[!] {warning}" for warning in view.log.warnings]
        lines += [f"[!] {text}" for _kind, text in self.merge_notes()]
        lines += [f"[DBC] {error}" for error in view.database.errors]
        lines += [f"[!] {item.path}: {item.note}; " + self._tr("enter it in Measurement → Bitrates…")
                  for item in view.database.bitrates if item.note]
        lines += self._session_notes
        self.info.setPlainText("\n".join(lines))

    def _info_head(self, view, entry) -> list[str]:
        """The lines that open Log Info: the file of one log, or the logs merged into the view."""
        frames = view.frames
        if self.is_online():
            capture = self._online.capture
            return [f"{self._tr('Online measurement')}: {capture.path}",
                    f"{self._tr('Frames')}: {len(frames):,}", f"{self._tr('Memory')}: {frames.nbytes / 1e6:.1f} MB"]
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

    def show_dbc_panel(self) -> None:
        """Show the DBC Files dock and put the focus on its tree."""
        self.dbc_dock.show()
        self.dbc_dock.raise_()
        self.dbc_panel.tree.setFocus()

    def _dbc_start_dir(self) -> str:
        return str(Path(self.dbcs.assignments[-1][0]).parent) if self.dbcs.assignments else ""

    def _add_dbc_dialog(self, channel: int) -> None:
        from PySide6.QtWidgets import QFileDialog

        if self.is_busy() and not self.is_online():
            return
        paths, _ = QFileDialog.getOpenFileNames(self, self._tr("Add DBC files"), self._dbc_start_dir(), "DBC (*.dbc)")
        if paths:
            self.add_dbcs(paths, channel)

    def _locate_dbc_dialog(self, item) -> None:
        from PySide6.QtWidgets import QFileDialog

        if self.is_busy() and not self.is_online():
            return
        parent = Path(item[0]).parent
        path, _ = QFileDialog.getOpenFileName(self, self._tr("Locate {name}", name=Path(item[0]).name),
                                              str(parent) if parent.is_dir() else "", "DBC (*.dbc)")
        if path:
            self.locate_dbc(item, str(Path(path)))

    def apply_databases(self) -> None:
        """Give every open log the current DBC set and redraw what is on screen.

        Parsing a DBC can take seconds, so a set with a file not parsed yet is loaded on a worker thread; a
        newer change supersedes an older one still loading. A set that is already parsed is applied at once.
        """
        # A change always supersedes a load in progress, also when no log is open to show the result.
        self._cancel_dbc_load()
        if not len(self.logs) and not self.is_online():
            return
        from can_toolbox.canlog.database import LogDatabase, is_parsed

        assignments = self._assignments()
        if all(is_parsed(assignment.path) for assignment in assignments):
            self._use_database(LogDatabase.load(assignments))
            return
        generation = self._dbc_generation
        worker = Task(lambda _task: LogDatabase.load(assignments))
        worker.succeeded.connect(lambda database: self._on_dbc_loaded(worker, generation, database))
        worker.failed.connect(lambda message: self._on_dbc_failed(worker, generation, message))
        self.dbc_worker = worker
        self._status_before_dbc = self._status
        self._set_status(_LOADING_DBC)
        worker.start()

    def _use_database(self, database) -> None:
        # One database for every open log; a DBC scoped to a channel still
        # decodes only that channel.
        self.logs.set_database(database)
        self._stats_dirty = True
        self._channels_dirty = True
        self.condition.view_changed()
        self._apply_filter()
        self._show_info()
        self._reset_signals()

    def _on_dbc_loaded(self, worker, generation: int, database) -> None:
        if self._closing or worker is not self.dbc_worker or generation != self._dbc_generation:
            return  # a newer DBC change has been made since; its result wins
        self._release_dbc_worker(worker)
        self._restore_dbc_status()
        if not len(self.logs) and not self.is_online():
            return
        self._use_database(database)

    def _on_dbc_failed(self, worker, generation: int, message: str) -> None:
        if self._closing or worker is not self.dbc_worker or generation != self._dbc_generation:
            return
        self._release_dbc_worker(worker)
        self._set_status("Cannot load the DBC files: {error}", error=message)

    def _cancel_dbc_load(self) -> None:
        """Supersede a DBC load in progress; its thread is kept until it ends."""
        self._dbc_generation += 1
        old, self.dbc_worker = self.dbc_worker, None
        if old is not None and old.isRunning():
            old.cancelled.set()
            self._keep_until_finished(old)
        self._restore_dbc_status()

    def _restore_dbc_status(self) -> None:
        """Replace "Loading the DBC files…" by what the status said before the load started."""
        if self._status[0] == _LOADING_DBC:
            key, parameters = self._status_before_dbc
            self._set_status(key, **parameters)

    def _release_dbc_worker(self, worker) -> None:
        self.dbc_worker = None
        if worker.isRunning():
            self._keep_until_finished(worker)

    def _keep_until_finished(self, worker) -> None:
        self._retired.append(worker)
        worker.finished.connect(lambda: self._retired.remove(worker) if worker in self._retired else None)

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
            selection=selection,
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
        self.open_folder_button.hide()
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
        if result.files:
            self.export_folder = result.files[0].parent
            self.open_folder_button.show()
        self._set_status("Exported {count} frames to {count_files} file(s).",
                         count=f"{result.frames:,}", count_files=len(result.files))
        lines = [*self._engine_log, *(f"[!] {warning}" for warning in result.warnings)]
        if lines:
            self.info.appendPlainText("\n".join(str(line) for line in lines))

    def _open_export_folder(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        if self.export_folder is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.export_folder)))

    # -- open logs -----------------------------------------------------------------

    def reload_log(self, entry) -> None:
        """Read one log from disk again; the others keep what they hold."""
        if self._blocked_online():
            return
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

    def _cancel_locates(self, missing: list[MissingSource]) -> None:
        """Removing a missing log wins over a Locate of it that has not finished: nothing may bring it back."""
        stored = {str(Path(item.path)) for item in missing}
        for key, item in list(self._locating.items()):
            if str(Path(item.path)) not in stored:
                continue
            del self._locating[key]  # a read of it that is already running notices this when it ends
            if key in self._queue:
                self._queue.remove(key)

    def close_logs(self, entries) -> None:
        """Close logs; the newest of the rest becomes active, or nothing is shown. Missing logs are forgotten."""
        if self._blocked_online():
            return
        entries = list(entries)
        gone = [item for item in entries if isinstance(item, MissingSource)]
        self._cancel_locates(gone)
        self.logs.forget_missing([item.path for item in gone])
        self.logs.close([item for item in entries if not isinstance(item, MissingSource)])
        if self.logs.current is None:
            self._cancel_dbc_load()  # with no log open there is nothing for a pending DBC load to decode
            self._show_current_view()
        elif self.logs.merging:
            self._request_build()
        self._update_file_label()

    # -- workspace -----------------------------------------------------------------

    def _update_title(self) -> None:
        """``CAN Toolbox | <name>`` while a workspace file is open, the application name alone otherwise."""
        from can_toolbox.canlog.workspace import SUFFIX

        path = self._workspace_path
        self.setWindowTitle("CAN Toolbox" if path is None else f"CAN Toolbox | {path.name.removesuffix(SUFFIX)}")

    def _ordered_sources(self):
        """The open logs and the missing ones, in the order the workspace listed them (new logs last)."""
        from can_toolbox.canlog.workspace import SourceEntry

        sources = [SourceEntry(path=entry.path, enabled=entry.enabled, offset_ns=entry.offset_ns)
                   for entry in self.logs]
        sources += [item.source for item in self.logs.missing if self.logs.find(item.path) is None]
        return tuple(sorted(sources, key=lambda source: self.logs.rank(source.path)))

    @staticmethod
    def _graphics_page(page):
        from can_toolbox.canlog.workspace import GraphicsPage

        drawn = set(page.signals.visible_entries())
        return GraphicsPage(
            name=page.name,
            signals=tuple(_plotted(entry, drawn) for entry in page.signals.root),
            groups=tuple(
                SignalGroup(group.name, tuple(_plotted(entry, drawn) for entry in group.entries), group.expanded,
                            group.layout, group.y_range)
                for group in page.signals.groups
            ),
            plot_mode=page.panel.plot_mode,
        )

    def current_workspace(self):
        from can_toolbox.canlog.workspace import Workspace

        return Workspace(
            sources=self._ordered_sources(),
            merge_mode=self.logs.merge_mode,
            bitrates=tuple(sorted(self.bitrates.items())),
            dbcs=tuple(self.dbc_assignments),
            filter=self.filters.frame_text(),
            channel=self.filters.channel(),
            direction=self.filters.direction(),
            errors=self.filters.errors(),
            mode=self.filters.mode(),
            time=self.filters.time_mode(),
            graphics=tuple(self._graphics_page(page) for page in self.pages.pages),
            active_graphics=self.pages.pages.index(self.pages.current),
            cursors=tuple(self.graph.cursor_time),
            measure=self.graph.measuring,
            display=self.model.display,
            filter_regex=self.filters.filter_regex(),
            condition=self.condition.text,
            markers=MarkerSet(self.markers.user(), self.markers.start_time),
            pins=tuple(self.pins),
            reference=self.reference,
        )

    @staticmethod
    def _comparable(workspace):
        """A workspace without its cursors and active tab: moving a cursor or changing tab is not a change to save."""
        return dataclasses.replace(workspace, cursors=(0.0, 0.0), measure=False, active_graphics=0)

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
        self.sort_control.reset()
        self.pages.reset()
        self.signals.clear()
        self.signal_panel.set_plot_mode(False, [])
        self.logs.clear()
        self.logs.merge_mode = "date_time"
        self._requested_offset.clear()
        self._add_also.clear()
        self._locating.clear()
        self._rebuild_paths.clear()
        self._build_pending = False
        self._deferred_workspace = None
        self._inherited = None
        self.merge_date_time_action.setChecked(True)
        self.dbc_assignments = []
        self.bitrates = {}
        self.filters.restore_display_modes("fixed", "relative")
        self._set_display(TraceDisplay())
        self.filters.restore_filters("", 0, "all", True, False)
        self.condition.clear()
        self.graph.restore_cursors(0.0, 0.0, False)
        self.marker_control.clear()
        self.pins = []
        self.reference = None
        self.log_path = ""
        self._session_notes = []
        self.info.clear()
        self._update_file_label()
        self._show_current_view()
        self._workspace_path = None
        self._update_title()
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
        self._update_title()
        self._mark_clean()
        self._remember_workspace(path)
        self._set_status("Workspace saved: {name}", name=path.name)
        return True

    def _choose_workspace(self) -> None:
        from PySide6.QtWidgets import QFileDialog

        start = self._settings.value(SETTINGS_PREFIX + "last_workspace", "", type=str)
        path, _ = QFileDialog.getOpenFileName(self, self._tr("Open Workspace…"), start, WORKSPACE_FILTER)
        if path:
            self.open_workspace(Path(path))

    def open_workspace(self, path: Path) -> None:
        if self._blocked_online():
            return
        from can_toolbox.canlog.missing import apply_replacements, find_missing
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
        replaced = False
        if missing_files := find_missing(workspace):
            answer = self._ask_missing_files(missing_files, opening=True)
            if answer is None:
                return
            if answer:
                workspace = apply_replacements(workspace, answer)
                replaced = True
        self._settings.setValue(SETTINGS_PREFIX + "last_workspace", str(path))
        self._remember_workspace(path)
        # From here the window no longer matches the file it came from: if this workspace does not
        # open, a later Save must ask where to write instead of overwriting that file.
        self._workspace_path = None
        self._update_title()
        self.sort_control.reset()
        self.dbc_assignments = list(workspace.dbcs)
        self.filters.restore_display_modes(workspace.mode, workspace.time)
        self._set_display(workspace.display)
        present = [source for source in workspace.sources if Path(source.path).is_file()]
        missing = [source for source in workspace.sources if source not in present]
        self._pending_workspace = workspace
        self._pending_workspace_path = path
        self._pending_replaced = replaced
        # Known before the logs load, so a view shown on the way does not drop the Δt mode.
        self.reference = workspace.reference
        self.logs.clear()
        self.logs.source_order = [source.path for source in workspace.sources]
        self.logs.set_missing(MissingSource(source) for source in missing)
        for source in missing:
            self._add_session_note(f"[!] {self._tr('Not found: {paths}', paths=source.path)}")
        if missing:
            self._set_status("Not found: {paths}", paths=", ".join(source.path for source in missing))
        self.logs.merge_mode = workspace.merge_mode
        self.bitrates = dict(workspace.bitrates)
        if present:
            self.open_logs([source.path for source in present])
        else:
            # Nothing to read: the rest of the workspace opens with an empty trace and graph.
            self._update_file_label()
            self._show_current_view()
            self._finish_pending_workspace()

    def _apply_workspace(self, workspace) -> None:
        """Restore trace settings, the signal list and the cursors once the logs are loaded."""
        by_path = {str(Path(entry.path)): entry for entry in self.logs}
        for source in workspace.sources:
            entry = by_path.get(str(Path(source.path)))
            if entry is not None:
                entry.offset_ns = source.offset_ns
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

    def _restore_page(self, page: GraphPage, stored_page, missing: list[str]) -> None:
        signals = page.signals
        signals.clear()

        def restore(plotted, group) -> None:
            # A signal stored on a channel (before 2.9) follows its message like one added now; two channels
            # of one signal become one entry.
            ref = plotted.ref.follow()
            added = signals.add(ref, group, visible=plotted.visible, color_index=plotted.color,
                                y_range=plotted.y_range)
            if added is None and ref is not plotted.ref:
                self._add_session_note(self._tr(
                    "{signal} ({message}) was stored for several channels; it is listed once and follows its "
                    "message.", signal=ref.signal, message=ref.message))
            if not self._in_log(ref) and ref.signal not in missing:
                missing.append(ref.signal)

        for stored in stored_page.groups:
            group = signals.new_group(stored.name)
            group.expanded = stored.expanded
            signals.set_layout(group, stored.layout)
            signals.set_y_range(group, stored.y_range)
            for plotted in stored.signals:
                restore(plotted, group)
        for plotted in stored_page.signals:
            restore(plotted, None)
        if stored_page.plot_mode:
            # The checkboxes mean nothing in plot mode, so hand the panel the
            # rows that were drawn; a rebuild must not be able to lose them.
            drawn = [entry for entry in signals.entries() if entry.visible]
            page.panel.set_plot_mode(True, drawn)
        else:
            page.panel.set_plot_mode(False, [])

    def _restore_view_settings(self, workspace) -> None:
        """The trace settings, signal list and cursors of a workspace, for the view that is on screen."""
        # The search holds one query: a workspace saved with both an ID filter and a condition (version
        # 2.6.1 and older) keeps the condition and says so.
        text = workspace.condition or workspace.filter
        if workspace.condition and workspace.filter:
            self._add_session_note("[!] " + self._tr(
                'Workspace trace filter "{text}" not applied: the search holds one query; '
                'the signal condition is applied.', text=workspace.filter))
        # The ".*" toggle belongs to an ID filter; a condition is never a regular expression.
        self.filters.restore_filters(text, workspace.channel, workspace.direction, workspace.errors,
                                     workspace.filter_regex and not workspace.condition)
        self.condition.restore(workspace.condition)
        self.condition.view_changed()
        self.pins = list(workspace.pins)
        self._refresh_pins()
        self.reference = workspace.reference
        self._refresh_reference(restoring=True)
        self._apply_filter()
        missing: list[str] = []
        first = self.pages.reset()
        # Pages fill while still hidden except the first, which is the one on screen until the active tab is shown.
        pages = [first] + [self.pages.add(activate=False) for _ in workspace.graphics[1:]]
        wanted = pages[workspace.active_graphics]
        if wanted is not first:
            self.pages.set_current(wanted)
        for page, stored_page in zip(pages, workspace.graphics):
            self.pages.rename(page, stored_page.name)
            self._restore_page(page, stored_page, missing)
        self._refresh_graph()
        self.graph.restore_cursors(*workspace.cursors, workspace.measure)
        self.marker_control.restore(workspace.markers)
        self._cursor_moved(workspace.cursors[0])
        if missing:
            self._set_status("Workspace opened; not found in this log: {signals}", signals=", ".join(missing))

    # -- trace ---------------------------------------------------------------------

    def current_filter(self):
        return self.condition.apply_to(self.filters.current_filter())

    def _apply_filter(self, *_args) -> None:
        """Filter the log and list it again: every frame, or one row per message at cursor 1.

        A new filter or mode collapses every expanded row.
        """
        if self.view is None:
            return
        self._cancel_expand()
        self.sort_control.invalidate()
        self.view.apply(self.current_filter())
        if self.is_online():
            self._show_online_trace()
            return
        if self.filters.mode() == "fixed":
            # One row per channel and ID, showing its newest frame at cursor 1, as CANoe's
            # fixed-position trace: a long log costs one row per message, not per frame.
            self._fixed = self.view.fixed_index()
            rows, present = self._fixed.rows_at(self._cursor_ns())
            self.model.set_rows(self.view, rows, present)
            sort_rows, sort_present = rows, present
        else:
            # Every filtered frame, in time order (a sort lists them in its order once it is done, without the
            # marker rows). Nothing here depends on how many there are.
            self._fixed = None
            sort_rows, sort_present = self.view.rows, None
            natural = self.sort_control.sort.natural
            self.model.set_rows(self.view, sort_rows, markers=self.markers.visible() if natural else ())
            self._select_trace_at_cursor()
        self._stats_dirty = True
        self._refresh_statistics()
        self._show_filter_status()
        self.sort_control.request(self.view, sort_rows, sort_present)

    def _show_online_trace(self) -> None:
        """The capture's trace: every frame so far, or the newest frame of each message (no sort, no markers)."""
        view = self.view
        self._fixed = None
        if self.filters.mode() == "fixed":
            self.model.set_rows(view, view.latest_rows()[1])
        else:
            self.model.set_rows(view, view.rows)
            self.scroll_trace_to_end()
        self._stats_dirty = True
        self._refresh_statistics()

    def _show_filter_status(self) -> None:
        shown = self.model.top_count()
        if self._loaded_summary:
            self._set_status("{count} frames, {duration} s  ·  {shown} shown", shown=f"{shown:,}",
                             **self._loaded_summary)
        note = self.condition.status_note()
        if note is not None:
            # The trace shows every frame until the condition is applied: say so.
            self._set_status(note[0], **note[1])

    def _show_sorted_trace(self) -> None:
        """A sort finished: list the trace in its order (fixed position: the slots as they are at cursor 1 now)."""
        if self.view is None:
            return
        self._cancel_expand()
        if self._fixed is not None:
            rows, present = self._fixed.rows_at(self._cursor_ns())
            self.model.set_rows(self.view, *self.sort_control.arrange(rows, present))
        else:
            self.model.set_rows(self.view, *self.sort_control.arrange(self.view.rows))
            self._select_trace_at_cursor()
        self._show_filter_status()

    def _apply_time_mode(self, *_args) -> None:
        mode = self.filters.time_mode()
        self.model.set_time_mode(mode)
        self.pinned_panel.model.set_time_mode(mode)

    def _focus_search(self) -> None:
        self.filters.search_input.setFocus()
        self.filters.search_input.selectAll()

    def _find(self, forward: bool) -> None:
        """Step to the next or previous frame the search matches (the search is a frame query or a condition)."""
        from can_toolbox.canlog.search import parse_search

        if self.view is None or self.model.rows is None:
            return
        text = self.filters.search()
        try:
            search = parse_search(text, regex=self.filters.filter_regex())
            mask = self.condition.find_mask(search.condition) if search.kind == "condition" else None
        except ValueError as error:  # QueryError and ConditionError
            self._set_status("Cannot search: {error}", error=error)
            return
        if search.kind == "none":
            return
        selected = self.trace.currentIndex()
        current = -1
        if selected.isValid():
            current, child = self.model.locate(selected)
            if child == MARKER_ROW:  # from a marker: on to the frame after it, or back to the one before
                current = current - 1 if forward else current
        # Fixed position skips the rows that show no frame at the cursor yet.
        where = self.model.present if self.filters.mode() == "fixed" else None
        if mask is not None:
            position = self.view.find_in_mask(mask, current, forward, rows=self.model.rows, where=where)
        else:
            position = self.view.find(search.query, current, forward, rows=self.model.rows, where=where)
        if position < 0:
            self._set_status("No frame matches {query}.", query=text)
            return
        index = self.model.top_index(position)
        self.trace.setCurrentIndex(index)
        self.trace.scrollTo(index, QAbstractItemView.ScrollHint.PositionAtCenter)

    def _refresh_channel_statistics(self) -> None:
        """Count the channels on a worker when their tab is on screen and what it shows is out of date."""
        if (self.view is None or not self._channels_dirty or not self.statistics_dock.isVisible()
                or self.statistics_tabs.currentWidget() is not self.channel_panel):
            return
        if self.is_online():
            from can_toolbox.canlog.live_signals import live_channel_statistics

            self._channels_dirty = False
            fill_channel_statistics(self.channel_statistics,
                                    live_channel_statistics(self.view, self.effective_bitrates(), self._online.peaks),
                                    self._tr)
            return
        old = self.channel_worker
        if old and old.isRunning():
            old.cancelled.set()
            self._retired.append(old)
            old.finished.connect(lambda: self._retired.remove(old) if old in self._retired else None)
        self._channels_dirty = False
        view, bitrates = self.view, self.effective_bitrates()
        from can_toolbox.canlog.busstats import channel_statistics

        worker = Task(lambda _task: channel_statistics(view, bitrates))
        worker.succeeded.connect(lambda rows: self._show_channel_statistics(worker, rows))
        worker.failed.connect(lambda message: self._channel_statistics_failed(worker, message))
        self.channel_worker = worker
        worker.start()

    def _show_channel_menu(self, point) -> None:
        """Right-click a channel row: draw its bus load in the graph."""
        from can_toolbox.canlog.refs import bus_load_ref

        item = self.channel_statistics.itemAt(point)
        if item is None or self.view is None:
            return
        channel = int(self.channel_statistics.item(item.row(), 0).data(Qt.ItemDataRole.DisplayRole))
        ref = bus_load_ref(channel)
        menu = QMenu(self)
        action = menu.addAction(self._tr("Plot Bus Load"))
        action.setEnabled(self._in_log(ref))
        action.triggered.connect(lambda *_: self.plot_signal(ref))
        self._exec_lane_menu(menu, self.channel_statistics.viewport().mapToGlobal(point))
        menu.deleteLater()

    def _channel_statistics_failed(self, worker, message: str) -> None:
        """The counting failed: no rows of another view are left standing, and the status says why."""
        if worker is self.channel_worker:
            self.channel_statistics.setRowCount(0)
            self._set_status("Cannot count the channels: {error}", error=message)

    def _show_channel_statistics(self, worker, rows) -> None:
        if worker is self.channel_worker:
            fill_channel_statistics(self.channel_statistics, rows, self._tr)

    def _refresh_statistics(self) -> None:
        self._refresh_channel_statistics()
        if self.view is None or not self._stats_dirty or not self.statistics_dock.isVisible():
            return
        if self.is_online():
            # The live view's table is small (one entry per message) and the capture thread-safe only here.
            self._stats_dirty = False
            fill_statistics(self.statistics, self.view.statistics())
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
        if entry.live:
            if self._online is not None and self._online.decode_missing():
                self._refresh_graph()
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
        source = entry.source or entry.signal_source(self.effective_bitrates(entry.view))
        generation = source.bitrate_generation
        self._decoding = set(refs)
        worker = Task(lambda task: decode_series(source, refs, task))
        worker.succeeded.connect(lambda result: self._on_decoded(entry, source, generation, *result))
        worker.failed.connect(lambda message: self._on_decode_failed(entry, source, refs, message))
        worker.finished.connect(self._decode_finished)
        self.decode_worker = worker
        worker.start()

    def _on_decoded(self, entry, source, generation: int, decoded: dict, errors: dict) -> None:
        # A reload or a DBC change replaced the source meanwhile: this result is stale.
        if entry not in self.logs.states() or entry.source is not source:
            return
        if generation != source.bitrate_generation:
            # The bitrates changed while this batch ran: a bus load in it used the old ones. It is asked for again.
            from can_toolbox.canlog.refs import BUS_KEY

            decoded = {ref: series for ref, series in decoded.items() if ref.key != BUS_KEY}
            errors = {ref: error for ref, error in errors.items() if ref.key != BUS_KEY}
        entry.series.update(decoded)
        if errors:
            ref, error = next(iter(errors.items()))
            self._set_status("Cannot decode {signal}: {error}", signal=ref.signal, error=error)
        else:
            self._note_other_channels(decoded.values())
        if entry is self.logs.current:
            self._refresh_graph()

    def _note_other_channels(self, decoded) -> None:
        """Say in the status bar when a signal's message is on several channels: the lowest one is drawn."""
        series = next((item for item in decoded if item is not None and item.other_channels), None)
        if series is not None:
            self._set_status("{message} is on {channels}; showing CAN {channel}. Assign its DBC to one channel "
                             "to choose.", message=series.ref.message,
                             channels=", ".join(f"CAN {number}"
                                                for number in sorted((series.shown_channel, *series.other_channels))),
                             channel=series.shown_channel)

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

    def _signals_changed(self, page: GraphPage | None = None) -> None:
        """A signal list changed: the page on screen redraws, a hidden one only notes that it must."""
        if page is None or page is self.pages.current:
            self._refresh_graph()
        else:
            page.stale = True

    def _refresh_graph(self) -> None:
        """Draw the visible entries that this log has decoded, in list order; decode the rest.

        The lanes that stay keep their plots, the time range and the cursors.
        """
        from can_toolbox.ui.graphics import LanePlan

        plans = []
        for lane in self.signals.lanes():
            # A signal the active log never carries has no curve; a lane with none is not drawn.
            members = tuple(
                (entry, series) for entry in lane.entries
                if (series := self.series_for(entry.ref)) is not None and len(series.time)
            )
            if members:
                plans.append(LanePlan(lane.owner, members, lane.y_range))
        self.graph.show_lanes(plans)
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

    def _plot_messages(self, drops) -> None:
        """Messages dragged from the trace: each one's signals go into a group named after it."""
        from can_toolbox.canlog.refs import SignalRef

        if self.view is None:
            return
        for drop in drops:
            refs = [SignalRef(drop.channel, drop.key, drop.message, name).follow() for name in drop.signals]
            _group, added = self.signals.add_message(drop.message, [ref for ref in refs if self._in_log(ref)])
            if added:
                self._set_status("Added {count} signals of {message}.", count=len(added), message=drop.message)
            else:
                self._set_status("All signals of {message} are already in the list.", message=drop.message)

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
                self.model.update_rows(*self.sort_control.arrange(*self._fixed.rows_at(self._cursor_ns(seconds))))
            return
        self._select_trace_at_cursor(seconds)

    def _select_trace_at_cursor(self, seconds: float | None = None) -> None:
        """Chronological: select the last frame at or before cursor 1 and scroll it to the middle."""
        if self.is_online():
            return
        if self.view is None or not self.model.top_count():
            return
        position = self.sort_control.trace_position(self.view.position_at_time(self._cursor_ns(seconds)))
        current = self.trace.currentIndex()
        # A signal row of that frame stays selected: it already stands for the frame.
        keep = current.isValid() and self.model.frame_position(current) == position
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
        marker = self.model.marker_at(current)
        if marker is not None:
            self.graph.set_cursor(self.marker_control.seconds_of(marker.time_ns))
            return
        row = self.model.frame_row(self.model.locate(current)[0])
        # set_cursor does not echo cursor_moved, so the trace is not asked to follow again.
        self.graph.set_cursor((int(self.view.frames.time_ns[row]) - self.view.origin_ns) / 1e9)

    def cursor_to_frame(self, index) -> None:
        """Put cursor 1 on the frame a trace row shows."""
        if self.view is None or not index.isValid():
            return
        marker = self.model.marker_at(index)
        if marker is not None:
            seconds = self.marker_control.seconds_of(marker.time_ns)
        else:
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
            self.dbcs.add([path for path in dbcs if path not in known], 0)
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
        self._cancel_dbc_load()
        if self.is_busy():
            self.stop_workers()
        # The condition's evaluation and the ones it retired are not "busy" work, but a QThread
        # destroyed while it runs aborts the process too.
        for worker in (self.decode_worker, self.stats_worker, self.channel_worker, self.expand_worker,
                       self.condition.worker, self.dbc_worker, *self._retired):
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
