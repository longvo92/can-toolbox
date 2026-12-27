"""DBC databases assigned to bus channels, as in a CANoe configuration."""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from can_toolbox.canlog.bitrate import DATA_RANGE, NOMINAL_RANGE, DbcBitrate
from can_toolbox.canlog.decode import MessageCodec, keys_of, message_key

if TYPE_CHECKING:
    from can_toolbox.canlog.table import FrameTable

ALL_CHANNELS = 0

# Parsed cantools databases, shared by every caller (the viewer, the converter): parsing a large DBC takes
# seconds and the same file is parsed again by each rebuild, workspace open and DBC change. The key is the
# file's identity (resolved path, mtime, size, inode, ctime), so an edited or replaced file is parsed again
# even when a copy kept the old mtime and size; a parse error is never stored. A cached database is read-only
# for every caller. A parsed large DBC is big and the cache lives as long as the process: keep few.
DBC_CACHE_SIZE = 8
_Key = tuple[str, int, int, int, int]
_cache: OrderedDict[_Key, Any] = OrderedDict()
_cache_lock = threading.Lock()
# One lock per file being parsed: two threads asking for the same file parse it once.
_parsing: dict[_Key, threading.Lock] = {}


def _cache_key(path: Path) -> _Key:
    resolved = Path(path).resolve()
    stat = resolved.stat()  # a missing file raises FileNotFoundError, like the parser would
    return str(resolved), stat.st_mtime_ns, stat.st_size, stat.st_ino, stat.st_ctime_ns


def _cached(key: _Key) -> Any:
    """The cached database of ``key`` (now the most recently used), or ``None``; hold ``_cache_lock``."""
    database = _cache.get(key)
    if database is not None:
        _cache.move_to_end(key)
    return database


def is_parsed(path: Path) -> bool:
    """True when ``parse_dbc(path)`` would answer from the cache (the file is unchanged since it was parsed)."""
    try:
        key = _cache_key(path)
    except OSError:
        return False
    with _cache_lock:
        return key in _cache


def parse_dbc(path: Path) -> Any:
    """The cantools database of a DBC file, parsed once while the file is unchanged. Do not modify it."""
    key = _cache_key(path)
    with _cache_lock:
        database = _cached(key)
        if database is not None:
            return database
        gate = _parsing.setdefault(key, threading.Lock())
    try:
        with gate:
            with _cache_lock:
                database = _cached(key)
            if database is None:
                import cantools

                database = cantools.database.load_file(str(path), strict=False)
                with _cache_lock:
                    _cache[key] = database
                    while len(_cache) > DBC_CACHE_SIZE:
                        _cache.popitem(last=False)
            return database
    finally:
        with _cache_lock:
            if _parsing.get(key) is gate:
                del _parsing[key]


def clear_dbc_cache() -> None:
    """Forget every parsed database (tests, and callers that must see a file as it is now)."""
    with _cache_lock:
        _cache.clear()


@dataclass(frozen=True)
class DbcAssignment:
    path: Path
    # Bus channel numbered from 1; ALL_CHANNELS applies the DBC to every channel.
    channel: int = ALL_CHANNELS


@dataclass(frozen=True)
class SignalValue:
    name: str
    physical: float | int | None
    raw: int | float | None
    unit: str
    label: str | None


