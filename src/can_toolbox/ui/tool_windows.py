"""Windows of their own beside the log viewer: the tools of the Tools menu, the Signal Browser and the Trace."""

from __future__ import annotations

from PySide6.QtCore import QSettings, Signal
from PySide6.QtWidgets import QLabel, QMainWindow, QWidget

from can_toolbox.ui.widgets import TextBinder


class ToolWindow(QMainWindow):
    """One widget in its own window; geometry survives close and reopen.

    The title and the status-bar subtitle come from the widget's ``title_key`` and ``subtitle_key`` unless given;
    without a subtitle the window has no status bar. ``visibility_changed`` follows show and hide, minimising
    excepted.
    """

    visibility_changed = Signal(bool)

    def __init__(self, parent: QWidget, widget, binder: TextBinder, *, settings: QSettings, key: str,
                 title_key: str | None = None, subtitle_key: str | None = None,
                 size: tuple[int, int] = (1060, 820)) -> None:
        super().__init__(parent)
        self.widget = widget
        self.key = key
        self._settings = settings
        self.setCentralWidget(widget)
        binder.bind(self.setWindowTitle, title_key or widget.title_key)
        subtitle_key = subtitle_key or getattr(widget, "subtitle_key", None)
        if subtitle_key:
            subtitle = QLabel()
            subtitle.setObjectName("appSubtitle")
            binder.bind(subtitle.setText, subtitle_key)
            self.statusBar().addWidget(subtitle, 1)
        self.resize(*size)
        geometry = settings.value(self._geometry_key)
        self.restored_geometry = bool(geometry) and self.restoreGeometry(geometry)

    @property
    def _geometry_key(self) -> str:
        return f"tools/{self.key}/geometry"

    def save_geometry(self) -> None:
        self._settings.setValue(self._geometry_key, self.saveGeometry())

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not event.spontaneous():
            self.visibility_changed.emit(True)

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        if not event.spontaneous():
            self.visibility_changed.emit(False)

    def closeEvent(self, event) -> None:
        """Keep the widget alive: a reopened tool shows the inputs the user left behind."""
        self.save_geometry()
        event.accept()
