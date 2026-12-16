"""Ctrl+K: type a few words to run a command, open a recent log or plot a signal.

The commands are read from the window's menus and toolbar actions each time the palette opens, so there is no second
list to keep up: a new menu action appears by itself.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from functools import partial

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QFontMetrics, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenuBar,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from can_toolbox.ui import theme as app_theme

RESULT_LIMIT = 50
SHOWN_ROWS = 10
PALETTE_MIN_WIDTH = 400  # narrower than the search field never happens, a tiny field still gets a usable list
SEARCH_WIDTH = 520
SEARCH_GAP = 16  # between the last menu and the search field
SEARCH_MIN_WIDTH = 160  # less room than this and the field stays away (Ctrl+K still opens the list)
PALETTE_MARGIN = 4
_ITEM_ROLE = Qt.ItemDataRole.UserRole
_HINT_GAP = 24
_SEPARATOR = " ▸ "


def normalize(text: str) -> str:
    """Lower case without accents: "Đồ thị" matches "do thi"."""
    decomposed = unicodedata.normalize("NFKD", text.casefold().replace("đ", "d"))
    return "".join(character for character in decomposed if not unicodedata.combining(character))


@dataclass
class PaletteItem:
    label: str
    hint: str  # where it is and its shortcut, or the message of a signal
    run: Callable[[], object]
    enabled: bool = True
    checked: bool = False
    haystack: str = field(init=False, default="")
    start: str = field(init=False, default="")

    def __post_init__(self) -> None:
        self.start = normalize(self.label)
        self.haystack = f"{self.start} {normalize(self.hint)}"


def match(items: Sequence[PaletteItem], query: str, limit: int = RESULT_LIMIT) -> list[PaletteItem]:
    """The items holding every word of ``query`` in any order; the ones whose name starts with it come first."""
    words = normalize(query).split()
    if not words:
        return list(items[:limit])
    first, rest = [], []
    for item in items:
        haystack = item.haystack
        if all(word in haystack for word in words):
            (first if item.start.startswith(words[0]) else rest).append(item)
            if len(first) >= limit:
                break
    return (first + rest)[:limit]


def _plain(text: str) -> str:
    return text.replace("&&", "\0").replace("&", "").replace("\0", "&")


def menu_path(*names: str) -> str:
    """The "where" of an item that is not in the menus, written as a menu path is."""
    return _SEPARATOR.join(names)


def _item_of(action: QAction, path: str, enabled: bool) -> PaletteItem:
    shortcut = action.shortcut().toString(QKeySequence.SequenceFormat.NativeText)
    hint = "    ".join(part for part in (path, shortcut) if part)
    return PaletteItem(_plain(action.text()), hint, action.trigger, enabled and action.isEnabled(),
                       action.isCheckable() and action.isChecked())


def _menu_items(actions: Iterable[QAction], path: list[str], enabled: bool, seen: set[QAction]):
    heading = ""
    for action in actions:
        if action.isSeparator():
            heading = ""
            continue
        if not action.isVisible():
            continue
        if action.property("heading"):
            heading = _plain(action.text())
            continue
        menu = action.menu()
        if menu is not None:
            yield from _menu_items(menu.actions(), [*path, _plain(action.text())],
                                   enabled and action.isEnabled() and menu.isEnabled(), seen)
        elif action not in seen and action.text():
            seen.add(action)
            yield _item_of(action, _SEPARATOR.join([*path, heading] if heading else path), enabled)


def action_items(window: QMainWindow, extra: Iterable[tuple[str, QAction]] = (),
                 skip: Iterable[QAction] = ()) -> list[PaletteItem]:
    """Every menu action of ``window`` with its menu path, then ``extra`` (path, action) pairs not in a menu."""
    seen: set[QAction] = set(skip)
    items = list(_menu_items(window.menuBar().actions(), [], True, seen))
    for path, action in extra:
        if action not in seen and action.text() and not action.isSeparator() and action.menu() is None:
            seen.add(action)
            items.append(_item_of(action, path, True))
    return items


def signal_items(catalog, plot: Callable[[object], object]) -> list[PaletteItem]:
    """One item per signal of the log's DBC catalog; running it plots the signal."""
    from can_toolbox.canlog.refs import SignalRef

    items = []
    for entry in catalog:
        hint = f"{entry.message}  ·  CAN {entry.channel}"
        for name in entry.signals:
            ref = SignalRef(entry.channel, entry.key, entry.message, name).follow()
            items.append(PaletteItem(name, hint, partial(plot, ref)))
    return items


