"""Cut a log by time, filter and channel and write it as BLF, ASC, MF4, CSV or MAT (Qt-free)."""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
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
    dlc_to_length,
)
from can_toolbox.canlog.view import LogView, format_data, format_id, frame_type

FORMATS = ("blf", "asc", "mf4", "csv", "mat")
# What one export run can write. "mat" holds raw frames; the signal formats decode with the
# DBC files, under their own names or the ones a definitions file gives.
FRAME_FORMATS = ("blf", "asc", "mf4", "csv", "mat")
# The formats whose files end in .mat, and the suffix each takes when two or more are ticked.
MAT_SUFFIXES = {"mat": "_frames", "signals": "_signals", "dataset": "_dataset"}
SIGNAL_FORMATS = ("signals", "dataset")
# Written frame by frame, so ``progress`` can say how far they are; the others are one step.
MEASURED_FORMATS = ("blf", "asc", "mf4", "csv")
JOB_FORMATS = FRAME_FORMATS + SIGNAL_FORMATS
EXTENSIONS = {"blf": ".blf", "asc": ".asc", "mf4": ".mf4", "csv": ".csv", "mat": ".mat",
              "signals": ".mat", "dataset": ".mat"}
_FLAG_FIELDS = (
    ("Extended", FLAG_EXTENDED),
    ("FD", FLAG_FD),
    ("Remote", FLAG_REMOTE),
    ("Error", FLAG_ERROR),
    ("BRS", FLAG_BRS),
    ("ESI", FLAG_ESI),
    ("Rx", FLAG_RX),
)


@dataclass(frozen=True)
class ExportRequest:
    """What to cut. Times are seconds from the view origin (the trace's relative time), both inclusive.

    ``rows`` (indexes into the view's frame table, e.g. the frames selected in the trace; the merged
    table when several sources are enabled) replaces the range and the filter: exactly those frames
    are cut, in time order.
    """

    start_s: float | None = None
    end_s: float | None = None
    # True: only frames the trace filter shows; False: every frame in the range.
    filtered: bool = False
    # True: exported times start at 0 at the first exported frame (absolute times kept in the BLF header).
    rebase: bool = False
    # Compared by identity of the request, not by array contents: an ndarray has no usable ``==``.
    rows: np.ndarray | None = field(default=None, compare=False, repr=False)


@dataclass(frozen=True)
class ExportResult:
    path: Path
    frames: int
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class ExportJob:
    """One Export run: what to cut, which formats to write and where."""

    request: ExportRequest
    formats: tuple[str, ...]
    folder: Path
    base_name: str
    # (DBC file, channel); channel 0 means the database decodes every channel.
    dbc_paths: tuple[tuple[Path, int], ...] = ()
    # The interfaces of the signal formats (Excel, CSV, YAML, JSON or TXT); None: DBC names.
    definitions: Path | None = None
    # False: the file is kept (the dialog remembers it) but the DBC names are exported.
    use_definitions: bool = True
    # The user accepted that CAN signals and messages the DBCs do not have hold 0.
    accept_unknown: bool = False
    matlab: str = ""
    # False: run_export refuses to replace a file that is already there.
    overwrite: bool = False

    def stem(self, fmt: str) -> str:
        """The name of ``fmt``'s file. MAT frames, MAT signals and Dataset all end in .mat, so with two or more
        of them ticked each gets its own suffix."""
        if fmt in MAT_SUFFIXES and sum(key in MAT_SUFFIXES for key in self.formats) > 1:
            return self.base_name + MAT_SUFFIXES[fmt]
        return self.base_name

    def target(self, fmt: str) -> Path:
        return self.folder / f"{self.stem(fmt)}{EXTENSIONS[fmt]}"

    def candidate_paths(self) -> tuple[Path, ...]:
        """Every file this job may write (a superset: a signal export may have one side only)."""
        paths = [self.target(fmt) for fmt in self.frame_formats]
        for fmt in self.signal_formats:
            paths.extend(self.folder / f"{self.stem(fmt)}{side}.mat"
                         for side in ("", "_input", "_output"))
        return tuple(dict.fromkeys(paths))

    @property
    def signal_formats(self) -> tuple[str, ...]:
        return tuple(fmt for fmt in self.formats if fmt in SIGNAL_FORMATS)

    @property
    def frame_formats(self) -> tuple[str, ...]:
        return tuple(fmt for fmt in self.formats if fmt in FRAME_FORMATS)


@dataclass(frozen=True)
class JobResult:
    """What one export run produced."""

    frames: int
    files: tuple[Path, ...]
    warnings: tuple[str, ...]


