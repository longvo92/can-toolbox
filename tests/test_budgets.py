"""The budgets file is strict, and ``bench_load.py --check`` tells a miss (1) from a measurement it lacks (2)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from tests.budgets import BUDGETS, BudgetError, budget

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "bench_load.py"
_LOAD = ("LogView", "fixed_index", "position_at_time")


@pytest.fixture
def bench():
    spec = importlib.util.spec_from_file_location("bench_load_script", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_every_budget_has_a_value_for_the_pc_and_one_for_ci(monkeypatch):
    names = [name for name in json.loads(BUDGETS.read_text(encoding="utf-8")) if not name.endswith("_ci")]
    assert {"live_second_ms", "live_tick_max_ms", "LogView_ms"} <= set(names)
    for name in names:
        monkeypatch.delenv("CI", raising=False)
        local = budget(name)
        monkeypatch.setenv("CI", "true")
        assert budget(name) == 2 * local, name


@pytest.mark.parametrize("content", ['{}', '{"x": 0}', '{"x": "5"}', '{"x": true}', '{"x": -1}', "not json", '[]'])
def test_a_missing_or_invalid_budget_is_an_error(tmp_path, monkeypatch, content):
    monkeypatch.delenv("CI", raising=False)
    path = tmp_path / "budgets.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(BudgetError):
        budget("x", path)


def test_a_missing_file_is_an_error(tmp_path):
    with pytest.raises(BudgetError):
        budget("live_second_ms", tmp_path / "none.json")


def test_check_passes_when_every_expected_number_is_within_its_target(bench, capsys):
    for label in _LOAD:
        bench.report(label, 0.0001)
    bench.report("open_log", 99.0)  # a label without a target is no failure
    assert bench.verdict(set(_LOAD)) == 0


def test_check_fails_on_a_missed_target(bench, capsys):
    for label in _LOAD:
        bench.report(label, 0.0001)
    bench.report("signal_counts", 100.0)
    assert bench.verdict({*_LOAD, "signal_counts"}) == 1
    assert "MISSED" in capsys.readouterr().out


def test_check_cannot_pass_without_a_measurement(bench, capsys):
    bench.report("LogView", 0.0001)
    assert bench.verdict(set(_LOAD)) == 2
    assert "fixed_index" in capsys.readouterr().err


def test_check_exits_2_when_measuring_fails(bench, monkeypatch, capsys):
    def broken(*args):
        raise RuntimeError("no engine")

    monkeypatch.setattr(bench, "synthetic_table", broken)
    monkeypatch.setattr("sys.argv", ["bench_load.py", "--frames", "1000", "--check"])
    assert bench.main() == 2


def test_check_end_to_end(bench, monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["bench_load.py", "--frames", "2000", "--check"])
    assert bench.main() == 0
    monkeypatch.setattr(bench, "budget", lambda name: 0.0000001)
    assert bench.main() == 1
