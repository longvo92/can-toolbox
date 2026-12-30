"""The application window: a CANoe-style log viewer with dockable Trace and Graphics."""

from __future__ import annotations

import dataclasses
import datetime
import json
import os
from functools import partial
from pathlib import Path

from PySide6.QtCore import QRect, QSettings, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup, QKeySequence, QRegion
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QDockWidget,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QProgressBar,
    QPushButton,
    QSplitter,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from can_toolbox.canlog.bitrate import Bitrate, resolve_bitrates
from can_toolbox.canlog.events import MAX_PINS, EventKey
from can_toolbox.canlog.markers import MarkerSet
from can_toolbox.canlog.workspace import TraceDisplay
from can_toolbox.ui.drop_preview import DropPreview, name_list
from can_toolbox.ui.logview.command_palette import (
    CommandPalette,
    MenuBarSearch,
    action_items,
    menu_path,
    signal_items,
)
from can_toolbox.ui.logview.condition_control import ConditionController
from can_toolbox.ui.logview.dbc_lookup_panel import DbcLookupPanel
from can_toolbox.ui.logview.dbc_panel import DbcPanel
from can_toolbox.ui.logview.dbc_set import DbcSet
from can_toolbox.ui.logview.detail_panel import DetailPanel
from can_toolbox.ui.logview.dialogs import (
    LOG_FILTER,
    SETTINGS_PREFIX,
    GoToTimeDialog,
    MissingFilesDialog,
)
from can_toolbox.ui.logview.dock_chrome import PanelChrome
from can_toolbox.ui.logview.drop_plan import BUSY, FileDrop, describe_files, local_paths, plan_files, rejected_text
from can_toolbox.ui.logview.export_dialog import ExportDialog
from can_toolbox.ui.logview.graph_pages import SPLIT_SIZES, GraphPage, GraphPages, SignalListSpace
from can_toolbox.ui.logview.guidance import Facts, Measured, Read, Signals, channel_list, guidance
from can_toolbox.ui.logview.log_entries import LogEntry, MissingSource
from can_toolbox.ui.logview.log_set import LogSet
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
from can_toolbox.ui.logview.sample_control import SampleController
from can_toolbox.ui.logview.signal_panel import SignalPanel, build_y_range_menu, draw_limit_lines
from can_toolbox.ui.logview.signal_set import MAX_SIGNALS, SignalSet
from can_toolbox.ui.logview.sort_control import TraceSortController
from can_toolbox.ui.logview.source_control import SourceController
from can_toolbox.ui.logview.tasks import Task, decode_series
from can_toolbox.ui.logview.trace import COLUMNS, TraceModel
from can_toolbox.ui.logview.trace_layout import MARKER_ROW
from can_toolbox.ui.logview.trace_strip import TraceStrip
from can_toolbox.ui.logview.trace_summary import TraceFacts, summarize
from can_toolbox.ui.logview.undo_control import UndoController
from can_toolbox.ui.logview.workspace_control import WorkspaceController
from can_toolbox.ui.theme import icon as themed_icon
from can_toolbox.ui.theme import manager as theme_manager
from can_toolbox.ui.tool_windows import ToolWindow
from can_toolbox.ui.widgets import TextBinder, add_menu_heading, with_shortcut

_LOADING_DBC = "Loading the DBC files…"
DETAIL_VISIBLE_KEY = "logview/trace/detail_visible"
# 7: every panel is a dock, so an older saved layout (Trace as a window of its own, tab groups on the right) is
# not restored. Where a version 7 layout has the Trace, docked or floating, it stays.
STATE_VERSION = 7
FOCUS_KEY = "graph/focus"
# The share of the main window the Trace takes when it is first docked: on a 1366 px screen it shows the raw bytes.
# A narrower window gives it TRACE_LEAST (its columns up to eight bytes) where that is at most half.
TRACE_SHARE = 0.48
TRACE_LEAST = 640
# The window's size on the first start, where the screen has the room, and the smallest it can be made: low
# enough for a 1366×768 screen scaled to 150 %.
DEFAULT_SIZE = (1280, 860)
MINIMUM_SIZE = (800, 420)
FRAME_HEIGHT = 40  # the system title bar, which the screen's available height must also hold
# What a floating panel measures the first time it opens (width, height), by dock object name.
PANEL_SIZES = {
    "logsDock": (360, 420), "dbcDock": (420, 420), "markersDock": (420, 360), "statisticsDock": (560, 460),
    "logInfoDock": (460, 280), "signalBrowserDock": (380, 620), "traceDock": (640, 560),
}
# Narrower than this: the left column (260) + signal list (260) + a usable graph no longer fit.
COLLAPSE_WIDTH = 1200
AUTO_COLLAPSED_KEY = "logview/layout/auto_collapsed"
ZOOM_STEP = 1.6
RECENT_LOGS = 8
# The largest offset the Logs panel accepts, in seconds (ten years).
# "0" turns off compiling the log kernels after the window shows (tests set it).
WARM_UP_ENV = "CAN_TOOLBOX_WARM_UP"
# "0" opens a workspace without asking about the files it cannot find (tests set it; the question stays testable).
MISSING_PROMPT_ENV = "CAN_TOOLBOX_MISSING_PROMPT"


def fit_on_screens(frame: QRect, screens: list[QRect]) -> QRect:
    """``frame`` unchanged while the screens cover all of it (also across two), else shrunk and moved into the
    screen holding most of it."""
    if not screens:
        return frame
    covered = QRegion()
    for screen in screens:
        covered += screen
    if QRegion(frame).subtracted(covered).isEmpty():
        return frame
    best = max(screens, key=lambda screen: screen.intersected(frame).width() * screen.intersected(frame).height())
    width, height = min(frame.width(), best.width()), min(frame.height(), best.height())
    x = min(max(frame.x(), best.x()), best.x() + best.width() - width)
    y = min(max(frame.y(), best.y()), best.y() + best.height() - height)
    return QRect(x, y, width, height)


