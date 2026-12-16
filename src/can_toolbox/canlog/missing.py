"""Files a workspace names that are no longer there: find them, and swap or drop them (Qt-free).

A workspace stores the DBC files, logs and signal definitions of a measurement by path. When it is opened on another
machine, or after files moved, some paths lead nowhere. :func:`find_missing` lists them,
:func:`match_by_name` proposes replacements from a folder the user picked, and
:func:`apply_replacements` returns the workspace with the chosen files in place of the missing ones.
Nothing is searched for or replaced on its own.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from can_toolbox.canlog.paths import path_key
from can_toolbox.canlog.workspace import SourceEntry, Workspace

Kind = Literal["dbc", "log", "definitions"]


@dataclass(frozen=True)
class MissingFile:
    """A DBC, a log or the definitions file of a workspace whose file is not there. ``channel`` is a DBC's scope (0: every channel)."""

    kind: Kind
    path: str
    channel: int = 0

    @property
    def name(self) -> str:
        return Path(self.path).name


@dataclass(frozen=True)
class Replacement:
    """What to do with one missing file: read ``path`` instead, or drop it (``path`` is ``None``)."""

    item: MissingFile
    path: str | None = None


def find_missing(workspace: Workspace) -> tuple[MissingFile, ...]:
    """The DBCs, the logs, then the definitions file (while it is used) of ``workspace`` that are not files."""
    items = [MissingFile("dbc", path, int(channel)) for path, channel in workspace.dbcs if not Path(path).is_file()]
    items += [MissingFile("log", source.path) for source in workspace.sources if not Path(source.path).is_file()]
    definitions = workspace.export_definitions
    if definitions and workspace.export_use_definitions is not False and not Path(definitions).is_file():
        items.append(MissingFile("definitions", definitions))
    return tuple(items)


def match_by_name(items: Iterable[MissingFile], folder: str | Path) -> dict[MissingFile, str]:
    """For each missing file, the file of the same name in ``folder`` or below it (first match, name compared
    case-insensitively). Files with no match are left out; the caller shows the result before using it."""
    items = list(items)
    wanted = {item.name.casefold() for item in items}
    found: dict[str, str] = {}
    root = Path(folder)
    if not root.is_dir() or not wanted:
        return {}
    for candidate in sorted(root.rglob("*")):
        key = candidate.name.casefold()
        if key in wanted and key not in found and candidate.is_file():
            found[key] = str(candidate)
    return {item: found[item.name.casefold()] for item in items if item.name.casefold() in found}


def apply_replacements(workspace: Workspace, replacements: Iterable[Replacement]) -> Workspace:
    """``workspace`` with each replacement applied.

    A replaced DBC keeps its channel; a replaced log keeps its offset and enabled state, and
    the pins and the reference that point at it follow. A dropped log takes its pins with it. Entries the
    replacements do not name stay exactly as they are, whether or not their files exist. A replacement path is
    stored as ``str(Path(...))``, the way the window opens the file, in the source and in the pins that follow it, so
    ``find_event`` still names the same source (a file dialog may return forward slashes, the window opens the
    file with backslashes).
    """
    chosen = {(r.item.kind, r.item.path, r.item.channel): r.path for r in replacements}
    dbcs = []
    for path, channel in workspace.dbcs:
        key = ("dbc", path, int(channel))
        if key not in chosen:
            dbcs.append((path, channel))
        elif chosen[key] is not None:
            dbcs.append((chosen[key], channel))
    sources: list[SourceEntry] = []
    moved: dict[str, str | None] = {}
    for source in workspace.sources:
        key = ("log", source.path, 0)
        if key not in chosen:
            sources.append(source)
            continue
        target = None if chosen[key] is None else str(Path(chosen[key]))
        moved[path_key(source.path)] = target
        if target is not None:
            sources.append(dataclasses.replace(source, path=target))
    definitions = workspace.export_definitions
    key = ("definitions", definitions, 0)
    if key in chosen:
        definitions = "" if chosen[key] is None else str(Path(chosen[key]))
    return dataclasses.replace(
        workspace,
        export_definitions=definitions,
        dbcs=tuple(dbcs),
        sources=tuple(sources),
        pins=tuple(_follow(pin, moved) for pin in workspace.pins if not _dropped(pin, moved)),
        reference=None if _dropped(workspace.reference, moved) else _follow(workspace.reference, moved),
    )


def _dropped(key, moved: dict[str, str | None]) -> bool:
    return key is not None and moved.get(path_key(key.source), "") is None


def _follow(key, moved: dict[str, str | None]):
    if key is None:
        return None
    target = moved.get(path_key(key.source))
    return dataclasses.replace(key, source=target) if target else key
