"""Log Viewer workspaces: the measurement, DBCs, trace settings and plotted signals in one JSON file (Qt-free)."""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, field
from pathlib import Path

from can_toolbox.canlog.bitrate import Bitrate
from can_toolbox.canlog.events import MAX_PINS, EventKey
from can_toolbox.canlog.markers import MAX_MARKERS, Marker, MarkerSet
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
# 7: markers, pinned events and the trace reference (phase A); signal condition, lane layout and Y
#    ranges (phase B); bus bitrates (phase C). Files without these blocks open with none.
#    7 (2.6): sources no longer store channels; older choices are reported and ignored.
# 8: several Graphics pages (graph.pages, graph.active); files up to 7 read as one page.
# 9 (2.9): no channel mapping (sets and per-source choices of older files are reported and ignored); a plotted
#    DBC signal with channel -1 (AUTO_CHANNEL) follows its message to the channel its DBC decodes it on.
#    9 (2.14): an optional "export" block names the signal definitions file and its switch; 2.13 ignores it.
VERSION = 9
TRACE_MODES = ("chronological", "fixed")
# The values of ``measurement.MergeMode`` (that module needs the engine stack, this one must not).
MERGE_MODES = ("date_time", "timestamp_only")


# A source can be shifted by at most this many seconds (about ten years): far below where int64 ns wrap.
OFFSET_LIMIT_S = 3.2e8


class WorkspaceError(ValueError):
    """The file is not a readable workspace."""


LAYOUT_SEPARATE = "separate"   # every signal of the group in a lane of its own (as before)
LAYOUT_ONE_LANE = "one_lane"   # the group's visible signals drawn over each other in one lane
LAYOUTS = (LAYOUT_SEPARATE, LAYOUT_ONE_LANE)
Y_MODES = ("auto", "fixed")


@dataclass(frozen=True)
class YRange:
    """How a lane scales its Y axis: ``"auto"`` follows the data on screen, ``"fixed"`` shows low..high.

    ``low``/``high`` is the stored range (None until one is stored); it is kept while the mode is auto
    so Restore can bring it back. ValueError for an unknown mode, a half-stored range, a range that is
    not finite with low < high, or a fixed mode without a range.
    """

    mode: str = "auto"
    low: float | None = None
    high: float | None = None

    def __post_init__(self) -> None:
        if self.mode not in Y_MODES:
            raise ValueError(f"Unknown Y range mode {self.mode!r}")
        if (self.low is None) != (self.high is None):
            raise ValueError("A stored Y range needs both a low and a high value")
        if self.low is not None and not (math.isfinite(self.low) and math.isfinite(self.high)
                                         and self.low < self.high):
            raise ValueError("A Y range needs finite values with low below high")
        if self.mode == "fixed" and self.low is None:
            raise ValueError("A fixed Y range needs a low and a high value")

    @property
    def stored(self) -> bool:
        return self.low is not None


@dataclass(frozen=True)
class PlottedSignal:
    """One signal in the graph list, with how it is shown."""

    ref: SignalRef
    visible: bool = True
    color: int | None = None
    # The Y range of the signal's own lane (not used while its group draws one lane).
    y_range: YRange = YRange()


@dataclass(frozen=True)
class SignalGroup:
    name: str
    signals: tuple[PlottedSignal, ...] = ()
    expanded: bool = True
    layout: str = LAYOUT_SEPARATE
    # The Y range of the group's lane while its layout is one lane.
    y_range: YRange = YRange()

    def __post_init__(self) -> None:
        if self.layout not in LAYOUTS:
            raise ValueError(f"Unknown group layout {self.layout!r}")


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


@dataclass(frozen=True)
class GraphicsPage:
    """One Graphics tab: its signal list, groups (with layout and Y ranges) and plot mode. ``name`` "" is the default."""

    name: str = ""
    signals: tuple[PlottedSignal, ...] = ()
    groups: tuple[SignalGroup, ...] = ()
    plot_mode: bool = False
    # The tab's own cursors and whether both are on; kept only while the tabs are not synchronized.
    cursors: tuple[float, float] | None = None
    measure: bool = False