def select_rows(view: LogView, request: ExportRequest) -> np.ndarray:
    """Time-ordered rows to export."""
    if request.rows is not None:
        chosen = np.unique(np.asarray(request.rows, dtype=np.int64))
        if len(chosen) and (chosen[0] < 0 or chosen[-1] >= len(view.frames)):
            raise ValueError("The selected frames are not in this log")
        return chosen[np.argsort(view.frames.time_ns[chosen], kind="stable")]
    return range_rows(view, request).copy()


def range_rows(view: LogView, request: ExportRequest) -> np.ndarray:
    """The rows of a range cut, as a slice of the view's own time-ordered rows.

    Both ends are found by bisection, so asking how large a cut is costs nothing on a large log.
    """
    rows, times = (view.rows, view.row_times) if request.filtered else (view.order, view.order_times)
    low, high = 0, len(rows)
    if request.start_s is not None:
        low = int(np.searchsorted(times, _stamp(view, request.start_s), side="left"))
    if request.end_s is not None:
        high = int(np.searchsorted(times, _stamp(view, request.end_s), side="right"))
    return rows[low:max(low, high)]


def _stamp(view: LogView, seconds: float) -> int:
    """``seconds`` after the start of the log as a frame time stamp, kept within what one can hold."""
    limits = np.iinfo(np.int64)
    offset = round(min(max(seconds, -9e9), 9e9) * 1e9)
    return min(max(view.origin_ns + offset, limits.min), limits.max)


def channel_counts(channel: np.ndarray, rows: np.ndarray) -> dict[int, int]:
    """``{channel: frames}`` of ``rows``, by channel; 0 counts the frames that name no channel."""
    counts = np.bincount(channel[rows])
    return {int(number): int(counts[number]) for number in np.flatnonzero(counts)}


def cut_table(view: LogView, request: ExportRequest) -> FrameTable:
    """The exported frames as their own table, time base applied."""
    table = view.frames.take(select_rows(view, request))
    if request.rebase and len(table):
        first = int(table.time_ns[0])
        table = FrameTable(table.time_ns - first, table.arbitration_id, table.channel, table.dlc, table.flags,
                           table.offsets, table.payload, table.start_time + first / 1e9 if table.start_time else 0.0)
    return table


def export_log(
    view: LogView,
    request: ExportRequest,
    path: Path,
    fmt: str | None = None,
    progress: ProgressCallback | None = None,
    cancel: CancelCallback | None = None,
) -> ExportResult:
    """Cut ``view`` and write it as one file."""
    path = Path(path)
    fmt = (fmt or path.suffix.lstrip(".")).lower()
    table = cut_table(view, request)
    warnings = _skipped_warnings(view)
    return export_table(table, path, fmt, progress=progress, cancel=cancel, warnings=tuple(warnings))


def _skipped_warnings(view) -> list[str]:
    """Reader warnings about objects that were skipped, as export warnings.

    A merged measurement prefixes each warning with the file it came from (``a.blf: Skipped ...``).
    Global markers read from the logs are reported too: no export format carries them.
    """
    found = [f"Not exported: {warning}" for warning in view.log.warnings
             if warning.startswith("Skipped") or ": Skipped" in warning]
    markers = len(getattr(view.log, "markers", ()))
    if markers:
        found.append(f"Not exported: {markers} global marker{'' if markers == 1 else 's'}")
    return found


def export_table(
    table: FrameTable,
    path: Path,
    fmt: str | None = None,
    progress: ProgressCallback | None = None,
    cancel: CancelCallback | None = None,
    warnings: tuple[str, ...] = (),
) -> ExportResult:
    """Write frames already cut; the file type comes from ``fmt`` or the suffix."""
    path = Path(path)
    fmt = (fmt or path.suffix.lstrip(".")).lower()
    if fmt not in FORMATS:
        raise ValueError(f"Unsupported export format {fmt!r}; expected one of {', '.join(FORMATS)}")
    if not len(table):
        raise ValueError("No frames in the selected range and filter")
    path.parent.mkdir(parents=True, exist_ok=True)
    if fmt == "blf":
        from can_toolbox.canlog.blf_writer import write_blf

        write_blf(path, table, progress=progress, cancel=cancel)
    elif fmt in ("asc", "mf4"):
        _write_python_can(path, table, fmt, progress, cancel)
    elif fmt == "csv":
        _write_csv(path, table, progress, cancel)
    else:
        _write_mat(path, table, cancel)
    return ExportResult(path, len(table), tuple(warnings))


class UnknownReferencesError(ValueError):
    """The definitions name CAN signals or messages the DBCs do not have, and the job did not accept that."""

    def __init__(self, check) -> None:
        self.check = check
        super().__init__("Not in the DBC files: " + "; ".join(_unknown_text(item) for item in check.unknown))