class _HintDelegate(QStyledItemDelegate):
    """The name at the left, where it is at the right in the muted colour."""

    def paint(self, painter, option, index) -> None:
        item: PaletteItem = index.data(_ITEM_ROLE)
        theme = app_theme.current_theme()
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        painter.save()
        if selected:
            painter.fillRect(option.rect, QColor(theme.accent_soft))
        metrics = QFontMetrics(option.font)
        rect = option.rect.adjusted(12, 0, -12, 0)
        label = ("✓ " if item.checked else "") + item.label
        hint_width = min(metrics.horizontalAdvance(item.hint) + 4, rect.width() * 3 // 5)
        room = rect.width() - hint_width - (_HINT_GAP if item.hint else 0)
        painter.setFont(option.font)
        painter.setPen(QColor(theme.text if item.enabled else theme.disabled_text))
        painter.drawText(QRect(rect.left(), rect.top(), room, rect.height()), int(Qt.AlignmentFlag.AlignVCenter),
                         metrics.elidedText(label, Qt.TextElideMode.ElideRight, room))
        painter.setPen(QColor(theme.muted if item.enabled else theme.disabled_text))
        painter.drawText(QRect(rect.right() - hint_width, rect.top(), hint_width + 1, rect.height()),
                         int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight),
                         metrics.elidedText(item.hint, Qt.TextElideMode.ElideMiddle, hint_width))
        painter.restore()

    def sizeHint(self, option, index) -> QSize:
        return QSize(0, app_theme.row_height() + 8)


