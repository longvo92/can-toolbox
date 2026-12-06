"""No export format overwrites another, and nothing existing is replaced unless asked."""

from __future__ import annotations

import re

import pytest
from scipy.io import loadmat, savemat

from can_toolbox.blf_mat import converter as core
from can_toolbox.blf_mat import options as blf_options
from can_toolbox.canlog import open_log
from can_toolbox.canlog.blf import ReadCancelled
from can_toolbox.canlog.database import DbcAssignment, LogDatabase
from can_toolbox.canlog.export import ExportJob, ExportRequest, run_export
from can_toolbox.canlog.view import LogView
from tests.test_export import scoped_log  # noqa: F401  (fixture)

pytestmark = pytest.mark.usefixtures("blf_runtime")


@pytest.fixture
def export(scoped_log, tmp_path, monkeypatch):  # noqa: F811
    path, dbc = scoped_log
    view = LogView(open_log(path), LogDatabase.load([DbcAssignment(dbc, 1)]))

    def packager(_matlab, script, cwd):
        for pair in re.findall(r"    '[^']*', '([^']*)', '([^']*)';", script.read_text(encoding="utf-8")):
            for target in filter(None, pair):
                savemat(target, {"mock": 1})

    monkeypatch.setattr(core, "run_matlab_batch", packager)
    monkeypatch.setattr(blf_options, "find_matlab_executable", lambda _explicit=None: "matlab")

    def run(*formats, folder=tmp_path / "out", **extra):
        job = ExportJob(request=ExportRequest(), formats=formats, folder=folder, base_name="cut",
                        dbc_paths=((dbc, 1),), **extra)
        return run_export(view, job, log_callback=lambda _line: None)

    return run


def test_every_mat_kind_gets_its_own_file(export, tmp_path):
    result = export("mat", "signals", "dataset")
    names = [file.name for file in result.files]
    assert names == ["cut_frames.mat", "cut_signals.mat", "cut_dataset.mat"]
    assert "Frames" in loadmat(tmp_path / "out" / "cut_frames.mat")
    assert "Scenario" in loadmat(tmp_path / "out" / "cut_signals.mat")
    assert "mock" in loadmat(tmp_path / "out" / "cut_dataset.mat")


def test_one_mat_kind_keeps_the_typed_name(export):
    assert [file.name for file in export("blf", "mat").files] == ["cut.blf", "cut.mat"]


def test_input_and_output_files_of_two_kinds_do_not_collide(export, tmp_path):
    config = tmp_path / "mapping.yaml"
    config.write_text(
        "input_forces:\n- {interface: Inputs, element: Enable, value: 3}\n"
        "output_interfaces:\n- {name: Outputs, elements: [Value]}\n", encoding="utf-8")
    result = export("signals", "dataset", config_path=config)
    names = [file.name for file in result.files]
    assert len(names) == len(set(names))
    assert all(name.startswith(("cut_signals", "cut_dataset")) for name in names)


def test_an_existing_file_is_left_alone_without_overwrite(export, tmp_path):
    folder = tmp_path / "out"
    folder.mkdir()
    old = folder / "cut.blf"
    old.write_bytes(b"old")
    stamp = old.stat().st_mtime_ns
    with pytest.raises(FileExistsError, match="cut.blf"):
        export("csv", "blf")
    assert old.read_bytes() == b"old" and old.stat().st_mtime_ns == stamp
    assert not (folder / "cut.csv").exists()
    export("blf", overwrite=True)
    assert old.read_bytes() != b"old"


def test_unrelated_files_are_not_reported(export, tmp_path):
    folder = tmp_path / "out"
    folder.mkdir()
    (folder / "cut_old.mat").write_bytes(b"x")
    assert [file.name for file in export("signals").files] == ["cut.mat"]


def test_a_file_written_twice_in_one_run_is_listed_once(scoped_log, tmp_path):  # noqa: F811
    path, _dbc = scoped_log
    config = tmp_path / "mapping.yaml"
    config.write_text("input_forces:\n- {interface: Inputs, element: Enable, value: 3}\n", encoding="utf-8")
    job = ExportJob(request=ExportRequest(), formats=("signals",), folder=tmp_path / "out", base_name="cut",
                    config_path=config)
    result = run_export(LogView(open_log(path), LogDatabase.load([])), job, log_callback=lambda _line: None)
    assert [file.name for file in result.files] == ["cut.mat"]
    assert "Scenario" in loadmat(tmp_path / "out" / "cut.mat")


def test_the_export_cancel_reaches_the_matlab_packaging_step(scoped_log, tmp_path, monkeypatch):  # noqa: F811
    path, dbc = scoped_log
    view = LogView(open_log(path), LogDatabase.load([DbcAssignment(dbc, 1)]))
    seen = []

    def packager(_matlab, script, cwd):
        seen.append(core._cancel_check.get())
        for pair in re.findall(r"    '[^']*', '([^']*)', '([^']*)';", script.read_text(encoding="utf-8")):
            for target in filter(None, pair):
                savemat(target, {"mock": 1})

    monkeypatch.setattr(core, "run_matlab_batch", packager)
    monkeypatch.setattr(blf_options, "find_matlab_executable", lambda _explicit=None: "matlab")

    def cancel():
        return False

    job = ExportJob(request=ExportRequest(), formats=("dataset",), folder=tmp_path / "out", base_name="cut",
                    dbc_paths=((dbc, 1),))
    run_export(view, job, cancel=cancel, log_callback=lambda _line: None)
    assert seen == [cancel]


def _cancelled_dataset_export(scoped_log, tmp_path, monkeypatch, hold_open=False):  # noqa: F811
    path, dbc = scoped_log
    view = LogView(open_log(path), LogDatabase.load([DbcAssignment(dbc, 1)]))
    handles = []

    def packager(_matlab, script, cwd):
        # MATLAB got as far as writing some files, then the export was cancelled.
        for pair in re.findall(r"    '[^']*', '([^']*)', '([^']*)';", script.read_text(encoding="utf-8")):
            for target in filter(None, pair):
                savemat(target, {"mock": 1})
        if hold_open:  # a MATLAB child that still holds a file of the scratch folder
            handles.append(open(cwd / "held.bin", "wb"))  # noqa: SIM115
        raise core.PackagingCancelled("MATLAB Dataset packaging was cancelled.")

    monkeypatch.setattr(core, "run_matlab_batch", packager)
    monkeypatch.setattr(blf_options, "find_matlab_executable", lambda _explicit=None: "matlab")
    job = ExportJob(request=ExportRequest(), formats=("dataset",), folder=tmp_path / "out", base_name="cut",
                    dbc_paths=((dbc, 1),))
    try:
        with pytest.raises(ReadCancelled, match="cancelled"):
            run_export(view, job, log_callback=lambda _line: None)
    finally:
        for handle in handles:
            handle.close()
    return tmp_path / "out"


def test_a_cancelled_dataset_export_leaves_no_mat_file_in_the_output_folder(scoped_log, tmp_path, monkeypatch):  # noqa: F811
    folder = _cancelled_dataset_export(scoped_log, tmp_path, monkeypatch)
    assert not list(folder.glob("*.mat"))


def test_a_file_still_held_in_the_scratch_folder_does_not_hide_the_cancel(scoped_log, tmp_path, monkeypatch):  # noqa: F811
    folder = _cancelled_dataset_export(scoped_log, tmp_path, monkeypatch, hold_open=True)
    assert not list(folder.glob("*.mat"))
