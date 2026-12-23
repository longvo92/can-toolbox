# CAN Toolbox

A CANoe-style CAN log viewer for Windows, for engineers without a CANoe license: open a log, read the trace, plot signals, cut what matters and hand it to MATLAB/Simulink. One offline exe, GUI only. DBC baseline comparison opens from the Tools menu.

## Vision
- **Main user:** the owner and colleagues doing MBD at work, with real vehicle logs and DBC files. GitHub users come second: when needs conflict, the owner's work wins.
- **Main job:** log → understand → cut → MAT / Simulink Dataset. A feature that does not serve this job needs the owner's request.

### Out of scope, unless the owner asks
- Sending frames, replay and simulation. Live measurement only receives and records.
- Anything but CAN and CAN FD described by DBC: no LIN, Ethernet, ARXML or diagnostics (UDS). Such objects in a log are counted and reported.
- A command line, a web UI, network access, or a distribution other than the exe.

### When a choice is unclear, the earlier rule wins
1. **Never mislead.** Missing, skipped, capped or guessed data is said on screen; an error never looks like an empty result.
2. **Set up once.** Changing the log or the bus configuration must not force the user to assign or plot again.
3. **Fast on large logs.** The window stays responsive; work goes to a worker or to the rows on screen.
4. **Few controls.** Commands are in menus, options in Settings. No duplicate buttons.

Look and behaviour: follow **CANoe** for trace, graphics, DBC assignment and measurement, **VS Code** for search and the command palette.

### Decide yourself or ask
- **Decide:** layout details, labels, code structure, refactoring, dependencies, defaults that follow the rules above. State the assumption in the report.
- **Ask first:** removing a feature, entering an out-of-scope area, dropping support for older workspaces or settings, changing a golden file or a speed budget.
- Settled choices and their reasons are in `docs/decisions.md`. Read it before proposing a redesign or bringing something back; do not ask about them again. Add a line when the owner settles something new.

### Compatibility
- Workspaces and settings written by an older version always open.
- Other formats (signal definitions, MAT layouts, report) and GUI options may change when it makes the app better: no compatibility code, but a CHANGELOG entry that says what breaks.

## Where things are
- `src/can_toolbox/canlog/`: log engine (read, decode, search, live capture, export, workspace). `blf_mat/`: signal definitions, MAT and Dataset. `dbc_compare/`: comparison engine and Excel report (vendored). None of them imports Qt.
- `src/can_toolbox/ui/`: `main_window.py` (shell), `logview/` (the viewer: window, panels, trace, controllers), `graphics.py` + `graph_*.py` (plots), `theme.py`, `widgets.py`. Texts are in `i18n.py`.
- `scripts/`, `examples/`, `resources/`, `tests/`; Windows launcher `run_gui.bat`.
- `docs/architecture.md` has the module map and the design of each part. Read the section you are about to change, not the whole file. Each module's docstring says what it is for.

## Commands
- Python >=3.11, dependencies in `pyproject.toml`. MATLAB only for Dataset export.
- Environment: `PYTHONPATH=src` and `QT_QPA_PLATFORM=offscreen` (tests must import the working tree, not an installed copy).
- Test: `python -m pytest -q` (`-m gui` / `-m "not gui"` split the Qt tests). Lint: `python -m ruff check .`
- Smoke: `python scripts/smoke.py` (headless compare and BLF stages; `--gui` also opens the window offscreen).
- Speed: `python scripts/bench_load.py --live` (online measurement, per tick), `python scripts/bench_load.py --frames 1000000 --expand --busload --check` (targets; exit 1 missed, 2 not measured).
- Build: `python scripts/build.py` (exe only). Release gate: `python scripts/release_check.py <X.Y.Z> --notes <file>`.

## Speed
- A speed fix comes with a test that fails on the old code (work counts are best: they do not depend on the machine).
- The budgets in `tests/perf_budgets.json` are the owner's: an agent never raises them or works around the lock (no `perf-budget-approved` label, no shell edit). Fix the cause; if it cannot be fixed, say so.

