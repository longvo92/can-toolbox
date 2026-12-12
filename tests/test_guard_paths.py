"""The edit hook: speed budgets are the owner's, golden and vendored files ask, generated folders are refused."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_HOOK = _ROOT / ".claude" / "hooks" / "guard_paths.py"


def _decision(path: str) -> str | None:
    event = {"tool_input": {"file_path": path}, "cwd": str(_ROOT)}
    done = subprocess.run([sys.executable, str(_HOOK)], input=json.dumps(event), capture_output=True, text=True,
                          env={**os.environ, "CLAUDE_PROJECT_DIR": str(_ROOT)}, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)["hookSpecificOutput"]["permissionDecision"] if done.stdout else None


@pytest.mark.parametrize("path, decision", [
    ("tests/perf_budgets.json", "deny"),
    (str(_ROOT / "tests" / "perf_budgets.json"), "deny"),
    ("tests/golden/trace.json", "ask"),
    ("src/can_toolbox/ui/compare_tab.py", "ask"),
    ("dist/app.exe", "deny"),
    ("tests/test_perf.py", None),
    ("src/can_toolbox/canlog/view.py", None),
])
def test_the_hook_decides_by_path(path, decision):
    assert _decision(path) == decision
