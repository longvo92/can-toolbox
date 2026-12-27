"""The Signal Browser's tree: messages and signals of the open log, with their DBC descriptions."""

from __future__ import annotations

import re

from PySide6.QtCore import QEvent, QMimeData, QModelIndex, QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QHeaderView,
    QMenu,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QToolTip,
    QTreeWidget,
    QTreeWidgetItem,
    QTreeWidgetItemIterator,
)

from can_toolbox.canlog.refs import SignalRef
from can_toolbox.canlog.text import one_line
from can_toolbox.ui import theme as app_theme
from can_toolbox.ui.graphics import refs_to_mime
from can_toolbox.ui.logview.signal_set import MAX_SIGNALS

SIGNAL_COLUMN = 0
DESCRIPTION_COLUMN = 1
OWNER_ROLE = Qt.ItemDataRole.UserRole + 1
# The strip at the right of a signal's name that holds its plot button or its mark.
MARK_WIDTH = 22
MARK_TIPS = {
    "plot": "Plot in this Graphics tab (Enter)",
    "plotted": "In the active Graphics tab",
    "hidden": "Listed in this tab but not drawn: tick or select it in the signal list (at most {count} per tab).",
}


class _MarkDelegate(QStyledItemDelegate):
    """Draws the name column of a :class:`SignalTree`: the plot button or the membership mark at its right.

    One delegate for every row (no per-row widgets); what to draw comes from :meth:`SignalTree.mark`.
    """

    def __init__(self, tree: SignalTree) -> None:
        super().__init__(tree)
        self.tree = tree

    def paint(self, painter, option, index) -> None:
        tree = self.tree
        current = tree.currentIndex()
        focused = tree.hasFocus() and current.row() == index.row() and current.parent() == index.parent()
        mark = tree.mark(index, bool(option.state & QStyle.StateFlag.State_MouseOver), focused)
        if not mark:
            super().paint(painter, option, index)
            return
        styled = QStyleOptionViewItem(option)
        self.initStyleOption(styled, index)
        style = tree.style()
        room = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, styled, tree).width() - MARK_WIDTH
        styled.text = styled.fontMetrics.elidedText(styled.text, Qt.TextElideMode.ElideRight, max(room, 0))
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, styled, painter, tree)
        _paint_mark(painter, tree.mark_rect(index), mark)

    def helpEvent(self, event, view, option, index) -> bool:
        if event.type() == QEvent.Type.ToolTip and self.tree.mark_rect(index).contains(event.pos()):
            mark = self.tree.mark(index, hovered=True)
            if mark:
                QToolTip.showText(event.globalPos(), self.tree.translate(MARK_TIPS[mark], count=MAX_SIGNALS), view)
                return True
        return super().helpEvent(event, view, option, index)


def _paint_mark(painter, rect: QRect, mark: str) -> None:
    """A plot button (``plot``), a filled dot (``plotted``) or a ring (``hidden``: listed, not drawn)."""
    theme = app_theme.current_theme()
    centre = QPointF(rect.center()) + QPointF(0.5, 0.5)
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    if mark == "plot":
        side = min(rect.width(), rect.height()) - 2
        box = QRectF(centre.x() - side / 2, centre.y() - side / 2, side, side)
        painter.setPen(QPen(QColor(theme.accent), 1))
        painter.setBrush(QColor(theme.accent_soft))
        painter.drawRoundedRect(box, 3, 3)
        app_theme.icon("graph-add").paint(painter, box.toRect().adjusted(2, 2, -2, -2))
    else:
        painter.setPen(QPen(QColor(theme.accent if mark == "plotted" else theme.muted_strong), 1.5))
        painter.setBrush(QColor(theme.accent) if mark == "plotted" else Qt.BrushStyle.NoBrush)
        painter.drawEllipse(centre, 4, 4)
    painter.restore()