def _unknown_text(item) -> str:
    named = f"CAN Signal {item.signal}" + (f", Message {item.message}" if item.message else "")
    return f"{item.side} {item.interface}.{item.element} ({named})"


def load_job_definitions(job: ExportJob):
    """The definitions of ``job`` and what they name that its DBCs do not have.

    ``(None, an empty check)`` when the job exports under DBC names. Raises ``ValueError`` for a signal
    export without a DBC or a definitions file that cannot be read.
    """
    from can_toolbox.blf_mat.converter import NO_DBC_MESSAGE
    from can_toolbox.blf_mat.definition_dbc import DefinitionCheck, check_references
    from can_toolbox.blf_mat.definitions import load_definitions

    if not job.dbc_paths:
        raise ValueError(NO_DBC_MESSAGE)
    if not job.use_definitions or job.definitions is None:
        return None, DefinitionCheck()
    definitions = load_definitions(job.definitions)
    return definitions, check_references(definitions, [path for path, _channel in job.dbc_paths])


def run_export(
    view: LogView,
    job: ExportJob,
    progress: ProgressCallback | None = None,
    cancel: CancelCallback | None = None,
    log_callback=None,
    stage=None,
    file_callback=None,
) -> JobResult:
    """Cut once, then write every selected format from the same frames.

    Frame formats are written here; MAT signals and Simulink Dataset go through
    the converter, which decodes the cut table instead of reading the log again.

    ``stage(fmt, index, count)`` names the format being written (``index`` from 1); ``progress(done, total)``
    then counts the frames of that format, for :data:`MEASURED_FORMATS` only. ``file_callback(path)`` gets each
    file as soon as it is complete, so a caller can name them when the run is cancelled or fails later: a file
    is either complete or not there.
    """
    unknown = [fmt for fmt in job.formats if fmt not in JOB_FORMATS]
    if unknown:
        raise ValueError(f"Unsupported export format(s): {', '.join(unknown)}")
    if not job.formats:
        raise ValueError("Choose at least one output format")
    if not job.base_name.strip():
        raise ValueError("Choose a name for the exported files")
    definitions, check = None, None
    if job.signal_formats:  # before anything is written
        definitions, check = load_job_definitions(job)
        if check.unknown and not job.accept_unknown:
            raise UnknownReferencesError(check)
    if not job.overwrite:
        existing = [path for path in job.candidate_paths() if path.exists()]
        if existing:
            raise FileExistsError("Already exists: " + ", ".join(str(path) for path in existing))
    table = cut_table(view, job.request)
    if not len(table):
        raise ValueError("No frames in the selected range and filter")
    warnings = _skipped_warnings(view)
    if check is not None:
        warnings += [f"Not in the DBC files, holds 0: {_unknown_text(item)}" for item in check.unknown]
    written: list[Path] = []
    steps = len(job.formats)
    for index, fmt in enumerate(job.frame_formats, start=1):
        if cancel is not None and cancel():
            raise ReadCancelled()
        if stage is not None:
            stage(fmt, index, steps)
        result = export_table(table, job.target(fmt), fmt, progress=progress, cancel=cancel)
        written.append(result.path)
        if file_callback is not None:
            file_callback(result.path)
    if job.signal_formats:
        files, notes = _export_signals(table, job, definitions, log_callback, cancel, stage, file_callback)
        written.extend(files)
        warnings.extend(notes)
    return JobResult(len(table), tuple(written), tuple(warnings))


def _export_signals(table: FrameTable, job: ExportJob, definitions, log_callback,
                    cancel: CancelCallback | None = None, stage=None,
                    file_callback=None) -> tuple[list[Path], list[str]]:
    """Decode the cut through the signal converter, once per signal format: the files and the warnings."""
    from can_toolbox.blf_mat.converter import ConversionCancelled, SignalExport, convert
    from can_toolbox.blf_mat.options import find_matlab_executable

    dbcs = tuple((path.resolve(), channel) for path, channel in job.dbc_paths)
    written: list[Path] = []
    warnings: list[str] = []
    for index, fmt in enumerate(job.signal_formats, start=len(job.frame_formats) + 1):
        if cancel is not None and cancel():
            raise ReadCancelled()
        if stage is not None:
            stage(fmt, index, len(job.formats))
        export = SignalExport(
            table=table,
            output_folder=job.folder,
            base_name=job.stem(fmt),
            output_format="mat" if fmt == "signals" else "dataset",
            dbc_sources=[path for path, _channel in dbcs],
            dbc_assignments=dbcs,
            definitions=definitions,
            matlab_exe=find_matlab_executable(job.matlab or None) if fmt == "dataset" else None,
            on_file=file_callback,
        )
        try:
            written.extend(convert(export, log_callback=log_callback, cancel=cancel))
        except ConversionCancelled as exc:
            raise ReadCancelled(str(exc)) from exc
        warnings.extend(export.warnings)
    return written, list(dict.fromkeys(warnings))


