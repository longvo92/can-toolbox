"""A cancelled or failed export leaves only complete files, and says which ones."""

from __future__ import annotations

import errno
import os
import re
from pathlib import Path

import pytest
import scipy.io

from can_toolbox.blf_mat import converter as core
from can_toolbox.blf_mat import options as blf_options
from can_toolbox.canlog import open_log
from can_toolbox.canlog.blf import ReadCancelled
from can_toolbox.canlog.database import DbcAssignment, LogDatabase
from can_toolbox.canlog.export import ExportJob, ExportRequest, run_export
from can_toolbox.canlog.view import LogView
from tests.test_export import scoped_log  # noqa: F401  (fixture)


@pytest.fixture
def run(scoped_log, tmp_path):  # noqa: F811
    path, dbc = scoped_log
    view = LogView(open_log(path), LogDatabase.load([DbcAssignment(dbc, 1)]))

    def export(*formats, **extra):
        options = {key: extra.pop(key) for key in ("cancel", "file_callback") if key in extra}
        job = ExportJob(request=ExportRequest(), formats=formats, folder=tmp_path / "out", base_name="cut",
                        dbc_paths=((dbc, 1),), **extra)
        return run_export(view, job, log_callback=lambda _line: None, **options)

    return export


def _files(folder: Path) -> list[str]:
    return sorted(path.name for path in folder.iterdir()) if folder.is_dir() else []


def _break_savemat(monkeypatch) -> None:
    def broken(path, *_args, **_kwargs):
        Path(path).write_bytes(b"half a file")
        raise OSError("disk full")

    monkeypatch.setattr(scipy.io, "savemat", broken)


@pytest.mark.parametrize("fmt", ["mat", "signals"])
def test_a_failed_mat_save_leaves_the_old_file_and_no_partial_one(run, tmp_path, monkeypatch, fmt):
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "cut.mat").write_bytes(b"old")
    _break_savemat(monkeypatch)

    with pytest.raises(OSError, match="disk full"):
        run(fmt, overwrite=True)

    assert _files(tmp_path / "out") == ["cut.mat"]
    assert (tmp_path / "out" / "cut.mat").read_bytes() == b"old"


def test_the_files_completed_before_a_failure_are_reported(run, tmp_path, monkeypatch):
    _break_savemat(monkeypatch)
    done = []

    with pytest.raises(OSError):
        run("blf", "signals", file_callback=done.append)

    assert [path.name for path in done] == ["cut.blf"] and _files(tmp_path / "out") == ["cut.blf"]


def test_a_signal_export_can_be_cancelled_while_it_decodes(run, tmp_path, monkeypatch):
    cancelled = []
    load = core.load_dbc_sources

    def load_then_cancel(sources):
        cancelled.append(True)
        return load(sources)

    monkeypatch.setattr(core, "load_dbc_sources", load_then_cancel)

    with pytest.raises(ReadCancelled):
        run("signals", cancel=lambda: bool(cancelled))

    assert _files(tmp_path / "out") == []


def test_a_dataset_reaches_an_output_folder_on_another_drive(run, tmp_path, monkeypatch):
    def packager(_matlab, script, cwd):
        for pair in re.findall(r"    '[^']*', '([^']*)', '([^']*)';", script.read_text(encoding="utf-8")):
            for target in filter(None, pair):
                scipy.io.savemat(target, {"mock": 1})

    replace = os.replace

    def same_folder_only(source, target):
        if Path(source).parent != Path(target).parent:
            raise OSError(errno.EXDEV, "cross-device link")
        replace(source, target)

    monkeypatch.setattr(core, "run_matlab_batch", packager)
    monkeypatch.setattr(blf_options, "find_matlab_executable", lambda _explicit=None: "matlab")
    monkeypatch.setattr(os, "replace", same_folder_only)

    run("dataset")

    assert _files(tmp_path / "out") == ["cut.mat"]
    assert "mock" in scipy.io.loadmat(tmp_path / "out" / "cut.mat")


def test_loading_dbc_files_stops_between_two_of_them(scoped_log):  # noqa: F811
    _path, dbc = scoped_log
    asked = []

    with pytest.raises(ReadCancelled):
        LogDatabase.load([DbcAssignment(dbc, 1), DbcAssignment(dbc, 2)],
                         cancel=lambda: asked.append(True) or len(asked) > 1)
    assert len(asked) == 2
