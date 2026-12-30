# Architecture

CAN Toolbox is a GUI-only PySide6 app. The application window is the log viewer; Export, DBC Compare and DBC Lookup open from its Tools menu. This file says how the parts work; what the app is for is in [AGENTS.md](../AGENTS.md) and settled choices are in [decisions.md](decisions.md). Read the section you need. Every tool drives a Qt-free engine that tests and `scripts/smoke.py` also call directly. Python 3.11+ is supported.

## Components and flow

| Module | Responsibility |
|---|---|
| `app_paths.py` | Resource lookup (source or PyInstaller bundle) and the folder searched for user configuration |
| `canlog/table.py` | `FrameTable`: columnar frames (time, ID, channel, DLC, flags) with one flat payload buffer |
| `canlog/blf.py`, `mf4.py`, `reader.py`, `csv_log.py` | Compiled BLF reader, the CSV reader and `open_log` for BLF, ASC, MF4, TRC, candump and CSV, every channel |
| `canlog/measurement.py`, `paths.py`, `missing.py` | Open logs merged into one time-ordered table, the one identity of a log's path, and files a workspace names that are gone |
| `canlog/search.py`, `condition.py`, `trace_sort.py`, `dbc_lookup.py` | The trace's search text (frame query or signal condition), signal conditions, the stable trace sort, and search in DBC files without a log |
| `canlog/bitrate.py`, `busstats.py`, `detail.py`, `events.py`, `markers.py` | Bus bitrates, channel statistics and bus load, everything about one frame, pinned events, markers |
| `canlog/warmup.py` | The Numba warm-up run after the window shows |
| `canlog/decode.py` | `MessageCodec`: vectorized DBC signal decoding, multiplexers included |
| `canlog/signals.py` | `SignalSource`: catalog of decodable messages per channel and cached per-message decode into `SignalSeries` (time, values, unit, value table) |
| `canlog/live_view.py` | `LiveView(LogView)`: `extend(snapshot)` works on the new frames only (pair codes, names, filter, per-message statistics, newest frame per message, bits per channel); `signals.decode_window` decodes only a time window while following |
| `canlog/live.py` | Live capture (Qt-free, python-can imported inside functions): `HardwareConfig` (hardware channel to CAN n, Vector/PCAN/virtual, listen-only by default) with `bus_kwargs` and `detect_channels`, `LiveBuffer` (append-only `FrameTable` read through zero-copy snapshots) and `Capture` (one thread per bus, 50 ms reorder window, PCAN boot-time anchoring, frames to the buffer and to a streaming `BlfWriter`) |
| `canlog/live_view.py`, `canlog/live_signals.py` | `LiveView` (a `LogView` grown in place by each snapshot: message statistics, newest frame per message and per-channel counters kept incrementally) and `LiveSignalSource` (keeps what it decoded of the newest 120 s and decodes only the frames that arrived since) with `live_channel_statistics`. `ui/logview/measurement_control.py` runs one online measurement: a single-shot timer takes the capture snapshot, grows the view and appends to the trace; the graph, statistics and status line follow at about 5 Hz, 1 Hz and per tick. The next tick is planned from a low priority event behind the repaints, `max(66 ms, cost of the last tick)` later, so at most half of the time goes into refreshing. Stop finalizes the BLF and opens it as a normal log |
| `canlog/export.py`, `blf_writer.py` | `select_rows`/`cut_table` (time range, trace filter, time base), `export_table` per format and `run_export` for one `ExportJob`: BLF (own writer, `BlfWriter`, which also streams batches for a live capture), ASC/MF4 (python-can), CSV, MAT frames, and MAT signals / Simulink Dataset through `blf_mat`; `frame_fields` is the shared `Frames` MAT layout |
| `canlog/workspace.py`, `refs.py` | Versioned JSON workspace (paths relative to the file) and the light `SignalRef` shared with the GUI; a ref with `AUTO_CHANNEL` follows its message and `signals.matching_channels` resolves its channel at decode time |
| `canlog/database.py`, `view.py` | Per-channel DBC lookup and single-frame display decode; `LogView`: time order, filters, find, fixed-position rows, statistics, and the rows and counts per message (`prepare_signals`: worked out by the load worker, kept across DBC changes) |
| `dbc_compare/core/parser.py` | Parse DBCs and reject duplicate message names, signal names and frame keys before dictionary loss |
| `dbc_compare/core/discovery.py`, `pairing.py` | Discover DBC files and select renamed file pairs |
| `dbc_compare/core/rename.py` | Score message and signal renames using the 0.6.7 detectors |
| `dbc_compare/core/comparator.py`, `models.py` | Compare entities, account for known inventory and record file diagnostics |
| `dbc_compare/report/excel.py` | Export a formatted workbook atomically |
| `dbc_compare/pipeline.py` | `compare_inputs` and `run_comparison`: the entry points the Compare tab, tests and smoke script share |
| `blf_mat/definitions.py` | The signal definitions model and its one set of rules (`Builder`), plus YAML, JSON and TXT read/write |
| `blf_mat/definition_tables.py` | The same definitions as a table: the Excel workbook (`Inputs`/`Outputs`) and the CSV file |
| `blf_mat/definition_dbc.py` | Against the DBCs: names that are not there (`check_references`) and the example made from them |
| `blf_mat/converter.py`, `mapping.py` | Turn definitions (or the DBCs alone) into a decode plan, decode a `FrameTable` through `canlog` and write MAT files or package Datasets through MATLAB |
| `blf_mat/options.py` | MATLAB discovery (`OptionError`) |
| `blf_mat/checks.py` | Non-destructive environment report; never starts MATLAB |
| `ui/logview/window.py` | `LogViewerWindow`: filter bar, File/View/Measurement/Tools menus (Export lives in Tools), docks, trace context menu, status bar and every log viewer handler |
| `ui/logview/panels.py`, `trace.py`, `tasks.py`, `dialogs.py` | Dockable filter bar and signal browser, trace table factories, `TraceModel`, the `Task` thread and the Export dialogs; DBC assignments live in `dbc_set.py` (`DbcSet`) and are edited in the `dbc_panel.py` dock, a CANoe-style Channels > CAN > channel > DBC tree |
| `ui/logview/log_set.py`, `log_entries.py`, `log_reads.py`, `source_control.py`, `logs_panel.py` | The open logs, their state and queued reads (`log_entries.py` and `log_reads.py` are Qt-free), the worker that reads them and the Logs panel |
| `ui/logview/signal_set.py`, `signal_panel.py`, `graph_pages.py` | What a Graphics tab shows, its signal list, and the tabs |
| `ui/logview/*_control.py` | One controller per concern: sort, condition, markers, measurement, sources, workspace, undo |
| `ui/logview/dbc_lookup_panel.py`, `find_field.py`, `export_dialog.py`, `hardware_dialog.py`, `bitrate_dialog.py` | DBC Lookup and the shared find bar, Export, Hardware Configuration and Bitrates dialogs |
| `ui/main_window.py` | Shell on top of the viewer: adds DBC Compare… to Tools, Settings/Help menus, settings migration, language propagation, close guard |
| `ui/tool_windows.py` | `ToolWindow`: one tool widget in its own window, geometry remembered per tool |
| `ui/compare_tab.py`, `ui/ecu_focus.py` | The DBC Compare widget with its own workers, progress and status, hosted by a `ToolWindow`, and its ECU filter; both vendored |
| `ui/graphics.py`, `graph_axis.py`, `axis_ticks.py`, `graph_markers.py` | The graph panel (pyqtgraph lanes and cursors), a lane's CANoe-style Y axis with its ticks, the marker strip and lines |
| `ui/theme.py` | `Theme` tokens, the stylesheet template they fill, the palette, SVG tinting and the light/dark switch (`ThemeManager`) |
| `ui/settings_dialog.py` | Language, theme and MATLAB in one dialog, plus the `matlab/executable` migration and the environment check |
| `ui/widgets.py`, `ui/app.py` | Shared widgets and text binding, entry point |

