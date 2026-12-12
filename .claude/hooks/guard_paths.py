#!/usr/bin/env python3
"""PreToolUse hook for Edit/Write/MultiEdit/NotebookEdit: guard paths with a rule behind them.

- ``tests/golden/**`` pins single-log behaviour; it is never re-recorded to make a change pass.
- The vendored DBC comparison files come from the dbc-compare-tool repository; edit them
  there, then copy them over (``scripts/check_vendored.py`` lists drift).
- ``build/``, ``dist/`` and ``.venv/`` are generated or installed, never hand-edited.
- ``tests/perf_budgets.json`` holds the speed limits: only the owner changes them.

The first two ask for confirmation (a deliberate sync or behaviour change is legitimate),
the others are denied. Fails open: anything unexpected exits 0 and the edit proceeds.

Limits: only the Edit/Write tools are checked, so shell writes (``sed -i``, redirects,
scripts) and edits in a worktree outside ``$CLAUDE_PROJECT_DIR`` are not.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

GOLDEN = ("tests/golden/",)
VENDORED = (
    "src/can_toolbox/dbc_compare/",
    "src/can_toolbox/ui/compare_tab.py",
    "src/can_toolbox/ui/ecu_focus.py",
)
GENERATED = ("build/", "dist/", ".venv/")
BUDGETS = "tests/perf_budgets.json"


def relative(path: str, root: Path) -> str | None:
    """Return ``path`` relative to the project root with forward slashes, or None outside it."""
    try:
        resolved = Path(path).resolve() if os.path.isabs(path) else (root / path).resolve()
        return resolved.relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return None


def decide(rel: str) -> tuple[str, str] | None:
    """Return (decision, reason) for a project-relative path, or None to let it through."""
    if rel.casefold() == BUDGETS:  # Windows paths: any spelling of the name is the same file
        return "deny", f"{rel}: only the owner changes budgets; fix the cause of the slowness instead."
    if rel.startswith(GENERATED):
        return "deny", f"{rel} is generated or installed (build/, dist/, .venv/); change the source or the build script instead."
    if rel.startswith(GOLDEN):
        return (
            "ask",
            f"{rel} is a golden file that pins single-log behaviour. Never re-record it to make a change pass; "
            "confirm this is an intended behaviour change and that the change is documented.",
        )
    if rel.startswith(VENDORED):
        return (
            "ask",
            f"{rel} is vendored from the dbc-compare-tool repository, which is its source of truth. "
            "Change it there and copy it over (python scripts/check_vendored.py <checkout> lists drift); "
            "confirm only when this edit is that sync.",
        )
    return None


def main() -> int:
    try:
        event = json.load(sys.stdin)
        tool_input = event.get("tool_input") or {}
        path = tool_input.get("file_path") or tool_input.get("notebook_path")
        root = Path(os.environ.get("CLAUDE_PROJECT_DIR") or event.get("cwd") or ".")
        if not path:
            return 0
        rel = relative(path, root)
        verdict = decide(rel) if rel else None
    except Exception:
        return 0
    if verdict is None:
        return 0
    decision, reason = verdict
    json.dump(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": decision,
                "permissionDecisionReason": reason,
            }
        },
        sys.stdout,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
