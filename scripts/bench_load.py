"""Time the log load path on a synthetic BLF (developer tool; CI runs it with ``--check``).

Usage (from the repository root, with ``PYTHONPATH=src``)::

    python scripts/bench_load.py --frames 3000000 [--gui] [--sources 6] [--expand] [--check]

Prints open_log, LogView, fixed_index and position_at_time timings. With
``--gui`` it also times the trace model and table view offscreen in both modes.
With ``--sources N`` it also splits the frames over N interleaved sources and times
``Measurement.build()`` against a stable argsort of the joined table.
With ``--expand`` it also times ``signal_counts`` (what Expand All runs) over every frame, with a DBC
that describes the synthetic IDs, a tenth of them multiplexed.
With ``--mf4`` it also writes the first ``--frames`` frames as an MF4 bus logging file with python-can and times
``read_mf4`` against python-can's ``MF4Reader`` for the same file (keep ``--frames`` small, e.g. 200000).
With ``--busload`` it also times ``frame_bits``, ``channel_statistics`` and ``bus_load_series``.
With ``--live`` it times only the online measurement instead: the window (graph with 20 signals, Trace window,
Statistics) on a fake capture of 400 messages, 500 new frames per 66 ms tick. It prints, per kind of tick, the time
inside the call and the paint time, and the UI work per second of measurement. No hardware is involved.
The synthetic BLF lives in a temporary directory that is deleted afterwards.

Targets are the budgets of ``tests/perf_budgets.json`` (only the owner changes them; ``CI`` set uses the CI values).
With ``--check`` the exit code is 1 when a target is missed and 2 when something could not be measured; a number
without a target is no failure.
"""

from __future__ import annotations

import argparse
import os
import shutil
import statistics
import sys
import tempfile
import time
import traceback
from collections.abc import Callable
from pathlib import Path

import numpy as np

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))
if str(_SRC.parent) not in sys.path:
    sys.path.append(str(_SRC.parent))  # the budgets and the fake capture the tests use

from tests.budgets import budget  # noqa: E402

# The numbers the engine is expected to reach: each has a budget "<label>_ms".
_TARGETED = ("LogView", "fixed_index", "position_at_time", "signal_counts", "frame_bits")
_measured: set[str] = set()
_missed: list[str] = []


def synthetic_table(frames: int, channels: int = 6, ids: int = 400, seconds: float = 1500.0, seed: int = 0):
    """Random classic CAN traffic: ``channels`` buses, standard and extended IDs, a few error frames."""
    from can_toolbox.canlog.table import FLAG_ERROR, FLAG_EXTENDED, FLAG_RX, FrameTable

    rng = np.random.default_rng(seed)
    extended_pool = rng.random(ids) < 0.15
    id_pool = np.where(
        extended_pool, rng.integers(0x100, 0x1FFFFFFF, ids), rng.integers(0x001, 0x7FF, ids)
    ).astype(np.uint32)
    pick = rng.integers(0, ids, frames)
    flags = np.where(extended_pool[pick], FLAG_EXTENDED, 0).astype(np.uint8)
    flags |= np.where(rng.random(frames) < 0.5, FLAG_RX, 0).astype(np.uint8)
    arbitration = id_pool[pick].copy()
    errors = rng.random(frames) < 0.001
    flags[errors] = FLAG_ERROR
    arbitration[errors] = 0
    times = np.sort(rng.integers(0, int(seconds * 1e9), frames)).astype(np.int64)
    return FrameTable(
        time_ns=times,
        arbitration_id=arbitration,
        channel=rng.integers(1, channels + 1, frames).astype(np.uint16),
        dlc=np.full(frames, 8, np.uint8),
        flags=flags,
        offsets=np.arange(frames + 1, dtype=np.int64) * 8,
        payload=rng.integers(0, 256, frames * 8, dtype=np.uint8),
    )


def median_time(function: Callable[[], object], repeats: int) -> tuple[float, object]:
    samples = []
    result = None
    for _ in range(repeats):
        start = time.perf_counter()
        result = function()
        samples.append(time.perf_counter() - start)
    return statistics.median(samples), result


