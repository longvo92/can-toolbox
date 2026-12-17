"""The trace's single search text: a frame query (IDs, ranges, names) or a signal condition (Qt-free).

One field holds either kind; the text decides. A comparison operator outside a quoted string makes it a
condition (``EngSpeed > 3000``), anything else is a frame query (``100, 200-2FF, 18FF00x, Engine``).
With regular expressions on the text is always a frame query. A condition that does not parse is an
error, never silently read as a frame query.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:  # the window classifies text on start-up; the engines (numba) load with the first parse
    from can_toolbox.canlog.condition import Condition
    from can_toolbox.canlog.view import FrameQuery

SearchKind = Literal["none", "frames", "condition"]

_OPERATOR_CHARS = "<>="


@dataclass(frozen=True)
class TraceSearch:
    """What the search text means: ``query`` for ``frames``, the parsed ``condition`` for ``condition``."""

    text: str
    kind: SearchKind
    query: FrameQuery | None = None
    condition: Condition | None = None


def has_operator(text: str) -> bool:
    """True when a comparison operator (``<``, ``>``, ``=``, ``!=``…) stands outside a quoted string."""
    quote = ""
    index = 0
    while index < len(text):
        char = text[index]
        if quote:
            if char == "\\":
                index += 1
            elif char == quote:
                quote = ""
        elif char in "'\"":
            quote = char
        elif char in _OPERATOR_CHARS:
            return True
        index += 1
    return False


def classify(text: str, *, regex: bool = False) -> SearchKind:
    """``none`` for blank text, ``condition`` when it holds an operator (never with ``regex``), else ``frames``."""
    if not text.strip():
        return "none"
    if not regex and has_operator(text):
        return "condition"
    return "frames"


def parse_search(text: str, *, regex: bool = False, match_case: bool = False,
                 whole_word: bool = False) -> TraceSearch:
    """Parse the search text; raises ``QueryError`` (bad regex) or ``ConditionError`` (bad condition).

    ``match_case`` and ``whole_word`` shape how a frame query reads names; a condition ignores them."""
    from can_toolbox.canlog.condition import parse_condition
    from can_toolbox.canlog.view import FrameQuery

    kind = classify(text, regex=regex)
    if kind == "none":
        return TraceSearch(text, "none")
    if kind == "condition":
        return TraceSearch(text, "condition", condition=parse_condition(text))
    return TraceSearch(text, "frames", query=FrameQuery.parse(text, regex=regex, match_case=match_case,
                                                              whole_word=whole_word))


def search_words(database) -> list[str]:
    """The message and signal names of ``database``, unique and sorted: what the search field suggests."""
    words: set[str] = set()
    for _channel, message in database.messages():
        words.add(message.name)
        words.update(signal.name for signal in message.signals)
    return sorted(words, key=lambda word: (word.casefold(), word))
