"""What the Trace strip says, worked out from plain facts (no Qt)."""

from __future__ import annotations

from can_toolbox.ui.logview.trace_summary import TraceFacts, summarize


def _keys(lines):
    return [line[0] for line in lines]


def _shown(**facts):
    values = {"shown": True, "rows": 6, "matched": 11_520, "total": 11_520, **facts}
    return summarize(TraceFacts(**values))


def test_without_restrictions_only_the_rows_are_explained_and_every_frame_is_offered():
    summary = _shown()

    assert summary.headline == ((
        "Fixed position: one row per channel and ID, its newest frame at cursor 1 · rows: {rows}", {"rows": "6"}),)
    assert summary.restrictions == () and summary.notices == ()
    assert summary.offer_chronological and not _shown(fixed=False).offer_chronological


def test_each_restriction_is_listed_and_matching_frames_are_counted_apart_from_rows():
    summary = _shown(query="100", channel=2, source="a.blf", direction="tx", errors=False, matched=0, rows=0)

    assert [kind for kind, _key, _values in summary.restrictions] == [
        "query", "channel", "source", "direction", "errors"]
    assert ("{matched} of {total} frames pass the filters", {"matched": "0", "total": "11,520"}) in summary.headline
    assert "No frame passes the filters. Remove one to see frames again." in _keys(summary.notices)


def test_a_condition_that_is_not_applied_yet_claims_no_match_count():
    busy = _shown(condition="VehSpeed > 1", condition_busy=True)
    failed = _shown(condition="VehSpeed > 1", condition_error="no such signal")

    assert len(busy.headline) == len(failed.headline) == 1
    assert _keys(busy.notices) == ["Applying the signal condition…"]
    assert failed.notices == (("Signal condition not applied: {error}", {"error": "no such signal"}),)


def test_an_invalid_search_says_the_last_valid_filter_stays():
    summary = _shown(field_error="missing )", query="100", matched=40)

    assert _keys(summary.notices) == ["Search not applied: {error}. The Trace keeps the last valid filter."]


def test_switched_off_logs_and_a_failed_read_are_said_even_without_a_trace():
    summary = summarize(TraceFacts(logs_off=2, failure=("b.blf", "truncated")))

    assert summary.headline == () and summary.offer_logs
    assert summary.notices == (
        ("Could not read {path}: {error}", {"path": "b.blf", "error": "truncated"}),
        ("Open logs switched off in Logs, not shown here: {count}", {"count": 2}))
