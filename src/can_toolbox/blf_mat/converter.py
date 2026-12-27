"""Decode one cut into MAT signals or a Simulink Dataset (Qt-free)."""

from __future__ import annotations

import contextlib
import os
import shutil
import signal
import subprocess
import tempfile
import time
from collections import defaultdict
from collections.abc import Callable, Iterable
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from can_toolbox.blf_mat.definition_dbc import dbc_files
from can_toolbox.blf_mat.definitions import Definitions, norm
from can_toolbox.blf_mat.formula import apply_signal_formula

if TYPE_CHECKING:
    from can_toolbox.canlog.database import LogDatabase

NO_DBC_MESSAGE = ("MAT signals and Simulink Dataset decode CAN signals: assign a DBC file. "
                  "Export MAT frames for raw frames.")

# -----------------------------------------------------------------------------
# Behavior
# -----------------------------------------------------------------------------

INPUT_ZERO_TIME_EPS = 1e-12
MIN_FALLBACK_DURATION_S = 1.0

# -----------------------------------------------------------------------------
# Utility
# -----------------------------------------------------------------------------

_log_callback: ContextVar[Callable[[str], None] | None] = ContextVar("log_callback", default=None)


# The export job's cancel check while ``convert`` runs: the MATLAB packaging step polls it. A context variable, not
# a parameter, so the call chain and the functions tests replace keep their signatures.
_cancel_check: ContextVar[Callable[[], bool] | None] = ContextVar("cancel_check", default=None)


class ConversionCancelled(RuntimeError):
    """The caller cancelled the export (``run_export`` reports it as a cancel)."""


class PackagingCancelled(ConversionCancelled):
    """The export was cancelled while MATLAB was packaging."""


def _stop_if_cancelled() -> None:
    cancelled = _cancel_check.get()
    if cancelled is not None and cancelled():
        raise ConversionCancelled("The export was cancelled.")


def log(msg: str = "") -> None:
    callback = _log_callback.get()
    if callback is None:
        print(msg, flush=True)
    else:
        callback(msg)


def start_step(index: int, total: int, title: str) -> float:
    """Print one compact phase header and return its start time."""
    log(f"\n[{index}/{total}] {title}")
    return time.perf_counter()


def finish_step(started_at: float, summary: str) -> None:
    log(f"  OK | {summary} | {time.perf_counter() - started_at:.2f}s")


def safe_default_value(dtype: str) -> float | int | bool:
    return False if dtype == "boolean" else 0


def cast_signal_data(values: Any, dtype: str) -> Any:
    """Cast decoded physical values to the datatype of the element.

    Integer conversion intentionally rounds to nearest with halves away from
    zero, then saturates to the destination range. This is much closer to
    MATLAB numeric casts than NumPy's default truncation/wrap behavior.
    """
    arr = np.asarray(values)
    dt = dtype

    if dt == "boolean":
        return np.asarray(arr != 0, dtype=np.bool_)
    if dt == "double":
        return np.asarray(arr, dtype=np.float64)
    if dt == "single":
        return np.asarray(arr, dtype=np.float32)

    np_type_by_name = {
        "uint8": np.uint8,
        "uint16": np.uint16,
        "uint32": np.uint32,
        "uint64": np.uint64,
        "int8": np.int8,
        "int16": np.int16,
        "int32": np.int32,
        "int64": np.int64,
    }
    target = np_type_by_name[dt]
    work = np.asarray(arr, dtype=np.float64)
    work = np.nan_to_num(work, nan=0.0, posinf=0.0, neginf=0.0)
    work = np.sign(work) * np.floor(np.abs(work) + 0.5)
    limits = np.iinfo(target)
    work = np.clip(work, limits.min, limits.max)
    return work.astype(target)


# -----------------------------------------------------------------------------
# One export
# -----------------------------------------------------------------------------


@dataclass
class SignalExport:
    """One cut, the DBCs that decode it and what the interfaces are called."""

    table: Any
    output_folder: Path
    base_name: str
    output_format: str = "mat"  # "mat" (plain structs) or "dataset" (needs MATLAB)
    dbc_sources: list[Path] = field(default_factory=list)
    # (DBC file, CAN channel it is assigned to; 0: every channel), in assignment order. One file may be on several
    # channels. Empty: every file of ``dbc_sources`` decodes every channel.
    dbc_assignments: tuple[tuple[Path, int], ...] = ()
    definitions: Definitions | None = None  # None: every DBC message and signal under its DBC name
    matlab_exe: Path | None = None
    # Filled by ``convert``: what the user has to know about the written values.
    warnings: list[str] = field(default_factory=list)
    on_file: Callable[[Path], None] | None = None  # told each file once it is complete


