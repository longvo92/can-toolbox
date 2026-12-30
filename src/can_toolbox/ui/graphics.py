"""Graphics window for the Log Viewer: stacked signal plots with measurement cursors."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QEvent, QMimeData, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QFontMetrics, QImage, QKeySequence, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QProgressBar,
    QPushButton,
    QScrollBar,
    QSizePolicy,
    QToolBar,
    QToolButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from can_toolbox.canlog.refs import SignalRef
from can_toolbox.canlog.workspace import YRange
from can_toolbox.ui import theme as app_theme
from can_toolbox.ui.drop_preview import DropPreview
from can_toolbox.ui.graph_axis import SignalAxis
from can_toolbox.ui.graph_markers import (
    GRAB_DISTANCE_PX,
    MARKER_BAR_HEIGHT,
    MarkerBar,
    MarkerLines,
    MarkerMark,
)
from can_toolbox.ui.logview.guidance import ACTIONS, Facts, Guidance, guidance
from can_toolbox.ui.widgets import TextBinder

SIGNAL_MIME = "application/x-can-toolbox-signal"
MESSAGE_MIME = "application/x-can-toolbox-message"
# A lane is never lower than this while there are more lanes than fit: the lanes scroll instead.
LANE_MIN_PX = 72
# Plots kept ready beside the ones on screen, so scrolling gives an existing plot new signals instead of building one.
LANE_BUFFER = 4
# The canvas height assumed before the panel has ever been shown.
UNSHOWN_HEIGHT = 720
NOTICE_MS = 3000
READOUT_MARGINS = (8, 2, 8, 2)  # the cursor readout's contents margins: left, top, right, bottom
TOOLBAR_MIN_WIDTH = 220  # pixels the graph buttons keep beside the readout before the readout moves under them
# A one-lane group draws at most this many signals over each other; the rest stay in the list.
MAX_CURVES_PER_LANE = 16
# A press on a marker flag becomes a drag after the mouse moved this many pixels.
DRAG_START_PX = 3
# Every lane's axis is as wide as the widest one needs (so the time axes line up), between these.
AXIS_MIN_WIDTH = 90
AXIS_MAX_WIDTH = 220
LINE_WIDTHS = (1, 2, 3, 4)
DEFAULT_LINE_WIDTH = 2
DEFAULT_TIME_DIGITS = 3  # decimals of the cursor times; the window passes the View menu's choice
# The cursor lines keep their own width: a curve and a measurement line are read differently.
CURSOR_WIDTHS = (1, 2, 3, 4)
DEFAULT_CURSOR_WIDTH = 2
# Sample markers show only while the median gap between neighbours on screen is at least this many marker
# sizes: denser, they merge into a bar that hides the curve and costs a lot to draw.
SAMPLE_GAP_FACTOR = 2


# CANoe-style time axis: a new log opens on its last INITIAL_WINDOW_S seconds, and
# Fit never shows more than FIT_LIMIT_S at once (both are user settings).
DEFAULT_INITIAL_WINDOW_S = 50.0
DEFAULT_FIT_LIMIT_S = 1000.0
# Room left beside the log's ends, as a share of what Fit shows, so a cursor
# parked on the last frame is still visible.
EDGE_PADDING = 0.02
# The time scroll bar counts milliseconds.
SCROLL_UNITS_PER_S = 1000


# Without a laid-out view box (hidden, offscreen) curves are binned for this many columns.
FALLBACK_COLUMNS = 1000
_BAR_EVENTS = (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease,
               QEvent.Type.MouseButtonDblClick, QEvent.Type.MouseMove)
_DRAG_HANDLERS = {QEvent.Type.DragEnter: "dragEnterEvent", QEvent.Type.DragMove: "dragMoveEvent",
                  QEvent.Type.Drop: "dropEvent"}
# A missed-sample hold is dashed once it is this wide on screen; narrower, no dash
# would show, and Qt spends seconds dashing thousands of sub-pixel stretches.
MIN_DASH_PX = 6
# The backdrop of a marker label: the plot background, this opaque out of 255, so a curve behind it still
# shows through but the text stays readable.
LABEL_BACKDROP_ALPHA = 200
# Mouse-move events handled per second (the marker strip's tooltip, the cursor value label).
HOVER_RATE_HZ = 30
# The value label of a measurement cursor shows once the mouse rested this long within CURSOR_LABEL_PX
# screen pixels of the cursor line.
CURSOR_LABEL_DELAY_MS = 400
CURSOR_LABEL_PX = 8
# Room between a cursor line and its value label.
CURSOR_LABEL_GAP_PX = 4


def visible_gaps(times: np.ndarray, gaps: np.ndarray, low: float, high: float, min_width: float) -> np.ndarray:
    """The gaps whose hold reaches into ``low``..``high`` and spans ``min_width`` seconds or more."""
    if not len(gaps):
        return gaps
    begin, end = times[gaps], times[gaps + 1]
    return gaps[(end > low) & (begin < high) & (end - begin >= min_width)]


def display_path(times: np.ndarray, values: np.ndarray, gaps: np.ndarray,
                 low: float, high: float, columns: int):
    """``(x, y)`` for a ``stepMode="right"`` curve of what lies between ``low`` and ``high``.

    The sample before ``low`` and the one after ``high`` are kept: their holds
    cross the edges of the view. The hold of every gap sample is broken with a
    NaN point, so a missed-sample stretch is never drawn solid (the dashed
    item draws it). Beyond two samples per pixel column the samples are binned
    by column, not by index: each column keeps its max, min and last value at
    the time of its first sample, so a gap wider than a column stays a gap.
    """
    count = len(times)
    if not count:
        return np.zeros(0), np.zeros(0)
    start = max(int(np.searchsorted(times, low, side="right")) - 1, 0)
    stop = min(int(np.searchsorted(times, high, side="left")) + 1, count)
    t, v = times[start:stop], values[start:stop]
    # Gap samples whose next sample is in the slice; the hold of the last point is never drawn.
    local = gaps[(gaps >= start) & (gaps < stop - 1)] - start
    if len(t) <= 2 * columns or high <= low:
        return np.insert(t, local + 1, t[local]), np.insert(v.astype(float), local + 1, np.nan)
    column = np.clip(((t - low) * (columns / (high - low))).astype(np.int64), -1, columns)
    firsts = np.concatenate(([0], np.flatnonzero(np.diff(column)) + 1))
    lasts = np.append(firsts[1:], len(t)) - 1
    x = np.repeat(t[firsts], 3)
    y = np.empty(3 * len(firsts))
    y[0::3] = np.maximum.reduceat(v, firsts)
    y[1::3] = np.minimum.reduceat(v, firsts)
    y[2::3] = v[lasts]
    if not len(local):
        return x, y
    # One break per column holding a gap sample, at the last such sample.
    bins = np.searchsorted(firsts, local, side="right") - 1
    bins, last_gap = np.unique(bins[::-1], return_index=True)
    breaks = local[len(local) - 1 - last_gap]
    return np.insert(x, 3 * (bins + 1), t[breaks]), np.insert(y, 3 * (bins + 1), np.nan)


def gap_path(times: np.ndarray, values: np.ndarray, gaps: np.ndarray):
    """The holds over ``gaps`` and the step that ends them, NaN-separated: ``(x, y)``."""
    x = np.empty(4 * len(gaps))
    y = np.empty(4 * len(gaps))
    x[0::4], x[1::4], x[2::4], x[3::4] = times[gaps], times[gaps + 1], times[gaps + 1], times[gaps + 1]
    y[0::4] = y[1::4] = values[gaps]
    y[2::4], y[3::4] = values[gaps + 1], np.nan
    return x, y


pg.setConfigOptions(antialias=False)


def _as_payload(ref: SignalRef) -> dict:
    return {"channel": ref.channel, "key": ref.key, "message": ref.message, "signal": ref.signal}


def _as_ref(payload: dict) -> SignalRef:
    return SignalRef(int(payload["channel"]), int(payload["key"]), str(payload["message"]), str(payload["signal"]))


def refs_to_mime(refs) -> QMimeData:
    """Carry one or many signals; the payload is a list."""
    data = QMimeData()
    data.setData(SIGNAL_MIME, json.dumps([_as_payload(ref) for ref in refs]).encode())
    return data


def refs_from_mime(data: QMimeData) -> list[SignalRef]:
    """Read a dropped payload, list or the single object older versions sent."""
    if not data.hasFormat(SIGNAL_MIME):
        return []
    try:
        payload = json.loads(bytes(data.data(SIGNAL_MIME)).decode())
    except ValueError:
        return []
    items = payload if isinstance(payload, list) else [payload]
    try:
        return [_as_ref(item) for item in items]
    except (KeyError, TypeError, ValueError):
        return []


@dataclass(frozen=True)
class MessageDrop:
    """A trace message row dragged out: its signals go into a group named after the message."""

    channel: int
    key: int
    message: str
    signals: tuple[str, ...]


def messages_to_mime(messages, data: QMimeData | None = None) -> QMimeData:
    """Carry whole messages; added to ``data`` when given (a drag may hold signals too)."""
    data = QMimeData() if data is None else data
    payload = [{"channel": item.channel, "key": item.key, "message": item.message, "signals": list(item.signals)}
               for item in messages]
    data.setData(MESSAGE_MIME, json.dumps(payload).encode())
    return data


def messages_from_mime(data: QMimeData) -> list[MessageDrop]:
    """Read a dropped payload; empty when there is none or it is not what ``messages_to_mime`` writes."""
    if not data.hasFormat(MESSAGE_MIME):
        return []
    try:
        payload = json.loads(bytes(data.data(MESSAGE_MIME)).decode())
        return [MessageDrop(int(item["channel"]), int(item["key"]), str(item["message"]),
                            tuple(str(name) for name in item["signals"])) for item in payload]
    except (ValueError, KeyError, TypeError):
        return []


def ref_to_mime(ref: SignalRef) -> QMimeData:
    return refs_to_mime([ref])


def ref_from_mime(data: QMimeData) -> SignalRef | None:
    refs = refs_from_mime(data)
    return refs[0] if refs else None


def _extremes(series) -> tuple[float, ...]:
    """The smallest and largest value of a series, for sizing its axis (nothing when it has no sample)."""
    values = series.values
    if not len(values) or np.isnan(values).all():
        return ()
    return (float(np.nanmin(values)), float(np.nanmax(values)))


def _table_covers(series) -> bool:
    """Whether a series' value table names every value it takes: only then do texts replace the axis numbers (a
    sparse table on a continuous signal, such as ``{0: "Init"}``, keeps its numbers)."""
    if not series.choices or not len(series.values):
        return False
    named = {round(raw * series.scale + series.offset, 9) for raw in series.choices}
    return all(round(float(value), 9) in named for value in np.unique(series.values))


def lane_title(series) -> str:
    """The full name of a lane's signal with its unit: what the axis tooltip and the cursor label show first."""
    return f"{series.label} [{series.unit}]" if series.unit else series.label


def _value_text(series, seconds: float, tr) -> str:
    return tr("no sample") if series.value_at(seconds) is None else series.text_at(seconds)


def cursor_readout_text(mode: str, first: float, second: float, digits: int, tr) -> str:
    """The cursor times as the toolbar and a saved image show them: t1, t2 and Δt of the shown cursors.

    ``mode`` is the graph's cursor mode: ``"one"`` reads t1, ``"two"`` reads t1, t2 and Δt, ``"none"`` nothing.
    """
    if mode == "one":
        return tr("t1 = {t1} s", t1=f"{first:.{digits}f}")
    if mode == "two":
        return "   ".join((tr("t1 = {t1} s", t1=f"{first:.{digits}f}"), tr("t2 = {t2} s", t2=f"{second:.{digits}f}"),
                           tr("Δt = {delta} s", delta=f"{second - first:.{digits}f}")))
    return ""


