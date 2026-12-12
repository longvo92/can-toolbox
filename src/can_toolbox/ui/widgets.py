from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QComboBox,
    QDialogButtonBox,
    QGridLayout,
    QGroupBox,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QTableView,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from can_toolbox.i18n import translate
from can_toolbox.ui import theme as app_theme


def compact_rows(table: QTableView) -> None:
    """Give a table the trace's row height, the one row height of every table and list."""
    header = table.verticalHeader()
    header.setMinimumSectionSize(1)
    header.setDefaultSectionSize(app_theme.row_height())


class MeasureButton(QToolButton):
    """The toolbar's main action, filled: Start, or Stop while a measurement runs.

    It always shows its text. The icon is tinted like the text on the fill; the menu keeps the action's own icon.
    """

    def __init__(self, stop_action: QAction, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._stop = stop_action
        self.setObjectName("measureButton")
        self.setProperty("measuring", False)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)

    def setDefaultAction(self, action: QAction) -> None:
        super().setDefaultAction(action)
        self._dress()

    def actionEvent(self, event) -> None:
        super().actionEvent(event)  # copies the action's icon onto the button
        self._dress()

    def _dress(self) -> None:
        action = self.defaultAction()
        if action is None:
            return
        measuring = action == self._stop
        if self.property("measuring") != measuring:
            self.setProperty("measuring", measuring)
            self.style().unpolish(self)
            self.style().polish(self)
        name = action.property("iconName")
        if name:
            theme = app_theme.current_theme()
            color = (theme.disabled_text if not action.isEnabled()
                     else theme.error_text if measuring else theme.accent_text)
            self.setIcon(app_theme.icon(str(name), color=color))


def regex_toggle(binder: "TextBinder") -> QPushButton:
    """The ``.*`` button that switches a search or filter field to regular-expression syntax."""
    button = QPushButton(".*")
    button.setObjectName("compactButton")
    button.setCheckable(True)
    button.setFixedWidth(30)
    binder.bind(button.setToolTip, "Regular expression")
    binder.bind(button.setAccessibleName, "Regular expression")
    return button


def mark_invalid(field: QWidget, message: str | None) -> None:
    """Outline ``field`` in the error colour and show ``message`` as its tooltip; ``None`` clears it."""
    was_invalid = field.property("invalid") is True
    if message is None and not was_invalid:
        return
    if message is not None and not was_invalid:
        field.setProperty("normalToolTip", field.toolTip())
    field.setProperty("invalid", message is not None)
    field.setToolTip(message if message is not None else str(field.property("normalToolTip") or ""))
    field.style().unpolish(field)
    field.style().polish(field)


class TextBinder:
    """Remember which widget text comes from which translation key.

    Each binding is applied immediately and replayed by :meth:`set_language`,
    so a whole tab can be retranslated without being rebuilt.
    """

    def __init__(self, language: str = "en") -> None:
        self.language = language
        self._bindings: list[tuple[Callable[[str], object], str]] = []

    def tr(self, key: str, **parameters: object) -> str:
        return translate(self.language, key, **parameters)

    def bind(self, setter: Callable[[str], object], key: str) -> None:
        self._bindings.append((setter, key))
        setter(self.tr(key))

    def widget(self, widget_type, key: str):
        widget = widget_type()
        self.bind(widget.setText, key)
        return widget

    def set_language(self, language: str) -> None:
        self.language = language
        alive = []
        for setter, key in self._bindings:
            try:
                setter(self.tr(key))
            except RuntimeError:  # the widget was deleted (a closed Graphics tab): forget its binding
                continue
            alive.append((setter, key))
        self._bindings = alive


def section(binder: TextBinder, key: str) -> tuple[QGroupBox, QGridLayout]:
    """Return a titled card and the grid that holds its rows."""
    card = QGroupBox()
    card.setObjectName("sectionCard")
    binder.bind(card.setAccessibleName, key)
    layout = QVBoxLayout(card)
    layout.setContentsMargins(14, 12, 14, 14)
    layout.setSpacing(12)
    title = binder.widget(QLabel, key)
    title.setObjectName("sectionTitle")
    layout.addWidget(title)
    form = QGridLayout()
    form.setHorizontalSpacing(8)
    form.setVerticalSpacing(8)
    form.setColumnStretch(1, 1)
    layout.addLayout(form)
    return card, form