# -----------------------------------------------------------------------------
# Value Map: CAN value -> model value
# -----------------------------------------------------------------------------


def apply_value_map(
    values: Any,
    value_map: dict[float, float],
    target_name: str,
) -> Any:
    """Convert decoded CAN status values back to model/application status values.

    Mapping direction is CAN -> model. Values not listed in the table are left
    unchanged and logged once, which allows partial status tables when desired.
    """
    x = np.asarray(values, dtype=np.float64)
    if x.size == 0 or not value_map:
        return x

    result = x.copy()
    matched = np.zeros(x.shape, dtype=bool)

    for can_value, model_value in value_map.items():
        mask = np.isclose(x, can_value, rtol=0.0, atol=1e-9)
        if np.any(mask):
            result[mask] = model_value
            matched |= mask

    if not np.all(matched):
        unmapped = np.unique(x[~matched])
        preview = ", ".join(f"{float(v):g}" for v in unmapped[:10])
        suffix = " ..." if unmapped.size > 10 else ""
        log(
            f"  [WARN] {target_name}: value_map has no entry for CAN value(s): "
            f"{preview}{suffix}; keeping original value(s)."
        )

    return result


# -----------------------------------------------------------------------------
# DBC signals
# -----------------------------------------------------------------------------


# -----------------------------------------------------------------------------


@dataclass
class DbcCandidate:
    dbc_file: str
    message_name: str
    frame_id: int
    is_extended: bool
    signal_name: str
    message_obj: Any

    @property
    def key(self) -> tuple[str, str, int, bool, str]:
        return (
            self.dbc_file,
            self.message_name,
            self.frame_id,
            self.is_extended,
            self.signal_name,
        )


def load_dbc_sources(
    sources: list[Path],
) -> tuple[dict[str, list[DbcCandidate]], set[str]]:
    """Load DBC files: each source is one file or a folder searched recursively."""
    dbc_paths = dbc_files(sources)
    if not dbc_paths:
        raise RuntimeError("No .dbc file found in:\n" + "\n".join(str(source) for source in sources))

    dbs: list[tuple[Path, Any]] = []
    signal_candidates: dict[str, list[DbcCandidate]] = defaultdict(list)
    all_signal_names: set[str] = set()

    from can_toolbox.canlog.database import parse_dbc

    for p in dbc_paths:
        try:
            db = parse_dbc(p)
            dbs.append((p, db))
        except Exception as exc:
            log(f"  [WARN] Skip DBC {p.name}: {exc}")

    if not dbs:
        raise RuntimeError("No DBC file could be loaded.")

    for p, db in dbs:
        for msg in db.messages:
            for sig in msg.signals:
                all_signal_names.add(sig.name)
                signal_candidates[norm(sig.name)].append(
                    DbcCandidate(
                        dbc_file=str(p),
                        message_name=msg.name,
                        frame_id=int(msg.frame_id),
                        is_extended=bool(msg.is_extended_frame),
                        signal_name=sig.name,
                        message_obj=msg,
                    )
                )

    total_messages = sum(len(db.messages) for _, db in dbs)
    log(
        f"  DBC loaded: {len(dbs)}/{len(dbc_paths)} file(s), "
        f"{total_messages} message(s), {len(all_signal_names)} unique signal(s)"
    )
    return signal_candidates, all_signal_names


# -----------------------------------------------------------------------------
# Decoding
# -----------------------------------------------------------------------------


def collapse_duplicate_times(t: Any, y: Any) -> tuple[Any, Any]:
    if len(t) <= 1:
        return t, y

    order = np.argsort(t, kind="stable")
    t = t[order]
    y = y[order]

    _, rev_idx = np.unique(t[::-1], return_index=True)
    last_indices = len(t) - 1 - rev_idx
    last_indices.sort()
    return t[last_indices], y[last_indices]