@dataclass(frozen=True)
class Workspace:
    sources: tuple[SourceEntry, ...] = ()
    merge_mode: str = "date_time"
    # The bitrates the user typed per channel, for the bus-load estimate (a DBC's own are read from the DBC).
    bitrates: tuple[tuple[int, Bitrate], ...] = ()
    dbcs: tuple[tuple[str, int], ...] = ()
    filter: str = ""
    channel: int = 0
    direction: str = "all"
    errors: bool = True
    mode: str = "fixed"
    time: str = "relative"
    graphics: tuple[GraphicsPage, ...] = (GraphicsPage(),)
    active_graphics: int = 0
    cursors: tuple[float, float] = (0.0, 0.0)
    measure: bool = False
    # Whether every Graphics tab shows the same time range and cursors (files without the key: yes).
    sync_tabs: bool = True
    display: TraceDisplay = TraceDisplay()
    # Whether the trace filter text is a regular expression (files before this had none: plain text).
    filter_regex: bool = False
    # Match case and Whole word of the filter's name fragments (files before these had neither).
    filter_case: bool = False
    filter_word: bool = False
    # The trace's signal condition as typed ("" for none), e.g. ``EngSpeed > 3000``.
    condition: str = ""
    # The user's markers (markers read from a log are read from the file again, never saved).
    markers: MarkerSet = MarkerSet()
    # Frames pinned above the trace, in the order they were pinned (at most MAX_PINS).
    pins: tuple[EventKey, ...] = ()
    # The frame the trace compares Time and Data with (``time == "reference"`` shows Δt to it).
    reference: EventKey | None = None
    # The signal definitions of MAT signals / Dataset export and whether they are used; None: the file says nothing.
    export_definitions: str | None = None
    export_use_definitions: bool | None = None
    # Remarks made while reading the file (not part of the workspace itself); the window shows them.
    notes: tuple[str, ...] = field(default=(), compare=False)
    # (source path, channels) an older file chose; never applied (every channel loads). ``save_workspace`` writes
    # them back only for a workspace object that carries them; the window never sets this, so its saves drop them.
    legacy_channels: tuple[tuple[str, tuple[int, ...]], ...] = field(default=(), compare=False)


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
    data["y_range"] = _y_range_data(plotted.y_range)
    return data


def _y_range_data(y_range: YRange) -> dict:
    return {"mode": y_range.mode, "low": y_range.low, "high": y_range.high}


def _read_y_range(item) -> YRange:
    """A stored Y range; a missing one (files before format 7) is automatic."""
    if item is None:
        return YRange()
    if not isinstance(item, dict):
        raise ValueError("A Y range must be an object with a mode, low and high")
    low, high = item.get("low"), item.get("high")
    return YRange(str(item.get("mode", "auto")), None if low is None else float(low),
                  None if high is None else float(high))


def _read_signal(item: dict) -> PlottedSignal:
    """Read one plotted signal; version 1 files have no visibility or colour."""
    ref = SignalRef(int(item["channel"]), int(item["id"]), str(item["message"]), str(item["signal"]))
    color = item.get("color")
    return PlottedSignal(ref, bool(item.get("visible", True)), None if color is None else int(color),
                         _read_y_range(item.get("y_range")))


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




def _export_data(workspace: Workspace, base: Path) -> dict:
    block: dict = {}
    if workspace.export_definitions is not None:
        block["definitions"] = _portable(workspace.export_definitions, base)
    if workspace.export_use_definitions is not None:
        block["use_definitions"] = workspace.export_use_definitions
    return {"export": block} if block else {}


def _read_export(block, base: Path) -> dict:
    if not isinstance(block, dict):
        raise TypeError("the export block must be an object")
    definitions, use = block.get("definitions"), block.get("use_definitions")
    if definitions is not None and not isinstance(definitions, str):
        raise TypeError("the definitions file must be a path")
    if use is not None and not isinstance(use, bool):
        raise TypeError("use_definitions must be true or false")
    return {"export_definitions": None if definitions is None else _resolve(definitions, base),
            "export_use_definitions": use}


def _markers_data(markers: MarkerSet) -> dict:
    return {
        "start_time": markers.start_time,
        "items": [
            {
                "time_ns": marker.time_ns, "name": marker.name, "color": marker.color,
                "comment": marker.comment, "group": marker.group, "locked": marker.locked,
                "visible": marker.visible,
            }
            for marker in markers.user()
        ],
    }


