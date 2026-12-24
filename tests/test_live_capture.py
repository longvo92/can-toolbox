"""Capture: virtual-bus loopback end to end, plus fake buses for time order, stale frames, anchoring and failures."""

from __future__ import annotations

import itertools
import threading
import time
import uuid

import can
import numpy as np
import pytest

from can_toolbox.canlog import live, open_log
from can_toolbox.canlog.live import Capture, CaptureError, HardwareChannel, HardwareConfig
from can_toolbox.canlog.table import FLAG_BRS, FLAG_ERROR, FLAG_EXTENDED, FLAG_FD, FLAG_REMOTE, FLAG_RX


@pytest.fixture(autouse=True)
def no_leaked_threads():
    before = threading.active_count()
    yield
    deadline = time.monotonic() + 2
    while threading.active_count() > before and time.monotonic() < deadline:
        time.sleep(0.01)
    assert threading.active_count() <= before


def _wait(condition, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.005)


def _rows(table):
    return {(int(table.arbitration_id[i]), int(table.channel[i]), int(table.flags[i]) & ~FLAG_RX, table.data(i))
            for i in range(len(table))}


def test_virtual_loopback_two_buses_to_can1_and_can3(tmp_path):
    names = [f"t-{uuid.uuid4().hex}", f"t-{uuid.uuid4().hex}"]
    config = HardwareConfig((HardwareChannel(1, "virtual", names[0]), HardwareChannel(3, "virtual", names[1])))
    capture = Capture.start(config, tmp_path)
    senders = [can.Bus(interface="virtual", channel=name) for name in names]
    sent = [
        (0, can.Message(arbitration_id=0x100, data=b"\x01\x02\x03", is_extended_id=False)),
        (0, can.Message(arbitration_id=0x1ABCDE, data=b"\xAA" * 8, is_extended_id=True)),
        (1, can.Message(arbitration_id=0x200, data=bytes(range(64)), is_extended_id=False, is_fd=True,
                        bitrate_switch=True)),
        (1, can.Message(arbitration_id=0x300, data=b"", is_extended_id=False, is_remote_frame=True, dlc=4)),
        (0, can.Message(arbitration_id=0x400, data=b"", is_extended_id=False, is_error_frame=True)),
        (1, can.Message(arbitration_id=0x101, data=b"\x09", is_extended_id=False)),
    ]
    for bus, message in sent:
        senders[bus].send(message)
        time.sleep(0.002)
    _wait(lambda: len(capture.snapshot()) == len(sent))
    status = capture.poll()
    assert status.state == "running" and status.frames == len(sent)
    result = capture.stop()
    for bus in senders:
        bus.shutdown()
    assert result.frames == len(sent) and not result.error and result.path.parent == tmp_path
    live_table = capture.snapshot()
    assert len(live_table) == len(sent) and np.all(np.diff(live_table.time_ns) >= 0)
    assert live_table.time_ns[0] >= 0 and live_table.start_time == capture.start_time
    expected = {(0x100, 1, 0, b"\x01\x02\x03"), (0x1ABCDE, 1, FLAG_EXTENDED, b"\xAA" * 8),
                (0x200, 3, FLAG_FD | FLAG_BRS, bytes(range(64))), (0x300, 3, FLAG_REMOTE, b""),
                (0x400, 1, FLAG_ERROR, b""), (0x101, 3, 0, b"\x09")}
    assert _rows(live_table) == expected
    reread = open_log(result.path)
    assert _rows(reread.frames) == expected
    # the BLF header holds the start to the millisecond; the rest rides in each frame, so absolute times agree
    shift_ns = round((capture.start_time - reread.frames.start_time) * 1e9)
    assert np.abs(reread.frames.time_ns - (live_table.time_ns + shift_ns)).max() <= 1000
    assert abs(reread.frames.start_time - capture.start_time) < 0.002


class FakeBus:
    """A bus that plays a script of messages (``Message``) and pauses (seconds), then stays silent."""

    def __init__(self, script):
        self.script = list(script)
        self.closed = False

    def recv(self, timeout=None):
        if self.closed:
            return None
        if not self.script:
            time.sleep(min(timeout or 0.01, 0.01))
            return None
        item = self.script.pop(0)
        if isinstance(item, float):
            time.sleep(item)
            return None
        return item

    def shutdown(self):
        self.closed = True


def _msg(timestamp, arbitration_id=0x10, data=b"\x01"):
    return can.Message(timestamp=timestamp, arbitration_id=arbitration_id, data=data, is_extended_id=False)


def _run(tmp_path, scripts, *, interface="virtual", clock=lambda: 1000.0, settle=0.3):
    names = {"virtual": lambda i: f"c{i}", "pcan": lambda i: f"PCAN_USBBUS{i + 1}", "vector": str}[interface]
    config = HardwareConfig(tuple(HardwareChannel(i + 1, interface, names(i)) for i in range(len(scripts))))
    buses = {names(i): FakeBus(script) for i, script in enumerate(scripts)}
    capture = Capture.start(config, tmp_path, bus_factory=lambda channel: buses[channel.channel], clock=clock)
    time.sleep(settle)
    result = capture.stop()
    assert all(bus.closed for bus in buses.values())
    return capture, result