A tool widget exposes `title_key`, `subtitle_key`, `busy_changed`, `set_languages`, `is_busy`, `stop_workers` and `wait_for_workers`; `ToolWindow` turns those into a window title, subtitle and geometry. The shell disables language changes while any tool runs and asks before quitting while a worker runs. `MainWindow(settings=None, legacy=None)` takes both stores so a test never touches the installed app's preferences. Settings live in `QSettings("CanToolbox", "CANToolbox")`: languages at the top level, tool inputs under `compare/`, `blf/` and `logview/` (last log, DBC assignments as JSON), window geometry and dock layout under `window/` and each tool window's geometry under `tools/`. On first start `migrate_legacy_settings` copies the DBC Compare Tool 0.8.0 keys from `QSettings("DbcCompareTool", "DBCCompareTool")` without overwriting newer values or touching the old store.

`tests/test_engine_is_qt_free.py` imports every engine module (`dbc_compare`, `blf_mat`, `canlog`) in a fresh interpreter and fails if PySide6, shiboken6 or tkinter is loaded. The `engine` CI job installs everything except PySide6.

## DBC comparison

The `classic-v067` pipeline matches same-relative-path files first, then considers remaining files for rename pairing. Within each file pair it reserves equal frame keys, then equal message names, then applies the message rename detector. Within each message pair it reserves equal signal names and applies the signal rename detector to the remainder. Scores and thresholds are those of 0.6.7: DBC 0.55, message 0.60, signal 0.65 and event-like signal 0.55. A uniquely matching full signal-property set can be reserved before heuristic matching; ambiguity lowers heuristic confidence. Unmatched entities become Added/Removed. Cross-parent moves are not paired.

