# ruff: noqa: F811  (fixtures imported from test_logview_window)
"""The trace's search field as a code editor's find bar: Match case, Whole word, Regular expression and signal names."""

from __future__ import annotations

import json

import pytest

pytest.importorskip("PySide6")

from can_toolbox.canlog.workspace import Workspace, load_workspace, save_workspace  # noqa: E402
from can_toolbox.ui.logview.find_field import FindField  # noqa: E402
from tests.test_logview_window import (  # noqa: E402, F401  (fixtures)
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


def _shown(window, text, **toggles) -> int:
    """How many rows the trace lists after the search ``text`` with the toggles set (by attribute name)."""
    bar = window.filters
    for name in ("case_button", "word_button", "regex_button"):
        getattr(bar, name).setChecked(toggles.get(name, False))
    bar.set_search(text)
    _settle(window)
    return window.model.rowCount()


@pytest.fixture
def loaded(window, log_files):
    _load(window, log_files[0])
    _chronological(window)
    window.filters.set_search("")
    _settle(window)
    return window


def test_the_search_field_is_a_find_bar_with_three_toggles_inside_it(window):
    bar = window.filters
    field = bar.search_input
    assert isinstance(field, FindField)
    assert bar.regex_button is field.regex_button and bar.case_button is field.match_case_button
    assert bar.word_button is field.whole_word_button
    assert all(button.isCheckable() for button in (bar.case_button, bar.word_button, bar.regex_button))
    assert "signal" in field.placeholderText()
    assert field.textMargins().right() >= 4 * 22  # the clear button and the three toggles


def test_the_clear_button_shows_only_while_there_is_text_and_empties_the_field(window):
    field = window.filters.search_input
    window.show()
    window.filters.set_controls_enabled(True)  # the bar is off until a log is open
    assert field.clear_button.isHidden()
    field.setText("Engine")
    assert not field.clear_button.isHidden()
    field.clear_button.click()
    assert field.text() == "" and field.clear_button.isHidden()


def test_a_signal_name_filters_the_frames_of_its_message(loaded):
    everything = loaded.model.rowCount()
    engine = _shown(loaded, "Engine")
    assert 0 < engine < everything
    assert _shown(loaded, "Rpm") == engine  # a signal of Engine
    assert _shown(loaded, "gear") == engine
    assert _shown(loaded, "nothing_like_this") == 0
    assert _shown(loaded, "Rpm", regex_button=True) == engine
    assert _shown(loaded, "^(rpm|gear)$", regex_button=True) == engine


def test_match_case_and_whole_word_change_what_a_name_matches(loaded):
    engine = _shown(loaded, "Engine")
    assert _shown(loaded, "rpm", case_button=True) == 0
    assert _shown(loaded, "Rpm", case_button=True) == engine
    assert _shown(loaded, "eng", word_button=True) == 0
    assert _shown(loaded, "Engine", word_button=True) == engine
    assert _shown(loaded, "eng") == engine


def test_a_toggle_applies_at_once_when_the_bar_filters(loaded):
    engine = _shown(loaded, "engine")
    assert engine > 0
    loaded.filters.case_button.setChecked(True)  # no Enter: the toggle re-applies the text that was submitted
    _settle(loaded)
    assert loaded.model.rowCount() == 0  # the message is called Engine
    loaded.filters.case_button.setChecked(False)
    _settle(loaded)
    assert loaded.model.rowCount() == engine


def test_the_toggles_are_kept_as_preferences(app, settings, legacy):
    from can_toolbox.ui.main_window import MainWindow

    first = MainWindow(settings, legacy=legacy)
    first.filters.case_button.setChecked(True)
    first.filters.word_button.setChecked(True)
    first.close()
    second = MainWindow(settings, legacy=legacy)
    assert second.filters.case_button.isChecked() and second.filters.word_button.isChecked()
    assert not second.filters.regex_button.isChecked()
    second.close()


def test_a_programmatic_query_does_not_inherit_the_toggles_or_change_the_preferences(window):
    bar = window.filters
    bar.case_button.setChecked(True)
    bar.word_button.setChecked(True)
    bar.set_query("100")
    assert not bar.case_button.isChecked() and not bar.word_button.isChecked()
    assert window._settings.value("logview/trace/filter_case", False, type=bool) is True  # the preference stays


def test_the_workspace_keeps_case_and_word_and_a_plain_one_has_no_new_keys(tmp_path):
    path = tmp_path / "w.cantoolbox.json"
    save_workspace(path, Workspace(filter="Rpm", filter_case=True, filter_word=True))
    loaded = load_workspace(path)
    assert loaded.filter_case is True and loaded.filter_word is True
    save_workspace(path, Workspace(filter="Rpm"))
    trace = json.loads(path.read_text(encoding="utf-8"))["trace"]
    assert "filter_case" not in trace and "filter_word" not in trace  # as before: nothing new in an old shape
    assert load_workspace(path).filter_case is False


def test_restoring_a_workspace_sets_the_toggles_without_filtering(window):
    bar = window.filters
    bar.restore_filters("Rpm", 0, "all", True, False, True, True)
    assert bar.case_button.isChecked() and bar.word_button.isChecked() and not bar.regex_button.isChecked()
    assert bar.frame_text() == "Rpm"
    bar.restore_filters("", 0, "all", True)
    assert not bar.case_button.isChecked() and not bar.word_button.isChecked()


def test_the_clear_button_follows_text_set_by_the_program(window):
    bar = window.filters
    window.show()
    bar.set_controls_enabled(True)
    field = bar.search_input
    bar.set_query("100")  # Show only this message: the field's signals are blocked meanwhile
    assert field.text() == "100" and not field.clear_button.isHidden()
    bar.restore_filters("", 0, "all", True)  # New workspace
    assert field.text() == "" and field.clear_button.isHidden()
    bar.restore_filters("Rpm", 0, "all", True)  # Open workspace
    assert not field.clear_button.isHidden()


def test_hiding_a_message_keeps_match_case_and_whole_word_of_the_applied_filter(loaded):
    bar = loaded.filters
    engine = _shown(loaded, "Eng", word_button=True)  # "Eng" is not a whole word of Engine: nothing
    assert engine == 0
    bar.set_query("Engine", keep_options=True)
    assert bar.word_button.isChecked()
    bar.set_query("Engine")  # without the flag a menu query means what it says
    assert not bar.word_button.isChecked()
    bar.word_button.setChecked(True)
    bar.set_search("Engine")
    _settle(loaded)
    kept = loaded.model.rowCount()
    assert kept > 0
    loaded._search_frames("Eng !18FF0001x", keep_options=True)  # what Hide this message builds
    _settle(loaded)
    assert bar.word_button.isChecked() and loaded.model.rowCount() == 0  # "Eng" still has to be a whole word


def test_whole_word_with_an_inline_global_flag_marks_the_field_instead_of_keeping_the_old_filter(window):
    bar = window.filters
    bar.regex_button.setChecked(True)
    bar.search_input.setText("(?i)rpm")
    assert bar._regex_error() is None
    bar.word_button.setChecked(True)
    assert bar._regex_error() is not None  # (?i) is no longer at the start of the wrapped pattern
