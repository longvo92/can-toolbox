"""The online measurement stays within its speed budgets (``perf_budgets.json``; only the owner changes them).

Measured: the time inside the refresh timer's calls at the default load of ``live_fake`` (400 messages, 20 plotted
signals, 500 new frames a tick), painting left out because it says more about the machine than about the code.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("can")

import can_toolbox  # noqa: E402
from tests.budgets import budget  # noqa: E402
from tests.live_fake import live_run, measure_cost  # noqa: E402

pytestmark = pytest.mark.gui


def test_a_second_of_a_running_measurement_is_within_budget():
    second, tick = budget("live_second_ms"), budget("live_tick_max_ms")
    with live_run() as run:
        cost = measure_cost(run, limit_tick_ms=tick)
        run.check_visible()
    ticks = ", ".join(f"{kind} {ms:.0f} ms" for kind, ms in cost.ticks_ms.items())
    print(f"\nperf: {cost.second_ms:.0f} ms of work for one second (budget {second:.0f} ms); {ticks} "
          f"(budget {tick:.0f} ms each); code: {can_toolbox.__file__}")
    failures = []
    if cost.second_ms > second:
        failures.append(f"one second of the measurement takes {cost.second_ms:.0f} ms of UI work, over the budget "
                        f"of {second:.0f} ms")
    if cost.ticks_ms[cost.worst_kind] > tick:
        failures.append(f"a {cost.worst_kind} tick takes {cost.ticks_ms[cost.worst_kind]:.0f} ms, over the budget of "
                        f"{tick:.0f} ms")
    assert not failures, "; ".join(failures) + f" ({ticks})"
