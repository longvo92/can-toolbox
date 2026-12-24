"""Live capture from a CAN interface into a growing frame table and a BLF file (Qt-free).

``HardwareConfig`` says which hardware channel feeds which application channel (CAN n); :func:`bus_kwargs`
turns one entry into python-can arguments; :func:`detect_channels` lists what the drivers report;
:class:`Capture` reads every bus on its own thread, puts the frames in time order, appends them to a
:class:`LiveBuffer` (what the window shows) and streams them to a BLF file (what Stop opens). python-can is
imported only inside functions, so importing this module costs numpy and nothing else.

Only frames are received. The default is listen-only, and nothing here transmits.
"""

from __future__ import annotations

import dataclasses
import json
import os
import queue
import re
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import numpy as np

from can_toolbox.canlog.table import FrameTable

INTERFACES = ("vector", "pcan", "virtual")
CONFIG_VERSION = 1
# python-can's pcan backend silently falls back to 500 kbit/s for any other value, so these are the only ones accepted.
PCAN_BITRATES = (5000, 10000, 20000, 33000, 47000, 50000, 83000, 95000, 100000, 125000, 250000, 500000, 800000,
                 1000000)
_PCAN_CHANNEL = re.compile(r"PCAN_(USB|PCI|LAN|DNG|ISA|PCC)BUS\d{1,2}")
FD_CLOCK_HZ = 80_000_000
REORDER_S = 0.05
DEFAULT_MAX_FRAMES = 50_000_000
_EPOCH_AFTER = 1e9  # a timestamp above this is wall-clock time; below it, time since boot
_VECTOR_HW_NOT_PRESENT = 129
_BOOT_RELATIVE = ("pcan", "vector")  # interfaces whose stamps can be time since boot

ErrorKind = Literal["driver_missing", "device_not_found", "init_failed", "bus_error", "write_failed"]


class CaptureError(Exception):
    """A capture that cannot start or had to stop; ``kind`` says why (the text is shown to the user)."""

    def __init__(self, kind: ErrorKind, message: str) -> None:
        super().__init__(message)
        self.kind: ErrorKind = kind


# ---------------------------------------------------------------- configuration


@dataclass(frozen=True)
class HardwareChannel:
    """One bus: the hardware channel to read and the application channel (CAN n) its frames are shown on."""

    app_channel: int
    interface: str
    channel: str  # vector: channel index "0".."n" (of the device with ``serial``); pcan: "PCAN_USBBUS1"; virtual: any name
    serial: int | None = None  # vector: the device serial; without it python-can reads ``channel`` as a Vector Hardware Config application channel
    bitrate: int = 500_000
    sample_point: float = 0.8
    fd: bool = False
    data_bitrate: int | None = None
    data_sample_point: float = 0.8
    listen_only: bool = True
    app_name: str = "CAN Toolbox"  # vector: the application name registered in Vector Hardware Config

    def problems(self) -> list[str]:
        found: list[str] = []
        label = f"CAN {self.app_channel}"
        if self.app_channel < 1:
            found.append("Application channels start at 1.")
        if self.interface not in INTERFACES:
            found.append(f"{label}: unknown interface '{self.interface}'.")
            return found
        if not str(self.channel).strip():
            found.append(f"{label}: no hardware channel.")
        if self.interface == "vector" and not str(self.channel).strip().isdigit():
            found.append(f"{label}: a Vector channel is a number.")
        if self.interface == "pcan" and not _PCAN_CHANNEL.fullmatch(str(self.channel).strip()):
            found.append(f"{label}: '{self.channel}' is not a PCAN channel name (for example PCAN_USBBUS1).")
        if self.bitrate <= 0:
            found.append(f"{label}: the bitrate must be positive.")
        elif self.interface == "pcan" and not self.fd and self.bitrate not in PCAN_BITRATES:
            found.append(f"{label}: PCAN supports only {', '.join(f'{rate / 1000:g}' for rate in PCAN_BITRATES)} kbit/s.")
        if self.fd and (self.data_bitrate is None or self.data_bitrate <= 0):
            found.append(f"{label}: CAN FD needs a data bitrate.")
        for name, value in (("sample point", self.sample_point), ("data sample point", self.data_sample_point)):
            if not 0.5 <= value < 1.0:
                found.append(f"{label}: the {name} must be between 0.5 and 1.")
        return found


