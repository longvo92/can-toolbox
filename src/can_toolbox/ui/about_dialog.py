"""Help → About: the app's name, version and links, and the runtime it runs on, in a window that fits them."""

from __future__ import annotations

import platform
from importlib import metadata

from PySide6.QtCore import QSize, Qt, qVersion
from PySide6.QtGui import QGuiApplication, QIcon
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from can_toolbox import __version__
from can_toolbox.i18n import translate
from can_toolbox.ui.widgets import dialog_buttons

ABOUT_WIDTH = 480
ICON_SIZE = 64


def runtime_lines() -> list[str]:
    """What a bug report needs: the app, Python, the Qt binding and Qt, and the operating system.

    Read from ``importlib.metadata`` and ``platform``: nothing of the engine stack is imported.
    """
    try:
        binding = metadata.version("PySide6")
    except metadata.PackageNotFoundError:
        binding = "?"
    return [
        f"CAN Toolbox {__version__}",
        f"Python {platform.python_version()}",
        f"PySide6 {binding} · Qt {qVersion()}",
        platform.platform(),
    ]


def build_about_dialog(parent: QWidget | None, viewer: QTextBrowser, language: str, icon: QIcon | None = None
                       ) -> QDialog:
    """The About dialog around ``viewer`` (the rendered about text): icon, text, runtime lines, Copy and Close."""
    dialog = QDialog(parent)
    dialog.setWindowTitle(translate(language, "About"))
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(20, 20, 20, 16)
    layout.setSpacing(12)

    top = QHBoxLayout()
    top.setSpacing(16)
    logo = QLabel()
    logo.setFixedSize(ICON_SIZE, ICON_SIZE)
    if icon is not None and not icon.isNull():
        logo.setPixmap(icon.pixmap(QSize(ICON_SIZE, ICON_SIZE)))
    top.addWidget(logo, 0, Qt.AlignmentFlag.AlignTop)
    viewer.setFrameShape(QTextBrowser.Shape.NoFrame)
    viewer.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    viewer.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    viewer.setStyleSheet("QTextBrowser { background: transparent; border: none; padding: 0; }")
    text_width = ABOUT_WIDTH - 40 - ICON_SIZE - 16
    viewer.document().setDocumentMargin(0)
    viewer.document().setTextWidth(text_width)
    viewer.setFixedSize(text_width, int(viewer.document().size().height()) + 8)
    top.addWidget(viewer, 1)
    layout.addLayout(top)

    runtime = "\n".join(runtime_lines())
    label = QLabel(runtime)
    label.setObjectName("hintLabel")
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    layout.addWidget(label)

    buttons = dialog_buttons(language, QDialogButtonBox.StandardButton.Close)
    copy = QPushButton(translate(language, "Copy Runtime Info"))
    copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(runtime))
    buttons.addButton(copy, QDialogButtonBox.ButtonRole.ActionRole)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    dialog.setFixedWidth(ABOUT_WIDTH)
    dialog.adjustSize()
    return dialog