def scrollable(content: QWidget) -> QScrollArea:
    """Keep the workspace scrollable and give its backing surfaces the app background."""
    scroll = QScrollArea()
    scroll.setObjectName("workspaceScroll")
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QScrollArea.Shape.NoFrame)
    scroll.viewport().setObjectName("workspaceViewport")
    content.setObjectName("workspaceContent")
    scroll.setWidget(content)
    return scroll


def dialog_buttons(language: str, *buttons: QDialogButtonBox.StandardButton) -> QDialogButtonBox:
    labels = {
        QDialogButtonBox.StandardButton.Save: "Save",
        QDialogButtonBox.StandardButton.Cancel: "Cancel",
        QDialogButtonBox.StandardButton.Close: "Close",
    }
    box = QDialogButtonBox()
    for button in buttons:
        box.addButton(button).setText(translate(language, labels[button]))
    return box


def add_menu_heading(menu, text: str = ""):
    """A greyed, unselectable entry that names the group of entries below it, after a separator when the menu
    already has entries. Not ``QMenu.addSection``: the app's menu style draws a section as a bare line, so its
    text never shows. Returns the action, for a caller that retranslates its text."""
    if menu.actions():
        menu.addSeparator()
    action = menu.addAction(text)
    action.setEnabled(False)
    action.setProperty("heading", True)  # the command palette puts it in the path instead of listing it
    return action


class NoWheelComboBox(QComboBox):
    """QComboBox that ignores wheel events.

    Used inside tables: scrolling the table must not silently change a
    selection, and the ignored event lets the table scroll instead.
    """

    def wheelEvent(self, event) -> None:
        event.ignore()


class DropLineEdit(QLineEdit):
    """Path field that accepts dropped files and folders of the configured kinds."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.setAcceptDrops(True)
        self._directories = True
        self._suffixes: tuple[str, ...] = ()
        self._placeholder_key = ""
        self.set_files_mode(False)
        # Without this the field demands room for the placeholder, which pushes
        # a horizontal scrollbar onto every layout it sits in.
        self.setMinimumWidth(160)

    def set_accepts(
        self,
        *,
        directories: bool = False,
        suffixes: tuple[str, ...] = (),
        placeholder_key: str = "",
        language: str = "en",
    ) -> None:
        """Accept folders and/or files with ``suffixes`` (lowercase, with dot)."""
        self._directories = directories
        self._suffixes = tuple(suffix.lower() for suffix in suffixes)
        self._placeholder_key = placeholder_key
        self.set_language(language)

    def set_language(self, language: str) -> None:
        self.setPlaceholderText(translate(language, self._placeholder_key) if self._placeholder_key else "")

    def set_files_mode(self, enabled: bool, language: str = "en") -> None:
        """DBC baseline input: one ``.dbc`` file, or a baseline folder."""
        if enabled:
            self.set_accepts(suffixes=(".dbc",), placeholder_key="Browse or drag & drop a DBC file here",
                             language=language)
        else:
            self.set_accepts(directories=True, placeholder_key="Browse or drag & drop a folder here",
                             language=language)

    def _accepts_path(self, path: Path) -> bool:
        if path.is_dir():
            return self._directories
        return path.is_file() and path.suffix.lower() in self._suffixes

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            url = event.mimeData().urls()[0]
            if self._accepts_path(Path(url.toLocalFile())):
                event.acceptProposedAction()
                return
        event.ignore()

    def dropEvent(self, event) -> None:
        if not event.mimeData().hasUrls():
            event.ignore()
            return
        path = Path(event.mimeData().urls()[0].toLocalFile())
        if self._accepts_path(path):
            self.setText(str(path))
            event.acceptProposedAction()
        else:
            event.ignore()