def decode_key(can_signal: str, message: str = "") -> str:
    """The name one decoded series is asked for by: the signal, inside one message when that is named."""
    return f"{norm(message)}/{norm(can_signal)}" if message else norm(can_signal)


def build_decode_requests(
    references: Iterable[tuple[str, str]],
    signal_candidates: dict[str, list[DbcCandidate]],
) -> dict[str, list[DbcCandidate]]:
    """``(CAN signal, message or "")`` -> the DBC signals that may be it, keyed by :func:`decode_key`."""
    requests: dict[str, list[DbcCandidate]] = {}
    for can_signal, message in references:
        key = decode_key(can_signal, message)
        if key and key not in requests:
            requests[key] = [candidate for candidate in signal_candidates.get(norm(can_signal), [])
                             if not message or norm(candidate.message_name) == norm(message)]
    return requests


class ChannelResolver:
    """Which channel of one cut a DBC signal is decoded on, by the rule of the viewer (``matching_channels``): the
    lowest channel that carries its message, with the DBC that decodes that channel."""

    def __init__(self, table: Any, database: LogDatabase) -> None:
        from can_toolbox.canlog.decode import rows_by_message

        self.database = database
        self.rows = rows_by_message(table)
        self._present = {key: np.unique(table.channel[rows]).tolist() for key, rows in self.rows.items()}

    def channels(self, candidate: DbcCandidate) -> tuple[int, ...]:
        """The channels that carry ``candidate``, lowest first (the one to decode); empty when its message is not
        in the cut or another DBC decodes that channel."""
        from can_toolbox.canlog.decode import message_key
        from can_toolbox.canlog.refs import AUTO_CHANNEL, SignalRef
        from can_toolbox.canlog.signals import matching_channels

        key = message_key(candidate.frame_id, candidate.is_extended)
        ref = SignalRef(AUTO_CHANNEL, key, candidate.message_name, candidate.signal_name)
        channels = matching_channels(self.database, ref, self._present.get(key, ()))
        if channels and str(self.database.source(key, channels[0])) == candidate.dbc_file:
            return channels
        return ()

    def overruled(self, candidate: DbcCandidate) -> bool:
        """Whether the ID of ``candidate`` is in the cut on a channel its DBC is assigned to, but another DBC
        decodes it there."""
        from can_toolbox.canlog.decode import message_key

        present = self._present.get(message_key(candidate.frame_id, candidate.is_extended), ())
        scopes = {assignment.channel for assignment in self.database.assignments
                  if str(assignment.path) == candidate.dbc_file}
        return bool(scopes & {0, *present}) and bool(present) and not self.channels(candidate)


def drop_overruled(
    signal_candidates: dict[str, list[DbcCandidate]], resolver: ChannelResolver,
) -> tuple[dict[str, list[DbcCandidate]], list[str]]:
    """The candidates without those another DBC overrules, and one warning per message left out. Under DBC names
    each would be a group of its own that holds only 0."""
    kept: dict[str, list[DbcCandidate]] = {}
    dropped: dict[str, None] = {}
    for name, candidates in signal_candidates.items():
        kept[name] = []
        for candidate in candidates:
            if resolver.overruled(candidate):
                dropped[f"Not exported: {candidate.message_name} of {Path(candidate.dbc_file).name}, another DBC "
                        "decodes its frames"] = None
            else:
                kept[name].append(candidate)
    return kept, list(dropped)


