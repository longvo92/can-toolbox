"""The Detail view under the trace: every field of the frame (or marker) the current row stands for."""

from __future__ import annotations

import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from can_toolbox.canlog.detail import FrameDetail
from can_toolbox.ui import theme as app_theme
from can_toolbox.ui.logview.trace import number_text
from can_toolbox.ui.widgets import compact_rows

SIGNAL_COLUMNS = ("Name", "Value", "Raw", "Unit", "Comment")
# Fields: translation key of the label -> (grid row, column pair, pairs it spans); two label/value pairs per row.
_GRID = {
    "Time": (0, 0, 1), "Absolute time": (0, 1, 1),
    "Channel": (1, 0, 1), "ID": (1, 1, 1),
    "Name": (2, 0, 1), "DLC": (2, 1, 1),
    "Type": (3, 0, 1), "Flags": (3, 1, 1),
    "Source": (4, 0, 1), "Group": (4, 1, 1),
    "Data": (5, 0, 2), "Comment": (6, 0, 2),
}
_FRAME_FIELDS = ("Time", "Absolute time", "Channel", "ID", "Name", "DLC", "Type", "Flags", "Source", "Data", "Comment")
_MARKER_FIELDS = ("Time", "Absolute time", "Name", "Group", "Comment")


def raw_text(raw) -> str:
    """A raw value as ``decimal (0xHEX)``; a float or a negative number has no hex."""
    if isinstance(raw, int) and raw >= 0:
        return f"{raw} (0x{raw:X})"
    return number_text(raw)


def absolute_text(absolute: float | None) -> str:
    if absolute is None:
        return "—"
    moment = datetime.datetime.fromtimestamp(absolute)
    return moment.strftime("%Y-%m-%d %H:%M:%S") + f".{moment.microsecond:06d}"


class DetailPanel(QWidget):
    """A form of the frame's fields over a table of its signals; follows the trace's display settings."""

    def __init__(self, binder, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("detailPanel")
        self._binder = binder
        self._mono = app_theme.mono_font()
        self._frame: tuple | None = None   # (detail, source name, display)
        self._marker: tuple | None = None  # (marker, seconds, absolute)
        self.placeholder = QLabel()
        self.placeholder.setObjectName("detailPlaceholder")
        self.placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.body = QWidget()
        self._labels: dict[str, tuple[QLabel, QLabel]] = {}
        self.form = QWidget()
        form = QGridLayout(self.form)
        form.setContentsMargins(8, 6, 8, 4)
        form.setHorizontalSpacing(8)
        form.setVerticalSpacing(2)
        form.setColumnStretch(1, 1)
        form.setColumnStretch(3, 1)
        for key, (row, pair, span) in _GRID.items():
            name = QLabel()
            name.setObjectName("detailLabel")
            value = QLabel()
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            value.setWordWrap(True)
            if key in ("Data", "ID", "Time", "Absolute time"):
                value.setFont(self._mono)
            form.addWidget(name, row, pair * 2, Qt.AlignmentFlag.AlignTop)
            form.addWidget(value, row, pair * 2 + 1, 1, 1 + (span - 1) * 2)
            self._labels[key] = (name, value)
        form.setRowStretch(len(_GRID), 1)
        self.signals = QTableWidget(0, len(SIGNAL_COLUMNS))
        self.signals.setObjectName("detailSignals")
        self.signals.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.signals.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.signals.verticalHeader().hide()
        compact_rows(self.signals)
        self.signals.horizontalHeader().setStretchLastSection(True)
        self.signals.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.signals.setAlternatingRowColors(True)
        # The fields on the left, the signals on the right: the panel stays low, the trace keeps its height.
        self.form.setMinimumWidth(420)
        body_layout = QHBoxLayout(self.body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)
        body_layout.addWidget(self.form)
        body_layout.addWidget(self.signals, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.placeholder, 1)
        layout.addWidget(self.body, 1)
        self.clear()

    # -- what to show ----------------------------------------------------------------

    def clear(self) -> None:
        self._frame = self._marker = None
        self._render()

    def show_frame(self, detail: FrameDetail, source_name: str, display) -> None:
        self._frame, self._marker = (detail, source_name, display), None
        self._render()

    def show_marker(self, marker, seconds: float, absolute: float | None) -> None:
        self._frame, self._marker = None, (marker, seconds, absolute)
        self._render()

    def update_language(self) -> None:
        self._render()

    # -- drawing ---------------------------------------------------------------------

    def _render(self) -> None:
        tr = self._binder.tr
        self.placeholder.setText(tr("Select a frame in the trace to see its details."))
        for key, (name, _value) in self._labels.items():
            name.setText(tr(key))
        self.signals.setHorizontalHeaderLabels([tr(column) for column in SIGNAL_COLUMNS])
        shown = self._frame is not None or self._marker is not None
        self.placeholder.setVisible(not shown)
        self.body.setVisible(shown)
        if self._frame is not None:
            self._render_frame(*self._frame)
        elif self._marker is not None:
            self._render_marker(*self._marker)
        else:
            self.signals.setRowCount(0)

    def _set_fields(self, fields: tuple[str, ...], values: dict[str, str]) -> None:
        for key, (name, value) in self._labels.items():
            visible = key in fields
            name.setVisible(visible)
            value.setVisible(visible)
            value.setText(values.get(key, ""))

    def _render_marker(self, marker, seconds: float, absolute: float | None) -> None:
        self._set_fields(_MARKER_FIELDS, {
            "Time": f"{seconds:.6f} s", "Absolute time": absolute_text(absolute),
            "Name": marker.name, "Group": marker.group, "Comment": marker.comment,
        })
        self.signals.setRowCount(0)
        self.signals.setVisible(False)

    def _render_frame(self, detail: FrameDetail, source_name: str, display) -> None:
        from can_toolbox.canlog.view import format_data, format_id

        tr = self._binder.tr
        identifier = (format_id(detail.arbitration_id, detail.extended) if display.id_hex
                      else f"{detail.arbitration_id}x" if detail.extended else str(detail.arbitration_id))
        data = format_data(detail.data) if display.data_hex else " ".join(str(byte) for byte in detail.data)
        flags = [text for text, on in (("FD", detail.fd), ("BRS", detail.brs), ("ESI", detail.esi),
                                       (tr("Remote"), detail.remote), (tr("Error"), detail.error),
                                       (tr("Extended"), detail.extended)) if on]
        self._set_fields(_FRAME_FIELDS if source_name else tuple(f for f in _FRAME_FIELDS if f != "Source"), {
            "Time": f"{detail.relative_s:.6f} s", "Absolute time": absolute_text(detail.absolute),
            "Channel": str(detail.channel), "ID": identifier, "Name": detail.name,
            "DLC": f"{detail.dlc} / {detail.length} {tr('bytes')}",
            "Type": f"{detail.frame_type}  ·  {detail.direction}",
            "Flags": "  ".join(flags) or "—", "Source": source_name, "Data": data, "Comment": detail.comment,
        })
        self.signals.setVisible(True)
        self.signals.setRowCount(len(detail.signals))
        for row, signal in enumerate(detail.signals):
            value = number_text(signal.physical)
            if signal.label is not None and display.symbolic:
                value = f"{signal.label} ({value})"
            cells = (signal.name, value, raw_text(signal.raw), signal.unit, signal.comment)
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if column in (1, 2):
                    item.setFont(self._mono)
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.signals.setItem(row, column, item)
