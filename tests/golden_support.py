"""Golden files that pin single-log behaviour (Qt-free).

A golden is recorded once, on the code before the measurement refactor, with
``CAN_TOOLBOX_RECORD_GOLDEN=1``. After that it is read-only: ``check_golden`` never overwrites a file,
so a refactor cannot quietly move its own target. Values are canonical and identical on every
platform: integer arrays by SHA-256, floats through ``format(x, ".12g")``, no absolute wall-clock text
and no temporary paths.
"""

from __future__ import annotations

import dataclasses
import enum
import hashlib
import json
import os
from pathlib import Path

import numpy as np
import pytest

GOLDEN_DIR = Path(__file__).with_name("golden")
RECORD_ENV = "CAN_TOOLBOX_RECORD_GOLDEN"

_SMALL_ARRAY = 32


def _digit(value) -> str:
    return format(float(value), ".12g")


def canonical(value):
    """A JSON-ready, platform-independent form of ``value``."""
    if isinstance(value, np.ndarray):
        array = np.ascontiguousarray(value)
        if array.dtype.kind == "f":
            text = [_digit(item) for item in array.ravel().tolist()]
            result = {"dtype": str(array.dtype), "shape": list(array.shape),
                      "sha256": hashlib.sha256("\n".join(text).encode()).hexdigest()}
            if array.size <= _SMALL_ARRAY:
                result["values"] = text
            return result
        result = {"dtype": str(array.dtype), "shape": list(array.shape),
                  "sha256": hashlib.sha256(array.tobytes()).hexdigest()}
        if array.size <= _SMALL_ARRAY:
            result["values"] = array.tolist()
        return result
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (float, np.floating)):
        return _digit(value)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, (bytes, bytearray)):
        return hashlib.sha256(bytes(value)).hexdigest()
    if isinstance(value, enum.Enum):
        return canonical(value.value)
    if isinstance(value, Path):
        return value.name
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {field.name: canonical(getattr(value, field.name)) for field in dataclasses.fields(value)}
    if isinstance(value, dict):
        return {str(key): canonical(item) for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))}
    if isinstance(value, (tuple, list)):
        return [canonical(item) for item in value]
    if isinstance(value, (frozenset, set)):
        return [canonical(item) for item in sorted(value)]
    if value is None or isinstance(value, (int, str)):
        return value
    raise TypeError(f"Cannot make a golden of {type(value).__name__}")


def fingerprint(items: list, head: int = 3) -> dict:
    """A long list as its length, its first ``head`` entries and a hash of everything (keeps golden files small)."""
    text = json.dumps(canonical(items), sort_keys=True)
    return {"count": len(items), "head": items[:head], "sha256": hashlib.sha256(text.encode()).hexdigest()}


def check_golden(name: str, data) -> None:
    """Compare ``data`` with ``tests/golden/<name>.json``; record it when the file is missing and recording is on."""
    path = GOLDEN_DIR / f"{name}.json"
    actual = json.loads(json.dumps(canonical(data)))
    if not path.exists():
        if os.environ.get(RECORD_ENV) == "1":
            GOLDEN_DIR.mkdir(exist_ok=True)
            path.write_text(json.dumps(actual, indent=1, sort_keys=True) + "\n", encoding="utf-8")
            return
        pytest.fail(f"golden {name} missing; record it on the unmodified code with {RECORD_ENV}=1")
    expected = json.loads(path.read_text(encoding="utf-8"))
    if actual != expected:
        if isinstance(actual, dict) and isinstance(expected, dict):
            keys = sorted(key for key in actual.keys() | expected.keys() if actual.get(key) != expected.get(key))
            pytest.fail(f"golden {name} differs in: {', '.join(keys)}")
        pytest.fail(f"golden {name} differs")


def dir_digest(folder: Path, hashed: tuple[str, ...] = (".csv",)) -> dict[str, str]:
    """File names of ``folder`` (sorted); files whose suffix is in ``hashed`` also by content."""
    result = {}
    for path in sorted(Path(folder).iterdir()):
        result[path.name] = (hashlib.sha256(path.read_bytes()).hexdigest()
                             if path.suffix.lower() in hashed else "present")
    return result


def mat_digest(path: Path):
    """Every leaf of a MAT file by key path, canonical (header and version entries are skipped)."""
    from scipy.io import loadmat

    leaves: dict[str, object] = {}

    def walk(prefix: str, value) -> None:
        if isinstance(value, dict):
            for key in sorted(value):
                if not key.startswith("__"):
                    walk(f"{prefix}/{key}", value[key])
        else:
            leaves[prefix] = canonical(np.asarray(value) if not isinstance(value, (str, bytes)) else value)

    walk("", loadmat(path, simplify_cells=True))
    return leaves


