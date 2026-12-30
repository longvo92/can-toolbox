"""Desktop entry point."""

from __future__ import annotations

import sys

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from can_toolbox.app_paths import resource_path, stall_log_path
from can_toolbox.ui.logview.export_dialog import finish_channel_counts
from can_toolbox.ui.main_window import MainWindow
from can_toolbox.ui.theme import configure_appearance
from can_toolbox.ui.watchdog import StallWatchdog

__all__ = ["configure_appearance", "main"]


def main() -> int:
    app = QApplication(sys.argv)
    icon_path = resource_path("app.ico")
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))
    configure_appearance(app)
    window = MainWindow()
    window.show()
    watchdog = StallWatchdog(stall_log_path(), window)
    watchdog.failed.connect(lambda error: window._set_status("Cannot write the stall log: {error}", error=error))
    watchdog.start()
    try:
        return app.exec()
    finally:
        watchdog.stop()
        finish_channel_counts()


if __name__ == "__main__":
    raise SystemExit(main())
