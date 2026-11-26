"""Golden tests: what one open log looks like through the view, signals and export engines.

The golden files were recorded before the measurement refactor. Every builder in ``BUILDERS`` must
reproduce them exactly: the same golden file serves all of them, so a log opened through a
``Measurement`` with one source cannot differ from a log opened directly.
"""

from __future__ import annotations

import dataclasses
import hashlib

import numpy as np
import pytest

from can_toolbox.canlog.refs import SignalRef
from can_toolbox.canlog.signals import SignalSource
from can_toolbox.canlog.view import FrameFilter, FrameQuery, LogView
from tests.golden_support import (
    FIXTURES,
    check_golden,
    fingerprint,
    mat_digest,
    reread_digest,
)


def _direct(log, database):
    return LogView(log, database)


def _via_measurement(log, database):
    from can_toolbox.canlog.measurement import Measurement, Source

    built = Measurement((Source(log),)).build()
    assert built.frames is log.frames
    return LogView(built, database)


# Builders may only be ADDED, never changed or removed.
BUILDERS = {"direct": _direct}
BUILDERS["measurement"] = _via_measurement

_BUILDER = pytest.mark.parametrize("builder", sorted(BUILDERS))


def _view(builder, fixture, tmp_path):
    log, database = FIXTURES[fixture](tmp_path)
    return log, BUILDERS[builder](log, database)


@_BUILDER
@pytest.mark.parametrize("fixture", ["mixed", "small", "periodic"])
def test_view(builder, fixture, tmp_path):
    _, view = _view(builder, fixture, tmp_path)
    check_golden(f"view-{fixture}", {
        "count": len(view.frames), "start_time": view.frames.start_time, "order": view.order,
        "row_times": view.row_times, "pair_codes": view.pair_codes, "pair_values": view.pair_values,
        "origin_ns": view.origin_ns, "rows": view.rows,
    })


@_BUILDER
@pytest.mark.parametrize("fixture", ["small", "periodic"])
def test_names(builder, fixture, tmp_path):
    _, view = _view(builder, fixture, tmp_path)
    check_golden(f"names-{fixture}", [view.message_name(row) for row in range(len(view.frames))])


def _filters():
    parse = FrameQuery.parse
    return [
        FrameFilter(),
        FrameFilter(parse("100")),
        FrameFilter(parse("18FF0001x")),
        FrameFilter(parse("100-1FF")),
        FrameFilter(parse("engine")),
        FrameFilter(parse("^eng", regex=True)),
        FrameFilter(channels=frozenset({2})),
        FrameFilter(direction="rx"),
        FrameFilter(direction="tx"),
        FrameFilter(include_errors=False),
        FrameFilter(include_remote=False),
    ]


@_BUILDER
@pytest.mark.parametrize("fixture", ["mixed", "small"])
def test_filters(builder, fixture, tmp_path):
    _, view = _view(builder, fixture, tmp_path)
    data = []
    for frame_filter in _filters():
        rows = view.apply(frame_filter)
        data.append({"rows": rows, "row_times": view.row_times})
    check_golden(f"filters-{fixture}", data)


@_BUILDER
def test_find(builder, tmp_path):
    _, view = _view(builder, "small", tmp_path)
    query = FrameQuery.parse("100")
    data = {f"{start}-{forward}": view.find(query, start, forward)
            for start in (-1, 0, 2, 5) for forward in (True, False)}
    origin = view.origin_ns
    data["positions"] = [view.position_at_time(t) for t in (origin - 1, origin, origin + 5_000_000, origin + 10**12)]
    check_golden("find-small", data)


