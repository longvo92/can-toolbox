"""Build the standalone CAN Toolbox executable.

Usage (run from anywhere, uses the project venv's Python):
    python scripts/build.py

Output: dist/CanToolbox.exe (the version is in its Properties → Details), a one-file PyInstaller bundle with every
dependency and resource inside; it is the only distributed artifact.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
from can_toolbox.app_paths import SAMPLE_FILES  # noqa: E402
from can_toolbox.release_notes import published_release_notes  # noqa: E402

SRC_PKG = REPO_ROOT / "src" / "can_toolbox"
# "Explore sample data" opens these two files from the exe; nothing else of examples/ is bundled.
SAMPLE_DIR = REPO_ROOT / "examples" / "sample"
RESOURCES = REPO_ROOT / "resources"
# Keep development notes in the repository and bundle only the release history.
CHANGELOG = REPO_ROOT / "CHANGELOG.md"
DIST = REPO_ROOT / "dist"
APP_NAME = "CanToolbox"
PRODUCT_NAME = "CAN Toolbox"
COMPANY = "Long Vo Thien"
DESCRIPTION = "CAN Toolbox – CAN log viewer and DBC compare"
COPYRIGHT = "© 2026 Long Vo Thien. MIT License"
_VERSION_PATTERN = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
_ADD_DATA_SEP = ";" if sys.platform == "win32" else ":"
# Reachable only through optional code paths the app never takes (asammdf's own
# viewer, Qt Quick/WebEngine); bundling them would add hundreds of megabytes.
# python-can loads its interfaces by name at run time (``can.Bus(interface="vector")``), so PyInstaller cannot see
# them. The drivers themselves (vxlapi64.dll, PCANBasic.dll) are not bundled: the vendor installs them.
_HIDDEN_IMPORTS = (
    "can.interfaces.vector",
    "can.interfaces.pcan",
    "can.interfaces.virtual",
)
_COLLECTED_SUBMODULES = (
    "can.interfaces.vector",
    "can.interfaces.pcan",
)
_EXCLUDED_MODULES = (
    "asammdf.gui",
    "asammdf.app",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.Qt3DCore",
    "matplotlib",
    "IPython",
)


def find_python() -> str:
    """Prefer the project venv's Python so PyInstaller bundles the right deps,
    regardless of which Python was used to invoke this script."""
    for candidate in (
        REPO_ROOT / ".venv" / "Scripts" / "python.exe",
        REPO_ROOT / ".venv" / "bin" / "python",
    ):
        if candidate.exists():
            return str(candidate)
    return sys.executable


# Run by the build's Python: the dependencies pyproject.toml declares that it does not have, or has in a version outside the declared range.
_DEPENDENCY_PROBE = """
import importlib.metadata as metadata, sys, tomllib
from packaging.requirements import Requirement

with open(sys.argv[1], "rb") as handle:
    declared = tomllib.load(handle)["project"]["dependencies"]
for text in declared:
    requirement = Requirement(text)
    try:
        version = metadata.version(requirement.name)
    except metadata.PackageNotFoundError:
        print(text)
        continue
    if not requirement.specifier.contains(version, prereleases=True):
        print(f"{text} (installed {version})")
