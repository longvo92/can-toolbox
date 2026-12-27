"""What dropping files on the window does: one eligibility check, read by the preview and by the drop."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from can_toolbox.ui.drop_preview import name_list
from can_toolbox.ui.logview.dbc_set import same_path
from can_toolbox.ui.logview.dialogs import LOG_SUFFIXES

WORKSPACE_SUFFIX = ".cantoolbox.json"

# Why a file is not taken (translated where it is shown).
UNSUPPORTED = "not a log, DBC, folder or workspace"
ONLINE = "stop the measurement first"
BUSY = "wait for the running task to finish"
WORKSPACE_ALONE = "a workspace opens alone"
ONE_FOLDER = "one folder at a time"


@dataclass(frozen=True)
class FileDrop:
    """What the dropped files lead to; every file is in one field, ``rejected`` with its reason."""

    workspace: str = ""
    logs: tuple[str, ...] = ()
    dbcs: tuple[str, ...] = ()  # to assign to All channels
    reread: tuple[str, ...] = ()  # DBC files assigned already: dropping them reads them again
    folder: str = ""
    rejected: tuple[tuple[str, str], ...] = ()  # (file name, reason)

    @property
    def accepted(self) -> bool:
        return bool(self.workspace or self.logs or self.dbcs or self.reread or self.folder)

    def refuse_logs(self, reason: str) -> FileDrop:
        return replace(self, logs=(), rejected=(*self.rejected, *((Path(path).name, reason) for path in self.logs)))


def local_paths(mime) -> list[Path]:
    urls = mime.urls() if mime.hasUrls() else []
    return [Path(url.toLocalFile()) for url in urls if url.isLocalFile()]


def plan_files(paths: Sequence[Path], *, online: bool, busy: bool, assigned: Iterable[str]) -> FileDrop:
    """``busy``: a read or another task runs; ``online``: a measurement runs; ``assigned``: the DBC files in use."""
    assigned = list(assigned)
    workspaces = [path for path in paths if path.name.endswith(WORKSPACE_SUFFIX)]
    if workspaces:
        # A workspace replaces the session, so nothing else dropped with it is added.
        first = workspaces[0]
        refusal = ONLINE if online else BUSY if busy else ""
        rejected = [(path.name, WORKSPACE_ALONE) for path in paths if path != first]
        if refusal:
            return FileDrop(rejected=((first.name, refusal), *rejected))
        return FileDrop(workspace=str(first), rejected=tuple(rejected))
    logs: list[str] = []
    dbcs: list[str] = []
    reread: list[str] = []
    folder = ""
    rejected = []
    for path in paths:
        if path.is_dir():
            if online:
                rejected.append((path.name, ONLINE))
            elif folder:
                rejected.append((path.name, ONE_FOLDER))
            else:
                folder = str(path)
        elif path.suffix.lower() == ".dbc":
            known = any(same_path(str(path), other) for other in assigned)
            (reread if known else dbcs).append(str(path))
        elif path.suffix.lower() in LOG_SUFFIXES:
            if online:
                rejected.append((path.name, ONLINE))
            else:
                logs.append(str(path))
        else:
            rejected.append((path.name, UNSUPPORTED))
    return FileDrop(logs=tuple(logs), dbcs=tuple(dbcs), reread=tuple(reread), folder=folder, rejected=tuple(rejected))


def rejected_text(rejected: Sequence[tuple[str, str]], tr) -> list[str]:
    """One line per reason: ``reason: names``."""
    by_reason: dict[str, list[str]] = {}
    for name, reason in rejected:
        by_reason.setdefault(reason, []).append(name)
    return [f"{tr(reason)}: {name_list(names, tr)}" for reason, names in by_reason.items()]


def describe_files(drop: FileDrop, tr, *, is_open, others_open: bool, leaves_sample: bool) -> list[str]:
    """The preview's lines. ``is_open(path)``: the log is open already; ``others_open``: a log is open or being
    read; ``leaves_sample``: the sample session is closed first."""
    def names(paths) -> str:
        return name_list([Path(path).name for path in paths], tr)

    lines = []
    if leaves_sample:
        lines.append(tr("The sample data is closed first"))
    if drop.workspace:
        lines.append(tr("Open workspace {name}: it replaces what is on screen", name=Path(drop.workspace).name))
    # One file has one path, however it is spelled: it is read once.
    logs = list(dict.fromkeys(drop.logs))
    new = [path for path in logs if leaves_sample or not is_open(path)]
    again = [path for path in logs if path not in new]
    if new:
        lines.append(tr("Open log: {names}", names=names(new)))
        if len(new) > 1 or (others_open and not leaves_sample):
            lines.append(tr("Then only {name} is active; other logs are switched off, not closed",
                            name=Path(new[-1]).name))
    if again:
        lines.append(tr("Read again: {names}", names=names(again)))
    if drop.dbcs:
        lines.append(tr("Assign to All channels: {names}", names=names(drop.dbcs)))
    if drop.reread:
        lines.append(tr("Already assigned, DBC files are read again: {names}", names=names(drop.reread)))
    if drop.folder:
        lines.append(tr("Add logs from folder {name}: confirm them in the next dialog", name=Path(drop.folder).name))
    lines += [tr("Not added, {reason}", reason=text) for text in rejected_text(drop.rejected, tr)]
    return lines
