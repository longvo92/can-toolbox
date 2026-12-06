"""Check that the vendored DBC comparison code still matches its source repository.

    python scripts/check_vendored.py <path-to-dbc-compare-tool-checkout>

The standalone dbc-compare-tool repository is the source of truth for ``dbc_compare/**`` (translations
included), ``ui/compare_tab.py`` and ``ui/ecu_focus.py``. Each vendored file is compared byte for byte with its
counterpart after line endings are normalised. File names are compared exactly, so a name that differs only
in letter case is a difference even on Windows. A file that differs or is missing from either side is listed and
the exit code is not 0.

Exit codes: 0 every vendored file matches; 1 at least one file drifted or is missing; 2 the check could not be
made (the folder is not a usable dbc-compare-tool checkout, something could not be read, or the arguments are
wrong). It only reads.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
LOCAL_PACKAGE = Path("src") / "can_toolbox"
SOURCE_PACKAGE = Path("src") / "dbc_compare_tool"
# Vendored files outside ``dbc_compare/``, relative to the package of each repository.
VENDORED_UI_FILES = (Path("ui") / "compare_tab.py", Path("ui") / "ecu_focus.py")
VENDORED_TREE = Path("dbc_compare")


class SourceError(Exception):
    """The given checkout cannot be compared (not a dbc-compare-tool tree)."""


def _raise(error: OSError) -> None:
    raise error


def _tree_files(package: Path) -> set[str]:
    """Every file below ``dbc_compare/`` of a package, as a posix path relative to the package.

    Caches are not vendored. A folder that cannot be listed raises ``OSError`` instead of being skipped.
    """
    base = package / VENDORED_TREE
    if not base.is_dir():
        return set()
    found: set[str] = set()
    for folder, subfolders, names in os.walk(base, onerror=_raise):
        subfolders[:] = [name for name in subfolders if name != "__pycache__"]
        found.update(
            (Path(folder) / name).relative_to(package).as_posix() for name in names if not name.endswith(".pyc")
        )
    return found


def _ui_files(package: Path) -> set[str]:
    """The vendored ``ui/`` files a package has; the directory listing keeps the exact spelling of each name."""
    found: set[str] = set()
    for relative in VENDORED_UI_FILES:
        try:
            listing = os.listdir(package / relative.parent)
        except FileNotFoundError:
            continue
        if relative.name in listing:
            found.add(relative.as_posix())
    return found


def _normalised(path: Path) -> bytes:
    return path.read_bytes().replace(b"\r\n", b"\n")


def check(local_root: Path, source_root: Path) -> list[str]:
    """Problems found between the vendored files of ``local_root`` and ``source_root`` (empty: all match).

    Both are repository roots. Raises :class:`SourceError` when ``source_root`` is not a usable dbc-compare-tool
    checkout and ``OSError`` when a folder or file cannot be read.
    """
    local = local_root / LOCAL_PACKAGE
    source = source_root / SOURCE_PACKAGE
    if not (source / "__init__.py").is_file():
        raise SourceError(f"not a dbc-compare-tool checkout (no {SOURCE_PACKAGE / '__init__.py'}): {source_root}")
    theirs_tree = _tree_files(source)
    if not theirs_tree:
        raise SourceError(f"no vendored files in the checkout (nothing below {SOURCE_PACKAGE / VENDORED_TREE}): "
                          f"{source_root}")
    mine_all = _tree_files(local) | _ui_files(local)
    theirs_all = theirs_tree | _ui_files(source)
    problems: list[str] = []
    for name in sorted(mine_all | theirs_all | {path.as_posix() for path in VENDORED_UI_FILES}):
        here, there = name in mine_all, name in theirs_all
        if here and not there:
            problems.append(f"missing in dbc-compare-tool: {name}")
        elif there and not here:
            problems.append(f"missing here: {name}")
        elif not here:
            problems.append(f"missing in both: {name}")
        elif _normalised(local / name) != _normalised(source / name):
            problems.append(f"drifted: {name}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("source", type=Path, help="path to a dbc-compare-tool checkout")
    args = parser.parse_args(argv)
    try:
        problems = check(REPO_ROOT, args.source)
    except (SourceError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if problems:
        print(f"{len(problems)} vendored file(s) differ from {args.source}:")
        for problem in problems:
            print(f"  {problem}")
        print("dbc-compare-tool is the source of truth: copy its files over and run the compare tests.")
        return 1
    print(f"Vendored DBC comparison code matches {args.source}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
