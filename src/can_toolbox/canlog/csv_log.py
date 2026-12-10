"""Read the CSV the Export window writes, python-can's own CSV and the CANedge/CANsub CSV.

The formats share a suffix and nothing else, so the header row decides which
reader runs. Our own columns match the trace, which makes a cut readable in a
spreadsheet and openable again here.
"""

from __future__ import annotations

import csv
import math
from pathlib import Path

import numpy as np

from can_toolbox.canlog.blf import CancelCallback, ProgressCallback, ReadCancelled
from can_toolbox.canlog.table import (
    FLAG_BRS,
    FLAG_ERROR,
    FLAG_ESI,
    FLAG_EXTENDED,
    FLAG_FD,
    FLAG_REMOTE,
    FLAG_RX,
    FrameTable,
)

# What ``canlog.export`` writes. ESI is not among them, so it cannot be read back.
COLUMNS = ("Time", "Timestamp", "Channel", "ID", "Extended", "Dir", "Type", "DLC", "Length", "Data")
# python-can's own CSV, which ``can.CSVReader`` parses.
PYTHON_CAN_COLUMNS = ("timestamp", "arbitration_id", "extended", "remote", "error", "dlc", "data")
# The raw CAN CSV of CSS Electronics' CANedge (mdf2csv) and CANsub, separated by semicolons.
CSS_COLUMNS = ("TimestampEpoch", "BusChannel", "ID", "IDE", "DLC", "DataLength", "Dir", "EDL", "BRS", "ESI", "RTR",
               "DataBytes")

_TYPE_FLAGS = {
    "CAN": 0,
    "CAN FD": FLAG_FD,
    "CAN FD BRS": FLAG_FD | FLAG_BRS,
    "Remote": FLAG_REMOTE,
    "Error": FLAG_ERROR,
}


def is_python_can_csv(path: Path) -> bool:
    """Whether the file carries python-can's header instead of ours."""
    return _header(path) == list(PYTHON_CAN_COLUMNS)


def is_css_csv(path: Path) -> bool:
    """Whether the file is a CANedge or CANsub CSV."""
    return _header(path, ";") == list(CSS_COLUMNS)


def _header(path: Path, delimiter: str = ",") -> list[str]:
    with open(path, newline="", encoding="utf-8-sig") as stream:
        for row in csv.reader(stream, delimiter=delimiter):
            return [cell.strip() for cell in row]
    return []


def read_csv(
    path: Path,
    progress: ProgressCallback | None = None,
    cancel: CancelCallback | None = None,
) -> FrameTable:
    """Read a CSV written by Export into a :class:`FrameTable`."""
    header = _header(path)
    if header != list(COLUMNS):
        raise ValueError(
            f"Unsupported CSV columns {header}; expected {', '.join(COLUMNS)} (Export), "
            f"{', '.join(PYTHON_CAN_COLUMNS)} (python-can) or {';'.join(CSS_COLUMNS)} (CANedge/CANsub)"
        )
    return _read_rows(path, ",", len(COLUMNS), _export_frame, progress, cancel)


def read_css_csv(
    path: Path,
    progress: ProgressCallback | None = None,
    cancel: CancelCallback | None = None,
) -> FrameTable:
    """Read a CANedge or CANsub CSV into a :class:`FrameTable`; channels are numbered as the MF4 reader does."""
    return _read_rows(path, ";", len(CSS_COLUMNS), _css_frame, progress, cancel)


def _export_frame(row: list[str]) -> tuple[float, int, int, int, int, bytes]:
    """``(seconds, id, channel, dlc, flags, data)`` of one row written by Export."""
    frame_type = row[6].strip()
    if frame_type not in _TYPE_FLAGS:
        raise ValueError(f"unknown frame type {frame_type!r}")
    identifier = row[3].strip()
    extended = identifier.lower().endswith("x") or row[4].strip() == "1"
    data = bytes.fromhex(row[9].replace(" ", ""))
    flags = (
        _TYPE_FLAGS[frame_type]
        | (FLAG_EXTENDED if extended else 0)
        | (FLAG_RX if row[5].strip().lower() == "rx" else 0)
    )
    return _finite(row[1]), int(identifier.rstrip("xX") or "0", 16), int(row[2]), int(row[7]), flags, data


