"""Workspace files: round trip, portable paths and rejection of foreign or newer files."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from can_toolbox.canlog.channel_map import ChannelMapSet, ChannelPair
from can_toolbox.canlog.refs import SignalRef
from can_toolbox.canlog.workspace import (
    PlottedSignal,
    SignalGroup,
    SourceEntry,
    Workspace,
    WorkspaceError,
    load_workspace,
    save_workspace,
)


def test_round_trip_with_paths_relative_to_the_workspace(tmp_path):
    project = tmp_path / "project"
    (project / "logs").mkdir(parents=True)
    log = project / "logs" / "drive.blf"
    dbc = project / "pt.dbc"
    workspace = Workspace(
        sources=(SourceEntry(str(log)),), dbcs=((str(dbc), 0), (str(project / "body.dbc"), 2)), filter="100-1FF engine",
        channel=2, direction="tx", errors=False, mode="chronological", time="absolute",
        signals=(PlottedSignal(SignalRef(2, 0x98FF0001, "Diag", "Code"), visible=False, color=3),),
        groups=(SignalGroup("Powertrain", (PlottedSignal(SignalRef(1, 0x100, "Engine", "Rpm"), color=0),),
                            expanded=False),),
        cursors=(1.25, 3.5), measure=True, plot_mode=True,
    )
    path = save_workspace(project / "drive.cantoolbox.json", workspace)
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["measurement"]["sources"][0]["path"] == "logs/drive.blf"
    assert raw["dbcs"][0] == {"path": "pt.dbc", "channel": 0}
    assert raw["version"] == 6 and raw["trace"]["mode"] == "chronological"

    moved = tmp_path / "moved"
    project.rename(moved)
    loaded = load_workspace(moved / "drive.cantoolbox.json")
    assert loaded.sources[0].path == str((moved / "logs" / "drive.blf").resolve())
    assert loaded.dbcs[1] == (str((moved / "body.dbc").resolve()), 2)
    assert (loaded.filter, loaded.channel, loaded.direction, loaded.errors, loaded.mode, loaded.time) == (
        "100-1FF engine", 2, "tx", False, "chronological", "absolute")
    assert loaded.signals == workspace.signals and loaded.groups == workspace.groups
    assert loaded.cursors == (1.25, 3.5) and loaded.measure and loaded.plot_mode


@pytest.mark.parametrize(("content", "message"), [
    ("not json", "Cannot read"),
    ('{"format": "other"}', "not a CAN Toolbox workspace"),
    ('{"format": "can-toolbox-workspace", "version": 99}', "newer"),
    ('{"format": "can-toolbox-workspace", "version": 1, "graph": {"signals": [{"channel": 1}]}}', "invalid entry"),
])
def test_rejects_bad_files(tmp_path, content, message):
    path = tmp_path / "bad.cantoolbox.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(WorkspaceError, match=message):
        load_workspace(path)


def test_version_1_signals_load_as_visible_root_entries(tmp_path):
    """A workspace saved before groups existed still opens, with everything shown."""
    path = tmp_path / "old.cantoolbox.json"
    path.write_text(json.dumps({
        "format": "can-toolbox-workspace",
        "version": 1,
        "log": "drive.blf",
        "dbcs": [{"path": "pt.dbc", "channel": 0}],
        "trace": {"filter": "engine"},
        "graph": {
            "signals": [{"channel": 1, "id": 256, "message": "Engine", "signal": "Rpm"}],
            "cursors": [0.5, 1.5],
            "measure": True,
        },
    }), encoding="utf-8")
    loaded = load_workspace(path)
    assert loaded.groups == ()
    assert loaded.signals == (PlottedSignal(SignalRef(1, 256, "Engine", "Rpm"), visible=True, color=None),)
    assert loaded.cursors == (0.5, 1.5) and loaded.measure and not loaded.plot_mode


def _write(path, version, trace):
    path.write_text(json.dumps({"format": "can-toolbox-workspace", "version": version, "logs": ["a.blf"],
                                "trace": trace}), encoding="utf-8")
    return path


def test_the_trace_mode_defaults_to_fixed_position(tmp_path):
    assert Workspace().mode == "fixed"
    # A file from 2.4 (version 3) has no mode, and neither has an empty trace section.
    assert load_workspace(_write(tmp_path / "v3.cantoolbox.json", 3, {"time": "absolute"})).mode == "fixed"
    assert load_workspace(_write(tmp_path / "empty.cantoolbox.json", 4, {})).mode == "fixed"


@pytest.mark.parametrize("version", [1, 2, 3, 4])
def test_a_stored_trace_mode_opens_as_it_was_saved(tmp_path, version):
    """Files from 2.3 and older (version 1 to 3) stored the mode; it opens again as saved."""
    path = _write(tmp_path / "old.cantoolbox.json", version, {"mode": "chronological", "time": "absolute"})
    loaded = load_workspace(path)
    assert loaded.mode == "chronological" and loaded.time == "absolute"
    assert load_workspace(_write(path, version, {"mode": "fixed"})).mode == "fixed"


def test_an_unknown_trace_mode_opens_in_fixed_position(tmp_path):
    assert load_workspace(_write(tmp_path / "odd.cantoolbox.json", 4, {"mode": "sideways"})).mode == "fixed"


def test_a_saved_mode_survives_a_round_trip(tmp_path):
    for mode in ("chronological", "fixed"):
        path = save_workspace(tmp_path / f"{mode}.cantoolbox.json", Workspace(sources=(SourceEntry("a.blf"),), mode=mode))
        assert load_workspace(path).mode == mode


def test_the_order_of_the_groups_survives_a_round_trip(tmp_path):
    names = ("Chassis", "Powertrain", "Body")
    workspace = Workspace(
        dbcs=(), groups=tuple(
            SignalGroup(name, (PlottedSignal(SignalRef(1, 0x100 + index, "Msg", "Sig"), color=index),))
            for index, name in enumerate(names)),
    )
    path = save_workspace(tmp_path / "order.cantoolbox.json", workspace)
    assert tuple(group.name for group in load_workspace(path).groups) == names


def test_the_trace_display_survives_a_round_trip(tmp_path):
    from can_toolbox.canlog.workspace import TraceDisplay

    display = TraceDisplay(id_hex=False, data_hex=False, symbolic=False)
    path = save_workspace(tmp_path / "display.cantoolbox.json", Workspace(sources=(SourceEntry("a.blf"),), display=display))
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["version"] == 6 and raw["trace"]["display"] == {"id": "dec", "data": "dec", "values": "numeric"}
    assert load_workspace(path).display == display


def test_a_workspace_from_before_the_display_options_opens_the_way_the_trace_always_looked(tmp_path):
    from can_toolbox.canlog.workspace import TraceDisplay

    path = _write(tmp_path / "old.cantoolbox.json", 4, {"mode": "fixed"})
    assert load_workspace(path).display == TraceDisplay()
    odd = _write(tmp_path / "odd.cantoolbox.json", 5, {"display": {"id": "octal", "values": 3}})
    assert load_workspace(odd).display == TraceDisplay()  # anything unknown means the default


def test_the_filter_regex_flag_round_trips_and_defaults_to_plain_text(tmp_path):
    path = tmp_path / "w.cantoolbox.json"
    save_workspace(path, Workspace(filter="^Engine", filter_regex=True))
    assert load_workspace(path).filter_regex is True
    save_workspace(path, Workspace(filter="100-1FF"))
    assert load_workspace(path).filter_regex is False
    data = json.loads(path.read_text(encoding="utf-8"))
    del data["trace"]["filter_regex"]
    path.write_text(json.dumps(data), encoding="utf-8")
    assert load_workspace(path).filter_regex is False


def test_a_display_block_that_is_not_an_object_is_a_workspace_error(tmp_path):
    path = tmp_path / "w.cantoolbox.json"
    save_workspace(path, Workspace())
    data = json.loads(path.read_text(encoding="utf-8"))
    data["trace"]["display"] = "hex"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(WorkspaceError):
        load_workspace(path)


def _v6(path, measurement):
    path.write_text(json.dumps({"format": "can-toolbox-workspace", "version": 6, "measurement": measurement}),
                    encoding="utf-8")
    return path


def test_a_measurement_round_trips(tmp_path):
    workspace = Workspace(
        sources=(
            SourceEntry(str(tmp_path / "a.blf"), True, 0, None, (1, 3)),
            SourceEntry(str(tmp_path / "b.blf"), False, -2_500_000_000, "Car A", None),
        ),
        merge_mode="timestamp_only",
        mapping_sets=(ChannelMapSet("Car A", (ChannelPair(1, 3), ChannelPair(2, 4))),),
    )
    path = save_workspace(tmp_path / "m.cantoolbox.json", workspace)
    block = json.loads(path.read_text(encoding="utf-8"))["measurement"]
    assert block["merge_mode"] == "timestamp_only" and block["sources"][1]["offset_ns"] == -2_500_000_000
    assert block["mapping_sets"][0]["pairs"][0] == {"bus": "CAN", "source": 1, "destination": 3}
    loaded = load_workspace(path)
    assert loaded.sources == tuple(
        SourceEntry(str((tmp_path / name).resolve()), enabled, offset, mapping, channels)
        for name, enabled, offset, mapping, channels in (
            ("a.blf", True, 0, None, (1, 3)), ("b.blf", False, -2_500_000_000, "Car A", None)))
    assert loaded.merge_mode == "timestamp_only" and loaded.mapping_sets == workspace.mapping_sets
    assert loaded.notes == ()


def test_an_older_workspace_becomes_a_measurement_with_its_active_log_enabled(tmp_path):
    path = tmp_path / "old.cantoolbox.json"
    path.write_text(json.dumps({
        "format": "can-toolbox-workspace", "version": 5, "log": "a.blf", "logs": ["a.blf", "b.blf", "c.blf"],
        "active": 1, "channels": [{"log": "c.blf", "channels": [2, 1]}],
    }), encoding="utf-8")
    loaded = load_workspace(path)
    assert [(Path(s.path).name, s.enabled, s.channels, s.offset_ns, s.mapping) for s in loaded.sources] == [
        ("a.blf", False, None, 0, None), ("b.blf", True, None, 0, None), ("c.blf", False, (1, 2), 0, None)]
    assert loaded.merge_mode == "date_time" and loaded.mapping_sets == ()


def test_a_source_naming_a_missing_mapping_set_opens_without_mapping_and_says_so(tmp_path):
    path = _v6(tmp_path / "w.cantoolbox.json", {
        "sources": [{"path": "a.blf", "mapping": "Gone"}, {"path": "b.blf", "mapping": "Here"}],
        "mapping_sets": [{"name": "Here", "pairs": [{"source": 1, "destination": 2}]}],
    })
    loaded = load_workspace(path)
    assert [source.mapping for source in loaded.sources] == [None, "Here"]
    assert len(loaded.notes) == 1 and "a.blf" in loaded.notes[0] and "'Gone'" in loaded.notes[0]


@pytest.mark.parametrize("measurement", [
    {"merge_mode": "sideways", "sources": []},
    {"sources": [{"path": "a.blf"}, {"path": "a.blf"}]},
    {"sources": [{}]},
    {"mapping_sets": [{"name": "", "pairs": []}]},
    {"mapping_sets": [{"name": "A", "pairs": []}, {"name": "a", "pairs": []}]},
    {"mapping_sets": [{"name": "A", "pairs": [{"source": 1, "destination": 300}]}]},
    {"mapping_sets": [{"name": "A", "pairs": [{"source": 1, "destination": 2}, {"source": 1, "destination": 3}]}]},
])
def test_a_measurement_that_cannot_be_used_is_rejected(tmp_path, measurement):
    with pytest.raises(WorkspaceError, match="invalid entry"):
        load_workspace(_v6(tmp_path / "bad.cantoolbox.json", measurement))


def test_a_newer_file_is_refused(tmp_path):
    path = tmp_path / "future.cantoolbox.json"
    path.write_text('{"format": "can-toolbox-workspace", "version": 7}', encoding="utf-8")
    with pytest.raises(WorkspaceError, match="newer"):
        load_workspace(path)


def test_the_merge_modes_match_the_engine():
    from can_toolbox.canlog.measurement import MergeMode
    from can_toolbox.canlog.workspace import MERGE_MODES

    assert MERGE_MODES == tuple(mode.value for mode in MergeMode)


def test_an_offset_the_time_axis_cannot_hold_is_refused(tmp_path):
    from can_toolbox.canlog.workspace import WorkspaceError, load_workspace, save_workspace

    path = save_workspace(tmp_path / "far.cantoolbox.json", Workspace(sources=(SourceEntry("a.blf", True, 10**19),)))
    with pytest.raises(WorkspaceError, match="offset"):
        load_workspace(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["measurement"]["sources"][0]["offset_ns"] = "soon"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(WorkspaceError, match="not a number"):
        load_workspace(path)
