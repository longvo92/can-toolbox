"""Synthetic measurement for the Graphics tests: ten messages of ten signals, with sparse, irregular and gapped ones.

Nothing here comes from a real vehicle; it is never written into a user's workspace.
"""

from __future__ import annotations

from pathlib import Path

import can

from can_toolbox.canlog.refs import SignalRef

GROUPS = ("Powertrain", "Battery", "Thermal", "Braking", "EDrive", "Chassis", "Body", "Steering", "Charger", "Climate")
SIGNALS_PER_GROUP = 10
UNITS = ("rpm", "Nm", "V", "A", "degC", "bar", "%", "km/h", "kW", "")
SPEEDS = 0.1          # cycle of a normal message, seconds
DURATION = 60.0
GAP = (20.0, 30.0)    # Braking sends nothing here: its signals have a gap
SPARSE_CYCLE = 5.0    # Climate sends rarely
BASE_TIME = 1_700_000_000.0


def signal_name(group: str, number: int) -> str:
    return f"{group}_{number:02d}"


def ref(group: str, number: int) -> SignalRef:
    """The reference the window uses for signal ``number`` of ``group``: it follows its message."""
    return SignalRef(1, 0x100 + GROUPS.index(group), group, signal_name(group, number)).follow()


def refs(groups=GROUPS) -> list[SignalRef]:
    return [ref(group, number) for group in groups for number in range(SIGNALS_PER_GROUP)]


def _dbc() -> str:
    lines = ['VERSION ""', "NS_ :", "BS_:", "BU_: ECU"]
    for index, group in enumerate(GROUPS):
        lines.append(f"BO_ {0x100 + index} {group}: 8 ECU")
        for number in range(SIGNALS_PER_GROUP):
            unit = UNITS[number]
            # Six bits each: ten signals fit the eight bytes.
            lines.append(f' SG_ {signal_name(group, number)} : {number * 6}|6@1+ (1,0) [0|63] "{unit}" ECU')
    return "\n".join(lines) + "\n"


def _payload(step: int, group: int) -> bytes:
    value = 0
    for number in range(SIGNALS_PER_GROUP):
        value |= ((step // (number + 1) + group * 3 + number) % 64) << (number * 6)
    return value.to_bytes(8, "little")


def _times(index: int) -> list[float]:
    group = GROUPS[index]
    if group == "Climate":
        return [step * SPARSE_CYCLE for step in range(int(DURATION / SPARSE_CYCLE) + 1)]
    times = [step * SPEEDS for step in range(int(DURATION / SPEEDS) + 1)]
    if group == "Braking":
        return [time for time in times if not GAP[0] < time < GAP[1]]
    if group == "Thermal":  # irregular: bursts and pauses
        return [time + (0.03 if step % 7 == 0 else 0.0) for step, time in enumerate(times) if step % 11]
    return times


def write(folder: Path) -> tuple[Path, Path]:
    """Write the log and its DBC into ``folder``; returns ``(blf, dbc)``."""
    dbc = folder / "graphics.dbc"
    dbc.write_text(_dbc(), encoding="ascii")
    frames = sorted((time, index, step) for index in range(len(GROUPS)) for step, time in enumerate(_times(index)))
    blf = folder / "graphics.blf"
    with can.BLFWriter(blf) as writer:
        for time, index, step in frames:
            writer.on_message_received(can.Message(
                timestamp=BASE_TIME + time, arbitration_id=0x100 + index, is_extended_id=False,
                data=_payload(step, index), channel=0,
            ))
    return blf, dbc
