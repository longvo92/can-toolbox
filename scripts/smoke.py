"""Headless smoke test of the CAN Toolbox engines.

The app is GUI-only; this developer script exercises the same Qt-free engine
entry points the GUI tabs call, so CI and release builds prove the engines work
without driving the window. It never launches MATLAB.

Usage:
    python scripts/smoke.py              # all engine stages
    python scripts/smoke.py --gui        # also open the main window offscreen
    python scripts/smoke.py --stage compare
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

EXAMPLES = REPO_ROOT / "examples"


def _assert_sheets(path: Path, expected: list[str]) -> None:
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True)
    try:
        if workbook.sheetnames != expected:
            raise AssertionError(f"{path.name}: sheets {workbook.sheetnames}, expected {expected}")
    finally:
        workbook.close()


def stage_compare(workdir: Path) -> None:
    from can_toolbox.dbc_compare.pipeline import run_comparison

    folders = ["Summary", "DBC Overview", "Message Details", "Signal Details"]
    files = ["Summary", "Message Details", "Signal Details"]
    cases = (
        ("folders", EXAMPLES / "old", EXAMPLES / "new", {}, folders),
        ("unchanged", EXAMPLES / "old", EXAMPLES / "new", {"include_unchanged": True}, folders),
        ("files", EXAMPLES / "old" / "Bus_A.dbc", EXAMPLES / "new" / "Bus_A.dbc", {}, files),
    )
    for name, old, new, options, sheets in cases:
        result, report = run_comparison(old, new, workdir / f"{name}.xlsx", **options)
        _assert_sheets(report, sheets)
        print(f"compare/{name}: {result.completeness}, {result.summary()['Total Changes']} changes")


def stage_convert(workdir: Path) -> None:
    import can
    from scipy.io import loadmat

    from can_toolbox.blf_mat.definition_dbc import example_definitions
    from can_toolbox.blf_mat.definitions import Definitions, Element, Interface, write_definitions
    from can_toolbox.canlog import open_log
    from can_toolbox.canlog.database import DbcAssignment, LogDatabase
    from can_toolbox.canlog.export import ExportJob, ExportRequest, run_export
    from can_toolbox.canlog.view import LogView

    root = workdir / "convert"
    root.mkdir()
    dbc = root / "bus.dbc"
    dbc.write_text(
        'VERSION ""\nNS_ :\nBS_:\nBU_: ECU\nBO_ 256 Sample: 2 ECU\n'
        ' SG_ SpeedCAN : 0|8@1+ (1,0) [0|255] "" ECU\n SG_ RequestCAN : 8|8@1+ (1,0) [0|255] "" ECU\n',
        encoding="ascii",
    )
    blf = root / "capture.blf"
    with can.BLFWriter(blf) as writer:
        for timestamp, data in ((10.0, [10, 2]), (10.5, [30, 3])):
            writer.on_message_received(can.Message(timestamp=timestamp, arbitration_id=256, data=data))
    two_sides = Definitions((
        Interface("Inputs", "input", (Element("Speed", "single", "SpeedCAN"), Element("Enable", "boolean", constant=1.0))),
        Interface("Outputs", "output", (Element("Request", "uint8", "RequestCAN"),)),
    ))
    view = LogView(open_log(blf), LogDatabase.load([DbcAssignment(dbc, 0)]))
    both = {"capture_input.mat", "capture_output.mat"}
    cases = [("dbc", None, {"capture.mat"})]
    for suffix, definitions in ((".xlsx", two_sides), (".csv", two_sides), (".txt", two_sides),
                                (".yaml", example_definitions([dbc]))):
        path = write_definitions(root / f"interfaces{suffix}", definitions)
        cases.append((suffix[1:], path, both if definitions is two_sides else {"capture.mat"}))
    for name, definitions, expected in cases:
        job = ExportJob(request=ExportRequest(), formats=("signals",), folder=root / name, base_name="capture",
                        dbc_paths=((dbc, 0),), definitions=definitions)
        result = run_export(view, job, log_callback=lambda _line: None)
        written = {path.name for path in result.files}
        if written != expected:
            raise AssertionError(f"{name}: wrote {written}, expected {expected}")
        for filename in expected:
            if "Scenario" not in loadmat(root / name / filename):
                raise AssertionError(f"{name}: {filename} has no Scenario")
        print(f"convert/{name}: {', '.join(sorted(expected))}")
    try:
        run_export(view, ExportJob(request=ExportRequest(), formats=("signals",), folder=root / "nodbc",
                                   base_name="capture"))
    except ValueError:
        print("convert/no-dbc: refused")
    else:
        raise AssertionError("a signal export without a DBC was not refused")


def stage_logview(workdir: Path) -> None:
    import can

    from can_toolbox.canlog import open_log
    from can_toolbox.canlog.database import DbcAssignment, LogDatabase
    from can_toolbox.canlog.export import ExportRequest, export_log
    from can_toolbox.canlog.signals import SignalRef, SignalSource
    from can_toolbox.canlog.view import FrameFilter, FrameQuery, LogView

    root = workdir / "logview"
    root.mkdir()
    dbc = root / "bus.dbc"
    dbc.write_text(
        'VERSION ""\nNS_ :\nBS_:\nBU_: ECU\nBO_ 256 Sample: 2 ECU\n SG_ Speed : 0|8@1+ (1,0) [0|255] "" ECU\n',
        encoding="ascii",
    )
    for suffix, writer_type in ((".blf", can.BLFWriter), (".asc", can.ASCWriter), (".mf4", can.MF4Writer)):
        path = root / f"capture{suffix}"
        with writer_type(str(path)) as writer:
            for index in range(20):
                arbitration_id = 256 if index % 2 else 0x18FF0001
                writer.on_message_received(can.Message(
                    timestamp=1_700_000_000 + index * 0.01, arbitration_id=arbitration_id,
                    is_extended_id=arbitration_id > 0x7FF, data=bytes([index, 0]),
                ))
        view = LogView(open_log(path), LogDatabase.load([DbcAssignment(dbc)]))
        rows = view.apply(FrameFilter(FrameQuery.parse("sample")))
        stats = view.statistics()
        series = SignalSource(view).series(SignalRef(1, 256, "Sample", "Speed"))
        if len(view.frames) != 20 or len(rows) != 10 or len(stats) != 1 or stats[0].count != 10:
            raise AssertionError(f"{path.name}: {len(view.frames)} frames, {len(rows)} filtered, {stats}")
        if series.values.tolist() != [float(index) for index in range(1, 20, 2)]:
            raise AssertionError(f"{path.name}: Speed decoded as {series.values.tolist()}")
        cut = export_log(view, ExportRequest(start_s=0.04, filtered=True), root / f"cut_{suffix[1:]}.blf")
        if cut.frames != 8 or len(open_log(cut.path).frames) != 8:
            raise AssertionError(f"{path.name}: cut kept {cut.frames} frames")
        print(f"logview/{suffix[1:]}: {len(view.frames)} frames, {len(rows)} Sample, cut {cut.frames}")

    # The formats with no writer of their own: a CSV cut must open again, and a PEAK trace
    # has to come back through python-can.
    csv_cut = export_log(view, ExportRequest(), root / "capture.csv")
    reopened = open_log(csv_cut.path)
    if reopened.format != "CSV" or len(reopened.frames) != 20:
        raise AssertionError(f"capture.csv: {reopened.format}, {len(reopened.frames)} frames")
    trc = root / "capture.trc"
    with can.TRCWriter(str(trc)) as writer:
        for index in range(20):
            writer.on_message_received(can.Message(
                timestamp=1_700_000_000 + index * 0.01, arbitration_id=256,
                is_extended_id=False, data=bytes([index, 0]), channel=1,
            ))
    trace = open_log(trc)
    if trace.format != "TRC" or len(trace.frames) != 20:
        raise AssertionError(f"capture.trc: {trace.format}, {len(trace.frames)} frames")
    print(f"logview/csv+trc: {len(reopened.frames)} and {len(trace.frames)} frames reopened")


def stage_gui(workdir: Path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from can_toolbox.ui.app import configure_appearance
    from can_toolbox.ui.main_window import COMPARE_TOOL, MainWindow

    app = QApplication.instance() or QApplication([])
    configure_appearance(app)
    # Its own settings: the layout this checks is the first-run one, and the user's saved one stays untouched.
    window = MainWindow(QSettings(str(workdir / "smoke.ini"), QSettings.Format.IniFormat),
                        legacy=QSettings(str(workdir / "legacy.ini"), QSettings.Format.IniFormat))
    try:
        docks = [window.logs_dock, window.dbc_dock, *window.panel_docks]
        titles = [dock.windowTitle() for dock in docks]
        if not all(titles):
            raise AssertionError(f"log viewer dock without a title: {titles}")
        if window.centralWidget() is not window.graph_tabs:
            raise AssertionError("Graphics is not the central widget")
        if window.graph_splitter.widget(0) is not window.signal_panel:
            raise AssertionError("the signal panel is not beside the graph")
        # A dock's widget is the panel wrapped with its float and dock controls.
        if not window.browser_dock.windowTitle() or not window.browser_dock.isAncestorOf(window.signal_browser):
            raise AssertionError("the signal browser dock has no title")
        if not window.trace_dock.isAncestorOf(window.trace_panel) or not window.trace_dock.windowTitle():
            raise AssertionError("the trace is not in its own titled dock")
        if any(action.icon().isNull() for action in window.graph_actions):
            raise AssertionError("a toolbar action lost its icon")
        window.show()
        app.processEvents()
        if not window.trace_dock.isVisible() or not window.trace_dock.isFloating():
            raise AssertionError("the trace is not open in a window of its own")
        if any(dock.isVisible() or not dock.isFloating() for dock in window.panel_docks):
            raise AssertionError("a panel is not floating and hidden at start")
        tools = []
        for key in (COMPARE_TOOL,):
            tool = window.open_tool(key)
            tools.append(tool.windowTitle())
            tool.close()
        app.processEvents()
        print(f"gui: docks {titles}, browser '{window.browser_dock.windowTitle()}', "
              f"trace '{window.trace_dock.windowTitle()}', tools {tools}")
    finally:
        window.close()
        window.deleteLater()
        app.processEvents()


STAGES: dict[str, Callable[[Path], None]] = {
    "compare": stage_compare, "convert": stage_convert, "logview": stage_logview,
}


def main() -> int:
    # Windows consoles often use cp1252; tab titles such as "BLF → MAT" must not crash the run.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--stage", choices=sorted(STAGES), action="append", help="Run only these stages")
    parser.add_argument("--gui", action="store_true", help="Also open the main window offscreen")
    args = parser.parse_args()
    selected = [(name, STAGES[name]) for name in (args.stage or STAGES)]
    if args.gui:
        selected.append(("gui", stage_gui))
    with tempfile.TemporaryDirectory(prefix="can_toolbox_smoke_") as tmp:
        for name, stage in selected:
            try:
                stage(Path(tmp))
            except Exception as exc:  # report the failing stage by name
                print(f"FAILED {name}: {type(exc).__name__}: {exc}", file=sys.stderr)
                return 1
    print("Smoke test passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
