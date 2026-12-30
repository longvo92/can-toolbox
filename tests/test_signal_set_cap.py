"""While a measurement runs a Graphics page draws at most MAX_SIGNALS signals; the list takes more, unticked, and says
so. Otherwise there is no cap: the lanes scroll."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6.QtCore")

from can_toolbox.canlog.refs import SignalRef  # noqa: E402
from can_toolbox.ui.logview.signal_set import MAX_SIGNALS, SignalSet  # noqa: E402


def _refs(count, message="Engine"):
    return [SignalRef(1, 0x100, message, f"S{number}") for number in range(count)]


def _measuring():
    """A list as a running measurement has it: capped."""
    signals = SignalSet()
    signals.limit = MAX_SIGNALS
    return signals


def _heard(signal):
    heard = []
    signal.connect(lambda: heard.append(True))
    return heard


def _full(extra=0):
    signals = _measuring()
    for ref in _refs(MAX_SIGNALS + extra):
        signals.add(ref)
    return signals


def test_the_cap_is_twenty():
    assert MAX_SIGNALS == 20


def test_signals_past_the_cap_are_listed_unticked_and_reported():
    signals = _measuring()
    capped = _heard(signals.capped)
    added = [signals.add(ref) for ref in _refs(MAX_SIGNALS + 5)]
    assert len(signals) == MAX_SIGNALS + 5 and signals.is_full()
    assert [entry.visible for entry in added] == [True] * MAX_SIGNALS + [False] * 5
    assert len(signals.visible_entries()) == len(signals.lanes()) == MAX_SIGNALS
    assert len(capped) == 5


def test_signals_in_groups_count_toward_the_cap():
    signals = _measuring()
    group = signals.new_group("Engine")
    for ref in _refs(MAX_SIGNALS):
        signals.add(ref, group)
    assert signals.add(SignalRef(1, 0x200, "Brake", "Light")).visible is False


def test_unticked_signals_leave_room():
    signals = _full()
    signals.set_visible(signals.entries()[0], False)
    assert not signals.is_full()
    assert signals.add(SignalRef(1, 0x200, "Brake", "Pressure")).visible is True


def test_ticking_one_more_is_refused_until_one_is_unticked():
    signals = _full(1)
    extra = signals.entries()[-1]
    capped = _heard(signals.capped)
    signals.set_visible(extra, True)
    assert not extra.visible and capped == [True]
    signals.set_visible(signals.entries()[0], False)
    signals.set_visible(extra, True)
    assert extra.visible and len(capped) == 1


def test_a_message_is_listed_whole_and_ticks_what_fits():
    signals = _measuring()
    for ref in _refs(15):
        signals.add(ref)
    changes, capped = _heard(signals.changed), _heard(signals.capped)
    group, added = signals.add_message("Brake", _refs(10, "Brake"))
    assert len(added) == 10 and len(group.entries) == 10
    assert [entry.visible for entry in added] == [True] * 5 + [False] * 5
    assert len(changes) == 1 and len(capped) == 1


def test_ticking_a_group_ticks_what_fits():
    signals = _full()
    group, _added = signals.add_message("Brake", _refs(3, "Brake"))
    signals.remove(signals.root[:2])
    capped = _heard(signals.capped)
    signals.set_group_visible(group, True)
    assert [entry.visible for entry in group.entries] == [True, True, False] and capped == [True]
    signals.set_group_visible(group, False)
    assert not any(entry.visible for entry in group.entries)


def test_plot_mode_draws_at_most_the_cap_and_leaving_it_ticks_that_many():
    signals = _full(5)
    capped = _heard(signals.capped)
    signals.set_plot_mode(True, signals.entries())
    assert len(signals.visible_entries()) == MAX_SIGNALS and capped == [True]
    signals.set_plot_mode(False)
    assert sum(entry.visible for entry in signals.entries()) == MAX_SIGNALS


def test_leaving_a_plot_mode_that_was_off_keeps_the_ticks():
    signals = _full()
    signals.set_visible(signals.entries()[3], False)
    signals.set_plot_mode(False)
    assert signals.entries()[3].visible is False


def test_a_click_on_a_partly_ticked_group_unticks_it_when_nothing_fits():
    signals = _measuring()
    group, _added = signals.add_message("Brake", _refs(MAX_SIGNALS + 5, "Brake"))
    signals.set_group_visible(group, True)  # what the view sends for a partly ticked box
    assert not any(entry.visible for entry in group.entries)


def test_plot_mode_adds_without_a_warning():
    signals = _full()
    signals.set_plot_mode(True)
    capped = _heard(signals.capped)
    assert signals.add(SignalRef(1, 0x200, "Brake", "Light")).visible
    assert capped == []


def test_every_row_of_the_list_is_decoded_drawn_or_not():
    signals = _measuring()
    for ref in _refs(3):
        signals.add(ref)
    signals.set_visible(signals.entries()[0], False)
    assert len(signals.refs_to_decode()) == 3  # the panel shows the values of every row
    signals = _full(5)
    assert signals.refs_to_decode() == [entry.ref for entry in signals.entries()]
    assert len(signals.refs_to_decode()) > len(signals.visible_entries())
    signals.set_plot_mode(True, selection=signals.entries()[:2])
    assert len(signals.refs_to_decode()) == len(signals.entries())  # Ctrl+click plots two, the list keeps its values


def test_a_running_measurement_decodes_the_drawn_signals_of_a_long_list():
    signals = _measuring()
    for ref in _refs(3):
        signals.add(ref)
    signals.set_visible(signals.entries()[0], False)
    assert len(signals.live_refs_to_decode()) == 3  # a short list: every row, as in a log
    signals = _full(5)
    assert signals.live_refs_to_decode() == [entry.ref for entry in signals.visible_entries()]  # one decode per tick each


def test_a_batch_reports_once_however_many_signals_it_adds():
    signals = _measuring()
    changes, capped = _heard(signals.changed), _heard(signals.capped)
    with signals.batch():
        group = signals.new_group("Engine")
        for ref in _refs(MAX_SIGNALS + 30):
            signals.add(ref, group)
        with signals.batch():
            signals.set_layout(group, "one_lane")
        assert not changes and not capped
    assert len(changes) == 1 and len(capped) == 1 and len(signals) == MAX_SIGNALS + 30
    with signals.batch():
        signals.remove([signals.entries()[0]])
    assert len(changes) == 2 and len(capped) == 1


def test_without_a_measurement_nothing_is_capped():
    signals = SignalSet()
    capped = _heard(signals.capped)
    added = [signals.add(ref) for ref in _refs(MAX_SIGNALS + 30)]
    assert all(entry.visible for entry in added) and len(signals.visible_entries()) == MAX_SIGNALS + 30
    assert not signals.is_full() and capped == []


def test_the_cap_comes_and_goes_without_unticking_anything():
    signals = SignalSet()
    for ref in _refs(MAX_SIGNALS + 5):
        signals.add(ref)
    capped = _heard(signals.capped)
    signals.set_limit(MAX_SIGNALS)
    assert len(signals.visible_entries()) == MAX_SIGNALS and capped == [True]
    assert len(signals.chosen_entries()) == MAX_SIGNALS + 5
    signals.set_limit(None)
    assert len(signals.visible_entries()) == MAX_SIGNALS + 5