def _read_markers(block) -> MarkerSet:
    """Version 7: the ``markers`` block; ids are numbered in file order."""
    if not isinstance(block, dict):
        raise TypeError("the markers must be an object")
    start_time = block.get("start_time", 0.0)
    if isinstance(start_time, bool) or not isinstance(start_time, (int, float)):
        raise TypeError("the marker start time is not a number")
    if not math.isfinite(start_time) or start_time < 0:
        raise ValueError("the marker start time must be zero or more")
    items = block.get("items", [])
    if not isinstance(items, list):
        raise TypeError("the marker list must be an array")
    if len(items) > MAX_MARKERS:
        raise ValueError(f"more than {MAX_MARKERS} markers")
    found = []
    for number, item in enumerate(items, 1):
        if not isinstance(item, dict):
            raise TypeError("a marker must be an object")
        time_ns = item["time_ns"]
        if isinstance(time_ns, bool) or not isinstance(time_ns, int):
            raise TypeError("a marker time must be a whole number of nanoseconds")
        color = item.get("color")
        found.append(Marker(
            id=number, time_ns=time_ns, name=str(item.get("name", "")), color=None if color is None else str(color),
            comment=str(item.get("comment", "")), group=str(item.get("group", "")),
            locked=bool(item.get("locked", False)), visible=bool(item.get("visible", True)),
        ))
    return MarkerSet(tuple(found), float(start_time))


def _pins_data(pins: tuple[EventKey, ...], base: Path) -> list[dict]:
    return [{"source": _portable(pin.source, base), "channel": pin.channel, "key": pin.key, "time_ns": pin.time_ns}
            for pin in pins]


