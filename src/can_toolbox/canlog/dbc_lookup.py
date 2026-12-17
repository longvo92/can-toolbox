"""Look things up in DBC files without a log: every message and signal a DBC defines, found by one text.

The query works like the find bar of a code editor: a literal text, optionally case sensitive, as a whole word or a
regular expression. It is looked for in every field a row has: the names, the ID (hex and decimal), the comments, the
unit, the value table (``2 = Drive``), the sender and receiver nodes and the attributes. Qt free; the window runs
:func:`build_index` on a worker and :func:`search` on the GUI thread.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from can_toolbox.canlog.database import message_key, parse_dbc
from can_toolbox.canlog.paths import path_key
from can_toolbox.canlog.text import clean_comment

# Field labels, as the window translates them. The names of the columns come first: a match in one of those is
# shown by the highlight in its cell, the others by the "found in" text.
FIELD_MESSAGE = "Message"
FIELD_ID = "ID"
FIELD_ID_DEC = "ID (dec)"
FIELD_SIGNAL = "Signal"
FIELD_UNIT = "Unit"
FIELD_COMMENT = "Comment"
FIELD_MESSAGE_COMMENT = "Message comment"
FIELD_VALUE_TABLE = "Value table"
FIELD_SENDER = "Sender"
FIELD_RECEIVER = "Receiver"
FIELD_ATTRIBUTE = "Attribute"

Field = tuple[str, str]  # (label, text)
Span = tuple[int, int]


@dataclass(frozen=True, slots=True)
class DbcFile:
    """One DBC of the index: the channels it is assigned to (0: all) and what it holds."""

    path: str
    name: str
    channels: tuple[int, ...]
    messages: int
    signals: int


@dataclass(frozen=True, slots=True)
class LookupRow:
    """One signal of a DBC message, or a message that has no signals (``signal`` is empty)."""

    file: int  # index into LookupIndex.files
    dbc: str  # file name
    path: str
    channels: tuple[int, ...]
    key: int  # canlog.database.message_key
    frame_id: int
    extended: bool
    length: int  # bytes of the message
    message: str
    id_hex: str
    signal: str
    unit: str
    comment: str
    message_comment: str
    senders: tuple[str, ...]
    receivers: tuple[str, ...]
    choices: tuple[tuple[int, str], ...]  # the value table
    start: int
    size: int
    byte_order: str
    signed: bool
    is_float: bool
    scale: float
    offset: float
    minimum: float | None
    maximum: float | None
    multiplex: str  # "", "Multiplexer" or "Multiplexed by <signal> = <ids>"
    cycle_time: int | None
    attributes: tuple[tuple[str, str], ...]
    fields: tuple[Field, ...]
    haystack: str  # the texts of ``fields`` one per line: one look decides whether a row can match at all

    @property
    def has_signal(self) -> bool:
        return bool(self.signal)


@dataclass(frozen=True)
class LookupIndex:
    """Everything the DBC files of one list define, in file and message order."""

    files: tuple[DbcFile, ...] = ()
    rows: tuple[LookupRow, ...] = ()
    errors: tuple[str, ...] = ()

    def rows_of(self, paths: Iterable[str] | None) -> tuple[LookupRow, ...]:
        """The rows of the given files (every row for ``None``)."""
        if paths is None:
            return self.rows
        keep = {path_key(path) for path in paths}
        allowed = {number for number, file in enumerate(self.files) if path_key(file.path) in keep}
        return tuple(row for row in self.rows if row.file in allowed)


# -- building ---------------------------------------------------------------------------------------------------

def _text(value) -> str:
    return "" if value is None else str(value)


def _number(value) -> float | None:
    return None if value is None else float(value)


def _attributes(owner) -> tuple[tuple[str, str], ...]:
    dbc = getattr(owner, "dbc", None)
    found = getattr(dbc, "attributes", None) or {}
    return tuple((str(name), _text(getattr(attribute, "value", attribute))) for name, attribute in found.items())


def _multiplex(signal) -> str:
    if getattr(signal, "is_multiplexer", False):
        return "Multiplexer"
    ids = getattr(signal, "multiplexer_ids", None)
    if ids:
        parent = getattr(signal, "multiplexer_signal", None)
        return f"Multiplexed by {_text(parent)} = {', '.join(str(value) for value in ids)}"
    return ""


def _haystack(*groups: Iterable[Field]) -> str:
    return "\n".join(text for group in groups for _label, text in group)


def _rows_of_file(number: int, file: DbcFile, database) -> list[LookupRow]:
    rows: list[LookupRow] = []
    for message in database.messages:
        extended = bool(message.is_extended_frame)
        frame_id = int(message.frame_id)
        id_hex = f"0x{frame_id:X}"
        message_comment = clean_comment(message.comment)
        senders = tuple(_text(sender) for sender in (message.senders or ()))
        message_attributes = _attributes(message)
        shared: list[Field] = [(FIELD_MESSAGE, message.name), (FIELD_ID, id_hex), (FIELD_ID_DEC, str(frame_id))]
        if message_comment:
            shared.append((FIELD_MESSAGE_COMMENT, message_comment))
        shared.extend((FIELD_SENDER, sender) for sender in senders)
        shared.extend((FIELD_ATTRIBUTE, f"{name} = {value}") for name, value in message_attributes)
        cycle = getattr(message, "cycle_time", None)
        make = partial(LookupRow, file=number, dbc=file.name, path=file.path, channels=file.channels,
                       key=message_key(frame_id, extended), frame_id=frame_id, extended=extended,
                       length=int(message.length), message=message.name, id_hex=id_hex,
                       message_comment=message_comment, senders=senders,
                       cycle_time=None if cycle is None else int(cycle))
        signals = list(message.signals)
        if not signals:
            rows.append(make(
                signal="", unit="", comment="", receivers=(), choices=(), start=0, size=0, byte_order="",
                signed=False, is_float=False, scale=1.0, offset=0.0, minimum=None, maximum=None, multiplex="",
                attributes=message_attributes, fields=tuple(shared), haystack=_haystack(shared)))
            continue
        for signal in signals:
            comment = clean_comment(signal.comment)
            receivers = tuple(_text(receiver) for receiver in (signal.receivers or ()))
            choices = tuple((int(value), _text(name)) for value, name in (signal.choices or {}).items())
            attributes = message_attributes + _attributes(signal)
            own: list[Field] = [(FIELD_SIGNAL, signal.name)]
            if signal.unit:
                own.append((FIELD_UNIT, _text(signal.unit)))
            if comment:
                own.append((FIELD_COMMENT, comment))
            own.extend((FIELD_VALUE_TABLE, f"{value} = {name}") for value, name in choices)
            own.extend((FIELD_RECEIVER, receiver) for receiver in receivers)
            own.extend((FIELD_ATTRIBUTE, f"{name} = {value}") for name, value in _attributes(signal))
            rows.append(make(
                signal=signal.name, unit=_text(signal.unit), comment=comment, receivers=receivers, choices=choices,
                start=int(signal.start), size=int(signal.length), byte_order=_text(signal.byte_order),
                signed=bool(signal.is_signed), is_float=bool(getattr(signal, "is_float", False)),
                scale=float(signal.scale), offset=float(signal.offset), minimum=_number(signal.minimum),
                maximum=_number(signal.maximum), multiplex=_multiplex(signal), attributes=attributes,
                fields=tuple(shared) + tuple(own), haystack=_haystack(shared, own)))
    return rows


def build_index(assignments: Sequence[tuple[str, int]], *, cancelled: Callable[[], bool] | None = None,
                progress: Callable[[int, int], None] | None = None) -> LookupIndex:
    """Index the DBC files of ``assignments`` (``(path, channel)``, as the DBC Files list holds them).

    A file assigned to several channels is one file with all its channels. A file that cannot be read is reported
    in ``errors`` (``name: reason``) and left out; the others are still indexed.
    """
    order: list[str] = []
    channels: dict[str, list[int]] = {}
    for path, channel in assignments:
        key = path_key(path)
        if key not in channels:
            channels[key] = []
            order.append(str(path))
        if int(channel) not in channels[key]:
            channels[key].append(int(channel))
    files: list[DbcFile] = []
    rows: list[LookupRow] = []
    errors: list[str] = []
    for position, path in enumerate(order):
        if cancelled is not None and cancelled():
            break
        if progress is not None:
            progress(position, len(order))
        name = Path(path).name
        try:
            database = parse_dbc(Path(path))
        except Exception as error:  # cantools raises many parser-specific types
            errors.append(f"{name}: {error}")
            continue
        scope = tuple(sorted(channels[path_key(path)]))
        placeholder = DbcFile(path, name, scope, 0, 0)
        found = _rows_of_file(len(files), placeholder, database)
        files.append(DbcFile(path, name, scope, len(database.messages), sum(1 for row in found if row.signal)))
        rows.extend(found)
    return LookupIndex(tuple(files), tuple(rows), tuple(errors))


# -- searching --------------------------------------------------------------------------------------------------

class QueryError(ValueError):
    """The text is not a usable regular expression (invalid, or so slow on this data that it was stopped)."""


# One look of a pattern at one text may take this long. ``re`` cannot be interrupted (and holds the GIL), so a
# pattern such as ``(a+)+b`` over a long near-match would freeze the window; the ``regex`` module stops it.
MATCH_TIMEOUT = 0.5


@dataclass(frozen=True)
class Query:
    text: str = ""
    match_case: bool = False
    whole_word: bool = False
    regex: bool = False

    def pattern(self):
        """The compiled query; ``None`` for an empty text (everything matches). Raises :class:`QueryError`.

        Its ``search`` and ``finditer`` are called with ``timeout=MATCH_TIMEOUT`` (a ``regex`` pattern).
        """
        if not self.text:
            return None
        import regex

        source = self.text if self.regex else re.escape(self.text)
        if self.whole_word:
            source = rf"(?<!\w)(?:{source})(?!\w)"
        try:
            return regex.compile(source, 0 if self.match_case else regex.IGNORECASE)
        except regex.error as error:
            raise QueryError(str(error)) from error


@dataclass(frozen=True, slots=True)
class FieldHit:
    label: str
    text: str
    spans: tuple[Span, ...]


class Hit:
    """A row that matched, and where: the fields the query was found in (none for an empty query).

    The fields are worked out when first asked for, so a search that matches fifty thousand rows only pays for the
    rows a window draws.
    """

    __slots__ = ("row", "_fields", "_pattern")

    def __init__(self, row: LookupRow, fields: tuple[FieldHit, ...] | None = None,
                 pattern=None) -> None:
        self.row = row
        self._fields = () if (fields is None and pattern is None) else fields
        self._pattern = pattern

    @property
    def fields(self) -> tuple[FieldHit, ...]:
        if self._fields is None:
            self._fields = _field_hits(self.row, self._pattern)
        return self._fields

    def spans(self, label: str, text: str) -> tuple[Span, ...]:
        """Where the query is inside ``text`` of the field ``label`` (what a cell shows), to highlight it."""
        for hit in self.fields:
            if hit.label == label and hit.text == text:
                return hit.spans
        return ()

    def elsewhere(self, shown: Iterable[str]) -> tuple[FieldHit, ...]:
        """The matches in fields that no column shows (labels not in ``shown``)."""
        shown = set(shown)
        return tuple(hit for hit in self.fields if hit.label not in shown)


def _field_hits(row: LookupRow, pattern) -> tuple[FieldHit, ...]:
    if pattern is None:
        return ()
    found: list[FieldHit] = []
    for label, text in row.fields:
        try:
            matches = list(pattern.finditer(text, timeout=MATCH_TIMEOUT))
        except TimeoutError:  # the row matched, but marking where is not worth a freeze: it is listed without marks
            continue
        spans = tuple((match.start(), match.end()) for match in matches if match.end() > match.start())
        if spans:
            found.append(FieldHit(label, text, spans))
    return tuple(found)


# What a regular expression may assert about its surroundings: a line start or end, or a look-around. Such a
# pattern can match a field alone and not the row's joined text, so it is tried field by field.
_CONTEXT = re.compile(r"\^|\$|\\[AZ]|\(\?[=!<]")


def search(rows: Iterable[LookupRow], query: Query) -> list[Hit]:
    """The rows in which ``query`` is found, in their order. Raises :class:`QueryError` for a bad regex."""
    pattern = query.pattern()
    if pattern is None:
        return [Hit(row) for row in rows]
    # A plain text cannot span two fields, so one look at the joined text decides. A regular expression can
    # (``\s`` matches the line break between them): it is checked field by field for the rows that pass.
    joined = "\n" not in query.text and (not query.regex or _CONTEXT.search(query.text) is None)
    hits: list[Hit] = []
    try:
        for row in rows:
            if joined:
                if pattern.search(row.haystack, timeout=MATCH_TIMEOUT) is None:
                    continue
                if query.regex and not _in_a_field(row, pattern):
                    continue
            elif not _in_a_field(row, pattern):
                continue
            hits.append(Hit(row, pattern=pattern))
    except TimeoutError as error:
        raise QueryError("This regular expression takes too long on these DBC files; make it simpler.") from error
    return hits


def _in_a_field(row: LookupRow, pattern) -> bool:
    for _label, text in row.fields:
        for match in pattern.finditer(text, timeout=MATCH_TIMEOUT):
            if match.end() > match.start():
                return True
    return False
