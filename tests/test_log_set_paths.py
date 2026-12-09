"""The open logs identify a file by one path identity, however a caller spells its path."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("PySide6.QtCore")
from can_toolbox.ui.logview.log_entries import MissingSource  # noqa: E402
from can_toolbox.ui.logview.log_set import LogSet  # noqa: E402

pytestmark = pytest.mark.skipif(os.path.normcase("A") == "A", reason="this file system is case sensitive")


def _loaded(path: str):
    log = SimpleNamespace(path=Path(path), frames=SimpleNamespace(time_ns=np.zeros(0, dtype=np.int64)))
    return SimpleNamespace(log=log, view=object())


def test_a_case_variant_of_an_open_path_replaces_the_log_instead_of_adding_one():
    logs = LogSet()
    first = logs.add(_loaded("C:/Data/Drive.blf"))
    again = logs.add(_loaded("c:/data/drive.BLF"), exclusive=False)
    assert again is first and len(logs) == 1
    assert logs.find(r"C:\DATA\.\drive.blf") is first and logs.find("C:/Data/Other.blf") is None


def test_the_workspace_order_and_the_missing_logs_ignore_case_too():
    logs = LogSet()
    logs.source_order = ["C:/Data/B.blf", "C:/Data/A.blf"]
    assert logs.rank("c:/data/a.blf") == 1 and logs.rank("c:/data/zzz.blf") == 2
    gone = MissingSource(SimpleNamespace(path="C:/Data/Gone.blf"))
    logs.add_missing(gone)
    assert logs.find_missing("c:/DATA/gone.blf") is gone
    logs.add_missing(MissingSource(SimpleNamespace(path="c:/data/GONE.blf")))
    assert len(logs.missing) == 1  # the same file, not another missing log
    logs.forget_missing(["C:/DATA/Gone.BLF"])
    assert not logs.missing
