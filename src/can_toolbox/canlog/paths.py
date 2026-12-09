"""One identity for the path of a log (Qt-free).

Two spellings of one file (``C:/Data/Drive.blf`` and ``c:/data/./drive.blf``) are the same log everywhere: when the
window finds an open log, deduplicates a read, looks up a pinned event or matches a workspace source. Compare
paths with :func:`same_path`, key dictionaries and sets of paths with :func:`path_key`, and keep the spelling the
user or the file system gave for display and for saving.
"""

from __future__ import annotations

import os


def path_key(path) -> str:
    """The identity of ``path``: absolute, with separators and ``..`` resolved, and case-folded where the file system
    ignores case (Windows). Not a path to open or show."""
    return os.path.normcase(os.path.normpath(os.path.abspath(path)))


def same_path(first, second) -> bool:
    """Whether two paths name the same file, by :func:`path_key`."""
    return path_key(first) == path_key(second)
