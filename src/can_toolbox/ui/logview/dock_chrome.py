"""The float, Dock and close controls of the panels.

Qt draws its title-bar buttons without a theme, so the stylesheet blanks them: a
docked panel gets this title bar instead, also in a tab group, where it keeps
only the float button. A floating panel keeps the system window frame (close,
drag and double click to dock), which cannot host a button, so it has a Dock row
above its content.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject, Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import QApplication, QDockWidget, QHBoxLayout, QLabel, QToolButton, QVBoxLayout, QWidget

from can_toolbox.ui.theme import icon as themed_icon
from can_toolbox.ui.widgets import with_shortcut

#: Floats the panel with the focus, or docks it back.
SHORTCUT = "Ctrl+Shift+D"
BUTTON_SIZE = 26


class _PanelButton(QToolButton):
    """A tool button that Enter presses too, not only Space."""

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not event.isAutoRepeat():
            self.click()
            return
        super().keyPressEvent(event)


class PanelChrome(QObject):
    """The controls of one dock: :meth:`sync` puts them where its state needs them."""

    def __init__(self, dock: QDockWidget, content: QWidget, tr: Callable[[str], str]) -> None:
        super().__init__(dock)
        self.dock = dock
        self._tr = tr
        self._focus: QWidget | None = None  # to give back after a float or a dock
        self.float_action = QAction(dock)
        self.float_action.setShortcut(QKeySequence(SHORTCUT))
        self.float_action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.float_action.triggered.connect(self.toggle)
        dock.addAction(self.float_action)
        self.close_action = QAction(dock)
        self.close_action.setProperty("iconName", "close")
        self.close_action.setIcon(themed_icon("close"))
        self.close_action.triggered.connect(dock.close)

        # The title bar of the docked states; the mouse passes through it, so the dock still drags.
        self.title_bar = QWidget(dock)
        self.title_bar.setObjectName("dockTitleBar")
        self.title = QLabel(dock.windowTitle())
        self.title.setObjectName("dockTitle")
        dock.windowTitleChanged.connect(self.title.setText)
        self.float_button = self._button("dockFloatButton", self.float_action)
        self.close_button = self._button("dockCloseButton", self.close_action)
        bar = QHBoxLayout(self.title_bar)
        bar.setContentsMargins(8, 1, 4, 1)
        bar.setSpacing(2)
        bar.addWidget(self.title)
        bar.addStretch(1)
        bar.addWidget(self.float_button)
        bar.addWidget(self.close_button)
        self.title_bar.hide()

        container = QWidget()
        self.floating_row = QWidget()
        row = QHBoxLayout(self.floating_row)
        row.setContentsMargins(6, 4, 6, 0)
        row.addStretch(1)
        self.dock_button = self._button("dockFloatButton", self.float_action)
        self.dock_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        row.addWidget(self.dock_button)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(content, 1)
        layout.insertWidget(0, self.floating_row)
        self.floating_row.hide()
        dock.setWidget(container)

    def _button(self, name: str, action: QAction) -> QToolButton:
        button = _PanelButton()
        button.setObjectName(name)
        button.setDefaultAction(action)
        button.setAutoRaise(True)
        button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        button.setMinimumSize(BUTTON_SIZE, BUTTON_SIZE)  # a comfortable hit area
        return button

    def toggle(self) -> None:
        focus = QApplication.focusWidget()
        self._focus = focus if focus is not None and self.dock.isAncestorOf(focus) else None
        self.dock.setFloating(not self.dock.isFloating())

    def _restore_focus(self) -> None:
        """Floating or docking moves the panel to another window: the keyboard stays in it."""
        focus, self._focus = self._focus, None
        if focus is None:
            return
        if focus in (self.float_button, self.dock_button):  # the pressed button gave way to the other one
            focus = self.dock_button if self.dock.isFloating() else self.float_button
        focus.window().activateWindow()  # the floating panel, or the main window it went back into
        focus.setFocus(Qt.FocusReason.TabFocusReason)

    def sync(self, tabbed: bool) -> None:
        """Put the controls where the dock's state needs them; call it when no mouse button is down."""
        dock = self.dock
        floating = dock.isFloating()
        self.floating_row.setVisible(floating)
        if floating:
            if dock.titleBarWidget() is not None:
                dock.setTitleBarWidget(None)  # the system frame
            # On Windows, removing a custom dock title after detaching can leave
            # the native frame in client-only mode. Request the final window
            # flags after the drag ends, before restoring keyboard focus.
            flags = dock.windowFlags() | Qt.WindowType.WindowMaximizeButtonHint
            if dock.objectName() == "traceDock":
                # Explicit controls keep Maximize enabled despite QDockWidget's finite layout limit.
                flags = (Qt.WindowType.Window | Qt.WindowType.CustomizeWindowHint | Qt.WindowType.WindowTitleHint
                         | Qt.WindowType.WindowSystemMenuHint | Qt.WindowType.WindowMinMaxButtonsHint
                         | Qt.WindowType.WindowCloseButtonHint)
            if dock.windowFlags() != flags:
                visible = dock.isVisible()
                dock.setWindowFlags(flags)
                if visible:
                    dock.show()
                self._keep_title_on_screen()
        else:
            self.title.setVisible(not tabbed)  # a tab already names the panel, and closes with the View menu
            self.close_button.setVisible(not tabbed)
            if dock.titleBarWidget() is not self.title_bar:
                dock.setTitleBarWidget(self.title_bar)
        self.retranslate()
        self._restore_focus()

    def _keep_title_on_screen(self) -> None:
        """A panel dropped at the very top would put the system title bar, its drag handle, off the screen."""
        dock = self.dock
        if not dock.isVisible():
            return
        top = (dock.screen() or QApplication.primaryScreen()).availableGeometry().top()
        missing = top - dock.frameGeometry().top()
        if missing > 0:
            dock.move(dock.x(), dock.y() + missing)

    def retranslate(self) -> None:
        floating = self.dock.isFloating()
        name = "dock" if floating else "float"
        text = self._tr("Dock panel" if floating else "Float panel")
        action = self.float_action
        if action.text() != text:
            action.setText(text)
            action.setIconText(self._tr("Dock") if floating else text)
            action.setToolTip(with_shortcut(text, action))
        if action.property("iconName") != name:
            action.setProperty("iconName", name)
            action.setIcon(themed_icon(name))
        close = self._tr("Close panel")
        self.close_action.setText(close)
        self.close_action.setToolTip(close)
        for button in (self.float_button, self.dock_button):
            button.setAccessibleName(text)
        self.close_button.setAccessibleName(close)