def report(label: str, seconds: float) -> None:
    note = ""
    if label in _TARGETED:
        target = budget(f"{label}_ms")
        _measured.add(label)
        ok = seconds * 1000 <= target
        if not ok:
            _missed.append(label)
        note = f"  (target <= {target:g} ms: {'ok' if ok else 'MISSED'})"
    print(f"{label:<18} {seconds * 1000:10.2f} ms{note}", flush=True)


def verdict(expected: set[str]) -> int:
    """The ``--check`` exit code after measuring: 2 when an ``expected`` number is lacking, 1 on a miss, else 0."""
    lacking = sorted(expected - _measured)
    if lacking:
        print(f"could not measure: {', '.join(lacking)}", file=sys.stderr)
        return 2
    if _missed:
        print(f"missed: {', '.join(_missed)}", file=sys.stderr)
        return 1
    return 0


def bench_engine(path: Path):
    from can_toolbox.canlog import open_log, warm_up
    from can_toolbox.canlog.view import LogView

    warm_up()
    seconds, log = median_time(lambda: open_log(path), 3)
    report("open_log", seconds)
    seconds, view = median_time(lambda: LogView(log), 5)
    report("LogView", seconds)
    seconds, fixed = median_time(view.fixed_index, 5)
    report("fixed_index", seconds)
    origin = view.origin_ns
    span = int(view.frames.time_ns[view.order[-1]]) - origin
    moments = [origin + span * step // 10 for step in range(11)]
    calls = iter(moments * 20)
    seconds, _ = median_time(lambda: view.position_at_time(next(calls)), len(moments) * 20)
    report("position_at_time", seconds)
    return view, fixed


def bench_sources(table, count: int) -> None:
    """Merge ``count`` sources (frames split by channel, all on one wall-clock axis)."""
    from can_toolbox.canlog.measurement import Measurement, Source
    from can_toolbox.canlog.reader import LogFile
    from can_toolbox.canlog.table import FrameTable

    dated = FrameTable(table.time_ns, table.arbitration_id, table.channel, table.dlc, table.flags, table.offsets,
                       table.payload, 1_700_000_000.0)
    logs = []
    for index in range(count):
        part = dated.take(np.flatnonzero(dated.channel % count == index))
        logs.append(LogFile(Path(f"source{index}.blf"), part, "BLF"))
    measurement = Measurement(tuple(Source(log) for log in logs))
    seconds, built = median_time(measurement.build, 3)
    print(f"Measurement.build  {seconds * 1000:10.2f} ms  ({count} sources, {len(built.frames)} frames)", flush=True)

    def baseline():
        # Same output as build(): the merged table and which source each frame came from.
        joined = FrameTable.concat([log.frames for log in logs])
        order = np.argsort(joined.time_ns, kind="stable")
        origin = np.repeat(np.arange(count, dtype=np.uint16), [len(log.frames) for log in logs])
        return joined.take(order), origin[order]

    reference, expected = median_time(baseline, 3)
    print(f"argsort + take     {reference * 1000:10.2f} ms  ({'ok' if seconds <= reference else 'SLOWER'})", flush=True)
    if not np.array_equal(built.frames.time_ns, expected[0].time_ns) or not np.array_equal(built.source, expected[1]):
        raise SystemExit("merged times differ from the stable argsort")


def bench_expand(table, folder: Path) -> None:
    """Time ``signal_counts`` over every frame; the synthetic DBC covers each ID, a tenth of them multiplexed."""
    from can_toolbox.canlog.database import DbcAssignment, LogDatabase, signal_counts
    from can_toolbox.canlog.table import FLAG_EXTENDED

    extended = (table.flags & FLAG_EXTENDED) != 0
    pairs = sorted(set(zip(table.arbitration_id.tolist(), extended.tolist(), strict=True)))
    unit = ' "" ECU'
    lines = ['VERSION ""', "NS_ :", "BS_:", "BU_: ECU"]
    for number, (ident, is_extended) in enumerate(pairs):
        lines.append(f"BO_ {ident | 0x80000000 if is_extended else ident} M{number}: 8 ECU")
        if number % 10 == 0:
            lines += [
                " SG_ Sel M : 0|8@1+ (1,0) [0|255]" + unit,
                " SG_ Always : 8|8@1+ (1,0) [0|255]" + unit,
                " SG_ A m0 : 16|8@1+ (1,0) [0|255]" + unit,
                " SG_ B m1 : 16|16@1+ (1,0) [0|65535]" + unit,
            ]
        else:
            lines += [
                " SG_ A : 0|16@1+ (0.25,0) [0|16383]" + unit,
                " SG_ B : 16|8@1+ (1,0) [0|255]" + unit,
                " SG_ C : 24|8@1- (1,-40) [-40|215]" + unit,
            ]
    dbc = folder / "bench.dbc"
    dbc.write_text("\n".join(lines) + "\n", encoding="ascii")
    database = LogDatabase.load([DbcAssignment(dbc)])
    rows = np.arange(len(table), dtype=np.int64)
    seconds, counts = median_time(lambda: signal_counts(table, rows, database), 3)
    report("signal_counts", seconds)
    print(f"{'':<18} {len(pairs)} messages, {int(counts.sum()):,} signal rows for {len(table):,} frames", flush=True)


def bench_busload(table, view) -> None:
    """Bits per frame, the per-channel statistics and the bus-load lane over every frame."""
    from can_toolbox.canlog.bitrate import Bitrate
    from can_toolbox.canlog.busstats import bus_load_series, channel_statistics, frame_bits

    small = table.__class__(table.time_ns[:64], table.arbitration_id[:64], table.channel[:64], table.dlc[:64],
                            table.flags[:64], table.offsets[:65], table.payload[:int(table.offsets[64])])
    frame_bits(small)  # compile outside the timing
    seconds, _ = median_time(lambda: frame_bits(table), 3)
    report("frame_bits", seconds)
    bitrates = {channel: Bitrate(500_000) for channel in range(1, 7)}
    seconds, rows = median_time(lambda: channel_statistics(view, bitrates), 3)
    report("channel_statistics", seconds)
    print(f"{'':<18} {len(rows)} channels, first load {rows[0].load_avg:.1f} %", flush=True)
    seconds, (times, _percent) = median_time(lambda: bus_load_series(view, 1, bitrates[1]), 3)
    report("bus_load_series", seconds)
    print(f"{'':<18} {len(times):,} bins", flush=True)


def bench_gui(view, fixed) -> None:
    from can_toolbox.ui.logview.trace import TraceModel

    if not hasattr(TraceModel, "top_count"):
        print("gui: skipped (trace model not in this branch)")
        return
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from can_toolbox.ui.logview.panels import build_trace_view

    app = QApplication.instance() or QApplication([])
    model = TraceModel()
    trace = build_trace_view(model)
    trace.resize(900, 600)
    trace.show()
    app.processEvents()
    origin = view.origin_ns
    middle = origin + (int(view.frames.time_ns[view.order[-1]]) - origin) // 2

    def chronological() -> None:
        model.set_rows(view, view.rows)
        app.processEvents()
        trace.grab()

    def fixed_position() -> None:
        rows, present = fixed.rows_at(middle)
        model.set_rows(view, rows, present)
        app.processEvents()
        trace.grab()

    for label, action in (("gui chronological", chronological), ("gui fixed", fixed_position)):
        seconds, _ = median_time(action, 3)
        report(label, seconds)
    trace.close()


def bench_mf4(table, folder: Path) -> None:
    """Write the frames as MF4 with python-can, then time the columnar reader and python-can on that file."""
    import can

    from can_toolbox.canlog.mf4 import read_mf4
    from can_toolbox.canlog.reader import read_with_python_can

    path = folder / "bench.mf4"
    start = time.perf_counter()
    with can.Logger(str(path)) as writer:
        for row in range(len(table)):
            data = bytes(table.payload[table.offsets[row]:table.offsets[row + 1]])
            writer.on_message_received(can.Message(
                timestamp=1.0 + float(table.time_ns[row]) / 1e9, arbitration_id=int(table.arbitration_id[row]),
                channel=max(int(table.channel[row]) - 1, 0), data=data, is_extended_id=False))
    print(f"synthetic MF4: {len(table)} frames, {path.stat().st_size / 1e6:.1f} MB "
          f"(written in {time.perf_counter() - start:.1f} s)", flush=True)
    start = time.perf_counter()
    columnar, _ = read_mf4(path)
    columnar_s = time.perf_counter() - start
    start = time.perf_counter()
    reference = read_with_python_can(path)
    reference_s = time.perf_counter() - start
    same = all(np.array_equal(getattr(columnar, name), getattr(reference, name))
               for name in ("time_ns", "arbitration_id", "channel", "dlc", "flags", "offsets", "payload"))
    print(f"read_mf4: {columnar_s:.2f} s   python-can: {reference_s:.2f} s   "
          f"({reference_s / max(columnar_s, 1e-9):.0f}x)   identical: {same}", flush=True)


def bench_live() -> None:
    """Time the online measurement's ticks in a real window (the platform is ``QT_QPA_PLATFORM``)."""
    from tests.live_fake import STEP, cost_of, live_run, measure_round, summarize

    with live_run() as run:
        rounds = [measure_round(run) for _ in range(3)]
        run.check_visible()
        platform = run.app.platformName()
    samples = [sample for round_ in rounds for sample in round_]
    print(f"live measurement on the {platform} platform: 45 ticks of {STEP} new frames", flush=True)
    print(f"{'tick':<12} {'ticks':>5} {'call':>10} {'paint':>10}", flush=True)
    for kind, (count, call, paint) in summarize(samples).items():
        print(f"{kind:<12} {count:>5} {call * 1000:>7.1f} ms {paint * 1000:>7.1f} ms", flush=True)
    work = sum(sample.call + sample.paint for sample in samples) / (len(samples) * 0.066)
    print(f"UI work per second of measurement: {work:.2f} s", flush=True)
    cost = cost_of(rounds)
    for label, value in (("live_second", cost.second_ms), ("live_tick_max", cost.ticks_ms[cost.worst_kind])):
        target = budget(f"{label}_ms")
        _measured.add(label)
        if value > target:
            _missed.append(label)
        print(f"{label:<18} {value:10.2f} ms  (target <= {target:g} ms: {'ok' if value <= target else 'MISSED'})",
              flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--frames", type=int, default=3_000_000, help="frames in the synthetic log")
    parser.add_argument("--gui", action="store_true", help="also time the trace table offscreen")
    parser.add_argument("--sources", type=int, default=0, help="also time merging this many sources")
    parser.add_argument("--expand", action="store_true", help="also time the signal count Expand All runs")
    parser.add_argument("--mf4", action="store_true", help="also time the MF4 reader against python-can")
    parser.add_argument("--busload", action="store_true", help="also time bits per frame, channel statistics, load")
    parser.add_argument("--live", action="store_true", help="time the online measurement instead of the load path")
    parser.add_argument("--check", action="store_true", help="exit 1 on a missed target, 2 without a measurement")
    args = parser.parse_args()
    if args.frames < 1 and not args.live:
        parser.error("--frames must be positive")
    _measured.clear()
    _missed.clear()
    if args.live:
        expected = {"live_second", "live_tick_max"}
        run = bench_live
    else:
        expected = {"LogView", "fixed_index", "position_at_time"}
        expected |= ({"signal_counts"} if args.expand else set()) | ({"frame_bits"} if args.busload else set())

        def run() -> None:
            bench_load_path(args)

    if not args.check:
        run()
        return 0
    try:
        run()
    except Exception:
        traceback.print_exc()
        return 2
    return verdict(expected)


def bench_load_path(args: argparse.Namespace) -> None:
    from can_toolbox.canlog.blf_writer import write_blf

    folder = Path(tempfile.mkdtemp(prefix="can_toolbox_bench_"))
    try:
        path = folder / "bench.blf"
        start = time.perf_counter()
        table = synthetic_table(args.frames)
        write_blf(path, table)
        print(f"synthetic BLF: {args.frames} frames, {path.stat().st_size / 1e6:.1f} MB "
              f"(written in {time.perf_counter() - start:.1f} s)", flush=True)
        view, fixed = bench_engine(path)
        if args.gui:
            bench_gui(view, fixed)
        if args.sources > 1:
            bench_sources(table, args.sources)
        if args.expand:
            bench_expand(table, folder)
        if args.busload:
            bench_busload(table, view)
        if args.mf4:
            bench_mf4(table, folder)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