@_BUILDER
@pytest.mark.parametrize("fixture", ["mixed", "small"])
def test_fixed_index(builder, fixture, tmp_path):
    _, view = _view(builder, fixture, tmp_path)
    index = view.fixed_index()
    first, last = int(view.row_times[0]), int(view.row_times[-1])
    data = {"pairs": index.pairs, "first_rows": index.first_rows()}
    for label, moment in (("before", view.origin_ns - 1), ("middle", (first + last) // 2), ("last", last)):
        rows, present = index.rows_at(moment)
        data[label] = {"rows": rows, "present": present}
    check_golden(f"fixed-{fixture}", data)


@_BUILDER
def test_statistics(builder, tmp_path):
    cases = {}
    for fixture in ("mixed", "small", "periodic"):
        _, view = _view(builder, fixture, tmp_path)
        cases[fixture] = fingerprint([dataclasses.astuple(stat) for stat in view.statistics()])
        if fixture == "mixed":
            view.apply(FrameFilter(channels=frozenset({1})))
            cases["mixed-channel-1"] = fingerprint([dataclasses.astuple(stat) for stat in view.statistics()])
    check_golden("statistics", cases)


def _series_data(series):
    seconds = (-1.0, 0.0, 0.505, 1.0, 99.0)
    return {
        "time": series.time, "values": series.values, "unit": series.unit, "choices": series.choices,
        "period": series.period, "gaps": series.gaps(), "change_times": series.change_times(),
        "value_at": [series.value_at(t) for t in seconds],
        "text_at": [series.text_at(t) for t in seconds],
        "extrema": [series.extrema(low, high) for low, high in ((0, 1), (0.5, 0.6), (5, 6))],
        "mean_std": [series.mean_std(low, high) for low, high in ((0, 1), (0.5, 0.6), (5, 6))],
    }


@_BUILDER
@pytest.mark.parametrize("fixture", ["small", "periodic"])
def test_signals(builder, fixture, tmp_path):
    _, view = _view(builder, fixture, tmp_path)
    source = SignalSource(view)
    rpm = SignalRef(1, 0x100, "Engine", "Rpm")
    gear = SignalRef(1, 0x100, "Engine", "Gear")
    door = SignalRef(2, 0x100, "BodyStatus", "Door")
    data = {
        "catalog": [dataclasses.astuple(entry) for entry in source.catalog()],
        "has": [source.has_signal(ref) for ref in (rpm, door, SignalRef(2, 0x100, "Engine", "Rpm"))],
        "series": {ref.signal: _series_data(source.series(ref)) for ref in (rpm, gear, door)},
    }
    check_golden(f"signals-{fixture}", data)


def _cut_data(view, request):
    from can_toolbox.canlog.export import cut_table, select_rows

    table = cut_table(view, request)
    return {"rows": select_rows(view, request), "time_ns": table.time_ns, "arbitration_id": table.arbitration_id,
            "channel": table.channel, "dlc": table.dlc, "flags": table.flags, "offsets": table.offsets,
            "payload": table.payload, "start_time": table.start_time}


@_BUILDER
def test_cut(builder, tmp_path):
    from can_toolbox.canlog.export import ExportRequest

    _, view = _view(builder, "mixed", tmp_path)
    data = [
        _cut_data(view, ExportRequest()),
        _cut_data(view, ExportRequest(start_s=0.5, end_s=200.0)),
    ]
    view.apply(FrameFilter(channels=frozenset({1, 2})))
    data.append(_cut_data(view, ExportRequest(filtered=True)))
    view.apply(FrameFilter())
    data.append(_cut_data(view, ExportRequest(channel_map=((1, 3), (3, 1)), rebase=True)))
    data.append(_cut_data(view, ExportRequest(rows=np.array([5, 3, 3, 100]))))
    check_golden("cut-mixed", data)


@_BUILDER
def test_run_export_frame_formats(builder, tmp_path):
    from can_toolbox.canlog.export import ExportJob, ExportRequest, run_export

    _, view = _view(builder, "mixed", tmp_path)
    folder = tmp_path / "out"
    folder.mkdir()
    job = ExportJob(request=ExportRequest(), formats=("blf", "asc", "mf4", "csv", "mat"), folder=folder,
                    base_name="cut")
    result = run_export(view, job, log_callback=lambda _line: None)
    data = {
        "frames": result.frames, "files": sorted(path.name for path in result.files), "warnings": result.warnings,
        "blf": reread_digest(folder / "cut.blf"), "asc": reread_digest(folder / "cut.asc"),
        "mf4": reread_digest(folder / "cut.mf4"),
        "csv": hashlib.sha256((folder / "cut.csv").read_bytes()).hexdigest(),
        "mat": mat_digest(folder / "cut.mat"),
    }
    check_golden("export-mixed", data)


@_BUILDER
def test_run_export_signals(builder, tmp_path, blf_runtime):
    from can_toolbox.canlog.export import ExportJob, ExportRequest, run_export

    _, view = _view(builder, "periodic", tmp_path)
    folder = tmp_path / "signals"
    job = ExportJob(request=ExportRequest(), formats=("signals",), folder=folder, base_name="cut",
                    dbc_paths=((tmp_path / "powertrain.dbc", 1),))
    result = run_export(view, job, log_callback=lambda _line: None)
    check_golden("export-periodic-signals", {
        "frames": result.frames, "files": sorted(path.name for path in result.files),
        "mat": mat_digest(folder / "cut.mat"),
    })