def test_frames_from_two_buses_are_merged_in_time_order(tmp_path):
    capture, result = _run(tmp_path, [
        [_msg(1000.01, 1), _msg(1000.03, 3), _msg(1000.05, 5)],
        [_msg(1000.02, 2), _msg(1000.04, 4)]])
    table = capture.snapshot()
    assert list(table.arbitration_id) == [1, 2, 3, 4, 5] and list(table.channel) == [1, 2, 1, 2, 1]
    assert list(table.time_ns) == [10_000_000, 20_000_000, 30_000_000, 40_000_000, 50_000_000]
    assert result.late == 0 and result.frames == 5


def test_a_frame_older_than_the_last_emitted_is_kept_and_counted_late(tmp_path):
    capture, result = _run(tmp_path, [[_msg(1000.5, 1), _msg(1000.9, 2), 0.2, _msg(1000.45, 3)]], settle=0.6)
    table = capture.snapshot()
    assert sorted(table.arbitration_id) == [1, 2, 3] and result.late == 1
    assert int(table.time_ns[-1]) == 450_000_000  # never re-stamped, written where it arrived
    assert any("late" in text for text in result.warnings)


def test_frames_from_before_the_start_are_discarded_and_counted(tmp_path):
    capture, result = _run(tmp_path, [[_msg(990.0, 1), _msg(999.99, 2), _msg(1000.1, 3)]])
    assert list(capture.snapshot().arbitration_id) == [3] and result.stale == 2
    assert any("older than the start" in text for text in result.warnings)


def _clock_after_start(start, later):
    """A clock that reads ``start`` once (the capture's start) and ``later`` afterwards (when frames arrive)."""
    readings = itertools.chain([start], itertools.repeat(later))
    return lambda: next(readings)


@pytest.mark.parametrize("interface", ["pcan", "vector"])
def test_boot_relative_stamps_are_anchored_once_with_the_spacing_kept(tmp_path, interface):
    capture, result = _run(tmp_path, [[_msg(100.0, 1), _msg(100.1, 2), _msg(100.25, 3)]], interface=interface,
                           clock=_clock_after_start(5000.0, 5000.3))
    table = capture.snapshot()
    assert list(table.arbitration_id) == [1, 2, 3] and result.stale == 0
    assert list(np.diff(table.time_ns)) == [100_000_000, 150_000_000]
    assert 0 <= int(table.time_ns[0]) <= 300_000_000


def test_a_driver_backlog_older_than_the_start_is_dropped_not_moved_to_now(tmp_path):
    # Frames stamped 90 s and 50 s of uptime were queued before Start; only the newest one is "now".
    capture, result = _run(tmp_path, [[_msg(10.0, 1), _msg(50.0, 2), _msg(100.0, 3)]], interface="pcan",
                           clock=_clock_after_start(5000.0, 5000.2))
    assert list(capture.snapshot().arbitration_id) == [3] and result.stale == 2
    assert int(capture.snapshot().time_ns[0]) == 200_000_000


def test_pcan_with_epoch_stamps_is_left_alone(tmp_path):
    capture, _ = _run(tmp_path, [[_msg(1700000000.5, 1)]], interface="pcan", clock=lambda: 1700000000.0)
    assert list(capture.snapshot().time_ns) == [500_000_000]


def test_a_bus_that_fails_while_running_stops_the_capture_and_keeps_the_log(tmp_path):
    class Dying(FakeBus):
        def recv(self, timeout=None):
            if not self.script:
                raise can.CanOperationError("device unplugged")
            return super().recv(timeout)

    config = HardwareConfig((HardwareChannel(1, "virtual", "c0"),))
    bus = Dying([_msg(1000.01, 1)])
    capture = Capture.start(config, tmp_path, bus_factory=lambda channel: bus, clock=lambda: 1000.0)
    _wait(lambda: capture.poll().state == "error")
    status = capture.poll()
    assert status.error_kind == "bus_error" and "unplugged" in status.error
    result = capture.stop()
    assert result.error and result.frames == 1 and len(open_log(result.path).frames) == 1


def test_a_bus_that_cannot_open_closes_the_ones_already_open(tmp_path):
    opened = []

    def factory(channel):
        if channel.channel == "c1":
            raise CaptureError("device_not_found", "no such channel")
        opened.append(FakeBus([]))
        return opened[-1]

    config = HardwareConfig((HardwareChannel(1, "virtual", "c0"), HardwareChannel(2, "virtual", "c1")))
    with pytest.raises(CaptureError) as caught:
        Capture.start(config, tmp_path, bus_factory=factory)
    assert caught.value.kind == "device_not_found" and opened[0].closed
    assert list(tmp_path.iterdir()) == []


def test_an_invalid_configuration_never_opens_a_bus(tmp_path):
    with pytest.raises(CaptureError) as caught:
        Capture.start(HardwareConfig(), tmp_path, bus_factory=lambda channel: pytest.fail("opened"))
    assert caught.value.kind == "init_failed"


