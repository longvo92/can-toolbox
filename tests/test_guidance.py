"""What the empty graph says and offers, from plain facts (no Qt)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from can_toolbox.i18n import VI
from can_toolbox.ui.logview.guidance import ACTIONS, Facts, Failure, Measured, Read, Signals, guidance

_LOG = Measured("drive.blf", 1, 81, 1.0, (1, 2))
_LOADED = Facts(open_logs=1, measured=_LOG, dbc_files=1, matches=True)

_CASES = {
    "no log": (Facts(), "no_log", "open_log", ""),
    "no log, DBC assigned first": (Facts(dbc_files=2), "no_log", "open_log", ""),
    "DBC still loading before any log": (Facts(dbc_files=1, dbc_loading=True), "no_log", "open_log", ""),
    "reading": (Facts(reading=Read("read", "b.blf", 2, 3)), "reading", "", ""),
    "failed, nothing on screen": (Facts(failure=Failure("b.blf", "bad header", "b.blf")), "failed", "retry", "open_log"),
    "failed, not to be retried": (Facts(failure=Failure("b.blf", "bad header")), "failed", "open_log", ""),
    "cancelled": (Facts(failure=Failure("b.blf", retry="b.blf")), "cancelled", "retry", "open_log"),
    "no log active": (Facts(open_logs=2), "no_active", "show_logs", ""),
    "no frames": (replace(_LOADED, measured=replace(_LOG, frames=0)), "no_frames", "open_log", ""),
    "raw traffic": (replace(_LOADED, dbc_files=0, matches=False), "raw", "add_dbc", ""),
    "DBC loading": (replace(_LOADED, dbc_loading=True), "dbc_loading", "", ""),
    "DBC set not loaded": (replace(_LOADED, dbc_error="boom", matches=False), "dbc_problem", "dbc_files", ""),
    "one DBC broken": (replace(_LOADED, dbc_files=2, dbc_failed=("bad.dbc",)), "dbc_problem", "dbc_files",
                       "add_signals"),
    "every DBC broken": (replace(_LOADED, dbc_failed=("bad.dbc",), matches=False), "dbc_problem", "dbc_files", ""),
    "error frames only": (replace(_LOADED, data_frames=False, matches=False), "no_data", "open_log", ""),
    "no matching message": (replace(_LOADED, matches=False), "no_match", "dbc_files", ""),
    "matches": (_LOADED, "matches", "add_signals", ""),
    "all signals hidden": (replace(_LOADED, signals=Signals(listed=2)), "hidden", "add_signals", ""),
    "decoding": (replace(_LOADED, signals=Signals(1, 1, pending=True)), "decoding", "", ""),
    "listed signals not in the log": (replace(_LOADED, signals=Signals(1, 1)), "unavailable", "add_signals", ""),
    "measuring": (Facts(online=True, dbc_files=1), "matches", "add_signals", ""),
}


@pytest.mark.parametrize("facts, state, action, secondary", _CASES.values(), ids=_CASES.keys())
def test_each_state_offers_one_next_step(facts, state, action, secondary):
    result = guidance(facts)
    assert (result.state, result.action, result.secondary) == (state, action, secondary)
    assert result.busy == (state in ("reading", "dbc_loading", "decoding"))
    # Every text and button has its Vietnamese, with the same parameters.
    for key, parameters in result.lines:
        if key != "{text}":
            assert key in VI
            assert VI[key].format(**parameters)
    assert all(ACTIONS[name] in VI for name in (result.action, result.secondary) if name)


def test_a_failed_read_keeps_the_next_step_of_the_data_still_on_screen():
    failed = guidance(replace(_LOADED, failure=Failure("b.blf", "bad header", "b.blf")))
    assert (failed.state, failed.action, failed.secondary) == ("matches", "add_signals", "retry")
    assert failed.lines[0] == ("Could not read {path}: {error}", {"path": "b.blf", "error": "bad header"})


def test_the_reading_state_names_the_file_its_place_and_the_data_still_shown():
    keys = [key for key, _ in guidance(Facts(reading=Read("read", "b.blf", 2, 3), measured=_LOG)).lines]
    assert keys == ["Reading {name} ({position} of {total})…", "The Trace still shows {name}."]


def test_a_mismatch_names_the_channels_that_were_checked():
    lines = guidance(replace(_LOADED, matches=False)).lines
    assert lines[-1][1] == {"channels": "CAN 1, 2"}
