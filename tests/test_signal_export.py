"""The signal converter: one cut, the DBCs and (optionally) signal definitions into MAT or Dataset."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from scipy.io import loadmat, savemat

from can_toolbox.blf_mat import converter as core
from can_toolbox.blf_mat.definitions import load_definitions
from can_toolbox.canlog.blf import read_blf


def export(sample, *, definitions="definitions", fmt="mat", dbc=None, lines=None):
    """Run one export of the sample log; ``definitions`` is a path, "definitions" for the sample's, or None."""
    path = sample["definitions"] if definitions == "definitions" else definitions
    job = core.SignalExport(
        table=read_blf(sample["blf"])[0], output_folder=sample["output"], base_name="sample", output_format=fmt,
        dbc_sources=[sample["dbc"]] if dbc is None else dbc,
        definitions=None if path is None else load_definitions(path), matlab_exe=Path("matlab"),
    )
    return core.convert(job, log_callback=(lines.append if lines is not None else lambda _line: None))


def scenario(sample, name):
    return loadmat(sample["output"] / name, simplify_cells=True)["Scenario"]


def definitions_of(sample, elements: str, side: str = "input") -> Path:
    path = sample["root"] / "other.yaml"
    path.write_text(f"interfaces:\n  - name: Bus\n    side: {side}\n    elements:\n{elements}", encoding="utf-8")
    return path


# -- DBC names -------------------------------------------------------------------------


def test_without_definitions_every_message_is_an_interface_and_no_zero_is_added(sample):
    export(sample, definitions=None)
    decoded = scenario(sample, "sample.mat")
    assert decoded["Sample"]["SpeedCAN"]["Data"].tolist() == [10, 30]
    assert decoded["Sample"]["SpeedCAN"]["Time"].tolist() == [0.5, 1]
    assert decoded["Sample"]["RequestCAN"]["Data"].tolist() == [2, 3]


@pytest.mark.parametrize("single_file", [False, True])
def test_dbc_source_accepts_file_or_recursive_folder(sample, single_file):
    folder = sample["dbc"]
    nested = folder / "nested"
    nested.mkdir()
    source = (folder / "sample.dbc").rename(nested / "sample.DBC")
    export(sample, definitions=None, dbc=[source if single_file else folder])
    assert scenario(sample, "sample.mat")["Sample"]["SpeedCAN"]["Data"].tolist() == [10, 30]


def test_without_a_dbc_nothing_is_exported(sample):
    with pytest.raises(RuntimeError, match="assign a DBC"):
        export(sample, dbc=[])
    assert not sample["output"].exists()


# -- definitions -----------------------------------------------------------------------


def test_both_sides_are_written_with_their_transforms(sample):
    written = export(sample)
    assert [path.name for path in written] == ["sample_input.mat", "sample_output.mat"]
    inputs = scenario(sample, "sample_input.mat")["BSW_CanInp"]
    # CAN 10/30 -> Value Map 20/40 -> formula /10, with a 0 added at t = 0.
    assert inputs["Speed"]["Data"].tolist() == [0, 2, 4]
    assert inputs["Speed"]["Time"].tolist() == [0, 0.5, 1]
    assert inputs["Enable"]["Data"].tolist() == [1, 1]
    assert scenario(sample, "sample_output.mat")["BSW_CanOut"]["Request"]["Data"].tolist() == [2, 3]


def test_an_output_is_transformed_like_an_input_but_gets_no_leading_zero(sample):
    path = definitions_of(sample, "      - {element: Double, can_signal: SpeedCAN, value_map: {10: 11},"
                                  " formula: '*2'}\n      - {element: Fixed, constant: 7}\n", side="output")
    export(sample, definitions=path)
    outputs = scenario(sample, "sample.mat")["Bus"]
    assert outputs["Double"]["Data"].tolist() == [22, 60]
    assert outputs["Double"]["Time"].tolist() == [0.5, 1]
    assert outputs["Fixed"]["Data"].tolist() == [7, 7]


@pytest.mark.parametrize("side", ["input", "output"])
def test_an_unknown_name_holds_zero_untransformed_and_is_logged(sample, side):
    path = definitions_of(sample, "      - {element: Typo, can_signal: NoSuch, formula: x+5}\n"
                                  "      - {element: Wrong, can_signal: SpeedCAN, message: Other, value_map: {0: 9}}\n",
                          side=side)
    lines: list[str] = []
    export(sample, definitions=path, lines=lines)
    found = scenario(sample, "sample.mat")["Bus"]
    assert found["Typo"]["Data"].tolist() == [0, 0] and found["Wrong"]["Data"].tolist() == [0, 0]
    assert sum("[WARN] Bus." in line for line in lines) == 2
    assert any("not_in_dbc=2" in line for line in lines)


