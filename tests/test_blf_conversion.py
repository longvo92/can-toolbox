from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
import pytest
from scipy.io import loadmat, savemat

from can_toolbox.blf_mat import converter as core
from can_toolbox.blf_mat.formula import apply_signal_formula, validate_signal_formula
from can_toolbox.blf_mat.options import ConversionOptions, OptionError, run_conversion


def run(**fields):
    return run_conversion(ConversionOptions(**fields))


def fake_packager(captured):
    def run(matlab_exe, script_path, cwd):
        captured.append(script_path.read_text(encoding="utf-8"))
        # MATLAB itself is deliberately mocked. Validate actual Python MAT output.
        for raw in cwd.glob("raw_*.mat"):
            content = loadmat(raw, simplify_cells=True)
            captured.append(content)
        import re

        for _, input_path, output_path in re.findall(
            r"    '([^']*)', '([^']*)', '([^']*)';", captured[0]
        ):
            savemat(input_path, {"mock": 1})
            savemat(output_path, {"mock": 1})

    return run


def test_full_python_pipeline(sample, monkeypatch):
    captured = []
    monkeypatch.setattr(core, "run_matlab_batch", fake_packager(captured))
    run(**sample["options"])
    assert len(captured) == 2
    raw = captured[1]
    assert raw["RawInputScenario"]["BSW_CanInp"]["Speed"]["Data"].tolist() == [0, 2, 4]
    assert raw["RawInputScenario"]["BSW_CanInp"]["Speed"]["Time"].tolist() == [0, 0.5, 1]
    assert raw["RawInputScenario"]["BSW_CanInp"]["Enable"]["Data"].tolist() == [1, 1]
    assert raw["RawOutputScenario"]["BSW_CanOut"]["Request"]["Data"].tolist() == [2, 3]
    assert len(list(sample["output"].glob("*.mat"))) == 2
    assert "Simulink.SimulationData.Dataset" in captured[0]


def test_base_name_overrides_the_log_stem(sample, monkeypatch):
    captured = []
    monkeypatch.setattr(core, "run_matlab_batch", fake_packager(captured))
    run(**{**sample["options"], "base_name": "cut_0_1"})
    assert sorted(path.name for path in sample["output"].glob("*.mat")) == [
        "cut_0_1_input.mat",
        "cut_0_1_output.mat",
    ]


