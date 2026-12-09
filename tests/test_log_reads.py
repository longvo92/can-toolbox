"""The open-log state and the read bookkeeping of the log viewer, without Qt."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from can_toolbox.canlog.paths import path_key
from can_toolbox.canlog.workspace import SourceEntry
from can_toolbox.ui.logview.log_entries import LogEntry, MissingSource
from can_toolbox.ui.logview.log_reads import LogReads


def _log(path: str, times=()):
    return SimpleNamespace(path=Path(path), frames=SimpleNamespace(time_ns=np.array(times, dtype=np.int64)))


def test_an_entry_is_named_after_the_log_it_holds():
    entry = LogEntry(view=object(), log=_log("C:/data/a.blf"))
    assert entry.path == str(Path("C:/data/a.blf")) and entry.name == "a.blf"

    entry.log = _log("C:/data/b.blf")  # a reload from another file: the name follows the frames
    assert entry.path == str(Path("C:/data/b.blf")) and entry.name == "b.blf"


def test_an_entry_has_no_path_of_its_own_to_set():
    entry = LogEntry(view=object(), log=_log("a.blf"))
    for attempt in (lambda: setattr(entry, "path", "b.blf"), lambda: LogEntry(view=object(), log=entry.log, path="b.blf")):
        try:
            attempt()
        except (AttributeError, TypeError):
            continue
        raise AssertionError("an entry accepted a path that its log does not carry")


def test_the_source_modules_load_without_qt():
    modules = ["can_toolbox.ui.logview.log_entries", "can_toolbox.ui.logview.log_reads"]
    code = ("import sys, " + ", ".join(modules) + "; "
            "assert not any(name in sys.modules for name in ('PySide6', 'pyqtgraph')), sorted(sys.modules)")
    subprocess.run([sys.executable, "-c", code], check=True)


def _missing(path: str, **kwargs) -> MissingSource:
    return MissingSource(SourceEntry(path=path, **kwargs))


def test_a_read_fixes_its_path_offset_and_dbcs_when_it_starts():
    reads = LogReads()
    reads.ask_offset("a.blf", 5)
    dbcs = [("engine.dbc", 0)]
    read = reads.begin("./a.blf", offset_ns=5, dbcs=dbcs, rebuild=True)
    dbcs.append(("other.dbc", 1))  # a later change of the window's list is not this read's

    assert read.path == str(Path("a.blf")) and read.offset_ns == 5 and read.rebuild and not read.locate
    assert read.dbcs == [("engine.dbc", 0)] and not read.withdrawn
    assert reads.running is read and not reads.wants_rebuild("a.blf")


def test_a_read_of_a_path_being_located_is_a_locate():
    reads = LogReads()
    reads.ask_locate("new.blf", _missing("old.blf"))
    assert reads.begin("new.blf", offset_ns=0, dbcs=[], rebuild=False).locate
    assert not reads.begin("other.blf", offset_ns=0, dbcs=[], rebuild=False).locate


def test_a_second_read_supersedes_the_first():
    reads = LogReads()
    first = reads.begin("a.blf", offset_ns=0, dbcs=[], rebuild=False)
    second = reads.begin("b.blf", offset_ns=0, dbcs=[], rebuild=False)
    assert first is not reads.running and second is reads.running

    reads.end(first)  # the end of a read that is no longer the running one changes nothing
    assert reads.running is second
    reads.end()
    assert reads.running is None


def test_settling_a_read_takes_only_what_was_asked_for_its_own_path():
    reads = LogReads()
    located = _missing("gone.blf", offset_ns=7)
    reads.ask_offset("a.blf", 1)
    reads.ask_offset("b.blf", 2)
    reads.ask_also(["a.blf", "b.blf"])
    reads.ask_locate("a.blf", located)
    reads.ask_locate("b.blf", _missing("else.blf"))

    intents = reads.settle(reads.begin("a.blf", offset_ns=1, dbcs=[], rebuild=False))
    assert intents.also and intents.located is located
    assert reads.requested_offset == {path_key("b.blf"): 2} and reads.add_also == {path_key("b.blf")}
    assert list(reads.locating) == [path_key("b.blf")] and reads.rebuild_paths == {path_key("b.blf")}

    plain = reads.settle(reads.begin("c.blf", offset_ns=0, dbcs=[], rebuild=False))
    assert not plain.also and plain.located is None


def test_withdrawing_a_path_drops_what_is_pending_for_it_and_marks_only_its_own_read():
    reads = LogReads()
    mine, other = str(Path("a.blf")), str(Path("b.blf"))
    reads.queue.extend([mine, other, mine])
    reads.ask_offset("a.blf", 1)
    reads.ask_offset("b.blf", 2)
    reads.ask_also(["a.blf", "b.blf"])
    running = reads.begin(other, offset_ns=0, dbcs=[], rebuild=False)
    reads.ask_offset("b.blf", 2)  # the running read took its own rebuild flag; this is a later request

    reads.withdraw(["./a.blf"])
    assert reads.queue == [other] and reads.requested_offset == {path_key(other): 2}
    assert reads.add_also == {path_key(other)} and reads.rebuild_paths == {path_key(other)}
    assert not running.withdrawn  # a read of another path carries on

    reads.withdraw([other])
    assert running.withdrawn and reads.running is running


def test_withdrawing_missing_logs_ends_the_locates_that_replace_them():
    reads = LogReads()
    reads.ask_locate("new1.blf", _missing("old1.blf"))
    reads.ask_locate("new2.blf", _missing("old2.blf"))
    reads.queue.extend([str(Path("new1.blf")), str(Path("new2.blf"))])
    running = reads.begin("new1.blf", offset_ns=0, dbcs=[], rebuild=False)
    assert running.locate

    reads.withdraw_locates(["old1.blf"])
    assert list(reads.locating) == [path_key("new2.blf")] and reads.queue == [str(Path("new2.blf"))]
    assert running.withdrawn


@pytest.mark.skipif(os.path.normcase("A") == "A", reason="this file system is case sensitive")
def test_two_spellings_of_a_path_are_one_file_to_the_reads():
    reads = LogReads()
    reads.queue.append("C:/Data/Drive.blf")
    assert reads.is_queued("c:/data/./SUB/../drive.BLF")
    reads.ask_also(["C:/Data/Drive.blf"])
    read = reads.begin("c:/data/drive.blf", offset_ns=0, dbcs=[], rebuild=False)
    assert reads.settle(read).also
    reads.queue.append("C:/Data/Drive.blf")
    reads.withdraw(["c:/DATA/drive.blf"])
    assert reads.queue == []


def test_clearing_forgets_everything_including_the_read_in_progress():
    reads = LogReads()
    reads.queue.append("a.blf")
    reads.ask_offset("a.blf", 1)
    reads.ask_also(["a.blf"])
    reads.ask_locate("a.blf", _missing("old.blf"))
    reads.begin("a.blf", offset_ns=0, dbcs=[], rebuild=False)
    reads.ask_offset("a.blf", 1)
    reads.clear()
    assert not (reads.queue or reads.requested_offset or reads.add_also or reads.rebuild_paths or reads.locating)
    assert reads.running is None
