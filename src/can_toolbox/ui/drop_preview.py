"""The frame and text over a drop target that say what releasing a drag there would do.

It only shows: each target decides with the same function its drop handler uses. It goes on any leave, drop or
Escape in the application, so it cannot outlive the drag (a leave is delivered to whichever child widget the
drag was last over, not necessarily to the one that shows this).
"""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QVBoxLayout, QWidget

SHOWN_NAMES = 3


def name_list(names: Sequence[str], tr) -> str:
    """``names`` in one line: the first few, then how many more."""
    text = ", ".join(names[:SHOWN_NAMES])
    return text + tr(" (+{count} more)", count=len(names) - SHOWN_NAMES) if len(names) > SHOWN_NAMES else text


class DropPreview(QFrame):
    """A frame over ``target`` with the outcome at its bottom; it never takes the mouse or the drop."""

    def __init__(self, target: QWidget) -> None:
        super().__init__(target)
        self.setObjectName("dropPreview")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.label = QLabel()
        self.label.setObjectName("dropPreviewText")
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.label.setTextFormat(Qt.TextFormat.PlainText)  # file and signal names are not markup
        self.label.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.addStretch(1)
        layout.addWidget(self.label)
        self.hide()

    def show_lines(self, lines: Sequence[str], rejected: bool = False) -> None:
        self.label.setText("\n".join(lines))
        if self.property("rejected") != rejected:
            self.setProperty("rejected", rejected)
            self.style().unpolish(self)
            self.style().polish(self)
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()
        QApplication.instance().installEventFilter(self)  # installing again does not add it twice

    def clear(self) -> None:
        QApplication.instance().removeEventFilter(self)
        self.hide()

    def eventFilter(self, watched, event) -> bool:
        kind = event.type()
        if kind in (QEvent.Type.DragLeave, QEvent.Type.Drop) \
                or (kind == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape):
            self.clear()
        return False
