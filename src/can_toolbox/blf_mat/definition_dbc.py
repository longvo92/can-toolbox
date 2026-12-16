"""Signal definitions against the DBC files: names that are not there, and an example made from them."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from can_toolbox.blf_mat.definitions import Definitions, Element, Interface, norm, safe_name


@dataclass(frozen=True)
class UnknownReference:
    """A CAN Signal or Message of the definitions that the DBCs do not have."""

    side: str
    interface: str
    element: str
    signal: str
    message: str
    reason: str  # "signal": no such signal; "message": no such message; "signal_in_message": not in that message


@dataclass(frozen=True)
class DefinitionCheck:
    unknown: tuple[UnknownReference, ...] = ()
    skipped_dbcs: tuple[str, ...] = ()  # DBC files that could not be parsed


def dbc_files(sources: Sequence[Path]) -> list[Path]:
    """Each source is one DBC file or a folder searched recursively."""
    paths: list[Path] = []
    for source in sources:
        if source.is_file():
            paths.append(source)
            continue
        paths.extend(sorted(path for path in source.rglob("*") if path.is_file() and path.suffix.lower() == ".dbc"))
    return list(dict.fromkeys(paths))


def _databases(sources: Sequence[Path]) -> tuple[list[Any], list[str]]:
    from can_toolbox.canlog.database import parse_dbc

    databases, skipped = [], []
    for path in dbc_files(sources):
        try:
            databases.append(parse_dbc(path))
        except Exception:  # cantools raises many types; the converter skips such a file too
            skipped.append(path.name)
    if not databases:
        raise RuntimeError("No DBC file could be loaded.")
    return databases, skipped


def check_references(definitions: Definitions, dbc_sources: Sequence[Path]) -> DefinitionCheck:
    """The CAN signals and messages of ``definitions`` that no DBC has, in file order."""
    databases, skipped = _databases(dbc_sources)
    signals: set[str] = set()
    messages: dict[str, set[str]] = {}
    for database in databases:
        for message in database.messages:
            names = {norm(signal.name) for signal in message.signals}
            signals |= names
            messages.setdefault(norm(message.name), set()).update(names)
    unknown = []
    for interface in definitions.interfaces:
        for element in interface.elements:
            if not element.can_signal:
                continue
            if norm(element.can_signal) not in signals:
                reason = "signal"
            elif element.message and norm(element.message) not in messages:
                reason = "message"
            elif element.message and norm(element.can_signal) not in messages[norm(element.message)]:
                reason = "signal_in_message"
            else:
                continue
            unknown.append(UnknownReference(interface.side, interface.name, element.name, element.can_signal,
                                            element.message, reason))
    return DefinitionCheck(tuple(unknown), tuple(skipped))


def _datatype(signal: Any) -> str:
    """The smallest datatype that holds the physical value without loss; ``double`` for a scaled one."""
    if signal.length == 1 and signal.scale == 1 and signal.offset == 0:
        return "boolean"
    if signal.is_float or signal.scale != 1 or signal.offset != 0:
        return "double"
    bits = next((size for size in (8, 16, 32, 64) if signal.length <= size), None)
    return "double" if bits is None else f"{'' if signal.is_signed else 'u'}int{bits}"


# Written when there is no DBC to make an example from: one row of each kind.
SAMPLE = Definitions((
    Interface("VehicleInputs", "input", (
        Element("VehicleSpeed", "single", "VehicleSpeedCAN", formula="/10"),
        Element("GearPosition", "uint8", "GearCAN", "Gearbox", value_map=((0.0, 1.0), (4.0, 2.0), (7.0, 3.0))),
        Element("Enable", "boolean", constant=1.0),
    )),
    Interface("VehicleOutputs", "output", (
        Element("TorqueRequest", "single", "TorqueReqCAN", formula="*0.1"),
    )),
))


def example_definitions(dbc_sources: Sequence[Path]) -> Definitions:
    """Every message and signal of the DBCs, ready to prune and rename; :data:`SAMPLE` without a DBC."""
    if not dbc_sources:
        return SAMPLE
    databases, _skipped = _databases(dbc_sources)
    interfaces: list[Interface] = []
    used_interfaces: set[str] = set()
    for database in databases:
        for message in database.messages:
            if not message.signals:
                continue
            name = safe_name(message.name, used_interfaces)
            used: set[str] = set()
            elements = tuple(Element(safe_name(signal.name, used), _datatype(signal), signal.name, message.name)
                             for signal in message.signals)
            interfaces.append(Interface(name, "input", elements))
    return Definitions(tuple(interfaces))
