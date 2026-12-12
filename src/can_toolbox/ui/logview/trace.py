"""Flat trace table: a :class:`LogView` painted one cell at a time, expandable into signals.

The trace is a list of rows, not a tree: every frame is a top-level row and the signal rows of an
expanded frame follow it; in chronological mode a marker is a row of its own between two frames. :class:`TraceLayout` maps flat rows to (frame position, child index), so
a view that asks only for the rows on screen costs the same for a thousand frames or for millions.
"""

from __future__ import annotations

import datetime
from collections import OrderedDict
from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Signal
from PySide6.QtGui import QColor

from can_toolbox.canlog.workspace import TraceDisplay
from can_toolbox.ui import theme as app_theme
from can_toolbox.ui.logview.trace_layout import MARKER_ROW, TraceLayout

COLUMNS = ("Time", "Chn", "ID", "Name", "Dir", "Type", "DLC", "Data", "Source")
NAME_COLUMN = 3
DATA_COLUMN = 7
# The file a frame came from; shown on request, since it only says something when logs are merged.
SOURCE_COLUMN = 8
# Column 0 of a top-level row answers this role for the delegate: None for a frame without signals,
# False for one that can be expanded, True for one that is.
EXPAND_ROLE = Qt.ItemDataRole.UserRole + 1
# Column 0 of the reference frame's row answers True; the delegate marks it.
REFERENCE_ROLE = Qt.ItemDataRole.UserRole + 2
# The Data cell of a frame of the reference's message answers the indexes of the bytes that differ from
# the reference (None when it is the reference, another message or identical).
DIFF_ROLE = Qt.ItemDataRole.UserRole + 3
# Copy refuses a selection larger than this: formatting every cell happens on the GUI thread.
COPY_LIMIT = 1_000_000
# Frames whose decoded signals the model keeps; the rows on screen are decoded again when they scroll back.
DECODE_CACHE = 4096
# The columns written in the mono font: by kind of row.
FRAME_MONO = frozenset((0, 2, DATA_COLUMN))
SIGNAL_MONO = frozenset((DATA_COLUMN,))
MARKER_MONO = frozenset((0, DATA_COLUMN))


@dataclass(frozen=True)
class RowRecord:
    """Everything the view draws of one row; built from the same functions :meth:`TraceModel.data` answers with."""

    texts: tuple[str, ...]  # one per column
    color: QColor | None  # of the whole row's text; None: the theme's text colour
    mono: frozenset[int]
    background: QColor | None = None
    signal: bool = False  # a signal row: its name is indented
    expanded: bool | None = None  # None: a row without an arrow
    reference: bool = False
    changed: tuple[int, ...] | None = None  # data bytes that differ from the reference frame's


class _Engine:
    """The canlog names a cell is formatted with, imported once and only when a view is set: opening the window must
    not load the engine, and an ``import`` in ``data()`` runs for every cell drawn."""

    def __init__(self) -> None:
        from can_toolbox.canlog.database import decode_frame
        from can_toolbox.canlog.decode import frame_keys
        from can_toolbox.canlog.table import FLAG_ERROR, FLAG_EXTENDED, FLAG_REMOTE, FLAG_RX
        from can_toolbox.canlog.text import clean_comment
        from can_toolbox.canlog.view import format_data, format_id, frame_type

        self.FLAG_ERROR, self.FLAG_EXTENDED = FLAG_ERROR, FLAG_EXTENDED
        self.FLAG_REMOTE, self.FLAG_RX = FLAG_REMOTE, FLAG_RX
        self.decode_frame, self.frame_keys, self.clean_comment = decode_frame, frame_keys, clean_comment
        self.format_data, self.format_id, self.frame_type = format_data, format_id, frame_type


_engine_names: _Engine | None = None


def _engine() -> _Engine:
    global _engine_names
    if _engine_names is None:
        _engine_names = _Engine()
    return _engine_names



def column_alignment(column: int) -> int:
    """How a trace column's header and frame cells are aligned: Time and DLC right, Chn centred, the rest left."""
    horizontal = {0: Qt.AlignmentFlag.AlignRight, 1: Qt.AlignmentFlag.AlignHCenter,
                  6: Qt.AlignmentFlag.AlignRight}.get(column, Qt.AlignmentFlag.AlignLeft)
    return int(horizontal | Qt.AlignmentFlag.AlignVCenter)