def marker_value_text(name: str, series_list, seconds: float, tr) -> str:
    """The marker's name, then ``signal [unit]: value`` for every signal shown, at the marker's time."""
    lines = [name] if name else []
    lines += [f"{lane_title(series)}: {_value_text(series, seconds, tr)}" for series in series_list]
    return "\n".join(lines)


def cursor_value_text(series_list, seconds: float, tr) -> str:
    """What the value label of a cursor at ``seconds`` shows for a lane drawing ``series_list``.

    ``tr`` translates a key with its parameters (``TextBinder.tr``). One signal: its name, then the value held
    at ``seconds`` ("no sample" before the first sample or for an empty signal); a signal with a value table
    also shows the plain number behind the named value, as the signal panel's y column does. Several signals
    (a one-lane group): one ``name: value`` line each.
    """
    if len(series_list) != 1:
        return "\n".join(f"{lane_title(series)}: {_value_text(series, seconds, tr)}" for series in series_list)
    series = series_list[0]
    lines = [lane_title(series), _value_text(series, seconds, tr)]
    value = series.value_at(seconds)
    if value is not None and series.choices:
        lines.append(tr("y = {y}", y=f"{value:.6g}"))
    return "\n".join(lines)


def _axes_height(plot) -> float:
    """The height a lane's top and bottom axes take from its plot."""
    height = 0.0
    for name in ("top", "bottom"):
        axis = plot.getAxis(name)
        if axis.isVisible():
            height += axis.effectiveSizeHint(Qt.SizeHint.PreferredSize).height()
    return height


def _has_signals(mime) -> bool:
    return mime.hasFormat(SIGNAL_MIME) or mime.hasFormat(MESSAGE_MIME)


class _DropArea(pg.GraphicsLayoutWidget):
    dropped = Signal(list)
    messages_dropped = Signal(list)
    left = Signal()
    resized = Signal()

    def __init__(self, preview: Callable[[QMimeData], bool]) -> None:
        super().__init__()
        self.setAcceptDrops(True)
        self._preview = preview  # shows what dropping a payload would do; True when it would add something
        self._takes = False

    def leaveEvent(self, event) -> None:
        super().leaveEvent(event)
        self.left.emit()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.resized.emit()

    def dragEnterEvent(self, event) -> None:
        if not _has_signals(event.mimeData()):
            event.ignore()
            return
        self._takes = self._preview(event.mimeData())
        # Accepted even when nothing would be added: only then do the moves come here to be refused.
        event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:
        if _has_signals(event.mimeData()) and self._takes:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event) -> None:
        event.accept()  # the preview clears itself; the view's own handler expects a drag it has seen

    def dropEvent(self, event) -> None:
        refs = refs_from_mime(event.mimeData())
        drops = messages_from_mime(event.mimeData())
        if drops:
            self.messages_dropped.emit(drops)
        if refs:
            self.dropped.emit(refs)
        if refs or drops:
            event.acceptProposedAction()


def samples_fit(times, start: int, stop: int, low: float, high: float, width_px: float, symbol_px: float) -> bool:
    """Whether the markers of ``times[start:stop]`` stay apart on a plot ``width_px`` wide showing low..high.

    The median gap decides, so a few outliers (a burst, a hole) do not.
    """
    count = stop - start
    if count < 1 or high <= low or count > width_px:
        return False
    if count == 1:
        return True  # alone in view: the marker is what shows where it is
    gap = float(np.median(np.diff(times[start:stop])))
    return gap * width_px / (high - low) >= SAMPLE_GAP_FACTOR * symbol_px


class _LaneViewBox(pg.ViewBox):
    """A lane's view box: a right click (not a drag) asks the graph for the lane's menu."""

    menu_requested = Signal(object)  # the global position of the click

    def menuEnabled(self) -> bool:
        return True

    def raiseContextMenu(self, ev) -> None:
        self.menu_requested.emit(ev.screenPos().toPoint())


@dataclass(frozen=True, eq=False)
class LanePlan:
    """What one lane draws: its owner, the (entry, series) pairs that have samples, and its Y range."""

    owner: object
    members: tuple[tuple[object, object], ...]   # (Entry, SignalSeries), at most MAX_CURVES_PER_LANE
    y_range: YRange = YRange()
    left_out: int = 0   # signals of a one-lane group past MAX_CURVES_PER_LANE; the lane says so


@dataclass
class _Curve:
    """The items of one signal in a lane."""

    entry: object
    series: object  # SignalSeries
    gaps: np.ndarray
    curve: pg.PlotDataItem
    dashed: pg.PlotDataItem | None
    markers: pg.PlotDataItem
    marked: bool = False  # the markers item holds points


@dataclass(eq=False)
class _LaneView:
    """Everything drawn for one lane (a signal, or a one-lane group); kept across list changes so its
    plot is never rebuilt."""

    owner: object
    members: tuple[tuple[object, object], ...]   # (Entry, SignalSeries) as drawn
    plot: pg.PlotItem
    curves: list[_Curve]
    cursors: tuple[pg.InfiniteLine, pg.InfiniteLine]
    markers: MarkerLines | None = None
    # The Y range the lane was last given (Auto or Fixed); applied again only when it changes.
    y_range: YRange | None = None
    # What the axis was last told to show; it is told again only when that changes.
    label: tuple | None = None
    left_out: int = 0

    @property
    def entry(self):
        """The first signal of the lane."""
        return self.members[0][0]

    @property
    def series(self):
        """The series of the first signal of the lane."""
        return self.members[0][1]


