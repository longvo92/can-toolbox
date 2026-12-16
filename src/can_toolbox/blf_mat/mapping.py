"""Turn signal definitions (or the DBCs alone) into the interfaces to decode."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from can_toolbox.blf_mat import converter as core
from can_toolbox.blf_mat.definitions import Definitions, safe_name


@dataclass(frozen=True)
class PlannedElement:
    """One element to fill: from the decoded series ``source``, a constant, or the datatype default."""

    name: str
    dtype: str = "double"
    source: str = ""  # core.decode_key of its CAN signal; "" when it is not read from CAN
    formula: str = ""
    value_map: tuple[tuple[float, float], ...] = ()
    constant: float | None = None


@dataclass(frozen=True)
class PlannedInterface:
    name: str
    elements: tuple[PlannedElement, ...]


@dataclass(frozen=True)
class DecodePlan:
    inputs: tuple[PlannedInterface, ...] = ()
    outputs: tuple[PlannedInterface, ...] = ()
    requests: tuple[tuple[str, str], ...] = ()  # (CAN signal, message or "") to decode


def resolve_definitions(
    definitions: Definitions | None,
    candidates: dict[str, list[core.DbcCandidate]],
) -> DecodePlan:
    """The plan of ``definitions``; without them every DBC message is an interface of its signals."""
    if definitions is None:
        return infer_dbc(candidates)
    requests: dict[str, tuple[str, str]] = {}
    sides = {}
    for side in ("input", "output"):
        planned = []
        for interface in definitions.side(side):
            elements = []
            for element in interface.elements:
                source = ""
                if element.can_signal:
                    source = core.decode_key(element.can_signal, element.message)
                    requests.setdefault(source, (element.can_signal, element.message))
                elements.append(PlannedElement(element.name, element.dtype, source, element.formula,
                                               element.value_map, element.constant))
            planned.append(PlannedInterface(interface.name, tuple(elements)))
        sides[side] = tuple(planned)
    return DecodePlan(sides["input"], sides["output"], tuple(requests.values()))


def infer_dbc(candidates: dict[str, list[core.DbcCandidate]]) -> DecodePlan:
    """Every DBC message as an input interface; adds one decode alias per signal to ``candidates``."""
    buses: dict[tuple, str] = {}
    used_buses: set[str] = set()
    used_elements: dict[tuple, set[str]] = {}
    elements: dict[str, list[PlannedElement]] = {}
    requests = []
    for entries in list(candidates.values()):
        for candidate in entries:
            key = (candidate.dbc_file, candidate.message_name, candidate.frame_id, candidate.is_extended)
            if key not in buses:
                buses[key] = safe_name(candidate.message_name, used_buses)
                used_elements[key] = set()
            bus = buses[key]
            name = safe_name(candidate.signal_name, used_elements[key])
            # Keep same-named signals from different DBC messages independent.
            alias = "blf2mat" + hashlib.sha256(repr(candidate.key).encode()).hexdigest()
            if alias in candidates:
                raise RuntimeError("Internal DBC decode key collision")
            candidates[alias] = [candidate]
            requests.append((alias, ""))
            elements.setdefault(bus, []).append(PlannedElement(name, "double", core.decode_key(alias)))
    inputs = tuple(PlannedInterface(name, tuple(found)) for name, found in elements.items())
    return DecodePlan(inputs, (), tuple(requests))
