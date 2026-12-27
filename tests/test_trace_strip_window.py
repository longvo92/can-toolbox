"""The strip above the Trace: what the sample's rows are, and recovering from a filter without reopening."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from tests.test_logview_window import app, legacy, settings  # noqa: E402,F401  (fixtures)
from tests.test_sample_data import _explore, _settle, local, window  # noqa: E402,F401  (fixtures)

pytestmark = pytest.mark.gui


def _search(window, text, regex=False):  # noqa: F811
    filters = window.filters
    filters.filter_button.setChecked(True)
    filters.regex_button.setChecked(regex)
    filters.search_input.setText(text)
    filters.search_input.returnPressed.emit()
    _settle(window)


def _notice(window):  # noqa: F811
    return window.trace_strip.notice.text() if window.trace_strip.notice.isVisibleTo(window.trace_strip) else ""


def _chips(window):  # noqa: F811
    strip = window.trace_strip
    return [button for button in strip.restriction_buttons if button.isVisibleTo(strip)]


def test_the_sample_rows_are_explained_and_every_frame_is_one_click_away(window):  # noqa: F811
    _explore(window)
    strip = window.trace_strip

    assert "one row per channel and ID" in strip.headline.text() and "rows: 6" in strip.headline.text()
    assert not _chips(window) and not _notice(window)

    strip.chronological_button.click()

    assert window.filters.mode() == "chronological"
    assert "one row per frame · rows: 11,520" in strip.headline.text()
    assert not strip.chronological_button.isVisibleTo(strip)


def test_a_filter_that_matches_nothing_is_said_and_removed_without_reopening(window):  # noqa: F811
    _explore(window)
    view = window.view

    _search(window, "0x7FF")

    strip = window.trace_strip
    assert window.model.rowCount() == 0
    assert "No frame passes the filters" in _notice(window)
    assert "0 of 11,520 frames" in strip.headline.text()
    assert [button.text() for button in _chips(window)] == ["Filter: 0x7FF  ✕"]

    _chips(window)[0].click()

    assert window.view is view and window.model.rowCount() == 6
    assert window.filters.search_input.text() == "" and not _notice(window) and not _chips(window)


def test_each_restriction_can_be_removed_alone_or_all_at_once(window):  # noqa: F811
    _explore(window)
    _search(window, "0x100")
    window.filters.set_channel(2)
    window.filters.set_direction("tx")

    assert [button.property("request") for button in _chips(window)] == ["query", "channel", "direction"]
    _chips(window)[1].click()
    assert window.filters.channel() == 0 and window.filters.direction() == "tx"

    window.trace_strip.clear_button.click()

    assert not _chips(window) and window.filters.direction() == "all" and window.model.rowCount() == 6


def test_an_invalid_expression_keeps_the_text_and_says_the_last_filter_stays(window):  # noqa: F811
    _explore(window)

    _search(window, "Engine(", regex=True)

    assert window.filters.search_input.text() == "Engine("
    assert "Search not applied" in _notice(window)
    assert window.model.rowCount() == 6

    window.filters.search_input.setText("Engine")

    assert not _notice(window)


def test_a_condition_on_an_unknown_signal_is_reported(window):  # noqa: F811
    _explore(window)

    _search(window, "NoSuchSignal > 1")

    assert "not applied" in _notice(window) and window.model.rowCount() == 6
    assert window.filters.search_input.text() == "NoSuchSignal > 1"


def test_a_log_switched_off_and_the_vietnamese_texts(window):  # noqa: F811
    _explore(window)
    window.set_gui_language("vi")

    window.disable_sources(list(window.logs.entries))
    _settle(window)

    strip = window.trace_strip
    assert "bị tắt trong Logs" in _notice(window) and strip.logs_button.isVisibleTo(strip)
