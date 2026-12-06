"""scripts/check_vendored.py compares the vendored DBC comparison files with the dbc-compare-tool checkout."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_vendored.py"
_spec = importlib.util.spec_from_file_location("check_vendored", _SCRIPT)
check_vendored = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_vendored)

_FILES = {
    "dbc_compare/__init__.py": b"VERSION = 1\n",
    "dbc_compare/core/parser.py": b"def parse():\n    return 1\n",
    "dbc_compare/i18n.py": b"VI = {'a': 'b'}\n",
    "ui/compare_tab.py": b"class Tab:\n    pass\n",
    "ui/ecu_focus.py": b"class Focus:\n    pass\n",
}


def _tree(root: Path, package: str, files: dict[str, bytes]) -> Path:
    for name, content in {"__init__.py": b"", **files}.items():
        path = root / "src" / package / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    return root


@pytest.fixture
def trees(tmp_path):
    local = _tree(tmp_path / "toolbox", "can_toolbox", _FILES)
    source = _tree(tmp_path / "source", "dbc_compare_tool", _FILES)
    return local, source


def test_identical_trees_have_no_problems(trees):
    assert check_vendored.check(*trees) == []


def test_line_endings_and_caches_are_ignored(trees):
    local, source = trees
    (local / "src/can_toolbox/dbc_compare/core/parser.py").write_bytes(b"def parse():\r\n    return 1\r\n")
    cache = source / "src/dbc_compare_tool/dbc_compare/__pycache__"
    cache.mkdir()
    (cache / "x.cpython-311.pyc").write_bytes(b"\x00")
    assert check_vendored.check(*trees) == []


def test_a_changed_file_is_reported_as_drifted(trees):
    local, _source = trees
    (local / "src/can_toolbox/ui/ecu_focus.py").write_bytes(b"class Focus:\n    x = 1\n")
    assert check_vendored.check(*trees) == ["drifted: ui/ecu_focus.py"]


def test_a_file_missing_on_either_side_is_reported(trees):
    local, source = trees
    (local / "src/can_toolbox/dbc_compare/i18n.py").unlink()
    (source / "src/dbc_compare_tool/dbc_compare/core/parser.py").unlink()
    (source / "src/dbc_compare_tool/dbc_compare/core/extra.py").write_bytes(b"x = 1\n")
    assert check_vendored.check(*trees) == [
        "missing here: dbc_compare/core/extra.py",
        "missing in dbc-compare-tool: dbc_compare/core/parser.py",
        "missing here: dbc_compare/i18n.py",
    ]


def test_a_missing_ui_file_is_reported(trees):
    local, source = trees
    (local / "src/can_toolbox/ui/compare_tab.py").unlink()
    (source / "src/dbc_compare_tool/ui/compare_tab.py").unlink()
    assert check_vendored.check(*trees) == ["missing in both: ui/compare_tab.py"]


def test_a_folder_that_is_not_a_checkout_is_an_error(tmp_path):
    with pytest.raises(check_vendored.SourceError, match="not a dbc-compare-tool checkout"):
        check_vendored.check(tmp_path, tmp_path / "nothing")


def test_exit_codes_and_the_listing(trees, tmp_path, monkeypatch, capsys):
    local, source = trees
    monkeypatch.setattr(check_vendored, "REPO_ROOT", local)
    assert check_vendored.main([str(source)]) == 0
    assert "matches" in capsys.readouterr().out
    (local / "src/can_toolbox/dbc_compare/__init__.py").write_bytes(b"VERSION = 2\n")
    (local / "src/can_toolbox/dbc_compare/i18n.py").unlink()
    assert check_vendored.main([str(source)]) == 1
    out = capsys.readouterr().out
    assert "2 vendored file(s) differ" in out
    assert "drifted: dbc_compare/__init__.py" in out and "missing here: dbc_compare/i18n.py" in out
    assert check_vendored.main([str(tmp_path / "nothing")]) == 2
    assert "error:" in capsys.readouterr().err


def test_a_name_that_differs_only_in_case_is_a_difference(trees):
    local, _source = trees
    (local / "src/can_toolbox/dbc_compare/core/parser.py").rename(local / "src/can_toolbox/dbc_compare/core/Parser.py")
    assert check_vendored.check(*trees) == [
        "missing in dbc-compare-tool: dbc_compare/core/Parser.py",
        "missing here: dbc_compare/core/parser.py",
    ]


def test_a_case_only_difference_exits_1(trees, monkeypatch):
    local, source = trees
    monkeypatch.setattr(check_vendored, "REPO_ROOT", local)
    (local / "src/can_toolbox/ui/ecu_focus.py").rename(local / "src/can_toolbox/ui/Ecu_focus.py")
    assert check_vendored.main([str(source)]) == 1


def test_an_unreadable_file_exits_2(trees, monkeypatch, capsys):
    local, source = trees
    monkeypatch.setattr(check_vendored, "REPO_ROOT", local)

    def denied(_path):
        raise PermissionError("denied")

    monkeypatch.setattr(check_vendored, "_normalised", denied)
    assert check_vendored.main([str(source)]) == 2
    assert "denied" in capsys.readouterr().err


def test_an_unreadable_folder_exits_2(trees, monkeypatch, capsys):
    local, source = trees
    monkeypatch.setattr(check_vendored, "REPO_ROOT", local)

    def walk(_top, onerror=None, **_kwargs):
        onerror(PermissionError("cannot list"))  # what os.walk does for a folder it cannot list
        return iter(())

    monkeypatch.setattr(check_vendored.os, "walk", walk)
    assert check_vendored.main([str(source)]) == 2
    assert "cannot list" in capsys.readouterr().err


def test_an_empty_or_partial_checkout_exits_2(trees, tmp_path, monkeypatch, capsys):
    local, source = trees
    monkeypatch.setattr(check_vendored, "REPO_ROOT", local)
    empty = _tree(tmp_path / "empty", "dbc_compare_tool", {})
    (empty / "src/dbc_compare_tool/dbc_compare").mkdir()
    assert check_vendored.main([str(empty)]) == 2
    assert "no vendored files" in capsys.readouterr().err
    partial = tmp_path / "partial"
    (partial / "src/dbc_compare_tool/dbc_compare").mkdir(parents=True)
    assert check_vendored.main([str(partial)]) == 2
    assert "not a dbc-compare-tool checkout" in capsys.readouterr().err
