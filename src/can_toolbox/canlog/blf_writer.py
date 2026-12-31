"""Write a :class:`FrameTable` as a Vector BLF log.

Objects use the layouts :mod:`can_toolbox.canlog.blf` reads (CAN_MESSAGE,
CAN_FD_MESSAGE_64, CAN_ERROR_EXT) inside zlib containers, the arrangement
python-can's writer produces and CANoe opens. Timestamps stay exact: the
header start is the table start floored to a millisecond (SYSTEMTIME
resolution) and the remainder is carried in each object's nanosecond offset.
"""

from __future__ import annotations

import datetime
import math
import struct
import zlib
from pathlib import Path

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

_FILE_HEADER = struct.Struct("<4sLBBBBBBBBQQLL8H8H")
_FILE_HEADER_SIZE = 144
_OBJ_BASE = struct.Struct("<4sHHLL")
_OBJ_V1 = struct.Struct("<LHHQ")
_CONTAINER = struct.Struct("<H6xL4x")
_CAN_MSG = struct.Struct("<HBBL8s")
_CAN_FD64 = struct.Struct("<BBBBLLLLLLLHBBL")
_CAN_ERROR_EXT = struct.Struct("<HHLBBBxLLH2x8s")
_HEADER_SIZE = _OBJ_BASE.size + _OBJ_V1.size
_TIME_ONE_NANS = 2
_CONTAINER_BYTES = 128 * 1024
_APPLICATION_ID = 5
_PROGRESS_EVERY = 50_000


