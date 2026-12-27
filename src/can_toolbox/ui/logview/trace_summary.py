"""What the Trace says about itself: what a row is, what restricts it and why it may not show what was asked.

Worked out from plain facts, without Qt. Lines are ``(key, parameters)`` pairs for the translator. Frames of the
log, frames passing the filters and rows listed are three different numbers and are never written as one.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class TraceFacts:
    shown: bool = False  # a Trace is on screen (a log or a capture)
    fixed: bool = True
    online: bool = False
    rows: int = 0  # frame rows listed, expanded signal rows not counted
    matched: int = 0  # frames that pass the filters
    total: int = 0  # frames of the log
    query: str = ""  # the frame query in force
    condition: str = ""  # the signal condition in force, applied or not
    channel: int = 0
    source: str = ""  # name of the one log the Trace is limited to
    direction: str = "all"
    errors: bool = True  # error frames are listed
    field_error: str = ""  # why the text in the search field cannot be used
    condition_busy: bool = False
    condition_error: str = ""  # why the condition in force is not applied
    logs_off: int = 0  # open logs switched off in the Logs panel
    failure: tuple[str, str] | None = None  # the last read that failed: (file name, reason)


@dataclass(frozen=True)
class TraceSummary:
    headline: tuple[tuple[str, dict], ...] = ()  # what the rows are
    restrictions: tuple[tuple[str, str, dict], ...] = ()  # (kind, key, parameters): each can be removed
    notices: tuple[tuple[str, dict], ...] = ()  # what needs the user's attention
    offer_chronological: bool = False
    offer_logs: bool = False


def summarize(facts: TraceFacts) -> TraceSummary:
    notices: list[tuple[str, dict]] = []
    if facts.failure is not None:
        notices.append(("Could not read {path}: {error}", {"path": facts.failure[0], "error": facts.failure[1]}))
    if facts.logs_off:
        notices.append(("Open logs switched off in Logs, not shown here: {count}", {"count": facts.logs_off}))
    if not facts.shown:
        return TraceSummary(notices=tuple(notices), offer_logs=bool(facts.logs_off))
    restrictions = _restrictions(facts)
    headline = [_rows(facts)]
    # A condition still being evaluated, or one that failed, limits nothing yet: no count is claimed for it.
    pending = facts.condition_busy or bool(facts.condition_error)
    applied = [kind for kind, _key, _values in restrictions if not (kind == "condition" and pending)]
    if applied and not facts.online:
        headline.append(("{matched} of {total} frames pass the filters",
                         {"matched": f"{facts.matched:,}", "total": f"{facts.total:,}"}))
    if facts.condition_busy:
        notices.insert(0, ("Applying the signal condition…", {}))
    elif facts.condition_error:
        notices.insert(0, ("Signal condition not applied: {error}", {"error": facts.condition_error}))
    elif facts.field_error:
        notices.insert(0, ("Search not applied: {error}. The Trace keeps the last valid filter.",
                           {"error": facts.field_error}))
    if applied and facts.total and not facts.matched and not facts.online:
        notices.append(("No frame passes the filters. Remove one to see frames again.", {}))
    return TraceSummary(tuple(headline), restrictions, tuple(notices),
                        offer_chronological=facts.fixed, offer_logs=bool(facts.logs_off))


def _rows(facts: TraceFacts) -> tuple[str, dict]:
    if facts.online:
        return ("Fixed position: one row per channel and ID, its newest frame" if facts.fixed
                else "Chronological: one row per frame"), {}
    key = ("Fixed position: one row per channel and ID, its newest frame at cursor 1 · rows: {rows}" if facts.fixed
           else "Chronological: one row per frame · rows: {rows}")
    return key, {"rows": f"{facts.rows:,}"}


def _restrictions(facts: TraceFacts) -> tuple[tuple[str, str, dict], ...]:
    found: list[tuple[str, str, dict]] = []
    if facts.query:
        found.append(("query", "Filter: {text}", {"text": facts.query}))
    if facts.condition:
        found.append(("condition", "Condition: {text}", {"text": facts.condition}))
    if facts.channel:
        found.append(("channel", "CAN {channel} only", {"channel": facts.channel}))
    if facts.source:
        found.append(("source", "Log {name} only", {"name": facts.source}))
    if facts.direction != "all":
        found.append(("direction", "Rx only" if facts.direction == "rx" else "Tx only", {}))
    if not facts.errors:
        found.append(("errors", "Error frames hidden", {}))
    return tuple(found)
