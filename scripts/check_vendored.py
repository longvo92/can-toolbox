"""Check that the vendored DBC comparison code still matches its source repository.

    python scripts/check_vendored.py <path-to-dbc-compare-tool-checkout>

The standalone dbc-compare-tool repository is the source of truth for ``dbc_compare/**`` (translations
included), ``ui/compare_tab.py`` and ``ui/ecu_focus.py``. Each vendored file is compared byte for byte with its
counterpart after line endings are normalised. A file that differs, that is missing from either side, or a
checkout that is not a dbc-compare-tool tree is reported and the exit code is not 0.

Exit codes: 0 every vendored file matches; 1 at least one file drifted or is missing; 2 the checkout is not
usable. It only reads.
"""

from __future__ import annotations

import argparse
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


def _tree_files(package: Path) -> set[Path]:
    """Every file below ``dbc_compare/`` of a package, relative to the package; caches are not vendored."""
    base = package / VENDORED_TREE
    return {
        path.relative_to(package)
        for path in base.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc"
    }


def _normalised(path: Path) -> bytes:
    return path.read_bytes().replace(b"\r\n", b"\n")


def check(local_root: Path, source_root: Path) -> list[str]:
    """Problems found between the vendored files of ``local_root`` and ``source_root`` (empty: all match).

    Both are repository roots. Raises :class:`SourceError` when ``source_root`` has no dbc-compare-tool package.
    """
    local = local_root / LOCAL_PACKAGE
    source = source_root / SOURCE_PACKAGE
    if not (source / VENDORED_TREE).is_dir():
        raise SourceError(f"not a dbc-compare-tool checkout (no {SOURCE_PACKAGE / VENDORED_TREE}): {source_root}")
    local_tree = _tree_files(local) if (local / VENDORED_TREE).is_dir() else set()
    names = sorted(local_tree | _tree_files(source) | set(VENDORED_UI_FILES))
    problems: list[str] = []
    for name in names:
        mine, theirs = local / name, source / name
        if mine.is_file() and not theirs.is_file():
            problems.append(f"missing in dbc-compare-tool: {name.as_posix()}")
        elif theirs.is_file() and not mine.is_file():
            problems.append(f"missing here: {name.as_posix()}")
        elif not mine.is_file():
            problems.append(f"missing in both: {name.as_posix()}")
        elif _normalised(mine) != _normalised(theirs):
            problems.append(f"drifted: {name.as_posix()}")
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
