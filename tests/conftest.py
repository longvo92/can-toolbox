"""Fixtures for the BLF -> MAT engine tests (synthesized DBC, Excel template, config, BLF)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

# The window does not compile the log kernels in the background unless a test asks for it.
os.environ.setdefault("CAN_TOOLBOX_WARM_UP", "0")
# Closing a window never asks to save its workspace, or a test would wait for an answer.
os.environ.setdefault("CAN_TOOLBOX_SAVE_PROMPT", "0")
os.environ.setdefault("CAN_TOOLBOX_MISSING_PROMPT", "0")



def _main_windows() -> dict:
    """The application windows alive right now, by C++ address; empty while no test has started Qt."""
    if "PySide6.QtWidgets" not in sys.modules:
        return {}
    import shiboken6
    from PySide6.QtWidgets import QApplication, QMainWindow

    if not isinstance(QApplication.instance(), QApplication):
        return {}
    return {shiboken6.getCppPointer(widget)[0]: widget
            for widget in QApplication.topLevelWidgets() if isinstance(widget, QMainWindow)}


@pytest.fixture(autouse=True)
def _flush_deleted_widgets():
    """Destroy the windows a test leaves behind and the widgets it handed to ``deleteLater``.

    Tests run without an event loop, a closed window stays alive through its own signal connections, and every
    later window and theme change walks all of them: the suite gets quadratically slower. Windows that existed
    before the test (module fixtures) are theirs and stay. Engine tests never import Qt, so nothing is imported
    here for them.
    """
    before = set(_main_windows())
    yield
    if "PySide6.QtWidgets" not in sys.modules:
        return
    from PySide6.QtCore import QCoreApplication, QEvent

    for address, window in _main_windows().items():
        if address not in before:
            if hasattr(window, "stop_workers"):
                window.stop_workers()  # never destroy a window under a running thread
            window.hide()
            window.deleteLater()
    if QCoreApplication.instance() is not None:
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


_DEFINITIONS_YAML = """version: 3
interfaces:
  - name: BSW_CanInp
    side: input
    elements:
      - element: Speed
        dtype: single
        can_signal: SpeedCAN
        formula: "/10"
        value_map: {10: 20, 30: 40}
      - element: Enable
        dtype: boolean
        constant: true
  - name: BSW_CanOut
    side: output
    elements:
      - element: Request
        dtype: uint8
        can_signal: RequestCAN
"""


@pytest.fixture
def sample(tmp_path: Path) -> dict[str, object]:
    """A DBC folder, a log with two frames of its message and a definitions file for both sides."""
    import can

    dbc = tmp_path / "dbc"
    dbc.mkdir()
    (dbc / "sample.dbc").write_text(
        'VERSION ""\nNS_ :\nBS_:\nBU_: ECU\n'
        "BO_ 256 Sample: 2 ECU\n"
        ' SG_ SpeedCAN : 0|8@1+ (1,0) [0|255] "" ECU\n'
        ' SG_ RequestCAN : 8|8@1+ (1,0) [0|255] "" ECU\n',
        encoding="ascii",
    )
    definitions = tmp_path / "definitions.yaml"
    definitions.write_text(_DEFINITIONS_YAML, encoding="utf-8")
    blf = tmp_path / "sample.blf"
    with can.BLFWriter(blf) as writer:
        writer.on_message_received(can.Message(timestamp=100.0, arbitration_id=999, is_extended_id=False, data=[0]))
        writer.on_message_received(
            can.Message(timestamp=100.5, arbitration_id=256, is_extended_id=False, data=[10, 2])
        )
        writer.on_message_received(
            can.Message(timestamp=101.0, arbitration_id=256, is_extended_id=False, data=[30, 3])
        )
    return {
        "root": tmp_path,
        "blf": blf,
        "dbc": dbc,
        "output": tmp_path / "output",
        "definitions": definitions,
    }
