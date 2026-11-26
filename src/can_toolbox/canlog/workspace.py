"""Log Viewer workspaces: the measurement, DBCs, trace settings and plotted signals in one JSON file (Qt-free)."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from can_toolbox.canlog.channel_map import ChannelMapSet, ChannelPair, validate_sets
from can_toolbox.canlog.refs import SignalRef

SUFFIX = ".cantoolbox.json"
FORMAT = "can-toolbox-workspace"
# 2: the graph keeps groups, per-signal visibility and colours.
# 3: several logs can be open at once. Files without "channels" load the default channels
#    (those with a DBC); older releases ignore the key.
# 4: the trace "mode" (chronological or fixed position) is stored again. Files from 2.4 have no mode
#    and open in fixed position.
# 5: trace display options and the regular-expression filter flag.
# 6: a measurement: sources (enabled, offset, channel mapping, channels), merge mode, mapping sets.
#    It replaces "log", "logs", "active" and "channels"; older files read as a measurement whose
#    active log is the only enabled source.
VERSION = 6
TRACE_MODES = ("chronological", "fixed")
# The values of ``measurement.MergeMode`` (that module needs the engine stack, this one must not).
MERGE_MODES = ("date_time", "timestamp_only")


# A source can be shifted by at most this many seconds (about ten years): far below where int64 ns wrap.
OFFSET_LIMIT_S = 3.2e8


class WorkspaceError(ValueError):
    """The file is not a readable workspace."""


@dataclass(frozen=True)
class PlottedSignal:
    """One signal in the graph list, with how it is shown."""

    ref: SignalRef
    visible: bool = True
    color: int | None = None


@dataclass(frozen=True)
class SignalGroup:
    name: str
    signals: tuple[PlottedSignal, ...] = ()
    expanded: bool = True


@dataclass(frozen=True)
class TraceDisplay:
    """How the trace writes IDs, data bytes and signal values; also what Copy puts on the clipboard."""

    id_hex: bool = True
    data_hex: bool = True
    # True: a value-table name next to the number (as before); False: the number alone.
    symbolic: bool = True


@dataclass(frozen=True)
class SourceEntry:
    """One log of the measurement as the workspace stores it."""

    path: str
    enabled: bool = True
    offset_ns: int = 0
    # A name in ``Workspace.mapping_sets``; None: channels as logged.
    mapping: str | None = None
    # The destination channels the user chose to load; None: the default.
    channels: tuple[int, ...] | None = None


@dataclass(frozen=True)
class Workspace:
    sources: tuple[SourceEntry, ...] = ()
    merge_mode: str = "date_time"
    mapping_sets: tuple[ChannelMapSet, ...] = ()
    dbcs: tuple[tuple[str, int], ...] = ()
    filter: str = ""
    channel: int = 0
    direction: str = "all"
    errors: bool = True
    mode: str = "fixed"
    time: str = "relative"
    signals: tuple[PlottedSignal, ...] = ()
    groups: tuple[SignalGroup, ...] = ()
    cursors: tuple[float, float] = (0.0, 0.0)
    measure: bool = False
    plot_mode: bool = False
    display: TraceDisplay = TraceDisplay()
    # Whether the trace filter text is a regular expression (files before this had none: plain text).
    filter_regex: bool = False
    # Remarks made while reading the file (not part of the workspace itself); the window shows them.
    notes: tuple[str, ...] = field(default=(), compare=False)


def _signal_data(plotted: PlottedSignal) -> dict:
    data = {
        "channel": plotted.ref.channel,
        "id": plotted.ref.key,
        "message": plotted.ref.message,
        "signal": plotted.ref.signal,
        "visible": plotted.visible,
    }
    if plotted.color is not None:
        data["color"] = plotted.color
    return data


def _read_signal(item: dict) -> PlottedSignal:
    """Read one plotted signal; version 1 files have no visibility or colour."""
    ref = SignalRef(int(item["channel"]), int(item["id"]), str(item["message"]), str(item["signal"]))
    color = item.get("color")
    return PlottedSignal(ref, bool(item.get("visible", True)), None if color is None else int(color))


def _portable(path: str, base: Path) -> str:
    """Store paths relative to the workspace folder when they share a drive, so a project folder can move."""
    if not path:
        return ""
    try:
        return Path(os.path.relpath(Path(path).resolve(), base)).as_posix()
    except ValueError:  # different drive on Windows
        return str(Path(path))


def _resolve(path: str, base: Path) -> str:
    if not path:
        return ""
    candidate = Path(path)
    return str(candidate if candidate.is_absolute() else (base / candidate).resolve())


def _mapping_data(mapping: ChannelMapSet) -> dict:
    return {"name": mapping.name,
            "pairs": [{"bus": pair.bus, "source": pair.source, "destination": pair.destination}
                      for pair in mapping.pairs]}


def _read_mapping_set(item: dict) -> ChannelMapSet:
    name = str(item["name"]).strip()
    if not name:
        raise ValueError("a channel mapping set needs a name")
    pairs = tuple(ChannelPair(int(pair["source"]), int(pair["destination"]), str(pair.get("bus", "CAN")))
                  for pair in item.get("pairs", []))
    return ChannelMapSet(name, pairs)


def save_workspace(path: Path, workspace: Workspace) -> Path:
    path = Path(path)
    base = path.resolve().parent
    data = {
        "format": FORMAT,
        "version": VERSION,
        "measurement": {
            "merge_mode": workspace.merge_mode,
            "sources": [
                {
                    "path": _portable(source.path, base),
                    "enabled": source.enabled,
                    "offset_ns": source.offset_ns,
                    "mapping": source.mapping,
                    "channels": None if source.channels is None else sorted(int(n) for n in source.channels),
                }
                for source in workspace.sources
            ],
            "mapping_sets": [_mapping_data(mapping) for mapping in workspace.mapping_sets],
        },
        "dbcs": [{"path": _portable(dbc, base), "channel": channel} for dbc, channel in workspace.dbcs],
        "trace": {
            "filter": workspace.filter,
            "filter_regex": workspace.filter_regex,
            "channel": workspace.channel,
            "direction": workspace.direction,
            "errors": workspace.errors,
            "mode": workspace.mode,
            "time": workspace.time,
            "display": {
                "id": "hex" if workspace.display.id_hex else "dec",
                "data": "hex" if workspace.display.data_hex else "dec",
                "values": "symbolic" if workspace.display.symbolic else "numeric",
            },
        },
        "graph": {
            "groups": [
                {
                    "name": group.name,
                    "expanded": group.expanded,
                    "signals": [_signal_data(plotted) for plotted in group.signals],
                }
                for group in workspace.groups
            ],
            "signals": [_signal_data(plotted) for plotted in workspace.signals],
            "cursors": list(workspace.cursors),
            "measure": workspace.measure,
            "plot_mode": workspace.plot_mode,
        },
    }
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, indent=2), encoding="utf-8")
    temporary.replace(path)
    return path


def _read_offset(value, file: str) -> int:
    """An offset in ns from a workspace; one the time axis cannot hold is an error, not a silent wrap."""
    try:
        offset = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{Path(file).name}: the offset is not a number") from None
    if abs(offset) > OFFSET_LIMIT_S * 1e9:
        raise ValueError(f"{Path(file).name}: the offset is larger than {OFFSET_LIMIT_S:.0f} s")
    return offset


def _read_measurement(data: dict, base: Path) -> tuple[tuple[SourceEntry, ...], str, tuple[ChannelMapSet, ...],
                                                       tuple[str, ...]]:
    """Version 6: the ``measurement`` block."""
    block = data.get("measurement", {})
    if not isinstance(block, dict):
        raise TypeError("the measurement must be an object")
    merge_mode = str(block.get("merge_mode", "date_time"))
    if merge_mode not in MERGE_MODES:
        raise ValueError(f"unknown merge mode {merge_mode!r}")
    sets = tuple(_read_mapping_set(item) for item in block.get("mapping_sets", []))
    validate_sets(sets)
    known = {mapping.name for mapping in sets}
    sources: list[SourceEntry] = []
    notes: list[str] = []
    for item in block.get("sources", []):
        file = _resolve(str(item["path"]), base)
        if not file:
            raise ValueError("a source has no path")
        mapping = item.get("mapping")
        if mapping is not None and str(mapping) not in known:
            notes.append(f"{Path(file).name}: channel mapping '{mapping}' not found; the log opens without mapping")
            mapping = None
        channels = item.get("channels")
        sources.append(SourceEntry(
            path=file, enabled=bool(item.get("enabled", True)), offset_ns=_read_offset(item.get("offset_ns", 0), file),
            mapping=None if mapping is None else str(mapping),
            channels=None if channels is None else tuple(sorted(int(number) for number in channels)),
        ))
    if len({str(Path(source.path)).casefold() for source in sources}) != len(sources):
        raise ValueError("a log is listed twice")
    return tuple(sources), merge_mode, sets, tuple(notes)


def _read_old_logs(data: dict, base: Path) -> tuple[SourceEntry, ...]:
    """Versions 1-5: ``logs`` (or the single ``log``), the ``active`` one and per-log ``channels``."""
    # Version 1 and 2 hold a single log; version 3 holds a list.
    logs = tuple(_resolve(str(item), base) for item in data.get("logs", []) if str(item))
    log = _resolve(str(data.get("log", "")), base)
    if not logs and log:
        logs = (log,)
    active = max(0, min(int(data.get("active", 0)), max(len(logs) - 1, 0)))
    chosen = {
        str(Path(_resolve(str(item["log"]), base))): tuple(sorted(int(number) for number in item["channels"]))
        for item in data.get("channels", [])
    }
    return tuple(
        SourceEntry(path=file, enabled=index == active, channels=chosen.get(str(Path(file))))
        for index, file in enumerate(logs)
    )


def load_workspace(path: Path) -> Workspace:
    path = Path(path)
    base = path.resolve().parent
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise WorkspaceError(f"Cannot read workspace {path.name}: {exc}") from exc
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise WorkspaceError(f"{path.name} is not a CAN Toolbox workspace")
    if int(data.get("version", 0)) > VERSION:
        raise WorkspaceError(f"{path.name} was saved by a newer CAN Toolbox (version {data.get('version')})")
    try:
        if int(data.get("version", 0)) >= 6:
            sources, merge_mode, mapping_sets, notes = _read_measurement(data, base)
        else:
            sources, merge_mode, mapping_sets, notes = _read_old_logs(data, base), "date_time", (), ()
        trace = data.get("trace", {})
        graph = data.get("graph", {})
        # An unknown or missing mode (a file from 2.4) opens in fixed position.
        mode = str(trace.get("mode", "fixed"))
        mode = mode if mode in TRACE_MODES else "fixed"
        cursors = [float(value) for value in graph.get("cursors", [0.0, 0.0])][:2]
        # A file from before 2.5 has no display block: it opens the way the trace always looked.
        shown = trace.get("display", {})
        if not isinstance(shown, dict):
            raise TypeError("the trace display must be an object")
        display = TraceDisplay(
            id_hex=shown.get("id", "hex") != "dec",
            data_hex=shown.get("data", "hex") != "dec",
            symbolic=shown.get("values", "symbolic") != "numeric",
        )
        return Workspace(
            sources=sources,
            merge_mode=merge_mode,
            mapping_sets=mapping_sets,
            dbcs=tuple((_resolve(str(item["path"]), base), int(item.get("channel", 0))) for item in data.get("dbcs", [])),
            filter=str(trace.get("filter", "")),
            filter_regex=bool(trace.get("filter_regex", False)),
            channel=int(trace.get("channel", 0)),
            direction=str(trace.get("direction", "all")),
            errors=bool(trace.get("errors", True)),
            mode=mode,
            time=str(trace.get("time", "relative")),
            signals=tuple(_read_signal(item) for item in graph.get("signals", [])),
            groups=tuple(
                SignalGroup(
                    name=str(item.get("name", "")),
                    signals=tuple(_read_signal(entry) for entry in item.get("signals", [])),
                    expanded=bool(item.get("expanded", True)),
                )
                for item in graph.get("groups", [])
            ),
            cursors=tuple((cursors + [0.0, 0.0])[:2]),
            measure=bool(graph.get("measure", False)),
            plot_mode=bool(graph.get("plot_mode", False)),
            display=display,
            notes=notes,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise WorkspaceError(f"Workspace {path.name} has an invalid entry: {exc}") from exc
