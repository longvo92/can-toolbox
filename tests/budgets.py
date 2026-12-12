"""The speed limits of ``perf_budgets.json``, read by ``tests/test_perf.py`` and ``scripts/bench_load.py``.

Each limit has a value for the owner's PC and one for CI (``<name>_ci``, used when ``CI`` is set). A missing or
invalid entry is an error: a check must never pass for want of a number.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

BUDGETS = Path(__file__).with_name("perf_budgets.json")


class BudgetError(Exception):
    pass


def budget(name: str, path: Path = BUDGETS) -> float:
    """The limit of ``name`` (milliseconds) for where this runs."""
    key = f"{name}_ci" if os.environ.get("CI") else name
    try:
        value = json.loads(path.read_text(encoding="utf-8"))[key]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise BudgetError(f"{path.name}: no budget {key!r} ({type(error).__name__})") from error
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value < float("inf"):
        raise BudgetError(f"{path.name}: budget {key!r} is not a positive number: {value!r}")
    return float(value)