class GraphPanel(QWidget):
    """Stacked plots, one per signal, sharing the time axis of the trace (seconds from the first frame)."""

    cursor_moved = Signal(float)
    signal_dropped = Signal(list)
    messages_dropped = Signal(list)
    cursor_mode_changed = Signal(str)  # "none", "one" or "two"
    remove_requested = Signal()
    clear_requested = Signal()
    range_changed = Signal(float, float)
    cursors_changed = Signal()
    samples_toggled = Signal(bool)
    # The marker strip: a double-click asks for a marker at a time, a drag ends on a time, a right-click
    # asks for a menu (marker id or None, global position, time under the mouse), a locked marker was grabbed.
    marker_add_requested = Signal(float)
    next_step_requested = Signal(str)  # a key of guidance.ACTIONS
    notice = Signal(str)    # a short hint shown in the toolbar for a few seconds
    marker_moved = Signal(int, float)
    marker_menu_requested = Signal(object, object, float)
    marker_move_refused = Signal(int)
    # A right click in a lane: (the lane's owner, an Entry or a one-lane Group; the global position).
    lane_menu_requested = Signal(object, object)

    def __init__(self, binder: TextBinder, parent=None, *, actions: Sequence[QAction] = (),
                 step_actions: dict[str, QAction] | None = None) -> None:
        super().__init__(parent)
        self._binder = binder
        self._step_actions = step_actions or {}  # empty-graph button name -> the window's action for it
        self.series: list = []  # SignalSeries
        self._plots: list[pg.PlotItem] = []
        self._cursors: list[list[pg.InfiniteLine]] = [[], []]
        self.cursor_time = [0.0, 0.0]
        self._syncing = False
        self._visible_cursors = [True, False]
        self._line_width = DEFAULT_LINE_WIDTH
        self._time_digits = DEFAULT_TIME_DIGITS
        self._cursor_width = DEFAULT_CURSOR_WIDTH
        self.plotted: list = []  # (Entry, SignalSeries) pairs in display order, lane by lane
        self._plans: list[LanePlan] = []
        # Only the lanes on screen have a plot: _order is _plans[_first:_first + len(_order)].
        self._first = 0
        self._pool: list[_LaneView] = []  # plots taken off screen, ready for other lanes
        # Y ranges the user (or Fit Y) left on lanes that are off screen: id(owner) -> (owner, plan range, view range).
        self._zoom: dict[int, tuple[object, YRange, tuple[float, float]]] = {}
        self._reveal: object = None  # a signal to scroll to once it has a lane
        self._axis_width = AXIS_MIN_WIDTH
        self._owners: set[int] = set()  # of the lanes, to tell another set of lanes from a scroll
        self._focus = None
        # The lane the user last dragged a cursor in: the sample keys step through it
        # when the signal list has no single signal selected.
        self._dragged_ref = None
        self._show_samples = True
        # Lanes in display order; the first one owns the time axis the others link to.
        self._order: list[_LaneView] = []
        self._master: pg.PlotItem | None = None
        # The time range on screen, kept while no lane exists so the next one opens there.
        self._x = (0.0, 0.0)
        self._duration = 0.0
        self._fit_limit = DEFAULT_FIT_LIMIT_S
        self._range_pending = False
        self._scroll_syncing = False
        self._reported_cursors: tuple | None = None  # what cursors_changed last told
        # While refreshes are deferred (see deferred_refresh), whether one was asked for.
        self._deferred = 0
        self._refresh_wanted = False
        self._theme = app_theme.current_theme()
        app_theme.manager.changed.connect(self.apply_theme)
        self._marks: tuple[MarkerMark, ...] = ()
        # A marker being dragged and where it would land: (id, seconds).
        self._drag: tuple[int, float] | None = None
        self._grab_x = 0.0
        self._grab_moved = False
        self._bar = self._make_bar()
        self._grab: int | None = None   # the marker the mouse holds on the strip

        # What dropping dragged signals would do: (lines, whether anything is added). Set by the window.
        self.drop_preview: Callable[[QMimeData], tuple[list[str], bool]] | None = None
        self.canvas = _DropArea(self._preview_drop)
        self.canvas.setBackground(self._theme.plot_bg)
        self.canvas.dropped.connect(self.signal_dropped)
        self.canvas.messages_dropped.connect(self.messages_dropped)
        self.canvas.viewport().installEventFilter(self)
        self.canvas.left.connect(self._mouse_left)
        self.canvas.resized.connect(self._canvas_resized)
        # The scene reports every mouse move; handle a bounded number per second.
        self._hover_proxy = pg.SignalProxy(self.canvas.scene().sigMouseMoved, rateLimit=HOVER_RATE_HZ,
                                           slot=self._hover_moved)
        self.canvas.ci.setSpacing(0)
        self._marker_tip_shown = False
        # The value label of a measurement cursor: a scene item that never takes the mouse, so it never stands
        # in the way of a cursor drag. It shows once the mouse rested near a cursor line (see _hover).
        self.cursor_label = pg.TextItem(anchor=(0, 0.5))
        self.cursor_label.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.cursor_label.setAcceptHoverEvents(False)
        self.cursor_label.setZValue(1000)
        self.cursor_label.hide()
        self.canvas.scene().addItem(self.cursor_label)
        self._style_cursor_label()
        # (cursor, lane view) the mouse rests near, and where the mouse is.
        # What the value label is for: ("cursor", 0 or 1) or ("marker", marker id), and the lane it is in.
        self._label_target: tuple[tuple[str, int], _LaneView] | None = None
        self._label_mouse = None
        self._cursor_label_timer = QTimer(self)
        self._cursor_label_timer.setSingleShot(True)
        self._cursor_label_timer.setInterval(CURSOR_LABEL_DELAY_MS)
        self._cursor_label_timer.timeout.connect(self._show_cursor_label)
        self.placeholder = QLabel()
        self.placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.placeholder.setObjectName("hintLabel")
        self.placeholder.setWordWrap(True)

        self.delta_label = QLabel()
        self.delta_label.setObjectName("hintLabel")
        self._notice_timer = QTimer(self)
        self._notice_timer.setSingleShot(True)
        self._notice_timer.setInterval(NOTICE_MS)
        self._notice_timer.timeout.connect(self._refresh_delta_text)
        # The empty graph's next step: what guidance() says, drawn by _update_guidance_text.
        self.guidance: Guidance = guidance(Facts())
        self.next_button = QPushButton()
        self.next_button.setObjectName("primaryButton")
        self.next_button.clicked.connect(lambda: self.next_step_requested.emit(self.guidance.action))
        self.other_button = QPushButton()
        self.other_button.setObjectName("linkButton")
        self.other_button.setFlat(True)
        self.other_button.clicked.connect(lambda: self.next_step_requested.emit(self.guidance.secondary))
        for button in (self.next_button, self.other_button):
            button.setAutoDefault(True)  # Enter works as well as Space
        self.busy_bar = QProgressBar()
        self.busy_bar.setRange(0, 0)
        self.busy_bar.setTextVisible(False)
        self.busy_bar.setFixedWidth(180)
        self.toolbar = self._build_toolbar(actions)

        # The view shows a window of a long log; the bar moves it along the log.
        self.time_scrollbar = QScrollBar(Qt.Orientation.Horizontal)
        self.time_scrollbar.setObjectName("timeScrollBar")
        self.time_scrollbar.valueChanged.connect(self._scrolled)
        self.time_scrollbar.hide()
        # More lanes than fit: they scroll, and the label says which of how many are on screen.
        self.lane_scrollbar = QScrollBar(Qt.Orientation.Vertical)
        self.lane_scrollbar.setObjectName("laneScrollBar")
        self.lane_scrollbar.setSingleStep(1)
        self.lane_scrollbar.valueChanged.connect(self.scroll_lanes)
        self.lane_scrollbar.hide()
        self.lane_label = QLabel()
        self.lane_label.setObjectName("hintLabel")
        self.lane_label.setContentsMargins(8, 0, 8, 0)
        self.lane_label.hide()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._toolbar_row = self._build_toolbar_row()
        layout.addLayout(self._toolbar_row)
        # The hint and its button sit together in the middle of the empty panel.
        self.empty_area = QWidget()
        empty_layout = QVBoxLayout(self.empty_area)
        empty_layout.addStretch(1)
        empty_layout.addWidget(self.placeholder)
        for widget in (self.busy_bar, self.next_button, self.other_button):
            empty_layout.addWidget(widget, 0, Qt.AlignmentFlag.AlignHCenter)
        empty_layout.addStretch(1)
        layout.addWidget(self.empty_area, 1)
        body = QHBoxLayout()
        body.setSpacing(0)
        body.addWidget(self.canvas, 1)
        body.addWidget(self.lane_scrollbar)
        layout.addLayout(body, 1)
        foot = QHBoxLayout()
        foot.setSpacing(0)
        foot.addWidget(self.lane_label)
        foot.addWidget(self.time_scrollbar, 1)
        foot.addStretch()
        layout.addLayout(foot)
        # Signals can be dropped on the empty graph as on the lanes.
        self.empty_area.setAcceptDrops(True)
        self.empty_area.installEventFilter(self)
        self._drop_overlay = DropPreview(self)

        self._update_language()
        self._show_canvas()

    # -- toolbar -------------------------------------------------------------------

    def _action(self, key: str, icon: str, slot) -> QAction:
        action = QAction(self)
        self._binder.bind(action.setText, key)
        self._binder.bind(action.setToolTip, key)
        action.setProperty("iconName", icon)
        action.setIcon(app_theme.icon(icon))
        action.triggered.connect(slot)
        return action

    def _build_toolbar(self, actions: Sequence[QAction]) -> QToolBar:
        """The graph's own strip: the window's fit/zoom/cursor actions plus ours."""
        window_actions = {action.property("iconName"): action for action in actions}
        toolbar = QToolBar(self)
        toolbar.setObjectName("graphToolBar")
        toolbar.setMovable(False)
        toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        toolbar.setIconSize(QSize(16, 16))

        # Fit X and Fit Y are pressed over and over while reading a log, so each has
        # a button of its own rather than a place in a drop-down.
        for name in ("fit", "fit-x", "fit-y", "zoom-in", "zoom-out"):
            if (action := window_actions.get(name)) is not None:
                toolbar.addAction(action)
        toolbar.addSeparator()
        for name in ("cursor-1", "cursor-2"):
            if (action := window_actions.get(name)) is not None:
                toolbar.addAction(action)
        self.prev_change_action = self._action("Previous change", "prev-change",
                                               lambda: self.jump_to_change(forward=False))
        self.next_change_action = self._action("Next change", "next-change",
                                               lambda: self.jump_to_change(forward=True))
        toolbar.addAction(self.prev_change_action)
        toolbar.addAction(self.next_change_action)
        # Arrow keys walk cursor 1 sample by sample; no button, the keys are the point.
        self.prev_sample_action = self._action("Previous sample", "prev-change",
                                               lambda: self.step_sample(forward=False))
        self.next_sample_action = self._action("Next sample", "next-change",
                                               lambda: self.step_sample(forward=True))
        for action, key in ((self.prev_sample_action, Qt.Key.Key_Left),
                            (self.next_sample_action, Qt.Key.Key_Right)):
            action.setShortcut(QKeySequence(key))
            action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            self.addAction(action)
        self.samples_action = self._action("Show samples", "samples", self.set_show_samples)
        self.samples_action.setCheckable(True)
        self.samples_action.setChecked(self._show_samples)
        toolbar.addAction(self.samples_action)
        if (focus := window_actions.get("focus")) is not None:
            toolbar.addAction(focus)
        toolbar.addSeparator()
        self.remove_action = self._action("Remove Plot", "remove-plot", self.remove_selected)
        # In the right-click menus only: on the toolbar it looked like Remove Plot.
        self.clear_action = self._action("Clear Graph", "clear-graph", self.clear)
        toolbar.addAction(self.remove_action)
        toolbar.addSeparator()

        self.save_image_action = self._action("Save Image…", "image", self.save_image)
        self.copy_image_action = self._action("Copy Image", "image", self.copy_image)
        self.image_button = QToolButton(toolbar)
        self.image_button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self.image_button.setDefaultAction(self.save_image_action)
        image_menu = QMenu(self.image_button)
        image_menu.addAction(self.save_image_action)
        image_menu.addAction(self.copy_image_action)
        self.image_button.setMenu(image_menu)
        toolbar.addWidget(self.image_button)

        return toolbar

    def _mark_overflow(self) -> None:
        """The style's own arrow on the toolbar's overflow button is a faint dot: draw ours."""
        more = self.toolbar.findChild(QToolButton, "qt_toolbar_ext_button")
        if more is not None:
            more.setIcon(app_theme.icon("overflow"))

    def _build_toolbar_row(self) -> QGridLayout:
        """The buttons with the cursor times beside them, or under them when the panel is too narrow for both."""
        row = QGridLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.setColumnStretch(0, 1)
        self.toolbar.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)  # may shrink to its »
        row.addWidget(self.toolbar, 0, 0)
        self.delta_label.setContentsMargins(*READOUT_MARGINS)
        # One line whose width is reserved from the widest text it can show (see _update_readout_geometry), so a
        # time changing while a cursor is dragged never moves the row, resizes the canvas or shifts the time axis.
        self.delta_label.setWordWrap(False)
        self.delta_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.delta_label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self._readout_below = False
        row.addWidget(self.delta_label, 0, 1)
        return row

    def _readout_width(self) -> int:
        """Pixels the readout needs for the widest text of the shown cursors, at the decimals and log length set."""
        digits = self._time_digits
        # A cursor may sit in the padding past either end of the log.
        low, high = self.x_range()
        whole = max(len(str(int(max(self._duration, abs(low), abs(high))))), 1)
        widest = float("-" + "8" * whole + "." + "8" * digits)
        mode = self.cursor_mode()
        template = cursor_readout_text(mode if mode != "none" else "one", widest, widest, digits, self._binder.tr)
        margins = READOUT_MARGINS[0] + READOUT_MARGINS[2]
        return self.delta_label.fontMetrics().horizontalAdvance(template) + margins + 4

    def _update_readout_geometry(self) -> None:
        """Reserve the readout's width and pick its row: beside the buttons, or under them when too narrow.

        Runs when the panel is resized or a setting changes (cursor mode, decimals, language, log length), never
        while a cursor moves.
        """
        label = self.delta_label
        reserved = self._readout_width()
        # The buttons give way first: the readout stays beside them while they keep room for their first few, the rest
        # going behind the » button. Only a panel too narrow even for that puts the readout under the buttons.
        below = self.width() - reserved < min(self.toolbar.sizeHint().width(), TOOLBAR_MIN_WIDTH)
        if below != self._readout_below:
            self._readout_below = below
            self._toolbar_row.removeWidget(label)
            self._toolbar_row.addWidget(label, *((1, 0, 1, 2) if below else (0, 1)))
        unlimited = 16_777_215
        # Only a panel too narrow for even one line gets a second one, and then at a height fixed by the widest text.
        lines = 1 if not below or reserved <= self.width() else -(-reserved // max(self.width(), 1))
        label.setWordWrap(lines > 1)
        if below:
            label.setMinimumWidth(0)
            label.setMaximumWidth(unlimited)
        else:
            label.setFixedWidth(reserved)
        line = label.fontMetrics().lineSpacing()
        if lines > 1:
            label.setFixedHeight(lines * line + READOUT_MARGINS[1] + READOUT_MARGINS[3])
        else:
            label.setMinimumHeight(0)
            label.setMaximumHeight(unlimited)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_readout_geometry()
        self._mark_overflow()

    def _update_icons(self) -> None:
        for action in self.findChildren(QAction):
            name = action.property("iconName")
            if name:
                action.setIcon(app_theme.icon(str(name)))
        self._mark_overflow()

    # -- public API ----------------------------------------------------------------

    def refs(self) -> list[SignalRef]:
        return [series.ref for series in self.series]

    def show_lanes(self, plans: Sequence[LanePlan]) -> None:
        """Draw ``plans`` in order; lanes whose owner stays keep their plot.

        Every lane is listed, but only the ones on screen have a plot (see :meth:`lane_capacity`). A lane draws
        at most :data:`MAX_CURVES_PER_LANE` signals and says how many it leaves out.
        """
        self._plans = [
            LanePlan(plan.owner, tuple(plan.members[:MAX_CURVES_PER_LANE]), plan.y_range,
                     max(len(plan.members) - MAX_CURVES_PER_LANE, 0))
            for plan in plans if plan.members
        ]
        self.plotted = [pair for plan in self._plans for pair in plan.members]
        self.series = [series for _entry, series in self.plotted]
        owners = {id(plan.owner) for plan in self._plans}
        self._zoom = {key: value for key, value in self._zoom.items() if key in owners}
        if owners != self._owners:
            self._owners, self._axis_width = owners, AXIS_MIN_WIDTH
        if self._reveal is not None:
            index = self._lane_of(self._reveal)
            if index is not None:
                self._reveal = None
                self._first = self._first_showing(index)
        self._sync()

    # -- lane scrolling ------------------------------------------------------------

    def lane_count(self) -> int:
        return len(self._plans)

    def first_lane(self) -> int:
        """The index of the topmost lane on screen."""
        return self._first

    def lane_capacity(self) -> int:
        """How many lanes of at least :data:`LANE_MIN_PX` the canvas holds."""
        height = self.canvas.viewport().height() if self.canvas.isVisible() else UNSHOWN_HEIGHT
        # The marker strip and the time axis take their room first.
        room = height - MARKER_BAR_HEIGHT - 2 * self.fontMetrics().height()
        return max(int(room // LANE_MIN_PX), 1)

    def _lane_of(self, ref) -> int | None:
        return next((index for index, plan in enumerate(self._plans)
                     if any(series.ref == ref for _entry, series in plan.members)), None)

    def _first_showing(self, index: int) -> int:
        """The top lane that brings lane ``index`` on screen, moving as little as possible."""
        capacity = self.lane_capacity()
        if index < self._first:
            return index
        return max(self._first, index - capacity + 1)

    def reveal(self, ref) -> None:
        """Scroll to the lane of ``ref``; a signal without a lane yet is scrolled to once it has one."""
        index = self._lane_of(ref)
        if index is None:
            self._reveal = ref
            return
        self._reveal = None
        self.scroll_lanes(self._first_showing(index))

    def scroll_lanes(self, first: int) -> None:
        """Put lane ``first`` at the top (kept so the last lane stays at the bottom)."""
        first = max(min(int(first), len(self._plans) - self.lane_capacity()), 0)
        if first != self._first:
            self._first = first
            self.hide_cursor_label()
            self._sync()

    def _canvas_resized(self) -> None:
        shown = min(self.lane_capacity(), len(self._plans))
        if shown != len(self._order):
            self._sync()
        else:
            self._fit_rows()

    def _update_lane_scroll(self) -> None:
        count, shown = len(self._plans), len(self._order)
        scrolls = count > shown
        bar = self.lane_scrollbar
        blocked = bar.blockSignals(True)
        bar.setRange(0, max(count - shown, 0))
        bar.setPageStep(max(shown, 1))
        bar.setValue(self._first)
        bar.blockSignals(blocked)
        bar.setVisible(scrolls)
        text = self.lanes_text()
        self.lane_label.setText(text)
        self.lane_label.setVisible(scrolls)
        bar.setToolTip(text)

    def lanes_text(self) -> str:
        """"Lanes 3–9 of 100" while some are off screen, else empty."""
        count, shown = len(self._plans), len(self._order)
        if count <= shown:
            return ""
        return self._binder.tr("Lanes {first}–{last} of {count}", first=self._first + 1, last=self._first + shown,
                               count=count)

    def remove_selected(self) -> None:
        """The signal panel owns the list; it decides what 'remove' means."""
        self.remove_requested.emit()

    def clear(self) -> None:
        self.clear_requested.emit()

    @property
    def measuring(self) -> bool:
        """Whether both cursors are shown (``"two"``): that is what measuring means here."""
        return self._visible_cursors[1]

    def cursor_mode(self) -> str:
        """``"none"`` (no cursor), ``"one"`` (t1) or ``"two"`` (t1, t2 and Δt)."""
        first, second = self._visible_cursors
        return "two" if first and second else "one" if first else "none"

    def set_cursor_mode(self, mode: str, *, place: bool = True) -> None:
        """Show no cursor, t1, or t1 and t2; the modes exclude each other.

        With ``place`` a cursor that appears comes to where the user is looking, not to t = 0: t1 to the
        middle of the view (the trace follows through :attr:`cursor_moved`), t2 beside it so the two lines
        never hide each other. ``place=False`` only shows or hides, e.g. when a page hands its cursors on.
        """
        if mode not in ("none", "one", "two"):
            raise ValueError(f"unknown cursor mode {mode!r}")
        old_first, old_second = self._visible_cursors
        first, second = mode in ("one", "two"), mode == "two"
        if (first, second) == (old_first, old_second):
            return
        self._visible_cursors = [first, second]
        if place:
            if first and not old_first:
                centre = self._view_centre()
                if centre is not None:
                    centre = self._snap(centre)
                    self.set_cursor(centre)
                    self.cursor_moved.emit(centre)
            if second and not old_second:
                centre = self._view_centre()
                if centre is not None:
                    low, high = self.x_range()
                    beside = centre + (high - low) / 10
                    snapped = self._snap(beside)
                    # Both on one sample would hide one line behind the other.
                    self.cursor_time[1] = beside if snapped == self.cursor_time[0] else snapped
        was_syncing, self._syncing = self._syncing, True
        try:
            for cursor, shown in enumerate((first, second)):
                for line in self._cursors[cursor]:
                    line.setValue(self.cursor_time[cursor])
                    line.setVisible(shown)
        finally:
            self._syncing = was_syncing
        self._update_delta()
        self.cursor_mode_changed.emit(mode)

    def _view_centre(self) -> float | None:
        """Middle of the time axis on screen, or ``None`` when nothing is plotted."""
        if not self._plots:
            return None
        low, high = self.x_range()
        return (low + high) / 2 if high > low else None

    def x_range(self) -> tuple[float, float]:
        """The time range on screen (kept while no lane is drawn)."""
        return self._x

    # -- time axis -----------------------------------------------------------------

    @property
    def duration(self) -> float:
        return self._duration

    @property
    def fit_limit(self) -> float:
        return self._fit_limit

    def set_time_bounds(self, duration: float, fit_limit: float = DEFAULT_FIT_LIMIT_S) -> None:
        """The log runs from 0 to ``duration`` s; neither panning nor zooming out goes past it,
        and no view is wider than ``fit_limit`` seconds."""
        self._duration = max(float(duration), 0.0)
        self._fit_limit = max(float(fit_limit), 1e-3)
        for view in (*self._order, *self._pool):
            self._apply_limits(view.plot)
        low, high = self._x
        if high > low and self._clamped(low, high) != (low, high):  # setting the same range still costs every lane
            self.set_x_range(low, high)
        self._update_scrollbar()
        self._update_readout_geometry()  # a longer log needs wider times

    def _padding(self) -> float:
        return EDGE_PADDING * min(self._duration, self._fit_limit)

    def _apply_limits(self, plot) -> None:
        if self._duration <= 0:
            plot.setLimits(xMin=None, xMax=None, maxXRange=None)
            return
        pad = self._padding()
        plot.setLimits(xMin=-pad, xMax=self._duration + pad,
                       maxXRange=min(self._duration, self._fit_limit) + 2 * pad)

    def _clamped(self, low: float, high: float) -> tuple[float, float]:
        """``low``..``high`` kept inside the log and no wider than the fit limit."""
        if self._duration <= 0 or high <= low:
            return low, high
        pad = self._padding()
        floor, ceiling = -pad, self._duration + pad
        span = min(high - low, min(self._duration, self._fit_limit) + 2 * pad)
        if span < high - low:
            centre = (low + high) / 2
            low, high = centre - span / 2, centre + span / 2
        if low < floor:
            low, high = floor, floor + span
        if high > ceiling:
            low, high = max(ceiling - span, floor), ceiling
        return low, high

    def set_x_range(self, low: float, high: float) -> None:
        """Show ``low``..``high``: the lanes follow, or the next lane opens there."""
        low, high = self._clamped(float(low), float(high))
        if self._master is not None:
            self._master.setXRange(low, high, padding=0)
        else:
            self._x = (low, high)
            self._update_scrollbar()

    def show_initial(self, window_s: float = DEFAULT_INITIAL_WINDOW_S) -> None:
        """Open a log on its last ``window_s`` seconds, like CANoe; a shorter log shows whole."""
        if self._duration <= 0:
            self.set_x_range(0.0, 1.0)
            return
        pad = self._padding()
        # Wider than the fit limit would be shrunk around its middle, away from the end.
        window_s = min(window_s, self._fit_limit)
        if self._duration <= window_s:
            self.set_x_range(-pad, self._duration + pad)
        else:
            self.set_x_range(self._duration - window_s, self._duration + pad)

    def _fit_range(self) -> tuple[float, float] | None:
        """At most the fit limit of the log, centred where the view is now."""
        if self._duration <= 0:
            # Without a log length the plotted signals decide the span.
            spans = [(float(item.time[0]), float(item.time[-1])) for item in self.series if len(item.time)]
            if not spans:
                return None
            low, high = min(low for low, _ in spans), max(high for _, high in spans)
            pad = (high - low) * EDGE_PADDING or 0.5
            return low - pad, high + pad
        span = min(self._duration, self._fit_limit)
        low, high = self._x
        centre = (low + high) / 2 if high > low else self._duration / 2
        start = min(max(centre - span / 2, 0.0), self._duration - span)
        pad = self._padding()
        return start - pad, start + span + pad

    def fit_x(self, *_args) -> None:
        """Show the whole log on the time axis, or the fit limit of it around the view."""
        bounds = self._fit_range()
        if bounds is not None:
            self.set_x_range(*bounds)

    def fit_y(self, *, include_fixed: bool = False) -> None:
        """Autoscale every lane over the time range on screen, sample-and-hold included.

        A lane of several signals takes the union of their ranges. A lane with a fixed Y range is left
        alone unless ``include_fixed``. Lanes off screen are fitted too.
        """
        for view in self._order:
            if include_fixed or view.y_range is None or view.y_range.mode != "fixed":
                self._fit_lane(view)
        shown = {id(view.owner) for view in self._order}
        for plan in self._plans:
            if id(plan.owner) not in shown and (include_fixed or plan.y_range.mode != "fixed"):
                self._fit_hidden(plan)

    def fit_lane_y(self, owner) -> None:
        """Autoscale the lane of ``owner`` even if its Y range is fixed (Fit Y Including Fixed)."""
        view = self._view_of(owner)
        if view is not None:
            self._fit_lane(view)
            return
        plan = self._plan_of(owner)
        if plan is not None:
            self._fit_hidden(plan)

    def reapply_y_range(self, owner) -> None:
        """Show the lane of ``owner`` with its stored Y range again (Restore after a Y zoom)."""
        self._zoom.pop(id(owner), None)
        view = self._view_of(owner)
        if view is not None and view.y_range is not None:
            self._apply_y_range(view, view.y_range)

    def lane_view_y(self, owner) -> tuple[float, float] | None:
        """The Y range the lane of ``owner`` shows now, or showed when it was last on screen; ``None`` when
        that is not known."""
        view = self._view_of(owner)
        if view is None:
            stored = self._zoom.get(id(owner))
            return None if stored is None else stored[2]
        low, high = view.plot.viewRange()[1]
        return float(low), float(high)

    def _view_of(self, owner) -> _LaneView | None:
        return next((view for view in self._order if view.owner is owner), None)

    def _plan_of(self, owner) -> LanePlan | None:
        return next((plan for plan in self._plans if plan.owner is owner), None)

    def _fit_hidden(self, plan: LanePlan) -> None:
        """Remember the fitted range of a lane without a plot; it opens with it."""
        bounds = self._data_bounds(plan.members)
        if bounds is not None:
            margin = (bounds[1] - bounds[0]) * 0.05
            self._zoom[id(plan.owner)] = (plan.owner, plan.y_range, (bounds[0] - margin, bounds[1] + margin))

    def _data_bounds(self, members) -> tuple[float, float] | None:
        """Smallest and largest value on the time range on screen; ``None`` without any."""
        low, high = self.x_range()
        if low == high:
            return None
        bottoms, tops = [], []
        for _entry, series in members:
            times, values = series.time, series.values
            if not len(times):
                continue
            # The sample before the window is still on screen: it is held until the next one.
            start = max(int(np.searchsorted(times, low, side="right")) - 1, 0)
            stop = max(int(np.searchsorted(times, high, side="right")), start + 1)
            window = values[start:stop]
            if len(window):
                bottoms.append(float(np.min(window)))
                tops.append(float(np.max(window)))
        if not bottoms:
            return None
        bottom, top = min(bottoms), max(tops)
        if bottom == top:
            margin = abs(bottom) * 0.1 or 0.5
            bottom, top = bottom - margin, top + margin
        return bottom, top

    def _fit_lane(self, view: _LaneView) -> None:
        bounds = self._data_bounds(view.members)
        if bounds is not None:
            view.plot.setYRange(*bounds, padding=0.05)

    def _apply_y_range(self, view: _LaneView, y_range: YRange) -> None:
        """Auto follows the data again; Fixed shows exactly the stored low..high."""
        view.y_range = y_range
        vb = view.plot.vb
        if y_range.mode == "fixed":
            vb.disableAutoRange(axis=pg.ViewBox.YAxis)
            vb.setYRange(y_range.low, y_range.high, padding=0)
        else:
            vb.enableAutoRange(axis=pg.ViewBox.YAxis)

    def fit(self, *_args) -> None:
        """Fit X then Y."""
        self.fit_x()
        self.fit_y()

    def zoom(self, factor: float) -> None:
        """Zoom the time axis around the main cursor, which stays where it is."""
        if not self._plots or factor <= 0:
            return
        low, high = self.x_range()
        span = (high - low) / factor
        centre = self.cursor_time[0]
        if not low <= centre <= high:
            centre = (low + high) / 2
        self.set_x_range(centre - span / 2, centre + span / 2)

    def set_cursor(self, seconds: float) -> None:
        """Move the main cursor without echoing :attr:`cursor_moved`."""
        self._syncing = True
        try:
            self.cursor_time[0] = seconds
            for line in self._cursors[0]:
                line.setValue(seconds)
            self._update_delta()
        finally:
            self._syncing = False

    def go_to(self, seconds: float) -> None:
        """Put cursor 1 on ``seconds`` and centre the view on it, keeping the view's width.

        Cursor 1 is shown first if it was hidden. The view stays inside the log, so near
        either end the cursor sits off-centre. The trace follows through :attr:`cursor_moved`.
        """
        seconds = float(seconds)
        if self.cursor_mode() == "none":
            self.set_cursor_mode("one", place=False)
        low, high = self.x_range()
        if high > low:
            half = (high - low) / 2
            self.set_x_range(seconds - half, seconds + half)
        self.set_cursor(seconds)
        self.cursor_moved.emit(seconds)

    def restore_cursors(self, first: float, second: float, measure: bool) -> None:
        """Put both cursors and the measure mode back, e.g. from a workspace.

        ``measure`` shows t2 as well; without it t2 is hidden and t1 keeps being shown or hidden.
        """
        self.cursor_time[1] = second
        for line in self._cursors[1]:
            line.setValue(second)
        if measure:
            self.set_cursor_mode("two", place=False)
        elif self.cursor_mode() == "two":
            self.set_cursor_mode("one", place=False)
        self.set_cursor(first)

    def restore_cursor_state(self, first: float, second: float, mode: str) -> None:
        """Take over the cursors of another page: both times and the mode, nothing centred or announced."""
        self.cursor_time[1] = second
        for line in self._cursors[1]:
            line.setValue(second)
        self.set_cursor_mode(mode, place=False)
        self.set_cursor(first)

    def selected_series(self):
        """The series the change-jump buttons act on, set by the signal panel."""
        if self._focus is not None:
            return next((series for series in self.series if series.ref == self._focus), None)
        return self.series[0] if len(self.series) == 1 else None

    def set_focus_ref(self, ref) -> None:
        """The signal the panel has selected: the change-jump buttons follow it, and its lane scrolls into view."""
        self._focus = ref
        self._reveal = None
        if ref is not None and (index := self._lane_of(ref)) is not None:
            self.scroll_lanes(self._first_showing(index))

    def jump_to_change(self, *, forward: bool) -> bool:
        """Move cursor 1 to the next or previous value change of the chosen signal."""
        series = self.selected_series()
        if series is None:
            self.show_notice("Select one signal in the list to step through its changes.")
            return False
        target = series.next_change(self.cursor_time[0], forward=forward)
        if target is None:
            self.show_notice("No later change." if forward else "No earlier change.")
            return False
        self.set_cursor(target)
        self.cursor_moved.emit(target)
        return True

    def step_sample(self, *, forward: bool) -> bool:
        """Move cursor 1 to the next or previous sample of the signal being looked at."""
        series = self._stepping_series()
        if series is None:
            self.show_notice("Select one signal in the list to step through its samples.")
            return False
        if not self._visible_cursors[0]:
            self.show_notice("Turn on Cursor first.")
            return False
        target = series.step_sample(self.cursor_time[0], forward=forward)
        if target is None:
            self.show_notice("No later sample." if forward else "No earlier sample.")
            return False
        low, high = self.x_range()
        if high > low and not low <= target <= high:
            # Stepping off screen pans the view, so the cursor never walks out of sight.
            shift = target - (high if forward else low)
            self.set_x_range(low + shift, high + shift)
        self.set_cursor(target)
        self.cursor_moved.emit(target)
        return True

    def show_samples(self) -> bool:
        return self._show_samples

    def set_show_samples(self, shown: bool) -> None:
        """Draw a marker on every sample, as long as the zoom leaves room for them."""
        shown = bool(shown)
        if self.samples_action.isChecked() != shown:
            self.samples_action.setChecked(shown)
        if shown == self._show_samples:
            return
        self._show_samples = shown
        self._request_refresh()
        self.samples_toggled.emit(shown)

    def image_caption(self) -> str:
        """What a saved image says above the plots: the cursor times, and which lanes it holds when the rest are
        scrolled off screen; empty when there is neither."""
        cursors = cursor_readout_text(self.cursor_mode(), *self.cursor_time, self._time_digits, self._binder.tr)
        return "   ".join(text for text in (self.lanes_text(), cursors) if text)

    def image(self) -> QImage:
        """The plots as they are on screen, at the canvas' own size, under a line with the cursor times if shown."""
        plots = self.canvas.grab().toImage()
        caption = self.image_caption()
        if not caption:
            return plots
        theme = self._theme
        font = self.delta_label.font()
        scale = plots.devicePixelRatio()
        band = round((QFontMetrics(font).height() + 12) * scale)
        image = QImage(plots.width(), plots.height() + band, QImage.Format.Format_ARGB32)
        image.setDevicePixelRatio(scale)
        image.fill(QColor(theme.plot_bg))
        painter = QPainter(image)
        try:
            painter.setFont(font)
            painter.setPen(QColor(theme.text))
            painter.drawText(QRectF(8, 0, plots.width() / scale - 16, band / scale),
                             int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), caption)
            painter.drawImage(0, band / scale, plots)
        finally:
            painter.end()
        return image

    def copy_image(self) -> None:
        if self.series:
            QApplication.clipboard().setImage(self.image())

    def save_image(self) -> None:
        if not self.series:
            return
        path, _ = QFileDialog.getSaveFileName(self, self._binder.tr("Save Image…"), "graph.png",
                                              self._binder.tr("PNG image (*.png)"))
        if path:
            self.image().save(path if path.lower().endswith(".png") else f"{path}.png", "PNG")

    def line_width(self) -> int:
        return self._line_width

    def set_line_width(self, width: int) -> None:
        """Curve thickness in pixels; applied to the plots right away."""
        width = min(max(int(width), LINE_WIDTHS[0]), LINE_WIDTHS[-1])
        if width == self._line_width:
            return
        self._line_width = width
        self._rebuild_all()

    def time_digits(self) -> int:
        return self._time_digits

    def set_time_digits(self, digits: int) -> None:
        """Decimals of the cursor times (the Timestamp Decimals choice of the View menu)."""
        if digits == self._time_digits:
            return
        self._time_digits = digits
        self._update_delta()

    def cursor_width(self) -> int:
        return self._cursor_width

    def set_cursor_width(self, width: int) -> None:
        """Cursor line thickness in pixels; a thicker line is also easier to grab."""
        width = min(max(int(width), CURSOR_WIDTHS[0]), CURSOR_WIDTHS[-1])
        if width == self._cursor_width:
            return
        self._cursor_width = width
        self._rebuild_all()

    def apply_theme(self, theme) -> None:
        """Repaint the plots in ``theme``: background, axes, curves and cursors."""
        self._theme = theme
        self.canvas.setBackground(theme.plot_bg)
        self._update_icons()
        self._bar.configure(self._display_marks(), *self._marker_colors())
        self._style_cursor_label()
        self._rebuild_all()
        self._update_readout_geometry()

    def set_languages(self) -> None:
        self._update_language()

    # -- internals -----------------------------------------------------------------

    def set_guidance(self, state: Guidance) -> None:
        """What the empty graph says and offers (:func:`~can_toolbox.ui.logview.guidance.guidance`)."""
        if state != self.guidance:
            self.guidance = state
            self._update_guidance_text()

    def _update_guidance_text(self) -> None:
        state = self.guidance
        text = "\n".join(self._binder.tr(key, **parameters) for key, parameters in state.lines)
        # A path or a long log name has no space to wrap at: allow a break after its separators.
        for separator in ("\\", "/", "_"):
            text = text.replace(separator, separator + "\u200b")
        self.placeholder.setText(text)
        for button, action in ((self.next_button, state.action), (self.other_button, state.secondary)):
            button.setText(self._binder.tr(ACTIONS[action]) if action else "")
            button.setVisible(bool(action))
            # The window's action for the same step: its tooltip names the key.
            bound = self._step_actions.get(action)
            button.setToolTip(bound.toolTip() if bound is not None else "")
        self.busy_bar.setVisible(state.busy)

    def _update_language(self) -> None:
        self._update_guidance_text()
        self._update_delta()

    def _show_canvas(self) -> None:
        empty = not self._plans
        self.empty_area.setVisible(empty)
        self.canvas.setVisible(not empty)
        if empty:
            self.lane_scrollbar.hide()
            self.lane_label.hide()
        for action in (self.clear_action, self.remove_action, self.prev_change_action,
                       self.next_change_action, self.prev_sample_action, self.next_sample_action,
                       self.save_image_action, self.copy_image_action):
            action.setEnabled(not empty)

    def _rebuild_all(self) -> None:
        """Draw every lane anew (theme or line widths changed); the time range and the Y ranges stay."""
        for view in self._order:
            self._remember_zoom(view)
        for view in (*self._order, *self._pool):
            self._discard(view)
        self._order = []
        self._pool = []
        self._master = None
        self._sync()

    def _sync(self) -> None:
        """Bring the plots in line with the lanes on screen, touching only what changed.

        A lane that stays keeps its plot and cursor lines; one that scrolls in (or is new) takes over a plot
        that left, so scrolling builds no plots; a reorder moves plots between rows. A lane whose signals only
        got new samples gives its items the new data; other signals swap the curves only. The time range never
        moves.
        """
        self._show_canvas()
        capacity = self.lane_capacity()
        self._first = max(min(self._first, len(self._plans) - capacity), 0)
        window = self._plans[self._first:self._first + capacity]
        wanted = {id(plan.owner) for plan in window}
        current = {}
        # A plot taken off the canvas may come straight back for another lane in the same row: the list of plots
        # then looks unchanged, so whether to lay out again cannot be read from it.
        moved = False
        for view in self._order:
            if id(view.owner) in wanted:
                current[id(view.owner)] = view
            else:
                self._release(view)
                moved = True
        order: list[_LaneView] = []
        for plan in window:
            view = current.pop(id(plan.owner), None)
            acquired = view is None
            if acquired:
                view = self._acquire(plan)
                moved = True
            if view.left_out != plan.left_out:
                view.left_out, view.label = plan.left_out, None
            if [(id(entry), id(series)) for entry, series in view.members] != \
                    [(id(entry), id(series)) for entry, series in plan.members]:
                self._update_curves(view, plan)
            self._label_lane(view)
            if view.y_range != plan.y_range:
                self._apply_y_range(view, plan.y_range)
            if acquired:
                self._restore_zoom(view, plan)
            order.append(view)
        del self._pool[:max(len(self._pool) - LANE_BUFFER, 0)]
        if moved or [view.plot for view in order] != self._plots or (order and order[0].plot is not self._master):
            self._lay_out(order)
        self._order = order
        self._equalize_axes()
        self._plots = [view.plot for view in order]
        self._cursors = [[view.cursors[0] for view in order], [view.cursors[1] for view in order]]
        self._update_delta()
        self._fit_rows()
        self._request_refresh()
        self._update_scrollbar()
        self._update_lane_scroll()

    def _release(self, view: _LaneView) -> None:
        """Take a lane off screen; its plot waits in the pool."""
        self._remember_zoom(view)
        self._discard(view)
        self._pool.append(view)

    def _acquire(self, plan: LanePlan) -> _LaneView:
        """A plot for ``plan``: the one it had, else one that is free (given its signals), else a new one."""
        view = next((view for view in self._pool if view.owner is plan.owner), None)
        if view is None and not self._pool:
            return self._create_lane(plan)
        if view is None:
            view = self._pool.pop(0)
            view.owner, view.y_range, view.label, view.left_out = plan.owner, None, None, plan.left_out
            view.plot.vb.enableAutoRange(axis=pg.ViewBox.YAxis)
            self._replace_curves(view, plan)
        else:
            self._pool.remove(view)
        # The cursors, markers and limits may have changed while the plot was away.
        was_syncing, self._syncing = self._syncing, True
        try:
            for cursor, line in enumerate(view.cursors):
                line.setValue(self.cursor_time[cursor])
                line.setVisible(self._visible_cursors[cursor])
        finally:
            self._syncing = was_syncing
        if view.markers is not None:
            view.markers.set_marks(self._display_marks(), QColor(self._theme.marker))
        self._apply_limits(view.plot)
        return view

    def _remember_zoom(self, view: _LaneView) -> None:
        """Keep a Y range that does not follow the data (fixed, fitted or zoomed by hand)."""
        if view.y_range is not None and not view.plot.vb.autoRangeEnabled()[1]:
            low, high = view.plot.viewRange()[1]
            self._zoom[id(view.owner)] = (view.owner, view.y_range, (float(low), float(high)))

    def _restore_zoom(self, view: _LaneView, plan: LanePlan) -> None:
        stored = self._zoom.pop(id(plan.owner), None)
        if stored is not None and stored[0] is plan.owner and stored[1] == plan.y_range:
            view.plot.setYRange(*stored[2], padding=0)

    def _lay_out(self, order: list[_LaneView]) -> None:
        """Put the plots in rows in ``order``; the first owns the time axis, the last labels it."""
        layout = self.canvas.ci
        for plot in (self._bar, *self._plots):
            if plot in layout.items:
                layout.removeItem(plot)
        master = order[0].plot if order else None
        if master is not self._master:
            if master is not None:
                master.setXLink(None)
                low, high = self._x
                if high > low:
                    master.setXRange(low, high, padding=0)
            self._master = master
        theme = self._theme
        last = len(order) - 1
        # pyqtgraph activates the whole grid after every addItem, which resizes every
        # lane each time; lay the rows out first and activate once.
        grid = layout.layout
        grid.activate = lambda: None
        try:
            self._place_rows(order, master, theme, last)
        finally:
            del grid.activate
            grid.activate()
        # A recycled plot was linked while it still had the geometry of another row.
        for view in order[1:]:
            view.plot.vb.linkedXChanged()
        self._sync_bar()

    def _place_rows(self, order: list[_LaneView], master, theme, last: int) -> None:
        layout = self.canvas.ci
        if order:
            layout.addItem(self._bar, row=0, col=0)
        for row, view in enumerate(order):
            plot = view.plot
            layout.addItem(plot, row=row + 1, col=0)
            if plot is not master and plot.vb.linkedView(pg.ViewBox.XAxis) is not master.vb:
                plot.setXLink(master)
            if row:
                # A rule between lanes: stacked plots otherwise read as one grid.
                top = plot.getAxis("top")
                top.setPen(pg.mkPen(theme.border, width=1))
                top.setTickPen(pg.mkPen(theme.grid_line))
                top.setStyle(showValues=False, tickLength=0)
                plot.showAxis("top")
            else:
                plot.hideAxis("top")
            bottom = plot.getAxis("bottom")
            bottom.setStyle(showValues=row == last)
            # Between lanes one line is enough: the next lane's top one.
            bottom.setPen(pg.mkPen(theme.border) if row == last else pg.mkPen(None))
            plot.setLabel("bottom", self._binder.tr("Time (s)") if row == last else None)
            bottom.setTextPen(theme.plot_fg)  # setPen recolours the label with the quiet line's colour

    def _fit_rows(self) -> None:
        """Give every lane the same plot height: what the canvas has left after the marker strip and each lane's
        axes (the last one carries the time axis), shared out evenly and fixed per row. The grid's own stretch
        hands the spare height to its rows unevenly."""
        if not self._order:
            return
        top, bottom = self.canvas.ci.layout.getContentsMargins()[1::2]
        # The view's height, not the layout's: the rows' fixed heights hold the layout at its old size.
        available = float(self.canvas.viewport().height()) - top - bottom - MARKER_BAR_HEIGHT
        chrome = [_axes_height(view.plot) for view in self._order]
        share = max((available - sum(chrome)) / len(self._order), 0.0)
        for view, extra in zip(self._order, chrome):
            view.plot.setMinimumHeight(share + extra)
            view.plot.setMaximumHeight(share + extra)

    def _create_lane(self, plan: LanePlan) -> _LaneView:
        theme = self._theme
        box = _LaneViewBox()
        plot = pg.PlotItem(viewBox=box, axisItems={"left": SignalAxis()})
        box.menu_requested.connect(lambda point, asked=box: self._lane_menu(asked, point))
        plot.showGrid(x=True, y=True, alpha=theme.grid_alpha)
        # An axis paints its grid lines, and pyqtgraph puts the axes above the view box: behind it instead, so the
        # opaque grid never hides a curve, a cursor or a marker.
        for side in ("left", "bottom", "top", "right"):
            plot.getAxis(side).setZValue(plot.vb.zValue() - 1)
        plot.setMenuEnabled(False)
        plot.hideButtons()
        # The time axis is set by code and the user only: auto-ranging it on every
        # new slice of data would chase its own tail, redrawing until a click.
        plot.vb.disableAutoRange(axis=pg.ViewBox.XAxis)
        # No title row: the lane is short, so its signal is named on its axis.
        plot.setContentsMargins(0, 0, 0, 0)
        plot.layout.setContentsMargins(0, 0, 0, 0)
        plot.getAxis("left").setWidth(AXIS_MIN_WIDTH)
        bottom = plot.getAxis("bottom")
        bottom.setTextPen(theme.plot_fg)
        bottom.setTickPen(pg.mkPen(theme.grid_line))
        self._apply_limits(plot)
        curves = self._add_curves(plot, plan.members)
        lines = []
        for cursor, color_line in ((0, theme.cursor_primary), (1, theme.cursor_secondary)):
            line = pg.InfiniteLine(
                pos=self.cursor_time[cursor], angle=90, movable=True,
                pen=pg.mkPen(color_line, width=self._cursor_width),
            )
            line.setVisible(self._visible_cursors[cursor])
            line.sigPositionChanged.connect(lambda moved, c=cursor: self._cursor_dragged(c, moved))
            plot.addItem(line, ignoreBounds=True)
            lines.append(line)
        plot.sigXRangeChanged.connect(lambda _item, bounds, owner=plot: self._x_changed(owner, bounds))
        plot.vb.sigResized.connect(lambda *_args, owner=plot: owner is self._master and self._resized())
        marker_lines = MarkerLines(QColor(theme.marker))
        marker_lines.set_marks(self._display_marks(), QColor(theme.marker))
        plot.addItem(marker_lines, ignoreBounds=True)
        view = _LaneView(plan.owner, plan.members, plot, curves, (lines[0], lines[1]), marker_lines,
                         left_out=plan.left_out)
        self._label_lane(view)
        return view

    def _lane_menu(self, box, point) -> None:
        """A right click in a lane; the plot's owner changes when the lanes scroll, so it is looked up now."""
        view = next((view for view in self._order if view.plot.vb is box), None)
        if view is not None:
            self.lane_menu_requested.emit(view.owner, point)

    def _update_curves(self, view: _LaneView, plan: LanePlan) -> None:
        """Same lane, a new decode: the signals that already have items keep them; a first gap adds the dashed item.
        Other signals (or first samples) swap the curves."""
        drawn = [(entry, series) for entry, series in plan.members if len(series.time)]
        if [id(curve.entry) for curve in view.curves] != [id(entry) for entry, _series in drawn]:
            self._replace_curves(view, plan)
            return
        view.members = plan.members
        for curve, (_entry, series) in zip(view.curves, drawn):
            curve.series, curve.gaps = series, series.gaps()
            if len(curve.gaps) and curve.dashed is None:
                curve.dashed = self._dashed_item(view.plot, self._curve_color(curve.entry))
                curve.dashed.stackBefore(curve.markers)  # where a lane drawn with the gap has it
        self._label_lane(view)

    def _dashed_item(self, plot, color: str) -> pg.PlotDataItem:
        dashed = pg.PlotDataItem(pen=pg.mkPen(color, width=self._line_width, style=Qt.PenStyle.DashLine))
        plot.addItem(dashed)
        return dashed

    def _replace_curves(self, view: _LaneView, plan: LanePlan) -> None:
        """Same lane, other signals: swap the curves only."""
        for curve in view.curves:
            for item in (curve.curve, curve.dashed, curve.markers):
                if item is not None:
                    view.plot.removeItem(item)
        view.members = plan.members
        view.curves = self._add_curves(view.plot, plan.members)
        self._label_lane(view)

    def _discard(self, view: _LaneView) -> None:
        plot = view.plot
        plot.setXLink(None)
        if plot in self.canvas.ci.items:
            self.canvas.ci.removeItem(plot)
        if plot is self._master:
            self._master = None

    def _x_changed(self, plot, bounds) -> None:
        """The time axis moved (code, wheel, drag or scroll bar); only the master lane reports it."""
        if plot is not self._master:
            return
        self._x = (float(bounds[0]), float(bounds[1]))
        self.hide_cursor_label()
        self._sync_bar()
        self._request_refresh()
        self._update_scrollbar()
        # Panning fires this for every mouse move; the signal panel recomputes once per batch.
        if not self._range_pending:
            self._range_pending = True
            QTimer.singleShot(0, self._emit_range)

    def _emit_range(self) -> None:
        self._range_pending = False
        self.range_changed.emit(*self._x)

    def _update_scrollbar(self) -> None:
        bar = self.time_scrollbar
        low, high = self._x
        pad = self._padding()
        floor, ceiling = -pad, self._duration + pad
        span = high - low
        if self._duration <= 0 or not self._plots or span <= 0 or span >= (ceiling - floor) * 0.999:
            bar.hide()
            return
        self._scroll_syncing = True
        try:
            bar.setRange(round(floor * SCROLL_UNITS_PER_S), round((ceiling - span) * SCROLL_UNITS_PER_S))
            bar.setPageStep(max(round(span * SCROLL_UNITS_PER_S), 1))
            bar.setSingleStep(max(round(span * SCROLL_UNITS_PER_S / 10), 1))
            bar.setValue(round(low * SCROLL_UNITS_PER_S))
        finally:
            self._scroll_syncing = False
        bar.show()

    def _scrolled(self, value: int) -> None:
        if self._scroll_syncing:
            return
        low, high = self._x
        start = value / SCROLL_UNITS_PER_S
        self.set_x_range(start, start + (high - low))

    def _curve_color(self, entry) -> str:
        """The colour belongs to the entry, so hiding a lane never recolours the rest."""
        curves = self._theme.curves
        return curves[entry.color_index % len(curves)]

    def _add_curves(self, plot, members) -> list[_Curve]:
        """Items of one lane, one set per signal with samples; :meth:`_refresh_lanes` fills them with
        what is on screen.

        Only the visible slice is ever handed to pyqtgraph: its own downsampling
        bins by index, which can draw a solid hold straight across a gap.
        """
        made = []
        for entry, series in members:
            if not len(series.time):
                continue
            color = self._curve_color(entry)
            gaps = series.gaps()
            curve = pg.PlotDataItem(stepMode="right", pen=pg.mkPen(color, width=self._line_width))
            plot.addItem(curve)
            dashed = self._dashed_item(plot, color) if len(gaps) else None
            markers = pg.PlotDataItem(pen=None, symbol="s", symbolSize=self._symbol_size(),
                                      symbolPen=None, symbolBrush=color)
            plot.addItem(markers)
            made.append(_Curve(entry, series, gaps, curve, dashed, markers))
        return made

    def _symbol_size(self) -> int:
        return 3 + 2 * self._line_width

    @contextmanager
    def deferred_refresh(self) -> Iterator[None]:
        """Draw the lanes once, at the end, for changes that each ask for it (a new range, then new samples)."""
        self._deferred += 1
        try:
            yield
        finally:
            self._deferred -= 1
            if not self._deferred and self._refresh_wanted:
                self._refresh_wanted = False
                self._refresh_lanes()

    def _request_refresh(self) -> None:
        if self._deferred:
            self._refresh_wanted = True
        else:
            self._refresh_lanes()

    def _refresh_lanes(self) -> None:
        """Hand every lane the part of its series that is on screen.

        Markers come only while :func:`samples_fit` says they stay apart.
        """
        if not self._plots:
            return
        low, high = self.x_range()
        for view in self._order:
            width = float(view.plot.vb.width())
            columns = int(width) if width >= 1 else FALLBACK_COLUMNS
            span = high - low
            for lane in view.curves:
                times, values = lane.series.time, lane.series.values
                # Only gaps wide enough to show a dash break the solid curve; narrower ones
                # are below a pixel or two and stay solid until the user zooms in.
                gaps = visible_gaps(times, lane.gaps, low, high, MIN_DASH_PX * span / columns) \
                    if span > 0 else lane.gaps
                lane.curve.setData(*display_path(times, values, gaps, low, high, columns))
                if lane.dashed is not None:
                    lane.dashed.setData(*gap_path(times, values, gaps))
                start = int(np.searchsorted(times, low, side="left"))
                stop = int(np.searchsorted(times, high, side="right"))
                if self._show_samples and samples_fit(times, start, stop, low, high, width, self._symbol_size()):
                    lane.markers.setData(times[start:stop], values[start:stop])
                    lane.marked = True
                elif lane.marked:  # filling an empty scatter item again still costs its whole set-up
                    lane.markers.setData([], [])
                    lane.marked = False

    def _label_lane(self, view: _LaneView) -> None:
        """Name the lane on its axis, as CANoe does: the signal name and unit run up the left edge in the signal's
        colour, which the numbers and the axis line take too; a value-table signal shows its texts instead of numbers.

        A one-lane group names its signals side by side, each in its own colour, and keeps the theme's colour for
        the numbers. The full names and units stay in the axis tooltip; a lane that mixes units says so there.
        """
        axis = view.plot.getAxis("left")
        series_list = [series for _entry, series in view.members]
        tip = "\n".join(lane_title(series) for series in series_list)
        units = list(dict.fromkeys(series.unit for series in series_list if series.unit))
        if len(units) > 1:
            tip += "\n" + self._binder.tr("Different units in one lane: {units}", units=", ".join(units))
        if view.left_out:
            tip += "\n" + self._binder.tr("{count} more signals of this group are not drawn in this lane",
                                          count=view.left_out)
        # One shared axis: it names a unit only when every signal has that one.
        shared = units[0] if len(units) == 1 and all(series.unit for series in series_list) else ""
        if len(units) > 1:
            shared = self._binder.tr("mixed units")
        if len(view.members) == 1:
            entry, series = view.members[0]
            color = self._curve_color(entry)
            enum = (series.choices, series.scale, series.offset) if _table_covers(series) else None
            shown = ([(series.ref.signal, color)], color, color, enum, self._theme.grid_line, _extremes(series),
                     series.unit)
        else:
            parts = [(series.ref.signal, self._curve_color(entry)) for entry, series in view.members]
            extremes = [value for _entry, series in view.members for value in _extremes(series)]
            if view.left_out:
                parts.append((self._binder.tr("+{count} not drawn", count=view.left_out), self._theme.plot_fg))
            shown = (parts, self._theme.plot_fg, self._theme.plot_fg, None, self._theme.grid_line, extremes, shared)
        if view.label != (tip, shown):
            view.label = (tip, shown)
            axis.setToolTip(tip)
            axis.configure(*shown)

    def _equalize_axes(self) -> None:
        """Give every lane's axis the same width, the widest any needs: the lanes' time axes then line up."""
        if not self._order:
            return
        wanted = max(view.plot.getAxis("left").required_width() for view in self._order)
        # Never narrower again while the lanes are the same ones, or scrolling would shift the time axis.
        width = self._axis_width = max(self._axis_width, AXIS_MIN_WIDTH, min(AXIS_MAX_WIDTH, wanted))
        for view in self._order:
            axis = view.plot.getAxis("left")
            if int(axis.maximumWidth()) != width:
                axis.setWidth(width)

    # -- hover ---------------------------------------------------------------------

    def _make_bar(self) -> MarkerBar:
        return MarkerBar(AXIS_MIN_WIDTH, *self._marker_colors())

    def _preview_drop(self, mime) -> bool:
        if self.drop_preview is None:
            return True
        lines, takes = self.drop_preview(mime)
        self._drop_overlay.show_lines(lines, not takes)
        return takes

    def eventFilter(self, watched, event) -> bool:
        """The mouse on the marker strip: its clicks and drags are read here, before the scene sees them.
        Signals dragged over the empty graph are handled as on the lanes."""
        kind = event.type()
        if kind in _DRAG_HANDLERS and watched is self.empty_area and _has_signals(event.mimeData()):
            getattr(self.canvas, _DRAG_HANDLERS[kind])(event)
            return True
        if watched is self.canvas.viewport() and self._order and self._bar_mouse(event):
            return True
        # Shift+wheel scrolls the lanes; the wheel alone keeps zooming the plot under the mouse.
        if (watched is self.canvas.viewport() and kind == QEvent.Type.Wheel and not self.lane_scrollbar.isHidden()
                and event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            delta = event.angleDelta().y() or event.angleDelta().x()
            if delta:
                self.scroll_lanes(self._first + (-1 if delta > 0 else 1))
            return True
        return super().eventFilter(watched, event)

    def _bar_mouse(self, event) -> bool:
        kind = event.type()
        if kind not in _BAR_EVENTS:
            return False
        scene_pos = self.canvas.mapToScene(event.position().toPoint())
        seconds = self._bar.seconds_at(self._bar.mapFromScene(scene_pos).x())
        shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        left = event.button() == Qt.MouseButton.LeftButton
        pixel = event.position().x()
        if self._grab is not None:
            if kind == QEvent.Type.MouseMove:
                if abs(pixel - self._grab_x) > DRAG_START_PX:
                    self._grab_moved = True
                if self._grab_moved:
                    self._bar_dragged(self._grab, seconds, shift)
                return True
            if kind == QEvent.Type.MouseButtonRelease and left:
                grabbed, self._grab = self._grab, None
                if self._grab_moved:
                    self.handle_bar_release(grabbed, seconds, shift)
                else:  # a click on a flag, not a drag: the marker stays where it is
                    self._drag = None
                    self._push_marks()
                return True
            return False
        if kind == QEvent.Type.MouseMove or not self._bar.sceneBoundingRect().contains(scene_pos):
            return False
        if kind == QEvent.Type.MouseButtonDblClick and left:
            self.handle_bar_double_click(seconds, shift)
        elif kind == QEvent.Type.MouseButtonPress and left:
            self._grab = self.handle_bar_press(seconds)
            self._grab_x, self._grab_moved = pixel, False
        elif kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.RightButton:
            self.handle_bar_menu(seconds, event.globalPosition().toPoint())
        return True

    def _resized(self) -> None:
        self.hide_cursor_label()
        self._sync_bar()
        self._request_refresh()

    def _sync_bar(self) -> None:
        """The strip shows the lanes' time range over the lanes' plot area (see :class:`MarkerBar`)."""
        master = self._master
        if master is None:
            return
        low, high = self._x
        area = master.vb.sceneBoundingRect()
        self._bar.set_view(low, high, area.left() - self._bar.sceneBoundingRect().left(), area.width())

    def _marker_colors(self) -> tuple[QColor, QColor, QColor]:
        """Default flag colour, label text and label backdrop of the theme."""
        backdrop = QColor(self._theme.plot_bg)
        backdrop.setAlpha(LABEL_BACKDROP_ALPHA)
        return QColor(self._theme.marker), QColor(self._theme.plot_fg), backdrop

    # -- markers -------------------------------------------------------------------

    def set_markers(self, marks: Sequence[MarkerMark]) -> None:
        """Draw these markers: flags in the strip, a line through every lane."""
        self._marks = tuple(marks)
        self._push_marks()

    def _display_marks(self) -> tuple[MarkerMark, ...]:
        if self._drag is None:
            return self._marks
        marker_id, seconds = self._drag
        return tuple(
            MarkerMark(m.id, seconds, m.name, m.color, m.locked, m.tooltip) if m.id == marker_id else m
            for m in self._marks
        )

    def _push_marks(self) -> None:
        marks = self._display_marks()
        self._bar.configure(marks, *self._marker_colors())
        default = QColor(self._theme.marker)
        for view in self._order:
            if view.markers is not None:
                view.markers.set_marks(marks, default)

    def marks_on_screen(self) -> list[MarkerMark]:
        """The markers whose flag is inside the time range on screen."""
        low, high = self.x_range()
        return [mark for mark in self._display_marks() if low <= mark.seconds <= high]

    def _seconds_per_pixel(self) -> float:
        low, high = self.x_range()
        width = self._bar.plot_width if self._order else 0.0
        return (high - low) / (width if width >= 1 else FALLBACK_COLUMNS)

    def mark_near(self, seconds: float) -> MarkerMark | None:
        """The marker whose flag is within :data:`GRAB_DISTANCE_PX` of ``seconds`` on screen, the closest one."""
        tolerance = GRAB_DISTANCE_PX * self._seconds_per_pixel()
        near = [mark for mark in self._marks if abs(mark.seconds - seconds) <= tolerance]
        return min(near, key=lambda mark: abs(mark.seconds - seconds)) if near else None

    def handle_bar_double_click(self, seconds: float, shift: bool = False) -> None:
        """A double-click on the strip: ask for a marker there, on the nearest sample unless Shift is held.

        A double-click on a flag adds nothing: it would stack a second marker on the first.
        """
        if self.mark_near(seconds) is not None:
            return
        self.marker_add_requested.emit(seconds if shift else self._snap(seconds))

    def handle_bar_press(self, seconds: float) -> int | None:
        """A press on the strip: the id of the marker grabbed, ``None`` for none or a locked one."""
        mark = self.mark_near(seconds)
        if mark is None:
            return None
        if mark.locked:
            self.marker_move_refused.emit(mark.id)
            return None
        self._drag = (mark.id, mark.seconds)
        return mark.id

    def _bar_dragged(self, marker_id: int, seconds: float, shift: bool = False) -> None:
        self._drag = (marker_id, seconds if shift else self._snap(seconds))
        self._push_marks()

    def handle_bar_release(self, marker_id: int, seconds: float, shift: bool = False) -> None:
        """The drag of a marker ended at ``seconds``; it lands on the nearest sample unless Shift is held."""
        self._drag = None
        self._push_marks()
        self.marker_moved.emit(marker_id, seconds if shift else self._snap(seconds))

    def handle_bar_menu(self, seconds: float, point) -> None:
        mark = self.mark_near(seconds)
        self.marker_menu_requested.emit(None if mark is None else mark.id, point, seconds)

    def _hover_moved(self, event) -> None:
        """The mouse moved over the canvas (``event`` is the proxy's ``(scene position,)``)."""
        self._hover(event[0])

    def _lane_at(self, scene_pos):
        """The lane view whose plot area contains ``scene_pos``, or ``None``."""
        return next((view for view in self._order if view.plot.vb.sceneBoundingRect().contains(scene_pos)), None)

    def _marker_tip_at(self, scene_pos) -> str | None:
        """The tooltip of the marker flag under ``scene_pos`` on the strip, or ``None``."""
        if not self._order or not self._bar.sceneBoundingRect().contains(scene_pos):
            return None
        mark = self.mark_near(self._bar.seconds_at(self._bar.mapFromScene(scene_pos).x()))
        if mark is None:
            return None
        shown = [series for view in self._order for _entry, series in view.members]  # the lanes on screen
        values = marker_value_text("", shown, mark.seconds, self._binder.tr) if shown else ""
        return f"{mark.tooltip}\n\n{values}" if values else mark.tooltip

    def cursor_near(self, scene_pos) -> tuple[int, _LaneView] | None:
        """``(cursor, lane view)`` when ``scene_pos`` is in a lane within :data:`CURSOR_LABEL_PX` of a shown
        cursor line, the closer cursor first; ``None`` otherwise."""
        view = self._lane_at(scene_pos)
        if view is None:
            return None
        near = []
        for cursor in (0, 1):
            if not self._visible_cursors[cursor]:
                continue
            line_x = view.plot.vb.mapViewToScene(QPointF(self.cursor_time[cursor], 0.0)).x()
            distance = abs(scene_pos.x() - line_x)
            if distance <= CURSOR_LABEL_PX:
                near.append((distance, cursor))
        return (min(near)[1], view) if near else None

    def marker_near(self, scene_pos) -> tuple[MarkerMark, _LaneView] | None:
        """``(marker, lane view)`` when ``scene_pos`` is in a lane within :data:`CURSOR_LABEL_PX` of a marker's
        line, the closest marker first; ``None`` otherwise."""
        view = self._lane_at(scene_pos)
        if view is None:
            return None
        near = []
        for mark in self._display_marks():
            distance = abs(scene_pos.x() - view.plot.vb.mapViewToScene(QPointF(mark.seconds, 0.0)).x())
            if distance <= CURSOR_LABEL_PX:
                near.append((distance, mark.id, mark))
        return (min(near)[2], view) if near else None

    def _label_near(self, scene_pos):
        """What the value label would be for: a cursor line wins over a marker line within reach."""
        cursor = self.cursor_near(scene_pos)
        if cursor is not None:
            return ("cursor", cursor[0]), cursor[1]
        marker = self.marker_near(scene_pos)
        return (("marker", marker[0].id), marker[1]) if marker is not None else None

    def _label_seconds(self, key: tuple[str, int]) -> float:
        """The time of the cursor or marker the label belongs to."""
        kind, number = key
        if kind == "cursor":
            return self.cursor_time[number]
        return next((mark.seconds for mark in self._display_marks() if mark.id == number), 0.0)

    def _hover(self, scene_pos) -> None:
        # A pressed button means a drag (a cursor, the view): a label would only trail it.
        if QApplication.mouseButtons() != Qt.MouseButton.NoButton:
            self._hide_marker_tip()
            self.hide_cursor_label()
            return
        tip = self._marker_tip_at(scene_pos)
        if tip is None:
            self._hide_marker_tip()
        else:
            viewport = self.canvas.viewport()
            QToolTip.showText(viewport.mapToGlobal(self.canvas.mapFromScene(scene_pos)), tip, viewport)
            self._marker_tip_shown = True
        target = self._label_near(scene_pos)
        if target is None:
            self.hide_cursor_label()
            return
        self._label_mouse = scene_pos
        if self.cursor_label.isVisible() and self._same_target(target):
            self._place_cursor_label()  # the label follows the mouse up and down the line
            return
        self.cursor_label.hide()
        self._label_target = target
        self._cursor_label_timer.start()  # restarted on every move: the label waits until the mouse rests

    def _same_target(self, target) -> bool:
        return self._label_target is not None and self._label_target[0] == target[0] \
            and self._label_target[1] is target[1]

    def _show_cursor_label(self) -> None:
        """The mouse rested near a cursor: show the value of its lane at the cursor's time."""
        if self._label_mouse is None or self._label_target is None:
            return
        target = self._label_near(self._label_mouse)
        if target is None or not self._same_target(target):
            self.hide_cursor_label()
            return
        key, view = target
        series_list = [series for _entry, series in view.members]
        seconds = self._label_seconds(key)
        if key[0] == "cursor":
            text = cursor_value_text(series_list, seconds, self._binder.tr)
        else:
            name = next((mark.name for mark in self._display_marks() if mark.id == key[1]), "")
            text = marker_value_text(name, series_list, seconds, self._binder.tr)
        self.cursor_label.setText(text)
        self.cursor_label.show()
        self._place_cursor_label()

    def _place_cursor_label(self) -> None:
        """Beside the cursor line (right of it, left near the lane's right edge), at the mouse's height kept
        inside the lane."""
        key, view = self._label_target
        area = view.plot.vb.sceneBoundingRect()
        line_x = view.plot.vb.mapViewToScene(QPointF(self._label_seconds(key), 0.0)).x()
        size = self.cursor_label.boundingRect()
        right = line_x + CURSOR_LABEL_GAP_PX + size.width() <= area.right()
        self.cursor_label.setAnchor((0, 0.5) if right else (1, 0.5))
        half = size.height() / 2
        y = self._label_mouse.y()
        y = area.center().y() if area.height() <= 2 * half else min(max(y, area.top() + half), area.bottom() - half)
        x = line_x + CURSOR_LABEL_GAP_PX if right else line_x - CURSOR_LABEL_GAP_PX
        self.cursor_label.setPos(x, y)

    def hide_cursor_label(self) -> None:
        """Stop waiting for the mouse to rest and hide the cursor value label."""
        self._cursor_label_timer.stop()
        self._label_target = None
        self.cursor_label.hide()

    def cursor_label_text(self) -> str | None:
        """The text of the cursor value label while it shows."""
        return self.cursor_label.toPlainText() if self.cursor_label.isVisible() else None

    def _hide_marker_tip(self) -> None:
        if self._marker_tip_shown:
            self._marker_tip_shown = False
            QToolTip.hideText()

    def _mouse_left(self) -> None:
        self._hide_marker_tip()
        self.hide_cursor_label()

    def _style_cursor_label(self) -> None:
        theme = self._theme
        label = self.cursor_label
        label.setColor(QColor(theme.text))
        label.fill = pg.mkBrush(QColor(theme.surface))
        label.border = pg.mkPen(QColor(theme.border))
        label.update()

    def _cursor_dragged(self, cursor: int, line) -> None:
        if self._syncing:
            return
        seconds = float(line.value())
        snap = getattr(line, "moving", False) and not (
            QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier)
        if snap:
            # A drag lands on the nearest sample of the lane it happens in; Shift drags freely.
            lane = self._cursors[cursor].index(line)
            if lane < len(self._order):
                series = self._lane_series(self._order[lane])
                self._dragged_ref = series.ref
                seconds = self._snap(seconds, series)
        self._syncing = True
        try:
            self.cursor_time[cursor] = seconds
            for other in self._cursors[cursor]:
                if other is not line or other.value() != seconds:
                    other.setValue(seconds)
        finally:
            self._syncing = False
        self._update_delta()
        if cursor == 0:
            self.cursor_moved.emit(seconds)

    def _lane_series(self, view: _LaneView):
        """The series a cursor drag in ``view`` snaps to: the selected signal when it is in the lane,
        else the first one with samples."""
        series_list = [series for _entry, series in view.members]
        chosen = next((series for series in series_list if series.ref == self._focus), None)
        return chosen or next((series for series in series_list if len(series.time)), series_list[0])

    def _stepping_series(self):
        """The signal the sample keys walk: the selected one, else the last dragged lane."""
        series = self.selected_series()
        if series is None and self._dragged_ref is not None:
            series = next((item for item in self.series if item.ref == self._dragged_ref), None)
        return series

    def _snap(self, seconds: float, series=None) -> float:
        """``seconds`` moved onto the nearest sample of ``series`` (default: the one looked at).

        A sample off screen is no snap target: the cursor stays where the user looks.
        """
        if series is None:
            series = self._stepping_series() or next((item for item in self.series if len(item.time)), None)
        nearest = series.nearest_sample(seconds) if series is not None else None
        low, high = self.x_range()
        return nearest if nearest is not None and low <= nearest <= high else seconds

    def _update_delta(self) -> None:
        """Both cursors moved or changed state: repaint t1, t2 and Δt, and tell the panel.

        Each shown cursor reads its time; Δt joins them only while both are shown.
        """
        first, second = self.cursor_time
        shown_first, shown_second = self._visible_cursors
        self._delta_text = cursor_readout_text(
            self.cursor_mode(), first, second, self._time_digits, self._binder.tr)
        self.hide_cursor_label()
        cursors = (first, second, shown_first, shown_second)
        # A redraw of the same cursors (a decode that arrived, a live tick) leaves a notice up for its time.
        if not (self._notice_timer.isActive() and cursors == self._reported_cursors):
            self._notice_timer.stop()
            self.delta_label.setText(self._delta_text)
            self.delta_label.setToolTip("")
        self._update_readout_geometry()
        if cursors != self._reported_cursors:  # new lanes are no news about the cursors
            self._reported_cursors = cursors
            self.cursors_changed.emit()

    def show_notice(self, key: str, **parameters: object) -> None:
        """Say why a step did nothing: in place of the t1/t2 text for a few seconds, never a dialog."""
        text = self._binder.tr(key, **parameters)
        self.delta_label.setText(text)
        self.delta_label.setToolTip(text)  # the label keeps its width: a long notice is cut, the tooltip has it all
        self._notice_timer.start()
        self.notice.emit(text)

    def _refresh_delta_text(self) -> None:
        self.delta_label.setText(getattr(self, "_delta_text", ""))
        self.delta_label.setToolTip("")