def _css_frame(row: list[str]) -> tuple[float, int, int, int, int, bytes]:
    """``(seconds, id, channel, dlc, flags, data)`` of one CANedge/CANsub row (Dir 0 is Rx)."""
    stamp, bus, identifier, ide, dlc, length, direction, edl, brs, esi, rtr, data = (cell.strip() for cell in row)
    extended, fd, remote = _bit("IDE", ide), _bit("EDL", edl), _bit("RTR", rtr)
    if fd and remote:
        raise ValueError("a remote frame cannot be CAN FD (EDL and RTR are both 1)")
    flags = (
        (FLAG_EXTENDED if extended else 0)
        | (FLAG_FD if fd else 0)
        | (FLAG_BRS if _bit("BRS", brs) else 0)
        | (FLAG_ESI if _bit("ESI", esi) else 0)
        | (FLAG_REMOTE if remote else 0)
        | (0 if _bit("Dir", direction) else FLAG_RX)
    )
    arbitration_id = _within("ID", int(identifier, 16), 0x1FFFFFFF if extended else 0x7FF)
    code = _within("DLC", int(dlc), 15)
    payload = b""
    if not remote:
        size = _within("DataLength", int(length), 64 if fd else 8)
        payload = bytes.fromhex(data)
        if len(payload) < size:
            raise ValueError(f"DataLength is {size} but DataBytes holds {len(payload)}")
        payload = payload[:size]  # bytes past DataLength are padding, as in the MF4 reader
        if fd:  # the DLC code follows from the length, as in the MF4 reader
            from can.util import len2dlc

            code = len2dlc(size)
        else:
            code = size
    # BusChannel counts from 0 in the file; the MF4 reader shows it from 1, so one recording
    # lands on the same channel whichever way it is opened.
    channel = _within("BusChannel", int(bus), 0xFFFE) + 1
    return _finite(stamp), arbitration_id, channel, code, flags, payload


def _finite(cell: str) -> float:
    value = float(cell)
    if not math.isfinite(value):
        raise ValueError(f"timestamp {cell!r} is not a finite number")
    return value


def _bit(name: str, cell: str) -> bool:
    if cell not in ("0", "1"):
        raise ValueError(f"{name} must be 0 or 1, got {cell!r}")
    return cell == "1"


def _within(name: str, value: int, highest: int) -> int:
    if not 0 <= value <= highest:
        raise ValueError(f"{name} {value} is out of range 0..{highest}")
    return value


def _read_rows(path: Path, delimiter: str, width: int, frame, progress, cancel) -> FrameTable:
    """The frames of every row after the header; ``frame`` turns one row into its columns."""
    total = max(path.stat().st_size, 1)
    timestamps: list[float] = []
    ids: list[int] = []
    channels: list[int] = []
    dlcs: list[int] = []
    flags: list[int] = []
    lengths: list[int] = []
    chunks: list[bytes] = []
    with open(path, newline="", encoding="utf-8-sig") as stream:
        reader = csv.reader(stream, delimiter=delimiter)
        next(reader, None)
        for index, row in enumerate(reader):
            if index % 50_000 == 0:
                if cancel is not None and cancel():
                    raise ReadCancelled(f"Reading cancelled: {path}")
                if progress is not None:
                    # A text stream cannot be told its position while it is iterated;
                    # the buffer underneath can, and is close enough for a progress bar.
                    try:
                        progress(min(stream.buffer.tell(), total), total)
                    except (AttributeError, OSError, ValueError):
                        pass
            if not row:
                continue
            if len(row) != width:
                raise ValueError(f"{path.name} line {index + 2}: expected {width} columns, got {len(row)}")
            try:
                seconds, identifier, channel, dlc, flag, data = frame(row)
            except ValueError as error:
                raise ValueError(f"{path.name} line {index + 2}: {error}") from None
            timestamps.append(seconds)
            ids.append(identifier)
            channels.append(channel)
            dlcs.append(dlc)
            lengths.append(len(data))
            chunks.append(data)
            flags.append(flag)
    if progress is not None:
        progress(total, total)
    if not timestamps:
        return FrameTable.empty()
    seconds = np.asarray(timestamps, np.float64)
    origin = float(seconds.min())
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
