"""Say which dependencies of ``pyproject.toml`` the running Python lacks; ``run_gui.bat`` starts with it.

Exit code 1 when something is missing or has a version outside the declared range. A check that cannot run is reported
but does not stop the app.
"""

from __future__ import annotations

import sys

from build import missing_dependencies


def main() -> int:
    try:
        missing = missing_dependencies(sys.executable)
    except RuntimeError as error:
        print(f"The dependency check failed: {error}", file=sys.stderr)
        return 0
    if not missing:
        return 0
    print("The environment is outdated. Missing, or not the version pyproject.toml asks for:", file=sys.stderr)
    for requirement in missing:
        print(f"    {requirement}", file=sys.stderr)
    print("Fix: .venv\\Scripts\\python.exe -m pip install -e .", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
