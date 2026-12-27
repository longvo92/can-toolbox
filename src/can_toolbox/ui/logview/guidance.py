"""What the empty graph says and offers next, worked out from plain facts, without Qt.

The window collects :class:`Facts` from the measurement and the results its workers have delivered (nothing is read
or decoded for a hint), :func:`guidance` picks the state, and the graph draws it: the text, the busy bar and the
buttons come from the one :class:`Guidance`. Texts are translation keys with their parameters.

A DBC that is only assigned proves nothing: success needs a database that has been applied to the view and
describes at least one data frame of the log on its channel (standard and extended IDs are different messages).
"""

from __future__ import annotations

from dataclasses import dataclass, replace

# Every action a state can offer, and its button.
ACTIONS = {
    "open_log": "Open Log…",
    "retry": "Try Again",
    "show_logs": "Show Logs",
    "add_dbc": "Add DBC…",
    "dbc_files": "DBC Files…",
    "add_signals": "Add Signals…",
    "explore_sample": "Explore sample data",
}


@dataclass(frozen=True)
class Read:
    """A read or a merge in progress."""

    kind: str  # "read", "offset" (shifted again from memory) or "merge"
    name: str = ""
    position: int = 1  # of ``total`` files in the queue
    total: int = 1
    count: int = 0  # logs being merged


@dataclass(frozen=True)
class Failure:
    """The last read, when it failed or was cancelled."""

    name: str
    error: str = ""  # empty: cancelled
    retry: str = ""  # the path to read again; empty when reading again is not the way


@dataclass(frozen=True)
class Measured:
    """What is on screen: one log, or the enabled logs merged."""

    name: str
    logs: int
    frames: int
    duration: float
    channels: tuple[int, ...] = ()
    skipped: tuple[str, ...] = ()  # what the reader could not represent, in its own words


@dataclass(frozen=True)
class Signals:
    """The signal list of the Graphics tab on screen."""

    listed: int = 0
    shown: int = 0  # ticked (or selected, in plot mode)
    pending: bool = False  # a shown signal of the log is still to be decoded
    available: bool = False  # a shown signal has samples
    plot_mode: bool = False


@dataclass(frozen=True)
class Facts:
    online: bool = False
    reading: Read | None = None
    failure: Failure | None = None
    open_logs: int = 0
    measured: Measured | None = None  # None: nothing on screen (always None while online)
    dbc_files: int = 0  # assigned
    dbc_loading: bool = False
    dbc_error: str = ""  # the whole set could not be loaded
    dbc_failed: tuple[str, ...] = ()  # names of assigned files that were not read
    data_frames: bool = True  # the log has frames that carry a message ID and data
    matches: bool = False  # the applied database describes a data frame of the log on its channel
    signals: Signals = Signals()
    fresh: bool = False  # nothing is open, assigned or built yet: the sample may be offered


@dataclass(frozen=True)
class Guidance:
    state: str
    lines: tuple[tuple[str, dict], ...]  # (translation key, parameters)
    action: str = ""  # a key of ACTIONS, or none
    secondary: str = ""
    busy: bool = False


def _line(key: str, **parameters: object) -> tuple[str, dict]:
    return key, parameters


def channel_list(channels) -> str:
    return "CAN " + ", ".join(str(number) for number in channels) if channels else "—"


def guidance(facts: Facts) -> Guidance:
    """The one thing to say and offer for ``facts``."""
    if facts.reading is not None:
        return _reading(facts.reading, facts.measured)
    state = _data_state(facts)
    failure = facts.failure
    if failure is None or facts.online:
        return state
    line = (_line("Could not read {path}: {error}", path=failure.name, error=failure.error) if failure.error
            else _line("Reading {name} was cancelled.", name=failure.name))
    if facts.measured is None:
        return Guidance("failed" if failure.error else "cancelled", (line,),
                        "retry" if failure.retry else "open_log", "open_log" if failure.retry else "")
    # Earlier data is still on screen: say what failed, and keep the next step for what is there.
    return replace(state, lines=(line, *state.lines),
                   secondary=state.secondary or ("retry" if failure.retry and not state.busy else ""))


