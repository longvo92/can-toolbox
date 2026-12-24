"""Application shell: the log viewer window plus the Tools, Settings and Help menus."""

from __future__ import annotations

from functools import partial

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QMessageBox,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from can_toolbox import __version__
from can_toolbox.app_paths import changelog_path, resource_path
from can_toolbox.i18n import LANGUAGES
from can_toolbox.release_notes import published_release_notes
from can_toolbox.ui.logview.window import LogViewerWindow
from can_toolbox.ui.settings_dialog import (
    migrate_tool_settings,
    open_settings,
    theme_mode,
)
from can_toolbox.ui.theme import configure_appearance, current_theme
from can_toolbox.ui.tool_windows import ToolWindow
from can_toolbox.ui.widgets import ask_question, dialog_buttons


def _read_resource_text(filename: str) -> str:
    return resource_path(filename).read_text(encoding="utf-8")


# Kept as a module attribute so tests can point Help → Release note at a fixture.
_changelog_path = changelog_path

# DBC Compare Tool <= 0.8.0 stored these keys unprefixed in its own namespace.
_LEGACY_KEYS = {
    "gui_language": "gui_language",
    "report_language": "report_language",
    "input_mode": "compare/input_mode",
    "last_old_folder": "compare/last_old_folder",
    "last_new_folder": "compare/last_new_folder",
    "last_report_path": "compare/last_report_path",
    "report_path_is_explicit": "compare/report_path_is_explicit",
}
_MIGRATED_KEY = "migrated_from_dbc_compare_tool"

COMPARE_TOOL = "compare"


def _legacy_settings() -> QSettings:
    return QSettings("DbcCompareTool", "DBCCompareTool")


def migrate_legacy_settings(settings: QSettings, legacy: QSettings) -> None:
    """Copy DBC Compare Tool preferences once; values already in ``settings`` win.

    The legacy store is left untouched so 0.8.0 keeps working side by side.
    """
    if settings.value(_MIGRATED_KEY, False, type=bool):
        return
    for old_key, new_key in _LEGACY_KEYS.items():
        if legacy.contains(old_key) and not settings.contains(new_key):
            settings.setValue(new_key, legacy.value(old_key))
    settings.setValue(_MIGRATED_KEY, True)
    settings.sync()


def _language_preference(settings: QSettings, key: str, choices: tuple[str, ...], default: str) -> str:
    value = settings.value(key, default, type=str)
    return value if value in choices else default


