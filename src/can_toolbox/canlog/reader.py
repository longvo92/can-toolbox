"""Open a CAN log of any supported format as a :class:`LogFile`."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from can_toolbox.canlog.blf import CancelCallback, ProgressCallback, ReadCancelled, read_blf
from can_toolbox.canlog.markers import Marker
from can_toolbox.canlog.table import (
    FLAG_BRS,
    FLAG_ERROR,
    FLAG_ESI,
    FLAG_EXTENDED,
    FLAG_FD,
    FLAG_REMOTE,
    FLAG_RX,
    FrameTable,
    channel_counts,
)

SUPPORTED_SUFFIXES = (".blf", ".asc", ".mf4", ".trc", ".log", ".csv")
# What ``LogFile.format`` reports per suffix; BLF and CSV are named by their readers.
_FORMAT_NAMES = {".asc": "ASC", ".trc": "TRC", ".log": "candump"}
# "can0", "vcan1", "slcan2": the bus number the interface name ends with.
_TRAILING_NUMBER = re.compile(r"(\d+)$")


@dataclass(frozen=True)
class FolderListing:
    """The log files found in a folder: ``files`` sorted by path, their ``total_bytes``, and unreadable folders."""

    files: tuple[Path, ...] = ()
    total_bytes: int = 0
    errors: tuple[str, ...] = ()
    # True when the scan stopped at ``limit`` files: ``files`` is then only the first ones found.
    truncated: bool = False


def find_logs(folder: str | Path, recursive: bool = False, limit: int | None = None) -> FolderListing:
    """List the files of ``folder`` that :func:`open_log` can read, optionally including subfolders.

    Suffixes match without regard to case; other files and folders are skipped. The result is sorted
    by path (case-insensitive) so a listing is stable. A subfolder that cannot be read is reported in
    ``errors`` and the rest is still listed; ``folder`` itself must be a folder (``NotADirectoryError``)
    that can be read (``OSError``). Folder links (symlinks and Windows junctions) are not followed.
    With ``limit`` the scan stops after that many log files and says so in ``truncated``.
    """
    root = Path(folder)
    if not root.is_dir():
        raise NotADirectoryError(f"Not a folder: {root}")
    errors: list[str] = []
    found: list[Path] = []
    truncated = False

    def supported(path: Path) -> bool:
        return path.suffix.lower() in SUPPORTED_SUFFIXES

    if recursive:
        def failed(error: OSError) -> None:
            errors.append(f"{error.filename}: {error.strerror or error}")

        is_junction = getattr(os.path, "isjunction", lambda _path: False)
        for current, folders, names in os.walk(root, onerror=failed):
            folders[:] = [name for name in folders if not is_junction(os.path.join(current, name))]
            found.extend(path for path in (Path(current) / name for name in names) if supported(path))
            if limit is not None and len(found) > limit:
                truncated = True
                break
    else:
        with os.scandir(root) as entries:
            found.extend(path for path in (Path(entry.path) for entry in entries if entry.is_file())
                         if supported(path))
        truncated = limit is not None and len(found) > limit
    files = sorted(found, key=lambda path: str(path).casefold())
    if truncated:
        files = files[:limit]
    total = 0
    for path in files:
        try:
            total += path.stat().st_size
        except OSError as exc:
            errors.append(f"{path}: {exc.strerror or exc}")
    return FolderListing(tuple(files), total, tuple(errors), truncated)


@dataclass(frozen=True)
class LogFile:
    path: Path
    frames: FrameTable
    format: str
    # Human-readable notes about content the reader could not represent.
    warnings: tuple[str, ...] = field(default_factory=tuple)
    # Frames per channel in the file.
    channel_counts: dict[int, int] = field(default_factory=dict)
    # Global markers of the file, sorted by time.
    markers: tuple[Marker, ...] = ()


def open_log(
    path: Path | str,
    progress: ProgressCallback | None = None,
    cancel: CancelCallback | None = None,
) -> LogFile:
    """Read a log from its file: every frame of every channel."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        raise ValueError(f"Unsupported log format {path.suffix!r}; expected one of {', '.join(SUPPORTED_SUFFIXES)}")
    frames, format_name, warnings, markers = _read(path, suffix, progress, cancel)
    return LogFile(path, frames, format_name, warnings, channel_counts(frames.channel), markers)


