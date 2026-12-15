"""Help → About: a compact dialog with the version, the runtime and a way to copy it."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QTextBrowser  # noqa: E402

from can_toolbox import __version__  # noqa: E402
from can_toolbox.app_paths import resource_path  # noqa: E402
from can_toolbox.ui.about_dialog import build_about_dialog, runtime_lines  # noqa: E402

pytestmark = pytest.mark.gui


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _viewer(language: str) -> QTextBrowser:
    name = "about_vi.md" if language == "vi" else "about.md"
    viewer = QTextBrowser()
    viewer.setMarkdown(resource_path(f"help/{name}").read_text(encoding="utf-8").replace("{version}", __version__))
    return viewer


@pytest.mark.parametrize("language", ["en", "vi"])
def test_the_dialog_fits_its_content_and_names_the_version_and_python(app, language):
    dialog = build_about_dialog(None, _viewer(language), language)
    size = dialog.sizeHint()
    assert size.width() <= 520 and size.height() <= 420, size
    assert not dialog.findChildren(QTextBrowser)[0].verticalScrollBar().isVisible()
    runtime = next(label for label in dialog.findChildren(QLabel) if label.objectName() == "hintLabel").text()
    assert __version__ in runtime and "Python 3." in runtime and "PySide6" in runtime and "Qt " in runtime
    assert runtime.splitlines() == runtime_lines()
    copy = next(button for button in dialog.findChildren(QPushButton) if button.text() in ("Copy Runtime Info",
                                                                                          "Sao chép thông tin phiên bản"))
    copy.click()
    assert QApplication.clipboard().text() == runtime
    dialog.deleteLater()


def test_the_about_text_is_short_and_links_the_project():
    for name in ("about.md", "about_vi.md"):
        text = resource_path(f"help/{name}").read_text(encoding="utf-8")
        assert "{version}" in text and "github.com/longvo92/can-toolbox" in text
        assert len(text.split()) < 70, name


def test_building_it_imports_none_of_the_engine_stack():
    code = (
        "import sys\n"
        "from PySide6.QtWidgets import QApplication, QTextBrowser\n"
        "app = QApplication([])\n"
        "from can_toolbox.ui.about_dialog import build_about_dialog\n"
        "build_about_dialog(None, QTextBrowser(), 'en')\n"
        "heavy = ('numba', 'cantools', 'can', 'asammdf', 'scipy')\n"
        "print(','.join(name for name in heavy if name in sys.modules))\n"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120,
                            env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)})
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == ""
