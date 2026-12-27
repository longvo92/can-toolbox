# ruff: noqa: F811  (fixtures imported from test_logview_window)
"""A DBC change loads the files off the GUI thread; the newest change wins; a failure is reported."""

from __future__ import annotations

import threading

import pytest

pytest.importorskip("PySide6.QtCore")

from can_toolbox.canlog.database import LogDatabase, clear_dbc_cache  # noqa: E402
from tests.test_logview_window import (  # noqa: E402, F401  (fixtures and helpers)
    _load,
    app,
    legacy,
    log_files,
    settings,
    wait_until,
    window,
)

pytestmark = pytest.mark.gui


def _channels(window) -> list[int]:
    return [assignment.channel for assignment in window.view.database.assignments]


def _replace_loader(monkeypatch, behaviour) -> None:
    """``LogDatabase.load`` calls ``behaviour(real_load, assignments)`` instead."""
    real = LogDatabase.load.__func__
    monkeypatch.setattr(LogDatabase, "load", classmethod(lambda cls, assignments, **_options: behaviour(
        lambda: real(cls, assignments), assignments)))


def test_a_dbc_change_does_not_block_the_window_while_the_files_load(window, log_files, monkeypatch):
    _load(window, log_files[0])
    gate = threading.Event()
    _replace_loader(monkeypatch, lambda real, _assignments: (gate.wait(30), real())[1])
    before = window.view.database
    prior = window.status_label.text()
    clear_dbc_cache()
    window.dbc_assignments = [(str(log_files[1]), 1)]
    try:
        window.apply_databases()  # returns at once although the loader is stuck
        assert window.dbc_worker is not None and window.dbc_worker.isRunning()
        assert window.view.database is before
        assert window.status_label.text() == "Loading the DBC files…"
    finally:
        gate.set()
    wait_until(lambda: window.dbc_worker is None)
    assert _channels(window) == [1]
    assert window.status_label.text() == prior  # the load's own status does not outlive it


def test_the_newest_dbc_change_wins_over_one_still_loading(window, log_files, monkeypatch):
    _load(window, log_files[0])
    gate = threading.Event()

    def behaviour(real, assignments):
        if assignments and assignments[0].channel == 1:
            gate.wait(30)  # the older change is slow
        return real()

    _replace_loader(monkeypatch, behaviour)
    clear_dbc_cache()
    try:
        window.dbc_assignments = [(str(log_files[1]), 1)]
        window.apply_databases()
        slow = window.dbc_worker
        window.dbc_assignments = [(str(log_files[1]), 2)]
        window.apply_databases()
        wait_until(lambda: window.dbc_worker is None)
        assert _channels(window) == [2]
    finally:
        gate.set()
    slow.wait(10000)
    wait_until(lambda: slow.isFinished())
    assert _channels(window) == [2]  # the old result never replaces the newer one


def test_a_database_already_parsed_is_applied_at_once(window, log_files):
    _load(window, log_files[0])
    window.dbc_assignments = [(str(log_files[1]), 3)]
    window.apply_databases()  # the log was opened with this file: it is in the cache
    assert window.dbc_worker is None and _channels(window) == [3]


def test_a_loading_failure_is_reported(window, log_files, monkeypatch):
    _load(window, log_files[0])

    def broken(_real, _assignments):
        raise RuntimeError("boom")

    _replace_loader(monkeypatch, broken)
    clear_dbc_cache()
    window.dbc_assignments = [(str(log_files[1]), 1)]
    window.apply_databases()
    wait_until(lambda: window.dbc_worker is None)
    assert window.status_label.text() == "Cannot load the DBC files: boom"


def test_a_change_applied_at_once_supersedes_a_load_in_progress_and_ends_its_status(window, log_files, monkeypatch):
    _load(window, log_files[0])
    gate = threading.Event()
    _replace_loader(monkeypatch, lambda real, _assignments: (gate.wait(30), real())[1])
    prior = window.status_label.text()
    clear_dbc_cache()
    try:
        window.dbc_assignments = [(str(log_files[1]), 1)]
        window.apply_databases()
        slow = window.dbc_worker
        window.dbc_assignments = []  # nothing to parse: applied on the spot
        window.apply_databases()
        assert window.dbc_worker is None and _channels(window) == []
        assert window.status_label.text() == prior
    finally:
        gate.set()
    slow.wait(10000)
    wait_until(lambda: slow.isFinished())
    assert _channels(window) == []


def test_a_load_pending_while_the_logs_were_closed_never_reaches_the_next_log(window, log_files, monkeypatch):
    _load(window, log_files[0])
    gate = threading.Event()

    def behaviour(real, assignments):
        if assignments and assignments[0].channel == 1:
            gate.wait(30)
        return real()

    _replace_loader(monkeypatch, behaviour)
    clear_dbc_cache()
    try:
        window.dbc_assignments = [(str(log_files[1]), 1)]
        window.apply_databases()  # a big DBC X is loading
        slow = window.dbc_worker
        window.close_logs(list(window.logs))
        window.dbc_assignments = [(str(log_files[1]), 2)]  # set Y, changed while no log is open
        window.apply_databases()
        _load(window, log_files[0])  # decoded with Y
        assert _channels(window) == [2]
    finally:
        gate.set()
    slow.wait(10000)
    wait_until(lambda: slow.isFinished())
    assert _channels(window) == [2]  # X never replaces Y
    assert window.status_label.text() != "Loading the DBC files…"


def test_a_load_finishing_while_the_window_closes_is_not_applied(window, log_files, monkeypatch):
    _load(window, log_files[0])
    gate = threading.Event()
    _replace_loader(monkeypatch, lambda real, _assignments: (gate.wait(30), real())[1])
    before = window.view.database
    clear_dbc_cache()
    window.dbc_assignments = [(str(log_files[1]), 1)]
    window.apply_databases()
    slow = window.dbc_worker
    generation = window._dbc_generation
    try:
        window.close()
        assert window.dbc_worker is None and window._dbc_generation > generation
    finally:
        gate.set()
    slow.wait(10000)
    wait_until(lambda: slow.isFinished())
    window._on_dbc_loaded(slow, generation, LogDatabase())  # a result queued before the close
    assert window.view.database is before