def decode_table(
    table: Any,
    requests: dict[str, list[DbcCandidate]],
    resolver: ChannelResolver | None = None,
) -> tuple[dict[str, dict[str, Any]], float]:
    """Decode the requested signals from frames already in memory.

    ``resolver`` picks the channel of each signal (``None``: every DBC of ``requests`` is on all channels), so the
    frames of two buses never end up in one series.
    """
    from can_toolbox.canlog.database import DbcAssignment, LogDatabase
    from can_toolbox.canlog.decode import MessageCodec

    if not len(table):
        raise RuntimeError("The log does not contain a CAN frame with a valid timestamp.")
    timestamps = table.timestamps()
    first_ts = float(timestamps.min())
    duration = max(MIN_FALLBACK_DURATION_S, float(timestamps.max()) - first_ts)

    if resolver is None:
        files = dict.fromkeys(c.dbc_file for candidates in requests.values() for c in candidates)
        resolver = ChannelResolver(table, LogDatabase.load([DbcAssignment(Path(file)) for file in files]))

    channels_of: dict[tuple[str, str, int, bool, str], tuple[int, ...]] = {}
    # One codec per DBC message and channel; it decodes every requested signal of that message at once.
    tasks: dict[tuple[str, str, int, bool, int], tuple[Any, set[str]]] = {}
    for candidates in requests.values():
        for c in candidates:
            channels = channels_of[c.key] = resolver.channels(c)
            if channels:
                task = (c.dbc_file, c.message_name, c.frame_id, c.is_extended, channels[0])
                tasks.setdefault(task, (c.message_obj, set()))[1].add(c.signal_name)

    decoded_rows: dict[tuple[str, str, int, bool, int], dict[str, tuple[Any, Any]]] = {}
    hit_rows = 0
    for task, (message, names) in tasks.items():
        _stop_if_cancelled()
        codec = MessageCodec(message)
        rows = resolver.rows[codec.key]
        rows = rows[table.channel[rows] == task[-1]]
        signals = codec.decode(table, rows, names)
        decoded_rows[task] = signals
        if signals:
            hit_rows += len(np.unique(np.concatenate([found for found, _ in signals.values()])))

    selected: dict[str, dict[str, Any]] = {}
    for request_key, candidates in requests.items():
        ranked = []
        for c in candidates:
            channels = channels_of[c.key]
            task = (c.dbc_file, c.message_name, c.frame_id, c.is_extended, channels[0] if channels else 0)
            found = decoded_rows.get(task, {}).get(c.signal_name) if channels else None
            ranked.append((0 if found is None else len(found[0]), c, found))
        ranked.sort(key=lambda x: x[0], reverse=True)

        if not ranked or ranked[0][0] == 0:
            selected[request_key] = {
                "status": "NO_BLF_SAMPLES" if candidates else "NOT_IN_DBC",
                "candidate_count": len(candidates),
                "samples": 0,
                "time": np.array([], dtype=np.float64),
                "data": np.array([], dtype=np.float64),
                "candidate": None,
                "channels": (),
            }
            continue

        _, candidate, (rows, values) = ranked[0]
        t, y = collapse_duplicate_times(timestamps[rows] - first_ts, np.asarray(values, dtype=np.float64))

        second_n = ranked[1][0] if len(ranked) > 1 else 0
        status = "DECODED"
        if len(candidates) > 1 and second_n > 0:
            status = "DECODED_AMBIGUOUS_DBC"

        selected[request_key] = {
            "status": status,
            "candidate_count": len(candidates),
            "samples": int(len(t)),
            "time": t,
            "data": y,
            "candidate": candidate,
            "channels": channels_of[candidate.key],
        }

        if len(candidates) > 1:
            log(
                f"  [AUTO DBC] {candidate.signal_name} -> "
                f"{candidate.message_name} @ {Path(candidate.dbc_file).name} "
                f"({len(t)} samples, {len(candidates)} candidates)"
            )

    log(
        f"  Frames: {len(table):,} frame(s), {hit_rows:,} matched decode(s), "
        f"duration={duration:.3f}s, requested={len(requests)} signal(s)"
    )
    return selected, duration


def several_channels_warnings(decoded: dict[str, dict[str, Any]]) -> list[str]:
    """One line per decoded message that the cut holds on more than one channel."""
    found: dict[str, None] = {}
    for info in decoded.values():
        channels = info["channels"]
        if len(channels) > 1:
            others = ", ".join(f"CAN {channel}" for channel in channels[1:])
            found[f"{info['candidate'].message_name} is on several channels: exported from CAN {channels[0]}, "
                  f"not from {others}"] = None
    return list(found)


# -----------------------------------------------------------------------------
# Scenario preparation + Dataset MAT packaging
# -----------------------------------------------------------------------------


@dataclass
class SideStats:
    interfaces: int = 0
    signals: int = 0
    decoded: int = 0
    constants: int = 0
    defaulted: int = 0
    no_mapping: int = 0
    not_in_dbc: int = 0
    no_blf_samples: int = 0
    ambiguous_dbc: int = 0


