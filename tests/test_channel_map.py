"""Channel mapping sets and what they do to a log: shown, decoded, counted and exported on the new channels."""

from __future__ import annotations

import json

import numpy as np
import pytest

from can_toolbox.canlog.channel_map import (
    ChannelMapError,
    ChannelMapSet,
    ChannelPair,
    parse_pairs,
    validate_sets,
)
from can_toolbox.canlog.measurement import Measurement, Source
from can_toolbox.canlog.refs import SignalRef
from can_toolbox.canlog.signals import SignalSource
from can_toolbox.canlog.view import LogView
from tests.golden_support import write_dbcs
from tests.test_measurement import EPOCH, _log, _message


def _pairs(*numbers):
    return tuple(ChannelPair(source, destination) for source, destination in numbers)


@pytest.mark.parametrize(("text", "expected"), [
    ("", ()), ("1=2", ((1, 2),)), ("1->2; 2 > 1", ((1, 2), (2, 1))), ("3→4", ((3, 4),)),
])
def test_pairs_are_parsed_from_text(text, expected):
    assert tuple((pair.source, pair.destination) for pair in parse_pairs(text)) == expected


@pytest.mark.parametrize("text", ["1", "a=2", "0=1", "1=2,1=3", "1=300"])
def test_text_that_is_not_a_mapping_is_rejected(text):
    with pytest.raises(ValueError):
        parse_pairs(text)


def test_validation_names_what_is_wrong():
    ChannelMapSet("ok", _pairs((1, 3), (3, 1))).validate()
    for mapping, message in [
        (ChannelMapSet(" ", ()), "needs a name"),
        (ChannelMapSet("a", _pairs((0, 1))), "1-255"),
        (ChannelMapSet("a", _pairs((1, 256))), "1-255"),
        (ChannelMapSet("a", _pairs((1, 2), (1, 3))), "mapped twice"),
        (ChannelMapSet("a", (ChannelPair(1, 2, "LIN"),)), "CAN bus"),
    ]:
        with pytest.raises(ChannelMapError, match=message):
            mapping.validate()
    with pytest.raises(ChannelMapError, match="Two channel mappings"):
        validate_sets([ChannelMapSet("Car"), ChannelMapSet("car")])


def test_channels_that_land_together_are_reported():
    mapping = ChannelMapSet("m", _pairs((1, 2)))
    # Logged channel 2 is not listed, so it keeps its number and meets the frames moved from 1.
    assert mapping.merges([1, 2, 3]) == {2: (1, 2)}
    assert mapping.merge_warnings([1, 2, 3]) == ("CAN 1 and CAN 2 are both shown as CAN 2",)
    assert mapping.merges([1, 3]) == {} and mapping.merge_warnings([1]) == ()
    assert ChannelMapSet("n", _pairs((1, 4), (2, 4), (3, 4))).merge_warnings([1, 2, 3]) == (
        "CAN 1, CAN 2 and CAN 3 are all shown as CAN 4",)
    assert ChannelMapSet("z").merges([0, 0, 1]) == {}  # channel 0 is no bus


def _two_bus_log():
    messages = [_message(EPOCH + 0.01 * index, 0x100 + index % 2, channel=index % 2) for index in range(20)]
    return _log("two.blf", messages, EPOCH)


def test_a_source_reports_the_merges_of_its_loaded_channels_and_a_build_carries_them():
    log = _two_bus_log()
    source = Source(log, channel_map=ChannelMapSet("m", _pairs((1, 2))))
    assert source.channel_merges() == {2: (1, 2)}
    assert Measurement((source,)).build().warnings == ("CAN 1 and CAN 2 are both shown as CAN 2",)
    other = _two_bus_log()
    merged = Measurement((source, Source(other)), ).build()
    assert merged.warnings == ("two.blf: CAN 1 and CAN 2 are both shown as CAN 2",)
    assert Source(log).merge_warnings() == () and Source(log).channel_merges() == {}


def test_everything_downstream_sees_the_destination_channel(tmp_path):
    from can_toolbox.canlog.database import DbcAssignment, LogDatabase

    powertrain, _ = write_dbcs(tmp_path)
    messages = [_message(EPOCH + 0.1 * index, 0x100, channel=0, data=bytes([0x40 + index, 0x1F, 1, 0, 0, 0, 0, 0]))
                for index in range(10)]
    log = _log("one.blf", messages, EPOCH)
    plain = LogView(log, LogDatabase.load([DbcAssignment(powertrain, 1)]))
    plain_series = SignalSource(plain).series(SignalRef(1, 0x100, "Engine", "Rpm"))

    mapped = Measurement((Source(log, channel_map=ChannelMapSet("to3", _pairs((1, 3)))),)).build()
    assert mapped.frames.channel.tolist() == [3] * 10
    view = LogView(mapped, LogDatabase.load([DbcAssignment(powertrain, 3)]))
    source = SignalSource(view)
    # A DBC assigned to CAN 3 decodes the frames logged on CAN 1; the old channel is gone.
    assert [(entry.channel, entry.message, entry.frames) for entry in source.catalog()] == [(3, "Engine", 10)]
    series = source.series(SignalRef(3, 0x100, "Engine", "Rpm"))
    assert np.array_equal(series.values, plain_series.values) and np.array_equal(series.time, plain_series.time)
    assert not source.has_signal(SignalRef(1, 0x100, "Engine", "Rpm"))
    assert [(stat.channel, stat.count) for stat in view.statistics()] == [(3, 10)]