_FIELD_TYPES: dict[str, Any] = {
    "app_channel": int, "interface": str, "channel": str, "serial": int, "bitrate": int, "sample_point": (int, float),
    "fd": bool, "data_bitrate": int, "data_sample_point": (int, float), "listen_only": bool, "app_name": str,
}


@dataclass(frozen=True)
class HardwareConfig:
    channels: tuple[HardwareChannel, ...] = ()

    def problems(self) -> list[str]:
        """Why this configuration cannot be started; empty when it can."""
        if not self.channels:
            return ["No channel is configured."]
        found: list[str] = []
        numbers = [channel.app_channel for channel in self.channels]
        for number in sorted({n for n in numbers if numbers.count(n) > 1}):
            found.append(f"CAN {number} is used more than once.")
        if len({channel.interface for channel in self.channels}) > 1:
            found.append("One capture reads one kind of interface: do not mix Vector, PCAN and virtual channels.")
        seen: set[tuple[str, str, int | None]] = set()
        for channel in self.channels:
            key = (channel.interface, str(channel.channel), channel.serial)
            if key in seen:
                found.append(f"Hardware channel {channel.channel} is used more than once.")
            seen.add(key)
            found.extend(channel.problems())
        return found

    @property
    def interface(self) -> str:
        return self.channels[0].interface if self.channels else ""

    def to_json(self) -> str:
        return json.dumps({"version": CONFIG_VERSION, "channels": [dataclasses.asdict(c) for c in self.channels]},
                          indent=2)

    @classmethod
    def from_json(cls, text: str) -> HardwareConfig:
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise ValueError(f"The hardware configuration is not valid JSON: {exc}") from exc
        if not isinstance(data, dict) or data.get("version") != CONFIG_VERSION:
            raise ValueError(f"Unsupported hardware configuration version: {data.get('version') if isinstance(data, dict) else data!r}")
        entries = data.get("channels", [])
        if not isinstance(entries, list):
            raise ValueError("The channels of the hardware configuration are not a list.")
        fields = {f.name for f in dataclasses.fields(HardwareChannel)}
        channels = []
        for entry in entries:
            if not isinstance(entry, dict):
                raise ValueError("A channel of the hardware configuration is not an object.")
            unknown = set(entry) - fields
            if unknown:
                raise ValueError(f"Unknown channel setting: {', '.join(sorted(unknown))}")
            for name, kind in _FIELD_TYPES.items():
                value = entry.get(name)
                if value is not None and (not isinstance(value, kind) or (isinstance(value, bool) and kind is not bool)):
                    raise ValueError(f"Channel setting '{name}' has the wrong type.")
            try:
                channels.append(HardwareChannel(**entry))
            except TypeError as exc:
                raise ValueError(f"A channel of the hardware configuration is incomplete: {exc}") from exc
        return cls(tuple(channels))


def bus_kwargs(channel: HardwareChannel) -> dict[str, Any]:
    """The ``can.Bus`` arguments for one channel. Pure: nothing is opened."""
    if channel.interface == "virtual":
        return {"interface": "virtual", "channel": str(channel.channel), "receive_own_messages": False}
    if channel.interface == "vector":
        arguments: dict[str, Any] = {
            "interface": "vector",
            "channel": int(channel.channel),
            "app_name": channel.app_name,
            "receive_own_messages": False,
            "listen_only": channel.listen_only,
        }
        if channel.serial is not None:
            arguments["serial"] = int(channel.serial)
        if channel.fd:
            arguments["fd"] = True
            arguments["timing"] = _fd_timing(channel)
        else:
            arguments["bitrate"] = channel.bitrate
        return arguments
    if channel.interface == "pcan":
        from can import BusState

        arguments = {
            "interface": "pcan",
            "channel": str(channel.channel),
            "state": BusState.PASSIVE if channel.listen_only else BusState.ACTIVE,
        }
        if channel.fd:
            arguments["timing"] = _fd_timing(channel)
        else:
            arguments["bitrate"] = channel.bitrate
        return arguments
    raise CaptureError("init_failed", f"Unknown interface '{channel.interface}'.")


