"""The DBC Files panel: CANoe's Database Management tree, Channels > CAN > channel > the DBC files it decodes."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QLabel,
    QMenu,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from can_toolbox.ui import theme as app_theme
from can_toolbox.ui.drop_preview import DropPreview, name_list
from can_toolbox.ui.logview.dbc_set import MAX_CHANNEL_CHOICES, DbcSet, same_path
from can_toolbox.ui.logview.drop_plan import local_paths
from can_toolbox.ui.logview.log_set import LogSet
from can_toolbox.ui.widgets import TextBinder

_DATA = Qt.ItemDataRole.UserRole
_KIND = Qt.ItemDataRole.UserRole + 1
# What a tree item is: the root, the CAN bus, a channel (data: its number, 0 for all), a DBC (data: (path, channel)).
ROOT, BUS, CHANNEL, DBC = "root", "bus", "channel", "dbc"


def kind_of(item) -> str | None:
    return None if item is None else item.data(0, _KIND)


def split_dbc_urls(mime) -> tuple[list[str], list[str]]:
    """The .dbc files of a drag from outside, and the names of the other files in it."""
    paths = local_paths(mime)
    return ([str(path) for path in paths if path.suffix.lower() == ".dbc"],
            [path.name for path in paths if path.suffix.lower() != ".dbc"])


class _DbcTree(QTreeWidget):
    """The tree; a DBC dragged onto a channel node asks for the assignment instead of moving the item."""

    dropped = Signal(list, int)  # (path, channel) items, destination channel
    files_dropped = Signal(list, int)  # .dbc files dragged in from outside, destination channel
    files_refused = Signal(list)  # the names of the other files dropped with them
    delete_pressed = Signal()

    def __init__(self) -> None:
        super().__init__()
        # What dropping on a channel would do: (channel, files, other names, items) -> (lines, anything changes).
        self.describe: Callable[[int | None, list, list, list], tuple[list[str], bool]] | None = None
        self._drop_overlay = DropPreview(self)

    def channel_at(self, point) -> int | None:
        """The channel of the node at ``point``, or of the DBC file there; None elsewhere."""
        item = self.itemAt(point)
        if kind_of(item) == DBC:
            item = item.parent()
        return int(item.data(0, _DATA)) if kind_of(item) == CHANNEL else None

    def selected_dbcs(self) -> list[tuple[str, int]]:
        return [tuple(item.data(0, _DATA)) for item in self.selectedItems() if kind_of(item) == DBC]

    def dragEnterEvent(self, event) -> None:
        if event.source() is self or split_dbc_urls(event.mimeData())[0]:
            event.acceptProposedAction()
        else:
            event.ignore()

    def _dragged(self, event) -> tuple[list, list[str], list[str]]:
        """The assignments dragged within the tree, or the .dbc files and the other names from outside."""
        if event.source() is self:
            return self.selected_dbcs(), [], []
        return [], *split_dbc_urls(event.mimeData())

    def dragMoveEvent(self, event) -> None:
        channel = self.channel_at(event.position().toPoint())
        items, files, others = self._dragged(event)
        if not (items or files):
            event.ignore()
            return
        takes = channel is not None
        if self.describe is not None:
            lines, takes = self.describe(channel, files, others, items)
            self._drop_overlay.show_lines(lines, not takes)
        if takes:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:
        channel = self.channel_at(event.position().toPoint())
        items, files, others = self._dragged(event)
        event.ignore()  # the tree is rebuilt from the model, Qt must not move the item itself
        self._drop_overlay.clear()
        if channel is None:
            return
        if items:
            self.dropped.emit(items, channel)
        elif files:
            self.files_dropped.emit(files, channel)
            if others:
                self.files_refused.emit(others)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.delete_pressed.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class DbcPanel(QWidget):
    """The DBC files under the channel each one decodes; right-click a channel to add one, drag to move one."""

    add_requested = Signal(int)  # the channel to assign the chosen files to
    remove_requested = Signal(list)
    assign_requested = Signal(list, int)  # (path, channel) items, destination channel
    files_dropped = Signal(list, int)  # .dbc files dragged in from outside, destination channel
    files_refused = Signal(list)  # the names of the other files dropped with them
    locate_requested = Signal(object)

    def __init__(self, dbcs: DbcSet, logs: LogSet, binder: TextBinder, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._binder = binder
        self.dbcs = dbcs
        self.logs = logs
        # The window sets this to say which channels the open logs have.
        self.open_channels: Callable[[], set[int]] = set
        # Collapsed nodes: (ROOT, 0), (BUS, 0) or (CHANNEL, number).
        self._collapsed: set[tuple[str, int]] = set()
        self._refreshing = False
        self._errors: dict[str, str] = {}  # path -> why the file cannot be read

        self.tree = _DbcTree()
        self.tree.setColumnCount(1)
        self.tree.setHeaderHidden(True)
        self.tree.setRootIsDecorated(True)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.setDragEnabled(True)
        self.tree.setAcceptDrops(True)
        self.tree.setDropIndicatorShown(True)
        self.tree.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.hint = QLabel()
        self.hint.setObjectName("hintLabel")
        self.hint.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.addWidget(self.tree, 1)
        layout.addWidget(self.hint)

        self.tree.delete_pressed.connect(self._remove_selected)
        self.tree.dropped.connect(self._drop_on)
        self.tree.files_dropped.connect(self.files_dropped)
        self.tree.files_refused.connect(self.files_refused)
        self.tree.describe = self.describe_drop
        self.tree.itemDoubleClicked.connect(self._double_clicked)
        self.tree.itemCollapsed.connect(self._remember_collapsed)
        self.tree.itemExpanded.connect(self._remember_collapsed)
        self.tree.customContextMenuRequested.connect(self._show_menu)
        dbcs.changed.connect(self.refresh)
        logs.changed.connect(self.refresh)
        logs.view_changed.connect(self.refresh)
        app_theme.manager.changed.connect(self._theme_changed)  # a bound method: dropped with the widget
        self._editable = True
        self.update_language()

    # -- contents ------------------------------------------------------------------

    def update_language(self) -> None:
        self.hint.setText(self._binder.tr(
            "Right-click a channel to add a database, or drop .dbc files on it. A database on a channel wins over "
            "one on All channels."))
        self.refresh()

    def _theme_changed(self, _theme=None) -> None:
        self.refresh()  # the icons are tinted for the theme

    def set_errors(self, errors: dict[str, str]) -> None:
        """Mark the files that are there but could not be read, with the reason as their tooltip."""
        self._errors = dict(errors)
        self.refresh()

    def set_editable(self, editable: bool) -> None:
        """The tree follows the window: nothing changes the DBC set while a log is being read."""
        self._editable = editable
        self.tree.setEnabled(editable)

    def channel_name(self, channel: int) -> str:
        tr = self._binder.tr
        return tr("All channels") if channel == 0 else tr("Channel {number}", number=channel)

    def _channels(self) -> list[int]:
        return sorted({0, *self.dbcs.channels(), *self.open_channels()})

    def _node(self, parent, text: str, kind: str, data, icon: str) -> QTreeWidgetItem:
        item = QTreeWidgetItem([text])
        item.setData(0, _KIND, kind)
        item.setData(0, _DATA, data)
        item.setIcon(0, app_theme.icon(icon))
        if parent is None:
            self.tree.addTopLevelItem(item)
        else:
            parent.addChild(item)
        return item

    def refresh(self) -> None:
        """Rebuild the tree: Channels > CAN > a node per channel in use > its DBC files (missing: grey, unreadable: red)."""
        self._refreshing = True
        selected = set(self.tree.selected_dbcs())
        try:
            self.tree.clear()
            grey = QBrush(QColor(app_theme.manager.theme.disabled_text))
            red = QBrush(QColor(app_theme.manager.theme.error))
            tr = self._binder.tr
            plain = Qt.ItemFlag.ItemIsEnabled
            root = self._node(None, tr("Channels"), ROOT, 0, "bus")
            root.setFlags(plain)
            bus = self._node(root, "CAN", BUS, 0, "bus")
            bus.setFlags(plain)
            for channel in self._channels():
                node = self._node(bus, self.channel_name(channel), CHANNEL, channel, "channel")
                node.setFlags(plain | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsDropEnabled)
                for path, assigned in self.dbcs.of_channel(channel):
                    missing = not Path(path).is_file()
                    error = None if missing else self._errors.get(path)
                    note = tr("Not found") if missing else tr("Cannot be read") if error else ""
                    name = Path(path).name
                    child = self._node(node, f"{name}  ({note})" if note else name, DBC, (path, assigned), "dbc")
                    child.setFlags(plain | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsDragEnabled)
                    child.setToolTip(0, f"{path}\n{error}" if error else path)
                    if missing or error:
                        child.setForeground(0, grey if missing else red)
                    child.setSelected((path, assigned) in selected)
                node.setExpanded((CHANNEL, channel) not in self._collapsed)
            bus.setExpanded((BUS, 0) not in self._collapsed)
            root.setExpanded((ROOT, 0) not in self._collapsed)
        finally:
            self._refreshing = False

    def channel_node(self, channel: int) -> QTreeWidgetItem | None:
        """The tree node of ``channel`` (0: All channels), or None when it is not listed."""
        root = self.tree.topLevelItem(0)
        bus = root.child(0) if root is not None else None
        for index in range(bus.childCount() if bus is not None else 0):
            node = bus.child(index)
            if int(node.data(0, _DATA)) == channel:
                return node
        return None

    def _remember_collapsed(self, node) -> None:
        kind = kind_of(node)
        if self._refreshing or kind == DBC:
            return
        key = (kind, int(node.data(0, _DATA)))
        if node.isExpanded():
            self._collapsed.discard(key)
        else:
            self._collapsed.add(key)

    # -- actions -------------------------------------------------------------------

    def _remove_selected(self) -> None:
        items = self.tree.selected_dbcs()
        if items and self._editable:
            self.remove_requested.emit(items)

    def describe_drop(self, channel: int | None, files: list[str], others: list[str],
                      items: list) -> tuple[list[str], bool]:
        """What dropping on the node of ``channel`` would do, and whether it changes anything: ``files`` are .dbc
        files from outside, ``others`` the names of files that are not, ``items`` assignments moved in the tree."""
        tr = self._binder.tr
        if channel is None:
            return [tr("Drop on All channels or a channel.")], False
        if items:
            changed: list[str] = []
            for item in items:
                if self.dbcs.can_assign(item, channel) and not any(same_path(item[0], path) for path in changed):
                    changed.append(item[0])
            kept = [path for path, _channel in items if path not in changed]
            key = "Move to {channel}: {names}"
        else:
            changed, kept = self.dbcs.split(files, channel)
            key = "Assign to {channel}: {names}"
        name = self.channel_name(channel)
        lines = []
        for paths, text in ((changed, key), (kept, "Already on {channel}: {names}")):
            if paths:
                lines.append(tr(text, channel=name, names=name_list([Path(path).name for path in paths], tr)))
        if others:
            reason = f"{tr('only DBC files here')}: {name_list(others, tr)}"
            lines.append(tr("Not added, {reason}", reason=reason))
        return lines, bool(changed)

    def _drop_on(self, items: list, channel: int) -> None:
        if not self._editable:
            return
        self.assign_requested.emit(list(items), channel)

    def drop_on_channel(self, items: list, channel: int) -> None:
        """What dropping ``items`` on the node of ``channel`` does (the drop event calls this)."""
        self._drop_on(items, channel)

    def _double_clicked(self, item, _column) -> None:
        if kind_of(item) != DBC or not self._editable:
            return
        path, channel = tuple(item.data(0, _DATA))
        if not Path(path).is_file():
            self.locate_requested.emit((path, channel))

    def _show_menu(self, point) -> None:
        if not self._editable:
            return
        item = self.tree.itemAt(point)  # the point is in viewport coordinates, as itemAt expects
        kind = kind_of(item)
        if kind == CHANNEL:
            self._channel_menu(int(item.data(0, _DATA)), point)
        elif kind == DBC:
            if not item.isSelected():
                self.tree.clearSelection()
                item.setSelected(True)
            self._dbc_menu(self.tree.selected_dbcs(), point)

    def _channel_menu(self, channel: int, point) -> None:
        menu = QMenu(self)
        add_action = menu.addAction(app_theme.icon("dbc"), self._binder.tr("Add Database…"))
        if menu.exec(self.tree.viewport().mapToGlobal(point)) is add_action:
            self.add_requested.emit(channel)

    def _dbc_menu(self, items: list, point) -> None:
        if not items:
            return
        tr = self._binder.tr
        menu = QMenu(self)
        assign_menu = menu.addMenu(tr("Assign to Channel"))
        current = {channel for _path, channel in items}
        choices = {}
        for channel in range(0, MAX_CHANNEL_CHOICES + 1):
            action = assign_menu.addAction(self.channel_name(channel))
            action.setCheckable(True)
            action.setChecked(current == {channel})
            choices[action] = channel
        locate_action = None
        if len(items) == 1 and not Path(items[0][0]).is_file():
            locate_action = menu.addAction(tr("Locate…"))
        remove_action = menu.addAction(tr("Remove"))
        chosen = menu.exec(self.tree.viewport().mapToGlobal(point))
        if chosen is None:
            return
        if chosen in choices:
            self.assign_requested.emit(list(items), choices[chosen])
        elif chosen is locate_action and locate_action is not None:
            self.locate_requested.emit(items[0])
        elif chosen is remove_action:
            self.remove_requested.emit(items)
