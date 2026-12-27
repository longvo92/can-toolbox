"""Locations of bundled resources and user configuration, frozen or from source."""

from __future__ import annotations

import os
import shutil
import stat
import sys
from pathlib import Path

# Repository root in a source checkout.
_SOURCE_ROOT = Path(__file__).resolve().parents[2]


def _is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def resource_path(filename: str) -> Path:
    """Return a file under ``resources/`` in the PyInstaller bundle or the checkout."""
    if _is_frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "resources" / filename
    return _SOURCE_ROOT / "resources" / filename


def changelog_path() -> Path:
    """Use packaged release history, or the full changelog in a source checkout."""
    bundled = resource_path("CHANGELOG.md")
    if bundled.is_file():
        return bundled
    return _SOURCE_ROOT / "CHANGELOG.md"


def application_directory() -> Path:
    """Folder searched for user configuration such as ``signal_mapping.yaml``.

    The executable's folder when frozen, otherwise the current working directory.
    """
    if _is_frozen():
        return Path(sys.executable).resolve().parent
    return Path.cwd()


def stall_log_path() -> Path:
    """Where UI stalls are recorded (see :mod:`can_toolbox.ui.watchdog`)."""
    local = os.environ.get("LOCALAPPDATA", "").strip()
    base = Path(local) if local else Path.home() / ".cache"
    return base / "CAN Toolbox" / "ui-stalls.log"


SAMPLE_FILES = ("city_drive.blf", "vehicle.dbc")


def sample_source(name: str) -> Path:
    """A sample file as shipped: in the PyInstaller bundle or in ``examples/sample`` of the checkout."""
    if _is_frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "sample" / name
    return _SOURCE_ROOT / "examples" / "sample" / name


def sample_directory() -> Path:
    """The per-user folder the sample files are opened from. Unlike the folder a one-file exe unpacks to, it is
    the same after a restart, so a workspace saved on the sample still opens."""
    local = os.environ.get("LOCALAPPDATA", "").strip()
    base = Path(local) if local else Path.home() / ".cache"
    return base / "CAN Toolbox" / "sample"


def materialize_sample() -> tuple[Path, Path]:
    """Put the sample log and DBC in :func:`sample_directory` and return their paths.

    Raises :class:`OSError` when a shipped file is missing or unreadable, or the copy cannot be written. A copy
    that already matches is left as it is.
    """
    folder = sample_directory()
    folder.mkdir(parents=True, exist_ok=True)
    for name in SAMPLE_FILES:
        data = sample_source(name).read_bytes()
        target = folder / name
        if target.is_file() and target.read_bytes() == data:
            continue
        temporary = folder / f"{name}.{os.getpid()}.tmp"
        temporary.write_bytes(data)
        os.replace(temporary, target)  # another instance never reads half a file
    log, dbc = (folder / name for name in SAMPLE_FILES)
    return log, dbc


def legacy_cache_directory() -> Path:
    """Folder the 2.4 frame cache wrote to; only for removing it, drop in a later release."""
    local = os.environ.get("LOCALAPPDATA", "").strip()
    base = Path(local) if local else Path.home() / ".cache"
    return base / "CAN Toolbox" / "cache"


def remove_legacy_cache(path: Path | None = None) -> bool:
    """Delete the 2.4 frame cache folder; ``False`` when there is nothing to remove.

    Only an existing folder named ``cache`` inside a folder named ``CAN Toolbox`` is removed;
    any other path is left alone. A failing delete raises :class:`OSError` so the caller can
    report it.
    """
    target = Path(path) if path is not None else legacy_cache_directory()
    if target.name != "cache" or target.parent.name != "CAN Toolbox" or not target.is_dir():
        return False
    # A link or junction in its place was not written by 2.4: leave it and its target alone.
    # Junctions are reparse points; ``os.path.isjunction`` only exists from Python 3.12.
    attributes = getattr(os.lstat(target), "st_file_attributes", 0)
    if target.is_symlink() or attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return False
    try:
        shutil.rmtree(target)
    except FileNotFoundError:
        # Another instance removed it at the same moment.
        return False
    return True