@dataclass
class LogDatabase:
    """Resolve a frame (message key, channel) to its DBC message.

    A DBC assigned to the frame's channel wins over one assigned to all
    channels; within the same scope the earlier assignment wins, like the
    database order in a CANoe configuration.
    """

    assignments: tuple[DbcAssignment, ...] = ()
    errors: tuple[str, ...] = ()
    # The files behind ``errors``: path -> the parser's message.
    failed: dict[Path, str] = field(default_factory=dict)
    # The bus bitrates the DBCs declare (database attributes Baudrate and BaudrateCANFD), in assignment order.
    bitrates: tuple[DbcBitrate, ...] = ()
    # (channel scope, {message key: cantools message}, path) in lookup order.
    _scoped: list[tuple[int, dict[int, Any], Path]] = field(default_factory=list, repr=False)
    _codecs: dict[tuple[int, int], MessageCodec | None] = field(default_factory=dict, repr=False)

    @classmethod
    def load(cls, assignments: Sequence[DbcAssignment], *,
             cancel: Callable[[], bool] | None = None) -> LogDatabase:
        """``cancel`` is asked before each file (parsing one cannot be interrupted) and raises ``ReadCancelled``."""
        scoped: list[tuple[int, dict[int, Any], Path]] = []
        errors: list[str] = []
        failed: dict[Path, str] = {}
        bitrates: list[DbcBitrate] = []
        for assignment in assignments:
            if cancel is not None and cancel():
                from can_toolbox.canlog.blf import ReadCancelled

                raise ReadCancelled("Loading the DBC files was cancelled")
            try:
                database = parse_dbc(assignment.path)
            except Exception as exc:  # cantools raises many parser-specific types
                errors.append(f"{assignment.path.name}: {exc}")
                failed[assignment.path] = str(exc) or type(exc).__name__
                continue
            by_key: dict[int, Any] = {}
            for message in database.messages:
                by_key.setdefault(message_key(message.frame_id, message.is_extended_frame), message)
            scoped.append((assignment.channel, by_key, assignment.path))
            declared = _declared_bitrate(database, assignment)
            if declared is not None:
                bitrates.append(declared)
        # Channel-specific databases are searched first.
        scoped.sort(key=lambda item: item[0] == ALL_CHANNELS)
        return cls(assignments=tuple(assignments), errors=tuple(errors), failed=failed, bitrates=tuple(bitrates), _scoped=scoped)

    def __bool__(self) -> bool:
        return bool(self._scoped)

    def codec(self, key: int, channel: int) -> MessageCodec | None:
        cache_key = (key, channel)
        if cache_key not in self._codecs:
            self._codecs[cache_key] = self._find(key, channel)
        return self._codecs[cache_key]

    def _find(self, key: int, channel: int) -> MessageCodec | None:
        for scope, by_key, _ in self._scoped:
            if scope in (ALL_CHANNELS, channel) and key in by_key:
                return MessageCodec(by_key[key])
        return None

    def source(self, key: int, channel: int) -> Path | None:
        """The DBC file whose message :meth:`codec` returns."""
        for scope, by_key, path in self._scoped:
            if scope in (ALL_CHANNELS, channel) and key in by_key:
                return path
        return None

    def message_name(self, key: int, channel: int) -> str:
        codec = self.codec(key, channel)
        return codec.name if codec is not None else ""

    def signal_names(self, key: int, channel: int) -> tuple[str, ...]:
        """The names of the signals of the message ``key`` on ``channel`` (empty when no DBC describes it)."""
        codec = self.codec(key, channel)
        return tuple(signal.name for signal in codec.message.signals) if codec is not None else ()

    def messages(self) -> Iterable[tuple[int, Any]]:
        """Every (channel scope, cantools message) pair, in lookup order."""
        for scope, by_key, _ in self._scoped:
            for message in by_key.values():
                yield scope, message


def _declared_bitrate(database, assignment: DbcAssignment) -> DbcBitrate | None:
    """The ``Baudrate`` / ``BaudrateCANFD`` database attributes of a DBC; ``None`` when it declares neither.

    A value outside the ranges a CAN bus runs at (some tools write kbit/s) is ignored with a note.
    """
    specifics = getattr(database, "dbc", None)
    attributes = getattr(specifics, "attributes", None) or {}
    definitions = getattr(specifics, "attribute_definitions", None) or {}
    notes: list[str] = []

    def read(name: str, limits: tuple[int, int]) -> int | None:
        attribute = attributes.get(name)
        if attribute is None:
            # CANdb++ writes no BA_ line for a value equal to the default (BA_DEF_DEF_): that is the value.
            # A default outside the range (often 0: "not set") says nothing and is not worth a note.
            default = getattr(definitions.get(name), "default_value", None)
            try:
                value = int(default)
            except (TypeError, ValueError):
                return None
            return value if limits[0] <= value <= limits[1] else None
        try:
            value = int(attribute.value)
        except (TypeError, ValueError):
            notes.append(f"{name} {attribute.value!r} is not a number")
            return None
        if not limits[0] <= value <= limits[1]:
            notes.append(f"{name} {value} is outside {limits[0]}-{limits[1]} bit/s")
            return None
        return value

    nominal = read("Baudrate", NOMINAL_RANGE)
    data = read("BaudrateCANFD", DATA_RANGE)
    if nominal is not None and data is not None and data < nominal:
        notes.append(f"BaudrateCANFD {data} is below Baudrate {nominal}")
        data = None
    if nominal is None and data is None and not notes:
        return None
    return DbcBitrate(assignment.channel, assignment.path.name, nominal, data, "; ".join(notes))


