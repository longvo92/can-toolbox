"""Listing the logs of a folder (Qt-free)."""

from __future__ import annotations

import os

import pytest

from can_toolbox.canlog import reader
from can_toolbox.canlog.reader import FolderListing, find_logs


def _touch(path, size=3):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


def _names(listing: FolderListing, root):
    return [str(path.relative_to(root)).replace(os.sep, "/") for path in listing.files]


def test_a_folder_lists_its_supported_files_sorted(tmp_path):
    for name in ("b.blf", "A.ASC", "c.Mf4", "d.trc", "e.log", "f.csv", "notes.txt", "g.blf.bak", "noext"):
        _touch(tmp_path / name, 10)
    (tmp_path / "folder.blf").mkdir()  # a folder is not a log, whatever its name
    _touch(tmp_path / "sub" / "deep.blf")
    listing = find_logs(tmp_path)
    assert _names(listing, tmp_path) == ["A.ASC", "b.blf", "c.Mf4", "d.trc", "e.log", "f.csv"]
    assert listing.total_bytes == 60 and listing.errors == ()
    assert find_logs(tmp_path) == listing  # stable


def test_subfolders_are_listed_only_when_asked(tmp_path):
    _touch(tmp_path / "top.blf", 1)
    _touch(tmp_path / "sub" / "inner.asc", 2)
    _touch(tmp_path / "sub" / "deeper" / "bottom.BLF", 4)
    assert _names(find_logs(tmp_path), tmp_path) == ["top.blf"]
    listing = find_logs(tmp_path, recursive=True)
    assert _names(listing, tmp_path) == ["sub/deeper/bottom.BLF", "sub/inner.asc", "top.blf"]
    assert listing.total_bytes == 7


def test_an_empty_folder_is_an_empty_listing(tmp_path):
    assert find_logs(tmp_path) == FolderListing((), 0, ())


def test_something_that_is_not_a_folder_is_an_error(tmp_path):
    file = _touch(tmp_path / "a.blf")
    with pytest.raises(NotADirectoryError):
        find_logs(file)
    with pytest.raises(NotADirectoryError):
        find_logs(tmp_path / "missing")


def test_a_folder_that_cannot_be_read_is_reported_and_the_rest_is_listed(tmp_path, monkeypatch):
    _touch(tmp_path / "ok.blf")
    real_walk = os.walk

    def walk(top, onerror=None, **kwargs):
        # What os.walk does for a subfolder it may not open: it calls onerror and goes on.
        onerror(PermissionError(13, "Permission denied", str(tmp_path / "locked")))
        yield from real_walk(top, onerror=onerror, **kwargs)

    monkeypatch.setattr(reader.os, "walk", walk)
    listing = find_logs(tmp_path, recursive=True)
    assert _names(listing, tmp_path) == ["ok.blf"]
    assert len(listing.errors) == 1 and "locked" in listing.errors[0] and "Permission denied" in listing.errors[0]


def test_a_limit_stops_the_scan_and_says_so(tmp_path):
    for index in range(5):
        _touch(tmp_path / f"{index}.blf")
    _touch(tmp_path / "sub" / "x.blf")
    flat = find_logs(tmp_path, limit=3)
    assert flat.truncated and len(flat.files) == 3
    deep = find_logs(tmp_path, recursive=True, limit=4)
    assert deep.truncated and len(deep.files) == 4
    whole = find_logs(tmp_path, recursive=True, limit=6)
    assert not whole.truncated and len(whole.files) == 6