def _fd_timing(channel: HardwareChannel):
    from can import BitTimingFd

    return BitTimingFd.from_sample_point(
        f_clock=FD_CLOCK_HZ,
        nom_bitrate=channel.bitrate,
        nom_sample_point=channel.sample_point * 100,
        data_bitrate=int(channel.data_bitrate or 0),
        data_sample_point=channel.data_sample_point * 100,
    )


_DRIVER_HINTS = {
    "vector": "The Vector XL driver (vxlapi64.dll) was not found. Install the Vector Driver Setup.",
    "pcan": "The PEAK driver (PCANBasic.dll) was not found. Install the PEAK PCAN driver.",
}


def _open_bus(arguments: dict[str, Any]):
    """``can.Bus(**arguments)`` with every failure turned into a :class:`CaptureError` that says what to do."""
    import can

    interface = str(arguments.get("interface", ""))
    try:
        return can.Bus(**arguments)
    except can.CanInterfaceNotImplementedError as exc:
        raise CaptureError("driver_missing", _DRIVER_HINTS.get(interface, str(exc))) from exc
    except OSError as exc:
        text = str(exc)
        if "dll" in text.lower() or "library" in text.lower() or "not found" in text.lower():
            raise CaptureError("driver_missing", _DRIVER_HINTS.get(interface, text)) from exc
        raise CaptureError("init_failed", text) from exc
    except can.CanError as exc:
        text = str(exc)
        lowered = text.lower()
        if "library not found" in lowered or "vxlapi" in lowered or "has not been loaded" in lowered:
            raise CaptureError("driver_missing", _DRIVER_HINTS.get(interface, text)) from exc
        code = getattr(exc, "error_code", None)
        if code == _VECTOR_HW_NOT_PRESENT or "hw_not_present" in lowered or "not present" in lowered \
                or "no hardware" in lowered or "channel not found" in lowered:
            raise CaptureError("device_not_found", text) from exc
        raise CaptureError("init_failed", text) from exc
    except Exception as exc:  # python-can also raises ValueError/KeyError for settings it rejects
        raise CaptureError("init_failed", f"{type(exc).__name__}: {exc}") from exc


def _open_channel(channel: HardwareChannel):
    """Open the bus of one configured channel; every failure, building the arguments included, is a CaptureError."""
    try:
        arguments = bus_kwargs(channel)
    except CaptureError:
        raise
    except Exception as exc:
        raise CaptureError("init_failed", f"CAN {channel.app_channel}: {type(exc).__name__}: {exc}") from exc
    return _open_bus(arguments)


# ---------------------------------------------------------------- detection


@dataclass(frozen=True)
class DetectedChannel:
    interface: str
    channel: str
    serial: int | None
    label: str
    supports_fd: bool
    available: bool = True


def detect_channels(
    interfaces: Iterable[str] = ("vector", "pcan"), timeout: float = 5.0,
) -> tuple[list[DetectedChannel], dict[str, str]]:
    """Ask each driver which channels it sees. Returns ``(channels, {interface: problem})``; a driver that is
    missing or fails is a problem entry, never an empty list that looks like "no device"."""
    found: list[DetectedChannel] = []
    problems: dict[str, str] = {}
    for interface in interfaces:
        outcome: dict[str, Any] = {}

        def work(name: str = interface, result: dict[str, Any] = outcome) -> None:
            try:
                result["configs"] = _detect_one(name)
            except CaptureError as exc:
                result["problem"] = str(exc)
            except Exception as exc:  # a driver can fail in any way; the text is the answer
                result["problem"] = f"{type(exc).__name__}: {exc}"

        thread = threading.Thread(target=work, name=f"detect-{interface}", daemon=True)
        thread.start()
        thread.join(timeout)
        if thread.is_alive():
            problems[interface] = f"The {interface} driver did not answer within {timeout:g} s."
        elif "problem" in outcome:
            problems[interface] = outcome["problem"]
        else:
            found.extend(outcome.get("configs", []))
    return found, problems


