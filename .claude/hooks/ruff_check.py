#!/usr/bin/env python3
"""PostToolUse hook for Edit/Write/MultiEdit: run ruff on the Python file that was just changed.

CI runs ``python -m ruff check .`` on Windows; this gives the same answer right after the edit.
Findings go to stderr with exit code 2 so the model sees and fixes them. No ``--fix``: the
file is not rewritten behind the model's back. Fails open when the file is not Python, is
outside the project, or ruff cannot run.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


def main() -> int:
    try:
        event = json.load(sys.stdin)
        path = (event.get("tool_input") or {}).get("file_path")
        root = Path(os.environ.get("CLAUDE_PROJECT_DIR") or event.get("cwd") or ".").resolve()
        if not path or not path.endswith(".py"):
            return 0
        target = Path(path) if os.path.isabs(path) else root / path
        target = target.resolve()
        target.relative_to(root)
        if not target.is_file():
            return 0
        result = subprocess.run(
            [sys.executable, "-m", "ruff", "check", "--output-format=concise", str(target)],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except Exception:
        return 0
    # Exit 1 with findings on stdout is a lint failure; exit 1 with only stderr
    # ("No module named ruff") means ruff could not run, which must not look like one.
    if result.returncode == 1 and result.stdout.strip():
        sys.stderr.write(f"ruff check failed for {target.name} (CI runs ruff check on the whole repo):\n{result.stdout}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