def test_matlab_failure_is_reported(sample, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("Simulink license unavailable")

    monkeypatch.setattr(core, "run_matlab_batch", fail)
    with pytest.raises(RuntimeError, match="Simulink license unavailable"):
        run(**sample["options"])


def test_matlab_success_requires_both_outputs(sample, monkeypatch):
    monkeypatch.setattr(core, "run_matlab_batch", lambda *args, **kwargs: None)
    with pytest.raises(RuntimeError, match="did not create expected MAT files"):
        run(**sample["options"])


def test_duplicate_element_rejected(tmp_path):
    from can_toolbox.blf_mat.config import ConfigError, load_config

    config = tmp_path / "duplicate.yaml"
    config.write_text(
        "version: 2\ninterfaces:\n  - name: Bus\n    side: input\n    elements:\n"
        "      - element: Value\n        dtype: single\n"
        "      - element: Value\n        dtype: uint8\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="already defined"):
        load_config(config)


@pytest.mark.parametrize("formula", ["__import__('os')", "x.real", "x[0]", "sum(x)"])
def test_formula_cannot_execute_code(formula):
    with pytest.raises(RuntimeError, match="Invalid signal formula"):
        validate_signal_formula(formula)


def test_nonfinite_formula_rejected():
    with pytest.raises(RuntimeError, match="NaN/Inf"):
        apply_signal_formula([1], "x/0", "Bus.Value")


def test_status_then_formula_and_integer_saturation():
    mapped = core.apply_status_mapping([0, 4, 7], {0: 0, 4: 1, 7: 2}, "Bus.Value")
    values = apply_signal_formula(mapped, "x*200+0.5", "Bus.Value")
    assert core.cast_signal_data(values, "uint8").tolist() == [1, 201, 255]
    assert core.cast_signal_data([-1.5, 1.5], "int8").tolist() == [-2, 2]


def test_duplicate_timestamps_keep_last():
    times, data = core.collapse_duplicate_times(np.array([2, 1, 1]), np.array([30, 10, 20]))
    assert times.tolist() == [1, 2]
    assert data.tolist() == [20, 30]


def test_force_mapping_conflict_rejected(tmp_path):
    from can_toolbox.blf_mat.config import ConfigError, load_config

    config = tmp_path / "bad.yaml"
    config.write_text(
        "input_mappings:\n- {interface: Bus, element: Value, can_signal: CAN}\n"
        "input_forces:\n- {interface: Bus, element: Value, value: 1}\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="already defined"):
        load_config(config)


def test_an_element_cannot_have_a_can_source_and_a_constant(tmp_path):
    from can_toolbox.blf_mat.config import ConfigError, load_config

    config = tmp_path / "both.yaml"
    config.write_text(
        "version: 2\ninterfaces:\n  - name: Bus\n    side: input\n    elements:\n"
        "      - element: Value\n        dtype: single\n        can_signal: CAN\n        value: 3\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="either 'can_signal' or a constant 'value'"):
        load_config(config)


def test_matlab_command_and_quoting(tmp_path, monkeypatch):
    captured = []

    class FakeProcess:
        returncode = 0

        def __init__(self, command, **kwargs):
            captured.append((command, kwargs))

        def communicate(self, timeout=None):
            return "[PACKAGER] done\n", ""

        def poll(self):
            return 0

        def wait(self, timeout=None):
            return 0

        stdout = stderr = None

    monkeypatch.setattr(subprocess, "Popen", FakeProcess)
    script = tmp_path / "owner's folder" / "package.m"
    core.run_matlab_batch(Path("matlab"), script, tmp_path)
    assert captured[0][0] == [
        "matlab",
        "-batch",
        f"run('{str(script).replace(chr(39), chr(39) * 2)}')",
    ]
    assert captured[0][1]["cwd"] == str(tmp_path)
    assert captured[0][1]["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)


def test_environment_check_reports_modules_without_starting_matlab(monkeypatch):
    from can_toolbox.blf_mat import checks, options

    def no_matlab(explicit=None):
        raise OptionError("MATLAB was not found.")

    monkeypatch.setattr(options, "find_matlab_executable", no_matlab)
    lines = []
    assert checks.check_environment(emit=lines.append) == 0
    assert any(line.startswith("[OK] scipy.io") for line in lines)
    assert "[OPTIONAL] MATLAB: MATLAB was not found." in lines
    lines.clear()
    assert checks.check_environment(emit=lines.append, require_matlab=True) == 1
    assert "[FAIL] MATLAB: MATLAB was not found." in lines


def test_converter_parses_dbcs_through_the_shared_cache_and_still_skips_a_bad_one(tmp_path):
    from can_toolbox.canlog.database import clear_dbc_cache, is_parsed

    good = tmp_path / "good.dbc"
    good.write_text(
        'VERSION ""\nNS_ :\nBS_:\nBU_: ECU\nBO_ 256 Engine: 8 ECU\n SG_ Rpm : 0|16@1+ (1,0) [0|65535] "rpm" ECU\n',
        encoding="ascii",
    )
    bad = tmp_path / "bad.dbc"
    bad.write_text("BO_ not a database", encoding="ascii")
    clear_dbc_cache()
    lines: list[str] = []
    token = core._log_callback.set(lines.append)
    try:
        candidates, names = core.load_dbc_sources([good, bad])
    finally:
        core._log_callback.reset(token)
    assert names == {"Rpm"} and [c.dbc_file for c in candidates["rpm"]] == [str(good)]
    assert any("[WARN] Skip DBC bad.dbc" in line for line in lines)
    assert is_parsed(good) and not is_parsed(bad)


def test_a_formula_is_validated_without_loading_the_converter():
    import os
    import sys

    probe = (
        "import sys\n"
        "from can_toolbox.blf_mat.config import ConfigError, _check_formula\n"
        "_check_formula('*1000', 'x')\n"
        "try:\n"
        "    _check_formula('__import__(1)', 'x')\n"
        "except ConfigError:\n"
        "    pass\n"
        "else:\n"
        "    raise SystemExit('an invalid formula was accepted')\n"
        "print(','.join(n for n in ('numpy', 'scipy', 'can_toolbox.blf_mat.converter') if n in sys.modules))\n"
    )
    src = str(Path(__file__).resolve().parents[1] / "src")
    result = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, timeout=120,
                            env={**os.environ, "PYTHONPATH": src})
    assert result.returncode == 0, result.stderr or result.stdout
    assert result.stdout.strip() == ""


def test_environment_check_reports_a_broken_package_instead_of_failing_to_start(monkeypatch):
    import importlib

    from can_toolbox.blf_mat import checks

    real = importlib.import_module

    def broken(name, *args, **kwargs):
        if name == "numpy":
            raise ImportError("numpy is broken")
        return real(name, *args, **kwargs)

    monkeypatch.setattr(importlib, "import_module", broken)
    lines: list[str] = []
    assert checks.check_environment(emit=lines.append) == 1
    assert "[FAIL] numpy: numpy is broken" in lines