def _detect_one(interface: str) -> list[DetectedChannel]:
    import can

    if interface == "vector":
        from can.interfaces.vector import canlib

        if getattr(canlib, "xldriver", None) is None:
            raise CaptureError("driver_missing", _DRIVER_HINTS["vector"])
    elif interface == "pcan":
        try:
            from can.interfaces.pcan.basic import PCANBasic

            PCANBasic()
        except OSError as exc:
            raise CaptureError("driver_missing", _DRIVER_HINTS["pcan"]) from exc
    configs = can.detect_available_configs(interfaces=[interface])
    return [_detected(interface, config) for config in configs]


def _detected(interface: str, config: dict[str, Any]) -> DetectedChannel:
    fd = bool(config.get("supports_fd", False))
    if interface == "vector":
        serial = config.get("serial")
        if serial is None:
            serial = config.get("serial_number")
        name = config.get("name") or config.get("device_name") or "Vector"
        index = config.get("hw_channel", config.get("channel_index", config.get("channel", 0)))
        return DetectedChannel("vector", str(config.get("channel", index)), int(serial) if serial is not None else None,
                               f"{name} channel {index} (serial {serial})" if serial is not None
                               else f"{name} channel {index}", fd)
    channel = str(config.get("channel", ""))
    # PCAN reports the condition as a bit set: 1 = available, 2 = unavailable, 3 = in use by PCAN-View
    condition = config.get("channel_condition", 1)
    available = bool(int(condition) & 1) if isinstance(condition, (int, float))         else str(condition).lower() in ("available", "pcan_channel_available")
    name = config.get("device_name") or channel
    return DetectedChannel(interface, channel, None, f"{name} ({channel})", fd, available)


# ---------------------------------------------------------------- growing table


class LiveBuffer:
    """An append-only :class:`FrameTable` that one thread grows while others read.

    :meth:`snapshot` returns a table whose columns are views of the buffer (no copy). That is safe because rows
    published once are never written again, and growing replaces the arrays instead of resizing them, so a
    snapshot taken earlier keeps pointing at the old, still valid, arrays.
    """

    def __init__(self, start_time: float, max_frames: int = DEFAULT_MAX_FRAMES, frame_capacity: int = 1 << 16,
                 payload_capacity: int = 1 << 20) -> None:
        self.start_time = start_time
        self.max_frames = max_frames
        self.full = False
        self.dropped = 0
        self._lock = threading.Lock()
        self._frames = 0
        self._columns = {
            "time_ns": np.zeros(frame_capacity, np.int64),
            "arbitration_id": np.zeros(frame_capacity, np.uint32),
            "channel": np.zeros(frame_capacity, np.uint16),
            "dlc": np.zeros(frame_capacity, np.uint8),
            "flags": np.zeros(frame_capacity, np.uint8),
        }
        self._offsets = np.zeros(frame_capacity + 1, np.int64)
        self._payload = np.zeros(payload_capacity, np.uint8)
        self._published = self._view()

    def __len__(self) -> int:
        return self._published[0]

    def _view(self) -> tuple:
        n = self._frames
        return (n, *(column[:n] for column in self._columns.values()), self._offsets[: n + 1],
                self._payload[: int(self._offsets[n])])

    def append(self, table: FrameTable) -> int:
        """Add ``table`` (times relative to :attr:`start_time`). Returns how many frames were stored: fewer than
        ``len(table)`` once the buffer has reached ``max_frames`` (the rest are counted in :attr:`dropped`)."""
        count = min(len(table), max(self.max_frames - self._frames, 0))
        if count < len(table):
            self.full = True
            self.dropped += len(table) - count
        if count == 0:
            return 0
        with self._lock:
            n = self._frames
            payload_end = int(self._offsets[n]) + int(table.offsets[count])
            self._grow(n + count, payload_end)
            end = n + count
            for name, column in self._columns.items():
                column[n:end] = getattr(table, name)[:count]
            base = int(self._offsets[n])
            self._offsets[n + 1: end + 1] = table.offsets[1: count + 1] + base
            self._payload[base: payload_end] = table.payload[: int(table.offsets[count])]
            self._frames = end
            self._published = self._view()
        return count

    def _grow(self, frames: int, payload: int) -> None:
        capacity = len(self._columns["time_ns"])
        if frames > capacity:
            new = capacity
            while new < frames:
                new *= 2
            for name, column in self._columns.items():
                grown = np.zeros(new, column.dtype)
                grown[: self._frames] = column[: self._frames]
                self._columns[name] = grown
            offsets = np.zeros(new + 1, np.int64)
            offsets[: self._frames + 1] = self._offsets[: self._frames + 1]
            self._offsets = offsets
        if payload > len(self._payload):
            new = len(self._payload)
            while new < payload:
                new *= 2
            grown = np.zeros(new, np.uint8)
            grown[: int(self._offsets[self._frames])] = self._payload[: int(self._offsets[self._frames])]
            self._payload = grown

    def snapshot(self) -> FrameTable:
        n, time_ns, arbitration_id, channel, dlc, flags, offsets, payload = self._published
        return FrameTable(time_ns=time_ns, arbitration_id=arbitration_id, channel=channel, dlc=dlc, flags=flags,
                          offsets=offsets, payload=payload, start_time=self.start_time)