class MainWindow(LogViewerWindow):
    """The log viewer window, with DBC Compare and BLF → MAT in their own windows."""

    def __init__(self, settings: QSettings | None = None, legacy: QSettings | None = None) -> None:
        """``settings`` and ``legacy`` default to the stores of the installed app.

        Tests pass their own so a run never reads or writes the user's preferences.
        """
        store = settings if settings is not None else QSettings("CanToolbox", "CANToolbox")
        migrate_legacy_settings(store, legacy if legacy is not None else _legacy_settings())
        migrate_tool_settings(store)
        super().__init__(store, gui_language=_language_preference(store, "gui_language", LANGUAGES, "en"))
        application = QApplication.instance()
        if application is not None:
            configure_appearance(application, theme_mode(store))

    # -- shell menus ---------------------------------------------------------------

    def _build_extra_menus(self) -> None:
        self._tool_windows: dict[str, ToolWindow] = {}
        self._busy_tools: set[QWidget] = set()
        self._report_language = _language_preference(
            self._settings, "report_language", ("gui", *LANGUAGES), "gui",
        )

        self.tools_menu.addSeparator()
        self.compare_action = self.tools_menu.addAction("")
        self._binder.bind(self.compare_action.setText, "DBC Compare…")
        self.compare_action.triggered.connect(partial(self.open_tool, COMPARE_TOOL))

        self.settings_menu = self.menuBar().addMenu("")
        self._binder.bind(self.settings_menu.setTitle, "Settings")
        self.settings_action = self.settings_menu.addAction("")
        self._binder.bind(self.settings_action.setText, "Settings…")
        self.settings_action.triggered.connect(self._show_settings)

        help_menu = self.menuBar().addMenu("")
        self._binder.bind(help_menu.setTitle, "Help")
        user_guide_action = help_menu.addAction("")
        release_note_action = help_menu.addAction("")
        about_action = help_menu.addAction("")
        for action, key in ((user_guide_action, "User Guide"), (release_note_action, "Release note"),
                            (about_action, "About")):
            self._binder.bind(action.setText, key)
        user_guide_action.triggered.connect(
            lambda: self._show_help_document(
                "User Guide", "help/user_guide_vi.md" if self.gui_language == "vi" else "help/user_guide.md",
            )
        )
        release_note_action.triggered.connect(self._show_release_note)
        about_action.triggered.connect(self._show_about)
        self.busy_changed.connect(self._on_viewer_busy)

    def _update_extra_language(self) -> None:
        for window in getattr(self, "_tool_windows", {}).values():
            window.widget.set_languages(self.gui_language, self._report_language)

    # -- tool windows --------------------------------------------------------------

    def _create_tool(self, key: str) -> QWidget:
        if key != COMPARE_TOOL:
            raise KeyError(f"Unknown tool: {key}")
        from can_toolbox.ui.compare_tab import CompareTab

        return CompareTab(self._settings, gui_language=self.gui_language,
                          report_language=self._report_language)

    def tool_window(self, key: str) -> ToolWindow:
        """The window for ``key``, created (hidden) on first use."""
        window = self._tool_windows.get(key)
        if window is None:
            widget = self._create_tool(key)
            window = ToolWindow(self, widget, self._binder, settings=self._settings, key=key)
            widget.busy_changed.connect(partial(self._on_tool_busy, widget))
            self._tool_windows[key] = window
        return window

    def open_tool(self, key: str) -> ToolWindow:
        window = self.tool_window(key)
        window.show()
        window.raise_()
        window.activateWindow()
        return window

    @property
    def compare_tab(self):
        return self.tool_window(COMPARE_TOOL).widget

    def open_tools(self) -> tuple[QWidget, ...]:
        return tuple(window.widget for window in self._tool_windows.values())

    # -- busy state ----------------------------------------------------------------

    def _on_viewer_busy(self, busy: bool) -> None:
        self._on_tool_busy(self, busy)

    def _on_tool_busy(self, owner: QWidget, busy: bool) -> None:
        """Lock language changes while any tool runs; every window stays usable."""
        if busy:
            self._busy_tools.add(owner)
        else:
            self._busy_tools.discard(owner)
        idle = not self._busy_tools
        self.settings_menu.setEnabled(idle)
        self.settings_action.setEnabled(idle)

    def busy_widgets(self) -> list[QWidget]:
        running: list[QWidget] = [self] if self.has_running_task() else []
        running += [widget for widget in self.open_tools() if widget.is_busy()]
        return running

    # -- languages -----------------------------------------------------------------

    def _set_languages(self, gui_language: str, report_language: str) -> None:
        self._report_language = report_language
        self._settings.setValue("gui_language", gui_language)
        self._settings.setValue("report_language", report_language)
        self.set_gui_language(gui_language)

    def _show_settings(self) -> None:
        display = open_settings(
            self, self._binder, self._settings,
            gui_language=self.gui_language, report_language=self._report_language,
            display=self.model.display, apply=self._set_languages,
        )
        if display is not None:
            self._set_display(display)
            self.apply_graph_settings()

    # -- shutdown ------------------------------------------------------------------

    def closeEvent(self, event) -> None:
        running = self.busy_widgets()
        if running:
            reply = ask_question(
                self,
                self._tr,
                self._tr("Task Running"),
                self._tr("A task is still running. Quit anyway?"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        if not self.confirm_discard_workspace():
            event.ignore()
            return
        for widget in running:
            widget.stop_workers()
        for window in self._tool_windows.values():
            window.close()
        super().closeEvent(event)

    # -- help ----------------------------------------------------------------------

    def _show_help_document(self, title: str, filename: str) -> None:
        title = self._tr(title)
        try:
            content = _read_resource_text(filename)
        except OSError as exc:
            QMessageBox.critical(self, title, self._tr("Unable to open help file: {error}", error=exc))
            return
        self._show_markdown(title, content)

    def _show_about(self) -> None:
        from PySide6.QtGui import QIcon

        from can_toolbox.ui.about_dialog import build_about_dialog

        title = self._tr("About")
        name = "help/about_vi.md" if self.gui_language == "vi" else "help/about.md"
        try:
            content = _read_resource_text(name)
        except OSError as exc:
            QMessageBox.critical(self, title, self._tr("Unable to open help file: {error}", error=exc))
            return
        dialog = build_about_dialog(self, self.markdown_viewer(content), self.gui_language,
                                    QIcon(str(resource_path("app.ico"))))
        dialog.exec()

    def _show_release_note(self) -> None:
        title = self._tr("Release note")
        try:
            content = published_release_notes(_changelog_path().read_text(encoding="utf-8"))
        except (OSError, UnicodeError) as exc:
            QMessageBox.critical(self, title, self._tr("Unable to open the release notes: {error}", error=exc))
            return
        self._show_markdown(title, content or self._tr("No release notes available."))

    def markdown_viewer(self, content: str) -> QTextBrowser:
        """Help text in the current theme; QTextBrowser styles its document itself."""
        theme = current_theme()
        viewer = QTextBrowser()
        viewer.setOpenExternalLinks(True)
        viewer.setSearchPaths([str(resource_path("help"))])  # the guide's pictures: images/<language>/...
        viewer.document().setDefaultStyleSheet(
            f"a {{ color: {theme.link}; }}"
            f"code, pre {{ background-color: {theme.code_bg}; color: {theme.text}; }}"
            f"h1, h2, h3 {{ color: {theme.heading}; }}"
            f"table, td, th {{ border: 1px solid {theme.border}; }}"
        )
        viewer.setMarkdown(content.replace("{version}", __version__))
        return viewer

    def _show_markdown(self, title: str, content: str) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.resize(940, 720)
        layout = QVBoxLayout(dialog)
        viewer = self.markdown_viewer(content)
        buttons = dialog_buttons(self.gui_language, QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(viewer)
        layout.addWidget(buttons)
        dialog.exec()