def initial_size(available: QSize) -> QSize:
    """The window's first size on a screen with ``available`` room; a saved size replaces it."""
    width, height = DEFAULT_SIZE
    return QSize(min(width, available.width()), min(height, available.height() - FRAME_HEIGHT))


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
        self.stats_worker: Task | None = None
        self.channel_worker: Task | None = None
        self.warm_worker: Task | None = None
        self.cleanup_worker: Task | None = None
        # The DBC set loading off the GUI thread; the counter tells a superseded load from the current one.
        self.dbc_worker: Task | None = None
        self._dbc_generation = 0
        self._status_before_dbc: tuple[str, dict] = ("", {})
        self._dbc_load_error = ""  # why the current DBC set could not be loaded at all
        self._export_warnings: list[str] = []  # of the last export
        # Start-up notes (warm-up, old cache), kept so the info view still shows them after a log loads.
        # Like log_path, ``_session_notes`` is per-session state: a new workspace clears it in
        # WorkspaceController.reset() (the sources' own queues in SourceController.reset()).
        self._session_notes: list[str] = []
        # Superseded statistics threads stay referenced until they finish; a
        # QThread destroyed while running aborts the process.
        self._retired: list[Task] = []
        self._stats_dirty = True
        # The channel statistics do not follow the trace filter: only another view, DBC or bitrate redoes them.
        self._channels_dirty = True
        self._loaded_summary: dict[str, str] = {}
        self.last_export = None
        self.export_run = None  # the ExportRun of the export under way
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
        self.workspace_control = WorkspaceController(self)
        self.source_control = SourceController(self)
        self.sample_control = SampleController(self)
        # The bus bitrate the user typed per channel; a DBC's own are read from the DBC (effective_bitrates).
        self.bitrates: dict[int, Bitrate] = {}
        self._engine_log: list[str] = []
        self._catalog: list = []  # the signals of the log's DBCs, as the signal browser lists them
        self._status: tuple[str, dict] = ("Open a BLF, ASC or MF4 log.", {})
        self._restored_layout = False
        self._laid_out = False
        self.log_path = settings.value(SETTINGS_PREFIX + "last_log", "", type=str)
        self.dbcs = DbcSet(self._load_assignments(), self)

        self.workspace_control.update_title()
        self.resize(initial_size((self.screen() or QApplication.primaryScreen()).availableGeometry().size()))
        self.setMinimumSize(*MINIMUM_SIZE)
        self.setAcceptDrops(True)
        self._drop_overlay = DropPreview(self)
        self._takes_files = False  # whether the files dragged over the window would do anything
        self._build_actions()
        self._build_widgets()
        self._build_docks()
        self._build_status_bar()
        self._build_menus()
        self._build_extra_menus()
        self._wire_events()
        self._update_language()
        self._set_controls_enabled()
        self._compact: bool | None = None
        self._auto_hidden: set[str] = set()
        self._restore_window_state()
        self.workspace_control.mark_clean()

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
        self.dbc_lookup = DbcLookupPanel(self.dbcs, self._binder)
        self.dbc_lookup.plot_blocker = self._lookup_plot_blocker
        # Not a dock: a window of its own that opens full screen, for searching big DBC files at a glance.
        # No parent: an owned window would stay above the viewer, hide it once maximized and have no taskbar button.
        self.lookup_window = ToolWindow(None, self.dbc_lookup, self._binder, settings=self._settings, key="dbc_lookup")
        self.markers_panel = MarkersPanel(self._binder)
        self.pins: list[EventKey] = []
        self.reference: EventKey | None = None
        self.pinned_panel = PinnedPanel(self._binder)
        self.trace.horizontalHeader().sectionResized.connect(
            lambda column, _old, width: width and self.pinned_panel.trace.setColumnWidth(column, width))
        self.detail_panel = DetailPanel(self._binder)
        self.marker_control = MarkerController(self)
        self.undo_control = UndoController(self)
        self.logs_panel.notes = self.merge_entry_notes
        self.filters = FilterBar(self._binder, settings=self._settings)
        self._bind_shortcut_tips()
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
        # The Detail View switch is a button at the end of the filter row: the panel it shows is part of the Trace.
        filter_row = QHBoxLayout()
        filter_row.setContentsMargins(0, 0, 4, 0)
        filter_row.setSpacing(0)
        self.filter_area = wrap_filter_bar(self.filters)
        filter_row.addWidget(self.filter_area, 1)
        self.detail_button = QToolButton()
        self.detail_button.setObjectName("detailButton")
        self.detail_button.setDefaultAction(self.detail_action)
        self.detail_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.detail_button.setIconSize(QSize(16, 16))
        self.detail_button.setFixedSize(28, 28)
        filter_row.addWidget(self.detail_button)
        trace_layout.addLayout(filter_row)
        # What a row is and what restricts the Trace, under the search that restricts it.
        self.trace_strip = TraceStrip(self._binder)
        self.trace_strip.requested.connect(self._trace_request)
        trace_layout.addWidget(self.trace_strip)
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
        self.dbc_lookup_action = self._action("DBC Lookup…")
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
        self.stop_action = self._action("Stop Measurement", "Esc", icon="stop", alternate="Shift+F9")
        self._binder.bind(self.start_action.setIconText, "Start")
        self._binder.bind(self.stop_action.setIconText, "Stop")
        self.stop_action.setEnabled(False)
        self.fit_action = self._action("Fit", "Ctrl+0", icon="fit")
        self.fit_x_action = self._action("Fit X", "Ctrl+Shift+X", icon="fit-x")
        self.fit_y_action = self._action("Fit Y", "Ctrl+Shift+Y", icon="fit-y")
        # Ctrl+= is the same key without Shift; the first one is what menus show.
        self.zoom_in_action = self._action("Zoom In", "Ctrl++", icon="zoom-in", alternate="Ctrl+=")
        self.zoom_out_action = self._action("Zoom Out", "Ctrl+-", icon="zoom-out")
        # Cursor (t1) and 2 Cursors (t1, t2, Δt) exclude each other; switching the one on shows the other's
        # state off, and switching the one that is on off leaves no cursor. Ctrl+. and Ctrl+, are the same buttons.
        self.cursor_action = self._action("Cursor", "Ctrl+.", icon="cursor-1", checkable=True)
        self.cursor_action.setChecked(True)
        self.cursors_action = self._action("2 Cursors", "Ctrl+,", icon="cursor-2", checkable=True)
        self._cursor_group = QActionGroup(self)
        self._cursor_group.setExclusionPolicy(QActionGroup.ExclusionPolicy.ExclusiveOptional)
        self._cursor_group.addAction(self.cursor_action)
        self._cursor_group.addAction(self.cursors_action)
        self.go_to_time_action = self._action("Go to Time…", "Ctrl+G")
        self.default_all_y_action = self._action("Default All Y")
        self.clear_filters_action = self._action("Clear Trace Filters")
        self.reset_layout_action = self._action("Reset Panel Layout")
        # Two layouts of the Graphics tabs: Normal shows the signal list, Graphics Focus gives the plots its room.
        self.normal_layout_action = self._action("Normal", checkable=True)
        self.focus_action = self._action("Graphics Focus", "Ctrl+Shift+F", icon="focus", checkable=True)
        # Not an action group: Focus is a toggle (its button and shortcut also leave it).
        focused = self._settings.value(FOCUS_KEY, False, type=bool)
        (self.focus_action if focused else self.normal_layout_action).setChecked(True)
        # A text field takes Ctrl+Z before this does, so typing is undone there and nothing comes back here.
        self.undo_action = self._action("Undo Remove", "Ctrl+Z")
        self.statistics_action = self._action("Statistics", icon="statistics")
        self.info_action = self._action("Log Info", icon="info")
        self.signal_search_action = self._action("Signal search…", icon="search")
        self.new_graphics_action = self._action("New Graphics", "Ctrl+T", icon="graph-add")
        self.detail_action = self._action("Detail View", icon="detail", checkable=True)
        self.duplicate_graphics_action = self._action("Duplicate Graphics Tab")
        # On: every Graphics tab shows the same time range and cursors. Saved with the workspace.
        self.sync_tabs_action = self._action("Sync Time and Cursors Between Tabs", checkable=True)
        self.sync_tabs_action.setChecked(True)
        self.palette_action = self._action("Command Palette…", "Ctrl+K")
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
                              self.cursor_action, self.cursors_action)
        # They live on the graph toolbar only; registering them here keeps their shortcuts window-wide.
        for action in self.graph_actions:
            self.addAction(action)

    def _action(self, key: str, shortcut: str = "", *, icon: str = "", checkable: bool = False,
                alternate: str = "") -> QAction:
        action = QAction(self)
        self._binder.bind(action.setText, key)
        if shortcut:  # the first is what menus and tooltips show
            action.setShortcuts([QKeySequence(keys) for keys in (shortcut, alternate) if keys])
        self._binder.bind(lambda text: action.setToolTip(with_shortcut(text, action)), key)
        if icon:
            action.setProperty("iconName", icon)
            action.setIcon(themed_icon(icon))
        action.setCheckable(checkable)
        return action

    def _bind_shortcut_tips(self) -> None:
        """The trace's arrow and search controls say their keys, as the actions that hold them do."""
        self._binder.bind(lambda text: setattr(self.trace, "arrow_tip", text), "Show signals (→ or double-click)")
        bar = self.filters
        # Each key is the action's own, so this runs after the action has its new text in a language switch.
        for widget, action, key in ((bar.find_prev_button, self.find_previous_action, "Find Previous"),
                                    (bar.find_next_button, self.find_next_action, "Find Next"),
                                    (bar.search_input, self.find_action, "Find in Trace")):
            def tip(_text, widget=widget, action=action) -> None:
                # A search field that shows an error gets the hint back once the error is gone.
                if widget.property("invalid") is True:
                    widget.setProperty("normalToolTip", action.toolTip())
                else:
                    widget.setToolTip(action.toolTip())

            self._binder.bind(tip, key)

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
        if self.is_online():
            signals.limit = MAX_SIGNALS
        graph = GraphPanel(self._binder, actions=(*self.graph_actions, self.focus_action),
                           step_actions={"open_log": self.open_action})
        graph.set_line_width(line_width(self._settings))
        graph.set_time_digits(self.model.time_digits)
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
        splitter.setSizes(list(SPLIT_SIZES))
        space = SignalListSpace(splitter, signals, self._settings)
        page = GraphPage(signals, panel, graph, splitter, space=space)
        space.set_focus(self.focus_action.isChecked())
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
        page.signals.capped.connect(partial(self._signals_capped, page))
        page.signals.deleted.connect(lambda removal: self.undo_control.signals_removed(page, removal))
        page.panel.add_requested.connect(self._open_signal_browser)
        page.panel.tab_targets = lambda: [(self.pages.title(other), other) for other in self.pages.pages
                                          if other is not page]
        page.panel.transfer_requested.connect(partial(self._transfer_signals, page))
        graph.next_step_requested.connect(self._next_step)
        page.panel.focus_changed.connect(graph.set_focus_ref)
        graph.remove_requested.connect(self._remove_selected_signals)
        graph.clear_requested.connect(lambda: page.signals.delete(page.signals.root, page.signals.groups))
        graph.range_changed.connect(page.panel.set_range)
        graph.signal_dropped.connect(self._plot_refs)
        graph.messages_dropped.connect(self._plot_messages)
        graph.drop_preview = self._describe_signal_drop
        graph.cursor_moved.connect(self._cursor_moved)
        graph.cursors_changed.connect(self._update_signal_values)
        graph.cursor_mode_changed.connect(lambda mode, shown=graph: self._cursor_mode_changed(shown, mode))
        graph.lane_menu_requested.connect(self._show_lane_menu)
        graph.addAction(self.add_marker_action)
        graph.marker_add_requested.connect(lambda *args: self.marker_control.add_at(*args))
        graph.marker_moved.connect(lambda *args: self.marker_control.moved(*args))
        graph.marker_move_refused.connect(lambda *args: self.marker_control.refused(*args))
        graph.marker_menu_requested.connect(lambda *args: self.marker_control.show_menu(*args))
        control = getattr(self, "marker_control", None)
        if control is not None:
            graph.set_markers(control._marks())
        self._update_next_step()

    def _samples_toggled(self, shown: bool) -> None:
        from can_toolbox.ui.settings_dialog import SHOW_SAMPLES_KEY

        self._settings.setValue(SHOW_SAMPLES_KEY, shown)
        for page in self.pages.pages:
            page.graph.set_show_samples(shown)

    def _page_shown(self, previous, page: GraphPage) -> None:
        """Another Graphics tab came to the front. It takes over the time range and the cursors, unless the tabs are
        not synchronized and it has its own already; the markers are the same on every tab."""
        from can_toolbox.ui.settings_dialog import fit_limit_s

        graph = page.graph
        graph.set_time_bounds(self.duration(), fit_limit_s(self._settings))
        if previous is not None:
            old = previous.graph
            # A measurement runs along the newest data: every tab follows it.
            synced = self.sync_tabs_action.isChecked() or self.is_online()
            if synced or not page.placed_range:
                graph.set_x_range(*old.x_range())
            if synced or not page.placed_cursors:
                graph.restore_cursor_state(*old.cursor_time, old.cursor_mode())  # nothing centred: t1 stays put
            for shown in (previous, page):
                shown.placed_range = shown.placed_cursors = True
            self._cursor_moved(graph.cursor_time[0])
            self._tick_cursor_actions(graph.cursor_mode())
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
        chrome = PanelChrome(dock, widget, self._binder.tr)
        self._binder.bind(lambda _text, chrome=chrome: chrome.retranslate(), "Close panel")
        self.panel_chrome[dock] = chrome
        # Docks sit beside the graph or float; below it they would take the height its lanes share.
        dock.setAllowedAreas(Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea)
        self.addDockWidget(area, dock)
        return dock

    def _build_docks(self) -> None:
        """Every panel is a dock and floats at first: the Trace shown, the others hidden until opened.

        The docks only dock left or right, so nothing takes the height the graph's lanes share.
        """
        # The side columns own their corners and the full height; Graphics keeps the middle.
        for corner in (Qt.Corner.TopLeftCorner, Qt.Corner.BottomLeftCorner):
            self.setCorner(corner, Qt.DockWidgetArea.LeftDockWidgetArea)
        for corner in (Qt.Corner.TopRightCorner, Qt.Corner.BottomRightCorner):
            self.setCorner(corner, Qt.DockWidgetArea.RightDockWidgetArea)
        self.panel_chrome: dict[QDockWidget, PanelChrome] = {}
        left, right = Qt.DockWidgetArea.LeftDockWidgetArea, Qt.DockWidgetArea.RightDockWidgetArea
        self.trace_dock = self._dock("Trace", self.trace_panel, left, "traceDock")
        self.trace_action = self.trace_dock.toggleViewAction()
        # A window of its own at first, so Graphics has the main window; a saved layout puts it where it was left.
        self._trace_sized = False  # whether the docked Trace has been given its share of the width
        self.trace_dock.setFloating(True)
        self.trace_dock.resize(*PANEL_SIZES["traceDock"])
        self.trace_dock.visibilityChanged.connect(partial(self._panel_visibility, self.trace_dock))
        self.logs_dock = self._dock("Logs", self.logs_panel, left, "logsDock")
        self.dbc_dock = self._dock("DBC Files", self.dbc_panel, left, "dbcDock")
        self.markers_dock = self._dock("Markers", self.markers_panel, right, "markersDock")
        # Statistics: the messages of the log, and the channels with their estimated bus load.
        self.statistics_tabs = QTabWidget()
        self.statistics_tabs.addTab(self.statistics, "")
        self.statistics_tabs.addTab(self.channel_panel, "")
        self._binder.bind(lambda _text: self._label_statistics_tab(), "Messages")
        self._binder.bind(lambda text: self.statistics_tabs.setTabText(1, text), "Channels")
        self.statistics_dock = self._dock("Statistics", self.statistics_tabs, right, "statisticsDock")
        self.info_dock = self._dock("Log Info", self.info, right, "logInfoDock")
        self.browser_dock = self._dock("Signal Browser", self.signal_browser, left, "signalBrowserDock")
        # The panels a small window collapses (see _apply_compact) are all but the Trace.
        self.panel_docks = (self.logs_dock, self.dbc_dock, self.markers_dock, self.statistics_dock, self.info_dock,
                            self.browser_dock)
        self.side_docks = self.panel_docks
        for dock in self.panel_docks:
            dock.setFloating(True)
            dock.hide()
            dock.resize(*PANEL_SIZES[dock.objectName()])
            dock.visibilityChanged.connect(partial(self._panel_visibility, dock))
            dock.toggleViewAction().triggered.connect(partial(self._dock_chosen, dock.objectName()))
        self._titles_timer = QTimer(self)
        self._titles_timer.setSingleShot(True)
        self._titles_timer.timeout.connect(self._sync_dock_titles)
        self.tabifiedDockWidgetActivated.connect(lambda _dock: self._queue_dock_titles())
        for dock in self.findChildren(QDockWidget):
            dock.topLevelChanged.connect(lambda _floating: self._queue_dock_titles())
            dock.topLevelChanged.connect(partial(self._floated, dock))
            dock.visibilityChanged.connect(lambda _shown: self._queue_dock_titles())
        self._sync_dock_titles()

    def _panel_visibility(self, dock: QDockWidget, shown: bool) -> None:
        """A floating panel opens in the middle of the main window the first time, not wherever Qt dropped it."""
        if not (shown and dock.isFloating() and self._laid_out):
            return  # before the window shows, showEvent places them
        if not dock.property("placed"):
            self._place_panel(dock)
        else:
            self._keep_on_screen(dock)

    def _floated(self, dock: QDockWidget, floating: bool) -> None:
        """A panel floated with its button or a double click, not dragged, opens in the middle of the window."""
        if dock is self.trace_dock and not floating and not self._trace_sized and self._laid_out:
            self._trace_sized = True  # docked for the first time: later the width the user left is Qt's to keep
            QTimer.singleShot(0, self._apply_default_dock_sizes)
        if floating and not dock.property("placed") and QApplication.mouseButtons() == Qt.MouseButton.NoButton:
            # Later: Qt is still moving the dock. A restored layout floats docks too and marks them placed after.
            QTimer.singleShot(0, lambda: dock.property("placed") or self._place_panel(dock))

    def _place_panel(self, dock: QDockWidget) -> None:
        """Put a floating panel in the middle of the main window, inside the screen."""
        dock.setProperty("placed", True)
        dock.resize(*PANEL_SIZES[dock.objectName()])
        width, height = dock.width(), dock.height()  # what it took: a panel is never smaller than its widgets need
        frame = self.frameGeometry()
        screen = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        # In the middle of the main window; each panel already open there pushes the next one a little down and right.
        others = sum(1 for other in self.findChildren(QDockWidget)
                     if other is not dock and other is not self.trace_dock
                     and other.isFloating() and other.isVisible())
        step = 24 * min(others, 5)
        left = frame.left() + (frame.width() - width) // 2 + step
        top = frame.top() + (frame.height() - height) // 2 + step
        if dock is self.trace_dock:
            # Along the bottom of the window: the next step of the empty graph stays in view above it.
            width = max(width, int(frame.width() * 0.62))
            height = max(260, int(frame.height() * 0.36))
            dock.resize(width, height)
            width, height = dock.width(), dock.height()
            left, top = frame.left() + (frame.width() - width) // 2, frame.bottom() - height - 8
        x = min(max(left, screen.left()), max(screen.right() - width, screen.left()))
        y = min(max(top, screen.top()), max(screen.bottom() - height, screen.top()))
        dock.move(x, y)
        self._keep_on_screen(dock)

    def _queue_dock_titles(self) -> None:
        # Never inside the signal: Qt is still moving the dock, and changing its title bar re-enters that code.
        self._titles_timer.start(0)

    def _sync_dock_titles(self) -> None:
        """Give each dock the title controls of its state (see :mod:`~can_toolbox.ui.logview.dock_chrome`)."""
        if QApplication.mouseButtons() != Qt.MouseButton.NoButton:
            self._titles_timer.start(100)  # a dock is being dragged: wait for the drop
            return
        for dock, chrome in self.panel_chrome.items():
            chrome.sync(not dock.isFloating()
                        and any(not other.isHidden() for other in self.tabifiedDockWidgets(dock)))

    def _apply_default_dock_sizes(self) -> None:
        """Graphics keeps the centre; the docked Trace takes a share of the width on its left.

        Dock sizes only stick once the window has a size of its own, so this runs
        again from :meth:`showEvent` unless a saved layout was restored.
        """
        width = int(self.width() * TRACE_SHARE)
        if TRACE_LEAST <= self.width() // 2:
            width = max(width, TRACE_LEAST)
        self.resizeDocks([self.trace_dock], [width], Qt.Orientation.Horizontal)

    def set_graphics_focus(self, focused: bool) -> None:
        """Hide the signal list of every Graphics tab, or give it back its width; the Trace stays where it is."""
        self.focus_action.setChecked(focused)
        self.normal_layout_action.setChecked(not focused)
        self._settings.setValue(FOCUS_KEY, focused)
        for page in self.pages.pages:
            page.space.set_focus(focused)

    def _keep_on_screen(self, dock: QDockWidget) -> None:
        """A floating panel that reaches past the screens (a monitor gone, a smaller one) comes back inside."""
        if not dock.isFloating():
            return
        frame = dock.frameGeometry()
        fitted = fit_on_screens(frame, [screen.availableGeometry() for screen in QApplication.screens()])
        if fitted != frame:
            margin = frame.size() - dock.size()  # the system frame, which resize() leaves out
            dock.resize(fitted.width() - margin.width(), fitted.height() - margin.height())
            dock.move(fitted.topLeft())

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
        # DBC files that are there but cannot be read; a click shows them in DBC Files.
        self._dbc_errors: dict[str, str] = {}
        self.dbc_errors_button = QPushButton()
        self.dbc_errors_button.setObjectName("missingButton")
        self.dbc_errors_button.setFlat(True)
        self.dbc_errors_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.dbc_errors_button.hide()
        self.dbc_errors_button.clicked.connect(self.show_dbc_panel)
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
        # What is open (a click opens Logs), and what went wrong while Log Info is closed (a click opens it).
        self.summary_button = QPushButton()
        self.summary_button.setObjectName("linkButton")
        self.summary_button.clicked.connect(lambda: self.open_panel(self.logs_dock))
        self.warnings_button = QPushButton()
        self.warnings_button.setObjectName("missingButton")
        self.warnings_button.clicked.connect(self._show_warnings)
        for button in (self.summary_button, self.warnings_button):
            button.setFlat(True)
            button.setAutoDefault(True)  # Enter works as well as Space
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.hide()
        # Says that what is on screen is the shipped sample, and closes it.
        self.sample_button = QPushButton()
        self.sample_button.setObjectName("missingButton")
        self.sample_button.setFlat(True)
        self.sample_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sample_button.hide()
        self.sample_button.clicked.connect(lambda: self.sample_control.close())
        bar = self.statusBar()
        bar.addWidget(self.status_label, 1)
        bar.addPermanentWidget(self.sample_button)
        bar.addPermanentWidget(self.summary_button)
        bar.addPermanentWidget(self.warnings_button)
        bar.addPermanentWidget(self.undescribed_button)
        bar.addPermanentWidget(self.missing_button)
        bar.addPermanentWidget(self.dbc_errors_button)
        bar.addPermanentWidget(self.merge_label)
        bar.addPermanentWidget(self.open_folder_button)
        bar.addPermanentWidget(self.file_label)
        bar.addPermanentWidget(self.progress)
        bar.addPermanentWidget(self.cancel_button)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if getattr(self, "_laid_out", False):
            self._apply_compact(event.size().width())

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

    def _search_frames(self, text: str, keep_options: bool = False) -> None:
        """Filter the trace by the frame query ``text``."""
        self.filters.set_query(text, keep_options)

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
            self._search_frames(f"{applied} !{term}".strip(), keep_options=True)
        else:
            self._search_frames(term)

    def _update_next_step(self) -> None:
        """The empty graph on screen offers the one thing to do next; the status bar sums up what is open and what
        went wrong. A hint reads nothing and decodes nothing."""
        if not hasattr(self, "warnings_button"):
            return  # still being built
        self.graph.set_guidance(guidance(self._guidance_facts()))
        self.sample_button.setText(self._tr("Sample data — Close"))
        self.sample_button.setVisible(self.sample_control.active())
        self._update_trace_strip()
        self._update_summary()
        lines = self._warning_lines()
        self.warnings_button.setVisible(bool(lines))
        self.warnings_button.setText(self._tr("Warnings: {count}", count=len(lines)))
        self.warnings_button.setToolTip("\n".join(lines[:20]))

    def _guidance_facts(self) -> Facts:
        """What is known now, from the measurement and the results the workers have delivered."""
        control = self.source_control
        online = self.is_online()
        working = bool(self.worker is not None and self.worker.active and not self.worker.cancelled.is_set())
        reading = None
        read = control.reads.running
        if working and read is not None:
            position, total = control.reads.position()
            reading = Read("offset" if read.rebuild else "read", Path(read.path).name, position, total)
        elif working and control.building:
            reading = Read("merge", count=len(self.logs.enabled_entries()))
        state = self.logs.current
        measured, matches, data_frames = None, False, True
        if state is not None and not online:
            view = state.view
            merged = not isinstance(state, LogEntry)
            measured = Measured("" if merged else state.name,
                                sum(source.enabled for source in view.log.measurement.sources) if merged else 1,
                                len(view.frames), self.duration(), tuple(state.channels()), tuple(view.log.warnings))
            data_frames = bool(view.message_counts())
            matches = view.has_described_messages()
        failed = state.view.database.failed if state is not None else {}
        return Facts(
            online=online, reading=reading, failure=control.failure, open_logs=len(self.logs), measured=measured,
            dbc_files=len(self.dbc_assignments), dbc_loading=self.dbc_worker is not None,
            dbc_error=self._dbc_load_error,
            dbc_failed=tuple(dict.fromkeys(Path(path).name for path, _channel in self.dbc_assignments
                                           if Path(path) in failed)),
            data_frames=data_frames, matches=matches, signals=self._signal_facts(),
            fresh=self.sample_control.fresh())

    def _signal_facts(self) -> Signals:
        state = self.logs.current
        shown = self.signals.visible_entries()
        pending = available = False
        for entry in shown if state is not None else ():
            series = state.series.get(entry.ref)
            if series is not None and len(series.time):
                available = True
            elif self._is_pending(entry.ref) or (
                    not state.live and entry.ref not in state.series and self._in_log(entry.ref)):
                pending = True  # queued, being decoded or about to be
        return Signals(len(self.signals.entries()), len(shown), pending, available, self.signals.plot_mode)

    def _update_summary(self) -> None:
        """Active logs, channels and frames of the measurement the Trace shows, whatever its filters."""
        self.summary_button.setVisible(bool(len(self.logs)) and not self.is_online())
        if self.is_online():
            return  # a capture has its own readout; counting its channels on every tick would cost
        enabled = len(self.logs.enabled_entries())
        state = self.logs.current
        if state is None or not enabled:
            text = self._tr("0 logs active")
        elif enabled >= 2 and not self._merged_is_current():
            text = self._tr("{count} logs · merging…", count=enabled)
        else:
            key = "1 log · {channels} · {frames} frames" if enabled == 1 else "{count} logs · {channels} · {frames} frames"
            text = self._tr(key, count=enabled, channels=channel_list(state.channels()),
                            frames=f"{len(state.view.frames):,}")
        self.summary_button.setText(text)

    def _merged_is_current(self) -> bool:
        """The merged view on screen was built from the open logs as they are now."""
        state = self.logs.merged
        if state is None or self.logs.current is not state:
            return False
        built = {(id(source.log), source.enabled, source.offset_ns) for source in state.view.log.measurement.sources}
        return built == {(id(entry.log), entry.enabled, entry.offset_ns) for entry in self.logs.entries}

    def _bitrate_notes(self, view) -> list[str]:
        return [f"[!] {item.path}: {item.note}; " + self._tr("enter it in Measurement → Bitrates…")
                for item in view.database.bitrates if item.note]

    def _warning_lines(self) -> list[str]:
        """What went wrong or was left out, as Log Info words it: the status bar says so while Log Info is closed.
        DBC files that are not read and the notes on a merge have their own place in the status bar."""
        view = self.view
        online = self.is_online()
        lines = []
        if view is not None:
            lines += [f"[!] {warning}" for warning in view.log.warnings]
            if not online:
                lines += self._bitrate_notes(view)
        lines += [note for note in self._session_notes if note.startswith("[!]")]
        lines += [f"[!] {self._tr('Could not read {path}: {error}', path=path, error=error)}"
                  for path, error in self.source_control.read_failures.values()]
        lines += [f"[!] {warning}" for warning in self._export_warnings]
        if view is not None and not online and view.database and self.dbc_worker is None:
            # Listed signals a replacement log does not carry, on every Graphics tab.
            refs = dict.fromkeys(entry.ref for page in self.pages.pages for entry in page.signals.entries())
            missing = list(dict.fromkeys(ref.label for ref in refs if not self._in_log(ref)))
            if missing:
                names = ", ".join(missing[:5]) + (" …" if len(missing) > 5 else "")
                lines.append(f"[!] {self._tr('Not in this log: {names}', names=names)}")
        return list(dict.fromkeys(lines))

    def _show_warnings(self) -> None:
        shown = self.info.toPlainText()
        for line in self._warning_lines():
            if line not in shown:
                self.info.appendPlainText(line)
        self.open_panel(self.info_dock)

    def _next_step(self, step: str) -> None:
        if step == "open_log":
            self._choose_log()
        elif step == "retry":
            self.source_control.retry()
        elif step == "explore_sample":
            self.sample_control.explore()
        elif step == "show_logs":
            self.open_panel(self.logs_dock)
        elif step == "add_dbc":
            self._add_dbc_dialog(0)
        elif step == "dbc_files":
            self.show_dbc_panel()
        else:
            self._open_signal_browser()

    def _build_menus(self) -> None:
        self.file_menu = self.menuBar().addMenu("")
        self._binder.bind(self.file_menu.setTitle, "File")
        for action in (self.open_action, self.add_logs_action, self.add_folder_action, self.reload_action):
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
        # Their buttons are always on screen (the search field, the + after the last Graphics tab), so neither is in
        # the menu; the window still owns them for their shortcuts.
        self.addAction(self.palette_action)
        self.addAction(self.new_graphics_action)
        for dock, key in ((self.trace_dock, "Trace"), (self.logs_dock, "Logs"),
                          (self.markers_dock, "Markers"), (self.dbc_dock, "DBC Files"),
                          (self.statistics_dock, "Statistics"), (self.info_dock, "Log Info"),
                          (self.browser_dock, "Signal Browser")):
            action = dock.toggleViewAction()
            self._binder.bind(action.setText, key)
            self.view_menu.addAction(action)
        # No icon: a menu draws it in place of the tick the other panels show.
        self.signal_browser_action = self.browser_dock.toggleViewAction()
        self.layout_menu = self.view_menu.addMenu("")
        self._binder.bind(self.layout_menu.setTitle, "Layout")
        self.layout_menu.addAction(self.normal_layout_action)
        self.layout_menu.addAction(self.focus_action)
        self.view_menu.addAction(self.sync_tabs_action)
        self.pages.menu_actions = [self.sync_tabs_action]
        self.view_menu.addAction(self.reset_layout_action)
        self.view_menu.addSeparator()
        for action in (self.expand_all_action, self.collapse_all_action):
            self.view_menu.addAction(action)
        self.view_menu.addSeparator()
        self.view_menu.addAction(self.cursor_action)
        self.view_menu.addAction(self.cursors_action)
        # What it acts on is in its name: these fit the plots, never the trace or the panels.
        self.graphics_menu = self.view_menu.addMenu("")
        self._binder.bind(self.graphics_menu.setTitle, "Graphics")
        for action in (self.fit_x_action, self.fit_y_action, self.default_all_y_action):
            self.graphics_menu.addAction(action)
        self.view_menu.addSeparator()
        self.find_menu = self.view_menu.addMenu("")
        self._binder.bind(self.find_menu.setTitle, "Find")
        for action in (self.find_action, self.find_next_action, self.find_previous_action):
            self.find_menu.addAction(action)
        self.find_menu.addSeparator()
        self.find_menu.addAction(self.go_to_time_action)
        self.find_menu.addAction(self.clear_filters_action)
        self.marker_menu = self.view_menu.addMenu("")
        self._binder.bind(self.marker_menu.setTitle, "Marker Actions")
        for action in (self.new_marker_action, self.add_marker_action, self.next_marker_action,
                       self.previous_marker_action):
            self.marker_menu.addAction(action)
        self.view_menu.addSeparator()
        self.view_menu.addAction(self.undo_action)
        # Options live in Settings. The trace's own menu keeps Display; the command search lists them all.
        self._build_display_menu()
        self._build_option_actions()
        # The search field in the middle of the menu row: a click on it, or Ctrl+K, opens the command list below it.
        self.command_search = MenuBarSearch(self.menuBar())
        field = self.command_search.field
        self._binder.bind(lambda text: field.setPlaceholderText(with_shortcut(text, self.palette_action)),
                          "Search commands")
        self._binder.bind(lambda _text: field.setToolTip(self.palette_action.toolTip()), "Command Palette…")
        field.activated.connect(self.open_command_palette)

        self.measurement_menu = self.menuBar().addMenu("")
        self._binder.bind(self.measurement_menu.setTitle, "Measurement")
        self.measurement_menu.addAction(self.start_action)
        self.measurement_menu.addAction(self.stop_action)
        self.measurement_menu.addSeparator()
        merge_group = QActionGroup(self)
        for action in (self.merge_date_time_action, self.merge_timestamp_action):
            merge_group.addAction(action)
            self.measurement_menu.addAction(action)
        self.measurement_menu.addSeparator()
        self.measurement_menu.addAction(self.bitrates_action)
        self.measurement_menu.addSeparator()
        self.measurement_menu.addAction(self.hardware_action)

        # The viewer owns the export actions; the shell appends its own tools (DBC Compare…) to this menu.
        self.tools_menu = self.menuBar().addMenu("")
        self._binder.bind(self.tools_menu.setTitle, "Tools")
        self.tools_menu.addAction(self.export_action)
        self.tools_menu.addAction(self.dbc_lookup_action)

    def _build_display_menu(self) -> None:
        """Hex or decimal IDs and data bytes, symbolic or numeric signal values: one choice each."""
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

    def _build_option_actions(self) -> None:
        """Line Width and Timestamp Decimals as the command search runs them: one radio choice each."""
        from can_toolbox.ui.settings_dialog import LINE_WIDTHS, TIME_DIGITS, line_width, time_digits, tr_digits

        self._line_width_actions: dict[int, QAction] = {}
        self._time_digits_actions: dict[int, QAction] = {}
        for choices, current, label, store, setter in (
            (LINE_WIDTHS, line_width(self._settings), lambda count: f"{count} px",
             self._line_width_actions, self.set_line_width),
            (TIME_DIGITS, time_digits(self._settings), tr_digits, self._time_digits_actions, self.set_time_digits),
        ):
            group = QActionGroup(self)
            for value in choices:
                action = QAction(label(value), self)
                action.setCheckable(True)
                action.setChecked(value == current)
                group.addAction(action)
                action.triggered.connect(partial(self._appearance_chosen, setter, value))
                store[value] = action

    def _appearance_chosen(self, setter, value: int, _checked: bool = False) -> None:
        setter(value)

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
        self.palette_action.triggered.connect(self.open_command_palette)
        self.reload_action.triggered.connect(self._reload_shown)
        self.dbc_action.triggered.connect(self.show_dbc_panel)
        self.add_dbc_action.triggered.connect(lambda: self._add_dbc_dialog(0))
        self.dbcs.changed.connect(self._dbcs_changed)
        self.export_action.triggered.connect(self._export)
        self.trace.copy_requested.connect(self.copy_trace_selection)
        self.trace.signal_activated.connect(self._plot_trace_signal)
        self.new_workspace_action.triggered.connect(self.workspace_control.new)
        self.open_workspace_action.triggered.connect(self.workspace_control.choose)
        self.save_workspace_action.triggered.connect(self.workspace_control.save_as)
        self.quit_action.triggered.connect(self.close)
        self.bitrates_action.triggered.connect(self.edit_bitrates)
        self.hardware_action.triggered.connect(self.edit_hardware)
        self.cancel_button.clicked.connect(self.source_control.cancel_load)
        self.filters.filter_changed.connect(self._apply_filter)
        self.filters.error_changed.connect(self._update_trace_strip)
        self.filters.mode_changed.connect(self._apply_filter)
        self.filters.time_mode_changed.connect(self._apply_time_mode)
        self.filters.find_requested.connect(self._find)
        self.expand_all_action.triggered.connect(lambda: self.expand_trace(True))
        self.collapse_all_action.triggered.connect(lambda: self.expand_trace(False))
        self.find_action.triggered.connect(self._focus_search)
        # The menus' keys (Ctrl+F, F3, Ctrl+O, ...) work in a floating panel as they do here.
        shortcuts = self._menu_shortcut_actions()
        # Fit and Zoom live only on the toolbar. A floating Trace is a separate
        # window, so it needs the same shortcut owners as the main window.
        shortcuts.extend(action for action in self.graph_actions if action not in shortcuts)
        for dock in self.findChildren(QDockWidget):
            dock.addActions(shortcuts)
        self.find_next_action.triggered.connect(lambda: self._find(True))
        self.find_previous_action.triggered.connect(lambda: self._find(False))
        self.logs.view_changed.connect(self.source_control.forget_failure)  # before the view is bound
        self.logs.view_changed.connect(self._show_current_view)
        self.logs.changed.connect(self._update_summary)
        self.logs.view_changing.connect(self._remember_graph_state)
        self.add_logs_action.triggered.connect(self.source_control.choose_added_logs)
        self.start_action.triggered.connect(self.start_measurement)
        self.stop_action.triggered.connect(self.stop_measurement)
        self.filters.follow_toggled.connect(self._follow_toggled)
        self.trace.verticalScrollBar().valueChanged.connect(self._trace_scrolled)
        self.add_folder_action.triggered.connect(self.source_control.choose_added_folder)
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
        self.logs_panel.locate_requested.connect(self.source_control.locate_dialog)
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
        self.dbc_lookup_action.triggered.connect(self.show_dbc_lookup)
        self.dbc_lookup.plot_requested.connect(self.plot_signal)
        self.dbc_lookup.add_requested.connect(lambda: self._add_dbc_dialog(0))
        self.dbc_lookup.files_dropped.connect(self.add_dbcs)
        self.dbc_lookup.describe_drop = lambda files, others: self.dbc_panel.describe_drop(0, files, others, [])
        for panel in (self.dbc_panel, self.dbc_lookup):
            panel.files_refused.connect(self._report_not_dbc)
        self.lookup_window.visibility_changed.connect(lambda shown: shown and self.dbc_lookup.activate())
        self.signal_browser.add_selected.connect(self._plot_selected)
        # Ticking the panel also brings it to the front, as the search buttons do.
        self.signal_browser_action.triggered.connect(lambda shown: shown and self._open_signal_browser())
        self.pages.current_changed.connect(self._page_shown)
        self.new_graphics_action.triggered.connect(lambda: self.pages.add())
        self.pages.add_button.setDefaultAction(self.new_graphics_action)
        self.duplicate_graphics_action.triggered.connect(lambda: self._duplicate_page(self.pages.current))
        self.pages.duplicate_requested.connect(self._duplicate_page)
        self.pages.dropped.connect(self._dropped_on_tab)
        self.fit_action.triggered.connect(lambda: self.graph.fit())
        self.fit_x_action.triggered.connect(lambda: self.graph.fit_x())
        self.fit_y_action.triggered.connect(lambda: self.graph.fit_y())
        self.default_all_y_action.triggered.connect(lambda: self.signals.default_all_y())
        self.zoom_in_action.triggered.connect(lambda: self.graph.zoom(ZOOM_STEP))
        self.zoom_out_action.triggered.connect(lambda: self.graph.zoom(1 / ZOOM_STEP))
        # toggled, not triggered: ticking a button by code (a marker, a workspace) has to act too.
        for action in (self.cursor_action, self.cursors_action):
            action.toggled.connect(self._cursor_button_toggled)
        self.go_to_time_action.triggered.connect(self._choose_go_to_time)
        self.clear_filters_action.triggered.connect(lambda: self.filters.clear_filters())
        self.reset_layout_action.triggered.connect(lambda: self.reset_panel_layout())
        self.focus_action.toggled.connect(self.set_graphics_focus)
        self.normal_layout_action.triggered.connect(lambda: self.set_graphics_focus(False))
        self.undo_action.triggered.connect(lambda: self.undo_control.undo())
        self.pages.page_removed.connect(self.undo_control.forget_page)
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
        waiting = self.workspace_control.pending is not None and not restoring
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
        self.graph.go_to(seconds)  # shows t1 when no cursor was on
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
        self.dbc_lookup.update_language()
        self.marker_control.set_markers(self.marker_control.markers)
        key, parameters = self._status
        self._set_status(key, **parameters)
        self._update_extra_language()
        self._update_next_step()

    # -- state ---------------------------------------------------------------------

    def is_busy(self) -> bool:
        return bool((self.worker is not None and self.worker.active) or self.is_online())

    def has_running_task(self) -> bool:
        """A worker thread or a measurement is running, so closing the window would cut it short.

        Unlike :meth:`is_busy`, a worker whose thread has ended but whose result is still queued does not count.
        """
        return bool((self.worker is not None and self.worker.isRunning()) or self.is_online())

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
        for page in self.pages.pages:
            page.signals.set_limit(MAX_SIGNALS)
        self.logs.set_live(state)
        self.filters.follow_button.blockSignals(True)
        self.filters.follow_button.setChecked(True)
        self.filters.follow_button.blockSignals(False)
        self.filters.set_follow_available(True)
        self.busy_changed.emit(True)
        self._set_controls_enabled()

    def _online_stopped(self) -> None:
        # The capture leaves the screen first: lifting the cap redraws, and a live page decodes from the capture.
        self.logs.set_live(None)
        for page in self.pages.pages:
            page.signals.set_limit(None)
        self.filters.set_follow_available(False)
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
        # A floating Trace can resize before the next event loop turn, changing
        # the maximum after scrollToBottom without any user scrolling.
        self._set_follow(bar.value() >= bar.maximum())

    def _set_follow(self, on: bool) -> None:
        if self.is_online() and self._online.follow != on:
            self._online.follow = on
            self.filters.follow_button.blockSignals(True)
            self.filters.follow_button.setChecked(on)
            self.filters.follow_button.blockSignals(False)

    def stop_workers(self) -> None:
        # Nothing waiting may start while the running work winds down: its ``finished`` is still to be handled.
        self.source_control.drop_waiting()
        self._cancel_dbc_load()
        if self.is_online():
            self._online.stop(open_log=False)
        for worker in (self.worker, self.stats_worker, self.channel_worker, self.warm_worker, self.cleanup_worker,
                       self.decode_worker, self.expand_worker, self.condition.worker, self.sort_control.worker, self.dbc_worker,
                       *self.dbc_lookup.workers(), *self._retired):
            if worker and worker.isRunning():
                worker.cancelled.set()
                if worker is self.worker:
                    # A step that cannot be interrupted (a MAT save) may take long: destroying a running
                    # QThread aborts the process, with the file half written.
                    worker.wait()
                else:
                    worker.wait(5000)

    def wait_for_workers(self, timeout_ms: int = 5000) -> None:
        for worker in (self.worker, self.stats_worker, self.channel_worker, self.warm_worker, self.cleanup_worker,
                       self.decode_worker, self.expand_worker, self.condition.worker, self.sort_control.worker, self.dbc_worker,
                       *self.dbc_lookup.workers(), *self._retired):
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
            # ``log_path`` also remembers the last session's log for Reload: it is named only once something is open.
            shown = self.log_path if len(self.logs) or self.is_online() else ""
            name = Path(shown).name if shown else self._tr("No log loaded")
        self.file_label.setText(self._tr("{log}  ·  {count} DBC file(s)", log=name, count=dbcs))
        self.file_label.setToolTip("" if name == self._tr("No log loaded") else self.log_path)
        self._refresh_missing_button()
        self._refresh_dbc_errors()

    def _refresh_dbc_errors(self) -> None:
        """Say which assigned DBC files could not be read: their messages show undecoded like unknown IDs."""
        failed = self.view.database.failed if self.view is not None else {}
        # The view may still have the set from before a change; a file that is gone is reported as missing.
        errors = {path: failed[Path(path)] for path, _channel in self.dbc_assignments
                  if Path(path) in failed and Path(path).is_file()}
        if errors != self._dbc_errors:
            self._dbc_errors = errors
            self.dbc_panel.set_errors(errors)
        self.dbc_errors_button.setVisible(bool(errors))
        self.dbc_errors_button.setText(self._tr("DBC files not read: {count}", count=len(errors)))
        self.dbc_errors_button.setToolTip("\n".join(f"{Path(path).name}: {message}" for path, message in errors.items()))

    def _missing_files(self):
        """The files this window names that are not there (from its own state, not the workspace file)."""
        from can_toolbox.canlog.missing import MissingFile

        items = [MissingFile("dbc", path, int(channel)) for path, channel in self.dbc_assignments
                 if not Path(path).is_file()]
        items += [MissingFile("log", item.path) for item in self.logs.missing if item.reason == "not_found"]
        definitions = self.export_definitions
        if definitions and self.export_use_definitions and not Path(definitions).is_file():
            items.append(MissingFile("definitions", definitions))
        return items

    def _refresh_missing_button(self) -> None:
        items = self._missing_files()
        self.missing_button.setVisible(bool(items))
        self.missing_button.setText(self._tr("Missing files: {count}", count=len(items)))
        paths = os.linesep.join(item.path for item in items)
        self.missing_button.setToolTip(self._tr("Click to locate the files this workspace needs.") + os.linesep + paths)

    def _ask_missing_files(self, items, *, opening: bool):
        """The dialog for files that are not there: what to do with them (see ``MissingFilesDialog``), or
        ``None`` to stop. The tests replace this; an empty list goes on with everything still listed as missing."""
        if os.environ.get(MISSING_PROMPT_ENV, "1") == "0":
            return []
        dialog = MissingFilesDialog(self, items, self._binder, opening=opening)
        try:
            dialog.exec()
            choice, replacements = dialog.choice, dialog.replacements()
        finally:
            dialog.deleteLater()
        return replacements if choice == "open" else None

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
            elif item.kind == "definitions":
                self.export_definitions = replacement.path or ""
            elif replacement.path is None:
                self.logs.forget_missing([item.path])
            elif (missing := self.logs.find_missing(item.path)) is not None:
                located.append((missing, replacement.path))
        self.report_removed_logs(replacements)
        if dbc_changed:
            self.apply_databases()
        if located:
            self.locate_sources(located)
        self._update_file_label()

    def _set_controls_enabled(self) -> None:
        loaded = self.view is not None
        working = bool(self.worker is not None and self.worker.active)
        online = self.is_online()
        busy = working or online
        self.open_action.setEnabled(not busy)
        self.reload_action.setEnabled(not busy and bool(self.log_path) and Path(self.log_path).is_file())
        self.dbc_action.setEnabled(not working)
        self.dbc_panel.set_editable(not working)
        self.bitrates_action.setEnabled(loaded and not busy)
        self.export_action.setEnabled(loaded and not busy)
        self.new_workspace_action.setEnabled(not busy)
        self.open_workspace_action.setEnabled(not busy)
        # Without a log (none found, or none opened yet) the workspace is still worked on: its signal list, DBCs
        # and settings are edited and saved.
        self.save_workspace_action.setEnabled(not busy)
        # While a measurement runs the search, the signal list and the graph stay usable: they act on the capture.
        self.filters.set_controls_enabled(loaded and not working)
        self.trace_strip.setEnabled(not working)
        self.signal_browser.set_controls_enabled(loaded and not working)
        for action in self.graph_actions:
            action.setEnabled(loaded and not working)
        self.signal_panel.setEnabled(not working)
        self.info_action.setEnabled(not working)
        for action in (self.statistics_action, self.signal_search_action, self.go_to_time_action,
                       self.default_all_y_action, self.clear_filters_action):
            action.setEnabled(loaded and not working)
        self.undo_control.update_action()
        self.start_action.setEnabled(not busy)
        self.stop_action.setEnabled(online)
        self.add_dbc_action.setEnabled(not working)
        self._update_search_help()
        self.recent_menu.setEnabled(not busy and bool(self.recent_logs()))
        self.recent_workspaces_menu.setEnabled(not busy and bool(self._recent_workspaces.paths()))
        for action in (self.hardware_action, self.add_logs_action, self.add_folder_action, self.merge_date_time_action,
                       self.merge_timestamp_action, self.expand_all_action, self.collapse_all_action):
            action.setEnabled(not online)
        self._update_next_step()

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

    # The signal definitions of MAT signals / Dataset export: kept in the settings, saved in the workspace.

    @property
    def export_definitions(self) -> str:
        return self._settings.value(SETTINGS_PREFIX + "export_definitions", "", type=str)

    @export_definitions.setter
    def export_definitions(self, value: str) -> None:
        self._settings.setValue(SETTINGS_PREFIX + "export_definitions", value)
        self._refresh_missing_button()

    @property
    def export_use_definitions(self) -> bool:
        return self._settings.value(SETTINGS_PREFIX + "export_use_definitions", True, type=bool)

    @export_use_definitions.setter
    def export_use_definitions(self, value: bool) -> None:
        self._settings.setValue(SETTINGS_PREFIX + "export_use_definitions", bool(value))
        self._refresh_missing_button()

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
        stored = [item for item in self.dbc_assignments if not self.sample_control.is_sample(item[0])]
        self._settings.setValue(SETTINGS_PREFIX + "dbc_assignments", json.dumps(stored))

    def _restore_window_state(self) -> None:
        geometry = self._settings.value("window/geometry")
        if geometry:
            self.restoreGeometry(geometry)
        state = self._settings.value("window/state")
        for dock in self.panel_chrome:
            dock.setTitleBarWidget(None)  # a panel saved floating comes back in the system frame, where it was
        self._restored_layout = bool(state) and self.restoreState(state, STATE_VERSION)
        if self._restored_layout:
            for dock in (self.trace_dock, *self.panel_docks):
                dock.setProperty("placed", True)  # Qt put them back where the user left them
            self._trace_sized = not self.trace_dock.isFloating()
        # Stored with the state: a window closed while small must not start a wide session without them.
        stored = str(self._settings.value(AUTO_COLLAPSED_KEY, "", type=str))
        self._auto_hidden = set(stored.split()) if self._restored_layout else set()
        self._sync_dock_titles()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._laid_out:
            self._laid_out = True
            self._apply_compact(self.width())
            QTimer.singleShot(0, self._settle_floating)  # once the window has its place on screen
            if os.environ.get(WARM_UP_ENV, "1") != "0":
                QTimer.singleShot(0, self._warm_up)
                QTimer.singleShot(0, self._remove_legacy_cache)

    def _settle_floating(self) -> None:
        """The floating panels on screen at the start: placed on first use, else kept inside the screens."""
        for dock in (self.trace_dock, *self.panel_docks):
            if dock.isFloating() and not dock.isHidden():
                self._panel_visibility(dock, True)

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
        self._update_next_step()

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
            # The view lays itself out later: until then the scroll bar has the range of the old rows.
            self.trace.updateGeometries()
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

    def _cursor_button_toggled(self, _on: bool) -> None:
        if not getattr(self, "_ticking_cursors", False):
            self.set_cursor_mode(self._ticked_cursor_mode())

    def _ticked_cursor_mode(self) -> str:
        return "one" if self.cursor_action.isChecked() else "two" if self.cursors_action.isChecked() else "none"

    def _tick_cursor_actions(self, mode: str) -> None:
        """Show the graph's cursor mode on the two buttons without running them again.

        A flag, not ``blockSignals``: the action group follows its buttons through their ``changed`` signal, and a
        blocked button would leave it believing another one is on.
        """
        self._ticking_cursors = True
        try:
            for action, shown in ((self.cursor_action, mode == "one"), (self.cursors_action, mode == "two")):
                action.setChecked(shown)
        finally:
            self._ticking_cursors = False

    def _cursor_mode_changed(self, graph, mode: str) -> None:
        if graph is self.graph:
            self._tick_cursor_actions(mode)

    # -- loading -------------------------------------------------------------------

    def _choose_log(self) -> None:
        from PySide6.QtWidgets import QFileDialog

        log_path = self.sample_control.real_log_path()
        start = str(Path(log_path).parent) if log_path else ""
        paths, _ = QFileDialog.getOpenFileNames(self, self._tr("Open CAN log"), start, LOG_FILTER)
        if paths:
            self.open_logs(paths)

    def _assignments(self):
        from can_toolbox.canlog.database import DbcAssignment

        return [DbcAssignment(Path(path), channel) for path, channel in self.dbc_assignments]

    # -- sources -------------------------------------------------------------------

    def open_logs(self, paths) -> None:
        self.source_control.open_logs(paths)

    def open_log(self, path: str) -> None:
        self.source_control.open_log(path)

    def add_logs(self, paths, batch: bool = False) -> None:
        self.source_control.add_logs(paths, batch)

    def enable_only(self, entry) -> None:
        self.source_control.enable_only(entry)

    def enable_all(self) -> None:
        self.source_control.enable_all()

    def disable_sources(self, entries) -> None:
        self.source_control.disable_sources(entries)

    def set_source_enabled(self, entry, enabled: bool) -> None:
        self.source_control.set_source_enabled(entry, enabled)

    def set_merge_mode(self, mode: str) -> None:
        self.source_control.set_merge_mode(mode)

    def set_source_offset_text(self, entry, text: str) -> None:
        self.source_control.set_source_offset_text(entry, text)

    def set_source_offset(self, entry, offset_ns: int) -> None:
        self.source_control.set_source_offset(entry, offset_ns)

    def merge_notes(self) -> list[tuple[str, str]]:
        return self.source_control.merge_notes()

    def merge_entry_notes(self) -> dict:
        return self.source_control.merge_entry_notes()

    def locate_source(self, missing: MissingSource, path: str) -> bool:
        return self.source_control.locate_source(missing, path)

    def locate_sources(self, pairs: list[tuple[MissingSource, str]]) -> int:
        return self.source_control.locate_sources(pairs)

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

    def _show_current_view(self) -> None:
        """Bind the trace, the graph and the panels to what is on screen: one log, or the merged logs."""
        view = self.view
        if view is None:
            self._loaded_summary = {}
            self.sort_control.request(None, ())
            self.model.set_rows(None, None)
            self._clear_statistics()
            self._catalog = []
            self.signal_browser.populate([])
            self._refresh_graph()
            self.marker_control.refresh_view()
            self._refresh_pins()
            self._refresh_reference()
            self._update_file_label()
            self.source_control.update_merge_notice()
            self._set_controls_enabled()
            return
        state = self.logs.current
        active = self.logs.active
        shown = active or next(iter(self.logs.enabled_entries()), None)
        if shown is not None:
            self.log_path = shown.path
        if self.source_control.inherited is None:
            # Other data: the hidden tabs' own ranges and cursors belong to what was there before.
            for page in self.pages.pages:
                if page is not self.pages.current:
                    page.placed_range = page.placed_cursors = False
        if self.source_control.inherited is not None:
            # A change of settings: the new view opens where the old one was looking.
            state.graph_state, self.source_control.inherited = self.source_control.inherited, None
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
        self.source_control.update_merge_notice()
        # Last, so what they report (a reference that is gone) is not overwritten by the load status.
        self._refresh_pins()
        self._refresh_reference()
        self._refresh_detail()
        self._update_search_help()
        self._update_next_step()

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
            # The state may come from a longer view (a log that has been unticked): no cursor beyond the end.
            self.graph.restore_cursors(min(first, duration), min(second, duration), measure)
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
        self.source_control.inherited = state.graph_state if state is not None else None

    def apply_graph_settings(self) -> None:
        """Settings were saved: apply the graph and timestamp options to what is open."""
        from can_toolbox.ui.settings_dialog import cursor_width, fit_limit_s, line_width, time_digits

        self.set_line_width(line_width(self._settings))
        self.set_time_digits(time_digits(self._settings))
        for page in self.pages.pages:
            page.graph.set_cursor_width(cursor_width(self._settings))
            page.panel.refresh_values()  # Mean and Std decimals
        self.graph.set_time_bounds(self.duration(), fit_limit_s(self._settings))

    def set_line_width(self, width: int) -> None:
        """Every Graphics page draws its curves with it."""
        from can_toolbox.ui.settings_dialog import LINE_WIDTH_KEY

        self._settings.setValue(LINE_WIDTH_KEY, width)
        for page in self.pages.pages:
            page.graph.set_line_width(width)
        action = self._line_width_actions.get(width)
        if action is not None:
            action.setChecked(True)

    def set_time_digits(self, digits: int) -> None:
        """The trace, the pinned strip and every cursor readout use it."""
        from can_toolbox.ui.settings_dialog import TIME_DIGITS_KEY

        self._settings.setValue(TIME_DIGITS_KEY, digits)
        self.model.set_time_digits(digits)
        self.pinned_panel.model.set_time_digits(digits)
        for page in self.pages.pages:
            page.graph.set_time_digits(digits)
        action = self._time_digits_actions.get(digits)
        if action is not None:
            action.setChecked(True)

    def set_cursor_mode(self, mode: str) -> None:
        """Show no cursor (``"none"``), t1 (``"one"``) or t1 and t2 (``"two"``) on the graph on screen."""
        self.graph.set_cursor_mode(mode)
        self._tick_cursor_actions(self.graph.cursor_mode())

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

    def _exec_drop_menu(self, menu: QMenu, point):
        """Run the menu of a drop on a tab and return the chosen action; the tests replace this."""
        return menu.exec(point)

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
        self.graph.go_to(seconds)
        self._update_signal_values()

    def _retire_worker(self) -> None:
        """Keep a worker that is still running alive until it ends: it must never be dropped mid-run."""
        old = self.worker
        if old is not None and old.isRunning():
            old.cancelled.set()
            self._retired.append(old)
            old.finished.connect(lambda: self._retired.remove(old) if old in self._retired else None)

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
        lines += self._bitrate_notes(view)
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

    def show_dbc_lookup(self) -> None:
        """Open DBC Lookup full screen with the cursor in its find bar, the text of the last search selected."""
        self.lookup_window.showMaximized()
        self.lookup_window.raise_()
        self.lookup_window.activateWindow()
        self.dbc_lookup.activate()
        self.dbc_lookup.field.setFocus()
        self.dbc_lookup.field.selectAll()

    def _lookup_plot_blocker(self, ref) -> str | None:
        """Why DBC Lookup cannot draw ``ref`` now (a translation key), or None when it can."""
        if self.view is None:
            return "No log is open."
        if not self._in_log(ref):
            return "This message is not in the open log."
        return None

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
        self._dbc_load_error = ""
        if not len(self.logs) and not self.is_online():
            self._update_next_step()
            return
        from can_toolbox.canlog.database import LogDatabase, is_parsed

        assignments = self._assignments()
        if all(is_parsed(assignment.path) for assignment in assignments):
            self._use_database(LogDatabase.load(assignments))
            return
        generation = self._dbc_generation
        worker = Task(lambda task: LogDatabase.load(assignments, cancel=task.cancelled.is_set))
        worker.succeeded.connect(lambda database: self._on_dbc_loaded(worker, generation, database))
        worker.failed.connect(lambda message: self._on_dbc_failed(worker, generation, message))
        self.dbc_worker = worker
        self._status_before_dbc = self._status
        self._set_status(_LOADING_DBC)
        worker.start()
        self._update_next_step()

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
        self._refresh_dbc_errors()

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
        self._dbc_load_error = message
        self._set_status("Cannot load the DBC files: {error}", error=message)
        self._update_next_step()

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
        # Every Graphics tab shows the same cursors, also a tab without signals.
        cursors = tuple(self.graph.cursor_time) if active and self.graph.measuring else None
        dialog = ExportDialog(
            self, self._binder, settings=self._settings, duration=duration,
            cursors=cursors,
            filtered_count=len(view.rows), total_count=len(view.order),
            # The sample's own folder is the app's, not a place to leave exports in.
            folder=folder or str(Path.home() if self.sample_control.is_sample(log_path) else log_path.parent),
            base_name="merged_cut" if merged else f"{log_path.stem}_cut",
            dbc_paths=tuple((Path(path), int(channel)) for path, channel in self.dbc_assignments),
            definitions=self.export_definitions, use_definitions=self.export_use_definitions,
            selection=selection, view=view,
        )
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            job = dialog.job
        finally:
            dialog.deleteLater()
        self.export_definitions = str(job.definitions or "")
        self.export_use_definitions = job.use_definitions
        self.start_export(job, view)

    def start_progress(self, known: bool = True) -> None:
        """Show the progress bar from 0 %; ``known=False`` is for work that cannot say how far it is (a busy bar)."""
        self.progress.setRange(0, 1000 if known else 0)
        self.progress.setValue(0)
        self.progress.show()

    def start_export(self, job, view=None) -> None:
        """Run one export job off the GUI thread; the engine log goes to Log Info."""
        from can_toolbox.ui.logview.export_run import ExportRun

        self._retire_worker()
        self.export_run = ExportRun(self, job, self.view if view is None else view)
        self.worker = self.export_run.task
        self._engine_log = self.export_run.log
        self._export_warnings = []  # those of an earlier export are no longer what to act on
        self.open_folder_button.hide()
        # After the run's own report, so a read queued behind the export says what it is doing last.
        self.worker.finished.connect(partial(self.source_control.on_worker_finished, self.worker))
        self.start_progress(known=False)  # cutting the frames cannot say how far it is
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
        if result.warnings:
            self._set_status("Exported {count} frames to {count_files} file(s), {count_warnings} warning(s): see Log Info.",
                             count=f"{result.frames:,}", count_files=len(result.files),
                             count_warnings=len(result.warnings))
        else:
            self._set_status("Exported {count} frames to {count_files} file(s).",
                             count=f"{result.frames:,}", count_files=len(result.files))
        lines = [*self._engine_log, *(f"[!] {warning}" for warning in result.warnings)]
        if lines:
            self.info.appendPlainText("\n".join(str(line) for line in lines))
        self._export_warnings = list(result.warnings)
        self._update_next_step()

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
        self.source_control.reads.withdraw_locates([item.path for item in missing])

    def close_logs(self, entries) -> None:
        """Close logs; the newest of the rest becomes active, or nothing is shown. Missing logs are forgotten."""
        if self._blocked_online():
            return
        entries = list(entries)
        gone = [item for item in entries if isinstance(item, MissingSource)]
        closing = [item for item in entries if not isinstance(item, MissingSource)]
        # A closed log must not come back: every read of it still queued or running is dropped.
        self.source_control.reads.withdraw([entry.path for entry in closing])
        self._cancel_locates(gone)
        self.logs.forget_missing([item.path for item in gone])
        self.logs.close(closing)
        if self.logs.current is None:
            self._cancel_dbc_load()  # with no log open there is nothing for a pending DBC load to decode
            self._show_current_view()
        elif self.logs.merging:
            self.source_control.request_build()
        if not self.logs.merging:
            # A workspace still waiting for its merged view will not get it: it must not stay bound to its file.
            self.workspace_control.abandon_deferred(self._tr("a log was closed"))
        self._update_file_label()

    # -- workspace -----------------------------------------------------------------

    def current_workspace(self):
        return self.workspace_control.current()

    def is_dirty(self) -> bool:
        return self.workspace_control.is_dirty()

    def report_removed_logs(self, replacements) -> None:
        """Say which logs that were not found are no longer part of the workspace."""
        gone = [item.item.path for item in replacements if item.item.kind == "log" and item.path is None]
        if gone:
            note = self._tr("Not found, removed from the workspace: {paths}", paths=", ".join(gone))
            self._add_session_note(f"[!] {note}")
            self._set_status("Not found, removed from the workspace: {paths}", paths=", ".join(gone))

    def confirm_discard_workspace(self) -> bool:
        return self.workspace_control.confirm_discard()

    def new_workspace(self) -> bool:
        return self.workspace_control.new()

    def save_workspace(self, path: Path) -> bool:
        return self.workspace_control.save(path)

    def open_workspace(self, path: Path) -> None:
        self.workspace_control.open(path)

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
        frame = self._selected_frame()
        self.sort_control.invalidate()
        self.view.apply(self.current_filter())
        if self.is_online():
            self._show_online_trace()
            self._update_trace_strip()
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
            self._select_trace_at_cursor(frame=frame)
        self._stats_dirty = True
        self._refresh_statistics()
        self._show_filter_status()
        self._update_trace_strip()
        self.sort_control.request(self.view, sort_rows, sort_present)

    def _update_trace_strip(self) -> None:
        if hasattr(self, "trace_strip"):
            self.trace_strip.show_summary(summarize(self._trace_facts()))

    def _trace_facts(self) -> TraceFacts:
        online = self.is_online()
        failure = self.source_control.failure
        failed = (failure.name, failure.error) if failure is not None and failure.error and not online else None
        logs_off = 0 if online else len(self.logs) - len(self.logs.enabled_entries())
        view = self.view
        if view is None:
            return TraceFacts(logs_off=logs_off, failure=failed)
        filters, condition = self.filters, self.condition
        names, source = self.model.source_names, filters.source()
        pending = bool(condition.text) and condition.mask is None
        return TraceFacts(
            shown=True, fixed=filters.mode() == "fixed", online=online, rows=self.model.top_count(),
            matched=len(view.rows), total=len(view.frames), query=filters.frame_text(), condition=condition.text,
            channel=filters.channel(), source=names[source] if source is not None and source < len(names) else "",
            direction=filters.direction(), errors=filters.errors(), field_error=filters.field_error(),
            condition_busy=pending and condition.worker is not None,
            condition_error=condition.error if pending and condition.worker is None else "",
            logs_off=logs_off, failure=failed)

    def _trace_request(self, request: str) -> None:
        """A link of the Trace strip: switch the mode, open Logs, or take one restriction (or all) off."""
        filters = self.filters
        if request == "chronological":
            filters.mode_input.setCurrentIndex(filters.mode_input.findData("chronological"))
        elif request == "show_logs":
            self.open_panel(self.logs_dock)
        elif request == "clear_all":
            filters.clear_filters()
        elif request in ("query", "condition"):
            filters.clear_search()
        elif request == "channel":
            filters.set_channel(0)
        elif request == "source":
            filters.set_source(None)
        elif request == "direction":
            filters.set_direction("all")
        elif request == "errors":
            filters.set_errors(True)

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
            frame = self._selected_frame()
            self.model.set_rows(self.view, *self.sort_control.arrange(self.view.rows))
            self._select_trace_at_cursor(frame=frame)
        self._show_filter_status()

    def _apply_time_mode(self, *_args) -> None:
        mode = self.filters.time_mode()
        self.model.set_time_mode(mode)
        self.pinned_panel.model.set_time_mode(mode)

    def _focus_search(self) -> None:
        self.show_trace()
        self.filter_area.horizontalScrollBar().setValue(0)  # a narrow trace scrolls the row: show the field whole
        self.filters.search_input.setFocus()
        self.filters.search_input.selectAll()

    def _find(self, forward: bool) -> None:
        """Step to the next or previous frame the search matches (the search is a frame query or a condition)."""
        from can_toolbox.canlog.search import parse_search

        if self.view is None or self.model.rows is None:
            return
        text = self.filters.search()
        try:
            search = parse_search(text, regex=self.filters.filter_regex(), match_case=self.filters.filter_case(),
                                  whole_word=self.filters.filter_word())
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

    def _clear_statistics(self) -> None:
        """No log is open: both Statistics tables are empty, and a count still running for the log that closed is
        dropped when it ends."""
        for name in ("stats_worker", "channel_worker"):
            old = getattr(self, name)
            setattr(self, name, None)
            if old is not None and old.isRunning():
                old.cancelled.set()
                self._retired.append(old)
                old.finished.connect(lambda old=old: self._retired.remove(old) if old in self._retired else None)
        self.statistics.setRowCount(0)
        self.channel_statistics.setRowCount(0)
        self._label_statistics_tab()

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

    def _label_statistics_tab(self) -> None:
        """The Messages tab counts the frames the trace filter keeps: say so while it leaves some out."""
        view = self.view
        shown, total = (0, 0) if view is None else (len(view.rows), len(view.frames))
        filtered = shown != total
        self.statistics_tabs.setTabText(0, self._tr("Messages (filtered)" if filtered else "Messages"))
        self.statistics_tabs.setTabToolTip(0, self._tr(
            "Counts and cycle times of the {shown} of {total} frames the trace filter keeps.",
            shown=f"{shown:,}", total=f"{total:,}") if filtered else "")

    def _refresh_statistics(self) -> None:
        self._label_statistics_tab()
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
        worker = Task(lambda _task: view.statistics())
        worker.succeeded.connect(lambda stats: self._show_statistics(worker, stats))
        self.stats_worker = worker
        worker.start()

    def _show_statistics(self, worker, stats) -> None:
        if worker is self.stats_worker:  # a count for a log that has been replaced or closed is not shown
            fill_statistics(self.statistics, stats)

    # -- graphics ------------------------------------------------------------------

    def _reset_signals(self) -> None:
        """Rebuild the catalog for the active log and DBCs; keep the signal list as it is."""
        source = self.source
        self._catalog = source.catalog() if source is not None else []
        self.signal_browser.populate(self._catalog)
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
        wanted = [ref for ref in self.signals.refs_to_decode()
                  if ref not in entry.series and ref not in self._decoding and ref not in self._decode_queue]
        self._decode_queue.extend(dict.fromkeys(wanted))
        self._start_decode()

    def _start_decode(self) -> None:
        # A batch is outstanding until its ``finished`` has been delivered (``_decoding``), not just until its thread
        # ended: starting another worker then replaces ``decode_worker`` and drops the first one's results.
        if self._decoding or (self.decode_worker is not None and self.decode_worker.isRunning()) \
                or not self._decode_queue:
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
        self._mark_listed_signals()
        self.signal_panel.set_view_state(self.series_for, self._is_pending, tuple(self.graph.cursor_time),
                                         self.graph.measuring, self.graph.x_range())
        self._set_controls_enabled()
        self._request_decode()

    def _mark_listed_signals(self) -> None:
        """Tell the Signal Browser what the active Graphics tab lists, so a row is marked without searching it."""
        drawn = set(self.signals.visible_entries())
        self.signal_browser.tree.set_membership({entry.ref: entry in drawn for entry in self.signals.entries()})

    def _is_pending(self, ref) -> bool:
        """No samples yet, which is not the same as not being in the log: queued or being decoded."""
        return ref in self._decoding or ref in self._decode_queue

    def _update_signal_values(self) -> None:
        self.signal_panel.set_view_state(self.signal_panel.series_for, self.signal_panel.pending,
                                         tuple(self.graph.cursor_time), self.graph.measuring, self.graph.x_range())

    def _remove_selected_signals(self) -> None:
        self.signals.delete(*self.signal_panel.bulk_selection())

    def reset_panel_layout(self) -> None:
        """View → Reset Panel Layout: the panels and splitters as a new window has them. Only the layout: logs,
        DBCs, tabs, signals, markers and column widths stay."""
        floating_area = dict.fromkeys((self.logs_dock, self.dbc_dock, self.browser_dock),
                                      Qt.DockWidgetArea.LeftDockWidgetArea)
        for dock in self.panel_docks:
            dock.hide()
            dock.setFloating(False)  # addDockWidget also takes it out of a tab group
            self.addDockWidget(floating_area.get(dock, Qt.DockWidgetArea.RightDockWidgetArea), dock)
            dock.setFloating(True)
            dock.resize(*PANEL_SIZES[dock.objectName()])
            dock.setProperty("placed", False)  # opens in the middle of the window again
        self.trace_dock.setFloating(False)  # out of any tab group, then a window of its own again
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.trace_dock)
        self.trace_dock.setProperty("placed", True)  # not by _floated: it is placed below, once
        self.trace_dock.setFloating(True)
        self.trace_dock.show()
        self._place_panel(self.trace_dock)
        self._trace_sized = False
        self._auto_hidden.clear()
        self.set_graphics_focus(False)
        for page in self.pages.pages:
            page.space.reset()
        self._queue_dock_titles()
        self._set_status("Panel layout reset.")

    def _menu_shortcut_actions(self) -> list[QAction]:
        """Every menu action with a window-wide shortcut, menus and submenus of the menu bar."""
        found: list[QAction] = []
        pending = list(self.menuBar().actions())
        while pending:
            action = pending.pop(0)
            if action.menu() is not None:
                pending.extend(action.menu().actions())
            elif not action.shortcut().isEmpty() and action.shortcutContext() == Qt.ShortcutContext.WindowShortcut \
                    and action not in found:
                found.append(action)
        return found

    def show_trace(self) -> None:
        """Show the Trace panel and bring it to the front."""
        self.open_panel(self.trace_dock)

    def command_items(self) -> list:
        """What the command palette lists: the menu and graph actions, then the signals of the log's DBCs."""
        graph = self.graph
        graph_actions = [*self.graph_actions, *graph.toolbar.actions(), graph.save_image_action,
                         graph.copy_image_action, self.new_graphics_action, self.duplicate_graphics_action]
        tr = self._tr
        options = [(menu_path(tr("Trace"), tr("Display"), tr(title)), self._display_actions[(field, value)])
                   for field, title in (("id_hex", "ID"), ("data_hex", "Data"), ("symbolic", "Signal values"))
                   for value in (True, False)]
        for title, actions in (("Line Width", self._line_width_actions),
                               ("Timestamp Decimals", self._time_digits_actions)):
            options += [(menu_path(tr("Settings"), tr(title)), action) for action in actions.values()]
        items = action_items(self, [*((tr("Graphics"), action) for action in graph_actions),
                                    (tr("Trace"), self.detail_action), *options],
                             skip=(self.palette_action,))
        if self.view is not None:
            items += signal_items(self._catalog, self.plot_signal)
        return items

    def open_command_palette(self) -> CommandPalette:
        """Under the search field of the menu bar, whichever panel has the focus."""
        palette = CommandPalette(self, self.command_items(), self._tr)
        palette.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        palette.open_below(self.command_search.field, self)
        return palette

    def _open_signal_browser(self) -> None:
        self.open_panel(self.browser_dock)

    def _signals_capped(self, page) -> None:
        """Say that not every signal asked for is drawn: in the status bar and beside the graph's buttons."""
        message = "While measuring, a Graphics tab draws at most {count} signals; the others stay in the list."
        self._set_status(message, count=MAX_SIGNALS)
        page.graph.show_notice(message, count=MAX_SIGNALS)

    def _plot_state(self, ref) -> str:
        """What plotting ``ref`` would do: "no_log", "drawn" or "hidden" (listed already), "missing" or "add"."""
        if self.view is None:
            return "no_log"
        entry = self.signals.entry_for(ref)
        if entry is not None:
            return "drawn" if entry in self.signals.visible_entries() else "hidden"
        return "add" if self._in_log(ref) else "missing"

    def plot_signal(self, ref, quiet: bool = False) -> None:
        """Add ``ref`` to the signal list, in the group the panel has selected."""
        state = self._plot_state(ref)
        if state != "add":
            if not quiet:
                if state == "drawn":
                    self._set_status("{signal} is already in the list.", signal=ref.signal)
                elif state == "hidden" and self.signals.limit is not None:
                    self._set_status("{signal} is listed but not drawn: tick or select it in the signal list "
                                     "(at most {count} per tab while measuring).", signal=ref.signal, count=MAX_SIGNALS)
                elif state == "hidden":
                    self._set_status("{signal} is listed but not drawn: tick or select it in the signal list.",
                                     signal=ref.signal)
                elif state == "missing":
                    self._set_status("Cannot plot {signal}: not in this log", signal=ref.signal)
            return
        # The row shows at once; its lane follows when the worker has decoded it.
        self.graph.reveal(ref)  # its lane may be far down a long stack
        self.signals.add(ref, self.signal_panel.current_group())

    def _plot_refs(self, refs) -> None:
        with self.signals.batch():
            for ref in refs:
                self.plot_signal(ref)

    def _message_refs(self, drop) -> list:
        """The signals of a dragged message that the log on screen has."""
        from can_toolbox.canlog.refs import SignalRef

        refs = [SignalRef(drop.channel, drop.key, drop.message, name).follow() for name in drop.signals]
        return [ref for ref in refs if self._in_log(ref)]

    def _plot_messages(self, drops) -> None:
        """Messages dragged from the trace: each one's signals go into a group named after it."""
        if self.view is None:
            return
        with self.signals.batch():
            for drop in drops:
                wanted = self._message_refs(drop)
                _group, added = self.signals.add_message(drop.message, wanted)
                if not wanted:
                    self._set_status("Cannot plot {message}: not in this log", message=drop.message)
                elif not added:
                    self._set_status("All signals of {message} are already in the list.", message=drop.message)
                elif all(entry.visible for entry in added):  # otherwise the status says how many can be drawn
                    self._set_status("Added {count} signals of {message}.", count=len(added), message=drop.message)

    # -- between Graphics tabs ---------------------------------------------------

    def _transfer_signals(self, source: GraphPage, target: GraphPage | None, move: bool,
                          entries=None, groups=None) -> None:
        """Copy or move signals of ``source`` (the selected rows unless given) to ``target`` (None: a new tab)."""
        if source not in self.pages.pages or (target is not None and target not in self.pages.pages):
            return  # closed while a menu was open
        if entries is None or groups is None:
            entries, groups = source.panel.bulk_selection()
        if not entries and not groups:
            return
        if target is None:
            target = self.pages.add(activate=False)
        taken, listed = target.signals.take(source.signals, entries, groups, move=move)
        title = self.pages.title(target)
        if listed and move:
            self._set_status("Moved {count} signals to {tab}; {listed} listed there already stay here.",
                             count=taken, tab=title, listed=listed)
        elif listed:
            self._set_status("Copied {count} signals to {tab}; {listed} are listed there already.",
                             count=taken, tab=title, listed=listed)
        elif move:
            self._set_status("Moved {count} signals to {tab}.", count=taken, tab=title)
        else:
            self._set_status("Copied {count} signals to {tab}.", count=taken, tab=title)

    def _duplicate_page(self, page: GraphPage) -> GraphPage:
        """A copy of a tab with its groups, colours, ticks and Y ranges, opened on the same time."""
        self.pages.set_current(page)
        name = self._tr("{name} copy", name=page.name) if page.name else ""
        copy = self.pages.add(name)
        copy.signals.copy_from(page.signals)
        return copy

    def _dropped_on_tab(self, page: GraphPage, mime, source, position) -> None:
        """Signals dropped on a tab: from a signal list they are copied or moved, from elsewhere they are added."""
        from can_toolbox.ui.graphics import messages_from_mime, refs_from_mime

        # The mime data is gone once the drag ends: take what is needed now, and do the rest after it.
        origin = next((other for other in self.pages.pages if other.panel.view is source), None)
        if origin is not None:
            if origin is not page:
                rows = origin.panel.bulk_selection()
                QTimer.singleShot(0, lambda: self._ask_drop_on_tab(origin, page, rows, position))
            return
        refs, drops = refs_from_mime(mime), messages_from_mime(mime)

        def add() -> None:
            if page in self.pages.pages:
                self.pages.set_current(page)
                self._plot_messages(drops)
                self._plot_refs(refs)

        QTimer.singleShot(0, add)

    def _ask_drop_on_tab(self, source: GraphPage, target: GraphPage, rows, position) -> None:
        """Copy Here or Move Here; closing the menu does neither."""
        menu = QMenu(self)
        copy_action = menu.addAction(self._tr("Copy Here"))
        move_action = menu.addAction(self._tr("Move Here"))
        menu.addSeparator()
        menu.addAction(self._tr("Cancel"))
        chosen = self._exec_drop_menu(menu, position)
        if chosen in (copy_action, move_action):
            self._transfer_signals(source, target, chosen is move_action, *rows)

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

    def _selected_frame(self) -> int | None:
        """Chronological: the frame-table row of the selected frame of the view on screen, else ``None``."""
        current = self.trace.currentIndex()
        if self._fixed is not None or self.model.view is not self.view or not current.isValid():
            return None
        position = self.model.frame_position(current)
        return None if position is None else self.model.frame_row(position)

    def _base_position(self, frame: int | None, seconds: float | None) -> int:
        """Where to select in ``view.rows``: ``frame`` while it is listed and cursor 1 is on it (others may share
        its time stamp), otherwise the last frame at or before the cursor."""
        import numpy as np

        view = self.view
        at = self.graph.cursor_time[0] if seconds is None else seconds
        if frame is not None:
            time_ns = int(view.frames.time_ns[frame])
            if (time_ns - view.origin_ns) / 1e9 == at:
                first, end = np.searchsorted(view.row_times, [time_ns, time_ns + 1])
                found = np.flatnonzero(view.rows[first:end] == frame)
                if len(found):
                    return int(first + found[0])
        return view.position_at_time(self._cursor_ns(seconds))

    def _select_trace_at_cursor(self, seconds: float | None = None, *, frame: int | None = None) -> None:
        """Chronological: select the last frame at or before cursor 1 and scroll it to the middle.

        ``frame`` is the frame that was selected before the trace was listed again; it stays selected.
        """
        if self.is_online():
            return
        if self.view is None or not self.model.top_count():
            return
        position = self.sort_control.trace_position(self._base_position(frame, seconds))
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

    def _file_drop(self, paths) -> FileDrop:
        """What dropping ``paths`` would do now; the preview and the drop both read it."""
        drop = plan_files(paths, online=self.is_online(), busy=self.is_busy(),
                          assigned=[path for path, _channel in self.dbc_assignments])
        if drop.logs and self.sample_control.would_leave(drop.logs) and self.sample_control.leave_blocked():
            drop = drop.refuse_logs(BUSY)
        return drop

    def _preview_files(self, paths) -> bool:
        """Show over the window what dropping ``paths`` would do; ``False`` when it would do nothing."""
        drop = self._file_drop(paths)
        added = (*drop.logs, drop.folder) if drop.folder else drop.logs
        lines = describe_files(
            drop, self._tr, is_open=lambda path: self.logs.find(path) is not None,
            others_open=bool(len(self.logs)) or self.source_control.reads.running is not None,
            leaves_sample=self.sample_control.would_leave(added))
        self._drop_overlay.show_lines(lines, not drop.accepted)
        return drop.accepted

    def dragEnterEvent(self, event) -> None:
        paths = local_paths(event.mimeData())
        if not paths:
            event.ignore()
            return
        self._takes_files = self._preview_files(paths)
        # Accepted even when nothing would be taken: only then do the moves come here to be refused.
        event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:
        if local_paths(event.mimeData()) and self._takes_files:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:
        self._drop_overlay.clear()
        paths = local_paths(event.mimeData())
        if not paths:
            event.ignore()
            return
        drop = self._file_drop(paths)
        if not drop.accepted:
            self._report_rejected(drop.rejected)
            event.ignore()
            return
        event.acceptProposedAction()
        if drop.workspace:
            self.open_workspace(Path(drop.workspace))
        else:
            # A sample session is closed before the DBC files are added, so they are not assigned to it.
            if drop.logs and not self.sample_control.leave_for(drop.logs):
                return
            if drop.dbcs:
                self.dbcs.add(drop.dbcs, 0)
            if drop.logs:
                self.open_logs(drop.logs)
            elif drop.dbcs or drop.reread:
                self.apply_databases()
            if drop.folder:
                # The dialog asks about subfolders and counts the logs; it opens once the drop has ended, so
                # the program that dragged the folder is not held up by a modal dialog.
                QTimer.singleShot(0, lambda folder=drop.folder: self.source_control.choose_added_folder(folder))
        self._report_rejected(drop.rejected)

    def _report_rejected(self, rejected) -> None:
        """Keep what a drop left out in the status bar and, past the next status, in Log Info."""
        if not rejected:
            return
        files = "; ".join(rejected_text(rejected, self._tr))
        self._add_session_note("[!] " + self._tr("Dropped but not added. {files}", files=files))
        self._set_status("Dropped but not added. {files}", files=files)

    def _report_not_dbc(self, names) -> None:
        """Files dropped with DBC files on a place that only takes DBC files."""
        self._report_rejected([(name, "only DBC files here") for name in names])

    def _describe_signal_drop(self, mime) -> tuple[list[str], bool]:
        """The preview of signals and messages dragged onto the graph, and whether the drop would add any."""
        from can_toolbox.ui.graphics import messages_from_mime, refs_from_mime

        tr = self._tr
        if self.view is None:
            return [tr("Open a log first.")], False
        lines = []
        planned: set = set()  # messages are added first: their signals are listed when the single ones follow
        for drop in messages_from_mime(mime):
            wanted = self._message_refs(drop)
            fresh = [ref for ref in wanted if ref not in planned and self.signals.entry_for(ref) is None]
            planned.update(fresh)
            if fresh:
                lines.append(tr("Add {count} signals of {message} as a group", count=len(fresh), message=drop.message))
            elif wanted:
                lines.append(tr("All signals of {message} are already in the list.", message=drop.message))
            else:
                lines.append(tr("Cannot plot {message}: not in this log", message=drop.message))
        states: dict[str, list[str]] = {}
        for ref in dict.fromkeys(refs_from_mime(mime)):
            if ref not in planned:
                states.setdefault(self._plot_state(ref), []).append(ref.signal)
        single = states.get("add", [])
        if single:
            group = self.signal_panel.current_group()
            names = name_list(single, tr)
            lines.append(tr("Plot in this Graphics tab: {names}", names=names) if group is None
                         else tr("Plot in group {group}: {names}", group=group.name, names=names))
        total = len(planned) + len(single)
        lines += draw_limit_lines(self.signals, total, tr)
        for state, key in (("drawn", "Already in the list: {names}"), ("hidden", "Listed but not drawn: {names}"),
                           ("missing", "Not in this log: {names}")):
            if state in states:
                lines.append(tr(key, names=name_list(states[state], tr)))
        return lines, bool(total)

    # -- shutdown ------------------------------------------------------------------

    def closeEvent(self, event) -> None:
        self._save_window_state()
        self.lookup_window.close()  # it has no parent: it would keep the application alive and not save its size
        self._closing = True
        self._decode_queue.clear()
        self._cancel_dbc_load()
        if self.is_busy():
            self.stop_workers()
        # The condition's evaluation and the ones it retired are not "busy" work, but a QThread
        # destroyed while it runs aborts the process too.
        for worker in (self.decode_worker, self.stats_worker, self.channel_worker, self.expand_worker,
                       self.condition.worker, self.sort_control.worker, self.dbc_worker,
                       *self.dbc_lookup.workers(), *self._retired):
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