def decode_frame(codec: MessageCodec, data: bytes) -> list[SignalValue]:
    """Decode one frame for display: physical value, raw value and value-table label.

    A frame cantools cannot decode returns no signals rather than raising.
    """
    message = codec.message
    try:
        raw = message.decode(data, decode_choices=False, scaling=False, allow_truncated=True)
        physical = message.decode(data, decode_choices=False, scaling=True, allow_truncated=True)
    except Exception:
        return []
    values = []
    for signal in message.signals:
        if signal.name not in physical:
            continue
        raw_value = raw.get(signal.name)
        choices = signal.conversion.choices or {}
        label = choices.get(raw_value)
        values.append(
            SignalValue(
                name=signal.name,
                physical=physical[signal.name],
                raw=raw_value,
                unit=signal.unit or "",
                label=str(label) if label is not None else None,
            )
        )
    return values


def signal_counts(frames: FrameTable, rows: np.ndarray, database: LogDatabase,
                  cancel: Callable[[], bool] | None = None) -> np.ndarray:
    """Number of signal rows each frame of ``rows`` expands to: ``len(decode_frame(codec, data))`` (int64).

    The count depends only on the frame's message (channel and key), its length and, for a multiplexed
    message, the bytes that carry the multiplexer signals. One frame per such class is decoded and its
    count shared, so the cost follows the number of classes, not of frames. Error and remote frames and
    frames without a DBC message count 0. ``cancel`` is polled per message and raises ``ReadCancelled``.
    """
    from can_toolbox.canlog.blf import ReadCancelled

    rows = np.asarray(rows, np.int64)
    counts = np.zeros(len(rows), np.int64)
    if not len(rows) or not database or not len(frames.payload):
        return counts
    keys = keys_of(frames.arbitration_id[rows], frames.flags[rows])
    data_frames = np.flatnonzero(keys >= 0)
    if not len(data_frames):
        return counts
    pairs = (frames.channel[rows[data_frames]].astype(np.int64) << 32) | keys[data_frames]
    unique, inverse = np.unique(pairs, return_inverse=True)
    # The frames of each (channel, message), without scanning every frame once per message.
    grouped = np.argsort(inverse, kind="stable")
    bounds = np.concatenate(([0], np.cumsum(np.bincount(inverse, minlength=len(unique)))))
    offsets, payload = frames.offsets, frames.payload
    for number, pair in enumerate(unique.tolist()):
        if cancel is not None and cancel():
            raise ReadCancelled("Expanding cancelled")
        codec = database.codec(pair & 0xFFFFFFFF, pair >> 32)
        if codec is None:
            continue
        members = data_frames[grouped[bounds[number]:bounds[number + 1]]]
        message_rows = rows[members]
        starts = offsets[message_rows]
        lengths = offsets[message_rows + 1] - starts
        # One class per distinct (length, multiplexer bytes): packed into one integer to find them fast.
        mux_bytes = codec.multiplexer_bytes()
        if len(mux_bytes) > 6:
            columns = [lengths] + [np.where(lengths > byte, payload[np.minimum(starts + byte, len(payload) - 1)], 0)
                                   for byte in mux_bytes]
            _, first, which = np.unique(np.column_stack(columns).astype(np.int64), axis=0,
                                        return_index=True, return_inverse=True)
        else:
            code = lengths.astype(np.int64)
            for byte in mux_bytes:
                value = np.where(lengths > byte, payload[np.minimum(starts + byte, len(payload) - 1)], 0)
                code = (code << 8) | value.astype(np.int64)
            _, first, which = np.unique(code, return_index=True, return_inverse=True)
        per_class = np.array([len(decode_frame(codec, frames.data(int(message_rows[index]))))
                              for index in first.tolist()], np.int64)
        counts[members] = per_class[np.asarray(which).reshape(-1)]
    return counts


__all__ = ["ALL_CHANNELS", "DbcAssignment", "LogDatabase", "SignalValue", "decode_frame", "message_key",
           "signal_counts"]
