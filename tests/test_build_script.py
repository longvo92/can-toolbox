"""The exe build must carry what python-can loads by name at run time."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "build.py"
_spec = importlib.util.spec_from_file_location("build_script", _SCRIPT)
build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build)


def test_the_capture_interfaces_are_hidden_imports():
    assert {"can.interfaces.vector", "can.interfaces.pcan", "can.interfaces.virtual"} <= set(build._HIDDEN_IMPORTS)
    assert {"can.interfaces.vector", "can.interfaces.pcan"} <= set(build._COLLECTED_SUBMODULES)


def test_every_interface_the_app_can_open_is_named():
    from can_toolbox.canlog.live import INTERFACES

    assert all(f"can.interfaces.{name}" in build._HIDDEN_IMPORTS for name in INTERFACES)


def test_windows_version_is_four_parts_and_refuses_anything_but_x_y_z():
    import pytest

    assert build.windows_version("2.7.0") == (2, 7, 0, 0)
    for bad in ("2.7", "2.7.0rc1", "70000.0.0", "", "v2.7.0"):
        with pytest.raises(ValueError):
            build.windows_version(bad)


def test_version_info_is_ascii_and_describes_the_exe(tmp_path):
    import pytest

    versioninfo = pytest.importorskip("PyInstaller.utils.win32.versioninfo")
    text = build.version_info_text("2.7.0")
    text.encode("ascii")
    path = tmp_path / "version_info.txt"
    path.write_text(text, encoding="ascii")
    info = versioninfo.load_version_info_from_text_file(str(path))
    assert (info.ffi.fileVersionMS, info.ffi.fileVersionLS) == (2 << 16 | 7, 0)
    assert (info.ffi.productVersionMS, info.ffi.productVersionLS) == (2 << 16 | 7, 0)
    table = info.kids[0].kids[0]
    assert table.name == "040904B0"
    strings = {entry.name: entry.val for entry in table.kids}
    assert strings == {
        "CompanyName": "Long Vo Thien",
        "FileDescription": "CAN Toolbox – CAN log viewer and DBC compare",
        "FileVersion": "2.7.0.0",
        "InternalName": "CanToolbox",
        "LegalCopyright": "© 2026 Long Vo Thien. MIT License",
        "OriginalFilename": "CanToolbox.exe",
        "ProductName": "CAN Toolbox",
        "ProductVersion": "2.7.0.0",
    }
    assert info.kids[1].kids[0].kids == [1033, 1200]


def test_build_exe_passes_the_version_file_and_leaves_the_plain_exe(tmp_path, monkeypatch):
    dist, work = tmp_path / "dist", tmp_path / "work"
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        dist.mkdir(exist_ok=True)
        (dist / "CanToolbox.exe").write_bytes(b"MZ")

    monkeypatch.setattr(build, "find_python", lambda: "python")
    monkeypatch.setattr(build, "check_build_env", lambda python: None)
    monkeypatch.setattr(build.subprocess, "run", fake_run)
    exe = build.build_exe("2.7.0", dist=dist, work=work)
    assert exe == dist / "CanToolbox.exe" and exe.exists()
    command = calls[0]
    version_file = work / "version_info.txt"
    assert command[command.index("--version-file") + 1] == str(version_file)
    assert command[command.index("--distpath") + 1] == str(dist)
    assert version_file.read_text(encoding="ascii") == build.version_info_text("2.7.0")
    data = [command[index + 1] for index, argument in enumerate(command) if argument == "--add-data"]
    bundled = sorted(Path(item.rpartition(build._ADD_DATA_SEP)[0]).name
                     for item in data if item.endswith(build._ADD_DATA_SEP + "sample"))
    assert bundled == ["city_drive.blf", "vehicle.dbc"]


@pytest.mark.parametrize("present", ["city_drive.blf", "vehicle.dbc"])
def test_the_build_stops_when_a_sample_file_is_missing(tmp_path, monkeypatch, present):
    (tmp_path / present).write_bytes(b"x")
    monkeypatch.setattr(build, "SAMPLE_DIR", tmp_path)
    monkeypatch.setattr(build.subprocess, "run", lambda *args, **kwargs: pytest.fail("PyInstaller was run"))

    with pytest.raises(SystemExit, match="Sample data missing"):
        build.build_exe("2.7.0", dist=tmp_path / "dist", work=tmp_path / "work")


def test_a_build_environment_missing_a_declared_dependency_is_found(tmp_path):
    """An exe built in an environment that was not reinstalled after a release added a dependency starts, and
    then fails the first time that dependency is used (DBC Lookup's ``regex``)."""
    import sys

    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[project]\ndependencies = ["not-a-real-package-xyz>=1", "pytest>=999", "pytest>=1"]\n',
                         encoding="utf-8")
    missing = build.missing_dependencies(sys.executable, pyproject)
    assert missing[0] == "not-a-real-package-xyz>=1" and missing[1].startswith("pytest>=999 (installed ")
    assert len(missing) == 2


def test_a_complete_environment_is_missing_nothing():
    """Against the real pyproject.toml; the engine CI job has no PySide6 on purpose, so it cannot answer this."""
    import sys

    import pytest

    pytest.importorskip("PySide6")
    assert build.missing_dependencies(sys.executable) == []


def test_the_launcher_stops_and_names_a_missing_dependency(monkeypatch, capsys):
    """``run_gui.bat`` in a virtual environment older than ``pyproject.toml``."""
    import sys

    monkeypatch.syspath_prepend(str(_SCRIPT.parent))
    monkeypatch.delitem(sys.modules, "build", raising=False)
    monkeypatch.delitem(sys.modules, "check_env", raising=False)
    import check_env

    monkeypatch.setattr(check_env, "missing_dependencies", lambda _python: ["regex>=2024.4"])
    assert check_env.main() == 1
    assert "regex>=2024.4" in capsys.readouterr().err
    monkeypatch.setattr(check_env, "missing_dependencies", lambda _python: [])
    assert check_env.main() == 0

    def broken(_python):
        raise RuntimeError("no packaging")

    monkeypatch.setattr(check_env, "missing_dependencies", broken)
    assert check_env.main() == 0 and "no packaging" in capsys.readouterr().err
