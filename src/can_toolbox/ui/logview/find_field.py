"""A find bar like a code editor's: one field with Match case, Whole word and Regular expression inside it."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QToolButton, QWidget

from can_toolbox.ui.widgets import TextBinder, mark_invalid

BUTTON_SIZE = 22
EDGE = 4  # gap between the last button and the border of the field


class FindField(QLineEdit):
    """The text and the three toggles of a find bar. ``changed`` fires when the text or a toggle changes.

    The toggles sit inside the field's right edge, the text never runs under them. Alt+C, Alt+W and Alt+R switch
    them while the field has the focus. With ``clearable`` a ✕ at their left empties the field (shown only while it
    holds text).
    """

    changed = Signal()

    def __init__(self, binder: TextBinder, parent: QWidget | None = None, *, clearable: bool = False) -> None:
        super().__init__(parent)
        self.match_case_button = self._toggle(binder, "Aa", "Match case", "Alt+C")
        self.whole_word_button = self._toggle(binder, "ab", "Match whole word", "Alt+W", underline=True)
        self.regex_button = self._toggle(binder, ".*", "Regular expression", "Alt+R")
        buttons = (self.match_case_button, self.whole_word_button, self.regex_button)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, EDGE, 0)
        layout.setSpacing(2)
        layout.addStretch(1)
        self.clear_button: QToolButton | None = None
        if clearable:
            clear = self.clear_button = QToolButton(self)
            clear.setObjectName("findToggle")
            clear.setText("✕")
            clear.setFixedSize(BUTTON_SIZE, BUTTON_SIZE)
            clear.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            binder.bind(clear.setToolTip, "Clear")
            binder.bind(clear.setAccessibleName, "Clear")
            clear.clicked.connect(self.clear)
            clear.setVisible(False)
            self.textChanged.connect(self._sync_clear)
            layout.addWidget(clear, 0, Qt.AlignmentFlag.AlignVCenter)
        for button in buttons:
            layout.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)
        slots = len(buttons) + (1 if clearable else 0)
        self.setTextMargins(0, 0, slots * (BUTTON_SIZE + 2) + EDGE, 0)
        self._preedit = ""  # letters an input method is still composing: shown in the field, not yet its text
        self.textChanged.connect(self.changed)
        for button in buttons:
            button.toggled.connect(self.changed)

    def _toggle(self, binder: TextBinder, label: str, key: str, shortcut: str, *, underline: bool = False
                ) -> QToolButton:
        button = QToolButton(self)
        button.setObjectName("findToggle")
        button.setText(label)
        button.setCheckable(True)
        button.setFixedSize(BUTTON_SIZE, BUTTON_SIZE)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        if underline:
            font = button.font()
            font.setUnderline(True)
            button.setFont(font)
        binder.bind(lambda text: button.setToolTip(f"{text} ({shortcut})"), key)
        binder.bind(button.setAccessibleName, key)
        QShortcut(QKeySequence(shortcut), self, button.toggle, context=Qt.ShortcutContext.WidgetShortcut)
        return button

    def _sync_clear(self, *_args) -> None:
        if self.clear_button is not None:
            self.clear_button.setVisible(bool(self.text()))

    def setText(self, text: str) -> None:
        """Set the text; the ✕ follows it even when the field's signals are blocked."""
        super().setText(text)
        self._preedit = ""  # a text set from outside ends any composition
        self._sync_clear()

    def inputMethodEvent(self, event) -> None:
        """A keyboard that composes (Vietnamese Telex, Japanese, ...) shows letters before it commits them: they
        count as typed, so a search does not wait for the commit."""
        super().inputMethodEvent(event)
        preedit = event.preeditString()
        if preedit != self._preedit:
            self._preedit = preedit
            self.changed.emit()

    def focusOutEvent(self, event) -> None:
        self._preedit = ""  # the input method commits or drops what it was composing when the focus leaves
        super().focusOutEvent(event)

    def search_text(self) -> str:
        """The text as the user sees it: the committed text with the letters still being composed at the cursor."""
        if not self._preedit:
            return self.text()
        text, at = self.text(), self.cursorPosition()
        return text[:at] + self._preedit + text[at:]

    def query(self):
        """What the field asks for, as a :class:`can_toolbox.canlog.dbc_lookup.Query`."""
        from can_toolbox.canlog.dbc_lookup import Query

        return Query(self.search_text(), self.match_case_button.isChecked(), self.whole_word_button.isChecked(),
                     self.regex_button.isChecked())

    def set_error(self, message: str | None) -> None:
        """Outline the field in the error colour with ``message`` as its tooltip; ``None`` clears it."""
        mark_invalid(self, message)
