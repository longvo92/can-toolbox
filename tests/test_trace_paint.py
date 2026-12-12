"""The trace paints its own rows from one record each: same content as data(), built only when something changed."""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtCore")
from PySide6.QtCore import QEvent, QItemSelectionModel, QModelIndex, QObject, QPoint, QRect, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QRegion  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from can_toolbox.canlog.markers import Marker  # noqa: E402
from can_toolbox.canlog.reader import LogFile  # noqa: E402
from can_toolbox.canlog.table import FLAG_ERROR, FLAG_REMOTE, FrameTable  # noqa: E402
from can_toolbox.canlog.view import FrameFilter, LogView  # noqa: E402
from can_toolbox.canlog.workspace import TraceDisplay  # noqa: E402
from can_toolbox.ui import theme as app_theme  # noqa: E402
from can_toolbox.ui.logview.panels import build_trace_view  # noqa: E402
from can_toolbox.ui.logview.trace import (  # noqa: E402
    COLUMNS,
    DATA_COLUMN,
    DIFF_ROLE,
    EXPAND_ROLE,
    NAME_COLUMN,
    REFERENCE_ROLE,
    SOURCE_COLUMN,
    TraceModel,
)
from tests.test_trace_model import database, synthetic_table  # noqa: E402, F401

pytestmark = pytest.mark.gui


@pytest.fixture(scope="module")
def app():
    application = QApplication.instance() or QApplication([])
    style, palette, sheet = application.style().objectName(), application.palette(), application.styleSheet()
    app_theme.configure_appearance(application, "light")
    yield application
    application.setStyle(style)
    application.setPalette(palette)
    application.setStyleSheet(sheet)


class CountingModel(TraceModel):
    def __init__(self) -> None:
        super().__init__()
        self.records = 0
        self.calls = 0

    def row_record(self, row):
        self.records += 1
        return super().row_record(row)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        self.calls += 1
        return super().data(index, role)


def rich_view(database, count: int = 40) -> LogView:  # noqa: F811
    """Frames with signals, one unknown ID, one error frame and one remote frame."""
    table = synthetic_table(count, ids=(0x100, 0x101, 0x200))
    flags = table.flags.copy()
    flags[4], flags[7] = FLAG_ERROR, flags[7] | FLAG_REMOTE
    table = FrameTable(table.time_ns, table.arbitration_id, table.channel, table.dlc, flags, table.offsets,
                       table.payload, table.start_time)
    view = LogView(LogFile(Path("synthetic.blf"), table, "BLF"), database)
    view.apply(FrameFilter())
    return view


def assert_record_is_data(model: TraceModel, row: int) -> None:
    record = model.row_record(row)
    for column in range(len(COLUMNS)):
        index = model.index(row, column)
        assert record.texts[column] == (model.data(index) or ""), (row, column)
        assert record.color == model.data(index, Qt.ItemDataRole.ForegroundRole), (row, column)
        assert (column in record.mono) == (model.data(index, Qt.ItemDataRole.FontRole) is not None), (row, column)
    assert record.background == model.data(model.index(row, 0), Qt.ItemDataRole.BackgroundRole), row
    assert record.expanded == model.data(model.index(row, 0), EXPAND_ROLE), row
    assert record.reference == bool(model.data(model.index(row, 0), REFERENCE_ROLE)), row
    assert record.changed == model.data(model.index(row, DATA_COLUMN), DIFF_ROLE), row


def test_the_record_says_what_data_says_for_every_kind_of_row(app, database):  # noqa: F811
    view = rich_view(database)
    model = TraceModel()
    marker = Marker(1, 5_500_000, "Start", comment="two\nlines", source=0)
    model.set_rows(view, view.rows, markers=[marker])
    model.source_names = ["synthetic.blf"]
    for position in (0, 1):
        model.expand(position)
    model.set_reference(int(view.rows[0]))
    for display in (TraceDisplay(), TraceDisplay(id_hex=False, data_hex=False, symbolic=False)):
        model.set_display(display)
        for row in range(model.rowCount()):
            assert_record_is_data(model, row)
    assert any(model.row_record(row).changed for row in range(model.rowCount()))  # the control: changed bytes exist
    # Fixed position: frames after the cursor are not there yet and are greyed.
    present = np.ones(len(view.rows), np.bool_)
    present[3:] = False
    model.set_rows(view, view.rows, present)
    for row in range(model.rowCount()):
        assert_record_is_data(model, row)
    assert model.row_record(3).texts[0] == ""


def shown(app, model, height: int = 300):
    trace = build_trace_view(model)
    trace.resize(900, height)
    trace.show()
    app.processEvents()
    return trace


def close(app, trace) -> None:
    trace.close()
    trace.deleteLater()
    app.processEvents()


def test_a_repaint_with_nothing_changed_builds_nothing_and_a_scrolled_row_builds_one(app, database):  # noqa: F811
    view = rich_view(database, 500)
    model = CountingModel()
    model.set_rows(view, view.rows)
    trace = shown(app, model)
    trace.viewport().repaint()
    app.processEvents()
    model.records = model.calls = 0
    trace.viewport().repaint()
    assert (model.records, model.calls) == (0, 0)

    trace.verticalScrollBar().setValue(trace.verticalScrollBar().value() + 1)
    app.processEvents()
    trace.viewport().repaint()
    assert model.records == 1

    # Positive control: a row that changed is built again and looks different.
    before = trace.viewport().grab().toImage()
    top = trace.rowAt(2)
    model.records = 0
    model.set_reference(int(view.rows[top + 3]))
    app.processEvents()
    trace.viewport().repaint()
    assert model.records > 0
    assert trace.viewport().grab().toImage() != before
    close(app, trace)


