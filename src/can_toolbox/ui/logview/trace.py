"""Flat trace table: a :class:`LogView` painted one cell at a time, expandable into signals.

The trace is a list of rows, not a tree: every frame is a top-level row and the signal rows of an
expanded frame follow it. :class:`TraceLayout` maps flat rows to (frame position, child index), so
a view that asks only for the rows on screen costs the same for a thousand frames or for millions.
"""

from __future__ import annotations

import datetime

import numpy as np
from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Signal
from PySide6.QtGui import QColor, QFontDatabase

from can_toolbox.canlog.workspace import TraceDisplay
from can_toolbox.ui import theme as app_theme
from can_toolbox.ui.logview.trace_layout import TraceLayout

COLUMNS = ("Time", "Chn", "ID", "Name", "Dir", "Type", "DLC", "Data", "Source")
NAME_COLUMN = 3
DATA_COLUMN = 7
# The file a frame came from; shown on request, since it only says something when logs are merged.
SOURCE_COLUMN = 8
# Column 0 of a top-level row answers this role for the delegate: None for a frame without signals,
# False for one that can be expanded, True for one that is.
EXPAND_ROLE = Qt.ItemDataRole.UserRole + 1
# Copy refuses a selection larger than this: formatting every cell happens on the GUI thread.
COPY_LIMIT = 1_000_000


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
        self.absolute_time = False
        self.time_digits = 6
        self.display = TraceDisplay()
        self.headers = list(COLUMNS)
        # Names of the measurement sources, indexed like ``LogView.source_of``.
        self.source_names: list[str] = []
        self._mono = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        self._layout = TraceLayout()
        self._decoded: dict[int, list] = {}
        # Per row: whether its frame is at or before the cursor (None: all are).
        self.present = None
        # Frames the user expanded that have no signals right now (the cursor is before their first
        # frame, or a multiplexed message has none); they open again when signals come back.
        self._dormant: set[int] = set()

    # -- display ---------------------------------------------------------------------

    def set_display(self, display: TraceDisplay) -> None:
        """Write IDs, data bytes and signal values the new way."""
        if display != self.display:
            self.display = display
            self._repaint_all()

    def set_time_digits(self, digits: int) -> None:
        if digits != self.time_digits:
            self.time_digits = digits
            self._repaint_all()

    def _repaint_all(self) -> None:
        if self.rows is not None and self.rowCount():
            self.dataChanged.emit(self.index(0, 0), self.index(self.rowCount() - 1, len(COLUMNS) - 1))

    def _id_text(self, arbitration_id: int, extended: bool) -> str:
        from can_toolbox.canlog.view import format_id

        if self.display.id_hex:
            return format_id(arbitration_id, extended)
        return f"{arbitration_id}x" if extended else str(arbitration_id)

    def _data_text(self, data: bytes) -> str:
        from can_toolbox.canlog.view import format_data

        return format_data(data) if self.display.data_hex else " ".join(str(byte) for byte in data)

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
        if self.present is not None:
            positions = positions[np.asarray(self.present, np.bool_)[positions]]
        return np.asarray(self.rows)[positions].astype(np.int64)

    # -- rows ------------------------------------------------------------------------

    def set_rows(self, view, rows, present=None) -> None:
        """Show ``rows`` of ``view``; everything is collapsed."""
        self.beginResetModel()
        self.view = view
        self.rows = rows
        self.present = present
        self._layout.reset(0 if rows is None else len(rows))
        self._decoded = {}
        self._dormant = set()
        self.endResetModel()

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
        self._trim_cache()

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

    def _trim_cache(self) -> None:
        """Keep decoded signals only for the expanded frames once the cache grows; a drag adds many."""
        if len(self._decoded) > 4096:
            keep = {int(self.rows[position]) for position in self._layout.expanded_positions().tolist()}
            self._decoded = {row: value for row, value in self._decoded.items() if row in keep}

    def top_count(self) -> int:
        """Number of frame rows, whether or not they are expanded."""
        return self._layout.top_count

    def is_present(self, position: int) -> bool:
        return self.present is None or bool(self.present[position])

    def frame_row(self, position: int) -> int:
        """Row of the frame table shown at a top-level position."""
        return int(self.rows[position])

    def locate(self, index: QModelIndex) -> tuple[int, int]:
        """``(top-level position, child index)`` of a row; the child index is -1 for a frame row."""
        return self._layout.locate(index.row())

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

    def expand_all(self) -> None:
        """Expand every frame that has signals; decodes each of them."""
        if self.rows is None:
            return
        counts = np.zeros(self._layout.top_count, np.int64)
        for position in range(len(counts)):
            if self.has_signals(position):
                counts[position] = len(self.signals_at(position))
        self._dormant = set()
        self._relayout(lambda: self._layout.expand_all(counts))

    def collapse_all(self) -> None:
        if self.rows is None:
            return
        self._dormant = set()
        self._relayout(lambda: self._layout.reset(self._layout.top_count))
        self._decoded = {}

    def _relayout(self, change) -> None:
        """Run ``change`` on the layout, then move the persistent indexes (selection) to their rows.

        A signal row that no longer exists falls back to its frame.
        """
        self.layoutAboutToBeChanged.emit()
        old = self.persistentIndexList()
        located = [(self._layout.locate(index.row()), index.column()) for index in old]
        change()
        new = []
        for (position, child), column in located:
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
        return cached

    def _codec(self, row: int):
        """The DBC message that describes the frame in ``row``, or ``None``."""
        from can_toolbox.canlog.decode import frame_keys

        frames = self.view.frames
        key = int(frame_keys(frames.take([row]))[0])
        return self.view.database.codec(key, int(frames.channel[row])) if key >= 0 else None

    def _decode(self, row: int) -> list:
        from can_toolbox.canlog.database import decode_frame

        codec = self._codec(row)
        return decode_frame(codec, self.view.frames.data(row)) if codec is not None else []

    def message_comment(self, position: int) -> str:
        """The DBC comment of the message at ``position``; empty when it has none."""
        from can_toolbox.canlog.text import clean_comment

        codec = self._codec(self.frame_row(position)) if self.is_present(position) else None
        return clean_comment(codec.message.comment) if codec is not None else ""

    def signal_comment(self, position: int, name: str) -> str:
        """The DBC comment of signal ``name`` of the message at ``position``; empty when it has none."""
        from can_toolbox.canlog.text import clean_comment

        codec = self._codec(self.frame_row(position)) if self.is_present(position) else None
        if codec is None:
            return ""
        try:
            return clean_comment(codec.message.get_signal_by_name(name).comment)
        except KeyError:
            return ""

    def has_signals(self, position: int) -> bool:
        """Whether the frame is one a DBC describes; no decoding needed to tell."""
        if self.view is None or not self.is_present(position):
            return False
        return bool(self.view.message_name(self.frame_row(position)))

    def set_absolute_time(self, absolute: bool) -> None:
        self.absolute_time = absolute
        if self.rowCount():
            self.dataChanged.emit(self.index(0, 0), self.index(self.rowCount() - 1, 0))

    # -- Qt model --------------------------------------------------------------------

    def rowCount(self, parent=QModelIndex()) -> int:
        if parent.isValid() or self.rows is None:
            return 0
        return self._layout.row_count()

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.headers[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or self.rows is None:
            return None
        position, child = self._position_of(index.row())
        if child >= 0:
            return self._signal_data(position, child, index.column(), role)
        from can_toolbox.canlog.table import FLAG_ERROR, FLAG_EXTENDED, FLAG_REMOTE, FLAG_RX
        from can_toolbox.canlog.view import frame_type

        frames = self.view.frames
        row = int(self.rows[position])
        flags = int(frames.flags[row])
        column = index.column()
        present = self.is_present(position)
        if role == EXPAND_ROLE:
            if column or not self.has_signals(position):
                return None
            return self._layout.is_expanded(position)
        if not present and role == Qt.ItemDataRole.DisplayRole and column in (0, 4, 5, 6, 7, SOURCE_COLUMN):
            return ""  # the message has not appeared yet at the cursor
        if not present and role == Qt.ItemDataRole.ForegroundRole:
            return QColor(app_theme.current_theme().disabled_text)
        if role == Qt.ItemDataRole.DisplayRole:
            if column == 0:
                return self._time_text(int(frames.time_ns[row]))
            if column == 1:
                channel = int(frames.channel[row])
                return str(channel) if channel else "-"
            if column == 2:
                return "" if flags & FLAG_ERROR else self._id_text(int(frames.arbitration_id[row]),
                                                                   bool(flags & FLAG_EXTENDED))
            if column == NAME_COLUMN:
                return "Error Frame" if flags & FLAG_ERROR else self.view.message_name(row)
            if column == 4:
                return "Rx" if flags & FLAG_RX else "Tx"
            if column == 5:
                return frame_type(flags)
            if column == 6:
                return str(int(frames.dlc[row]))
            if column == DATA_COLUMN:
                return self._data_text(frames.data(row))
            if column == SOURCE_COLUMN:
                return self._source_text(row)
        elif role == Qt.ItemDataRole.FontRole and column in (0, 2, DATA_COLUMN):
            return self._mono
        elif role == Qt.ItemDataRole.ForegroundRole:
            theme = app_theme.current_theme()
            if flags & FLAG_ERROR:
                return QColor(theme.error)
            if flags & FLAG_REMOTE:
                return QColor(theme.disabled_soft)
        elif role == Qt.ItemDataRole.TextAlignmentRole and column in (0, 1, 6):
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        elif role == Qt.ItemDataRole.ToolTipRole and column == NAME_COLUMN and not flags & FLAG_ERROR:
            return self.message_comment(position) or None
        return None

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
            if column == NAME_COLUMN:
                return value.name
            if column == DATA_COLUMN:
                if value.label is not None and self.display.symbolic:
                    return f"{value.label} ({number_text(value.physical)})"
                return f"{number_text(value.physical)} {value.unit}".strip()
            return ""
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
        if not self.absolute_time:
            return f"{(time_ns - view.origin_ns) / 1e9:.{digits}f}"
        if view.frames.start_time > 0:
            moment = datetime.datetime.fromtimestamp(view.frames.start_time + time_ns / 1e9)
            # datetime stops at microseconds; a ninth digit is padding, not resolution.
            return moment.strftime("%H:%M:%S") + "." + f"{moment.microsecond:06d}".ljust(digits, "0")[:digits]
        # Without a wall-clock start, show the log's own time base.
        return f"{time_ns / 1e9:.{digits}f}"