def _read(path, suffix, progress, cancel):
    """Frames, format name, warnings and markers of the file."""
    if suffix == ".blf":
        frames, info = read_blf(path, progress=progress, cancel=cancel)
        warnings = []
        if info.skipped_objects:
            warnings.append(f"Skipped non-CAN objects: {info.skipped_summary()}")
        if info.trailing_bytes:
            warnings.append(f"Ignored {info.trailing_bytes} bytes of an incomplete last object")
        markers = tuple(sorted(info.markers, key=lambda marker: marker.time_ns))
        return frames, "BLF", tuple(warnings), markers
    if suffix == ".mf4":
        from can_toolbox.canlog.mf4 import read_mf4

        frames, warnings = read_mf4(path, progress=progress, cancel=cancel)
        return frames, "MF4", warnings, ()
    if suffix == ".csv":
        from can_toolbox.canlog.csv_log import is_css_csv, is_python_can_csv, read_css_csv, read_csv

        if is_python_can_csv(path):
            frames = read_with_python_can(path, progress=progress, cancel=cancel)
        elif is_css_csv(path):
            frames = read_css_csv(path, progress=progress, cancel=cancel)
        else:
            frames = read_csv(path, progress=progress, cancel=cancel)
        format_name = "CSV"
    else:
        # python-can parses ASC text, PEAK TRC traces and candump logs.
        frames = read_with_python_can(path, progress=progress, cancel=cancel)
        format_name = _FORMAT_NAMES[suffix]
    return frames, format_name, (), ()


def frames_from_messages(messages, start_time: float | None = None) -> FrameTable:
    """Build a table from python-can ``Message`` objects (any iterable)."""
    time_s: list[float] = []
    ids: list[int] = []
    channels: list[int] = []
    dlcs: list[int] = []
    flags: list[int] = []
    lengths: list[int] = []
    chunks: list[bytes] = []
    # candump and TRC name their bus instead of numbering it; give each name a number
    # of its own so a multi-bus log does not collapse onto one channel.
    named_channels: dict[str, int] = {}
    for message in messages:
        time_s.append(float(message.timestamp))
        ids.append(int(message.arbitration_id))
        channels.append(_channel_number(message.channel, named_channels))
        data = bytes(message.data)
        chunks.append(data)
        lengths.append(len(data))
        dlcs.append(_dlc_code(message, len(data)))
        flags.append(
            (FLAG_EXTENDED if message.is_extended_id else 0)
            | (FLAG_FD if message.is_fd else 0)
            | (FLAG_BRS if message.bitrate_switch else 0)
            | (FLAG_ESI if message.error_state_indicator else 0)
            | (FLAG_REMOTE if message.is_remote_frame else 0)
            | (FLAG_ERROR if message.is_error_frame else 0)
            | (FLAG_RX if message.is_rx else 0)
        )
    seconds = np.asarray(time_s, np.float64)
    origin = float(seconds.min()) if start_time is None and len(seconds) else (start_time or 0.0)
    offsets = np.zeros(len(lengths) + 1, np.int64)
    np.cumsum(lengths, out=offsets[1:])
    return FrameTable(
        time_ns=np.rint((seconds - origin) * 1e9).astype(np.int64),
        arbitration_id=np.asarray(ids, np.uint32),
        channel=np.asarray(channels, np.uint16),
        dlc=np.asarray(dlcs, np.uint8),
        flags=np.asarray(flags, np.uint8),
        offsets=offsets,
        payload=np.frombuffer(b"".join(chunks), np.uint8).copy(),
        start_time=origin,
    )


def _channel_number(channel, named: dict[str, int]) -> int:
    """Vector-style 1-based channel; 0 when the log does not say which bus."""
    if isinstance(channel, (int, np.integer)) and not isinstance(channel, bool):
        return int(channel) + 1 if channel >= 0 else 0
    if channel is None:
        return 0
    name = str(channel).strip()
    if not name:
        return 0
    if name in named:
        return named[name]
    # candump names its bus, and the name carries the number: can0 is the first
    # bus, vcan1 the second. A name without one is numbered in order of appearance,
    # skipping whatever the numbered names have already claimed.
    numbered = _TRAILING_NUMBER.search(name)
    if numbered:
        return named.setdefault(name, int(numbered.group(1)) + 1)
    taken = set(named.values())
    free = 1
    while free in taken:
        free += 1
    return named.setdefault(name, free)


def _dlc_code(message, length: int) -> int:
    from can.util import len2dlc

    # python-can reports CAN FD "dlc" as a byte count; tables keep the DLC code.
    if message.is_fd:
        return len2dlc(length)
    return int(message.dlc)


def read_with_python_can(
    path: Path,
    progress: ProgressCallback | None = None,
    cancel: CancelCallback | None = None,
) -> FrameTable:
    import can

    total = max(path.stat().st_size, 1)

    def messages():
        # ASC: absolute times from the file's "date" line, like CANoe shows them.
        options = {"relative_timestamp": False} if path.suffix.lower() == ".asc" else {}
        with can.LogReader(str(path), **options) as reader:
            for index, message in enumerate(reader):
                if index % 50000 == 0:
                    if cancel is not None and cancel():
                        raise ReadCancelled(f"Reading cancelled: {path}")
                    if progress is not None and hasattr(reader, "file"):
                        try:
                            progress(min(reader.file.tell(), total), total)
                        except (OSError, ValueError):
                            pass
                yield message

    table = frames_from_messages(messages())
    if progress is not None:
        progress(total, total)
    return table
