"""The Graphics tabs: each page is a signal list with its own lanes (a ``SignalSet``, its panel and its plot)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, QPoint, QSettings, QSize, Qt, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QInputDialog, QMenu, QSplitter, QStyle, QTabBar, QTabWidget, QToolButton

if TYPE_CHECKING:  # the plot (pyqtgraph) is imported when the window builds its first page
    from can_toolbox.ui.graphics import GraphPanel
    from can_toolbox.ui.logview.signal_panel import SignalPanel
    from can_toolbox.ui.logview.signal_set import SignalSet


#: What a Graphics tab asks its splitter for: the signal list, then the graph.
SPLIT_SIZES = (360, 920)
#: The width the user last dragged the signal list to; new tabs and the next session open with it.
LIST_WIDTH_KEY = "graph/signal_list_width"


class SignalListSpace(QObject):
    """The width of a tab's signal list.

    It takes none while it lists nothing; the first signal gets the width it had back. Only going empty, going
    non-empty and Graphics focus move the splitter, so a width the user drags stays, and is remembered.
    """

    def __init__(self, splitter: QSplitter, signals: SignalSet, settings: QSettings | None = None) -> None:
        super().__init__(splitter)
        self._splitter = splitter
        self._signals = signals
        self._settings = settings
        self._listed = True
        self._focused = False
        self._before_focus = 0
        stored = 0 if settings is None else settings.value(LIST_WIDTH_KEY, 0, type=int)
        # As last seen on screen with something listed, or as the user left it; None until then.
        self._width: int | None = stored if stored > 0 else None
        signals.changed.connect(self.follow)
        splitter.splitterMoved.connect(self._moved)
        self.follow()
        if self._listed and self._width is not None:
            self._give(self._width)

    def _listing(self) -> bool:
        return bool(self._signals.groups or self._signals.entries())  # an empty group is something listed

    def _laid_out(self) -> bool:
        """The splitter has had a real size, also when its tab is not the one on screen."""
        return not self._splitter.testAttribute(Qt.WidgetAttribute.WA_PendingResizeEvent)

    def _moved(self, _position: int, _index: int) -> None:
        width = self._splitter.sizes()[0]
        if width > 0 and self._listed:
            self._width = width
            if self._settings is not None:
                self._settings.setValue(LIST_WIDTH_KEY, width)

    def _give(self, width: int) -> None:
        """Ask for a list of ``width`` pixels."""
        total = sum(self._splitter.sizes()) if self._laid_out() else 0
        if total <= width:  # not laid out yet: the splitter shares its width by these
            total = max(sum(SPLIT_SIZES), 2 * width)
        self._splitter.setSizes([width, total - width])

    def reset(self) -> None:
        """The widths of a new tab: none for an empty list, the default share otherwise."""
        self._width = None
        if self._settings is not None:
            self._settings.remove(LIST_WIDTH_KEY)
        self._listed = self._listing()
        self._splitter.setSizes(list(SPLIT_SIZES) if self._listed else [0, sum(self._splitter.sizes()) or 1])

    def set_focus(self, focused: bool) -> None:
        """Graphics focus hides the signal list; leaving it gives the list the width it had."""
        if focused == self._focused:
            return
        panel = self._splitter.widget(0)
        if focused:
            self._before_focus = self._splitter.sizes()[0] if self._laid_out() else 0
            self._focused = True
            panel.hide()
            return
        self._focused = False
        panel.show()
        width = self._before_focus or self._width or SPLIT_SIZES[0]
        if self._listing():
            self._give(max(width, panel.minimumWidth()))
        else:
            self._splitter.setSizes([0, sum(self._splitter.sizes()) or 1])
        self._listed = self._listing()

    def follow(self) -> None:
        listed = self._listing()
        if listed == self._listed or self._focused:  # focus leaves the widths to set_focus
            return
        self._listed = listed
        sizes = self._splitter.sizes()
        total = sum(sizes)
        if not listed:
            if self._splitter.isVisible():  # sizes that were never laid out say nothing
                self._width = sizes[0]
            self._splitter.setSizes([0, total or 1])
        elif not sizes[0]:  # still collapsed: the user may have opened the empty list to drop onto it
            if self._width is None:
                # Asked for as a new tab asks: the splitter goes on sharing a wider window by the sizes it was
                # asked for, so asking for the list's clamped minimum would leave it that large a share.
                self._splitter.setSizes(list(SPLIT_SIZES))
                return
            width = self._width and max(self._width, self._splitter.widget(0).minimumWidth())  # 0: user closed it
            self._splitter.setSizes([width, max(total - width, 1)])


class GraphTabBar(QTabBar):
    """The Graphics tabs with a New Graphics button right after the last tab, as a browser has it."""

    BUTTON = 22
    # What was dropped on which tab: (tab index, mime data, the widget dragged from, global position).
    dropped = Signal(int, object, object, object)

    def __init__(self) -> None:
        super().__init__()
        self.setAcceptDrops(True)
        self.setExpanding(False)
        self.setDrawBase(False)
        self.add_button = QToolButton(self)
        self.add_button.setObjectName("graphAddButton")
        self.add_button.setAutoRaise(True)
        self.add_button.setIconSize(QSize(16, 16))
        self.currentChanged.connect(lambda _index: self._place_button())  # the bar scrolls to the current tab

    def _place_button(self) -> None:
        if not hasattr(self, "add_button"):  # Qt lays the tabs out while the base class is built
            return
        last = self.count() - 1
        left = self.tabRect(last).right() + 6 if last >= 0 else 0
        # With more tabs than fit, the bar shows two scroll arrows at its right end: stay left of them.
        arrows = 2 * self.style().pixelMetric(QStyle.PixelMetric.PM_TabBarScrollButtonWidth, None, self)
        left = min(left, max(self.width() - self.BUTTON - arrows - 2, 0))
        top = max((self.height() - self.BUTTON) // 2, 0)
        self.add_button.setGeometry(left, top, self.BUTTON, self.BUTTON)
        self.add_button.raise_()

    def tabLayoutChange(self) -> None:
        super().tabLayoutChange()
        self._place_button()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place_button()

    def sizeHint(self) -> QSize:
        hint = super().sizeHint()
        return QSize(hint.width() + self.BUTTON + 6, hint.height())

    def minimumSizeHint(self) -> QSize:
        hint = super().minimumSizeHint()
        return QSize(hint.width() + self.BUTTON + 6, hint.height())

    def _drop_tab(self, event) -> int:
        """The tab that takes what is dragged: -1 when there is none under the mouse or it carries no signals."""
        from can_toolbox.ui.logview.signal_panel import GROUP_MIME, MESSAGE_MIME, MIME

        mime = event.mimeData()
        if not any(mime.hasFormat(name) for name in (MIME, GROUP_MIME, MESSAGE_MIME)):
            return -1
        return self.tabAt(event.position().toPoint())

    def dragEnterEvent(self, event) -> None:
        from can_toolbox.ui.logview.signal_panel import GROUP_MIME, MESSAGE_MIME, MIME

        if any(event.mimeData().hasFormat(name) for name in (MIME, GROUP_MIME, MESSAGE_MIME)):
            event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:
        if self._drop_tab(event) < 0:
            event.ignore()
            return
        event.setDropAction(Qt.DropAction.CopyAction)  # the source list removes nothing by itself
        event.accept()

    def dropEvent(self, event) -> None:
        index = self._drop_tab(event)
        if index < 0:
            event.ignore()
            return
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        self.dropped.emit(index, event.mimeData(), event.source(), self.mapToGlobal(event.position().toPoint()))

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.MiddleButton and self.tabsClosable():
            index = self.tabAt(event.position().toPoint())
            if index >= 0:
                self.tabCloseRequested.emit(index)
                return
        super().mouseReleaseEvent(event)


@dataclass(eq=False)
class GraphPage:
    signals: SignalSet
    panel: SignalPanel
    graph: GraphPanel
    splitter: QSplitter
    name: str = ""              # "" = the default "Graphics N"
    stale: bool = True          # lanes not drawn since the signal list or the series changed while hidden
    space: SignalListSpace | None = None  # the width of the signal list
    # Whether the page has a time range and cursors of its own, for tabs that are not synchronized.
    placed_range: bool = False
    placed_cursors: bool = False


class GraphPages(QObject):
    """The pages on a ``QTabWidget``; the one on screen is ``current``. Only it decodes and draws."""

    current_changed = Signal(object, object)       # (previous page or None, new page)
    page_added = Signal(object)
    page_removed = Signal(object)
    renamed = Signal(object)
    duplicate_requested = Signal(object)           # the page to make a copy of
    dropped = Signal(object, object, object, object)  # (page, mime data, the widget dragged from, global position)

    def __init__(self, tabs: QTabWidget, factory: Callable[[], GraphPage], binder) -> None:
        super().__init__(tabs)
        self._tabs = tabs
        self._factory = factory
        self._binder = binder
        self.pages: list[GraphPage] = []
        self._current: GraphPage | None = None
        self.bar = GraphTabBar()
        tabs.setTabBar(self.bar)
        tabs.setMovable(False)
        tabs.setDocumentMode(True)
        tabs.tabBar().setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        tabs.tabBar().customContextMenuRequested.connect(self._show_menu)
        tabs.tabBar().tabBarDoubleClicked.connect(self._double_clicked)
        tabs.currentChanged.connect(self._tab_changed)
        self.add_button = self.bar.add_button
        self.menu_actions: list = []  # the window's own entries of a tab's menu
        self.bar.dropped.connect(lambda index, *payload: self.dropped.emit(self.pages[index], *payload))
        # The window gives the button its action (New Graphics, Ctrl+T), which adds a page.
        # Closable once there is a page to fall back on; a middle click closes too.
        tabs.tabCloseRequested.connect(self._close_requested)
        self.add(activate=True)

    @property
    def current(self) -> GraphPage:
        assert self._current is not None
        return self._current

    def title(self, page: GraphPage) -> str:
        return page.name or self._binder.tr("Graphics {number}", number=self.pages.index(page) + 1)

    def add(self, name: str = "", activate: bool = True) -> GraphPage:
        page = self._factory()
        page.name = name
        self.pages.append(page)
        self._tabs.blockSignals(True)
        self._tabs.addTab(page.splitter, "")
        self._tabs.blockSignals(False)
        if self._current is None:
            self._current = page
        self.retitle()
        self.page_added.emit(page)
        if activate:
            self.set_current(page)
        return page

    def remove(self, page: GraphPage) -> bool:
        if len(self.pages) <= 1 or page not in self.pages:
            return False
        if page is self._current:
            at = self.pages.index(page)
            neighbour = self.pages[at - 1] if at > 0 else self.pages[1]
            self.set_current(neighbour)
        index = self.pages.index(page)
        self._tabs.blockSignals(True)
        self._tabs.removeTab(index)
        self._tabs.blockSignals(False)
        self.pages.remove(page)
        self.retitle()
        self.page_removed.emit(page)
        page.splitter.setParent(None)
        page.splitter.deleteLater()
        page.signals.deleteLater()
        return True

    def rename(self, page: GraphPage, name: str) -> None:
        name = name.strip()
        if page.name == name:
            return
        page.name = name
        self.retitle()
        self.renamed.emit(page)

    def set_current(self, page: GraphPage) -> None:
        self._tabs.setCurrentIndex(self.pages.index(page))
        self._tab_changed(self._tabs.currentIndex())

    def reset(self) -> GraphPage:
        """One empty page, as a new window has (the first page is kept and renamed back to the default)."""
        first = self.pages[0]
        self.set_current(first)  # first, so no page about to be closed is drawn on the way
        for page in self.pages[1:]:
            self.remove(page)
        first.name = ""
        first.panel.search.clear()  # a search for the old list could hide every signal of the next one
        first.placed_range = first.placed_cursors = False
        self.retitle()
        return first

    def retitle(self) -> None:
        """The tab texts (the default names follow the position and the language)."""
        for index, page in enumerate(self.pages):
            self._tabs.setTabText(index, self.title(page))
        self._tabs.setTabsClosable(len(self.pages) > 1)
        self.bar._place_button()

    def _close_requested(self, index: int) -> None:
        if 0 <= index < len(self.pages):
            self.remove(self.pages[index])

    # -- user interface ---------------------------------------------------------------

    def _tab_changed(self, index: int) -> None:
        if not 0 <= index < len(self.pages):
            return
        page = self.pages[index]
        previous = self._current
        if page is previous:
            return
        self._current = page
        self.current_changed.emit(previous, page)

    def _double_clicked(self, index: int) -> None:
        if 0 <= index < len(self.pages):
            self.ask_rename(self.pages[index])

    def ask_rename(self, page: GraphPage) -> None:
        tr = self._binder.tr
        text, accepted = QInputDialog.getText(self._tabs, tr("Rename Graphics"), tr("Name"), text=self.title(page))
        if accepted:
            self.rename(page, "" if text == self._default_title(page) else text)

    def _default_title(self, page: GraphPage) -> str:
        return self._binder.tr("Graphics {number}", number=self.pages.index(page) + 1)

    def _show_menu(self, point: QPoint) -> None:
        index = self._tabs.tabBar().tabAt(point)
        if index < 0:
            return
        page = self.pages[index]
        tr = self._binder.tr
        menu = QMenu(self._tabs)
        menu.addAction(tr("Rename…"), lambda: self.ask_rename(page))
        menu.addAction(tr("Duplicate"), lambda: self.duplicate_requested.emit(page))
        close = menu.addAction(tr("Close"), lambda: self.remove(page))
        close.setEnabled(len(self.pages) > 1)
        if self.menu_actions:
            menu.addSeparator()
            menu.addActions(self.menu_actions)
        menu.exec(self._tabs.tabBar().mapToGlobal(point))
