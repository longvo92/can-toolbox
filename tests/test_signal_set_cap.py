"""A Graphics page holds at most MAX_SIGNALS signals; more are ignored without a word."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6.QtCore")

from can_toolbox.canlog.refs import SignalRef  # noqa: E402
from can_toolbox.ui.logview.signal_set import MAX_SIGNALS, SignalSet  # noqa: E402


def _refs(count, message="Engine"):
    return [SignalRef(1, 0x100, message, f"S{number}") for number in range(count)]


def _counted(signals):
    changes = []
    signals.changed.connect(lambda: changes.append(True))
    return changes


def test_the_cap_is_twenty():
    assert MAX_SIGNALS == 20


def test_adding_past_the_cap_is_ignored():
    signals = SignalSet()
    changes = _counted(signals)
    added = [signals.add(ref) for ref in _refs(MAX_SIGNALS + 5)]
    assert len(signals) == MAX_SIGNALS and signals.is_full()
    assert all(entry is not None for entry in added[:MAX_SIGNALS])
    assert added[MAX_SIGNALS:] == [None] * 5
    assert len(changes) == MAX_SIGNALS  # nothing for what was ignored


def test_signals_in_groups_count_toward_the_cap():
    signals = SignalSet()
    group = signals.new_group("Engine")
    for ref in _refs(MAX_SIGNALS - 1):
        signals.add(ref, group)
    assert not signals.is_full()
    assert signals.add(SignalRef(1, 0x200, "Brake", "Pressure")) is not None
    assert signals.add(SignalRef(1, 0x200, "Brake", "Light"), group) is None
    assert len(signals) == MAX_SIGNALS


def test_a_message_fills_what_is_left_and_stops():
    signals = SignalSet()
    for ref in _refs(15):
        signals.add(ref)
    changes = _counted(signals)
    group, added = signals.add_message("Brake", _refs(10, "Brake"))
    assert len(added) == 5 and len(signals) == MAX_SIGNALS
    assert [entry.ref.signal for entry in group.entries] == ["S0", "S1", "S2", "S3", "S4"]
    assert len(changes) == 1


def test_a_message_into_a_full_set_creates_no_group():
    signals = SignalSet()
    for ref in _refs(MAX_SIGNALS):
        signals.add(ref)
    changes = _counted(signals)
    group, added = signals.add_message("Brake", _refs(3, "Brake"))
    assert group is None and added == [] and not signals.groups and not changes


def test_removing_a_signal_makes_room_again():
    signals = SignalSet()
    for ref in _refs(MAX_SIGNALS):
        signals.add(ref)
    signals.remove([signals.entries()[0]])
    assert signals.add(SignalRef(1, 0x200, "Brake", "Pressure")) is not None
    assert signals.is_full()