class CopyTooLarge(ValueError):
    """More rows were selected than Copy takes."""

    def __init__(self, count: int) -> None:
        super().__init__(f"{count} rows exceed the copy limit of {COPY_LIMIT}")
        self.count = count


def number_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.6g}"
    return str(value)


class TraceModel(QAbstractTableModel):
    """Flat rows over a :class:`LogView`: one per frame, plus one per signal of an expanded frame.

    Chronological mode lists every filtered frame. Fixed position lists one row per channel and ID,
    each showing its newest frame at the cursor and greyed while that message has not appeared yet.
    Cells are formatted only when painted. Moving the cursor swaps the frames under the rows
    (:meth:`update_rows`) without resetting the model, so expanded rows and the selection stay.
    Expanding a row decodes its frame; the decode is cached per frame.
    """

    # (frame position, child rows kept): the signal rows past ``kept`` are about to go.
    children_removing = Signal(int, int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.view = None
        self.rows = None
        # How the Time column reads: "relative", "absolute" or "reference" (Δt to the reference frame).
        self.time_mode = "relative"
        # Row of ``view.frames`` that Time and Data are compared with; None without a reference.
        self.reference_row: int | None = None
        self.time_digits = 6
        self.display = TraceDisplay()
        self.headers = list(COLUMNS)
        self._source_names: list[str] = []
        self._engine: _Engine | None = None
        self._mono = app_theme.mono_font()
        self._layout = TraceLayout()
        # Decoded signals of the rows shown lately (least recently used first), at most DECODE_CACHE.
        self._decoded: OrderedDict[int, list] = OrderedDict()
        # Per row: whether its frame is at or before the cursor (None: all are).
        self.present = None
        # Frames the user expanded that have no signals right now (the cursor is before their first
        # frame, or a multiplexed message has none); they open again when signals come back.
        self._dormant: set[int] = set()
        # The markers shown as rows (chronological mode), in time order; see TraceLayout.set_markers.
        self._markers: list = []

    # -- display ---------------------------------------------------------------------

    @property
    def source_names(self) -> list[str]:
        """Names of the measurement sources, indexed like ``LogView.source_of``."""
        return self._source_names

    @source_names.setter
    def source_names(self, names: list[str]) -> None:
        if names != self._source_names:
            self._source_names = names
            self._repaint_all()

    def set_display(self, display: TraceDisplay) -> None:
        """Write IDs, data bytes and signal values the new way."""
        if display != self.display:
            self.display = display
            self._repaint_all()

    @property
    def absolute_time(self) -> bool:
        return self.time_mode == "absolute"

    def set_time_mode(self, mode: str) -> None:
        if mode != self.time_mode:
            self.time_mode = mode
            if self.rowCount():
                self.dataChanged.emit(self.index(0, 0), self.index(self.rowCount() - 1, 0))

    def set_reference(self, row: int | None) -> None:
        """Compare with frame ``row`` of the view's frame table (``None`` clears the reference)."""
        if row == self.reference_row:
            return
        self.reference_row = row
        self._repaint_all()

    def set_time_digits(self, digits: int) -> None:
        if digits != self.time_digits:
            self.time_digits = digits
            self._repaint_all()

    def _repaint_all(self) -> None:
        if self.rows is not None and self.rowCount():
            self.dataChanged.emit(self.index(0, 0), self.index(self.rowCount() - 1, len(COLUMNS) - 1))

    def _id_text(self, arbitration_id: int, extended: bool) -> str:
        if self.display.id_hex:
            return self._engine.format_id(arbitration_id, extended)
        return f"{arbitration_id}x" if extended else str(arbitration_id)

    def _data_text(self, data: bytes) -> str:
        return self._engine.format_data(data) if self.display.data_hex else " ".join(str(byte) for byte in data)

    # -- selection -------------------------------------------------------------------

    def copy_text(self, flat_rows, columns) -> str:
        """The rows as tab-separated text with a header line, cells as the trace shows them.

        ``flat_rows`` are table rows (frames and the signal rows of open frames), ``columns`` the
        columns to write in order. A selection past :data:`COPY_LIMIT` raises :class:`CopyTooLarge`
        instead of being cut short.
        """
        flat = np.unique(np.asarray(flat_rows, np.int64))
        if len(flat) > COPY_LIMIT:
            raise CopyTooLarge(len(flat))
        lines = ["\t".join(self.headers[column] for column in columns)]
        for row in flat.tolist():
            cells = (self.index(row, column).data() for column in columns)
            lines.append("\t".join("" if cell is None else str(cell).replace("\t", " ").replace("\n", " ")
                                  for cell in cells))
        return "\n".join(lines)

    def frame_rows_at(self, flat_rows) -> np.ndarray:
        """Rows of the frame table behind table rows: what Export Selection cuts.

        A signal row stands for its frame; each frame counts once; a frame that is not shown yet
        (greyed in fixed position) shows no frame and drops out. In fixed position a row stands for
        the frame it shows at the cursor.
        """
        if self.rows is None:
            return np.zeros(0, np.int64)
        flat = np.unique(np.asarray(flat_rows, np.int64))
        flat = flat[(flat >= 0) & (flat < self.rowCount())]
        if self._layout.row_count() == self._layout.top_count:
            positions = flat
        else:
            positions = np.unique(self._layout.positions_of(flat))
            positions = positions[positions >= 0]  # a marker row stands for no frame
        if self.present is not None:
            positions = positions[np.asarray(self.present, np.bool_)[positions]]
        return np.asarray(self.rows)[positions].astype(np.int64)

    def drag_mime(self, flat_rows):
        """What dragging these table rows onto the graph or the signal list carries, or ``None``.

        A frame row a DBC describes carries its message (all its signals, in DBC order), a signal row
        that signal; marker rows, error frames, frames without a DBC message and frames not shown yet
        carry nothing. Both kinds can travel together. A signal row is named from the first frame of
        its kind in the selection, so a multiplexed message contributes one signal per child index.
        """
        from can_toolbox.canlog.decode import frame_keys
        from can_toolbox.canlog.refs import SignalRef
        from can_toolbox.ui.graphics import MessageDrop, messages_to_mime, refs_to_mime

        if self.rows is None or self.view is None:
            return None
        flat = np.unique(np.asarray(flat_rows, np.int64))
        flat = flat[(flat >= 0) & (flat < self.rowCount())]
        if not len(flat):
            return None
        positions = self._layout.positions_of(flat)
        children = self._layout.children_of(flat)
        if self.present is not None:
            shown = positions >= 0
            shown[shown] = np.asarray(self.present, np.bool_)[positions[shown]]
            positions, children = positions[shown], children[shown]
        else:
            keep = positions >= 0
            positions, children = positions[keep], children[keep]
        frames = self.view.frames
        database = self.view.database

        def kinds(chosen: np.ndarray):
            """The distinct ``channel << 33 | key`` of the data frames at ``chosen`` positions."""
            rows = np.asarray(self.rows, np.int64)[chosen]
            keys = frame_keys(frames.take(rows))
            pairs = (frames.channel[rows].astype(np.int64) << 33) | keys
            return np.unique(pairs[keys >= 0])

        messages: list[MessageDrop] = []
        for pair in kinds(positions[children == -1]).tolist():
            channel, key = pair >> 33, pair & 0xFFFFFFFF
            codec = database.codec(key, channel)
            if codec is not None:
                messages.append(MessageDrop(channel, key, codec.name,
                                            tuple(signal.name for signal in codec.message.signals)))
        refs: list[SignalRef] = []
        signal_rows = children >= 0
        if signal_rows.any():
            chosen, child = positions[signal_rows], children[signal_rows]
            rows = np.asarray(self.rows, np.int64)[chosen]
            keys = frame_keys(frames.take(rows))
            pairs = (frames.channel[rows].astype(np.int64) << 33) | keys
            _, first = np.unique(pairs * 4096 + child, return_index=True)
            for index in np.sort(first).tolist():
                values = self.signals_at(int(chosen[index]))
                codec = database.codec(int(keys[index]), int(frames.channel[rows[index]]))
                if codec is not None and int(child[index]) < len(values):
                    ref = SignalRef(int(frames.channel[rows[index]]), int(keys[index]), codec.name,
                                    values[int(child[index])].name).follow()
                    if ref not in refs:
                        refs.append(ref)
        if not messages and not refs:
            return None
        data = refs_to_mime(refs) if refs else None
        return messages_to_mime(messages, data) if messages else data

    # -- rows ------------------------------------------------------------------------

    def set_rows(self, view, rows, present=None, markers=()) -> None:
        """Show ``rows`` of ``view``; everything is collapsed. ``markers`` (time order) become marker rows."""
        self.beginResetModel()
        if view is not None:
            self._engine = _engine()
        self.view = view
        self.rows = rows
        self.present = present
        self._layout.reset(0 if rows is None else len(rows))
        self._markers = list(markers) if rows is not None else []
        self._layout.set_markers(self._anchors_of(self._markers))
        self._decoded.clear()
        self._dormant = set()
        self.endResetModel()

    def append_rows(self, rows) -> None:
        """More frames at the end of the same view (a live capture): ``rows`` is the whole new list, which only
        extends the old one. Expansion, selection and the decoded rows stay; no markers are shown."""
        if self.rows is None or self._markers:
            self.set_rows(self.view, rows)
            return
        added = len(rows) - len(self.rows)
        if added < 0:
            self.set_rows(self.view, rows)
            return
        if not added:
            self.rows = rows
            return
        first = self._layout.row_count()
        self.beginInsertRows(QModelIndex(), first, first + added - 1)
        self.rows = rows
        self._layout.grow(added)
        self.endInsertRows()

    def _anchors_of(self, markers) -> np.ndarray:
        """Per marker, the position of the first frame after it (after the frames at its own time)."""
        if not markers or self.rows is None:
            return np.empty(0, np.int64)
        times = np.asarray(self.view.frames.time_ns)[np.asarray(self.rows, np.int64)]
        return np.searchsorted(times, np.array([marker.time_ns for marker in markers], np.int64), side="right")

    def set_markers(self, markers) -> None:
        """Other marker rows (chronological mode); expansion and the selection stay."""
        if self.rows is None:
            self._markers = []
            return
        markers = list(markers)
        if [(m.id, m.time_ns, m.name, m.comment, m.group) for m in markers] == [
                (m.id, m.time_ns, m.name, m.comment, m.group) for m in self._markers]:
            self._markers = markers  # same rows; a colour or a flag changed
            return
        anchors = self._anchors_of(markers)

        def change() -> None:
            self._markers = markers
            self._layout.set_markers(anchors)

        self._relayout(change)

    def marker_at(self, index: QModelIndex):
        """The marker shown in a row, or ``None`` for a frame or signal row."""
        if not index.isValid() or self.rows is None:
            return None
        found = self._layout.marker_index(index.row())
        return self._markers[found] if found >= 0 else None

    def marker_row(self, marker_id: int) -> int:
        """The row showing marker ``marker_id``; -1 when it is not shown."""
        for found, marker in enumerate(self._markers):
            if marker.id == marker_id:
                return self._layout.marker_row(found)
        return -1

    def update_rows(self, rows, present=None) -> None:
        """Show other frames under the same rows (the cursor moved); keeps expansion and selection."""
        if self.rows is None or len(rows) != len(self.rows):
            self.set_rows(self.view, rows, present)
            return
        old_rows, old_present = self.rows, self.present
        count = len(rows)
        was = np.ones(count, np.bool_) if old_present is None else np.asarray(old_present, np.bool_)
        now = np.ones(count, np.bool_) if present is None else np.asarray(present, np.bool_)
        changed = np.flatnonzero((np.asarray(old_rows) != np.asarray(rows)) | (was != now))
        if not len(changed):
            return
        self.rows = rows
        self.present = present
        # An open row may now have another number of signals (a multiplexed message, or a message
        # that is not there yet at the cursor); rows are inserted or removed to match.
        open_rows = np.union1d(self._layout.expanded_positions(), np.fromiter(self._dormant, np.int64))
        for position in changed[np.isin(changed, open_rows)].tolist():
            self._resize_children(position)
        first = int(changed.min())
        last = int(changed.max())
        top = self._layout.row_of(first)
        bottom = self._layout.row_of(last) + self._layout.child_count(last)
        self.dataChanged.emit(self.index(top, 0), self.index(bottom, len(COLUMNS) - 1))

    def _resize_children(self, position: int) -> None:
        """Give an expanded (or dormant) frame as many signal rows as its frame now has."""
        old = self._layout.child_count(position)
        new = len(self.signals_at(position))
        if new == old:
            return
        base = self._layout.row_of(position) + 1
        if new < old:
            self.children_removing.emit(position, new)
            self.beginRemoveRows(QModelIndex(), base + new, base + old - 1)
            self._set_children(position, new)
            self.endRemoveRows()
        else:
            self.beginInsertRows(QModelIndex(), base + old, base + new - 1)
            self._set_children(position, new)
            self.endInsertRows()
        if new:
            self._dormant.discard(position)
        else:
            self._dormant.add(position)

    def _set_children(self, position: int, count: int) -> None:
        self._layout.collapse(position)
        self._layout.expand(position, count)

    def top_count(self) -> int:
        """Number of frame rows, whether or not they are expanded."""
        return self._layout.top_count

    def is_present(self, position: int) -> bool:
        return self.present is None or bool(self.present[position])

    def frame_row(self, position: int) -> int:
        """Row of the frame table shown at a top-level position."""
        return int(self.rows[position])

    def locate(self, index: QModelIndex) -> tuple[int, int]:
        """``(top-level position, child index)`` of a row; the child index is -1 for a frame row.

        A marker row gives ``(the position of the frame after it, MARKER_ROW)``.
        """
        return self._layout.locate(index.row())

    def frame_position(self, index: QModelIndex) -> int | None:
        """The frame a row stands for (a signal row stands for its frame); ``None`` for a marker row."""
        position, child = self._layout.locate(index.row())
        return None if child == MARKER_ROW else position

    def top_index(self, position: int, column: int = 0) -> QModelIndex:
        """Index of the frame row at a top-level position."""
        return self.index(self._layout.row_of(position), column)

    def _position_of(self, row: int) -> tuple[int, int]:
        # Nothing expanded (the common case): a flat row is a position.
        if self._layout.row_count() == self._layout.top_count:
            return row, -1
        return self._layout.locate(row)

    # -- expansion -------------------------------------------------------------------

    def is_expanded(self, position: int) -> bool:
        return self._layout.is_expanded(position)

    def expand(self, position: int) -> bool:
        """Show the signals of the frame at ``position``; False when it has none or is open already."""
        if self.rows is None or self._layout.is_expanded(position):
            return False
        count = len(self.signals_at(position))
        if not count:
            return False
        first = self._layout.row_of(position) + 1
        self.beginInsertRows(QModelIndex(), first, first + count - 1)
        self._layout.expand(position, count)
        self.endInsertRows()
        self._dormant.discard(position)
        return True

    def collapse(self, position: int) -> bool:
        """Hide the signals of the frame at ``position``; False when it is not expanded."""
        if self.rows is None:
            return False
        count = self._layout.child_count(position)
        if not count:
            was_dormant = position in self._dormant
            self._dormant.discard(position)
            return was_dormant
        first = self._layout.row_of(position) + 1
        self.children_removing.emit(position, 0)
        self.beginRemoveRows(QModelIndex(), first, first + count - 1)
        self._layout.collapse(position)
        self.endRemoveRows()
        return True

    def toggle(self, position: int) -> None:
        if not self.expand(position):
            self.collapse(position)

    def expand_all(self, counts: np.ndarray, counted_rows: np.ndarray | None = None) -> None:
        """Expand every frame; ``counts[i]`` is how many signal rows the frame at position ``i`` has.

        The counts come from ``database.signal_counts`` (no decoding here: the signals of the rows on
        screen are decoded when they are drawn). Frames after the cursor (``present`` False) have none.
        """
        if self.rows is None:
            return
        counts = np.array(counts, np.int64)
        if counted_rows is not None and self.rows is not counted_rows:
            # The cursor moved other frames under these positions while the counts were made: count those again.
            for position in np.flatnonzero(np.asarray(self.rows) != np.asarray(counted_rows)).tolist():
                counts[position] = len(self.signals_at(position))
        if self.present is not None:
            counts = np.where(self.present, counts, 0)
        self._dormant = set()
        self._relayout(lambda: self._layout.expand_all(counts))

    def collapse_all(self) -> None:
        if self.rows is None:
            return
        self._dormant = set()
        self._relayout(self._layout.collapse_all)
        self._decoded.clear()

    def _relayout(self, change) -> None:
        """Run ``change`` on the layout, then move the persistent indexes (selection) to their rows.

        A signal row that no longer exists falls back to its frame.
        """
        self.layoutAboutToBeChanged.emit()
        old = self.persistentIndexList()
        located = [(self._layout.locate(index.row()), index.column()) for index in old]
        # A marker row is followed by its marker, not by its row number: markers may be replaced.
        ids = {index.row(): self._markers[self._layout.marker_index(index.row())].id
               for index in old if self._layout.marker_index(index.row()) >= 0}
        old_rows = [index.row() for index in old]
        change()
        last = self._layout.top_count - 1
        new = []
        for ((position, child), column), old_row in zip(located, old_rows):
            if child == MARKER_ROW:
                row = self.marker_row(ids[old_row])
                if row < 0 and last >= 0:  # the marker went: its neighbour frame takes the selection
                    row = self._layout.row_of(min(position, last))
                new.append(self.index(row, column) if row >= 0 else QModelIndex())
                continue
            if child >= self._layout.child_count(position):
                child = -1
            new.append(self.index(self._layout.row_of(position) + child + 1, column))
        self.changePersistentIndexList(old, new)
        self.layoutChanged.emit()

    # -- signals of one frame ------------------------------------------------------

    def signals_at(self, position: int) -> list:
        """Decoded signals of the frame at ``position``, decoded on first use."""
        if not self.is_present(position):
            return []
        return self._decode_cached(self.frame_row(position))

    def _decode_cached(self, row: int) -> list:
        cached = self._decoded.get(row)
        if cached is None:
            cached = self._decode(row)
            self._decoded[row] = cached
            if len(self._decoded) > DECODE_CACHE:
                self._decoded.popitem(last=False)
        else:
            self._decoded.move_to_end(row)
        return cached

    def _codec(self, row: int):
        """The DBC message that describes the frame in ``row``, or ``None``."""
        frames = self.view.frames
        key = int(self._engine.frame_keys(frames.take([row]))[0])
        return self.view.database.codec(key, int(frames.channel[row])) if key >= 0 else None

    def _decode(self, row: int) -> list:
        codec = self._codec(row)
        return self._engine.decode_frame(codec, self.view.frames.data(row)) if codec is not None else []

    def message_comment(self, position: int) -> str:
        """The DBC comment of the message at ``position``; empty when it has none."""
        codec = self._codec(self.frame_row(position)) if self.is_present(position) else None
        return self._engine.clean_comment(codec.message.comment) if codec is not None else ""

    def signal_comment(self, position: int, name: str) -> str:
        """The DBC comment of signal ``name`` of the message at ``position``; empty when it has none."""
        codec = self._codec(self.frame_row(position)) if self.is_present(position) else None
        if codec is None:
            return ""
        try:
            return self._engine.clean_comment(codec.message.get_signal_by_name(name).comment)
        except KeyError:
            return ""

    def has_signals(self, position: int) -> bool:
        """Whether the frame is one a DBC describes; no decoding needed to tell."""
        if self.view is None or not self.is_present(position):
            return False
        return bool(self.view.message_name(self.frame_row(position)))

    def set_absolute_time(self, absolute: bool) -> None:
        self.set_time_mode("absolute" if absolute else "relative")

    # -- Qt model --------------------------------------------------------------------

    def rowCount(self, parent=QModelIndex()) -> int:
        if parent.isValid() or self.rows is None:
            return 0
        return self._layout.row_count()

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal:
            if role == Qt.ItemDataRole.DisplayRole:
                return self.headers[section]
            if role == Qt.ItemDataRole.TextAlignmentRole:
                return column_alignment(section)
        return None

    def mono_font(self):
        return self._mono

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or self.rows is None:
            return None
        position, child = self._position_of(index.row())
        if child == MARKER_ROW:
            return self._marker_data(self._markers[self._layout.marker_index(index.row())], index.column(), role)
        if child >= 0:
            return self._signal_data(position, child, index.column(), role)
        frames = self.view.frames
        row = int(self.rows[position])
        flags = int(frames.flags[row])
        column = index.column()
        present = self.is_present(position)
        if role == EXPAND_ROLE:
            return self._expand_state(position) if not column else None
        if role == REFERENCE_ROLE:
            return column == 0 and row == self.reference_row
        if role == DIFF_ROLE:
            return self._changed_bytes(row) if column == DATA_COLUMN else None
        if role == Qt.ItemDataRole.DisplayRole:
            return self._frame_text(column, row, flags, present)
        if role == Qt.ItemDataRole.ForegroundRole:
            return self._frame_color(flags, present)
        if role == Qt.ItemDataRole.FontRole and column in FRAME_MONO:
            return self._mono
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return column_alignment(column)
        if role == Qt.ItemDataRole.ToolTipRole and column == NAME_COLUMN and not flags & self._engine.FLAG_ERROR:
            return self.message_comment(position) or None
        return None

    # -- what a cell says: data() and row_record() both ask these -------------------

    def _expand_state(self, position: int) -> bool | None:
        return self._layout.is_expanded(position) if self.has_signals(position) else None

    def _frame_text(self, column: int, row: int, flags: int, present: bool) -> str | None:
        if not present and column in (0, 4, 5, 6, 7, SOURCE_COLUMN):
            return ""  # the message has not appeared yet at the cursor
        engine, frames = self._engine, self.view.frames
        if column == 0:
            return self._time_text(int(frames.time_ns[row]))
        if column == 1:
            channel = int(frames.channel[row])
            return str(channel) if channel else "-"
        if column == 2:
            return "" if flags & engine.FLAG_ERROR else self._id_text(int(frames.arbitration_id[row]),
                                                                      bool(flags & engine.FLAG_EXTENDED))
        if column == NAME_COLUMN:
            return "Error Frame" if flags & engine.FLAG_ERROR else self.view.message_name(row)
        if column == 4:
            return "Rx" if flags & engine.FLAG_RX else "Tx"
        if column == 5:
            return engine.frame_type(flags)
        if column == 6:
            return str(int(frames.dlc[row]))
        if column == DATA_COLUMN:
            return self._data_text(frames.data(row))
        if column == SOURCE_COLUMN:
            return self._source_text(row)
        return None

    def _frame_color(self, flags: int, present: bool) -> QColor | None:
        theme = app_theme.current_theme()
        if not present:
            return QColor(theme.disabled_text)
        if flags & self._engine.FLAG_ERROR:
            return QColor(theme.error)
        if flags & self._engine.FLAG_REMOTE:
            return QColor(theme.disabled_soft)
        return None

    def row_record(self, row: int) -> RowRecord:
        """What the view draws of table row ``row``."""
        position, child = self._position_of(row)
        columns = range(len(COLUMNS))
        if child == MARKER_ROW:
            marker = self._markers[self._layout.marker_index(row)]
            return RowRecord(tuple(self._marker_text(marker, column) for column in columns), None, MARKER_MONO,
                             background=QColor(app_theme.current_theme().marker_row))
        if child >= 0:
            signals = self.signals_at(position)
            if child >= len(signals):
                return RowRecord(("",) * len(COLUMNS), None, frozenset(), signal=True)
            value = signals[child]
            return RowRecord(tuple(self._signal_text(value, column) for column in columns),
                             QColor(app_theme.current_theme().muted_strong), SIGNAL_MONO, signal=True)
        frame = int(self.rows[position])
        flags = int(self.view.frames.flags[frame])
        present = self.is_present(position)
        return RowRecord(tuple(self._frame_text(column, frame, flags, present) or "" for column in columns),
                         self._frame_color(flags, present), FRAME_MONO, expanded=self._expand_state(position),
                         reference=frame == self.reference_row, changed=self._changed_bytes(frame))

    def _changed_bytes(self, row: int) -> tuple[int, ...] | None:
        """Indexes of the data bytes of frame ``row`` that differ from the reference's; ``None`` when none do.

        Only a frame of the reference's own message (channel, ID and its extended flag) is compared; a byte
        past the end of the shorter frame counts as different.
        """
        reference = self.reference_row
        if reference is None or row == reference or not 0 <= reference < len(self.view.frames):
            return None
        frames = self.view.frames
        if (frames.channel[row] != frames.channel[reference]
                or frames.arbitration_id[row] != frames.arbitration_id[reference]
                or (int(frames.flags[row]) ^ int(frames.flags[reference])) & self._engine.FLAG_EXTENDED):
            return None
        mine, theirs = frames.data(row), frames.data(reference)
        differing = tuple(index for index in range(max(len(mine), len(theirs)))
                          if index >= len(mine) or index >= len(theirs) or mine[index] != theirs[index])
        return differing or None

    def _marker_data(self, marker, column: int, role):
        """A marker row: its time, name and comment, on the theme's marker background."""
        if role == Qt.ItemDataRole.BackgroundRole:
            return QColor(app_theme.current_theme().marker_row)
        if role == Qt.ItemDataRole.DisplayRole:
            return self._marker_text(marker, column)
        if role == Qt.ItemDataRole.FontRole and column in (0, DATA_COLUMN):
            return self._mono
        if role == Qt.ItemDataRole.TextAlignmentRole and column == 0:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.ToolTipRole and column in (0, NAME_COLUMN, 5, DATA_COLUMN):
            lines = [marker.name] + ([marker.group] if marker.group else []) + ([marker.comment] if marker.comment else [])
            return "\n".join(lines)
        return None

    def _marker_text(self, marker, column: int) -> str:
        if column == 0:
            return self._time_text(marker.time_ns)
        if column == NAME_COLUMN:
            return marker.name
        if column == 5:
            return "Marker"
        if column == DATA_COLUMN:
            return " ".join(marker.comment.split())
        if column == SOURCE_COLUMN:
            return self.source_names[marker.source] if (
                marker.source is not None and 0 <= marker.source < len(self.source_names)) else ""
        return ""

    def _signal_text(self, value, column: int) -> str:
        if column == NAME_COLUMN:
            return value.name
        if column == DATA_COLUMN:
            if value.label is not None and self.display.symbolic:
                return f"{value.label} ({number_text(value.physical)})"
            return f"{number_text(value.physical)} {value.unit}".strip()
        return ""

    def _source_text(self, row: int) -> str:
        index = self.view.source_of(row)
        return self.source_names[index] if 0 <= index < len(self.source_names) else ""

    def _signal_data(self, position: int, child: int, column: int, role):
        """One decoded signal of the frame above it: the name and its value."""
        signals = self.signals_at(position)
        if child >= len(signals):
            return None
        value = signals[child]
        if role == Qt.ItemDataRole.DisplayRole:
            return self._signal_text(value, column)
        if role == Qt.ItemDataRole.FontRole and column == DATA_COLUMN:
            return self._mono
        if role == Qt.ItemDataRole.ForegroundRole:
            return QColor(app_theme.current_theme().muted_strong)
        if role == Qt.ItemDataRole.ToolTipRole and column in (NAME_COLUMN, DATA_COLUMN):
            raw = value.raw
            raw_text = f"{raw} (0x{raw:X})" if isinstance(raw, int) and raw >= 0 else number_text(raw)
            text = f"{value.name}: {number_text(value.physical)} {value.unit}".strip() + f"  ·  raw {raw_text}"
            comment = self.signal_comment(position, value.name)
            return text + "\n" + comment if comment else text
        return None

    def _time_text(self, time_ns: int) -> str:
        view = self.view
        digits = self.time_digits
        reference = self.reference_row
        if self.time_mode == "reference" and reference is not None and 0 <= reference < len(view.frames):
            return f"{(time_ns - int(view.frames.time_ns[reference])) / 1e9:+.{digits}f}"
        if not self.absolute_time:
            return f"{(time_ns - view.origin_ns) / 1e9:.{digits}f}"
        if view.frames.start_time > 0:
            moment = datetime.datetime.fromtimestamp(view.frames.start_time + time_ns / 1e9)
            # datetime stops at microseconds; a ninth digit is padding, not resolution.
            return moment.strftime("%H:%M:%S") + "." + f"{moment.microsecond:06d}".ljust(digits, "0")[:digits]
        # Without a wall-clock start, show the log's own time base.
        return f"{time_ns / 1e9:.{digits}f}"