class CommandSearchField(QLineEdit):
    """The field in the middle of the menu bar: it only starts the palette, which lays its own field over it."""

    activated = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("commandSearchField")
        self.setReadOnly(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.activated.emit()
            event.accept()
            return
        super().mousePressEvent(event)


class MenuBarSearch(QObject):
    """Keeps a :class:`CommandSearchField` centred in the menu row, right of the last menu."""

    def __init__(self, bar: QMenuBar) -> None:
        super().__init__(bar)
        self.bar = bar
        self.field = CommandSearchField(bar)
        bar.installEventFilter(self)
        self.place()

    def place(self) -> None:
        """Width ``SEARCH_WIDTH`` or what is free; hidden when less than ``SEARCH_MIN_WIDTH`` is."""
        bar, field = self.bar, self.field
        used = max((bar.actionGeometry(action).right() for action in bar.actions() if action.isVisible()), default=0)
        left = used + SEARCH_GAP
        free = bar.width() - left - SEARCH_GAP
        if free < SEARCH_MIN_WIDTH:
            field.hide()
            return
        width = min(SEARCH_WIDTH, free)
        # Centred on the bar when the menus leave room for it, else pushed right of the last menu.
        x = max((bar.width() - width) // 2, left)
        height = max(bar.height() - 6, 20)
        field.setGeometry(x, (bar.height() - height) // 2, width, height)
        field.show()

    def eventFilter(self, watched, event) -> bool:
        if watched is self.bar and event.type() in (QEvent.Type.Resize, QEvent.Type.LayoutRequest,
                                                    QEvent.Type.Show, QEvent.Type.LanguageChange,
                                                    QEvent.Type.ActionChanged, QEvent.Type.ActionAdded):
            QTimer.singleShot(0, self.place)  # after the bar has laid its menus out
        return super().eventFilter(watched, event)


class CommandPalette(QDialog):
    """A popup under the search field of the menu bar: type to filter, arrows and Enter to run, Esc to close."""

    def __init__(self, parent: QWidget, items: list[PaletteItem], tr) -> None:
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("commandPalette")
        self.items = items
        self._focus_back = QApplication.focusWidget()
        self.field = QLineEdit(self)
        self.field.setObjectName("paletteField")
        self.field.setPlaceholderText(tr("Type a command, a log or a signal"))
        self.field.installEventFilter(self)
        self.results = QListWidget(self)
        self.results.setObjectName("paletteResults")
        self.results.setItemDelegate(_HintDelegate(self.results))
        self.results.setUniformItemSizes(True)
        self.results.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.results.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.empty = QLabel(tr("No match"), self)
        self.empty.setObjectName("hintLabel")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(PALETTE_MARGIN, PALETTE_MARGIN, PALETTE_MARGIN, PALETTE_MARGIN)
        layout.setSpacing(2)
        layout.addWidget(self.field)
        layout.addWidget(self.results)
        layout.addWidget(self.empty)
        self.field.textChanged.connect(self.refresh)
        self.results.itemClicked.connect(lambda _item: self.run_current())
        self.refresh("")

    def refresh(self, query: str) -> None:
        self.results.clear()
        for item in match(self.items, query):
            row = QListWidgetItem(item.label)
            row.setData(_ITEM_ROLE, item)
            self.results.addItem(row)
        count = self.results.count()
        self.empty.setVisible(not count)
        self.results.setVisible(bool(count))
        if count:
            self.results.setCurrentRow(0)
        height = self.results.sizeHintForRow(0) if count else 0
        self.results.setFixedHeight(height * min(count, SHOWN_ROWS) + 2 * self.results.frameWidth())
        self.adjustSize()

    def open_below(self, anchor: QWidget | None, window: QWidget) -> None:
        """Lay the palette's field exactly over ``anchor`` with the list directly under it.

        Without a shown anchor it opens at the top centre of ``window``, under its menu bar.
        """
        if anchor is not None and anchor.isVisible():
            self.field.setFixedHeight(anchor.height())
            self.layout().activate()
            inset = self.field.mapTo(self, QPoint(0, 0))  # margin and the frame the style draws
            field_width = max(anchor.width(), PALETTE_MIN_WIDTH - 2 * inset.x())
            self.setFixedWidth(field_width + 2 * inset.x())
            # A field wider than the anchor (a very small one) grows to both sides.
            self.move(anchor.mapToGlobal(QPoint(0, 0)) - inset - QPoint((field_width - anchor.width()) // 2, 0))
        else:
            width = min(SEARCH_WIDTH + 2 * PALETTE_MARGIN, window.width() - 40)
            self.setFixedWidth(width)
            top = window.menuBar().height() if isinstance(window, QMainWindow) else 0
            self.move(window.mapToGlobal(QPoint((window.width() - width) // 2, top)))
        self.adjustSize()
        self.show()
        if anchor is not None and anchor.isVisible():
            # The style's frame is only known once the popup is polished: close any gap left over.
            shift = anchor.mapToGlobal(QPoint(0, 0)) - self.field.mapToGlobal(QPoint(0, 0))
            if not shift.isNull():
                self.move(self.pos() + shift)
        self.field.setFocus()

    def _step(self, by: int) -> None:
        count = self.results.count()
        if count:
            self.results.setCurrentRow((self.results.currentRow() + by) % count)

    def run_current(self) -> None:
        row = self.results.currentItem()
        item: PaletteItem | None = row.data(_ITEM_ROLE) if row is not None else None
        if item is None or not item.enabled:
            return
        self.close()
        # After the popup is gone, so a dialog the command opens gets the focus.
        QTimer.singleShot(0, item.run)

    def eventFilter(self, watched, event) -> bool:
        if watched is self.field and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key in (Qt.Key.Key_Down, Qt.Key.Key_Up, Qt.Key.Key_PageDown, Qt.Key.Key_PageUp):
                self._step({Qt.Key.Key_Down: 1, Qt.Key.Key_Up: -1,
                            Qt.Key.Key_PageDown: SHOWN_ROWS, Qt.Key.Key_PageUp: -SHOWN_ROWS}[Qt.Key(key)])
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.run_current()
                return True
            if key == Qt.Key.Key_Escape:
                self.close()
                return True
        return super().eventFilter(watched, event)

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        widget, self._focus_back = self._focus_back, None
        if widget is not None:
            widget.setFocus(Qt.FocusReason.PopupFocusReason)