def test_the_cache_holds_at_most_two_screens_of_rows(app, database):  # noqa: F811
    view = rich_view(database, 500)
    model = CountingModel()
    model.set_rows(view, view.rows)
    trace = shown(app, model)
    screen = trace.viewport().height() // trace.rowHeight(0) + 2
    for step in range(0, 200, 7):
        trace.verticalScrollBar().setValue(step)
        app.processEvents()
        trace.viewport().repaint()
        assert len(trace._records) <= 2 * screen
    close(app, trace)


def pixels(trace) -> QImage:
    return trace.viewport().grab().toImage()


def row_colors(trace, image: QImage, row: int, column: int = NAME_COLUMN) -> set[str]:
    """Every colour painted in a cell."""
    x = trace.columnViewportPosition(column)
    top = trace.rowViewportPosition(row)
    ratio = image.devicePixelRatio()
    return {image.pixelColor(int(px * ratio), int(py * ratio)).name()
            for px in range(x, min(x + trace.columnWidth(column), trace.viewport().width()))
            for py in range(top, top + trace.rowHeight(row))}


def test_the_states_are_drawn(app, database):  # noqa: F811
    view = rich_view(database)
    model = TraceModel()
    marker = Marker(1, 2_500_000, "Start")
    model.set_rows(view, view.rows, markers=[marker])
    model.expand(0)
    model.set_reference(int(view.rows[3]))
    trace = shown(app, model)
    theme = app_theme.current_theme()

    image = pixels(trace)
    marker_row = next(row for row in range(model.rowCount()) if model.marker_at(model.index(row, 0)))
    assert theme.marker_row in row_colors(trace, image, marker_row)
    assert theme.alternate in row_colors(trace, image, 1)  # alternating rows
    changed = next(row for row in range(model.rowCount()) if model.data(model.index(row, DATA_COLUMN), DIFF_ROLE))
    assert theme.diff_bg in row_colors(trace, image, changed, DATA_COLUMN)

    trace.selectRow(2)
    app.processEvents()
    assert theme.accent_soft in row_colors(trace, pixels(trace), 2)
    trace.setFocus()
    trace.activateWindow()
    app.processEvents()
    if trace.hasFocus():
        assert theme.accent in row_colors(trace, pixels(trace), 2, 0)

    # A hidden column is not drawn and a moved one is drawn where it went.
    trace.setColumnHidden(SOURCE_COLUMN, False)
    trace.horizontalHeader().moveSection(NAME_COLUMN, 0)
    app.processEvents()
    assert trace.columnViewportPosition(NAME_COLUMN) == 0
    assert QColor(theme.text).name() in row_colors(trace, pixels(trace), 0, NAME_COLUMN)
    close(app, trace)


def test_a_change_of_theme_drops_what_was_built(app, database):  # noqa: F811
    view = rich_view(database)
    model = CountingModel()
    model.set_rows(view, view.rows)
    trace = shown(app, model)
    trace.viewport().repaint()
    model.records = 0
    try:
        app_theme.configure_appearance(app, "dark")
        app.processEvents()
        trace.viewport().repaint()
        assert model.records > 0
        dark = trace.viewport().grab().toImage().pixelColor(QPoint(trace.viewport().width() - 2, 2)).lightness()
        assert dark < 100
    finally:
        app_theme.configure_appearance(app, "light")
        close(app, trace)


def test_the_model_has_no_import_in_what_runs_per_cell():
    import inspect

    for name in ("data", "row_record", "_frame_text", "_frame_color", "_signal_data", "_marker_data", "_id_text",
                 "_data_text", "_changed_bytes", "_codec", "_decode"):
        source = inspect.getsource(getattr(TraceModel, name))
        assert "import " not in source.replace("important", ""), name
    assert QModelIndex  # the module imports Qt once, at the top


class _Painted(QObject):
    """The region of every repaint of a widget."""

    def __init__(self) -> None:
        super().__init__()
        self.region = QRegion()

    def eventFilter(self, _watched, event) -> bool:
        if event.type() == QEvent.Type.Paint:
            self.region = self.region.united(event.region())
        return False


def test_moving_the_current_row_repaints_both_rows_across(app, database):  # noqa: F811
    view = rich_view(database)
    model = CountingModel()
    model.set_rows(view, view.rows)
    trace = shown(app, model)
    trace.setCurrentIndex(model.index(1, 0))
    app.processEvents()
    painted = _Painted()
    trace.viewport().installEventFilter(painted)
    trace.selectionModel().setCurrentIndex(model.index(5, 0), QItemSelectionModel.SelectionFlag.NoUpdate)
    app.processEvents()
    for row in (1, 5):
        across = QRect(0, trace.rowViewportPosition(row), trace.viewport().width(), trace.rowHeight(row))
        assert QRegion(across).subtracted(painted.region).isEmpty(), row
    trace.viewport().removeEventFilter(painted)
    close(app, trace)
