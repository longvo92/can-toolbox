"""Exclusion terms, suggestions, history, Show only / Hide and the IDs without a DBC."""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
import can  # noqa: E402

from can_toolbox.canlog.search import classify, search_words  # noqa: E402
from can_toolbox.canlog.view import FrameQuery  # noqa: E402
from tests.test_logview_window import (  # noqa: E402,F401  (fixtures)
    _load,
    app,
    legacy,
    log_files,
    settings,
    wait_until,
    window,
)

pytestmark = pytest.mark.gui


def _ids(window) -> set[int]:  # noqa: F811
    view = window.view
    return {int(i) for i in view.frames.arbitration_id[view.rows]}


@pytest.fixture
def extra_log(tmp_path) -> Path:
    """Frames of two IDs no DBC describes, beside one that engine.dbc does (0x100)."""
    path = tmp_path / "extra.blf"
    with can.BLFWriter(path) as writer:
        for index, frame_id in enumerate((0x100, 0x555, 0x666) * 3):
            writer.on_message_received(can.Message(timestamp=1.0 + index, arbitration_id=frame_id, channel=0,
                                                   is_extended_id=False, data=bytes(8)))
        writer.on_message_received(can.Message(timestamp=20.0, channel=0, is_error_frame=True, data=bytes(8)))
    return path


def test_exclusion_terms():
    from tests.test_trace_model import synthetic_table

    table = synthetic_table(4)
    rows = np.arange(4)
    first = int(table.arbitration_id[0])
    hidden = FrameQuery.parse(f"!{first:X}").mask(table, rows, {})
    assert list(hidden) == [int(i) != first for i in table.arbitration_id]
    assert FrameQuery.parse("!Engine") and not FrameQuery.parse("!")
    # Every pair of the table carries one of two names, so the exclusion has rows to hide.
    names = {(int(c), int(i) | (0x80000000 if int(f) & 1 else 0)): "Engine" if int(i) == first else "Other"
             for c, i, f in zip(table.channel, table.arbitration_id, table.flags)}
    named = FrameQuery.parse("!Engine").mask(table, rows, names)
    assert list(named) == [int(i) != first for i in table.arbitration_id]
    both = FrameQuery.parse(f"0-1FFFFFFF !{first:X}").mask(table, rows, {})
    assert list(both) == [int(i) != first for i in table.arbitration_id]
    assert classify(f"!{first:X}") == "frames"
    assert classify("EngSpeed != 3") == "condition"


def test_search_words_are_sorted_and_unique(log_files):  # noqa: F811
    from can_toolbox.canlog.database import DbcAssignment, LogDatabase

    database = LogDatabase.load([DbcAssignment(log_files[1], 0), DbcAssignment(log_files[1], 1)])
    words = search_words(database)
    assert "Engine" in words and words == sorted(set(words), key=lambda w: (w.casefold(), w))


def test_suggestions_complete_the_last_term_and_history_keeps_ten(window, log_files):  # noqa: F811
    _load(window, log_files[0])
    bar = window.filters
    bar.search_input.setText("Brake, Eng")
    bar.completer.setCompletionPrefix(bar.completer.splitPath(bar.search_input.text())[0])
    assert bar.completer.currentCompletion().startswith("Brake, Eng")
    assert bar.completer.pathFromIndex(bar.completer.currentIndex()).startswith("Brake, Eng")
    for number in range(12):
        bar.set_search(f"{number:X}")
    assert bar.history() == [f"{number:X}" for number in range(11, 1, -1)]


def test_filter_and_find_are_one_choice(window, log_files):  # noqa: F811
    _load(window, log_files[0])
    bar = window.filters
    bar.filter_button.click()
    assert bar.filters_on() and not bar.find_button.isChecked() and not bar.find_next_button.isEnabled()
    bar.find_button.click()
    bar.find_button.click()
    assert not bar.filters_on() and bar.find_button.isChecked() and bar.find_next_button.isEnabled()


@pytest.mark.parametrize("merged", [False, True])
def test_the_status_link_and_the_menu_actions(window, extra_log, log_files, merged):  # noqa: F811
    window.show()
    if merged:
        _load(window, log_files[0])
    _load(window, extra_log)
    wait_until(lambda: not window.is_busy() and {0x555, 0x666} <= set(window._undescribed))
    assert {0x555, 0x666} <= set(window._undescribed)
    window.undescribed_button.click()
    assert _ids(window) == set(window._undescribed)

    window.filters.set_search("")
    row = next(r for r in range(window.model.top_count())
               if int(window.view.frames.arbitration_id[window.model.frame_row(r)]) == 0x555)
    window._filter_message(window.model.top_index(row), hide=False)
    assert _ids(window) == {0x555}
    window.filters.set_search("")
    window._filter_message(window.model.top_index(row), hide=True)
    assert window.filters.search() == "!555" and 0x555 not in _ids(window)
    window.filters.set_search("0x == 1")
    window._filter_message(window.model.top_index(0), hide=True)
    assert window.filters.search().startswith("!")

    window.dbc_assignments = []
    window.apply_databases()
    wait_until(lambda: not window.is_busy() and window.undescribed_button.isHidden())