def _reading(read: Read, earlier: Measured | None) -> Guidance:
    if read.kind == "merge":
        lines = [_line("Merging {count} logs…", count=read.count)]
    elif read.kind == "offset":
        lines = [_line("Applying the offset to {name}…", name=read.name)]
    elif read.total > 1:
        lines = [_line("Reading {name} ({position} of {total})…", name=read.name, position=read.position,
                       total=read.total)]
    else:
        lines = [_line("Reading {name}…", name=read.name)]
    if earlier is not None:
        lines.append(_line("The Trace still shows {name}.", name=earlier.name) if earlier.logs == 1
                     else _line("The Trace still shows the {count} logs merged before.", count=earlier.logs))
    return Guidance("reading", tuple(lines), busy=True)


def _data_state(facts: Facts) -> Guidance:
    measured = facts.measured
    if not facts.online:
        if measured is None:
            if facts.open_logs:
                return Guidance("no_active", (_line("No log is active."),), "show_logs")
            lines = [_line("Open a log to begin, or drop one on the window (BLF, ASC, MF4, TRC, candump or CSV).")]
            if facts.dbc_files:
                lines.append(_line("The assigned DBC files are kept."))
            return Guidance("no_log", tuple(lines), "open_log", "explore_sample" if facts.fresh else "")
        if not measured.frames:
            first = (_line("{name} has no supported CAN frames.", name=measured.name) if measured.logs == 1
                     else _line("The {count} logs have no supported CAN frames.", count=measured.logs))
            return Guidance("no_frames", (first, *(_line("{text}", text=text) for text in measured.skipped)),
                            "open_log")
    if facts.dbc_loading:
        return Guidance("dbc_loading", (_line("Loading the DBC files…"), _line("The Trace can be used meanwhile.")),
                        busy=True)
    if facts.dbc_error:
        return Guidance("dbc_problem", (_line("Cannot load the DBC files: {error}", error=facts.dbc_error),),
                        "dbc_files", "add_signals" if facts.matches else "")
    if facts.dbc_failed:
        lines = [_line("DBC files not read: {names}", names=", ".join(facts.dbc_failed))]
        if facts.matches:
            lines.append(_line("The other DBC files still decode."))
        return Guidance("dbc_problem", tuple(lines), "dbc_files", "add_signals" if facts.matches else "")
    if not facts.dbc_files:
        lines = [] if measured is None else [_summary(measured)]
        lines.append(_line("The Trace already works. Add a DBC file to decode signals."))
        return Guidance("raw", tuple(lines), "add_dbc")
    if not facts.online:
        if not facts.data_frames:
            return Guidance("no_data", (_line("The log has only error or remote frames: nothing to decode."),),
                            "open_log")
        if not facts.matches:
            return Guidance("no_match", (
                _line("No message in the log is described by the assigned DBC files on its channel."),
                _line("Log channels: {channels}. Check the channel of each DBC file, and standard or extended IDs.",
                      channels=channel_list(measured.channels))), "dbc_files")
    return _signal_state(facts)


def _summary(measured: Measured) -> tuple[str, dict]:
    values = {"frames": f"{measured.frames:,}", "duration": f"{measured.duration:.3f}",
              "channels": channel_list(measured.channels)}
    if measured.logs == 1:
        return _line("{name}: {frames} frames, {duration} s, {channels}", name=measured.name, **values)
    return _line("{count} logs: {frames} frames, {duration} s, {channels}", count=measured.logs, **values)


def _signal_state(facts: Facts) -> Guidance:
    signals = facts.signals
    if signals.listed:
        if not signals.shown:
            text = ("Select a signal in the list to plot it." if signals.plot_mode
                    else "All listed signals are hidden. Tick one in the signal list to plot it.")
            return Guidance("hidden", (_line(text),), "add_signals")
        if signals.pending:
            return Guidance("decoding", (_line("Decoding the signals…"),), busy=True)
        if not signals.available:
            text = ("Waiting for samples of the listed signals…" if facts.online
                    else "The shown signals have no samples in this log.")
            return Guidance("unavailable", (_line(text),), "add_signals")
    # With nothing listed there is no list on screen to drag from.
    lines = [_line("Double-click or drag signals from the list to plot them." if signals.listed
                   else "Add signals to plot them.")]
    if not facts.online:
        lines.append(_line("To see the signals of one message, expand its Trace row (double-click it or press →)."))
    return Guidance("matches", tuple(lines), "add_signals")
