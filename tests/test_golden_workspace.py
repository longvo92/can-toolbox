"""Golden tests: workspace files of every era read to the same logs, DBCs, trace and graph settings.

The sample files are literal here (never produced by ``save_workspace``), so they stay what older
versions wrote while the format moves on.
"""

from __future__ import annotations

import json
from pathlib import Path

from can_toolbox.canlog.workspace import load_workspace, save_workspace
from tests.golden_support import check_golden

_ENGINE_RPM = {"channel": 1, "id": 256, "message": "Engine", "signal": "Rpm"}
_ENGINE_GEAR = {"channel": 1, "id": 256, "message": "Engine", "signal": "Gear", "visible": False, "color": 3}
_BODY_DOOR = {"channel": 2, "id": 256, "message": "BodyStatus", "signal": "Door", "visible": True, "color": 1}

SAMPLES = {
    "V1": {
        "format": "can-toolbox-workspace", "version": 1, "log": "a.blf",
        "dbcs": [{"path": "pt.dbc", "channel": 0}],
        "trace": {"filter": "100", "channel": 1, "direction": "rx", "errors": False, "time": "absolute"},
        "graph": {"signals": [_ENGINE_RPM], "cursors": [0.5, 1.5], "measure": True, "plot_mode": False},
    },
    "V3": {
        "format": "can-toolbox-workspace", "version": 3, "log": "a.blf", "logs": ["a.blf", "b.blf"], "active": 1,
        "dbcs": [{"path": "pt.dbc", "channel": 0}, {"path": "body.dbc", "channel": 2}],
        "channels": [{"log": "b.blf", "channels": [1]}],
        "trace": {"filter": "engine", "channel": 0, "direction": "all", "errors": True, "time": "relative"},
        "graph": {
            "groups": [{"name": "Powertrain", "expanded": False, "signals": [_ENGINE_RPM, _ENGINE_GEAR]}],
            "signals": [_ENGINE_RPM, _ENGINE_GEAR], "cursors": [0.0, 2.0], "measure": False, "plot_mode": True,
        },
    },
    "V5": {
        "format": "can-toolbox-workspace", "version": 5, "log": "a.blf", "logs": ["a.blf", "b.blf"], "active": 0,
        "dbcs": [{"path": "pt.dbc", "channel": 0}, {"path": "body.dbc", "channel": 2}],
        "channels": [{"log": "a.blf", "channels": [1, 2]}, {"log": "b.blf", "channels": [2]}],
        "trace": {
            "filter": "^eng", "filter_regex": True, "channel": 2, "direction": "tx", "errors": False,
            "mode": "chronological", "time": "absolute",
            "display": {"id": "dec", "data": "dec", "values": "numeric"},
        },
        "graph": {
            "groups": [
                {"name": "Powertrain", "expanded": True, "signals": [_ENGINE_RPM, _ENGINE_GEAR]},
                {"name": "Body", "expanded": False, "signals": [_BODY_DOOR]},
            ],
            "signals": [_ENGINE_RPM, _ENGINE_GEAR, _BODY_DOOR], "cursors": [1.25, 3.5], "measure": True,
            "plot_mode": True,
        },
    },
}


def _logs_of(workspace):
    """(file name, enabled, chosen channels or None) per log, in order."""
    chosen = {Path(path).name: numbers for path, numbers in workspace.channels}
    return [(Path(path).name, index == workspace.active, chosen.get(Path(path).name))
            for index, path in enumerate(workspace.logs)]


def _data(workspace):
    return {
        "logs": _logs_of(workspace),
        "dbcs": [(Path(path).name, channel) for path, channel in workspace.dbcs],
        "trace": (workspace.filter, workspace.filter_regex, workspace.channel, workspace.direction,
                  workspace.errors, workspace.mode, workspace.time, workspace.display),
        "graph": (workspace.signals, workspace.groups, workspace.cursors, workspace.measure, workspace.plot_mode),
    }


def _write(folder: Path, name: str) -> Path:
    path = folder / f"{name}.cantoolbox.json"
    path.write_text(json.dumps(SAMPLES[name]), encoding="utf-8")
    return path


def test_old_workspaces_read_to_the_same_settings(tmp_path):
    for name in SAMPLES:
        check_golden(f"workspace-{name}", _data(load_workspace(_write(tmp_path, name))))


def test_a_saved_workspace_reads_back_the_same(tmp_path):
    loaded = load_workspace(_write(tmp_path, "V5"))
    saved = save_workspace(tmp_path / "again.cantoolbox.json", loaded)
    check_golden("workspace-V5", _data(load_workspace(saved)))