## Invariants
Structure
- No CLI entry point. `canlog/`, `dbc_compare/` and `blf_mat/` import no GUI framework (`tests/test_engine_is_qt_free.py`), and no comparison, cut or conversion logic lives in `ui/`.
- Opening the window imports no engine stack (numba, cantools/python-can, asammdf, scipy); engines import them on first use (`tests/test_startup_imports.py`).
- Colours live only in `ui/theme.py`; contrast meets WCAG AA (`tests/test_theme.py`).
- GUI chrome and the Excel report are localized (EN/VI); engine log text stays English.
- `dbc_compare/**`, `ui/compare_tab.py` and `ui/ecu_focus.py` are vendored from [dbc-compare-tool](https://github.com/longvo92/dbc-compare-tool), their source of truth: change them there, then copy them over and run the compare tests. They never import `can_toolbox` (`tests/test_dbc_compare_boundary.py`); `python scripts/check_vendored.py <checkout>` lists drift (exit 1; 2 when it could not check). Keep the names they import from `ui/widgets.py` compatible: `TextBinder`, `section`, `scrollable`, `dialog_buttons`, `NoWheelComboBox`, `DropLineEdit`.

Data
- `canlog` stays equivalent to python-can (frames) and cantools (signals). BLF objects it cannot represent are counted and reported, never dropped silently.
- `tests/golden/**` pins single-log behaviour (trace, export, workspace); never re-record it to make a change pass.
- Every open log is a source of one `Measurement`; trace, graph, statistics and Export show its merged build. Channels stay as logged: there is no channel mapping.
- A plotted signal follows its message, not a channel (`SignalRef.follow()`); a DBC assigned to one channel decodes only that channel, in the viewer and in export.
- `LogView.rows` stays in time order; the trace sort only changes what is displayed.
- `run_export` cuts once and hands the same `FrameTable` to every format; nothing re-reads the log. Signal formats need a DBC, and an export reads at most one definitions file.
- One model per concern: `SignalSet` for what the graph draws, `MarkerSet` (through `MarkerController.set_markers`) for markers, `DbcSet` for DBC assignments, `path_key` for the identity of a log's path.
- While a measurement runs, whatever changes the open logs waits for Stop.

Evidence
- Live capture is verified only on python-can's virtual bus and with mocks, Dataset export only with a mocked MATLAB. A run on Vector/PCAN hardware or a licensed MATLAB is separate evidence; never imply it.

## User documentation
`resources/help/user_guide.md` (shown by Help → User Guide) and its translation `user_guide_vi.md` are a **user manual**, not a change log or a design note. `README.md` is a short landing page; `CHANGELOG.md` and `docs/` hold history and maintainer detail.
- Write for someone using the app, in task order (open a log, read the trace, plot, export, compare). Name menus and buttons exactly as the GUI shows them (check `ui/` and `i18n.py`; there is no Workspace menu, those actions are in File). Give the steps and the result; skip how it works inside.
- A feature or fix updates the guide only when it changes what a user does or sees, and then in the section where a user would look for it, as a rewritten sentence or bullet. Never append a "new in version X" paragraph, and never document cosmetic or incidental behaviour (window title text, tooltips, colours, row banding, default widths, how a menu is ordered). If a user would not look it up or would notice it unaided, leave it out; a changelog bullet is the place for it.
- Keep out of the guide: architecture, class and file names, caches and algorithms, thresholds a user cannot set, test or CI facts, matching scores. Those belong in `docs/architecture.md`.
- Keep it short: one fact once, no repeated warnings. When adding a feature, look for text to merge or delete, so the guide does not only grow.
- Change the Vietnamese guide in the same PR, with the labels from `i18n.py` (`VI`, `SHELL_VI`). README and `about*.md` follow `~/.claude/rules/docs.md`; do not widen them.
- Write Markdown files with the Write or Edit tool, not shell heredocs: backslashes (`.\run_gui.bat`) get mangled.

Working rules live in the owner's global instructions.