def build_mat_scenario(
    interfaces: Iterable[Any],
    decoded: dict[str, dict[str, Any]],
    duration: float,
    *,
    prepend_zero: bool,
) -> tuple[dict[str, Any], SideStats]:
    """The interfaces of one side (``mapping.PlannedInterface``) filled with their samples."""
    scenario: dict[str, Any] = {}
    stats = SideStats()
    end = max(float(duration), 1e-9)

    for interface in interfaces:
        values: dict[str, Any] = {}
        for element in interface.elements:
            target_name = f"{interface.name}.{element.name}"
            status = "NO_MAPPING"
            t = np.array([], dtype=np.float64)
            y = np.array([], dtype=np.float64)

            if element.constant is not None:
                # Two zero-order-hold samples hold the value over the complete simulation.
                t = np.asarray([0.0, end], dtype=np.float64)
                y = np.asarray([element.constant, element.constant], dtype=np.float64)
                status = "CONSTANT"
                stats.constants += 1
            else:
                if element.source:
                    info = decoded.get(element.source)
                    status = "NOT_IN_DBC" if info is None else str(info.get("status", "NOT_IN_DBC"))
                    if info is not None:
                        t = np.asarray(info.get("time", []), dtype=np.float64)
                        y = np.asarray(info.get("data", []), dtype=np.float64)

                if y.size == 0:
                    default = safe_default_value(element.dtype)
                    t = np.asarray([0.0, end], dtype=np.float64)
                    y = np.asarray([default, default], dtype=np.float64)
                    stats.defaulted += 1
                else:
                    stats.decoded += 1
                    # Only decoded samples are transformed: the default and the 0 at t = 0 stay 0.
                    if element.value_map:
                        y = apply_value_map(y, dict(element.value_map), target_name)
                    if element.formula:
                        y = apply_signal_formula(y, element.formula, target_name)
                    if prepend_zero and t.size > 0 and float(t[0]) > INPUT_ZERO_TIME_EPS:
                        t = np.insert(t, 0, 0.0)
                        y = np.insert(np.asarray(y, dtype=np.float64), 0, 0.0)

                if status == "NOT_IN_DBC":
                    log(f"  [WARN] {target_name}: its CAN Signal or Message is not in the DBC files; it holds 0.")

            # Keep the leaf intentionally simple and MATLAB-readable.
            values[element.name] = {
                "Time": np.asarray(t, dtype=np.float64).reshape(-1, 1),
                "Data": cast_signal_data(y, element.dtype).reshape(-1, 1),
            }

            stats.signals += 1
            if status == "NO_MAPPING":
                stats.no_mapping += 1
            elif status == "NOT_IN_DBC":
                stats.not_in_dbc += 1
            elif status == "NO_BLF_SAMPLES":
                stats.no_blf_samples += 1
            elif status == "DECODED_AMBIGUOUS_DBC":
                stats.ambiguous_dbc += 1

        if values:
            scenario[interface.name] = values
            stats.interfaces += 1

    return scenario, stats


def matlab_quote(path_or_text: str) -> str:
    """Escape text for a MATLAB single-quoted character vector."""
    return str(path_or_text).replace("'", "''")


def save_raw_scenarios_mat(
    path: Path,
    input_scenario: dict[str, Any],
    output_scenario: dict[str, Any],
) -> None:
    """Write both prepared scenarios into one temporary MAT file."""
    from scipy.io import savemat

    if not input_scenario and not output_scenario:
        raise RuntimeError("At least one input/output raw scenario must be non-empty.")
    savemat(
        path,
        {
            "RawInputScenario": input_scenario,
            "RawOutputScenario": output_scenario,
        },
        do_compression=True,
        long_field_names=True,
    )