"""


def missing_dependencies(python: str, pyproject: Path | None = None) -> list[str]:
    """The declared dependencies the environment of ``python`` lacks, as ``requirement`` or ``requirement (installed
    x)``. Raises ``RuntimeError`` when the probe itself cannot run."""
    probe = subprocess.run([python, "-c", _DEPENDENCY_PROBE, str(pyproject or REPO_ROOT / "pyproject.toml")],
                           capture_output=True, text=True)
    if probe.returncode != 0:
        raise RuntimeError(probe.stderr.strip() or f"exit code {probe.returncode}")
    return [line for line in probe.stdout.splitlines() if line.strip()]


def check_build_env(python: str) -> None:
    probe = subprocess.run(
        [python, "-c", "import PySide6, PyInstaller"],
        capture_output=True,
        text=True,
    )
    problem = probe.stderr.strip() if probe.returncode != 0 else ""
    if not problem:
        try:
            missing = missing_dependencies(python)
        except RuntimeError as error:
            problem = f"The dependency check failed: {error}"
        else:
            if missing:
                problem = "Missing, or not the version pyproject.toml asks for:\n    " + "\n    ".join(missing)
    if problem:
        print(
            f"Build environment is missing dependencies ({python}):\n"
            f"{problem}\n"
            "Fix: create the project venv and install deps:\n"
            "    python -m venv .venv\n"
            '    .venv\\Scripts\\pip install -e ".[dev]"',
            file=sys.stderr,
        )
        raise SystemExit(1)


def read_version() -> str:
    text = (SRC_PKG / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'^__version__\s*=\s*"([^"]+)"', text, re.MULTILINE)
    if not match:
        raise RuntimeError("__version__ not found in src/can_toolbox/__init__.py")
    return match.group(1)


def _write_release_history(destination: Path) -> None:
    history = published_release_notes(CHANGELOG.read_text(encoding="utf-8"))
    destination.write_text(history, encoding="utf-8")


def windows_version(version: str) -> tuple[int, int, int, int]:
    """``X.Y.Z`` as the four-part Windows file version; anything else is an error, never 0.0.0.0."""
    match = _VERSION_PATTERN.match(version)
    if not match:
        raise ValueError(f"version must be X.Y.Z, got {version!r}")
    parts = tuple(int(part) for part in match.groups())
    if any(part > 0xFFFF for part in parts):
        raise ValueError(f"every part of the version must be 0-65535, got {version!r}")
    return (*parts, 0)


def version_info_text(version: str) -> str:
    """The PyInstaller ``--version-file`` text: what Properties → Details shows for the exe.

    Strings go through ``ascii()`` so the file is pure ASCII whatever encoding reads it.
    """
    numbers = windows_version(version)
    dotted = ".".join(str(part) for part in numbers)
    strings = (
        ("CompanyName", COMPANY),
        ("FileDescription", DESCRIPTION),
        ("FileVersion", dotted),
        ("InternalName", APP_NAME),
        ("LegalCopyright", COPYRIGHT),
        ("OriginalFilename", f"{APP_NAME}.exe"),
        ("ProductName", PRODUCT_NAME),
        ("ProductVersion", dotted),
    )
    rows = ",\n".join(f"        StringStruct({ascii(key)}, {ascii(value)})" for key, value in strings)
    return f"""VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={numbers},
    prodvers={numbers},
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable(
        '040904B0',
        [
{rows}
        ])
    ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""


def sample_files(folder: Path | None = None) -> list[Path]:
    """The sample files the exe carries; the build stops when one is missing."""
    paths = [(folder or SAMPLE_DIR) / name for name in SAMPLE_FILES]
    missing = [str(path) for path in paths if not path.is_file()]
    if missing:
        raise SystemExit(f"Sample data missing, the exe is not built: {', '.join(missing)}")
    return paths


def build_exe(version: str, *, dist: Path = DIST, work: Path = REPO_ROOT / "build" / "pyinstaller") -> Path:
    samples = sample_files()
    python = find_python()
    check_build_env(python)
    build_dir = work
    build_dir.mkdir(parents=True, exist_ok=True)
    version_file = build_dir / "version_info.txt"
    version_file.write_text(version_info_text(version), encoding="ascii")
    release_history = build_dir / CHANGELOG.name
    _write_release_history(release_history)
    cmd = [
        python,
        "-m",
        "PyInstaller",
        "--onefile",
        "--windowed",
        "--noconfirm",
        "--clean",
        "--name",
        APP_NAME,
        "--icon",
        str(RESOURCES / "app.ico"),
        "--version-file",
        str(version_file),
        "--paths",
        str(REPO_ROOT / "src"),
        "--add-data",
        f"{RESOURCES}{_ADD_DATA_SEP}resources",
        "--add-data",
        f"{release_history}{_ADD_DATA_SEP}resources",
        *(argument for path in samples for argument in ("--add-data", f"{path}{_ADD_DATA_SEP}sample")),
        "--distpath",
        str(dist),
        "--workpath",
        str(build_dir / "work"),
        "--specpath",
        str(build_dir),
        *(argument for module in _HIDDEN_IMPORTS for argument in ("--hidden-import", module)),
        *(argument for module in _COLLECTED_SUBMODULES for argument in ("--collect-submodules", module)),
        *(argument for module in _EXCLUDED_MODULES for argument in ("--exclude-module", module)),
        str(SRC_PKG / "__main__.py"),
    ]
    env = os.environ.copy()
    if sys.platform == "win32":
        # Do not collect unrelated DLLs from development-tool PATH entries.
        # For example, Poppler's icuuc.dll lacks the Windows ICU exports Qt uses.
        # PyInstaller's hooks add package-specific Qt DLL directories separately.
        windows = Path(env.get("SystemRoot", r"C:\Windows"))
        env["PATH"] = os.pathsep.join((str(Path(python).parent), str(windows / "System32"), str(windows)))
    subprocess.run(cmd, check=True, cwd=REPO_ROOT, env=env)
    return dist / f"{APP_NAME}.exe"


def main() -> int:
    if sys.argv[1:]:
        print("build.py takes no arguments; it builds the executable.", file=sys.stderr)
        return 2
    DIST.mkdir(exist_ok=True)
    exe = build_exe(read_version())
    size_mb = exe.stat().st_size / (1024 * 1024)
    print(f"Built: {exe.relative_to(REPO_ROOT)} ({size_mb:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
