"""Workspace files: round trip, portable paths and rejection of foreign or newer files."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from can_toolbox.canlog.events import EventKey
from can_toolbox.canlog.markers import Marker, MarkerOrigin, MarkerSet
from can_toolbox.canlog.refs import SignalRef
from can_toolbox.canlog.workspace import (
    GraphicsPage,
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
        graphics=(GraphicsPage(
            signals=(PlottedSignal(SignalRef(2, 0x98FF0001, "Diag", "Code"), visible=False, color=3),),
            groups=(SignalGroup("Powertrain", (PlottedSignal(SignalRef(1, 0x100, "Engine", "Rpm"), color=0),),
                                expanded=False),),
            plot_mode=True),),
        cursors=(1.25, 3.5), measure=True,
    )
    path = save_workspace(project / "drive.cantoolbox.json", workspace)
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["measurement"]["sources"][0]["path"] == "logs/drive.blf"
    assert raw["dbcs"][0] == {"path": "pt.dbc", "channel": 0}
    assert raw["version"] == 9 and raw["trace"]["mode"] == "chronological"

    moved = tmp_path / "moved"
    project.rename(moved)
    loaded = load_workspace(moved / "drive.cantoolbox.json")
    assert loaded.sources[0].path == str((moved / "logs" / "drive.blf").resolve())
    assert loaded.dbcs[1] == (str((moved / "body.dbc").resolve()), 2)
    assert (loaded.filter, loaded.channel, loaded.direction, loaded.errors, loaded.mode, loaded.time) == (
        "100-1FF engine", 2, "tx", False, "chronological", "absolute")
    assert loaded.graphics == workspace.graphics
    assert loaded.cursors == (1.25, 3.5) and loaded.measure and loaded.graphics[0].plot_mode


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
    page = loaded.graphics[0]
    assert len(loaded.graphics) == 1 and loaded.active_graphics == 0 and page.name == ""
    assert page.groups == ()
    assert page.signals == (PlottedSignal(SignalRef(1, 256, "Engine", "Rpm"), visible=True, color=None),)
    assert loaded.cursors == (0.5, 1.5) and loaded.measure and not page.plot_mode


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
        dbcs=(), graphics=(GraphicsPage(groups=tuple(
            SignalGroup(name, (PlottedSignal(SignalRef(1, 0x100 + index, "Msg", "Sig"), color=index),))
            for index, name in enumerate(names))),),
    )
    path = save_workspace(tmp_path / "order.cantoolbox.json", workspace)
    assert tuple(group.name for group in load_workspace(path).graphics[0].groups) == names


def test_the_trace_display_survives_a_round_trip(tmp_path):
    from can_toolbox.canlog.workspace import TraceDisplay

    display = TraceDisplay(id_hex=False, data_hex=False, symbolic=False)
    path = save_workspace(tmp_path / "display.cantoolbox.json", Workspace(sources=(SourceEntry("a.blf"),), display=display))
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["version"] == 9 and raw["trace"]["display"] == {"id": "dec", "data": "dec", "values": "numeric"}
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


def test_the_signal_condition_round_trips_and_defaults_to_none(tmp_path):
    path = tmp_path / "w.cantoolbox.json"
    save_workspace(path, Workspace(condition='Rpm > 1000 and Gear == "Drive"'))
    assert load_workspace(path).condition == 'Rpm > 1000 and Gear == "Drive"'
    data = json.loads(path.read_text(encoding="utf-8"))
    del data["trace"]["condition"]
    path.write_text(json.dumps(data), encoding="utf-8")
    assert load_workspace(path).condition == ""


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
            SourceEntry(str(tmp_path / "a.blf"), True, 0),
            SourceEntry(str(tmp_path / "b.blf"), False, -2_500_000_000),
        ),
        merge_mode="timestamp_only",
    )
    path = save_workspace(tmp_path / "m.cantoolbox.json", workspace)
    block = json.loads(path.read_text(encoding="utf-8"))["measurement"]
    assert block["merge_mode"] == "timestamp_only" and block["sources"][1]["offset_ns"] == -2_500_000_000
    assert "mapping_sets" not in block and all("mapping" not in source for source in block["sources"])
    loaded = load_workspace(path)
    assert loaded.sources == tuple(
        SourceEntry(str((tmp_path / name).resolve()), enabled, offset)
        for name, enabled, offset in (("a.blf", True, 0), ("b.blf", False, -2_500_000_000)))
    assert loaded.merge_mode == "timestamp_only"
    assert loaded.notes == () and loaded.legacy_channels == ()
    assert all("channels" not in source for source in block["sources"])


def test_a_version_6_channel_choice_is_reported_and_ignored(tmp_path):
    path = _v6(tmp_path / "w.cantoolbox.json", {
        "sources": [{"path": "a.blf", "channels": [3, 1]}, {"path": "b.blf", "channels": None}, {"path": "c.blf"}],
    })
    loaded = load_workspace(path)
    assert loaded.sources == tuple(SourceEntry(str((tmp_path / name).resolve())) for name in ("a.blf", "b.blf", "c.blf"))
    assert loaded.legacy_channels == ((str((tmp_path / "a.blf").resolve()), (1, 3)),)
    assert len(loaded.notes) == 1
    assert loaded.notes[0] == ("a.blf: the channel choice of an older version (CAN 1, 3) is ignored; "
                               "every channel is loaded")
    # Written back as loaded, the file keeps what it had; a workspace built without it (the window's) has no key.
    saved = save_workspace(tmp_path / "again.cantoolbox.json", loaded)
    stored = json.loads(saved.read_text(encoding="utf-8"))["measurement"]["sources"]
    assert [source.get("channels") for source in stored] == [[1, 3], None, None]
    cleared = save_workspace(tmp_path / "cleared.cantoolbox.json", replace(loaded, legacy_channels=()))
    stored = json.loads(cleared.read_text(encoding="utf-8"))["measurement"]["sources"]
    assert all("channels" not in source for source in stored)


def test_an_older_workspace_becomes_a_measurement_with_its_active_log_enabled(tmp_path):
    path = tmp_path / "old.cantoolbox.json"
    path.write_text(json.dumps({
        "format": "can-toolbox-workspace", "version": 5, "log": "a.blf", "logs": ["a.blf", "b.blf", "c.blf"],
        "active": 1, "channels": [{"log": "c.blf", "channels": [2, 1]}],
    }), encoding="utf-8")
    loaded = load_workspace(path)
    assert [(Path(s.path).name, s.enabled, s.offset_ns) for s in loaded.sources] == [
        ("a.blf", False, 0), ("b.blf", True, 0), ("c.blf", False, 0)]
    assert loaded.legacy_channels == ((loaded.sources[2].path, (1, 2)),)
    assert len(loaded.notes) == 1 and loaded.notes[0].startswith("c.blf:") and "(CAN 1, 2)" in loaded.notes[0]
    assert loaded.merge_mode == "date_time"


@pytest.mark.parametrize("measurement", [
    {"sources": [{"path": "a.blf", "mapping": "Gone"}, {"path": "b.blf", "mapping": "Here"}],
     "mapping_sets": [{"name": "Here", "pairs": [{"source": 1, "destination": 2}]}]},
    {"sources": [{"path": "a.blf"}], "mapping_sets": [{"name": "", "pairs": [{"source": 1, "destination": 300}]}]},
    {"sources": [{"path": "a.blf", "mapping": "Car A"}]},
])
def test_a_channel_mapping_of_an_older_version_is_reported_once_and_dropped(tmp_path, measurement):
    path = _v6(tmp_path / "w.cantoolbox.json", measurement)
    loaded = load_workspace(path)
    assert [Path(source.path).name for source in loaded.sources] == [item["path"] for item in measurement["sources"]]
    assert loaded.notes == ("The channel mapping of an older version is ignored; logs open with the channels "
                            "they were logged on",)
    block = json.loads(save_workspace(tmp_path / "again.cantoolbox.json", loaded).read_text(encoding="utf-8"))
    assert "mapping_sets" not in block["measurement"]
    assert all("mapping" not in source for source in block["measurement"]["sources"])


def test_a_workspace_without_mapping_has_no_note(tmp_path):
    loaded = load_workspace(_v6(tmp_path / "w.cantoolbox.json", {"sources": [{"path": "a.blf", "mapping": None}],
                                                                  "mapping_sets": []}))
    assert loaded.notes == ()


@pytest.mark.parametrize("measurement", [
    {"merge_mode": "sideways", "sources": []},
    {"sources": [{"path": "a.blf"}, {"path": "a.blf"}]},
    {"sources": [{}]},
])
def test_a_measurement_that_cannot_be_used_is_rejected(tmp_path, measurement):
    with pytest.raises(WorkspaceError, match="invalid entry"):
        load_workspace(_v6(tmp_path / "bad.cantoolbox.json", measurement))


@pytest.mark.parametrize("version", ["abc", None, [7], -1, True, {"major": 9}])
def test_a_version_that_is_not_a_number_is_a_workspace_error(tmp_path, version):
    path = tmp_path / "damaged.cantoolbox.json"
    path.write_text(json.dumps({"format": "can-toolbox-workspace", "version": version}), encoding="utf-8")
    with pytest.raises(WorkspaceError, match="invalid version"):
        load_workspace(path)


def test_a_newer_file_is_refused(tmp_path):
    path = tmp_path / "future.cantoolbox.json"
    path.write_text('{"format": "can-toolbox-workspace", "version": 10}', encoding="utf-8")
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


def test_user_markers_round_trip_and_log_markers_are_not_saved(tmp_path):
    markers = MarkerSet((
        Marker(1, 1_500_000_000, "Gear change", "#112233", "line one\nline two", "Shift"),
        Marker(2, 2_000_000_000, "Hidden", locked=True, visible=False),
        Marker(3, 10, "From log", origin=MarkerOrigin.LOG, locked=True),
    ), 1_700_000_000.0)
    path = save_workspace(tmp_path / "m.cantoolbox.json", Workspace(markers=markers))
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["markers"]["start_time"] == 1_700_000_000.0
    assert [item["name"] for item in raw["markers"]["items"]] == ["Gear change", "Hidden"]
    loaded = load_workspace(path).markers
    assert loaded.start_time == 1_700_000_000.0
    assert [m.id for m in loaded.markers] == [1, 2]
    assert loaded.get(1).comment == "line one\nline two" and loaded.get(1).color == "#112233"
    assert loaded.get(2).locked and not loaded.get(2).visible
    assert loaded == MarkerSet(markers.user(), 1_700_000_000.0)


def test_a_version_6_file_has_no_markers(tmp_path):
    path = _v6(tmp_path / "old.cantoolbox.json", {})
    assert load_workspace(path).markers == MarkerSet()


@pytest.mark.parametrize("block", [
    {"items": [{"time_ns": 1.5, "name": "x"}]},
    {"items": [{"time_ns": True, "name": "x"}]},
    {"items": [{"time_ns": "5", "name": "x"}]},
    {"items": [{"time_ns": 5, "name": "x", "color": "red"}]},
    {"items": [{"name": "x"}]},
    {"items": "nope"},
    {"start_time": -1.0, "items": []},
    {"start_time": "now", "items": []},
    {"start_time": float("inf"), "items": []},
])
def test_markers_that_cannot_be_read_are_rejected(tmp_path, block):
    path = tmp_path / "bad.cantoolbox.json"
    text = json.dumps({"format": "can-toolbox-workspace", "version": 7, "markers": block})
    path.write_text(text, encoding="utf-8")
    with pytest.raises(WorkspaceError, match="invalid entry"):
        load_workspace(path)


def test_too_many_markers_are_rejected(tmp_path, monkeypatch):
    from can_toolbox.canlog import markers as markers_module
    from can_toolbox.canlog import workspace as workspace_module

    monkeypatch.setattr(markers_module, "MAX_MARKERS", 2)
    monkeypatch.setattr(workspace_module, "MAX_MARKERS", 2)
    block = {"items": [{"time_ns": i, "name": str(i)} for i in range(3)]}
    path = tmp_path / "many.cantoolbox.json"
    path.write_text(json.dumps({"format": "can-toolbox-workspace", "version": 7, "markers": block}), encoding="utf-8")
    with pytest.raises(WorkspaceError, match="invalid entry"):
        load_workspace(path)


def test_pinned_events_round_trip_with_portable_source_paths(tmp_path):
    log = tmp_path / "logs" / "a.blf"
    pins = (EventKey(str(log), 1, 0x100, 123), EventKey("", 2, -1, 456), EventKey(str(log), 1, 0x80000200, 789))
    path = save_workspace(tmp_path / "p.cantoolbox.json", Workspace(pins=pins))
    raw = json.loads(path.read_text(encoding="utf-8"))["trace"]["pins"]
    assert raw[0] == {"source": "logs/a.blf", "channel": 1, "key": 256, "time_ns": 123} and raw[1]["source"] == ""
    assert load_workspace(path).pins == tuple(
        EventKey(str(log.resolve()) if pin.source else "", pin.channel, pin.key, pin.time_ns) for pin in pins)


def test_a_file_without_pins_has_none(tmp_path):
    assert load_workspace(_v6(tmp_path / "old.cantoolbox.json", {})).pins == ()


@pytest.mark.parametrize("pins", [
    "nope", [5], [{"channel": 1, "key": 2}], [{"channel": 1.5, "key": 2, "time_ns": 3}],
    [{"channel": True, "key": 2, "time_ns": 3}], [{"channel": 1, "key": "2", "time_ns": 3}],
])
def test_pins_that_cannot_be_read_are_rejected(tmp_path, pins):
    path = tmp_path / "bad.cantoolbox.json"
    path.write_text(json.dumps({"format": "can-toolbox-workspace", "version": 7, "trace": {"pins": pins}}),
                    encoding="utf-8")
    with pytest.raises(WorkspaceError, match="invalid entry"):
        load_workspace(path)


def test_too_many_pins_are_rejected(tmp_path, monkeypatch):
    from can_toolbox.canlog import workspace as workspace_module

    monkeypatch.setattr(workspace_module, "MAX_PINS", 2)
    pins = [{"channel": 1, "key": 1, "time_ns": n} for n in range(3)]
    path = tmp_path / "many.cantoolbox.json"
    path.write_text(json.dumps({"format": "can-toolbox-workspace", "version": 7, "trace": {"pins": pins}}),
                    encoding="utf-8")
    with pytest.raises(WorkspaceError, match="invalid entry"):
        load_workspace(path)


def test_the_reference_round_trips_and_may_be_absent(tmp_path):
    reference = EventKey(str(tmp_path / "a.blf"), 1, 0x100, 42)
    path = save_workspace(tmp_path / "r.cantoolbox.json", Workspace(reference=reference, time="reference"))
    raw = json.loads(path.read_text(encoding="utf-8"))["trace"]
    assert raw["time"] == "reference" and raw["reference"]["source"] == "a.blf"
    loaded = load_workspace(path)
    assert loaded.reference == EventKey(str((tmp_path / "a.blf").resolve()), 1, 0x100, 42) and loaded.time == "reference"
    bare = save_workspace(tmp_path / "n.cantoolbox.json", Workspace())
    assert json.loads(bare.read_text(encoding="utf-8"))["trace"]["reference"] is None
    assert load_workspace(bare).reference is None
    assert load_workspace(_v6(tmp_path / "old.cantoolbox.json", {})).reference is None



def test_group_layouts_and_y_ranges_round_trip_and_older_files_get_the_defaults(tmp_path):
    from can_toolbox.canlog.refs import SignalRef
    from can_toolbox.canlog.workspace import (
        LAYOUT_ONE_LANE,
        LAYOUT_SEPARATE,
        PlottedSignal,
        SignalGroup,
        YRange,
    )

    ref = SignalRef(1, 0x100, "Engine", "Rpm")
    path = tmp_path / "w.cantoolbox.json"
    stored = Workspace(
        graphics=(GraphicsPage(
            groups=(SignalGroup("Engine", (PlottedSignal(ref, True, 2, YRange("fixed", 0.0, 8000.0)),), True,
                                LAYOUT_ONE_LANE, YRange("auto", -5.0, 5.0)),),
            signals=(PlottedSignal(ref),)),),
    )
    save_workspace(path, stored)
    loaded = load_workspace(path)
    assert loaded.graphics == stored.graphics
    data = json.loads(path.read_text(encoding="utf-8"))
    group = data["graph"]["pages"][0]["groups"][0]
    assert group["layout"] == "one_lane"
    assert group["y_range"] == {"mode": "auto", "low": -5.0, "high": 5.0}
    # A file without the new keys (format 6 and older) opens with separate lanes and automatic ranges.
    del group["layout"], group["y_range"], group["signals"][0]["y_range"]
    path.write_text(json.dumps(data), encoding="utf-8")
    older = load_workspace(path).graphics[0].groups[0]
    assert older.layout == LAYOUT_SEPARATE and older.y_range == YRange() and older.signals[0].y_range == YRange()


def test_a_bad_layout_or_y_range_is_a_workspace_error(tmp_path):
    from can_toolbox.canlog.refs import SignalRef
    from can_toolbox.canlog.workspace import PlottedSignal, SignalGroup

    path = tmp_path / "w.cantoolbox.json"
    save_workspace(path, Workspace(graphics=(GraphicsPage(groups=(SignalGroup("G", (PlottedSignal(SignalRef(1, 1, "M", "S")),)),)),)))
    good = json.loads(path.read_text(encoding="utf-8"))
    for change in (
        lambda g: g.update(layout="stacked"),
        lambda g: g.update(y_range={"mode": "fixed", "low": None, "high": None}),
        lambda g: g.update(y_range={"mode": "fixed", "low": 5, "high": 1}),
        lambda g: g.update(y_range={"mode": "auto", "low": 1}),
        lambda g: g.update(y_range={"mode": "sideways"}),
        lambda g: g["signals"][0].update(y_range={"mode": "fixed", "low": 0, "high": float("inf")}),
    ):
        data = json.loads(json.dumps(good))
        change(data["graph"]["pages"][0]["groups"][0])
        path.write_text(json.dumps(data), encoding="utf-8")
        with pytest.raises(WorkspaceError):
            load_workspace(path)


def test_y_range_validates_itself():
    from can_toolbox.canlog.workspace import YRange

    assert YRange().mode == "auto" and not YRange().stored and YRange("fixed", 1, 2).stored
    for args in (("fixed",), ("fixed", 1.0), ("auto", 2.0, 1.0), ("auto", None, 1.0), ("off",),
                 ("fixed", float("nan"), 1.0)):
        with pytest.raises(ValueError):
            YRange(*args)


def test_a_y_range_that_is_not_an_object_is_a_workspace_error(tmp_path):
    from can_toolbox.canlog.refs import SignalRef
    from can_toolbox.canlog.workspace import PlottedSignal

    path = tmp_path / "w.cantoolbox.json"
    save_workspace(path, Workspace(graphics=(GraphicsPage(signals=(PlottedSignal(SignalRef(1, 1, "M", "S")),)),)))
    data = json.loads(path.read_text(encoding="utf-8"))
    data["graph"]["pages"][0]["signals"][0]["y_range"] = "auto"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(WorkspaceError):
        load_workspace(path)


def test_bitrates_round_trip_and_bad_ones_are_workspace_errors(tmp_path):
    from can_toolbox.canlog.bitrate import Bitrate

    path = tmp_path / "w.cantoolbox.json"
    stored = Workspace(bitrates=((1, Bitrate(500_000, 2_000_000)), (2, Bitrate(250_000))))
    save_workspace(path, stored)
    assert load_workspace(path).bitrates == stored.bitrates
    good = json.loads(path.read_text(encoding="utf-8"))
    assert good["measurement"]["bitrates"][1] == {"channel": 2, "nominal": 250000, "data": None}
    del good["measurement"]["bitrates"]
    path.write_text(json.dumps(good), encoding="utf-8")
    assert load_workspace(path).bitrates == ()  # a file without the key has none
    for bad in (
        [{"channel": 1, "nominal": 500000}, {"channel": 1, "nominal": 250000}],
        [{"channel": 1, "nominal": 500}],
        [{"channel": 1, "nominal": 500000, "data": 250000}],
        [{"channel": 1, "nominal": "500000"}],
        [{"channel": -1, "nominal": 500000}],
        [{"nominal": 500000}],
        [5],
        "fast",
    ):
        good["measurement"]["bitrates"] = bad
        path.write_text(json.dumps(good), encoding="utf-8")
        with pytest.raises(WorkspaceError):
            load_workspace(path)


def test_several_graphics_pages_round_trip(tmp_path):
    ref = SignalRef(1, 0x100, "Engine", "Rpm")
    pages = (
        GraphicsPage("", (PlottedSignal(ref),)),
        GraphicsPage("Chassis", groups=(SignalGroup("G", (PlottedSignal(ref, True, 1),), True, "one_lane"),)),
        GraphicsPage("Plot", plot_mode=True),
    )
    path = save_workspace(tmp_path / "w.cantoolbox.json", Workspace(graphics=pages, active_graphics=2))
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["graph"]["active"] == 2 and len(data["graph"]["pages"]) == 3
    assert not {"groups", "signals", "plot_mode"} & set(data["graph"])
    loaded = load_workspace(path)
    assert loaded.graphics == pages and loaded.active_graphics == 2


@pytest.mark.parametrize("graph", [
    {"pages": []},
    {"pages": [{}], "active": 5},
    {"pages": [{}], "active": -1},
    {"pages": ["x"]},
    {"pages": {}},
])
def test_a_bad_graphics_page_list_is_a_workspace_error(tmp_path, graph):
    path = tmp_path / "bad.cantoolbox.json"
    path.write_text(json.dumps({"format": "can-toolbox-workspace", "version": 8, "graph": graph}), encoding="utf-8")
    with pytest.raises(WorkspaceError):
        load_workspace(path)


def test_a_flat_graph_of_format_7_opens_as_one_page(tmp_path):
    path = tmp_path / "old.cantoolbox.json"
    path.write_text(json.dumps({
        "format": "can-toolbox-workspace", "version": 7,
        "graph": {"signals": [{"channel": 1, "id": 256, "message": "Engine", "signal": "Rpm"}], "plot_mode": True},
    }), encoding="utf-8")
    loaded = load_workspace(path)
    assert len(loaded.graphics) == 1 and loaded.graphics[0].plot_mode and len(loaded.graphics[0].signals) == 1


def test_the_definitions_file_and_its_switch_are_stored_beside_the_workspace(tmp_path):
    target = tmp_path / "project" / "run.cantoolbox.json"
    target.parent.mkdir()
    definitions = tmp_path / "project" / "signals.csv"
    save_workspace(target, Workspace(export_definitions=str(definitions), export_use_definitions=False))
    raw = json.loads(target.read_text(encoding="utf-8"))
    assert raw["version"] == 9 and raw["export"] == {"definitions": "signals.csv", "use_definitions": False}
    loaded = load_workspace(target)
    assert loaded.export_definitions == str(definitions) and loaded.export_use_definitions is False
    save_workspace(target, Workspace())
    assert "export" not in json.loads(target.read_text(encoding="utf-8"))
    loaded = load_workspace(target)
    assert loaded.export_definitions is None and loaded.export_use_definitions is None


@pytest.mark.parametrize("block", [3, {"definitions": 3}, {"use_definitions": "no"}])
def test_a_wrong_export_block_is_refused(tmp_path, block):
    target = tmp_path / "run.cantoolbox.json"
    target.write_text(json.dumps({"format": "can-toolbox-workspace", "version": 9,
                                  "measurement": {"sources": []}, "export": block}), encoding="utf-8")
    with pytest.raises(WorkspaceError, match="invalid entry"):
        load_workspace(target)
