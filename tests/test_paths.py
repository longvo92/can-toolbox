"""One identity for the path of a log (Qt-free)."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from can_toolbox.canlog.paths import path_key, same_path


def test_dot_segments_and_redundant_separators_do_not_make_a_path_another_file():
    assert same_path("data/logs/drive.blf", "data/./logs//sub/../drive.blf")
    assert path_key("a/b/../c.blf") == path_key("a/c.blf")
    assert not same_path("a/drive.blf", "b/drive.blf")
    assert not same_path("drive.blf", "drive.mf4")


def test_a_relative_path_is_the_file_in_the_current_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert same_path("drive.blf", tmp_path / "drive.blf")
    assert path_key("drive.blf") == path_key(str(tmp_path / "drive.blf"))


@pytest.mark.skipif(os.path.normcase("A") == "A", reason="this file system is case sensitive")
def test_case_and_the_kind_of_slash_do_not_matter_where_the_file_system_ignores_them():
    assert same_path(r"C:\Data\Drive.blf", "c:/data/./drive.BLF")
    assert path_key("C:/Data/Drive.blf") == path_key(r"c:\DATA\drive.blf")


@pytest.mark.skipif(os.path.normcase("A") != "A", reason="this file system ignores case")
def test_case_matters_where_the_file_system_keeps_it():
    assert not same_path("/data/Drive.blf", "/data/drive.blf")


def test_the_module_imports_no_gui_and_no_numba():
    code = ("import sys, can_toolbox.canlog.paths; "
            "assert not any(name in sys.modules for name in ('PySide6', 'numba', 'numpy')), sorted(sys.modules)")
    subprocess.run([sys.executable, "-c", code], check=True)