`compare_paths`, `compare_files`, `compare_folders`, `compare_manual` and `compare_databases` remain the comparator entry points. Direct file selection pairs the chosen files and aborts on a parse error. Saved manual DBC mappings are fixed constraints, including `None` for Removed and unreferenced NEW files for Added. Valid peers of failed fixed pairs are Not compared. Folder parse failures yield Incomplete reports with side/path/reason and Unknown inventory counts. ECU mapping is validated against every readable side.

`apply_ecu_focus(result, nodes)` filters rows after matching using the original OLD/NEW route context and one step of ECU pairing; coverage and diagnostics remain full-input. `write_excel_report(result, path, *, language="en")` localizes presentation only. `default_report_path(old, new)` places `compared_<old>_vs_<new>.xlsx` beside NEW. Export writes a sibling temporary workbook and replaces the destination only after a successful save.

## CAN log engine

`canlog` reads a log once into a `FrameTable` and decodes from it; the log viewer, Export and the MAT converter all use it. Timestamps are integer nanoseconds from the BLF header start time, so absolute times equal python-can's. Channels are numbered from 1 as in Vector tools (0 = unknown) and `dlc` keeps the raw DLC code.

`read_blf` follows python-can's `BLFReader` object layout (CAN_MESSAGE, CAN_MESSAGE2, CAN_FD_MESSAGE, CAN_FD_MESSAGE_64, CAN_ERROR_EXT) but scans decompressed containers with a Numba kernel (about 13 times faster on a synthetic 1M-frame log). Remote frames carry no payload, like python-can. Other object types (markers, app text, LIN, Ethernet) are counted in `BlfInfo.skipped_objects` and reported, never silently lost. Kernels release the GIL; Numba caches compiled code on disk from a source checkout, while the frozen exe compiles them in `warm_up()` on a background `Task` once the window shows (`CAN_TOOLBOX_WARM_UP=0` turns it off; tests do). zlib containers inflate on a small thread pool (zlib releases the GIL) and are scanned strictly in file order, so objects straddling containers and the output stay as before. `mf4.read_mf4` reads MDF4 bus logging through asammdf column by column (no `Message` per frame) and reproduces python-can's `MF4Reader` + `frames_from_messages` bit for bit, float time arithmetic included, for every file whose groups have non-decreasing time stamps (another group is sorted here, left as it is by python-can); non-CAN bus objects are counted and reported. ASC goes through python-can.

`open_log(path)` reads the file with every channel and `LogFile.channel_counts` counts the frames per channel. There is no on-disk frame cache: it was removed after 2.4.0 because reading the file is fast enough. `app_paths.remove_legacy_cache()` deletes the folder 2.4 wrote (`legacy_cache_directory()`), once per session on a background `Task`; drop it in a later release. A new DBC set is attached to the logs in memory; no log is read again for it. A workspace's old `channels` list is reported in `Workspace.legacy_channels` and ignored.

`MessageCodec.decode` extracts all requested signals of one message for many frames at once. It reproduces `cantools.Message.decode(..., decode_choices=False, allow_truncated=False)`: a short frame or an undefined multiplexer value drops the whole frame for that message. `tests/test_canlog.py` and `tests/test_blf_engine_equivalence.py` hold python-can, cantools and the former per-frame converter as oracles.

`open_log` dispatches on the suffix: `.blf` to the Numba reader, `.csv` to `csv_log`, and `.mf4` to `mf4.read_mf4`, and `.asc`, `.trc` and `.log` to `can.LogReader`. `csv_log` reads the columns `export.py` writes (`Time, Timestamp, Channel, ID, Extended, Dir, Type, DLC, Length, Data`), so a cut opens again; a file carrying python-can's own header goes to `can.LogReader` instead, the CANedge/CANsub header (`TimestampEpoch;BusChannel;…;DataBytes`, semicolons) to `read_css_csv`, and any other header is refused. ESI is not in those columns and does not survive the round trip. candump and TRC name their bus instead of numbering it, so `frames_from_messages` gives each name a channel number of its own in first-seen order.

## Log viewer

### Layout and panels

