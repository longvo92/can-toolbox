# CAN Toolbox

GUI-only Windows desktop app shipped as one PyInstaller exe. The window is a CANoe-style log viewer (BLF/ASC/MF4 trace, signal graphics, no simulation) with one Export for every output format (BLF/ASC/MF4/CSV, MAT frames, MAT signals, Simulink Dataset); DBC file/baseline comparison into an Excel change report opens from the Tools menu.

## Layout
- `src/can_toolbox/`: `canlog/` (columnar `FrameTable`, Numba BLF reader, `mf4.py` (columnar MF4 bus logging reader), `measurement.py` (sources merged into one table), vectorized DBC decode, `bitrate.py` + `busstats.py` (bus bitrates, per-channel statistics, estimated bus load), `export.py` jobs, `trace_sort.py` (stable trace sort by any column), `live.py` (live capture from Vector/PCAN: hardware config, `LiveBuffer`, `Capture` to a growing table and a streamed BLF), `live_view.py` (`LiveView`, a `LogView` extended in place by each new snapshot) and `live_signals.py` (signals and channel statistics of a running capture), `search.py` (the trace's one search text: frame query or signal condition), `missing.py` (DBC files and logs a workspace names that are gone: find, match by name in a folder, replace or drop)), `dbc_compare/` (`core/` engine, `report/` Excel, `pipeline.py`), `blf_mat/` (`config.py` schema v2, `excel_template.py`, converter, `mapping.py`, `options.py` validation), `ui/` (`logview/` window, panels, trace, tasks, dialogs, `signal_set.py` + `signal_panel.py` (the graph's signal list), `log_set.py` + `logs_panel.py` (the open logs, the sources of a measurement), `sort_control.py` (the trace's header-click sort), `dbc_set.py` (the one list of DBC assignments) + `dbc_panel.py` (the DBC Files dock: CANoe's Channels > CAN > channel > DBC tree) and `export_dialog.py`, `marker_control.py` + `markers_panel.py` (markers), `workspace_control.py` (the workspace file: Open, Save, New, unsaved changes), `source_control.py` (open, add, enable, merge and locate logs, and the worker that reads them), `bitrate_dialog.py` (Measurement → Bitrates…), `hardware_dialog.py` (Measurement → Hardware Configuration…), `measurement_control.py` (Measurement → Start/Stop: the capture, its timers and the live state), `detail_panel.py` (the Detail view over `canlog/detail.py`); `graph_markers.py` draws the marker strip and lines; `graph_pages.py` (the Graphics tabs: a `GraphPage` is a `SignalSet`, its panel and its plot); `graph_axis.py` (a lane's CANoe-style Y axis) with `axis_ticks.py` (minor and value-table ticks, no Qt); `main_window.py` shell, `tool_windows.py`, `compare_tab.py`, `graphics.py`, `settings_dialog.py`, `theme.py`, `widgets.py`, `app.py`), `app_paths.py`, `i18n.py`, `release_notes.py`.
- `scripts/` (`build.py`, `release_check.py`, `smoke.py`, `evaluate_pairing.py`, `screenshots.py` (README screenshots of the viewer; needs a real display), `examples/` (DBC baselines, `blf/` mapping samples), `resources/help/`, `resources/icons/` (toolbar SVGs tinted per theme), `tests/`; Windows launcher `run_gui.bat`.

## Runtime
- Python >=3.11; PySide6, pyqtgraph, asammdf, cantools, openpyxl, numba, numpy, scipy, python-can and PyYAML as declared in `pyproject.toml`. MATLAB only for Dataset export.
- Distributed only as the exe: add runtime libraries freely when they help; no pyzw/zipapp or CLI builds.

## Commands
- Environment: `PYTHONPATH=src` and `QT_QPA_PLATFORM=offscreen` (tests must import the working tree, not an installed copy).
- Test: `python -m pytest -q` (`-m gui` / `-m "not gui"` split the Qt tests). Lint: `python -m ruff check .`
- Smoke: `python scripts/smoke.py` (headless compare and BLF stages; `--gui` also opens the window offscreen).
- Build: `python scripts/build.py` (exe only). Release gate: `python scripts/release_check.py <X.Y.Z> --notes <file>`.

## Invariants
- The app is GUI-only: no CLI entry point. `canlog/`, `dbc_compare/` and `blf_mat/` import no GUI framework (`tests/test_engine_is_qt_free.py`).
- Opening the window imports no engine stack (numba, cantools/python-can, asammdf, scipy); engines import them on first use (`tests/test_startup_imports.py`).
- `canlog` stays equivalent to python-can (frames) and cantools (signals); BLF objects it cannot represent are counted and reported, never dropped silently.
- The window drives the engines through `dbc_compare/pipeline.py`, `canlog/export.py` and `blf_mat/options.py`; no comparison, cut or conversion logic lives in `ui/`.
- The graph draws the lanes `ui/logview/signal_set.py` computes (`SignalSet.lanes()`): groups, their layout (separate lanes or one lane), per-signal visibility, Y ranges and a colour fixed when the signal is added. The panel and the plots read that one model. Each Graphics page has its own `SignalSet`; only the page on screen decodes and draws, and cursors, markers and the time range are handed over when the tab changes.
- One export engine: `run_export` cuts once and hands the same `FrameTable` to every format, signal formats included; nothing re-reads the log.
- A DBC assigned to one channel decodes only that channel, in the viewer and in signal export.
- Every open log is a source of one `canlog.measurement.Measurement`; the trace, the graph, statistics and Export show its build (the enabled sources merged in time order; one enabled source is shown as is, without a copy). Every source shares one `LogDatabase` and keeps its own `FrameTable` as read, with the channels as logged (there is no channel mapping).
- A plotted DBC signal follows its message: the UI builds `SignalRef.follow()` refs (`channel == AUTO_CHANNEL`), and `canlog.signals.matching_channels` resolves them at decode time to the lowest channel whose DBC describes that message (ID and name). A pinned ref (a real channel) still decodes that channel only: bus load, conditions (`CAN1::`) and engine callers use it.
- The trace sort is a display permutation (`canlog/trace_sort.py`, driven by `ui/logview/sort_control.py`): `LogView.rows` stays in time order for export, statistics, Find and conditions, and the natural order (Time ascending) is what golden tests pin.
- Markers are one immutable `canlog.markers.MarkerSet` (pure Python, no numpy at import) owned by `ui/logview/marker_control.py`; every change goes through `MarkerController.set_markers`. Markers stored in a log are read from it again, never saved in a workspace. BLF global markers (object 96) are parsed, not dropped.
- Pinned events are `canlog.events.EventKey` (source path, channel as shown, message key, the source's own time stamp), found again with `find_event` after any rebuild; the pinned strip is a second `TraceModel` fed by the window.
- The marker strip is a plain `QGraphicsWidget`, not a `PlotItem`, and the strip's mouse is read by an event filter on the canvas: a second `PlotItem` linked to the lanes crashed Qt intermittently on Windows (access violation while lanes were rebuilt).
- Expand All never decodes frame by frame: `canlog.database.signal_counts` counts the signals per kind of frame on a worker, and `TraceModel` decodes only the rows it draws (an LRU of `DECODE_CACHE` frames).
- `tests/golden/**` pins single-log behaviour (trace, export, workspace); never re-record it to make a change pass.
- Colours live only in `ui/theme.py`; `tests/test_theme.py` fails on a hex colour elsewhere under `ui/` and on contrast below WCAG AA.
- GUI options, report formats, MAT layouts and the mapping schema stay compatible unless a documented migration says otherwise (`docs/migration-2.0.md`). The schema is one document in YAML, JSON or TXT; 0.x files still load.
- Engine log text stays English; GUI chrome and the Excel report are localized (EN/VI).
- The DBC comparison code is vendored from the standalone [dbc-compare-tool](https://github.com/longvo92/dbc-compare-tool) repository, which is its source of truth: `dbc_compare/**` (translations included), `ui/compare_tab.py` and `ui/ecu_focus.py`. They use relative imports only and never import `can_toolbox` (`tests/test_dbc_compare_boundary.py`). Pulling an update means copying those files over and running the compare tests.
- While an online measurement runs, the window shows the capture's `LiveView`; on Stop the capture's BLF becomes a source like any log. What changes the open logs (open, add, close, export, workspaces) waits for Stop, and signals decode only the newest window (`LiveSignalSource`).
- Live capture is verified only on python-can's virtual bus and with mocks; a run on Vector or PCAN hardware is separate evidence.
- Dataset export is verified only with a mocked MATLAB in tests; a licensed MATLAB run is separate evidence.

## User documentation
`resources/help/user_guide.md` (shown by Help → User Guide) and its translation `user_guide_vi.md` are a **user manual**, not a change log or a design note. `README.md` is a short landing page; `CHANGELOG.md` and `docs/` hold history and maintainer detail.
- Write for someone using the app, in task order (open a log, read the trace, plot, export, compare). Name menus and buttons exactly as the GUI shows them (check `ui/` and `i18n.py`; there is no Workspace menu, those actions are in File). Give the steps and the result; skip how it works inside.
- A feature or fix updates the guide only when it changes what a user does or sees, and then in the section where a user would look for it, as a rewritten sentence or bullet. Never append a "new in version X" paragraph, and never document cosmetic or incidental behaviour (window title text, tooltips, colours, row banding, default widths, how a menu is ordered). If a user would not look it up or would notice it unaided, leave it out; a changelog bullet is the place for it.
- Keep out of the guide: architecture, class and file names, caches and algorithms, thresholds a user cannot set, test or CI facts, matching scores. Those belong in `docs/architecture.md`.
- Keep it short: one fact once, no repeated warnings. When adding a feature, look for text to merge or delete, so the guide does not only grow.
- Change the Vietnamese guide in the same PR, with the labels from `i18n.py` (`VI`, `SHELL_VI`). README and `about*.md` follow `~/.claude/rules/docs.md`; do not widen them.
- Write Markdown files with the Write or Edit tool, not shell heredocs: backslashes (`.\run_gui.bat`) get mangled.

Working rules live in the owner's global instructions.
