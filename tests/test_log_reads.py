"""The open-log state and the read bookkeeping of the log viewer, without Qt."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np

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
    reads.rebuild_paths.add(str(Path("a.blf")))
    dbcs = [("engine.dbc", 0)]
    read = reads.begin("./a.blf", offset_ns=5, dbcs=dbcs, rebuild=True)
    dbcs.append(("other.dbc", 1))  # a later change of the window's list is not this read's

    assert read.path == str(Path("a.blf")) and read.offset_ns == 5 and read.rebuild and not read.locate
    assert read.dbcs == [("engine.dbc", 0)] and not read.withdrawn
    assert reads.running is read and not reads.rebuild_paths


def test_a_read_of_a_path_being_located_is_a_locate():
    reads = LogReads()
    reads.locating[str(Path("new.blf"))] = _missing("old.blf")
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
    mine, other = str(Path("a.blf")), str(Path("b.blf"))
    located = _missing("gone.blf", offset_ns=7)
    reads.requested_offset.update({mine: 1, other: 2})
    reads.add_also.update({mine, other})
    reads.locating.update({mine: located, other: _missing("else.blf")})
    reads.rebuild_paths.update({mine, other})

    intents = reads.settle(reads.begin(mine, offset_ns=1, dbcs=[], rebuild=False))
    assert intents.also and intents.located is located
    assert reads.requested_offset == {other: 2} and reads.add_also == {other}
    assert list(reads.locating) == [other] and reads.rebuild_paths == {other}

    plain = reads.settle(reads.begin("c.blf", offset_ns=0, dbcs=[], rebuild=False))
    assert not plain.also and plain.located is None


def test_withdrawing_a_path_drops_what_is_pending_for_it_and_marks_only_its_own_read():
    reads = LogReads()
    mine, other = str(Path("a.blf")), str(Path("b.blf"))
    reads.queue.extend([mine, other, mine])
    reads.requested_offset.update({mine: 1, other: 2})
    reads.add_also.update({mine, other})
    running = reads.begin(other, offset_ns=0, dbcs=[], rebuild=False)
    reads.rebuild_paths.update({mine, other})

    reads.withdraw(["./a.blf"])
    assert reads.queue == [other] and reads.requested_offset == {other: 2}
    assert reads.add_also == {other} and reads.rebuild_paths == {other}
    assert not running.withdrawn  # a read of another path carries on

    reads.withdraw([other])
    assert running.withdrawn and reads.running is running


def test_withdrawing_missing_logs_ends_the_locates_that_replace_them():
    reads = LogReads()
    reads.locating.update({str(Path("new1.blf")): _missing("old1.blf"), str(Path("new2.blf")): _missing("old2.blf")})
    reads.queue.extend([str(Path("new1.blf")), str(Path("new2.blf"))])
    running = reads.begin("new1.blf", offset_ns=0, dbcs=[], rebuild=False)
    assert running.locate

    reads.withdraw_locates(["old1.blf"])
    assert list(reads.locating) == [str(Path("new2.blf"))] and reads.queue == [str(Path("new2.blf"))]
    assert running.withdrawn


def test_clearing_forgets_everything_including_the_read_in_progress():
    reads = LogReads()
    reads.queue.append("a.blf")
    reads.requested_offset["a.blf"] = 1
    reads.add_also.add("a.blf")
    reads.rebuild_paths.add("a.blf")
    reads.locating["a.blf"] = _missing("old.blf")
    reads.begin("a.blf", offset_ns=0, dbcs=[], rebuild=False)
    reads.clear()
    assert not (reads.queue or reads.requested_offset or reads.add_also or reads.rebuild_paths or reads.locating)
    assert reads.running is None