- The first screen is Graphics with its signal list beside it and the Trace in a window of its own (`trace_dock`, View → Trace; `_place_panel` lays it along the bottom of the main window the first time, and it can be dragged into the left or right column). It carries the filter bar above the view: one search field whose text `canlog.search.parse_search` classifies as a frame query or a signal condition, a Filter toggle that switches between filtering the trace and stepping through matches, a Filters menu for channel, source, direction and error frames, and the Mode and Time combos.
- Every other panel — Logs, DBC Files, Markers, Statistics, Log Info and the Signal Browser — is a `QDockWidget` too and also floats and starts hidden: `open_panel` shows it as a window of its own, cascaded from the main window the first time, and the user can drag it into the left or right column. A restored floating panel that is off every screen is brought back (`fit_on_screens`).
- Every dock is allowed only left or right (or floating), so nothing takes the graph's height, and the menus' shortcuts are added to every dock so they work from a floating panel (`STATE_VERSION` 7 resets a layout saved by an older version once).
- View → Layout has Normal (the signal list beside the graph, resizable) and Graphics Focus, which hides only the list and gives its width back afterwards (`SignalListSpace.set_focus`); neither moves the Trace.
- A window narrower than `COLLAPSE_WIDTH` hides the docked panels (never the Trace) and brings back the ones it hid.
- Dock title bars are `logview/dock_chrome.PanelChrome`, one per dock: docked, the bar holds the title, the float button and close (only the float button when the dock is one of several tabs, since the tab names it); floating, the dock keeps the system frame, so moving, resizing and double-click redock stay native, and a **Dock** row sits inside it. Ctrl+Shift+D toggles the panel that has the focus. Custom title bars are removed before `restoreState`, or a panel saved floating would come back shifted.
- A laptop screen: the window opens at `initial_size` (inside the screen) with `MINIMUM_SIZE`. `FilterBar.fit` moves controls into its overflow menu in the order of `_steps` before the row scrolls; a Show button with filters on is the last to go. `TraceView.fit_columns` sizes Time, Name and Data (Data never under eight bytes, the Name column narrow without a DBC) and leaves a column the user resized alone; the pinned table follows the trace's widths. `SignalListSpace` collapses a tab's signal list while it lists nothing and restores the width it had.
- View → Reset Panel Layout (`reset_panel_layout`) puts docks and graph splitters back to what a new window builds. It changes layout only, not data, column widths or the window's geometry.
- A load opens no panel. What to do next is one value: `_guidance_facts` collects what the measurement and the delivered worker results already say (nothing is read or decoded for a hint), `logview/guidance.py` (no Qt) turns it into a state with its text, buttons and busy bar, and the empty graph draws it. Success ("matches") needs an applied database that describes a data frame of the log on its channel; an assignment alone proves nothing. `_update_next_step` refreshes it, the status bar summary (active logs, channels, frames of the measurement, not of the filtered trace) and the **Warnings** button, which stands in for Log Info while it is closed.
- Toolbar icons come from `resources/icons` through `theme.icon`, re-tinted on every theme change.
- Drag and drop: the preview and the drop read one plan, so they cannot disagree. For files, `logview/drop_plan.plan_files` (no Qt widgets) sorts the paths into workspace, logs, DBCs and rejected with a reason (live measurement, busy window); signals and messages go through `_plot_state` / `_message_refs`, DBC targets through `DbcSet.split` / `can_assign`, leaving the sample through `SampleControl.would_leave`. `ui/drop_preview.DropPreview` is the overlay on each target; it is transparent to the mouse, so the drop still reaches the widget under it, and it clears itself on leave, drop and Escape.
- The strip between the filter row and the Trace follows the same pattern: `_trace_facts` collects, `logview/trace_summary.py` (no Qt) words it (what a row is, the restrictions in force, matched against total frames, why something asked for is not shown) and `TraceStrip` draws it. A restriction's link calls the `FilterBar` method that owns that state; the strip keeps no filter state of its own. A condition that is being evaluated or has failed claims no match count.

### Sample data

- **Explore sample data** (`logview/sample_control.py`) is offered only on an empty session (nothing assigned, open, pending or plotted). The exe bundles the two files of `app_paths.SAMPLE_FILES` from `examples/sample` (`scripts/build.py` stops when one is missing); `materialize_sample` copies them to `%LOCALAPPDATA%\CAN Toolbox\sample` first, so that no path into the exe's temporary `_MEIPASS` folder is ever stored, and a saved sample workspace restores them again before it looks for missing files.
- A path inside that folder is a sample path: it stays out of the last log, Recent Logs, the remembered DBC assignments and export folders, and opening or adding any other log, or starting a measurement, leaves the sample first (DBCs the user added are kept).

### Open logs and reading

