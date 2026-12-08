# ruff: noqa: F811  (fixtures imported from test_logview_window)
"""The trace's signal condition field: errors, filtering in both modes, DBC changes and workspaces."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from tests.test_logview_window import (  # noqa: E402, F401  (fixtures)
    MainWindow,
    QSettings,
    _load,
    app,
    legacy,
    log_files,
    settings,
    wait_until,
    window,
)

pytestmark = pytest.mark.gui

TOTAL = 81  # 40 Engine frames, 40 extended frames without a DBC message, one error frame
ENGINE = 40


def _settle(window) -> None:
    wait_until(lambda: window.condition.worker is None and not window.is_busy())


def _apply(window, text: str) -> None:
    window.filters.search_input.setText(text)
    window.filters.search_input.returnPressed.emit()
    _settle(window)


def _chronological(window) -> None:
    combo = window.filters.mode_input
    combo.setCurrentIndex(combo.findData("chronological"))


def test_a_condition_that_cannot_be_read_is_marked_and_changes_nothing(window, log_files):
    _load(window, log_files[0])
    _chronological(window)
    assert window.model.rowCount() == TOTAL
    _apply(window, "Rpm > 1000")
    assert window.model.rowCount() == ENGINE

    _apply(window, "Rpm = 5")
    field = window.filters.search_input
    assert field.property("invalid") and "==" in field.toolTip() and "(at 5)" in field.toolTip()
    assert window.condition.text == "Rpm > 1000" and window.model.rowCount() == ENGINE

    _apply(window, "Nope > 1")
    assert field.property("invalid") and "Nope" in field.toolTip()
    assert window.condition.text == "Rpm > 1000" and window.model.rowCount() == ENGINE

    _apply(window, "Rpm > 1000")
    assert not field.property("invalid")


def test_a_condition_that_failed_to_evaluate_stays_reported_when_the_trace_is_filtered_again(window, log_files,
                                                                                            monkeypatch):
    from can_toolbox.canlog import condition

    _load(window, log_files[0])
    _chronological(window)

    def fail(*_args, **_kwargs):
        raise RuntimeError("out of memory")

    monkeypatch.setattr(condition, "evaluate", fail)
    _apply(window, "Rpm > 1000")
    assert "out of memory" in window.status_label.text() and window.condition.mask is None
    assert window.filters.search_input.property("invalid")

    window._apply_filter()  # any other filter change lists the trace again, with every frame
    assert window.model.rowCount() == TOTAL
    assert window.condition.status_note() == ("Signal condition not applied: {error}", {"error": "out of memory"})
    assert "out of memory" in window.status_label.text()


def test_a_condition_filters_the_chronological_and_the_fixed_trace(window, log_files):
    _load(window, log_files[0])
    _chronological(window)
    _apply(window, 'Gear == "Drive"')
    assert window.model.rowCount() == ENGINE // 2
    _apply(window, "Rpm > 5000")
    assert window.model.rowCount() == 0

    window.filters.mode_input.setCurrentIndex(window.filters.mode_input.findData("fixed"))
    _apply(window, "Rpm > 1000")
    assert window.model.rowCount() == 1  # one row for the Engine message
    _apply(window, "")
    assert window.model.rowCount() == 3  # Engine, the extended message and the error frame


def test_a_condition_combines_with_the_other_filters_and_unknown_never_passes(window, log_files):
    _load(window, log_files[0])
    _chronological(window)
    _apply(window, 'not Gear == "Drive"')
    # Frames that do not carry Gear (the extended frames, the error frame) are UNKNOWN, not "not Drive".
    assert window.model.rowCount() == ENGINE // 2
    window.filters.set_channel(99)  # a channel the log does not have: the condition and the menu both apply
    _settle(window)
    assert window.model.rowCount() == 0
    window.filters.set_channel(0)
    _settle(window)
    assert window.model.rowCount() == ENGINE // 2
    _apply(window, "")
    assert window.model.rowCount() == TOTAL


def test_clearing_the_field_shows_every_frame_again(window, log_files):
    _load(window, log_files[0])
    _chronological(window)
    _apply(window, "Rpm > 5000")
    assert window.model.rowCount() == 0
    window.filters.search_input.clear()
    _settle(window)
    assert window.condition.text == "" and window.model.rowCount() == TOTAL


def test_new_dbcs_evaluate_the_condition_again(window, log_files):
    _load(window, log_files[0])
    _chronological(window)
    _apply(window, 'Gear == "Drive"')
    assert window.model.rowCount() == ENGINE // 2
    saved = list(window.dbc_assignments)

    window.dbc_assignments = []
    window.apply_databases()
    _settle(window)
    # Without the DBC the condition cannot be bound: it is marked, the trace shows every frame, the text stays.
    assert window.filters.search_input.property("invalid")
    assert window.condition.text == 'Gear == "Drive"' and window.model.rowCount() == TOTAL

    window.dbc_assignments = saved
    window.apply_databases()
    _settle(window)
    assert not window.filters.search_input.property("invalid")
    assert window.model.rowCount() == ENGINE // 2


def test_the_condition_is_saved_in_the_workspace(app, window, legacy, log_files, tmp_path):
    from can_toolbox.canlog.workspace import load_workspace

    _load(window, log_files[0])
    _chronological(window)
    _apply(window, 'Gear == "Drive"')
    assert window.current_workspace().condition == 'Gear == "Drive"'
    window.save_workspace(tmp_path / "c.cantoolbox.json")
    assert load_workspace(tmp_path / "c.cantoolbox.json").condition == 'Gear == "Drive"'

    other = MainWindow(QSettings(str(tmp_path / "other.ini"), QSettings.Format.IniFormat), legacy=legacy)
    try:
        other.open_workspace(tmp_path / "c.cantoolbox.json")
        wait_until(lambda: other.view is not None and not other.is_busy() and other.condition.worker is None
                   and other.condition.mask is not None)
        assert other.filters.search_input.text() == 'Gear == "Drive"'
        assert other.model.rowCount() == ENGINE // 2
        other.new_workspace()
        assert other.filters.search_input.text() == "" and other.condition.text == ""
    finally:
        other.wait_for_workers()
        other.close()
        other.deleteLater()
        app.processEvents()


def test_the_status_bar_says_while_the_condition_is_not_applied(window, log_files):
    _load(window, log_files[0])
    control = window.condition
    # A condition the log on screen cannot bind stays in force, unapplied: the status says why.
    control.text = "NoSuchSignal > 1"
    control.start()
    window._apply_filter()
    assert window.status_label.text().startswith("Signal condition not applied")
    # While the evaluation runs the trace shows every frame, and the status says that instead.
    control.text, control.error, control.worker = "Rpm > 1000", "", object()
    try:
        window._apply_filter()
        assert window.status_label.text() == "Applying the signal condition…"
    finally:
        control.worker = None
    control.text = ""
    window._apply_filter()
    assert "shown" in window.status_label.text()


def test_closing_while_the_condition_is_evaluated_stops_its_thread(window, log_files):
    _load(window, log_files[0])
    window.filters.search_input.setText("Rpm > 1000")
    window.filters.search_input.returnPressed.emit()
    window.close()
    assert window.condition.worker is None or not window.condition.worker.isRunning()
    assert not any(worker.isRunning() for worker in window._retired)