def _systemtime(epoch_ms: int) -> tuple[int, ...]:
    if epoch_ms <= 0:
        return (0,) * 8
    moment = datetime.datetime.fromtimestamp(epoch_ms / 1000, tz=datetime.timezone.utc)
    return (moment.year, moment.month, moment.isoweekday() % 7, moment.day, moment.hour, moment.minute,
            moment.second, moment.microsecond // 1000)


def _frame_object(table: FrameTable, row: int) -> tuple[int, bytes]:
    flags = int(table.flags[row])
    channel = int(table.channel[row]) or 1
    arbitration = int(table.arbitration_id[row]) | (0x80000000 if flags & FLAG_EXTENDED else 0)
    data = table.data(row)
    dlc = int(table.dlc[row])
    if flags & FLAG_ERROR:
        return 73, _CAN_ERROR_EXT.pack(channel, 0, 0, 0, 0, dlc, 0, arbitration, 0, data[:8].ljust(8, b"\0"))
    if flags & FLAG_FD:
        fd_flags = 0x1000 | (0x2000 if flags & FLAG_BRS else 0) | (0x4000 if flags & FLAG_ESI else 0)
        direction = 0 if flags & FLAG_RX else 1
        head = _CAN_FD64.pack(min(channel, 255), dlc, len(data), 0, arbitration, 0, fd_flags, 0, 0, 0, 0, 0,
                              direction, 0, 0)
        return 101, head + data
    msg_flags = (0 if flags & FLAG_RX else 0x01) | (0x80 if flags & FLAG_REMOTE else 0)
    return 1, _CAN_MSG.pack(channel, msg_flags, dlc, arbitration, data[:8].ljust(8, b"\0"))


class BlfWriter:
    """Stream :class:`FrameTable` batches into a BLF file, as :func:`write_blf` does for one table.

    Frame times are nanoseconds after ``start_time`` (epoch seconds, 0 when unknown), in every batch. Only full
    128 KiB containers reach the file while writing, so the bytes depend on the frames, not on how they were
    split into batches. :meth:`close` writes the last container and the header and renames ``<path>.tmp`` to
    ``path``; :meth:`abort` removes the temporary file.
    """

    def __init__(self, path: Path, start_time: float = 0.0) -> None:
        self.path = Path(path)
        start_ns = round(start_time * 1e9) if start_time > 0 else 0
        self._header_ms = math.floor(start_ns / 1e6) if start_ns else 0
        self._carry_ns = start_ns - self._header_ms * 1_000_000
        self._pending: list[bytes] = []
        self._pending_size = 0
        self._uncompressed = _FILE_HEADER_SIZE
        self._last_ns = 0
        self.count = 0
        # The end of the last container that reached the file, and the totals up to it: what detach() keeps.
        self._kept = (_FILE_HEADER_SIZE, _FILE_HEADER_SIZE, 0, 0)
        self._temporary = self.path.with_name(self.path.name + ".tmp")
        # A previous capture may have left its only recoverable copy here.
        self._stream = open(self._temporary, "xb")
        self._closed = False
        self._aborted = False
        try:
            self._stream.write(b"\0" * _FILE_HEADER_SIZE)
        except BaseException:
            self.abort()
            raise

    def __enter__(self) -> BlfWriter:
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        if exc_type is None:
            self.close()
        else:
            self.abort()

    def _flush(self, final: bool) -> None:
        buffer = b"".join(self._pending)
        while len(buffer) >= _CONTAINER_BYTES or (final and buffer):
            chunk, buffer = buffer[:_CONTAINER_BYTES], buffer[_CONTAINER_BYTES:]
            body = zlib.compress(chunk, 6)
            size = _OBJ_BASE.size + _CONTAINER.size + len(body)
            self._stream.write(
                _OBJ_BASE.pack(b"LOBJ", _OBJ_BASE.size, 1, size, 10) + _CONTAINER.pack(2, len(chunk)))
            self._stream.write(body + b"\0" * (size % 4))
            self._uncompressed += _OBJ_BASE.size + _CONTAINER.size + len(chunk)
            self._stream.flush()
            self._kept = (self._stream.tell(), self._uncompressed, self.count, self._last_ns)
        self._pending = [buffer] if buffer else []
        self._pending_size = len(buffer)

    def _header(self, file_size: int, uncompressed: int, count: int, last_ns: int) -> bytes:
        stop_ms = self._header_ms + last_ns // 1_000_000 if self._header_ms else 0
        header = _FILE_HEADER.pack(
            b"LOGG", _FILE_HEADER_SIZE, _APPLICATION_ID, 0, 0, 0, 2, 6, 8, 1,
            file_size, uncompressed, count, 0, *_systemtime(self._header_ms), *_systemtime(stop_ms),
        )
        return header.ljust(_FILE_HEADER_SIZE, b"\0")

    def write(
        self,
        table: FrameTable,
        progress: ProgressCallback | None = None,
        cancel: CancelCallback | None = None,
        *,
        keep_file_on_error: bool = False,
    ) -> None:
        """Append every frame of ``table``. On any error (or ``ReadCancelled`` from ``cancel``) the writer is
        aborted and the temporary file removed, unless ``keep_file_on_error``: then the stream is closed and the
        ``.tmp`` file stays, holding the containers written so far (a live capture does not throw away what it
        recorded because the disk filled up)."""
        if self._closed:
            raise ValueError("The BLF writer is closed.")
        count = len(table)
        try:
            for row in range(count):
                if row % _PROGRESS_EVERY == 0:
                    if cancel is not None and cancel():
                        raise ReadCancelled(f"Export cancelled: {self.path}")
                    if progress is not None:
                        progress(row, count)
                offset_ns = int(table.time_ns[row]) + self._carry_ns
                self._last_ns = max(self._last_ns, offset_ns)
                kind, body = _frame_object(table, row)
                size = _HEADER_SIZE + len(body)
                self._pending.append(_OBJ_BASE.pack(b"LOBJ", _HEADER_SIZE, 1, size, kind))
                self._pending.append(_OBJ_V1.pack(_TIME_ONE_NANS, 0, 0, max(offset_ns, 0)))
                self._pending.append(body)
                self._pending.append(b"\0" * (len(body) % 4))
                self._pending_size += size + len(body) % 4
                self.count += 1
                if self._pending_size >= _CONTAINER_BYTES:
                    self._flush(final=False)
        except BaseException:
            if keep_file_on_error:
                self.detach()
            else:
                self.abort()
            raise

    def detach(self) -> Path:
        """Close the stream and keep the temporary file; the writer is finished (``close`` raises).
        The file is cut after the last whole container and gets a header, so it opens as a BLF once it is
        renamed (best effort: on a disk that fails completely the containers stay without one). Returns the
        temporary file's path."""
        if self._closed:
            return self._temporary
        self._aborted = True
        self._closed = True
        try:
            self._stream.close()
        except OSError:
            pass
        try:
            with open(self._temporary, "r+b") as stream:  # a new handle: the old one may hold unwritten bytes
                stream.truncate(self._kept[0])
                stream.write(self._header(*self._kept))
        except OSError:
            pass
        return self._temporary

    def close(self, *, keep_file_on_error: bool = False) -> int:
        """Finish the file and return the number of objects written. When that fails the temporary file is
        removed, unless ``keep_file_on_error`` (see :meth:`detach`)."""
        if self._aborted:
            raise ValueError("The BLF writer was aborted; no file was written.")
        if self._closed:
            return self.count
        try:
            self._flush(final=True)
            file_size = self._stream.tell()
            self._stream.seek(0)
            self._stream.write(self._header(file_size, self._uncompressed, self.count, self._last_ns))
            self._stream.close()
            self._temporary.replace(self.path)
            self._closed = True
        except BaseException:
            if keep_file_on_error:
                self.detach()
            else:
                self.abort()
            raise
        return self.count

    def abort(self) -> None:
        """Drop the file: close the stream and delete the temporary file. Safe to call twice."""
        if self._closed:
            return
        self._aborted = True
        self._closed = True
        try:
            self._stream.close()
        finally:
            self._temporary.unlink(missing_ok=True)


def write_blf(
    path: Path,
    table: FrameTable,
    progress: ProgressCallback | None = None,
    cancel: CancelCallback | None = None,
) -> int:
    """Write every frame of ``table`` in order; return the number of objects."""
    writer = BlfWriter(path, table.start_time)
    writer.write(table, progress, cancel)
    count = writer.close()
    if progress is not None:
        progress(count, count)
    return count
