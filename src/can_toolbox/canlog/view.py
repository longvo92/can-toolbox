"""A filtered, time-ordered view of a log for trace windows and statistics (Qt-free)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import cached_property
from typing import Protocol

import numpy as np

from can_toolbox.canlog.database import LogDatabase
from can_toolbox.canlog.decode import frame_keys, rows_by_message
from can_toolbox.canlog.jit import njit
from can_toolbox.canlog.table import (
    FLAG_BRS,
    FLAG_ERROR,
    FLAG_EXTENDED,
    FLAG_FD,
    FLAG_REMOTE,
    FLAG_RX,
    FrameTable,
)

_HEX_ID = re.compile(r"^(?:0x)?([0-9a-f]+)(x?)$", re.IGNORECASE)


@dataclass(frozen=True)
class IdMatch:
    low: int
    high: int
    # None matches standard and extended identifiers.
    extended: bool | None = None


class QueryError(ValueError):
    """A filter text that cannot be used, such as an invalid regular expression."""


@dataclass(frozen=True)
class FrameQuery:
    """Identifiers, ID ranges and name fragments; a frame matching any term (and no ``!`` term) passes.

    Text syntax, terms separated by commas or spaces: ``100`` (hex ID),
    ``18FF0001x`` (extended, CANoe notation), ``100-1FF`` (range) and any
    other word as a name fragment: it matches the name of the message or of one of its signals. A term starting
    with ``!`` excludes what it matches (``!100``); with only such terms, everything else passes. With
    ``regex=True`` the whole text is one regular expression searched in the message name, its signal names and
    the ID in hexadecimal (``100``, ``18FF0001x``), whatever the trace displays.

    Names ignore case unless ``match_case``; ``whole_word`` lets a fragment match only a whole word (an underscore
    joins words: ``Speed`` is not found in ``Speed_Kph``). Neither changes how IDs are read, a regular
    expression included: it finds the ID text whatever the case, as one word or not.
    """

    ids: tuple[IdMatch, ...] = ()
    names: tuple[str, ...] = ()
    pattern: re.Pattern | None = None
    id_pattern: re.Pattern | None = None  # the regex as typed, for the ID text: no word wrap, case ignored
    excluded_ids: tuple[IdMatch, ...] = ()
    excluded_names: tuple[str, ...] = ()
    match_case: bool = False
    whole_word: bool = False

    @classmethod
    def parse(cls, text: str, regex: bool = False, match_case: bool = False,
              whole_word: bool = False) -> FrameQuery:
        if regex:
            if not text.strip():
                return cls()
            try:
                return cls(pattern=re.compile(_name_source(text.strip(), True, whole_word), _flags(match_case)),
                           id_pattern=re.compile(text.strip(), re.IGNORECASE),
                           match_case=match_case, whole_word=whole_word)
            except re.error as error:
                raise QueryError(str(error)) from error
        wanted: tuple[list[IdMatch], list[str]] = ([], [])
        excluded: tuple[list[IdMatch], list[str]] = ([], [])
        for term in re.split(r"[,\s;]+", text.strip()):
            ids, names = excluded if term.startswith("!") else wanted
            term = term.removeprefix("!")
            if not term:
                continue
            bounds = term.split("-", 1)
            parsed = [_HEX_ID.match(part) for part in bounds]
            if all(parsed) and len(bounds) in (1, 2):
                values = [int(match.group(1), 16) for match in parsed]
                if all(value <= 0x1FFFFFFF for value in values):
                    extended = True if any(match.group(2) for match in parsed) else None
                    ids.append(IdMatch(min(values), max(values), extended))
                    continue
            names.append(term if match_case else term.casefold())
        return cls(tuple(wanted[0]), tuple(wanted[1]), None, None, tuple(excluded[0]), tuple(excluded[1]),
                   match_case, whole_word)

    def __bool__(self) -> bool:
        return bool(self.ids or self.names or self.pattern or self.excluded_ids or self.excluded_names)

    @cached_property
    def _name_patterns(self) -> tuple[re.Pattern, ...]:
        return tuple(re.compile(_name_source(term, False, self.whole_word), _flags(self.match_case))
                     for term in self.names)

    @cached_property
    def _excluded_patterns(self) -> tuple[re.Pattern, ...]:
        return tuple(re.compile(_name_source(term, False, self.whole_word), _flags(self.match_case))
                     for term in self.excluded_names)

    def _pattern_hit(self, pair: tuple[int, int], names: dict[tuple[int, int], str],
                     signals: dict[tuple[int, int], tuple[str, ...]]) -> bool:
        """Whether the regex matches the message name, a signal name or the ID text of one (channel, key) pair."""
        return (any(self.pattern.search(text) for text in _texts(pair, names, signals))
                or bool(self.id_pattern.search(format_key(pair[1]))))

    def mask(self, table: FrameTable, rows: np.ndarray, names: dict[tuple[int, int], str],
             signals: dict[tuple[int, int], tuple[str, ...]] | None = None) -> np.ndarray:
        """Boolean mask over ``rows``; ``names`` maps (channel, message key) to a message name and ``signals`` to
        the names of its signals."""
        if not self:
            return np.ones(len(rows), np.bool_)
        signals = signals or {}
        if self.pattern is not None:
            pairs = pair_keys(table, rows)
            unique, inverse = np.unique(pairs, return_inverse=True)
            wanted = np.asarray([self._pattern_hit(_split_pair(int(pair)), names, signals) for pair in unique],
                                np.bool_)
            return wanted[inverse] if len(unique) else np.zeros(len(rows), np.bool_)
        if self.ids or self.names:
            hit = self._matches(table, rows, names, signals, self.ids, self._name_patterns)
        else:
            hit = np.ones(len(rows), np.bool_)  # only exclusions
        if self.excluded_ids or self.excluded_names:
            hit &= ~self._matches(table, rows, names, signals, self.excluded_ids, self._excluded_patterns)
        return hit

    @staticmethod
    def _matches(table: FrameTable, rows: np.ndarray, names: dict[tuple[int, int], str],
                 signals: dict[tuple[int, int], tuple[str, ...]], id_terms: tuple[IdMatch, ...],
                 name_terms: tuple[re.Pattern, ...]) -> np.ndarray:
        """The rows any of the terms matches."""
        hit = np.zeros(len(rows), np.bool_)
        ids = table.arbitration_id[rows]
        extended = table.has_flag(FLAG_EXTENDED)[rows]
        for match in id_terms:
            term = (ids >= match.low) & (ids <= match.high)
            if match.extended is not None:
                term &= extended == match.extended
            hit |= term
        if name_terms and len(rows):
            pairs = pair_keys(table, rows)
            unique, inverse = np.unique(pairs, return_inverse=True)
            wanted = np.asarray(
                [
                    any(term.search(text) for term in name_terms
                        for text in _texts(_split_pair(int(pair)), names, signals))
                    for pair in unique
                ],
                np.bool_,
            )
            hit |= wanted[inverse]
        return hit


def _flags(match_case: bool) -> int:
    return 0 if match_case else re.IGNORECASE


def _name_source(text: str, regex: bool, whole_word: bool) -> str:
    """The regular expression of a name term: the text itself or its escape, optionally a whole word."""
    source = text if regex else re.escape(text)
    return rf"(?<!\w)(?:{source})(?!\w)" if whole_word else source


def _texts(pair: tuple[int, int], names: dict[tuple[int, int], str],
           signals: dict[tuple[int, int], tuple[str, ...]]) -> tuple[str, ...]:
    """What a name term is looked for in: the message name and the names of its signals."""
    name = names.get(pair, "")
    return (name, *signals.get(pair, ())) if name else ()


@dataclass(frozen=True)
class FrameFilter:
    query: FrameQuery = FrameQuery()
    channels: frozenset[int] = frozenset()
    # "all", "rx" or "tx"
    direction: str = "all"
    include_errors: bool = True
    include_remote: bool = True
    # Indexes of the measurement sources to keep; empty keeps all of them.
    sources: frozenset[int] = frozenset()
    # The signal condition as typed, and the frames it passes (a mask over the frame table, from
    # ``canlog.condition.evaluate``); only the text takes part in comparisons.
    condition: str = ""
    frames: np.ndarray | None = field(default=None, compare=False)

    def mask(self, table: FrameTable, rows: np.ndarray, names: dict[tuple[int, int], str],
             sources: np.ndarray | None = None,
             signals: dict[tuple[int, int], tuple[str, ...]] | None = None) -> np.ndarray:
        flags = table.flags[rows]
        keep = self.query.mask(table, rows, names, signals)
        if self.channels:
            keep &= np.isin(table.channel[rows], np.fromiter(self.channels, np.int64))
        if self.sources and sources is not None:
            keep &= np.isin(sources[rows], np.fromiter(self.sources, np.int64))
        if self.frames is not None:
            keep &= self.frames[rows]
        if self.direction == "rx":
            keep &= (flags & FLAG_RX) != 0
        elif self.direction == "tx":
            keep &= (flags & FLAG_RX) == 0
        if not self.include_errors:
            keep &= (flags & FLAG_ERROR) == 0
        if not self.include_remote:
            keep &= (flags & FLAG_REMOTE) == 0
        return keep


@njit
def _pair_keys(channel, ids, flags):
    keys = np.empty(len(ids), np.int64)
    for i in range(len(ids)):
        keys[i] = (np.int64(channel[i]) << 33) | np.int64(ids[i]) | (np.int64(flags[i] & FLAG_EXTENDED) << 31)
    return keys


def pair_keys(table: FrameTable, rows: np.ndarray | None = None) -> np.ndarray:
    """``channel << 33 | message key`` per frame: one value per (channel, ID, IDE)."""
    if rows is None:
        return _pair_keys(table.channel, table.arbitration_id, table.flags)
    return _pair_keys(table.channel[rows], table.arbitration_id[rows], table.flags[rows])


def _split_pair(pair: int) -> tuple[int, int]:
    return pair >> 33, pair & 0xFFFFFFFF


@njit
def _assign_codes(pairs):
    """Number the distinct values of ``pairs`` in first-seen order with one open-addressing hash pass.

    Returns ``(codes, values)``: ``values[codes[i]] == pairs[i]``. Pair keys are
    never negative, so ``-1`` marks a free slot.
    """
    n = len(pairs)
    bits = 10
    size = 1 << bits
    table_keys = np.full(size, -1, np.int64)
    table_codes = np.zeros(size, np.int64)
    values = np.empty(1024, np.int64)
    codes = np.empty(n, np.int32)
    count = 0
    multiplier = np.uint64(0x9E3779B97F4A7C15)
    for i in range(n):
        pair = pairs[i]
        slot = np.int64((np.uint64(pair) * multiplier) >> np.uint64(64 - bits))
        mask = size - 1
        while True:
            key = table_keys[slot]
            if key == pair:
                codes[i] = table_codes[slot]
                break
            if key == -1:
                if count == len(values):
                    grown = np.empty(count * 2, np.int64)
                    grown[:count] = values[:count]
                    values = grown
                table_keys[slot] = pair
                table_codes[slot] = count
                values[count] = pair
                codes[i] = count
                count += 1
                if count * 2 > size:
                    bits += 1
                    size = 1 << bits
                    mask = size - 1
                    table_keys = np.full(size, -1, np.int64)
                    table_codes = np.zeros(size, np.int64)
                    for code in range(count):
                        moved = values[code]
                        place = np.int64((np.uint64(moved) * multiplier) >> np.uint64(64 - bits))
                        while table_keys[place] != -1:
                            place = (place + 1) & mask
                        table_keys[place] = moved
                        table_codes[place] = code
                break
            slot = (slot + 1) & mask
    return codes, values[:count].copy()


@njit
def _combined_key(times, starts, origin, stride):
    """``row * stride + (time - origin)`` per sorted frame, ``starts`` being each row's first slot."""
    key = np.empty(len(times), np.int64)
    for row in range(len(starts)):
        end = starts[row + 1] if row + 1 < len(starts) else len(times)
        base = row * stride - origin
        for i in range(starts[row], end):
            key[i] = base + times[i]
    return key


