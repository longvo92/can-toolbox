"""The headless MATLAB packaging run: output filtering, timeout, cancel and the child processes (Qt-free)."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from can_toolbox.blf_mat import converter as core

# A stand-in for matlab.exe: reads FAKE_MODE and, in "sleep", starts a grandchild that sleeps too (as MATLAB
# does) and records both process ids.
_FAKE = '''
import os, subprocess, sys, time
mode = os.environ["FAKE_MODE"]
if mode == "ok":
    print("startup noise")
    print("  [PACKAGER] packaged 1")
    print("more noise", file=sys.stderr)
elif mode == "fail":
    print("license error", file=sys.stderr)
    sys.exit(3)
else:
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    with open(os.environ["FAKE_PIDS"], "w") as handle:
        handle.write(f"{os.getpid()} {child.pid}")
    time.sleep(120)
'''


@pytest.fixture
def fake_matlab(tmp_path, monkeypatch):
    script = tmp_path / "fake_matlab.py"
    script.write_text(_FAKE, encoding="utf-8")
    if os.name == "nt":
        exe = tmp_path / "fake_matlab.cmd"
        exe.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="ascii")
    else:
        exe = tmp_path / "fake_matlab.sh"
        exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="ascii")
        exe.chmod(0o755)
    monkeypatch.setenv("FAKE_PIDS", str(tmp_path / "pids.txt"))
    return exe


def _run(exe: Path, tmp_path: Path) -> None:
    core.run_matlab_batch(exe, tmp_path / "package.m", tmp_path)


def _pids(tmp_path: Path) -> list[int]:
    path = tmp_path / "pids.txt"
    deadline = time.monotonic() + 20
    while not path.exists() or not path.read_text().strip().count(" "):
        assert time.monotonic() < deadline, "the fake MATLAB never started its child"
        time.sleep(0.05)
    return [int(part) for part in path.read_text().split()]


def _alive(pid: int) -> bool:
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _gone(pids: list[int]) -> bool:
    deadline = time.monotonic() + 10
    while any(_alive(pid) for pid in pids):
        if time.monotonic() > deadline:
            return False
        time.sleep(0.1)
    return True


def test_success_logs_only_the_packager_lines(fake_matlab, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "ok")
    lines: list[str] = []
    token = core._log_callback.set(lines.append)
    try:
        _run(fake_matlab, tmp_path)
    finally:
        core._log_callback.reset(token)
    assert lines == ["  [PACKAGER] packaged 1"]


def test_a_failing_run_reports_its_output_and_exit_code(fake_matlab, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "fail")
    lines: list[str] = []
    token = core._log_callback.set(lines.append)
    try:
        with pytest.raises(RuntimeError, match="failed with exit code 3"):
            _run(fake_matlab, tmp_path)
    finally:
        core._log_callback.reset(token)
    assert any("license error" in line for line in lines)


def test_a_run_that_outlasts_the_timeout_is_killed_with_its_children(fake_matlab, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "sleep")
    monkeypatch.setattr(core, "MATLAB_BATCH_TIMEOUT_S", 2)

    def child_started() -> bool:
        # Not a cancel: it only holds the first poll back until the fake MATLAB has started its child, so the
        # timeout cannot fire before there is anything to kill (process start-up is slow on a busy runner).
        _pids(tmp_path)
        return False

    token = core._cancel_check.set(child_started)
    try:
        with pytest.raises(RuntimeError, match="timed out after 2 s") as raised:
            _run(fake_matlab, tmp_path)
    finally:
        core._cancel_check.reset(token)
    assert not isinstance(raised.value, core.PackagingCancelled)
    assert _gone(_pids(tmp_path))


def test_a_cancel_request_kills_the_run_with_its_children(fake_matlab, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "sleep")
    stop = threading.Event()
    outcome: list[BaseException] = []

    def work():
        core._cancel_check.set(stop.is_set)  # as convert() does on the export's own thread
        try:
            _run(fake_matlab, tmp_path)
        except BaseException as exc:  # noqa: BLE001  (handed to the test thread)
            outcome.append(exc)

    thread = threading.Thread(target=work)
    try:
        thread.start()
        pids = _pids(tmp_path)
        stop.set()
        thread.join(30)
    finally:
        stop.set()
    assert not thread.is_alive()
    assert len(outcome) == 1 and isinstance(outcome[0], core.PackagingCancelled) and "cancelled" in str(outcome[0])
    assert isinstance(outcome[0], RuntimeError)
    assert _gone(pids)


def test_convert_hands_the_cancel_check_to_the_packaging_step(monkeypatch):
    seen: list = []

    def fake(matlab_exe, script_path, cwd):
        seen.append(core._cancel_check.get())

    monkeypatch.setattr(core, "run_matlab_batch", fake)

    def cancel():
        return False

    paths = core.SelectedPaths(blf_files=[], output_folder=Path("."), dbc_sources=[], excel=None, config=None,
                               matlab_exe=Path("matlab"))
    monkeypatch.setattr(core, "_convert", lambda selected: core.run_matlab_batch(Path("m"), Path("s"), Path(".")) or [])
    core.convert(paths, cancel=cancel)
    assert seen == [cancel] and core._cancel_check.get() is None