def frame_fields(table: FrameTable) -> dict[str, np.ndarray]:
    """The ``Frames`` MAT struct shared with BLF → MAT.

    Layout contract: ``Time`` from the first frame, ``Timestamp`` absolute,
    0-based ``Channel`` (-1 unknown), ``DLC`` as a byte count for CAN FD and a
    64-column zero-padded ``Data`` matrix.
    """
    timestamps = table.timestamps()
    fd = table.has_flag(FLAG_FD)
    fields: dict[str, np.ndarray] = {
        "Time": timestamps - float(timestamps.min()) if len(table) else timestamps,
        "Timestamp": timestamps,
        "ID": table.arbitration_id.astype(np.uint32),
        "Channel": table.channel.astype(np.int32) - 1,
        "DLC": np.where(fd, dlc_to_length(table.dlc), table.dlc).astype(np.uint8),
        "Length": table.lengths().astype(np.uint8),
        "Data": table.payload_matrix(np.arange(len(table)), 64),
    }
    for label, flag in _FLAG_FIELDS:
        fields[label] = table.has_flag(flag)
    return fields


def _check(index: int, count: int, path: Path, progress, cancel) -> None:
    if index % 50_000:
        return
    if cancel is not None and cancel():
        raise ReadCancelled(f"Export cancelled: {path}")
    if progress is not None:
        progress(index, count)


def _write_mat(path: Path, table: FrameTable, cancel) -> None:
    """Save the ``Frames`` struct beside ``path`` and move it there: a failed or cancelled save leaves no file."""
    from scipy.io import savemat

    temporary = path.with_name(path.name + ".tmp.mat")  # ends in .mat, or savemat appends it
    try:
        savemat(temporary, {"Frames": frame_fields(table)}, do_compression=True, long_field_names=True,
                oned_as="column")
        if cancel is not None and cancel():  # the save itself cannot be interrupted
            raise ReadCancelled(f"Export cancelled: {path}")
        temporary.replace(path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _write_python_can(path: Path, table: FrameTable, fmt: str, progress, cancel) -> None:
    import can

    writer_type = can.ASCWriter if fmt == "asc" else can.MF4Writer
    timestamps = table.timestamps()
    temporary = path.with_name(path.name + ".tmp" + path.suffix)
    try:
        with writer_type(str(temporary)) as writer:
            for index in range(len(table)):
                _check(index, len(table), path, progress, cancel)
                flags = int(table.flags[index])
                data = table.data(index)
                channel = int(table.channel[index])
                fd = bool(flags & FLAG_FD)
                writer.on_message_received(can.Message(
                    timestamp=float(timestamps[index]),
                    arbitration_id=int(table.arbitration_id[index]),
                    is_extended_id=bool(flags & FLAG_EXTENDED),
                    is_remote_frame=bool(flags & FLAG_REMOTE),
                    is_error_frame=bool(flags & FLAG_ERROR),
                    is_fd=fd,
                    bitrate_switch=bool(flags & FLAG_BRS),
                    error_state_indicator=bool(flags & FLAG_ESI),
                    is_rx=bool(flags & FLAG_RX),
                    # python-can numbers channels from 0 and stores a byte count as FD "dlc".
                    channel=channel - 1 if channel else None,
                    dlc=len(data) if fd else int(table.dlc[index]),
                    data=data,
                ))
        temporary.replace(path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    if progress is not None:
        progress(len(table), len(table))


def _write_csv(path: Path, table: FrameTable, progress, cancel) -> None:
    timestamps = table.timestamps()
    origin = float(timestamps[0])
    temporary = path.with_name(path.name + ".tmp")
    try:
        with open(temporary, "w", newline="", encoding="utf-8") as stream:
            writer = csv.writer(stream)
            writer.writerow(["Time", "Timestamp", "Channel", "ID", "Extended", "Dir", "Type", "DLC", "Length", "Data"])
            for index in range(len(table)):
                _check(index, len(table), path, progress, cancel)
                flags = int(table.flags[index])
                data = table.data(index)
                writer.writerow([
                    f"{timestamps[index] - origin:.9f}",
                    f"{timestamps[index]:.9f}",
                    int(table.channel[index]),
                    format_id(int(table.arbitration_id[index]), bool(flags & FLAG_EXTENDED)),
                    int(bool(flags & FLAG_EXTENDED)),
                    "Rx" if flags & FLAG_RX else "Tx",
                    frame_type(flags),
                    int(table.dlc[index]),
                    len(data),
                    format_data(data),
                ])
        temporary.replace(path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    if progress is not None:
        progress(len(table), len(table))
