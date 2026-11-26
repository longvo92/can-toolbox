"""Time the log load path on a synthetic BLF (developer tool, not run in CI).

Usage (from the repository root, with ``PYTHONPATH=src``)::

    python scripts/bench_load.py --frames 3000000 [--gui] [--sources 6]

Prints open_log, LogView, fixed_index and position_at_time timings. With
``--gui`` it also times the trace model and table view offscreen in both modes.
With ``--sources N`` it also splits the frames over N interleaved sources and times
``Measurement.build()`` against a stable argsort of the joined table.
The synthetic BLF lives in a temporary directory that is deleted afterwards.
"""

from __future__ import annotations

import argparse
import os
import shutil
import statistics
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

import numpy as np

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

# (label, target in seconds) for the numbers the engine is expected to reach.
_TARGETS = {"LogView": 0.15, "fixed_index": 0.2, "position_at_time": 0.001}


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
    target = _TARGETS.get(label)
    note = ""
    if target is not None:
        note = f"  (target <= {target * 1000:g} ms: {'ok' if seconds <= target else 'MISSED'})"
    print(f"{label:<18} {seconds * 1000:10.2f} ms{note}", flush=True)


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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--frames", type=int, default=3_000_000, help="frames in the synthetic log")
    parser.add_argument("--gui", action="store_true", help="also time the trace table offscreen")
    parser.add_argument("--sources", type=int, default=0, help="also time merging this many sources")
    args = parser.parse_args()
    if args.frames < 1:
        parser.error("--frames must be positive")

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
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
