"""The strip between the filter row and the Trace: draws a :class:`~can_toolbox.ui.logview.trace_summary.TraceSummary`."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget

from can_toolbox.ui.logview.trace_summary import TraceSummary
from can_toolbox.ui.widgets import TextBinder


class TraceStrip(QWidget):
    """``requested`` carries ``"chronological"``, ``"show_logs"``, ``"clear_all"`` or a restriction's kind."""

    requested = Signal(str)

    def __init__(self, binder: TextBinder, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._binder = binder
        self.summary = TraceSummary()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 2, 8, 2)
        layout.setSpacing(0)

        top = QHBoxLayout()
        self.headline = self._label("hintLabel")
        top.addWidget(self.headline, 1)
        self.chronological_button = self._button("chronological")
        self.logs_button = self._button("show_logs")
        top.addWidget(self.chronological_button)
        top.addWidget(self.logs_button)
        layout.addLayout(top)

        self.notice = self._label("warningLabel")
        layout.addWidget(self.notice)

        # One line however many restrictions: a narrow Trace scrolls it instead of growing.
        row = QWidget()
        self._chips = QHBoxLayout(row)
        self._chips.setContentsMargins(0, 0, 0, 0)
        self.clear_button = self._button("clear_all")
        self._chips.addWidget(self.clear_button)
        self._chips.addStretch(1)
        self.restriction_buttons: list[QPushButton] = []
        self.restriction_area = QScrollArea()
        self.restriction_area.setObjectName("filterScroll")
        self.restriction_area.setWidget(row)
        self.restriction_area.setWidgetResizable(True)
        self.restriction_area.setFrameShape(QScrollArea.Shape.NoFrame)
        self.restriction_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.restriction_area.setFixedHeight(self.clear_button.sizeHint().height() + 12)
        layout.addWidget(self.restriction_area)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self.hide()

    def _label(self, name: str) -> QLabel:
        label = QLabel()
        label.setObjectName(name)
        label.setTextFormat(Qt.TextFormat.PlainText)  # a query or a file name is never markup
        label.setWordWrap(True)
        label.setMinimumWidth(1)
        return label

    def _button(self, request: str) -> QPushButton:
        button = QPushButton()
        button.setObjectName("linkButton")
        button.setFlat(True)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setProperty("request", request)
        button.clicked.connect(lambda: self.requested.emit(str(button.property("request"))))
        return button

    def show_summary(self, summary: TraceSummary) -> None:
        self.summary = summary
        tr = self._binder.tr
        self.headline.setText("  ·  ".join(tr(key, **values) for key, values in summary.headline))
        self.headline.setVisible(bool(summary.headline))
        self.notice.setText("\n".join(tr(key, **values) for key, values in summary.notices))
        self.notice.setVisible(bool(summary.notices))
        self.chronological_button.setText(tr("Show every frame"))
        self.chronological_button.setVisible(summary.offer_chronological)
        self.logs_button.setText(tr("Show Logs"))
        self.logs_button.setVisible(summary.offer_logs)
        while len(self.restriction_buttons) < len(summary.restrictions):
            button = self._button("")
            self._chips.insertWidget(1 + len(self.restriction_buttons), button)  # after "Clear all", always in view
            self.restriction_buttons.append(button)
        for index, button in enumerate(self.restriction_buttons):
            used = index < len(summary.restrictions)
            if used:
                kind, key, values = summary.restrictions[index]
                text = tr(key, **values)
                shortened = text if len(text) <= 40 else text[:39] + "…"
                button.setText(shortened.replace("&", "&&") + "  ✕")
                button.setToolTip(tr("Remove this filter: {filter}", filter=text))
                button.setAccessibleName(tr("Remove this filter: {filter}", filter=text))
                button.setProperty("request", kind)
            button.setVisible(used)
        self.clear_button.setText(tr("Clear all filters"))
        self.restriction_area.setVisible(bool(summary.restrictions))
        self.setVisible(bool(summary.headline or summary.notices))