def test_the_message_picks_which_signal_of_that_name_is_decoded(sample):
    (sample["dbc"] / "other.dbc").write_text(
        'VERSION ""\nNS_ :\nBS_:\nBU_: ECU\nBO_ 999 Other: 1 ECU\n SG_ SpeedCAN : 0|8@1+ (1,0) [0|255] "" ECU\n',
        encoding="ascii",
    )
    path = definitions_of(sample, "      - {element: Blank, can_signal: SpeedCAN}\n"
                                  "      - {element: Named, can_signal: SpeedCAN, message: other}\n"
                                  "      - {element: Same, can_signal: SpeedCAN, message: Sample}\n", side="output")
    export(sample, definitions=path)
    found = scenario(sample, "sample.mat")["Bus"]
    # Blank: the message with the most samples in the cut (Sample, two frames against one).
    assert found["Blank"]["Data"].tolist() == [10, 30]
    assert found["Named"]["Data"] == 0  # one frame of Other in the cut
    assert found["Same"]["Data"].tolist() == [10, 30]


def test_an_element_without_a_source_holds_the_default(sample):
    path = definitions_of(sample, "      - {element: Flag, dtype: boolean}\n      - {element: Count, dtype: uint8}\n")
    export(sample, definitions=path)
    found = scenario(sample, "sample.mat")["Bus"]
    assert found["Flag"]["Data"].tolist() == [0, 0] and found["Count"]["Data"].tolist() == [0, 0]


def test_the_added_zero_and_the_default_are_not_transformed(sample):
    """The notes promise a 0 at t = 0 and 0 for a signal without frames, whatever the element transforms."""
    (sample["dbc"] / "quiet.dbc").write_text(
        'VERSION ""\nNS_ :\nBS_:\nBU_: ECU\nBO_ 512 Quiet: 1 ECU\n SG_ Silent : 0|8@1+ (1,0) [0|255] "" ECU\n',
        encoding="ascii",
    )
    path = definitions_of(sample, "      - {element: Offset, can_signal: SpeedCAN, value_map: '0=1', formula: x+40}\n"
                                  "      - {element: Quiet, can_signal: Silent, value_map: '0=1', formula: 100/x}\n")
    export(sample, definitions=path)
    found = scenario(sample, "sample.mat")["Bus"]
    assert found["Offset"]["Data"].tolist() == [0, 50, 70]
    assert found["Quiet"]["Data"].tolist() == [0, 0]


def test_an_input_and_an_output_may_share_a_name(sample):
    """The sides go to separate files, so one signal can be fed in and checked against under the same name."""
    path = sample["root"] / "shared.yaml"
    path.write_text(
        "interfaces:\n"
        "  - {name: Bus, side: input, elements: [{element: Value, can_signal: SpeedCAN}]}\n"
        "  - {name: Bus, side: output, elements: [{element: Value, can_signal: RequestCAN}]}\n",
        encoding="utf-8")
    export(sample, definitions=path)
    assert scenario(sample, "sample_input.mat")["Bus"]["Value"]["Data"].tolist() == [0, 10, 30]
    assert scenario(sample, "sample_output.mat")["Bus"]["Value"]["Data"].tolist() == [2, 3]


# -- Dataset (MATLAB mocked) -------------------------------------------------------------


def fake_packager(captured):
    def run(matlab_exe, script_path, cwd):
        captured.append(script_path.read_text(encoding="utf-8"))
        # MATLAB itself is deliberately mocked. Validate actual Python MAT output.
        for raw in cwd.glob("raw*.mat"):
            captured.append(loadmat(raw, simplify_cells=True))
        for _, input_path, output_path in re.findall(r"    '([^']*)', '([^']*)', '([^']*)';", captured[0]):
            for target in filter(None, (input_path, output_path)):
                savemat(target, {"mock": 1})

    return run


def test_dataset_packages_both_sides(sample, monkeypatch):
    captured = []
    monkeypatch.setattr(core, "run_matlab_batch", fake_packager(captured))
    export(sample, fmt="dataset")
    raw = captured[1]
    assert raw["RawInputScenario"]["BSW_CanInp"]["Speed"]["Data"].tolist() == [0, 2, 4]
    assert raw["RawOutputScenario"]["BSW_CanOut"]["Request"]["Data"].tolist() == [2, 3]
    assert sorted(path.name for path in sample["output"].glob("*.mat")) == ["sample_input.mat", "sample_output.mat"]
    assert "Simulink.SimulationData.Dataset" in captured[0]


def test_dataset_with_one_side(sample, monkeypatch):
    captured = []
    monkeypatch.setattr(core, "run_matlab_batch", fake_packager(captured))
    assert [path.name for path in export(sample, definitions=None, fmt="dataset")] == ["sample.mat"]
    assert "if isempty(jobs{k,side}), continue; end" in captured[0]


def test_matlab_failure_is_reported(sample, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("Simulink license unavailable")

    monkeypatch.setattr(core, "run_matlab_batch", fail)
    with pytest.raises(RuntimeError, match="Simulink license unavailable"):
        export(sample, fmt="dataset")


def test_matlab_success_requires_both_outputs(sample, monkeypatch):
    monkeypatch.setattr(core, "run_matlab_batch", lambda *args, **kwargs: None)
    with pytest.raises(RuntimeError, match="did not create expected MAT files"):
        export(sample, fmt="dataset")