@pytest.mark.parametrize("fmt", ["blf", "asc", "mf4", "csv", "mat"])
def test_every_frame_format_writes_the_destination_channel(tmp_path, fmt):
    from can_toolbox.canlog import open_log
    from can_toolbox.canlog.export import ExportJob, ExportRequest, run_export

    log = _two_bus_log()
    view = LogView(Measurement((Source(log, channel_map=ChannelMapSet("m", _pairs((1, 3)))),)).build())
    job = ExportJob(request=ExportRequest(), formats=(fmt,), folder=tmp_path, base_name="out")
    assert run_export(view, job, log_callback=lambda _line: None).frames == 20
    if fmt == "mat":
        from scipy.io import loadmat

        channels = np.atleast_1d(loadmat(tmp_path / "out.mat", simplify_cells=True)["Frames"]["Channel"])
        assert set(channels.tolist()) == {1, 2}  # the MAT layout counts channels from 0
    elif fmt == "csv":
        import csv

        with open(tmp_path / "out.csv", newline="", encoding="utf-8") as stream:
            assert {row["Channel"] for row in csv.DictReader(stream)} == {"2", "3"}
    else:
        assert set(open_log(tmp_path / f"out.{fmt}").frames.channel.tolist()) == {2, 3}


def test_signal_export_decodes_with_a_dbc_scoped_to_the_destination(tmp_path, blf_runtime):
    from scipy.io import loadmat

    from can_toolbox.canlog.database import DbcAssignment, LogDatabase
    from can_toolbox.canlog.export import ExportJob, ExportRequest, run_export

    powertrain, _ = write_dbcs(tmp_path)
    messages = [_message(EPOCH + 0.1 * index, 0x100, channel=0, data=bytes([0x40, 0x1F, 1, 0, 0, 0, 0, 0]))
                for index in range(5)]
    log = _log("one.blf", messages, EPOCH)
    view = LogView(Measurement((Source(log, channel_map=ChannelMapSet("to3", _pairs((1, 3)))),)).build(),
                   LogDatabase.load([DbcAssignment(powertrain, 3)]))
    job = ExportJob(request=ExportRequest(), formats=("signals",), folder=tmp_path / "sig", base_name="cut",
                    dbc_paths=((powertrain, 3),))
    assert run_export(view, job, log_callback=lambda _line: None).frames == 5
    scenario = loadmat(tmp_path / "sig" / "cut.mat", simplify_cells=True)["Scenario"]
    assert np.atleast_1d(scenario["Engine"]["Rpm"]["Data"]).tolist() == [2000.0] * 5


def test_the_channels_to_read_come_from_the_destinations_the_user_chose():
    mapping = ChannelMapSet("m", _pairs((1, 3), (3, 1)))
    assert mapping.sources_for(frozenset({3})) == frozenset({1})
    assert mapping.sources_for(frozenset({1, 4})) == frozenset({3, 4})
    assert ChannelMapSet("none").sources_for(frozenset({2})) == frozenset({2})


def test_a_workspace_keeps_mapping_sets_and_rejects_bad_ones(tmp_path):
    from can_toolbox.canlog.workspace import SourceEntry, Workspace, WorkspaceError, load_workspace, save_workspace

    mapping = ChannelMapSet("Car A", _pairs((1, 3), (2, 4)))
    path = save_workspace(tmp_path / "w.cantoolbox.json",
                          Workspace(sources=(SourceEntry(str(tmp_path / "a.blf"), mapping="Car A"),),
                                    mapping_sets=(mapping,)))
    loaded = load_workspace(path)
    assert loaded.mapping_sets == (mapping,) and loaded.sources[0].mapping == "Car A" and loaded.notes == ()
    data = json.loads(path.read_text(encoding="utf-8"))
    data["measurement"]["mapping_sets"][0]["pairs"].append({"bus": "CAN", "source": 1, "destination": 9})
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(WorkspaceError, match="mapped twice"):
        load_workspace(path)