def make_batch_dataset_packager_script(
    jobs: list[tuple[Path, Path | None, Path | None]], script_path: Path
) -> None:
    """Build all Dataset files in one MATLAB session."""
    lines = ["%% AUTO-GENERATED BLF batch packager", "jobs = {"]
    for raw_mat, input_mat, output_mat in jobs:
        lines.append(
            f"    '{matlab_quote(str(raw_mat))}', "
            f"'{matlab_quote(str(input_mat)) if input_mat else ''}', "
            f"'{matlab_quote(str(output_mat)) if output_mat else ''}';"
        )
    lines += [
        "};",
        "for k = 1:size(jobs, 1)",
        "    S = load(jobs{k,1}, 'RawInputScenario', 'RawOutputScenario');",
        "    for side = 2:3",
        "        if isempty(jobs{k,side}), continue; end",
        "        if side == 2, raw = S.RawInputScenario; else, raw = S.RawOutputScenario; end",
        "        Scenario = localBuildDataset(raw);",
        "        save(jobs{k,side}, 'Scenario', '-v7.3');",
        "        fprintf('[PACKAGER] %d/%d side=%d elements=%d\\n', k, size(jobs,1), side, numElements(Scenario));",
        "    end",
        "end",
    ]
    lines += [
        "function Scenario = localBuildDataset(rawScenario)",
        "    Scenario = Simulink.SimulationData.Dataset;",
        "    Scenario.Name = 'Scenario';",
        "    interfaceNames = fieldnames(rawScenario);",
        "    for ii = 1:numel(interfaceNames)",
        "        interfaceName = interfaceNames{ii};",
        "        rawBus = rawScenario.(interfaceName);",
        "        busValue = struct();",
        "        elementNames = fieldnames(rawBus);",
        "        for ee = 1:numel(elementNames)",
        "            elementName = elementNames{ee};",
        "            leaf = rawBus.(elementName);",
        "            if ~isfield(leaf, 'Time') || ~isfield(leaf, 'Data')",
        "                error('Invalid raw leaf: %s.%s', interfaceName, elementName);",
        "            end",
        "            t = double(leaf.Time(:));",
        "            y = leaf.Data;",
        "            if isvector(y) && numel(y) == numel(t)",
        "                y = reshape(y, [], 1);",
        "            end",
        "            if size(y,1) ~= numel(t)",
        "                error('Time/Data size mismatch for %s.%s', interfaceName, elementName);",
        "            end",
        "            ts = timeseries(y, t, 'Name', elementName);",
        "            try",
        "                ts.DataInfo.Interpolation = tsdata.interpolation('zoh');",
        "            catch",
        "            end",
        "            busValue.(elementName) = ts;",
        "        end",
        "        Scenario = addElement(Scenario, busValue, interfaceName);",
        "    end",
        "end",
    ]
    script_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# A headless MATLAB packaging run that outlasts this (a license dialog, a path problem) is stopped.
MATLAB_BATCH_TIMEOUT_S = 1800
# How often the run is checked for a cancel request and the timeout.
MATLAB_POLL_S = 0.2


def _kill_process_tree(proc: subprocess.Popen) -> None:
    """Stop ``proc`` and the processes it started; MATLAB spawns children that outlive a plain kill."""
    try:
        if os.name == "nt":
            result = subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True, text=True, errors="replace", check=False, timeout=30,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            # 128: the process was already gone.
            if result.returncode not in (0, 128):
                detail = (result.stderr or result.stdout or "").strip()
                log(f"  [WARN] taskkill could not stop MATLAB (exit code {result.returncode}): {detail}")
        else:
            os.killpg(proc.pid, signal.SIGKILL)  # the run was started as the leader of its own group
    except (OSError, subprocess.SubprocessError) as exc:
        log(f"  [WARN] Could not stop the MATLAB process tree: {exc}")
    proc.kill()  # a no-op when the tree is already gone; the fallback when the tree kill failed


def run_matlab_batch(matlab_exe: Path, script_path: Path, cwd: Path) -> None:
    """Run one headless MATLAB process and keep successful output concise.

    The run stops, with its child processes, when the export is cancelled (``PackagingCancelled``) or after
    ``MATLAB_BATCH_TIMEOUT_S`` (``RuntimeError``).
    """
    cmd = [
        str(matlab_exe),
        "-batch",
        f"run('{matlab_quote(str(script_path))}')",
    ]
    cancelled = _cancel_check.get()
    timeout_s = MATLAB_BATCH_TIMEOUT_S
    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
        # A windowed app would otherwise flash a console for the MATLAB process.
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        start_new_session=os.name != "nt",
    )
    deadline = time.monotonic() + timeout_s
    try:
        while True:
            if cancelled is not None and cancelled():
                failure: RuntimeError = PackagingCancelled("MATLAB Dataset packaging was cancelled.")
            elif time.monotonic() >= deadline:
                failure = RuntimeError(f"MATLAB Dataset packaging timed out after {timeout_s:g} s.")
            else:
                try:
                    stdout, stderr = proc.communicate(timeout=MATLAB_POLL_S)
                except subprocess.TimeoutExpired:
                    continue
                break
            _kill_process_tree(proc)
            raise failure
    finally:
        # Whatever ended the run, leave no process or open pipe behind.
        if proc.poll() is None:
            _kill_process_tree(proc)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                stream.close()
    combined = "\n".join(
        part.strip() for part in (stdout, stderr) if part and part.strip()
    )
    if proc.returncode != 0:
        if combined:
            log("\n[MATLAB OUTPUT]")
            log(combined)
        raise RuntimeError(f"MATLAB Dataset packaging failed with exit code {proc.returncode}.")

    # On success, show only lines intentionally emitted by our packager.
    for line in combined.splitlines():
        if "[PACKAGER]" in line:
            log(f"  {line.strip()}")