def reread_digest(path: Path) -> dict:
    """What a log file holds when it is read back: columns, relative times and the start time."""
    from can_toolbox.canlog import open_log

    frames = open_log(path).frames
    data = {name: getattr(frames, name) for name in ("arbitration_id", "channel", "dlc", "flags", "offsets", "payload")}
    data["time_ns"] = frames.time_ns - frames.time_ns[0] if len(frames) else frames.time_ns
    data["start_time"] = frames.start_time
    return data


# --- Fixtures shared by the golden tests ---------------------------------------------------------

_POWERTRAIN = """VERSION ""
NS_ :
BS_:
BU_: ECU
BO_ 256 Engine: 8 ECU
 SG_ Rpm : 0|16@1+ (0.25,0) [0|16383] "rpm" ECU
 SG_ Gear : 16|3@1+ (1,0) [0|7] "" ECU
BO_ 2566848513 Diag: 8 ECU
 SG_ Code : 0|8@1+ (1,0) [0|255] "" ECU
VAL_ 256 Gear 0 "Park" 1 "Drive" ;
"""
_BODY = """VERSION ""
NS_ :
BS_:
BU_: ECU
BO_ 256 BodyStatus: 2 ECU
 SG_ Door : 0|1@1+ (1,0) [0|1] "" ECU
"""


def write_dbcs(folder: Path) -> tuple[Path, Path]:
    powertrain = folder / "powertrain.dbc"
    powertrain.write_text(_POWERTRAIN, encoding="ascii")
    body = folder / "body.dbc"
    body.write_text(_BODY, encoding="ascii")
    return powertrain, body


def make_mixed(folder: Path):
    """F1: 2500 mixed frames on four channels (standard, extended, FD, remote, error, Rx/Tx), no DBC."""
    import can

    from can_toolbox.canlog import open_log
    from can_toolbox.canlog.database import LogDatabase
    from tests.test_canlog import _mixed_messages

    path = folder / "mixed.blf"
    with can.BLFWriter(path) as writer:
        for message in _mixed_messages(2500, seed=21):
            writer.on_message_received(message)
    return open_log(path), LogDatabase()


def make_small(folder: Path):
    """F2: six frames out of time order, a DBC on all channels and a second one on CAN 2."""
    from can_toolbox.canlog.database import DbcAssignment, LogDatabase
    from can_toolbox.canlog.reader import LogFile, frames_from_messages
    from tests.test_logview_engine import _messages

    powertrain, body = write_dbcs(folder)
    log = LogFile(Path("synthetic.blf"), frames_from_messages(_messages()), "BLF")
    return log, LogDatabase.load([DbcAssignment(powertrain), DbcAssignment(body, 2)])


def make_periodic(folder: Path):
    """F3: periodic Engine frames with a gap, a second bus, an extended frame; DBCs as in F2."""
    import can

    from can_toolbox.canlog import open_log
    from can_toolbox.canlog.database import DbcAssignment, LogDatabase

    powertrain, body = write_dbcs(folder)
    path = folder / "periodic.blf"
    start = 1_700_000_000.0
    messages = []
    for index in range(200):
        stamp = index * 0.01
        if 0.50 <= stamp < 0.56:
            continue
        rpm = 2000 + 10 * index
        raw = int(rpm * 4)
        data = bytes([raw & 0xFF, raw >> 8, (index // 50) % 2, 0, 0, 0, 0, 0])
        messages.append(can.Message(timestamp=start + stamp, arbitration_id=0x100, is_extended_id=False,
                                    data=data, channel=0))
    for index in range(20):
        messages.append(can.Message(timestamp=start + index * 0.1, arbitration_id=0x100, is_extended_id=False,
                                    data=bytes([1, 0]), channel=1))
    for index in range(8):
        messages.append(can.Message(timestamp=start + index * 0.25, arbitration_id=0x18FF0001,
                                    is_extended_id=True, data=b"\x07" * 8, channel=0))
    messages.sort(key=lambda message: message.timestamp)
    with can.BLFWriter(path) as writer:
        for message in messages:
            writer.on_message_received(message)
    return open_log(path), LogDatabase.load([DbcAssignment(powertrain), DbcAssignment(body, 2)])


FIXTURES = {"mixed": make_mixed, "small": make_small, "periodic": make_periodic}