def _whole_number(value, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{what} must be a whole number")
    return value


def _read_pins(items, base: Path) -> tuple[EventKey, ...]:
    """The ``trace.pins`` list of version 7; a file without it has no pins."""
    if not isinstance(items, list):
        raise TypeError("the pinned events must be an array")
    if len(items) > MAX_PINS:
        raise ValueError(f"more than {MAX_PINS} pinned events")
    pins = []
    for item in items:
        if not isinstance(item, dict):
            raise TypeError("a pinned event must be an object")
        pins.append(EventKey(
            source=_resolve(str(item.get("source", "")), base),
            channel=_whole_number(item["channel"], "a pinned channel"),
            key=_whole_number(item["key"], "a pinned message key"),
            time_ns=_whole_number(item["time_ns"], "a pinned time"),
        ))
    return tuple(pins)


def _page_data(page: GraphicsPage) -> dict:
    return {
        "name": page.name,
        "groups": [
            {
                "name": group.name,
                "expanded": group.expanded,
                "layout": group.layout,
                "y_range": _y_range_data(group.y_range),
                "signals": [_signal_data(plotted) for plotted in group.signals],
            }
            for group in page.groups
        ],
        "signals": [_signal_data(plotted) for plotted in page.signals],
        "plot_mode": page.plot_mode,
        # Written only for tabs with cursors of their own, so a workspace without them stays as it was.
        **({"cursors": list(page.cursors), "measure": page.measure} if page.cursors is not None else {}),
    }


def _read_page(item: dict) -> GraphicsPage:
    if not isinstance(item, dict):
        raise TypeError("a Graphics page must be an object")
    return GraphicsPage(
        name=str(item.get("name", "")),
        signals=tuple(_read_signal(entry) for entry in item.get("signals", [])),
        groups=tuple(
            SignalGroup(
                name=str(group.get("name", "")),
                signals=tuple(_read_signal(entry) for entry in group.get("signals", [])),
                expanded=bool(group.get("expanded", True)),
                layout=str(group.get("layout", LAYOUT_SEPARATE)),
                y_range=_read_y_range(group.get("y_range")),
            )
            for group in item.get("groups", [])
        ),
        plot_mode=bool(item.get("plot_mode", False)),
        cursors=_read_cursors(item["cursors"]) if item.get("cursors") is not None else None,
        measure=bool(item.get("measure", False)),
    )


def _read_cursors(values) -> tuple[float, float]:
    first, second = ([float(value) for value in values] + [0.0, 0.0])[:2]
    return first, second


def _read_graphics(graph: dict, version: int) -> tuple[tuple[GraphicsPage, ...], int]:
    """The Graphics pages and the active one; files before format 8 hold one page directly under ``graph``."""
    if version < 8:
        return (_read_page(graph),), 0
    pages = graph.get("pages")
    if not isinstance(pages, list) or not pages:
        raise ValueError("the graph needs at least one page")
    active = int(graph.get("active", 0))
    if not 0 <= active < len(pages):
        raise ValueError(f"the active Graphics page {active} does not exist")
    return tuple(_read_page(item) for item in pages), active


def save_workspace(path: Path, workspace: Workspace) -> Path:
    path = Path(path)
    base = path.resolve().parent
    legacy = dict(workspace.legacy_channels)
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
                    **({"channels": list(legacy[source.path])} if source.path in legacy else {}),
                }
                for source in workspace.sources
            ],
            "bitrates": [
                {"channel": channel, "nominal": bitrate.nominal, "data": bitrate.data}
                for channel, bitrate in workspace.bitrates
            ],
        },
        "dbcs": [{"path": _portable(dbc, base), "channel": channel} for dbc, channel in workspace.dbcs],
        **_export_data(workspace, base),
        "trace": {
            "filter": workspace.filter,
            "filter_regex": workspace.filter_regex,
            # Written only when on, so a workspace that uses neither stays as it was.
            **({"filter_case": True} if workspace.filter_case else {}),
            **({"filter_word": True} if workspace.filter_word else {}),
            "condition": workspace.condition,
            "channel": workspace.channel,
            "direction": workspace.direction,
            "errors": workspace.errors,
            "mode": workspace.mode,
            "time": workspace.time,
            "pins": _pins_data(workspace.pins, base),
            "reference": _pins_data((workspace.reference,), base)[0] if workspace.reference else None,
            "display": {
                "id": "hex" if workspace.display.id_hex else "dec",
                "data": "hex" if workspace.display.data_hex else "dec",
                "values": "symbolic" if workspace.display.symbolic else "numeric",
            },
        },
        "markers": _markers_data(workspace.markers),
        "graph": {
            "pages": [_page_data(page) for page in workspace.graphics],
            "active": workspace.active_graphics,
            "cursors": list(workspace.cursors),
            "measure": workspace.measure,
            **({} if workspace.sync_tabs else {"sync": False}),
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


def _legacy_channels(file: str, channels) -> tuple[tuple[str, tuple[int, ...]], str]:
    """The (path, sorted channels) an older file chose for ``file`` and the note saying they are ignored."""
    chosen = tuple(sorted(int(number) for number in channels))
    listed = "CAN " + ", ".join(str(number) for number in chosen)
    return (file, chosen), (f"{Path(file).name}: the channel choice of an older version ({listed}) is ignored; "
                            "every channel is loaded")


_NO_MAPPING = "The channel mapping of an older version is ignored; logs open with the channels they were logged on"


def _read_measurement(data: dict, base: Path) -> tuple[tuple[SourceEntry, ...], str, tuple[str, ...],
                                                       tuple[tuple[str, tuple[int, ...]], ...]]:
    """Version 6: the ``measurement`` block. A source's ``channels`` (before 2.6) and the channel mapping (before
    2.9: ``mapping_sets`` and a source's ``mapping``) are only reported."""
    block = data.get("measurement", {})
    if not isinstance(block, dict):
        raise TypeError("the measurement must be an object")
    merge_mode = str(block.get("merge_mode", "date_time"))
    if merge_mode not in MERGE_MODES:
        raise ValueError(f"unknown merge mode {merge_mode!r}")
    sources: list[SourceEntry] = []
    notes: list[str] = []
    mapped = bool(block.get("mapping_sets"))
    legacy: list[tuple[str, tuple[int, ...]]] = []
    for item in block.get("sources", []):
        file = _resolve(str(item["path"]), base)
        if not file:
            raise ValueError("a source has no path")
        mapped = mapped or item.get("mapping") is not None
        channels = item.get("channels")
        if channels is not None:
            chosen, note = _legacy_channels(file, channels)
            legacy.append(chosen)
            notes.append(note)
        sources.append(SourceEntry(
            path=file, enabled=bool(item.get("enabled", True)), offset_ns=_read_offset(item.get("offset_ns", 0), file),
        ))
    if len({str(Path(source.path)).casefold() for source in sources}) != len(sources):
        raise ValueError("a log is listed twice")
    if mapped:
        notes.append(_NO_MAPPING)
    return tuple(sources), merge_mode, tuple(notes), tuple(legacy)


def _read_bitrates(data: dict) -> tuple[tuple[int, Bitrate], ...]:
    """The ``measurement.bitrates`` list; a file without it has none. BitrateError (a ValueError) for a bad value."""
    items = data.get("measurement", {}).get("bitrates", [])
    if not isinstance(items, list):
        raise TypeError("the bitrates must be an array")
    result: list[tuple[int, Bitrate]] = []
    for item in items:
        if not isinstance(item, dict):
            raise TypeError("a bitrate must be an object")
        channel = _whole_number(item["channel"], "a bitrate channel")
        if channel < 0 or channel in {number for number, _ in result}:
            raise ValueError(f"channel {channel} has no bitrate of its own or is listed twice")
        data_rate = item.get("data")
        result.append((channel, Bitrate(_whole_number(item["nominal"], "a nominal bitrate"),
                                        None if data_rate is None else _whole_number(data_rate, "a data bitrate"))))
    return tuple(sorted(result, key=lambda entry: entry[0]))


def _read_old_logs(data: dict, base: Path) -> tuple[tuple[SourceEntry, ...], tuple[str, ...],
                                                    tuple[tuple[str, tuple[int, ...]], ...]]:
    """Versions 1-5: ``logs`` (or the single ``log``) and the ``active`` one; per-log ``channels`` are only reported."""
    # Version 1 and 2 hold a single log; version 3 holds a list.
    logs = tuple(_resolve(str(item), base) for item in data.get("logs", []) if str(item))
    log = _resolve(str(data.get("log", "")), base)
    if not logs and log:
        logs = (log,)
    active = max(0, min(int(data.get("active", 0)), max(len(logs) - 1, 0)))
    chosen = {
        str(Path(_resolve(str(item["log"]), base))): item["channels"] for item in data.get("channels", [])
    }
    sources = tuple(SourceEntry(path=file, enabled=index == active) for index, file in enumerate(logs))
    legacy: list[tuple[str, tuple[int, ...]]] = []
    notes: list[str] = []
    for source in sources:
        channels = chosen.get(str(Path(source.path)))
        if channels is not None:
            choice, note = _legacy_channels(source.path, channels)
            legacy.append(choice)
            notes.append(note)
    return sources, tuple(notes), tuple(legacy)


def _read_version(data: dict, name: str) -> int:
    """The format version a file declares (0 when it says none); anything that is not a whole JSON number from 0
    up is a damaged file, reported as a :class:`WorkspaceError` like any other."""
    declared = data.get("version", 0)
    if isinstance(declared, bool) or not isinstance(declared, int) or declared < 0:
        raise WorkspaceError(f"{name} has an invalid version: {declared!r}")
    return declared


def load_workspace(path: Path) -> Workspace:
    path = Path(path)
    base = path.resolve().parent
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise WorkspaceError(f"Cannot read workspace {path.name}: {exc}") from exc
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise WorkspaceError(f"{path.name} is not a CAN Toolbox workspace")
    version = _read_version(data, path.name)
    if version > VERSION:
        raise WorkspaceError(f"{path.name} was saved by a newer CAN Toolbox (version {data.get('version')})")
    try:
        if version >= 6:
            sources, merge_mode, notes, legacy = _read_measurement(data, base)
        else:
            sources, notes, legacy = _read_old_logs(data, base)
            merge_mode = "date_time"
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
        graphics, active_graphics = _read_graphics(graph, version)
        return Workspace(
            sources=sources,
            merge_mode=merge_mode,
            bitrates=_read_bitrates(data) if version >= 6 else (),
            dbcs=tuple((_resolve(str(item["path"]), base), int(item.get("channel", 0))) for item in data.get("dbcs", [])),
            filter=str(trace.get("filter", "")),
            filter_regex=bool(trace.get("filter_regex", False)),
            filter_case=bool(trace.get("filter_case", False)),
            filter_word=bool(trace.get("filter_word", False)),
            condition=str(trace.get("condition", "")),
            channel=int(trace.get("channel", 0)),
            direction=str(trace.get("direction", "all")),
            errors=bool(trace.get("errors", True)),
            mode=mode,
            time=str(trace.get("time", "relative")),
            graphics=graphics,
            active_graphics=active_graphics,
            cursors=tuple((cursors + [0.0, 0.0])[:2]),
            measure=bool(graph.get("measure", False)),
            sync_tabs=bool(graph.get("sync", True)),
            display=display,
            markers=_read_markers(data["markers"]) if version >= 7 and "markers" in data
            else MarkerSet(),
            pins=_read_pins(trace["pins"], base) if "pins" in trace else (),
            reference=_read_pins([trace["reference"]], base)[0] if trace.get("reference") is not None else None,
            notes=notes,
            legacy_channels=legacy,
            **_read_export(data.get("export", {}), base),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise WorkspaceError(f"Workspace {path.name} has an invalid entry: {exc}") from exc