@njit
def group_by_code(codes, rows, time_ns, count):
    """Stable counting sort of ``rows`` by ``codes[rows]`` (all below ``count``) in one pass.

    ``codes`` and ``time_ns`` are per frame of the log, ``rows`` the frames to
    group. Returns ``(sorted_rows, sorted_times, starts)``: ``sorted_times`` are
    the frame times in that order and ``starts[c]`` is the first slot of code
    ``c``; rows with equal codes keep their input order.
    """
    n = len(rows)
    starts = np.zeros(count + 1, np.int64)
    for i in range(n):
        starts[codes[rows[i]] + 1] += 1
    for code in range(count):
        starts[code + 1] += starts[code]
    cursor = starts[:count].copy()
    sorted_rows = np.empty(n, np.int64)
    sorted_times = np.empty(n, np.int64)
    for i in range(n):
        row = rows[i]
        code = codes[row]
        slot = cursor[code]
        sorted_rows[slot] = row
        sorted_times[slot] = time_ns[row]
        cursor[code] = slot + 1
    return sorted_rows, sorted_times, starts


def dense_pair_codes(pairs: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """``(codes, values)`` for ``pairs``: ``values`` are the distinct pairs, sorted ascending.

    ``values[codes[i]] == pairs[i]``. ``codes`` is ``uint16`` up to 65 535
    distinct pairs and ``uint32`` beyond. One hash pass over the frames; only
    the distinct values are sorted, never the whole array.
    """
    pairs = np.ascontiguousarray(pairs, dtype=np.int64)
    if not len(pairs):
        return np.zeros(0, np.uint16), np.zeros(0, np.int64)
    first_seen_codes, first_seen = _assign_codes(pairs)
    order = np.argsort(first_seen)
    rank = np.empty(len(order), np.int64)
    rank[order] = np.arange(len(order), dtype=np.int64)
    dtype = np.uint16 if len(order) <= 0xFFFF else np.uint32
    return rank.astype(dtype)[first_seen_codes], first_seen[order]


@dataclass(frozen=True)
class MessageStats:
    channel: int
    key: int
    name: str
    count: int
    first_s: float
    last_s: float
    cycle_min_ms: float | None
    cycle_avg_ms: float | None
    cycle_max_ms: float | None


class FrameSet(Protocol):
    """What a :class:`LogView` reads: frames and the reader's notes about them.

    A :class:`~can_toolbox.canlog.reader.LogFile` is one, and so is the
    :class:`~can_toolbox.canlog.measurement.MeasuredLog` a measurement builds from several.
    """

    frames: FrameTable
    warnings: tuple[str, ...]


def _next_hit(matched: np.ndarray, start: int, forward: bool, where: np.ndarray | None) -> int:
    """Index of the next ``True`` after ``start`` (wrapping round the ends), or -1; ``where`` limits it."""
    if where is not None:
        matched = matched & np.asarray(where, np.bool_)
    hits = np.flatnonzero(matched)
    if not len(hits):
        return -1
    if forward:
        later = hits[hits > start]
        return int(later[0] if len(later) else hits[0])
    earlier = hits[hits < start]
    return int(earlier[-1] if len(earlier) else hits[-1])


class LogView:
    """Time-ordered rows of a log with an optional filter.

    ``order`` sorts frames by timestamp (stable, so equal stamps keep file
    order); ``rows`` is the filtered subset that a trace window lists.
    """

    def __init__(self, log: FrameSet, database: LogDatabase | None = None) -> None:
        self.log = log
        self.frames = log.frames
        # Per frame, the measurement source it came from; None for a plain log or a single source.
        self.sources: np.ndarray | None = getattr(log, "source", None)
        # Without a source column every frame comes from the one member of the build (not always source 0).
        members = getattr(log, "members", ())
        self._sole_source = int(members[0]) if members else 0
        self.database = LogDatabase() if database is None else database  # one with only errors is falsy, not absent
        times = self.frames.time_ns
        if len(times) < 2 or bool(np.all(times[1:] >= times[:-1])):
            self.order = np.arange(len(times), dtype=np.int64)
            self.row_times = times
        else:
            self.order = np.argsort(times, kind="stable").astype(np.int64)
            self.row_times = times[self.order]
        # The time of every frame in ``order``: ``row_times`` as built, before any filter (find_event looks here).
        self.order_times = self.row_times
        self._pairs = pair_keys(self.frames)
        # Dense codes: pair_values[pair_codes[i]] == _pairs[i]; pair_values is sorted.
        self.pair_codes, self.pair_values = dense_pair_codes(self._pairs)
        self._names: dict[tuple[int, int], str] = {}
        self._signal_names: dict[tuple[int, int], tuple[str, ...]] = {}
        self.set_database(self.database)
        self.filter = FrameFilter()
        self.rows = self.order
        # (frames, what was worked out from them); see message_rows and message_counts.
        self._message_rows: tuple | None = None
        self._message_counts: tuple | None = None

    def message_rows(self) -> dict[int, np.ndarray]:
        """The data-frame rows of each message key, in file order; sorted once per frame table, whatever the DBCs."""
        if self._message_rows is None or self._message_rows[0] is not self.frames:
            self._message_rows = (self.frames, rows_by_message(self.frames))
        return self._message_rows[1]

    def message_counts(self) -> dict[tuple[int, int], int]:
        """``{(channel, message key): data frames}``, by channel then key; counted once per frame table."""
        if self._message_counts is None or self._message_counts[0] is not self.frames:
            data = (self.frames.flags & (FLAG_ERROR | FLAG_REMOTE)) == 0
            counts = np.bincount(self.pair_codes[data], minlength=len(self.pair_values))
            self._message_counts = (self.frames, {
                _split_pair(pair): count for pair, count in zip(self.pair_values.tolist(), counts.tolist()) if count})
        return self._message_counts[1]

    def prepare_signals(self) -> None:
        """Work out what plotting needs of every frame, so a worker does it and not the first use on screen."""
        self.message_rows()
        self.message_counts()

    @property
    def origin_ns(self) -> int:
        return int(self.frames.time_ns[self.order[0]]) if len(self.order) else 0

    def set_database(self, database: LogDatabase) -> None:
        self.database = database
        self._names = {}
        self._signal_names = {}
        for pair in self.pair_values.tolist():
            channel, key = _split_pair(pair)
            name = database.message_name(key, channel) if database else ""
            if name:
                self._names[(channel, key)] = name
                self._signal_names[(channel, key)] = database.signal_names(key, channel)

    def has_described_messages(self) -> bool:
        """Whether an assigned database describes at least one data frame on the channel it was seen on."""
        return any(pair in self._names for pair in self.message_counts())

    def undescribed_keys(self) -> list[int]:
        """Message keys seen on a channel where no assigned database describes them, sorted.

        Error and remote frames have no message key and are not counted.
        """
        return sorted({key for channel, key in self.message_counts() if (channel, key) not in self._names})

    def message_name(self, row: int) -> str:
        channel, key = _split_pair(int(self._pairs[row]))
        return self._names.get((channel, key), "")

    def apply(self, frame_filter: FrameFilter) -> np.ndarray:
        self.filter = frame_filter
        keep = frame_filter.mask(self.frames, self.order, self._names, self.sources, self._signal_names)
        self.rows = self.order[keep]
        self.row_times = self.frames.time_ns[self.rows]
        return self.rows

    def source_of(self, row: int) -> int:
        """Index (into the measurement's sources) of the source a frame-table row came from; 0 for a plain log."""
        return self._sole_source if self.sources is None else int(self.sources[row])

    def find(self, query: FrameQuery, start: int, forward: bool = True, rows: np.ndarray | None = None,
             where: np.ndarray | None = None) -> int:
        """Position in ``rows`` (default :attr:`rows`) of the next match after ``start`` (wrapping), or -1.

        ``where`` (a mask over ``rows``) limits the search, e.g. to rows that show a frame.
        """
        rows = self.rows if rows is None else np.asarray(rows)
        if not query or not len(rows):
            return -1
        return _next_hit(query.mask(self.frames, rows, self._names, self._signal_names), start, forward, where)

    def find_in_mask(self, frames: np.ndarray, start: int, forward: bool = True, rows: np.ndarray | None = None,
                     where: np.ndarray | None = None) -> int:
        """Like :meth:`find` for a mask over the frame table (a signal condition's result)."""
        rows = self.rows if rows is None else np.asarray(rows)
        if not len(rows):
            return -1
        return _next_hit(np.asarray(frames, np.bool_)[rows], start, forward, where)

    def position_at_time(self, time_ns: int) -> int:
        """Position in :attr:`rows` of the last frame at or before ``time_ns`` (0 when none)."""
        return max(int(np.searchsorted(self.row_times, time_ns, side="right")) - 1, 0)

    def fixed_index(self) -> FixedIndex:
        """A fixed-position trace over the filtered rows: one row per channel and ID."""
        return FixedIndex.from_codes(self.frames.time_ns, self.rows, self.pair_codes, self.pair_values)

    def statistics(self) -> list[MessageStats]:
        rows = self.rows
        if not len(rows):
            return []
        data_rows = rows[frame_keys(self.frames)[rows] >= 0]
        pairs = self._pairs[data_rows]
        order = np.lexsort((self.frames.time_ns[data_rows], pairs))
        sorted_rows = data_rows[order]
        sorted_pairs = pairs[order]
        times = self.frames.time_ns[sorted_rows]
        bounds = np.flatnonzero(np.diff(sorted_pairs)) + 1
        starts = np.concatenate(([0], bounds))
        ends = np.concatenate((bounds, [len(sorted_rows)]))
        origin = self.origin_ns
        result = []
        for start, end in zip(starts, ends):
            channel, key = _split_pair(int(sorted_pairs[start]))
            span = times[start:end]
            gaps = np.diff(span) / 1e6
            result.append(
                MessageStats(
                    channel=channel,
                    key=key,
                    name=self._names.get((channel, key), ""),
                    count=int(end - start),
                    first_s=(int(span[0]) - origin) / 1e9,
                    last_s=(int(span[-1]) - origin) / 1e9,
                    cycle_min_ms=float(gaps.min()) if len(gaps) else None,
                    cycle_avg_ms=float(gaps.mean()) if len(gaps) else None,
                    cycle_max_ms=float(gaps.max()) if len(gaps) else None,
                )
            )
        return result


class FixedIndex:
    """Fixed-position trace rows: one per (channel, ID), in channel, IDE and ID order.

    :meth:`rows_at` answers which frame each row shows at a moment: the newest
    one at or before it. Built once per filter, so moving the cursor costs one
    binary search per row, not a pass over the log.
    """

    def __init__(self, time_ns: np.ndarray, rows: np.ndarray, pairs: np.ndarray) -> None:
        rows = np.asarray(rows, np.int64)
        # Rows arrive in time order; a stable sort by pair keeps that order inside each pair.
        order = np.argsort(pairs, kind="stable")
        sorted_pairs = np.asarray(pairs)[order]
        unique, starts = np.unique(sorted_pairs, return_index=True)
        self._build(time_ns, rows[order], unique, starts)

    @classmethod
    def from_codes(cls, time_ns: np.ndarray, rows: np.ndarray, codes: np.ndarray, values: np.ndarray) -> FixedIndex:
        """Same index from dense pair codes: ``values[codes[row]]`` is the pair of frame ``row``, ``values`` ascending.

        ``codes`` and ``time_ns`` cover every frame of the log, ``rows`` the ones shown (in time order).

        One counting-sort pass groups the rows by code, keeping time order inside a code.
        """
        rows = np.asarray(rows, np.int64)
        # Numba does not check bounds: a caller's mistake must raise here, not read out of range.
        if len(rows) and (int(rows.min()) < 0 or int(rows.max()) >= len(codes) or int(rows.max()) >= len(time_ns)):
            raise ValueError("rows must index the frames that codes and time_ns cover")
        if len(rows) and int(np.max(np.asarray(codes)[rows])) >= len(values):
            raise ValueError("codes must be below len(values)")
        sorted_rows, sorted_times, bounds = group_by_code(
            np.ascontiguousarray(codes), rows, np.ascontiguousarray(time_ns, dtype=np.int64), len(values)
        )
        present = bounds[1:] > bounds[:-1]
        index = cls.__new__(cls)
        index._build(None, sorted_rows, np.asarray(values)[present], bounds[:-1][present], sorted_times)
        return index

    def _build(self, time_ns, sorted_rows: np.ndarray, pairs: np.ndarray, starts: np.ndarray,
               times: np.ndarray | None = None) -> None:
        self._rows = sorted_rows
        self.pairs = pairs
        self._starts = starts.astype(np.int64)
        if times is None:
            times = np.asarray(time_ns)[self._rows].astype(np.int64)
        self._times = times
        count = len(self.pairs)
        self._key = None
        if count and len(times):
            # Every row's times ascend, so its first and last frame bound the log.
            ends = np.append(self._starts[1:], len(times))
            self._origin = int(times[self._starts].min())
            self._span = int(times[ends - 1].max()) - self._origin + 1
            if count * (self._span + 1) < 2**62:
                # One sorted key over (row, time) answers every row in one search.
                self._key = _combined_key(times, self._starts, self._origin, self._span + 1)

    def __len__(self) -> int:
        return len(self.pairs)

    def first_rows(self) -> np.ndarray:
        """The first frame of every row; what a row shows before its frame appears."""
        return self._rows[self._starts] if len(self.pairs) else np.zeros(0, np.int64)

    def rows_at(self, time_ns: int) -> tuple[np.ndarray, np.ndarray]:
        """``(rows, present)``: the newest frame at or before ``time_ns`` per row.

        A row whose first frame comes later is not ``present``; it carries that
        first frame so the row can still name its message.
        """
        count = len(self.pairs)
        if not count:
            return np.zeros(0, np.int64), np.zeros(0, np.bool_)
        ends = np.append(self._starts[1:], len(self._rows))
        if self._key is not None:
            local = min(max(int(time_ns) - self._origin, -1), self._span)
            queries = np.arange(count, dtype=np.int64) * (self._span + 1) + local
            positions = np.searchsorted(self._key, queries, side="right") - 1
        else:
            positions = np.asarray([
                start + int(np.searchsorted(self._times[start:end], time_ns, side="right")) - 1
                for start, end in zip(self._starts.tolist(), ends.tolist())
            ], np.int64)
        present = (positions >= self._starts) & (positions < ends)
        return np.where(present, self._rows[np.clip(positions, 0, len(self._rows) - 1)],
                        self._rows[self._starts]), present


def format_id(arbitration_id: int, extended: bool) -> str:
    """Hex identifier in CANoe notation: extended IDs carry an ``x`` suffix."""
    return f"{arbitration_id:X}x" if extended else f"{arbitration_id:X}"


def format_key(key: int) -> str:
    return format_id(key & 0x1FFFFFFF, bool(key & 0x80000000))


def format_data(data: bytes) -> str:
    return data.hex(" ").upper()


def frame_type(flags: int) -> str:
    if flags & FLAG_ERROR:
        return "Error"
    if flags & FLAG_REMOTE:
        return "Remote"
    if flags & FLAG_FD:
        return "CAN FD BRS" if flags & FLAG_BRS else "CAN FD"
    return "CAN"