# ---------------------------------------------------------------- capture


@dataclass(frozen=True)
class CaptureStatus:
    state: Literal["running", "stopped", "error"]
    frames: int
    late: int
    stale: int
    dropped: int
    warnings: tuple[str, ...]
    error: str
    error_kind: str
    buffer_full: bool
    elapsed_s: float


@dataclass(frozen=True)
class CaptureResult:
    path: Path
    frames: int
    late: int
    stale: int
    warnings: tuple[str, ...]
    error: str = ""


BusFactory = Callable[[HardwareChannel], Any]


def capture_path(directory: Path, moment: datetime | None = None) -> Path:
    """``capture_YYYYMMDD_HHMMSS.blf`` in ``directory``; ``_2``, ``_3`` ... when that name (or its temporary
    file) exists, so a capture never overwrites anything."""
    directory = Path(directory)
    stem = f"capture_{(moment or datetime.now()).strftime('%Y%m%d_%H%M%S')}"
    path = directory / f"{stem}.blf"
    number = 1
    while path.exists() or path.with_name(path.name + ".tmp").exists():
        number += 1
        path = directory / f"{stem}_{number}.blf"
    return path


def leftover_captures(directory: Path) -> list[Path]:
    """``*.blf.tmp`` files in ``directory``: captures a crash never finished. They are reported, not recovered."""
    directory = Path(directory)
    return sorted(directory.glob("*.blf.tmp")) if directory.is_dir() else []


