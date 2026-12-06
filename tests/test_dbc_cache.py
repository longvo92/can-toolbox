"""The shared parse cache of DBC files (Qt-free): one parse per unchanged file, never a cached error."""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest

from can_toolbox.canlog import database as database_module
from can_toolbox.canlog.database import (
    DBC_CACHE_SIZE,
    DbcAssignment,
    LogDatabase,
    clear_dbc_cache,
    is_parsed,
    parse_dbc,
)

_DBC = """VERSION ""
NS_ :
BS_:
BU_: ECU
BO_ {frame_id} {name}: 8 ECU
 SG_ Rpm : 0|16@1+ (0.25,0) [0|16383] "rpm" ECU
"""


def _dbc(folder: Path, name: str = "engine.dbc", frame_id: int = 256, message: str = "Engine") -> Path:
    path = folder / name
    path.write_text(_DBC.format(frame_id=frame_id, name=message), encoding="ascii")
    return path


@pytest.fixture(autouse=True)
def _empty_cache():
    clear_dbc_cache()
    yield
    clear_dbc_cache()


@pytest.fixture
def parses(monkeypatch):
    """Count the real parses cantools is asked for."""
    import cantools

    calls: list[str] = []
    real = cantools.database.load_file

    def counting(path, *args, **kwargs):
        calls.append(str(path))
        return real(path, *args, **kwargs)

    monkeypatch.setattr(cantools.database, "load_file", counting)
    return calls


def test_an_unchanged_file_is_parsed_once(tmp_path, parses):
    path = _dbc(tmp_path)
    assert not is_parsed(path)
    first = parse_dbc(path)
    assert is_parsed(path)
    assert parse_dbc(path) is first and len(parses) == 1
    # The viewer's database goes through the same cache.
    LogDatabase.load([DbcAssignment(path, 1), DbcAssignment(path, 2)])
    assert len(parses) == 1


def test_a_changed_file_is_parsed_again(tmp_path, parses):
    path = _dbc(tmp_path)
    parse_dbc(path)
    _dbc(tmp_path, message="Renamed")
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))  # a coarse clock must not hide it
    assert not is_parsed(path)
    assert [message.name for message in parse_dbc(path).messages] == ["Renamed"]
    assert len(parses) == 2


def test_a_file_replaced_with_the_same_size_and_mtime_is_parsed_again(tmp_path, parses):
    path = _dbc(tmp_path, message="Engine")
    stat = path.stat()
    parse_dbc(path)
    replacement = _dbc(tmp_path, "new.dbc", message="Motors")  # as long as "Engine", so the size is equal
    os.utime(replacement, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert replacement.stat().st_size == stat.st_size
    os.replace(replacement, path)  # what a backup restore or a copy that keeps the time stamps does
    assert path.stat().st_mtime_ns == stat.st_mtime_ns
    assert [message.name for message in parse_dbc(path).messages] == ["Motors"]
    assert len(parses) == 2


def test_a_parse_error_is_not_cached(tmp_path, parses):
    path = tmp_path / "broken.dbc"
    path.write_text("BO_ not a database", encoding="ascii")
    for _ in range(2):
        with pytest.raises(Exception):  # noqa: B017  (cantools raises parser-specific types)
            parse_dbc(path)
    assert len(parses) == 2 and not is_parsed(path)
    database = LogDatabase.load([DbcAssignment(path)])
    assert database.errors and database.errors[0].startswith("broken.dbc: ") and not database
    _dbc(tmp_path, "broken.dbc")
    assert parse_dbc(path).messages


def test_a_missing_file_is_reported_and_never_cached(tmp_path):
    missing = tmp_path / "gone.dbc"
    assert not is_parsed(missing)
    database = LogDatabase.load([DbcAssignment(missing)])
    assert database.errors and database.errors[0].startswith("gone.dbc: ")


def test_the_cache_keeps_the_most_recently_used_files(tmp_path, parses):
    paths = [_dbc(tmp_path, f"db{index}.dbc") for index in range(DBC_CACHE_SIZE + 1)]
    for path in paths[:DBC_CACHE_SIZE]:
        parse_dbc(path)
    parse_dbc(paths[0])  # the oldest becomes the newest
    parse_dbc(paths[-1])  # one more than fits: the least recently used (paths[1]) goes
    assert is_parsed(paths[0]) and is_parsed(paths[-1]) and not is_parsed(paths[1])
    assert len(database_module._cache) == DBC_CACHE_SIZE


def test_two_threads_loading_one_file_parse_it_once(tmp_path, monkeypatch):
    import cantools

    path = _dbc(tmp_path)
    real = cantools.database.load_file
    started = threading.Event()
    calls: list[int] = []

    def slow(file, *args, **kwargs):
        calls.append(1)
        started.set()
        time.sleep(0.3)  # long enough for the second thread to arrive while this one parses
        return real(file, *args, **kwargs)

    monkeypatch.setattr(cantools.database, "load_file", slow)
    results: list = []

    def load():
        results.append(parse_dbc(path))

    first = threading.Thread(target=load)
    first.start()
    assert started.wait(10)
    second = threading.Thread(target=load)
    second.start()
    first.join(30)
    second.join(30)
    assert len(calls) == 1 and len(results) == 2 and results[0] is results[1]
    assert not database_module._parsing