- `LogSet` holds every open log (`LogEntry`: the `LogFile` it was read from, whose path is the entry's path and cannot disagree with its frames, the `LogView`, its `SignalSource` and a series cache) and the active one, which `view` and `source` read, so the trace, the graph and the status bar follow it; one `LogDatabase` is given to all of them.
- `LogViewerWindow` reads a log on a `Task` thread (`load_view`: `open_log`, stable time sort, `LogDatabase.load`) with progress and cooperative cancel, then hands a `LogView` to `TraceModel`; further logs queue behind it.
- Each read is a `SourceRead` fixed when it starts (`log_reads.py`: path, offset, DBC snapshot, and the Add or Locate intents of its path); its result is applied only while it is the running read, and closing the log withdraws it, so a result cannot land on another log's entry or bring a closed log back.
- Whether two paths are one log is decided in one place, `canlog/paths.py` (`path_key`: absolute, normalized and case-folded where the file system ignores case); the open logs, the read queue and its intents, the workspace restore and pinned events all compare through it, while displayed and saved paths keep their spelling and an open log keeps its own spelling when it is read again.
- The window stays busy (`Task.active`) until a worker's `finished` has been delivered, not just until its thread ends.
- Cancel is cooperative: it is asked between read batches, merge steps and DBC files. Sorting and one DBC file run to
  their end, shown as **Cancelling…**; after the read the bar turns to activity (`Task.stage`). Closing the window drops
  everything queued (`SourceController.drop_waiting`) and waits for the main worker without a time limit, because
  destroying a running thread aborts the process.
- Opening a workspace first asks about the DBC files and logs it names that are no longer there (`canlog.missing.find_missing`, `MissingFilesDialog`; `apply_replacements` returns the workspace with the chosen files, a replaced workspace stays unsaved), then sets the DBCs, loads every log it names and restores filters, groups, plots and cursors once the views exist.
- Tests that wait on these threads must release the GIL (`time.sleep`), because `QTest.qWait` holds it and starves imports and JIT compilation on the worker.

### Graphics

- The Graphics tabs are `GraphPage`s (`ui/logview/graph_pages.py`: a `SignalSet`, its `SignalPanel` and its `GraphPanel`) on a `QTabWidget`; `window.graph`, `.signals` and `.signal_panel` are the page on screen, only that page decodes and draws (a hidden page just notes `stale`), the series cache is shared by all pages, and markers are shared, and while View → Sync Time and Cursors Between Tabs is on (the default, and always during a measurement) a tab taken into view takes over the time range and cursors of the one left; off, each page keeps its own. The workspace stores one `GraphicsPage` per tab, and writes `sync: false` and a page's own `cursors`/`measure` only then, so the format number is unchanged.
- Copying or moving between tabs (`SignalSet.take`) keeps groups, colours, ticks and Y ranges; a signal the destination already lists stays in the source on a move. A drag from a list onto a tab header asks Copy Here, Move Here or Cancel; a drag from elsewhere switches to the tab and plots.
- Each panel has its own search (signal or group name): it hides rows and narrows what the list's commands act on, never what is drawn.
- `SignalSet` holds what the graph draws: groups, per-signal visibility and a colour fixed when a signal is added.
- Undo Remove (`logview/undo_control.py`, newest `UNDO_LIMIT` removals) records only what the user removed: `SignalSet.delete` emits a `Removal` (the objects and their positions) that `SignalSet.restore` puts back, and `MarkerController` hands over the removed user markers, which `MarkerSet.restore` adds back through `set_markers` on the current time base. `remove`, `delete_group` and `clear` are the app's own and record nothing. New/Open Workspace (and a deferred workspace restore) empty the history; closing a tab drops its steps. Ctrl+Z in a text field stays with the field, which takes the key first.
- In Ctrl+click plot mode the panel selection replaces the visibility flags and every checkbox is ticked and inert.
- On an open log every ticked signal is drawn. Only while a measurement runs `SignalSet.limit` is `MAX_SIGNALS` (20): further signals stay listed and unticked (every path: add, message, tick, plot mode, workspace restore) and `capped` becomes the status line and graph notice.
- Lanes are virtualized: a lane is at least `LANE_MIN_PX` high, `GraphPanel` builds plots only for the lanes in view plus `LANE_BUFFER`, reuses them as the lane scroll bar (or Shift+wheel) moves, and keeps range, cursors, Y ranges and markers in its own state rather than in the plots. `SignalAxis` thins its numbers to the text height (`axis_ticks.number_ticks`).
- The Signal Browser's plot button and membership mark are painted by one item delegate (`signal_tree.py`), from a `{ref: drawn}` map the window hands over on every graph refresh (`_mark_listed_signals`), so painting a row never searches the `SignalSet`; the button and Enter emit the same `signal_activated` as a double-click, into `plot_signal`.
- A tooltip that names a key takes it from the bound action (`widgets.with_shortcut`); no translated string carries a key of its own.
- Graphics decode a message once per channel (`SignalSource` cache) on a decode `Task` (`decode_series`), one at a time: every entry in the signal list is queued, ticked or not (also unticked, in Ctrl+click plot mode, or scrolled out of view, so the panel shows the values of every row), `series_for` only reads `LogEntry.series`, and a result whose `SignalSource` was replaced meanwhile (reload, DBC change) is dropped and asked again; `SignalSource.has_signal` checks a ref without decoding; each curve has `stepMode="right"`, peak downsampling and clip-to-view, and the lanes are X-linked to the first one in view.
- `show_lanes` is incremental: lanes are `_LaneView`s keyed by signal-list entry, so adding, hiding, reordering, removing or scrolling creates, drops or re-rows only the plots that change, and a full rebuild happens only for theme or line-width changes, always keeping the range.
- Each `LogEntry` keeps its graph range and cursors while another log is active.

### Cursors and time axis

- The graph has one cursor mode, `none`, `one` or `two` (`GraphPanel.set_cursor_mode`, reported by `cursor_mode_changed`): the window's Cursor and 2 Cursors buttons are an exclusive-optional action group, and switching a cursor on brings it to the middle of the visible time range — t2 to a tenth of the span beside it, so the two lines stay apart — while the width of both lines is `graph/cursor_width`.
- The readout of the times (`cursor_readout_text`, decimals from Settings → Settings… (Trace)) is one line whose width is reserved from the widest text it can show, and its row is chosen only when the panel is resized or a setting changes, so a moving cursor never shifts the canvas under the mouse.
- The panel shows Signal, C1, C2 (the value-table name where there is one, without the unit), Δ (C2 − C1) and Unit; y (the bare number at cursor 1), Min, Max, Mean and Std are chosen from the header menu. A missing value is a dash, never zero. `SignalSet.selection_changed` reports a plot-mode selection on its own, because the `changed` signal rebuilds the panel and a model reset clears the very selection it would report.
- The value of a lane at a measurement cursor shows in `GraphPanel.cursor_label`, a scene `TextItem` that ignores the mouse, once the mouse rested `CURSOR_LABEL_DELAY_MS` within `CURSOR_LABEL_PX` of a shown cursor line; a cursor move, a range change or a lane rebuild hides it.
- The time axis is CANoe-like: `set_time_bounds(duration, fit_limit)` puts `setLimits` on every lane (inside the log plus 2 % padding, `maxXRange` = the fit limit), `show_initial(window)` opens a log on its last `graph/initial_window_s` seconds with cursor 1 on the last frame, `fit_x()` shows at most `graph/fit_limit_s` around the view centre, `fit_y()` rescales each plot over the visible time range (the sample before the window counts, because values are held), `fit()` does both and `zoom(factor)` scales around cursor 1.
- Each lane disables x auto-range: re-slicing the visible data on every range change used to widen the range again, a loop that ran until a mouse click switched auto-range off.
- A horizontal scroll bar (milliseconds) mirrors the range; `range_changed` to the signal panel is coalesced through a zero-timer.

### Trace model

- `TraceModel` is a flat `QAbstractTableModel` shown in a `QTableView` (`TraceView`, which paints the rows itself, see Trace painting): `TraceLayout` (Qt-free, sorted expanded positions plus prefix sums) maps flat rows to (frame position, signal index), so building the trace costs the rows on screen, not the frames in the log; a `QTreeView` asked Python for `index`/`hasChildren`/`rowCount` of every top-level row on reset (81 s for 3M frames).
- A frame a DBC describes expands into its decoded signals (inserted rows; the view draws the arrow and indent), decoded on expand and cached per frame.
- **Chronological** lists `view.rows`; **Fixed position** lists one row per channel/ID at cursor 1: `LogView.fixed_index()` builds a `FixedIndex` once per filter, only in that mode (rows grouped by channel/ID with a Numba counting sort over the dense `pair_codes` that `LogView` assigns in one hash pass, one combined search key when it fits in int64, else a per-row search) and `rows_at(t)` returns the newest frame per row plus a `present` mask; `TraceModel.update_rows` swaps frames under stable rows with `dataChanged` (a layout change only when an expanded multiplexed row changes its signal count), so expansion and selection survive a cursor drag.
- `position_at_time` searches the cached `row_times`.
- Cursor 1 drives the trace.
- In Fixed position a trace click does not move the cursor (Set cursor here does); in Chronological a selected row moves cursor 1 and cursor 1 selects the frame at it, guarded by `_syncing_trace` so the two never echo.
- A filter or mode change collapses expanded rows.
- Statistics run on a second `Task` when their dock is shown.

### Search and DBC Lookup

- Find searches the listed rows (every filtered frame in Chronological).
- The trace's search field is a `FindField` (also the DBC Lookup bar): its Match case, Whole word and Regular expression buttons are parsed into `FrameQuery(match_case, whole_word)`, and a name term (or the regular expression) is looked for in the message name, its signal names (`LogView._signal_names`, from `LogDatabase.signal_names`; `LiveView` fills them as new messages appear) and, for a regular expression, the ID text; IDs and ranges ignore both options.
- A workspace stores `filter_case` and `filter_word` only when on.
- A DBC assigned to a channel wins over one assigned to all channels, then assignment order.
- DBC Lookup (`dbc_lookup_panel.py`, Tools → DBC Lookup…, a `ToolWindow` that opens maximized, not a dock) searches what the DBC files of `DbcSet` define, with no log: `canlog/dbc_lookup.py` indexes every message and signal into `LookupRow`s on a `Task` (one row per signal, a message without signals is one row; the fields of a row are what a query looks in: names, ID in hex and decimal, comments, unit, value table, nodes, attributes) and `search` applies a `Query` (case, whole word, regex; a bad pattern is a `QueryError`, never an empty result) returning `Hit`s that work out their matched spans only for the rows a view draws (a joined `haystack` per row filters first).
- The results table shows signal, message, ID (hex and decimal), unit, DBC file and channel; the details beside it hold only what the table does not, the value table getting its own pane.
- The panel keeps no list of files of its own, reads them only once opened (`activate`) and again when the `DbcSet` or a file on disk changes, and `FindField` is the editor-style bar (Alt+C, Alt+W, Alt+R).

## Rules that are easy to break

- The graph draws the lanes `SignalSet.lanes()` computes: groups, their layout (separate lanes or one lane), visibility, Y ranges and colours. The panel and the plots read that one model.
- `matching_channels` resolves a following ref at decode time to the lowest channel whose DBC describes the message (ID and name). A pinned ref (a real channel) decodes that channel only: bus load, conditions (`CAN1::`) and engine callers use it.
- Every source of a measurement shares one `LogDatabase` and keeps its own `FrameTable` as read; one enabled source is shown as is, without a copy.
- The trace sort is a display permutation (`canlog/trace_sort.py`, driven by `sort_control.py`): export, statistics, Find and conditions use `LogView.rows`, and the natural order (Time ascending) is what golden tests pin.
- Markers are one immutable `MarkerSet` (no numpy at import) owned by `marker_control.py`. Markers stored in a log are read from it again, never saved in a workspace. BLF global markers (object 96) are parsed, not dropped.
- Pinned events are `EventKey`s (source path, channel as shown, message key, the source's own time stamp), found again with `find_event` after any rebuild; the pinned strip is a second `TraceModel` fed by the window.
- The marker strip is a plain `QGraphicsWidget`, not a `PlotItem`, and an event filter on the canvas reads its mouse: a second `PlotItem` linked to the lanes crashed Qt intermittently on Windows (access violation while lanes were rebuilt).
- Expand All never decodes frame by frame: `canlog.database.signal_counts` counts the signals per kind of frame on a worker, and `TraceModel` decodes only the rows it draws (an LRU of `DECODE_CACHE` frames).
- While an online measurement runs, the window shows the capture's `LiveView` and signals decode only the newest window (`LiveSignalSource`); on Stop the capture's BLF becomes a source like any log.

## Trace painting

`QTableView` asked `TraceModel.data` about 2,000 times per repaint of a screen of rows (15 ms for 16 rows of 9 columns, of which a delegate that draws nothing still took 8-9 ms). `TraceView.paintEvent` draws the visible rows from one `RowRecord` per row (texts, colour, which columns are mono, marker background, arrow, reference, changed bytes), built by `TraceModel.row_record` from the same functions `data()` answers with, so a cell is formatted by one piece of code. The view keeps at most two screens of records and drops them all on any model change signal (reset, layout, data, rows inserted, removed or moved), theme, font or style change; a repaint with nothing changed builds none and calls the model not at all, scrolling one row builds one. `QTableView` stays the base: selection, keyboard, drag, header, scrolling, hit testing and accessibility use the model, and `data()` stays complete because copy, export and tests read it. No `import` runs in what is called per cell: the engine names are bound once, when a view is set (`_Engine`). `tests/test_trace_paint.py` pins the record against `data()`, the work counts and the drawn states.

## Graph drawing order

The grid is painted by the axes, which pyqtgraph puts above the view box; `GraphPanel` puts them behind it, so the grid (opaque in this look) never covers a curve, cursor or marker. The axes still get the mouse. The name always runs up its own strip at the left edge of the axis and is cut with an ellipsis in a low lane; the lane's tooltip has it whole.

## Command palette

`ui/logview/command_palette.py` reads the window's menus and graph toolbar actions each time Ctrl+K opens it (a menu heading made with `add_menu_heading` becomes part of the path), then the signals of the log's DBC catalog, and matches all words without case or accents (at most 50 results).

## Export

- The dialog shows the definitions card only when a signal format is ticked, and its summary counts the frames with `canlog.export.select_rows`, the selection `run_export` itself cuts with.
- Export runs on the same `Task` as loading, on any open log. `ui/logview/export_run.py` reports one run: the format
  being written (`run_export(stage=...)`, with a frame count for the frame-by-frame formats only) and, when it is
  cancelled or fails, the files already complete (`file_callback`).
- A file is complete or absent: every writer saves beside its target and moves it into place; the MAT files of one signal
  format are moved together, and a Dataset is copied from the MATLAB scratch folder, which may be on another drive.
  Cancel is asked while frames are written, between decoded messages, before a move and while MATLAB runs; a
  `savemat` call cannot be interrupted.
- `write_blf` mirrors the reader's object layouts (CAN_MESSAGE, CAN_FD_MESSAGE_64, CAN_ERROR_EXT) in 128 KiB zlib containers, floors the header start to the millisecond and carries the remainder in each object's nanosecond offset, and writes through a temporary file.
- Non-CAN objects counted by the reader are not copied; the export result reports them.
- ASC and MF4 go through python-can (MF4 needs asammdf); BLF uses the Numba reader.

`run_export(view, job)` cuts once and writes every format of one `ExportJob`. Frame formats are written by `export_table`; `signals` and `dataset` hand the cut `FrameTable` to `converter.convert` as a `SignalExport`, so the log is never read twice and a range or trace filter applies to decoded signals as well. The converter resolves each signal with the same `LogDatabase` and `matching_channels` as the viewer, so a message on several channels is exported from the lowest one, with a warning. Before anything is written, a signal format needs a DBC, the definitions file is loaded and `check_references` compares its CAN signals and messages with the DBCs: unknown names raise `UnknownReferencesError` unless the job has `accept_unknown`, which the Export dialog sets after asking. numpy, scipy, Numba, cantools, openpyxl and PyYAML load on the first export so the window opens quickly.

One file holds the definitions (`definitions.load_definitions`: Excel, CSV, YAML, JSON or TXT); there is no merging of two sources and no file picked up from the application folder. Without one, `mapping.infer_dbc` makes an interface per DBC message. Only signals feeding an element are decoded. Each passes CAN decode, the Value Map, the AST-validated `formula` and a MATLAB-like datatype cast. Duplicate timestamps keep the last value; input elements of a definitions file get a zero sample at time 0. The Dataset format writes raw MAT files, generates one MATLAB script and runs `matlab -batch` once without a console window.

Engine log text stays English in every tool; the GUI chrome and the Excel report are localized.

## Theme

`ui/theme.py` is the only module that names a colour. `Theme` holds the tokens; `LIGHT` and `DARK` fill them, and `stylesheet(theme)` substitutes them into one `string.Template` (`$token`, so CSS braces stay untouched). `configure_appearance(app, mode)` sets the Fusion palette and the stylesheet, where `mode` is `system`, `light` or `dark`; `system` follows `QStyleHints.colorScheme()` and re-applies on `colorSchemeChanged`. Widgets that paint themselves — the trace's error and remote rows, and `GraphPanel`'s background, axes, curves and cursors — read `current_theme()` or connect to `manager.changed`. Bundled SVG indicators are recoloured per theme into the temp folder, because Qt stylesheets can only point at files. `tests/test_theme.py` fails on a hex colour anywhere else under `ui/`.

## Verification

```powershell
$env:PYTHONPATH = "src"
$env:QT_QPA_PLATFORM = "offscreen"
python -m pytest -q
python -m ruff check .
python scripts/smoke.py --gui
python scripts/evaluate_pairing.py --benchmark
```

`-m gui` selects the Qt tab tests. The smoke script compares the bundled examples and converts a synthesized BLF to MAT three ways; it never launches MATLAB. Dataset tests mock MATLAB, so a Dataset export still needs a manual run against a licensed MATLAB. The pairing benchmark is synthetic and does not claim production-data accuracy or machine-independent timing.

## Speed budgets

`tests/perf_budgets.json` holds the limits, each with a value for the owner's PC and one for CI (`<name>_ci`, used when `CI` is set); `tests/budgets.py` reads it and fails on a missing or invalid entry. Only the owner changes them: `.claude/hooks/guard_paths.py` denies edits, and the `perf-budget-lock` workflow fails a PR that changes the file without the label `perf-budget-approved`.

- `tests/test_perf.py` times the inside of the online measurement's ticks (no painting) with `tests/live_fake.py`: a window on a fake capture of 400 messages, 20 plotted signals, 500 new frames a tick. `live_second_ms` is 15 ticks, `live_tick_max_ms` the slowest kind of tick.
- `python scripts/bench_load.py --frames 1000000 --expand --busload --check` holds the log load path to its targets (exit 1 missed, 2 not measured); `--live --check` does the same for the measurement and prints paint times too.
- CI runs both in the `app` job; a skipped performance test fails it.
- The numbers come from a synthetic load, not from Vector or PCAN hardware, and vary with the machine.

`ui/watchdog.py` records a UI thread that stops answering for more than 200 ms in `%LOCALAPPDATA%\CAN Toolbox\ui-stalls.log` (stack as file, line and function; 256 KB, then `.1`). Only `ui/app.py` turns it on; opening or closing hardware may appear in it.

## Build and release

`python scripts/build.py` creates the one-file Windows executable `dist/CanToolbox.exe`, with the version, product name and copyright in its Properties → Details; it is the only distributed artifact, so runtime dependencies are not size-constrained. The bundle includes only dated release history for **Help → Release note**. `scripts/release_check.py` checks release metadata and changelog consistency. The release workflow tests, smoke-tests, builds and starts the executable from `main`; the release asset is named `CanToolbox-<version>.exe` after the workflow has checked the exe's version; publishing requires an explicit release action.