class Capture:
    """A running capture. Use :meth:`start`; then :meth:`poll` and :meth:`snapshot`; end with :meth:`stop`."""

    def __init__(self) -> None:
        raise TypeError("Use Capture.start().")

    @classmethod
    def start(cls, config: HardwareConfig, directory: Path, *, bus_factory: BusFactory | None = None,
              clock: Callable[[], float] = time.time, max_frames: int = DEFAULT_MAX_FRAMES) -> Capture:
        """Open every bus, then start reading. If any bus cannot be opened, the opened ones are closed and
        :class:`CaptureError` is raised: a capture never runs on part of its configuration."""
        problems = config.problems()
        if problems:
            raise CaptureError("init_failed", problems[0])
        factory = bus_factory or _open_channel
        directory = Path(directory)
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise CaptureError("write_failed", f"Cannot use the capture folder {directory}: {exc}") from exc
        buses: list[tuple[HardwareChannel, Any]] = []
        try:
            for channel in config.channels:
                buses.append((channel, factory(channel)))
        except BaseException:
            for _, bus in buses:
                _shutdown(bus)
            raise
        capture = object.__new__(cls)
        capture._begin(config, directory, buses, clock, max_frames)
        return capture

    # -- setup

    def _begin(self, config: HardwareConfig, directory: Path, buses: list[tuple[HardwareChannel, Any]],
               clock: Callable[[], float], max_frames: int) -> None:
        self.config = config
        self._clock = clock
        self.start_time = clock()
        self._started = time.monotonic()
        self.buffer = LiveBuffer(self.start_time, max_frames)
        self.path = capture_path(directory)
        self._leftovers = leftover_captures(directory)  # before our own .tmp exists
        from can_toolbox.canlog.blf_writer import BlfWriter

        try:
            self._writer = BlfWriter(self.path, self.start_time)
        except OSError as exc:
            for _, bus in buses:
                _shutdown(bus)
            raise CaptureError("write_failed", f"Cannot write {self.path}: {exc}") from exc
        self._buses = buses
        self._warnings: list[str] = []
        for channel, bus in buses:
            if channel.interface == "vector" and not _vector_init_access(bus):
                self._warnings.append(
                    f"CAN {channel.app_channel}: another application owns the Vector channel, so its bitrate "
                    "and listen-only mode are not ours.")
        self._stop = threading.Event()
        self._error_lock = threading.Lock()
        self._error: CaptureError | None = None
        self._late = 0
        self._stale = 0
        self._frames = 0
        self._anchor: float | None = None
        self._result: CaptureResult | None = None
        self._incoming: queue.Queue[tuple[int, Any, float]] = queue.Queue()
        self._to_writer: queue.Queue[FrameTable | None] = queue.Queue()
        self._receivers = [threading.Thread(target=self._receive, args=(channel, bus), daemon=True,
                                            name=f"capture-rx-{channel.app_channel}") for channel, bus in buses]
        self._collector = threading.Thread(target=self._collect, daemon=True, name="capture-collector")
        self._writer_thread = threading.Thread(target=self._write, daemon=True, name="capture-writer")
        for thread in (self._writer_thread, self._collector, *self._receivers):
            thread.start()

    # -- threads

    def _fail(self, kind: ErrorKind, message: str) -> None:
        with self._error_lock:
            if self._error is None:
                self._error = CaptureError(kind, message)
        self._stop.set()

    def _receive(self, channel: HardwareChannel, bus: Any) -> None:
        number = channel.app_channel
        while not self._stop.is_set():
            try:
                message = bus.recv(0.05)
            except Exception as exc:
                self._fail("bus_error", f"CAN {number}: {exc}")
                return
            if message is not None:
                self._incoming.put((number, message, self._clock()))

    def _collect(self) -> None:
        try:
            self._collect_frames()
        except BaseException as exc:  # a MemoryError while the buffer grows must stop the capture, not hang Stop
            self._fail("bus_error", f"The capture failed inside: {type(exc).__name__}: {exc}")
        finally:
            self._to_writer.put(None)

    def _receivers_alive(self) -> bool:
        return any(thread.is_alive() for thread in self._receivers)

    def _collect_frames(self) -> None:
        pending: list[tuple[float, int, int, Any]] = []
        sequence = 0
        newest = 0.0
        emitted_until = 0.0
        last_arrival = time.monotonic()
        while True:
            stopping = self._stop.is_set()
            readers_done = stopping and not self._receivers_alive()  # none can queue another frame
            arrived = self._drain()
            if arrived:
                last_arrival = time.monotonic()
                self._anchor_from(arrived)
            for number, message, _ in arrived:
                stamp = self._stamp(number, message)
                if stamp is None:
                    continue
                sequence += 1
                pending.append((stamp, sequence, number, message))
                newest = max(newest, stamp)
            quiet = time.monotonic() - last_arrival > REORDER_S
            flush_all = quiet or (readers_done and self._incoming.empty())
            horizon = float("inf") if flush_all else newest - REORDER_S
            ready = [item for item in pending if item[0] <= horizon]
            if ready:
                pending = [item for item in pending if item[0] > horizon]
                ready.sort(key=lambda item: (item[0], item[1]))
                self._late += sum(1 for item in ready if item[0] < emitted_until)
                emitted_until = max(emitted_until, ready[-1][0])
                self._emit(ready)
            if readers_done and self._incoming.empty() and not pending:
                break

    def _anchor_from(self, arrived: list[tuple[int, Any, float]]) -> None:
        """Boot-relative stamps (PCAN, or Vector without a sync time) become wall-clock time with one offset for
        the whole capture. It comes from the first frames received: the newest of them was just put on the bus,
        so ``wall - stamp`` is smallest for it; older frames are the driver's backlog and fall before the start."""
        if self._anchor is not None or self.config.channels[0].interface not in _BOOT_RELATIVE:
            return
        offsets = [wall - float(message.timestamp) for _, message, wall in arrived
                   if float(message.timestamp) < _EPOCH_AFTER]
        if offsets:
            self._anchor = min(offsets)

    def _drain(self) -> list[tuple[int, Any, float]]:
        """Everything the receive threads have queued (waiting a moment for the first frame)."""
        try:
            batch = [self._incoming.get(timeout=0.01)]
        except queue.Empty:
            return []
        while len(batch) < 8192:
            try:
                batch.append(self._incoming.get_nowait())
            except queue.Empty:
                break
        return batch

    def _stamp(self, number: int, message: Any) -> float | None:
        """The frame's time on the wall clock, or ``None`` for a frame from before the capture started."""
        stamp = float(message.timestamp)
        if self._anchor is not None and stamp < _EPOCH_AFTER:
            stamp += self._anchor
        if stamp < self.start_time:
            self._stale += 1
            return None
        message.timestamp = stamp
        message.channel = number - 1  # frames_from_messages numbers channels from 1
        return stamp

    def _emit(self, ready: list[tuple[float, int, int, Any]]) -> None:
        from can_toolbox.canlog.reader import frames_from_messages

        table = frames_from_messages([item[3] for item in ready], start_time=self.start_time)
        self._frames += len(table)
        self.buffer.append(table)
        self._to_writer.put(table)

    def _write(self) -> None:
        failed = False
        while True:
            table = self._to_writer.get()
            if table is None:
                return
            if failed:
                continue
            try:
                self._writer.write(table, keep_file_on_error=True)
            except Exception as exc:
                failed = True
                self._fail("write_failed", f"Cannot write {self.path}: {exc}. What was written is kept in "
                           f"{self.path.name}.tmp; rename it to .blf to open it.")

    # -- the public surface

    def poll(self) -> CaptureStatus:
        error = self._error
        state: Literal["running", "stopped", "error"] = (
            "error" if error is not None else "stopped" if self._result is not None else "running")
        return CaptureStatus(
            state=state, frames=self._frames, late=self._late, stale=self._stale, dropped=self.buffer.dropped,
            warnings=tuple(self._current_warnings()), error=str(error) if error else "",
            error_kind=error.kind if error else "", buffer_full=self.buffer.full,
            elapsed_s=time.monotonic() - self._started)

    def _current_warnings(self) -> list[str]:
        found = list(self._warnings)
        if self._late:
            found.append(f"{self._late} frames arrived more than {int(REORDER_S * 1000)} ms late and are out of "
                         "order in the log.")
        if self._stale:
            found.append(f"{self._stale} frames older than the start of the capture were discarded.")
        if self.buffer.full:
            found.append("Display buffer full; logging to file continues.")
        if self._leftovers:
            found.append("Unfinished captures from an earlier run: " + ", ".join(p.name for p in self._leftovers))
        return found

    def snapshot(self) -> FrameTable:
        return self.buffer.snapshot()

    def stop(self) -> CaptureResult:
        """End the capture: stop the readers, write what is queued, finish the BLF and close the buses.
        Idempotent. Raises nothing; a failure is in ``CaptureResult.error`` (and the file, when it was
        finished, is still complete up to that point)."""
        if self._result is not None:
            return self._result
        self._stop.set()
        for thread in self._receivers:
            thread.join()
        self._collector.join()
        self._writer_thread.join()
        for _, bus in self._buses:
            _shutdown(bus)
        error = self._error
        if error is not None and error.kind == "write_failed":
            self._writer.detach()  # the containers written so far stay in the .tmp file
        else:
            try:
                self._writer.close(keep_file_on_error=True)
            except Exception as exc:
                error = CaptureError("write_failed", f"Cannot finish {self.path}: {exc}. What was written is kept "
                                                     f"in {self.path.name}.tmp; rename it to .blf to open it.")
        self._error = error
        self._result = CaptureResult(self.path, self._frames, self._late, self._stale,
                                     tuple(self._current_warnings()), str(error) if error else "")
        return self._result


def _shutdown(bus: Any) -> None:
    try:
        bus.shutdown()
    except Exception:  # closing a bus that is already gone must not hide the reason we are closing
        pass


def _vector_init_access(bus: Any) -> bool:
    check = getattr(bus, "_has_init_access", None)
    if check is None:
        return True
    try:
        return all(bool(check(int(channel))) for channel in getattr(bus, "channel_masks", {}))
    except Exception:
        return True


def virtual_bus_enabled() -> bool:
    """The ``virtual`` interface is for tests and demos; the window offers it only with this variable set."""
    return os.environ.get("CAN_TOOLBOX_VIRTUAL_BUS") == "1"
