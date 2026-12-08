"""The open-log state and the read bookkeeping of the log viewer, without Qt."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from can_toolbox.ui.logview.log_entries import LogEntry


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
    modules = ["can_toolbox.ui.logview.log_entries"]
    code = ("import sys, " + ", ".join(modules) + "; "
            "assert not any(name in sys.modules for name in ('PySide6', 'pyqtgraph')), sorted(sys.modules)")
    subprocess.run([sys.executable, "-c", code], check=True)
