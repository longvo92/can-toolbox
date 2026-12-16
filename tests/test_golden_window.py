"""Golden test: one log opened in the real window (trace, statistics, catalog, info, graph, export).

Recorded before the measurement refactor; the window must show the same after it. The Logs panel is
not pinned: phase 3 changes its columns on purpose.
"""

from __future__ import annotations

import dataclasses
import hashlib

import pytest

from tests.golden_support import check_golden, reread_digest
from tests.test_logview_window import (  # noqa: F401  (fixtures and helpers)
    _load,
    app,
    legacy,
    log_files,
    wait_until,
    window,
)

pytestmark = pytest.mark.gui


@pytest.fixture
def settings(tmp_path):
    """The golden trace pins 6-digit times, recorded before the default became 3: keep them by choosing 6."""
    from PySide6.QtCore import QSettings

    from can_toolbox.ui.settings_dialog import TIME_DIGITS_KEY

    store = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    store.setValue(TIME_DIGITS_KEY, 6)
    return store


def _trace_cells(viewer) -> list[list[str]]:
    model = viewer.model
    return [[model.data(model.index(row, column)) for column in range(8)] for row in range(model.rowCount())]


def _set_mode(viewer, mode: str) -> None:
    viewer.filters.mode_input.setCurrentIndex(viewer.filters.mode_input.findData(mode))
    assert viewer.filters.mode() == mode


def test_single_log_window_golden(window, log_files, tmp_path):  # noqa: F811
    from can_toolbox.canlog.export import ExportJob, ExportRequest
    from can_toolbox.canlog.refs import SignalRef

    _load(window, log_files[0])
    data = {"trace-fixed": _trace_cells(window)}
    _set_mode(window, "chronological")
    data["trace-chronological"] = _trace_cells(window)
    _set_mode(window, "fixed")

    data["statistics"] = [dataclasses.astuple(stat) for stat in window.view.statistics()]
    data["catalog"] = [dataclasses.astuple(entry) for entry in window.source.catalog()]
    info = [line.replace(str(tmp_path), "<tmp>").replace("\\", "/") for line in window.info.toPlainText().splitlines()
            if not line.startswith("Start:")]
    data["info"] = info
    data["x_range"] = window.graph.x_range()
    data["cursor_time"] = list(window.graph.cursor_time)

    window.plot_signal(SignalRef(1, 0x100, "Engine", "Rpm"))
    series = window.logs.active.series[SignalRef(1, 0x100, "Engine", "Rpm")]
    data["series"] = {"time": series.time, "values": series.values}
    data["summary"] = window._loaded_summary

    folder = tmp_path / "out"
    job = ExportJob(request=ExportRequest(), formats=("blf", "csv"), folder=folder, base_name="cut")
    window.start_export(job)
    wait_until(lambda: "Exported" in window.status_label.text())
    data["export"] = {"frames": window.last_export.frames, "blf": reread_digest(folder / "cut.blf"),
                      "csv": hashlib.sha256((folder / "cut.csv").read_bytes()).hexdigest()}
    check_golden("window-single", data)
