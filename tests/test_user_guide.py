"""The user guides: every picture they show exists, both languages have the same pictures, and the help window
finds them."""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
HELP = ROOT / "resources" / "help"
IMAGES = HELP / "images"
GUIDES = {"en": HELP / "user_guide.md", "vi": HELP / "user_guide_vi.md"}
LINK = re.compile(r"!\[[^\]]*\]\(([^)]+)\)")
MAX_WIDTH, MAX_KB = 880, 250


def _links(language: str) -> list[str]:
    return LINK.findall(GUIDES[language].read_text(encoding="utf-8"))


@pytest.mark.parametrize("language", ["en", "vi"])
def test_every_picture_of_a_guide_exists_in_its_own_language_folder(language):
    links = _links(language)
    assert links, "the guide has no pictures"
    for link in links:
        assert link.startswith(f"images/{language}/"), link
        assert (HELP / link).is_file(), link
    assert len(links) == len(set(links)), "a picture is shown twice"


def test_both_guides_show_the_same_pictures():
    names = {language: sorted(Path(link).name for link in _links(language)) for language in GUIDES}
    assert names["en"] == names["vi"]


def test_no_picture_is_left_unreferenced_and_each_is_small_enough():
    wanted = {HELP / link for language in GUIDES for link in _links(language)}
    found = set(IMAGES.rglob("*.png"))
    assert found == wanted, sorted(str(path) for path in found ^ wanted)
    for path in found:
        assert path.stat().st_size <= MAX_KB * 1024, f"{path.name} is over {MAX_KB} KB"
        width = int.from_bytes(path.read_bytes()[16:20], "big")  # the PNG header: no GUI framework needed
        assert width <= MAX_WIDTH, f"{path.name} is wider than {MAX_WIDTH} px"


@pytest.mark.gui
@pytest.mark.parametrize("language", ["en", "vi"])
def test_the_help_window_resolves_a_picture(language):
    pytest.importorskip("PySide6.QtWidgets")
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QTextDocument
    from PySide6.QtWidgets import QApplication

    from can_toolbox.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    window = MainWindow.__new__(MainWindow)  # only markdown_viewer is needed, not a whole window
    viewer = MainWindow.markdown_viewer(window, GUIDES[language].read_text(encoding="utf-8"))
    link = _links(language)[0]
    image = viewer.document().resource(QTextDocument.ResourceType.ImageResource, QUrl(link))
    if image is None:  # QTextBrowser resolves through loadResource
        image = viewer.loadResource(QTextDocument.ResourceType.ImageResource.value, QUrl(link))
    assert image is not None and not image.isNull()
    app.processEvents()
