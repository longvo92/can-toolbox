"""Find the MATLAB that packages a Simulink Dataset."""

from __future__ import annotations

import os
import shutil
from pathlib import Path


class OptionError(ValueError):
    """An input the user has to correct before an export can start."""


def find_matlab_executable(explicit: str | None = None) -> Path:
    """MATLAB from the setting, PATH or the usual install folders."""
    if explicit:
        path = Path(explicit).expanduser()
        if not path.is_file():
            raise OptionError(f"MATLAB executable does not exist: {path}")
        return path.resolve()
    found = shutil.which("matlab")
    if found:
        return Path(found).resolve()
    roots = [Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "MATLAB"]
    candidates = []
    for root in roots:
        if root.is_dir():
            candidates.extend(sorted(root.glob("R*/bin/matlab.exe"), reverse=True))
    if candidates:
        return candidates[0].resolve()
    raise OptionError(
        "MATLAB was not found. Set the executable in Settings, or export MAT files instead of a Dataset."
    )