class SignalTree(QTreeWidget):
    """Messages and signals that the log and DBCs provide; drag a signal onto the graph.

    The second column shows the DBC comment of each message and signal on one line (the full
    text is the tooltip). A right click on the header hides or shows it.
    """

    signal_activated = Signal(object)
    description_toggled = Signal(bool)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setColumnCount(2)
        self.setHeaderLabels(["Signal", "Description"])
        self.setDragEnabled(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        header = self.header()
        header.setStretchLastSection(True)
        header.setSectionResizeMode(SIGNAL_COLUMN, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(DESCRIPTION_COLUMN, QHeaderView.ResizeMode.Stretch)
        header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header.customContextMenuRequested.connect(self._header_menu)
        self.setColumnWidth(SIGNAL_COLUMN, 190)
        self.itemDoubleClicked.connect(self._activate)
        # Translates a tooltip; the browser hands in its binder's.
        self.translate = lambda key, **_parameters: key
        # The signals listed in the active Graphics tab: True when drawn. Looked up once per painted row.
        self._members: dict[SignalRef, bool] = {}
        self._pressed: SignalRef | None = None  # its plot button is held down
        self._clicked: SignalRef | None = None  # added by the last press: its double-click adds nothing more
        self.setItemDelegateForColumn(SIGNAL_COLUMN, _MarkDelegate(self))

    # -- the plot button and the membership mark ---------------------------------------

    def set_membership(self, members: dict[SignalRef, bool]) -> None:
        """What the active Graphics tab lists, and whether each is drawn."""
        if members != self._members:
            self._members = members
            self.viewport().update()

    def mark(self, index: QModelIndex, hovered: bool = False, focused: bool = False) -> str:
        """What the row of ``index`` shows: ``plot`` (the button, on a hovered or focused signal that is not
        listed), ``plotted``, ``hidden`` (listed, not drawn) or ``""``."""
        ref = index.siblingAtColumn(SIGNAL_COLUMN).data(Qt.ItemDataRole.UserRole)
        if not ref:
            return ""
        drawn = self._members.get(ref)
        if drawn is None:
            return "plot" if hovered or focused else ""
        return "plotted" if drawn else "hidden"

    def mark_rect(self, index: QModelIndex) -> QRect:
        """Where the button or mark of the row of ``index`` is, inside the viewport."""
        rect = self.visualRect(index.siblingAtColumn(SIGNAL_COLUMN))
        right = min(rect.right(), self.viewport().width() - 1)
        return QRect(right - MARK_WIDTH + 1, rect.top(), MARK_WIDTH, rect.height())

    def _button_at(self, point) -> SignalRef | None:
        """The signal whose plot button is under ``point`` (a listed one has a mark, not a button)."""
        index = self.indexAt(point)
        if not index.isValid() or not self.mark_rect(index).contains(point):
            return None
        ref = index.siblingAtColumn(SIGNAL_COLUMN).data(Qt.ItemDataRole.UserRole)
        return ref if ref and ref not in self._members else None

    def mousePressEvent(self, event) -> None:
        self._clicked = None
        if event.button() == Qt.MouseButton.LeftButton and not event.modifiers():
            ref = self._button_at(event.position().toPoint())
            if ref:
                self._pressed = ref  # the view does not see it: the selection stays as it is
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._pressed is None:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        ref, self._pressed = self._pressed, None
        if ref is None:
            super().mouseReleaseEvent(event)
            return
        if self._button_at(event.position().toPoint()) == ref:
            self._clicked = ref
            self.signal_activated.emit(ref)
        event.accept()

    def mouseDoubleClickEvent(self, event) -> None:
        point = event.position().toPoint()
        index = self.indexAt(point)
        if (self._clicked is not None and self.mark_rect(index).contains(point)
                and index.siblingAtColumn(SIGNAL_COLUMN).data(Qt.ItemDataRole.UserRole) == self._clicked):
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)
        self.viewport().update()

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        self.viewport().update()

    def set_headers(self, signal: str, description: str) -> None:
        self.setHeaderLabels([signal, description])

    def description_visible(self) -> bool:
        return not self.isColumnHidden(DESCRIPTION_COLUMN)

    def set_description_visible(self, visible: bool) -> None:
        self.setColumnHidden(DESCRIPTION_COLUMN, not visible)

    def _header_menu(self, position) -> None:
        menu = QMenu(self)
        action = menu.addAction(self.headerItem().text(DESCRIPTION_COLUMN))
        action.setCheckable(True)
        action.setChecked(self.description_visible())
        chosen = menu.exec(self.header().mapToGlobal(position))
        if chosen is action:
            self.set_description_visible(action.isChecked())
            self.description_toggled.emit(action.isChecked())

    def populate(self, entries) -> None:
        from can_toolbox.canlog.refs import BUS_KEY
        from can_toolbox.canlog.view import format_key

        self.clear()
        for entry in entries:
            where = f"CAN {entry.channel}" if entry.key == BUS_KEY else f"{format_key(entry.key)}, CAN {entry.channel}"
            parent = QTreeWidgetItem([f"{entry.message}  [{where}]", one_line(entry.comment)])
            parent.setToolTip(SIGNAL_COLUMN, f"{entry.frames:,} frames")
            if entry.comment:
                parent.setToolTip(DESCRIPTION_COLUMN, entry.comment)
            parent.setFlags(parent.flags() & ~Qt.ItemFlag.ItemIsDragEnabled)
            parent.setData(0, OWNER_ROLE, (entry.channel, entry.message))
            descriptions = tuple(entry.descriptions) + ("",) * (len(entry.signals) - len(entry.descriptions))
            for name, description in zip(entry.signals, descriptions):
                child = QTreeWidgetItem([name, one_line(description)])
                if description:
                    child.setToolTip(DESCRIPTION_COLUMN, description)
                child.setData(0, Qt.ItemDataRole.UserRole, SignalRef(entry.channel, entry.key, entry.message, name).follow())
                parent.addChild(child)
            self.addTopLevelItem(parent)

    def apply_filter(self, text: str, *, channel=None, message=None, regex: bool = False) -> None:
        """Show the signals whose name or description matches the search text, in ``channel`` and ``message``.

        Plain text is a case-insensitive substring; with ``regex`` it is a case-insensitive
        regular expression. An invalid expression raises :class:`re.error` before anything changes.
        """
        text = text.strip()
        if regex and text:
            pattern = re.compile(text, re.IGNORECASE)

            def matches(item) -> bool:
                return any(pattern.search(item.text(column)) for column in (SIGNAL_COLUMN, DESCRIPTION_COLUMN))
        else:
            needle = text.casefold()

            def matches(item) -> bool:
                return any(needle in item.text(column).casefold() for column in (SIGNAL_COLUMN, DESCRIPTION_COLUMN))
        searching = bool(text)
        for index in range(self.topLevelItemCount()):
            parent = self.topLevelItem(index)
            owner = parent.data(0, OWNER_ROLE) or (None, None)
            if (channel is not None and owner[0] != channel) or (message is not None and owner[1] != message):
                parent.setHidden(True)
                continue
            parent_hit = matches(parent)
            visible = 0
            for child_index in range(parent.childCount()):
                child = parent.child(child_index)
                hit = not searching or parent_hit or matches(child)
                child.setHidden(not hit)
                visible += hit
            parent.setHidden(visible == 0)
            parent.setExpanded((searching or message is not None) and visible > 0)

    def selected_refs(self) -> list[SignalRef]:
        """The signals to add: each selected signal, and every signal of a selected message (the ones a search
        hides too), top to bottom and once each."""
        found: list[SignalRef] = []
        for item in self._selected_in_order():
            if item.data(0, OWNER_ROLE):
                children = (item.child(index) for index in range(item.childCount()))
                refs = [child.data(0, Qt.ItemDataRole.UserRole) for child in children]
            else:
                refs = [item.data(0, Qt.ItemDataRole.UserRole)]
            found.extend(ref for ref in refs if ref and ref not in found)
        return found

    # -- copy ----------------------------------------------------------------------------

    def _selected_in_order(self) -> list[QTreeWidgetItem]:
        """The selected rows as the list shows them, top to bottom."""
        found = []
        iterator = QTreeWidgetItemIterator(self)
        while (item := iterator.value()) is not None:
            if item.isSelected():
                found.append(item)
            iterator += 1
        return found

    def selected_names(self) -> list[str]:
        """The name of every selected row: a signal's name, a message's name (without its ID and channel)."""
        names = []
        for item in self._selected_in_order():
            owner = item.data(0, OWNER_ROLE)
            names.append(str(owner[1]) if owner else item.text(SIGNAL_COLUMN))
        return names

    def selected_rows(self) -> list[list[str]]:
        """The visible columns of every selected row, in the order the header shows them."""
        header = self.header()
        columns = [header.logicalIndex(visual) for visual in range(header.count())]
        columns = [column for column in columns if not self.isColumnHidden(column)]
        return [[item.text(column) for column in columns] for item in self._selected_in_order()]

    def copy_names(self) -> None:
        """The selected names to the clipboard, one per line; nothing selected leaves the clipboard alone."""
        names = self.selected_names()
        if names:
            QApplication.clipboard().setText("\n".join(names))

    def copy_rows(self) -> None:
        """The selected rows to the clipboard, tab-separated, one per line (pastes into a spreadsheet)."""
        rows = self.selected_rows()
        if rows:
            QApplication.clipboard().setText("\n".join("\t".join(row) for row in rows))

    def keyPressEvent(self, event) -> None:
        if event.matches(QKeySequence.StandardKey.Copy):
            self.copy_names()
            event.accept()
            return
        if (event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and not event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier):
            item = self.currentItem()
            if item is not None and item.data(SIGNAL_COLUMN, Qt.ItemDataRole.UserRole):
                self._activate(item, SIGNAL_COLUMN)  # what the row's plot button does
                event.accept()
                return
        super().keyPressEvent(event)

    def mimeData(self, items):
        refs = [item.data(0, Qt.ItemDataRole.UserRole) for item in items]
        refs = [ref for ref in refs if ref]
        return refs_to_mime(refs) if refs else QMimeData()

    def _activate(self, item, _column) -> None:
        ref = item.data(0, Qt.ItemDataRole.UserRole)
        if ref:
            self.signal_activated.emit(ref)