def test_a_write_failure_stops_the_capture_explicitly(tmp_path, monkeypatch):
    from can_toolbox.canlog.blf_writer import BlfWriter

    def broken(self, table, *args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(BlfWriter, "write", broken)
    config = HardwareConfig((HardwareChannel(1, "virtual", "c0"),))
    capture = Capture.start(config, tmp_path, bus_factory=lambda channel: FakeBus([_msg(1000.01, 1)]),
                            clock=lambda: 1000.0)
    _wait(lambda: capture.poll().state == "error")
    assert capture.poll().error_kind == "write_failed"
    result = capture.stop()
    assert "disk full" in result.error and not result.path.exists()
    assert [p.name for p in tmp_path.glob("*.tmp")] == [result.path.name + ".tmp"]  # what was written is kept
    assert result.path.name + ".tmp" in result.error


def test_a_capture_that_cannot_be_finished_keeps_the_recording(tmp_path, monkeypatch):
    config = HardwareConfig((HardwareChannel(1, "virtual", "c0"),))
    script = [_msg(1000.0 + i / 1000, i) for i in range(1, 51)]
    capture = Capture.start(config, tmp_path, bus_factory=lambda channel: FakeBus(script), clock=lambda: 1000.0)
    time.sleep(0.3)
    monkeypatch.setattr(type(tmp_path), "replace", lambda self, target: (_ for _ in ()).throw(OSError("in use")))
    result = capture.stop()
    monkeypatch.undo()
    kept = tmp_path / (result.path.name + ".tmp")
    assert "in use" in result.error and kept.name in result.error and not result.path.exists()
    assert len(open_log(kept.rename(result.path)).frames) == result.frames == 50


def test_stop_is_idempotent_and_names_never_collide(tmp_path):
    config = HardwareConfig((HardwareChannel(1, "virtual", "c0"),))
    first = Capture.start(config, tmp_path, bus_factory=lambda channel: FakeBus([]))
    assert first.stop() is first.stop()
    second = Capture.start(config, tmp_path, bus_factory=lambda channel: FakeBus([]))
    result = second.stop()
    assert result.path != first.path and result.path.exists() and first.path.exists()


def test_the_memory_cap_stops_the_display_but_not_the_file(tmp_path):
    config = HardwareConfig((HardwareChannel(1, "virtual", "c0"),))
    script = [_msg(1000.0 + i / 1000, i) for i in range(1, 51)]
    capture = Capture.start(config, tmp_path, bus_factory=lambda channel: FakeBus(script), clock=lambda: 1000.0,
                            max_frames=20)
    time.sleep(0.3)
    result = capture.stop()
    assert capture.poll().buffer_full and len(capture.snapshot()) == 20
    assert result.frames == 50 and len(open_log(result.path).frames) == 50
    assert any("Display buffer full" in text for text in result.warnings)


def test_unfinished_captures_of_an_earlier_run_are_reported(tmp_path):
    (tmp_path / "capture_old.blf.tmp").write_bytes(b"x")
    config = HardwareConfig((HardwareChannel(1, "virtual", "c0"),))
    capture = Capture.start(config, tmp_path, bus_factory=lambda channel: FakeBus([]))
    warning = next(text for text in capture.poll().warnings if "Unfinished" in text)
    assert "capture_old.blf.tmp" in warning and capture.path.name not in warning  # not its own temporary file
    capture.stop()
    assert live.leftover_captures(tmp_path) == [tmp_path / "capture_old.blf.tmp"]


def test_a_failure_inside_the_collector_stops_the_capture_and_never_hangs_stop(tmp_path, monkeypatch):
    def broken(self, table):
        raise MemoryError("cannot grow")

    monkeypatch.setattr(live.LiveBuffer, "append", broken)
    config = HardwareConfig((HardwareChannel(1, "virtual", "c0"),))
    capture = Capture.start(config, tmp_path, bus_factory=lambda channel: FakeBus([_msg(1000.01, 1)]),
                            clock=lambda: 1000.0)
    _wait(lambda: capture.poll().state == "error")
    assert "MemoryError" in capture.poll().error
    stopper = threading.Thread(target=capture.stop)
    stopper.start()
    stopper.join(5)
    assert not stopper.is_alive()
    assert capture.stop().path.exists()  # the BLF was still finished


def test_frames_queued_while_stopping_are_not_lost(tmp_path):
    class Slow(FakeBus):
        def recv(self, timeout=None):
            if self.script:
                time.sleep(0.03)  # a receive in flight when Stop is called
            return super().recv(timeout)

    config = HardwareConfig((HardwareChannel(1, "virtual", "c0"),))
    script = [_msg(1000.0 + i / 1000, i) for i in range(1, 8)]
    capture = Capture.start(config, tmp_path, bus_factory=lambda channel: Slow(script), clock=lambda: 1000.0)
    time.sleep(0.07)
    result = capture.stop()
    assert result.frames == len(capture.snapshot()) and result.frames >= 1
    assert len(open_log(result.path).frames) == result.frames