def print_side_summary(label: str, stats: SideStats) -> None:
    log(
        f"  {label:<8} interfaces={stats.interfaces}, signals={stats.signals}, "
        f"decoded={stats.decoded}, constants={stats.constants}, defaulted={stats.defaulted}"
    )
    issues = []
    for name, value in (
        ("no_mapping", stats.no_mapping),
        ("not_in_dbc", stats.not_in_dbc),
        ("no_blf_samples", stats.no_blf_samples),
        ("ambiguous_dbc", stats.ambiguous_dbc),
    ):
        if value:
            issues.append(f"{name}={value}")
    if issues:
        log(f"           warnings: {', '.join(issues)}")


# -----------------------------------------------------------------------------
# Main
# -----------------------------------------------------------------------------


def _convert(job: SignalExport) -> list[Path]:
    from can_toolbox.canlog.database import DbcAssignment, LogDatabase

    from .mapping import resolve_definitions

    if not job.dbc_sources:
        raise RuntimeError(NO_DBC_MESSAGE)
    total_started = time.perf_counter()
    log("=" * 72)
    log(" Signals -> MAT")
    log("=" * 72)
    job.output_folder.mkdir(parents=True, exist_ok=True)

    log("\n[CONFIG]")
    source = job.definitions.source if job.definitions is not None else None
    log(f"  Definitions : {source or '(DBC names)'}")
    log(f"  DBC         : {', '.join(str(path) for path in job.dbc_sources)}")
    log(f"  Output      : {job.output_folder}")

    started = start_step(1, 3, "Load the DBC definitions")
    signal_candidates, dbc_signal_names = load_dbc_sources(job.dbc_sources)
    finish_step(started, f"{len(dbc_signal_names)} unique CAN signal(s)")
    _stop_if_cancelled()

    started = start_step(2, 3, "Decode the cut and prepare scenarios")
    assignments = job.dbc_assignments or tuple((path, 0) for path in dbc_files(job.dbc_sources))
    resolver = ChannelResolver(
        job.table, LogDatabase.load([DbcAssignment(path, channel) for path, channel in assignments]))
    if job.definitions is None:
        signal_candidates, dropped = drop_overruled(signal_candidates, resolver)
        job.warnings.extend(dropped)
    plan = resolve_definitions(job.definitions, signal_candidates)
    requests = build_decode_requests(plan.requests, signal_candidates)
    decoded, duration = decode_table(job.table, requests, resolver)
    for key, info in decoded.items():
        if info["status"] == "NO_BLF_SAMPLES":  # an element of the definitions that only an overruled DBC describes
            job.warnings.extend(dict.fromkeys(
                f"Holds 0: {c.signal_name} of {c.message_name} ({Path(c.dbc_file).name}), another DBC decodes its frames"
                for c in requests[key] if resolver.overruled(c)))
    job.warnings.extend(several_channels_warnings(decoded))
    # A model needs a value from t = 0; with DBC names only the samples stay as logged.
    input_scenario, input_stats = build_mat_scenario(
        plan.inputs, decoded, duration, prepend_zero=job.definitions is not None)
    output_scenario, output_stats = build_mat_scenario(plan.outputs, decoded, duration, prepend_zero=False)
    if not input_scenario and not output_scenario:
        raise RuntimeError("The DBC files define no signal to export.")
    if input_scenario and output_scenario:
        input_mat = job.output_folder / f"{job.base_name}_input.mat"
        output_mat = job.output_folder / f"{job.base_name}_output.mat"
    else:
        plain = job.output_folder / f"{job.base_name}.mat"
        input_mat = plain if input_scenario else None
        output_mat = plain if output_scenario else None
    written = [path for path in (input_mat, output_mat) if path]
    print_side_summary("Input", input_stats)
    print_side_summary("Output", output_stats)
    finish_step(started, "Prepared the scenarios")
    _stop_if_cancelled()

    if job.output_format == "mat":
        from scipy.io import savemat

        _publish(job, [
            (target, partial(savemat, mdict={"Scenario": scenario}, do_compression=True, long_field_names=True))
            for target, scenario in ((input_mat, input_scenario), (output_mat, output_scenario)) if target])
    else:
        _package_dataset(job, input_scenario, output_scenario, input_mat, output_mat)

    log("\n[SUMMARY]")
    log(f"  MAT files : {len(written)}")
    log(f"  Output    : {job.output_folder}")
    log(f"  Total     : {time.perf_counter() - total_started:.2f}s")
    log("  MATLAB    : " + ("1 headless -batch invocation" if job.output_format == "dataset" else "not required"))
    return written


