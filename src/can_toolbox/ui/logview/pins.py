"""The strip of pinned events above the trace: frames kept in view while the trace itself is filtered or scrolled."""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QLabel, QMenu, QVBoxLayout, QWidget

from can_toolbox.ui.logview.panels import build_trace_view
from can_toolbox.ui.logview.trace import TraceModel

# The strip shows about this many rows before it scrolls.
VISIBLE_ROWS = 4


class PinnedPanel(QWidget):
    """The frames the user pinned, in time order, in a trace of their own (the same columns and display)."""

    jump_requested = Signal(int)       # frame row of ``view.frames``: the user chose a pinned frame
    unpin_requested = Signal(list)     # pin numbers (positions in the window's pin list)
    unpin_all_requested = Signal()

    def __init__(self, binder, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._binder = binder
        self.model = TraceModel(self)
        self.trace = build_trace_view(self.model)
        self.trace.fits_columns = False  # it shows the columns as wide as the trace below shows them
        self.trace.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.title = QLabel()
        self.title.setObjectName("pinnedTitle")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.title)
        layout.addWidget(self.trace, 1)
        self._pin_numbers: list[int] = []
        self._count = 0
        self._missing = 0
        self._refreshing = False
        self.trace.customContextMenuRequested.connect(self._show_menu)
        self.trace.selectionModel().currentChanged.connect(self._chosen)
        self.hide()

    def set_pins(self, view, resolved: list[tuple[int, int]], missing: int) -> None:
        """Show the pins this view holds: ``resolved`` is ``(pin number, frame row)``; ``missing`` pins are elsewhere."""
        self._count = len(resolved) + missing
        self._missing = missing
        self._refreshing = True
        try:
            if resolved and view is not None:
                times = view.frames.time_ns
                resolved = sorted(resolved, key=lambda item: (int(times[item[1]]), item[0]))
                self._pin_numbers = [number for number, _ in resolved]
                self.model.set_rows(view, np.array([row for _, row in resolved], np.int64))
            else:
                self._pin_numbers = []
                self.model.set_rows(None, None)
        finally:
            self._refreshing = False
        self.update_language()
        self.setVisible(self._count > 0)
        # Room for a few rows, then it scrolls.
        row = max(self.trace.verticalHeader().defaultSectionSize(), 18)
        self.trace.setMinimumHeight(row * min(max(len(resolved), 1), VISIBLE_ROWS) + 2)
        self.trace.setMaximumHeight(row * VISIBLE_ROWS + 4 + self.trace.horizontalHeader().height())

    def update_language(self) -> None:
        tr = self._binder.tr
        text = tr("Pinned ({count})", count=self._count)
        if self._missing:
            text += "  ·  " + tr("{count} not in this view", count=self._missing)
        self.title.setText(text)

    def selected_pin_numbers(self) -> list[int]:
        positions = {self.model.locate(self.model.index(int(row), 0))[0] for row in self.trace.selected_rows()}
        return sorted(self._pin_numbers[position] for position in positions if 0 <= position < len(self._pin_numbers))

    def _chosen(self, current, _previous=None) -> None:
        if self._refreshing or not current.isValid() or self.model.rows is None:
            return
        position = self.model.locate(current)[0]
        self.jump_requested.emit(self.model.frame_row(position))

    def _show_menu(self, point) -> None:
        tr = self._binder.tr
        menu = QMenu(self)
        unpin = menu.addAction(tr("Unpin"))
        unpin.setEnabled(bool(self.selected_pin_numbers()))
        unpin_all = menu.addAction(tr("Unpin All"))
        chosen = menu.exec(self.trace.viewport().mapToGlobal(point))
        if chosen is unpin:
            self.unpin_requested.emit(self.selected_pin_numbers())
        elif chosen is unpin_all:
            self.unpin_all_requested.emit()
