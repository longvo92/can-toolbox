# ruff: noqa: F811  (fixtures imported from test_logview_window)
"""The trace's one search field: kinds, Filter on/off, the Filters menu and the View actions."""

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


def _chronological(window) -> None:
    combo = window.filters.mode_input
    combo.setCurrentIndex(combo.findData("chronological"))


def _settle(window) -> None:
    wait_until(lambda: window.condition.worker is None and not window.is_busy())


def test_the_bar_has_one_search_field_and_no_expand_buttons(window):
    bar = window.filters
    assert bar.search_input is not None
    for name in ("filter_input", "condition_input", "find_input", "expand_button", "collapse_button"):
        assert not hasattr(bar, name)
    assert window.expand_all_action in window.view_menu.actions()
    assert window.collapse_all_action in window.view_menu.actions()


def test_the_kind_label_follows_what_is_typed(window):
    bar = window.filters
    assert bar.kind() == "none" and bar.kind_label.isHidden()
    bar.search_input.setText("100, Engine")
    assert bar.kind() == "frames" and bar.kind_label.text() == "ID" and not bar.kind_label.isHidden()
    bar.search_input.setText("Rpm > 1000")
    assert bar.kind() == "condition" and bar.kind_label.text() == "ƒ"
    bar.regex_button.setChecked(True)
    assert bar.kind() == "frames"


def test_filter_on_applies_the_text_as_a_frame_filter_or_a_condition(window, log_files):
    _load(window, log_files[0])
    _chronological(window)
    total = window.model.rowCount()
    window.filters.set_search("100")
    _settle(window)
    assert 0 < window.model.rowCount() < total
    window.filters.set_search("Rpm > 100000")
    _settle(window)
    assert window.model.rowCount() == 0 and window.condition.text == "Rpm > 100000"
    window.filters.set_search("")
    _settle(window)
    assert window.model.rowCount() == total and window.condition.text == ""


def test_filter_off_steps_through_matches_for_both_kinds(window, log_files):
    _load(window, log_files[0])
    _chronological(window)
    total = window.model.rowCount()
    bar = window.filters
    bar.filter_button.setChecked(False)
    bar.search_input.setText("100")
    bar.search_input.returnPressed.emit()  # Enter finds the next match instead of filtering
    assert window.model.rowCount() == total
    first = window.trace.currentIndex().row()
    bar.find_next_button.click()
    assert window.trace.currentIndex().row() > first
    bar.find_prev_button.click()
    assert window.trace.currentIndex().row() == first

    bar.search_input.setText("Rpm >= 0")
    bar.find_next_button.click()
    assert window.trace.currentIndex().isValid() and window.model.rowCount() == total
    bar.search_input.setText("Rpm > 100000")
    bar.find_next_button.click()
    assert "No frame matches" in window.status_label.text()
    bar.search_input.setText("Rpm >")
    bar.find_next_button.click()
    assert "Cannot search" in window.status_label.text()


def test_the_filters_menu_sets_and_counts_the_filters(window, log_files):
    _load(window, log_files[0])
    bar = window.filters
    assert bar.filters_button.text() == "Show" and not bar.filters_button.property("active")
    bar.set_direction("rx")
    bar.set_errors(False)
    assert bar.filters_button.text() == "Show (2)" and bar.filters_button.property("active")
    assert bar.current_filter().direction == "rx" and not bar.current_filter().include_errors
    bar.errors_action.setChecked(True)
    assert bar.errors() and bar.filters_button.text() == "Show (1)"
    bar.set_direction("all")
    assert bar.filters_button.text() == "Show"


def test_the_search_and_filters_round_trip_through_a_workspace(window, log_files, tmp_path):
    _load(window, log_files[0])
    window.filters.set_search("100")
    window.filters.set_direction("rx")
    path = tmp_path / "s.cantoolbox.json"
    assert window.save_workspace(path)
    saved = window.current_workspace()
    assert saved.filter == "100" and saved.condition == "" and saved.direction == "rx"

    window.filters.set_search("Rpm > 1")
    _settle(window)
    saved = window.current_workspace()
    assert saved.filter == "" and saved.condition == "Rpm > 1"


def test_a_workspace_with_both_a_filter_and_a_condition_keeps_the_condition(window, log_files):
    import dataclasses

    _load(window, log_files[0])
    both = dataclasses.replace(window.current_workspace(), filter="100", condition="Rpm > 1")
    window.workspace_control.restore_view_settings(both)
    assert window.filters.search() == "Rpm > 1" and window.filters.kind() == "condition"
    assert any('Workspace trace filter "100" not applied' in note for note in window._session_notes)


def test_find_actions_and_shortcuts(app, window, log_files):
    _load(window, log_files[0])  # the search field takes the focus once a log enables it
    assert window.find_action.shortcut().toString() == "Ctrl+F"
    assert window.find_next_action.shortcut().toString() == "F3"
    assert window.find_previous_action.shortcut().toString() == "Shift+F3"
    window.trace_dock.close()
    window.find_action.trigger()
    app.processEvents()
    # Find shows the Trace panel and puts the search field in focus.
    assert not window.trace_dock.isHidden()
    assert window.trace_dock.focusWidget() is window.filters.search_input
    # The menus' keys work in a floating Trace panel too.
    assert window.find_action in window.trace_dock.actions()
    assert window.find_next_action in window.trace_dock.actions()
    window.trace_dock.setFloating(True)
    window.find_next_action.trigger()  # the same actions: nothing is ambiguous


def test_a_typed_but_not_entered_text_does_not_join_the_applied_condition(window, log_files):
    _load(window, log_files[0])
    _chronological(window)
    window.filters.set_search("Rpm > 100000")
    _settle(window)
    window.filters.search_input.setText("100")  # typed, Enter not pressed
    window.filters.set_direction("rx")
    _settle(window)
    applied = window.filters.current_filter()
    assert not applied.query and window.condition.text == "Rpm > 100000"
    window.filters.search_input.returnPressed.emit()
    _settle(window)
    assert window.filters.current_filter().query and window.condition.text == ""


def test_an_old_workspace_with_a_condition_and_the_regex_toggle_still_applies_the_condition(window, log_files):
    import dataclasses

    _load(window, log_files[0])
    old = dataclasses.replace(window.current_workspace(), filter="", condition="Rpm >= 0", filter_regex=True)
    window.workspace_control.restore_view_settings(old)
    _settle(window)
    assert window.filters.kind() == "condition" and not window.filters.regex_button.isChecked()
    assert window.condition.text == "Rpm >= 0" and not window.filters.current_filter().query