def _publish(job: SignalExport, writers: list[tuple[Path, Callable[[Path], Any]]]) -> None:
    """Write each file beside its target, then move them all into place.

    A save that fails or is cancelled leaves the targets as they were, never half a file or a new input beside
    an old output.
    """
    staged: list[tuple[Path, Path]] = []
    try:
        for target, write in writers:
            temporary = target.with_name(target.name + ".tmp.mat")  # ends in .mat, or savemat appends it
            staged.append((temporary, target))
            write(temporary)
        _stop_if_cancelled()  # a save cannot be interrupted, so ask once more before anything is replaced
        for temporary, target in staged:
            os.replace(temporary, target)
            if job.on_file is not None:
                job.on_file(target)
    finally:
        for temporary, _target in staged:
            with contextlib.suppress(OSError):  # must not replace the error that stopped the run
                temporary.unlink(missing_ok=True)


def _package_dataset(job, input_scenario, output_scenario, input_mat, output_mat) -> None:
    started = start_step(3, 3, "Package Dataset MAT files (one MATLAB launch)")
    # ``ignore_cleanup_errors``: after a killed run, a MATLAB child may hold a file for a moment longer, and
    # the error that stopped the run must not be replaced by a failure to delete the scratch folder.
    with tempfile.TemporaryDirectory(prefix="signal_editor_dataset_", ignore_cleanup_errors=True) as td:
        workdir = Path(td)
        raw_mat = workdir / "raw.mat"
        save_raw_scenarios_mat(raw_mat, input_scenario, output_scenario)
        # MATLAB saves into the scratch folder; a file moves to the output folder only after a clean run,
        # so a cancelled or timed-out run leaves nothing half written there.
        staged_input = workdir / "staged_input.mat" if input_mat else None
        staged_output = workdir / "staged_output.mat" if output_mat else None
        helper = workdir / "package_datasets.m"
        make_batch_dataset_packager_script([(raw_mat, staged_input, staged_output)], helper)
        run_matlab_batch(job.matlab_exe, helper, cwd=workdir)
        pairs = [(staged, final) for staged, final in ((staged_input, input_mat), (staged_output, output_mat))
                 if staged is not None]
        missing = [str(final) for staged, final in pairs if not staged.is_file()]
        if missing:
            raise RuntimeError("MATLAB did not create expected MAT files:\n" + "\n".join(missing))
        # Copied, not renamed: the scratch folder may be on another drive than the output folder.
        _publish(job, [(final, partial(shutil.copyfile, staged)) for staged, final in pairs])
    finish_step(started, "Dataset packaged")


def convert(
    job: SignalExport,
    log_callback: Callable[[str], None] | None = None,
    *,
    cancel: Callable[[], bool] | None = None,
) -> list[Path]:
    """Run one export and return the files it wrote.

    ``log_callback`` receives every log line and stays local to this context. ``cancel`` returns true once
    the caller wants to stop: a running MATLAB packaging process is then killed and ``RuntimeError`` raised.
    """
    token = _log_callback.set(log_callback)
    cancel_token = _cancel_check.set(cancel)
    try:
        return _convert(job)
    finally:
        _cancel_check.reset(cancel_token)
        _log_callback.reset(token)
