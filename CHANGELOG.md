# Changelog

Everything worth knowing about a new version, written for the people who use the tool.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Version numbers
follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html) with one exception: a minor
release may change a file format or remove an option, and its entry then says so; a new major
version marks a redesign of the app. Entries land under `## [Unreleased]` as they are merged;
cutting a release moves them under a version heading with its date. See [Build and Release](docs/architecture.md#build-and-release)
for the procedure.

## [Unreleased]

### Fixed

- BLF export now stops if a recovery file already uses the temporary name. Recover or move that file before retrying.
- DBC Compare marks empty folders incomplete and keeps gateway changes with no visible matching original.

## [2.17.0] - 2026-12-30

### Added

- An open log draws every ticked signal: lanes keep a readable height and scroll (scroll bar or **Shift**+wheel).
  A running measurement still draws at most 20.
- Search the signal list by signal or group, copy, move or drag signals between Graphics tabs, and duplicate a tab.
- **View → Layout → Graphics Focus** (**Ctrl+Shift+F**) hides the signal list; **Normal** brings it back.
- **View → Sync Time and Cursors Between Tabs** (on by default) can be switched off to give each tab its own.

### Changed

- Trace keeps its Windows title bar after undocking, so you can move it to another monitor and maximize it.
- The signal list shows **C1**, **C2**, **Δ** and **Unit**, with the unit no longer repeated in each value.
  **Min** and **Max** are now off; switch them on from the column header. A saved column choice is kept.
- The Export dialog sums up what will be written and shows the definitions file only for signal formats.
- Light and dark themes use indigo controls, distinct panel and toolbar backgrounds, and a new signal palette.

## [2.16.0] - 2026-12-28

### Added

- **Explore sample data** on the empty screen opens a built-in log and DBC with VehSpeed and EngSpeed plotted, offline.
  **Sample data — Close** in the status bar returns to an empty session; opening your own log closes the sample.
- The trace says what a row is and lists the filters in force, each with a **✕**, and **Clear all filters**. A filter
  that matches nothing, an expression that cannot be used, switched-off logs and a failed read are said above the trace.
- Plot a signal in one click from the Signal Browser (a button on its row, or **Enter**), with a mark on the signals the
  active Graphics tab already lists. A ring marks one that is listed but not drawn.
- Tooltips show the current keyboard shortcut.
- A float button on every docked panel and **Dock** in the floating window; **Ctrl+Shift+D** does the same from the
  keyboard.
- While you drag files, signals or messages, the target says what releasing them will do: which logs open and which
  stays active, the channel a DBC goes to, what is plotted, and why something is left out. Files left out of a drop are
  also listed in Log Info.
- Signals and messages can be dropped on the empty graph.
- **View → Undo Remove** (**Ctrl+Z**) brings back removed signals, groups and markers where they were.
- **View → Reset Panel Layout** puts the panels back as in a new window and keeps your logs, signals, tabs and markers.
  **View → Find → Clear Trace Filters** drops every trace filter.

### Changed

- The status bar says which format an export is writing, shows activity instead of a stalled bar while a log is
  prepared, and says **Cancelling…** until the step under way has ended. **Cancel** on a read also says how many queued
  files were not opened; on an export it leaves queued logs to be read.
- **Default All Y** moved to **View → Graphics**, next to **Fit X** and **Fit Y**.
- A drag that would do nothing (signals already listed, a DBC already on that channel, a log during a measurement) is
  refused under the mouse.
- **Log Info no longer pops up after a load.** The status bar shows the active logs, channels and frame count (click it
  to open Logs), and **Warnings: N** opens Log Info when something was skipped or failed.
- The empty graph says what to do next for what is actually there (reading, DBC loading, DBC problem, no matching
  message, hidden signals), with a button for it. It no longer offers signals before a DBC is known to decode the log.
- **Laptop screens fit.** The window opens inside the screen; a narrow Trace moves filter controls into a menu; the
  Name column gives its room to the data bytes (columns you resize keep their width); and an empty signal list leaves
  its room to the graph.

### Fixed

- A MAT or Simulink Dataset export that fails or is cancelled no longer leaves a half-written file or destroys the one
  it was replacing, and the app names the files that were completed.
- **Cancel** now stops a MAT signals or Dataset export while it decodes.
- A Dataset export to another drive than the temporary folder no longer fails.
- Quitting during a task no longer starts the next queued log, and waits for an export step that cannot be interrupted.
- The status bar no longer names the last session's log before anything is open.
- Closing the window while a long Trace sorts waits for the sort instead of risking a crash.

## [2.15.2] - 2026-12-25

### Fixed

- **MAT signals and Simulink Dataset mixing CAN channels.** With a DBC on **All channels**, a message logged on two
  channels was written as one series with the values of both. It is now exported from the channel the graph draws (the
  lowest one), and the export says so. Export again any file made from such a log.
- **MAT signals and Simulink Dataset with one DBC on several channels.** Only the last channel was decoded; signals found
  only on another one were written as 0. A DBC on a channel now also wins over one on **All channels**, as in the viewer.
- **A live recording lost when it could not be finished.** If the last write or the rename failed (disk full, file in
  use), the whole recording was deleted. It now stays as `<name>.blf.tmp` with everything written so far; rename it to
  `.blf` to open it. This also holds when writing fails during the measurement.
- The status bar tells how many warnings an export has.
- **A DBC file that cannot be read looked loaded.** The status bar now says "DBC files not read" and DBC Files shows the
  file in red with the reason. When it was the only DBC, not even Log Info named the error after opening a log.
- **Expand All jumped to another time** when the selected frame was far down a long trace.
- **Sorting or filtering the trace selected another message** when several frames share a time stamp.
- **Cursors beyond the end of the log.** Unticking a long log left t1 and t2 at times the remaining log does not have.
- **Export between the cursors** is offered on a Graphics tab without signals too, and a range of `nan` or `inf` is refused
  in the dialog instead of failing the export.
- **Reload (F5)** no longer takes the focus from the search field and scrolls the filter row.
- Opening or reloading a long log no longer sorts its frames by message on the window's thread (2 million frames: the
  window stood still for 0.4 s on every reload, now under 0.1 s).
- Statistics marks its tab "Messages (filtered)" while the trace filter leaves frames out of the counts and cycle times.
- Ctrl+= zooms in like Ctrl++, the mode and time lists of the trace show their whole text, and the buttons of questions
  are translated.
- `run_gui.bat` stops and names what to install when `.venv` is older than `pyproject.toml`.

## [2.15.1] - 2026-12-23

### Fixed

- **DBC Lookup search that did nothing.** A search that failed left the previous list on screen with no message; it now says
  "Search failed" and why. **Enter** searches at once, and letters an input method is still composing count as typed.
- **Signal names mixed with value texts in low graph lanes.** The name always runs up the left edge of its lane, in its own
  column, and is cut with … when the lane is low; hover the axis for the whole name.
- **Building the exe in an outdated environment.** `scripts/build.py` now stops and lists every dependency of
  `pyproject.toml` that is missing or has the wrong version (2.15.0 added `regex`; an exe built without it could not
  search DBC Lookup).
- **MF4 channel numbers in an exe built from source.** python-can 4.7 numbers MF4 channels one higher (CAN 1 became
  CAN 2), so it is no longer accepted.

## [2.15.0] - 2026-12-18

### Added

- **A find bar for the trace.** The trace's search field has **Aa** (match case), **ab** (whole word) and **.\*** (regular
  expression) inside it, like a code editor's, and a name now also matches the **signals** of a message: `EngSpeed`
  filters or finds the frames of the message that carries it. Changing a button applies it at once; workspaces keep them.
- **DBC Lookup.** **Tools → DBC Lookup…** opens a full-screen window that searches every message and signal of the DBC files in **DBC Files**, with no
  log open, through a find bar like a code editor's: **Aa** (match case), **ab** (whole word) and **.\*** (regular
  expression). It looks in names, IDs (hex and decimal), comments, units, value tables, nodes and attributes, highlights
  what matched, and shows the details of the selected signal. Search all files or one; **Add to Graph** draws a signal
  that is in the open log. A regular expression that would run for ever on a DBC is stopped with a message (a new
  dependency, `regex`, limits its time).

## [2.14.1] - 2026-12-17

### Fixed

- **Values after changing Graphics tab.** **Value**, **Min** and **Max** no longer stay empty for a signal added on
  another tab, and every row of the signal list shows them, also in Ctrl+click plot mode and past the 20 drawn signals
  (a long list now takes longer to decode; a running measurement still decodes only the drawn signals of a list past 20).

## [2.14.0] - 2026-12-17

### Added

- **CSV signal definitions**, a **Message** column that picks which DBC message a CAN signal is decoded from, a
  **Use a definitions file** switch, and a check that lists CAN signals and messages the DBCs do not have before
  anything is exported. Example files explain their columns and rules in Excel (**Help** sheet), YAML and TXT.

### Changed

- **One signal-definitions file (breaking).** **Mapping config** and **Excel template** are one field that takes
  Excel, CSV, YAML, JSON or TXT; **Export example…** writes a file from your DBCs. **Status Mapping** is now
  **Value Map**, written `CAN=model`, and the constant key `value` is `constant`. Outputs apply Value Map, Formula and Constant like
  inputs. Files written for earlier releases are refused: start again from **Export example…**. A
  `signal_mapping.*` file beside the app is no longer read.
- **MAT signals and Simulink Dataset need a DBC.** Use **MAT frames** for raw frames.
- The 0 added to an input at t = 0, and the 0 of a signal without frames, are no longer changed by the Value Map
  or Formula.
- The definitions file is stored in the workspace.
- A new application icon.
- **Tidier menus.** Display, Line Width and Timestamp Decimals moved from **View** into **Settings…** (Display is
  also in the trace's right-click menu, and all three in the command search). **Add Logs…** and **Add Folder…** are in
  **File**; **View** groups Find and the marker actions into submenus; **Signal Browser** is ticked like the other
  panels.
- **A simpler Files not found window.** **Skip** now removes the logs you did not locate from the workspace, so
  there is no separate Remove step; a DBC left out stays listed as missing.

### Fixed

- **Working without a log.** A workspace whose logs are gone, or a session with no log yet, keeps the signal list
  and Log Info usable and can be saved.

## [2.13.1] - 2026-12-16

### Fixed

- **The signal list takes more than 20 signals.** A Graphics tab still draws 20: the ones past that are listed unticked, and the status bar says so.

## [2.13.0] - 2026-12-16

### Changed

- **A calmer, minimal look** in light and dark: one background for menus, tabs and panel titles, fewer lines, compact rows, numbers aligned to the right, and one fixed-width font for the trace and the number columns.
- **The icon toolbar and the Start button are gone.** Open Log, Add DBC, Signal Browser and Export are in the menus (File, View, Tools); Start and Stop Measurement are in Measurement (F9, Esc).
- **The trace draws about five times faster.**
- **The signal list keeps names and values readable**: the name takes the free width; in a narrow list Min and Max are hidden before the name is shortened, and a number is never cut. A name column width you drag still wins.
- **A low graph lane writes its signal name beside its axis** instead of cut off; lane lines and grid are quieter.
- **A narrow graph** keeps the cursor times beside its buttons, with the buttons that do not fit behind »; the button to them is easy to see.
- **Line Width and Timestamp Decimals moved to the View menu** and apply at once; Settings no longer lists them. Timestamps show **3 decimals** by default (was 6), and the cursor times beside the graph follow the same choice.
- **Cursor and 2 Cursors replace Cursor 1 and Cursor 2.** They exclude each other: turning one on shows its lines and turns the other off, turning the lit one off leaves no cursor (Ctrl+. and Ctrl+, do the same). Cursor 2 alone no longer exists.
- **Copy and Save Image add the cursor times**: with Cursor on the picture says t1, with 2 Cursors t1, t2 and Δt, with the Timestamp Decimals you chose. With no cursor the picture is as before.
- **The main window is the Trace and Graphics.** Logs, DBC Files, Markers, Statistics, Log Info and the Signal Browser open from the **View** menu as windows of their own (drag one into the main window to dock it). The Trace is docked on the left of the main window; drag it out to get a window. Saved window layouts reset once.
- **Log Info opens after every load** as a small window in the middle of the main window that never takes the focus; close it with its x and open it again from **View → Log Info**.
- **A search field in the middle of the menu bar** opens the command list right under it (click it, or press Ctrl+K), instead of a popup over the window. The **Detail View** is now a button at the end of the Trace's filter row, and its panel opens inside the Trace.
- **Add to Graph on a message adds all its signals.**
- **A load shows its real progress**: the bar follows the file from its first block (small logs moved only at the very end before) and then sorting and the DBCs; work that cannot say how far it is shows a busy bar.
- **New Graphics left the View menu**: the + after the last Graphics tab is always on screen, and Ctrl+T still works.
- **One Export in the Tools menu**: Export Selection left the menu; right-click the selected frames in the trace → **Export Selection…** opens the same Export window for them.
- **Panels open in the middle of the main window**, whether from the View menu or floated with their button.
- **Moving a signal in the list no longer folds every group**, and a group you closed stays closed when the list changes.
- **Mean and Std round to a setting**: **Settings → Graph → Mean and Std decimals** (0 to 9, 3 by default; they showed six significant digits before).
- **The User Guide has pictures** (English and Vietnamese) and is shorter: tables and short steps in place of long paragraphs, and every changed screen described.
- **A compact About window** with the app icon, the version and links, and a line with the Python, Qt and Windows versions you can copy into a bug report.
- **Hovering a marker shows the signal values at its time**: on the flag, a tooltip with every plotted signal; resting on its line inside a lane, a label with the marker's name and that lane's values, as a cursor does.
- **The cursor times stay on one line and stay put**: t1, t2 and Δt no longer wrap or change the row while a cursor moves, so dragging t1 is smooth.
- **The online measurement stays responsive with many signals and messages.** Redrawing the graph and the Statistics tables costs much less, and when a screen is slow to draw, the display updates less often instead of lagging behind clicks. No frame is lost.

### Added

- **Command palette** (Ctrl+K, or the search field in the menu bar): type a few words to run a command, open a recent log or plot a signal.
- **A freeze of the window is recorded** in `%LOCALAPPDATA%\CAN Toolbox\ui-stalls.log` (code locations only, no log or signal names).

## [2.12.0] - 2026-12-12

### Changed

- **The trace opens in its own window** (**View → Trace** shows or hides it), so the graph keeps the whole height of the main window. Panels dock only left, right or floating; Statistics, Log Info and Markers sit right of the graph. The saved window layout resets once.
- **The graph fits the window without a scroll bar.** A Graphics tab holds up to 20 signals; more are not added, and a workspace with more than 20 on a tab opens the first 20. Low plots show fewer Y axis numbers so they never overlap.

### Added

- **Cursor value label.** Rest the mouse on cursor 1 or cursor 2 in a plot and a label beside the cursor shows the plot's signal and its value at that cursor. It replaces the value tooltip that followed the mouse.
- **Copy signal names.** Ctrl+C or right-click → **Copy Name** in the Signal Browser and in the signal list beside the graph copies the selected names, one per line; **Copy** copies the rows, tab-separated.
- **CANedge and CANsub CSV.** The raw CAN CSV of the CSS Electronics CANedge (mdf2csv) and CANsub opens like any log, channels are numbered as in an MF4 of the same recording (BusChannel 0 is channel 1).

### Fixed

- A workspace whose logs could not be merged, or whose opening was cancelled, is no longer overwritten when you save: it is detached from its file, a message says so, and Save asks for a new name. A workspace is also only marked as saved once everything in it is restored.
- Opening a second workspace no longer carries over the first one's signals and markers.
- Frames per second and bus load of short or sparse channels are correct (three frames 0.25 ms apart no longer show a load above 100 %), and the maximum is never below the average.
- The same log opened or added under two spellings of its path (another case, forward slashes) is one log instead of two merged copies, and a saved workspace no longer lists it twice.
- Pinned events and the reference are kept when a missing log is located by a path typed or chosen in another spelling.
- The Statistics tables are empty once every log is closed, even if a count was still running.
- A workspace file with a damaged version shows an error instead of failing to open.
- A signal condition that failed to evaluate stays marked and reported while you change other filters.
- Closing the window right after a task has finished no longer asks whether to quit.
- Opening a log again and then adding another, or closing a log while another one loads, no longer shows one log's frames under the other's name; a log closed while it was being reloaded or re-timed no longer comes back.
- **Simulink Dataset export** can be cancelled while MATLAB runs, and a MATLAB that hangs (a license dialog, a path problem) is stopped after 30 minutes with a clear message; MATLAB and the processes it started are closed.

### Changed

- Maintainers can check the vendored DBC comparison files against a dbc-compare-tool checkout with `scripts/check_vendored.py`.
- Workspace and log-source handling (open, add, merge, locate) moved out of the log viewer window into their own modules; behaviour is unchanged.
- The BLF to MAT converter loads its numeric packages like the rest of the engines, and mapping formulas are checked without loading it; conversion results are unchanged.
- Adding, removing, assigning or locating a **DBC file** no longer freezes the window while a large DBC is read: it loads in the background, and the newest change wins when several follow each other. A DBC file is parsed once while it is unchanged, so reopening logs and workspaces, rebuilding the merged view and the Dataset export reuse it.

## [2.11.0] - 2026-12-04

### Added

- **DBC compare, Ignore Routed Messages** (folder mode): hides the copy of a message that a gateway ECU receives in one DBC and sends again in another DBC of the folder, so a routed change is reported once. **Routing Pairs…** joins the node names one ECU has on each bus (e.g. `IVC_P` on PCAN with `IVC_D` on DiagCAN). Summary lists the pairs, the number of hidden routed messages and every routed copy found.

### Fixed

- **DBC compare, ECU Focus search** filters by node name. Letters of the `OLD`/`NEW` tags no longer match every row, and Enter in the search box no longer saves and closes the dialog.

### Changed

- Reopening **ECU Focus** or **ECU Pairing…** is faster: only DBC files whose content changed are read again.

## [2.10.0] - 2026-12-04

### Added

- **Trace search:** `!` terms hide what they match; name suggestions and the last ten searches; **Show only this message** / **Hide this message**; a status bar link for IDs without a DBC.
- **Open folder** link in the status bar after an export.
- **Main toolbar:** Open Log, Add DBC, Add Signals, Export and Start/Stop.
- The empty graph shows one button for the next step: **Open Log…**, **Add DBC…**, then **Add Signals…**.
- Plot one signal by double-clicking its row in the trace (or **Plot this signal**).
- **File → Recent Workspaces**, and **File → Add DBC…**.

### Changed

- **Export asks before replacing files.** With two or more of MAT frames, MAT signals and Simulink Dataset ticked, each file name gets `_frames`, `_signals` or `_dataset`, so none overwrites another. See `docs/migration-2.10.md`.
- **Tidier window.** The signal list starts narrower and hides the **y** column, sample dots show only when they stay apart, the axis shows the unit under the name, trace rows are shorter with headers aligned to their values, the search bar is compact, and a tabbed panel shows its name once (on its tab; drag the tab to float it). Column widths of the signal list reset once.
- **New panel layout:** Logs and DBC Files in a left column; Statistics, Log Info and Markers in one tab group right of the trace, no longer floating. Narrow windows fold the side panels. A saved layout resets once.
- The search's **Filter** toggle is now a **Filter** / **Find** choice, and the **Filters** menu is called **Show**.
- **Clear Graph** moved from the graph toolbar to the plot's right-click menu.

## [2.9.0] - 2026-12-01

### Changed

- **DBC Files is a CANoe-style tree.** **Channels → CAN → All channels / Channel n → file.dbc**, with icons. Right-click a channel and choose **Add Database…**, or drop `.dbc` files on it; right-click a file to **Assign to Channel**, **Locate…** or **Remove**. The path is in the tooltip.
- **Plotted signals follow their message.** A signal on the graph is no longer tied to a channel: open a log where the bus was logged on another channel and it is still drawn, with the channel in its tooltip. When the message is on several channels, the lowest one is drawn and the status bar says so. Workspaces are format 9; older ones open with their signals following.

### Removed

- **Channel mapping.** **Measurement → Channel Mapping…**, the Channel Mapping column of the Logs tab and Export's **Channel mapping** field are gone; logs show the channels they were logged on. An older workspace's mapping is ignored with a note in Log Info. See `docs/migration-2.9.md`.

## [2.8.0] - 2026-11-30

### Added

- **Simulink Dataset guide.** `docs/simulink-dataset.md` explains what the Dataset file holds, what MATLAB it needs and how to load it in Simulink; the User Guide links to it.
- **DBC Files panel.** **File → DBC Files…** opens a dock that lists the DBC files under the channel each one decodes. Add files to a channel, move one by drag and drop or **Assign to Channel**, remove with **Remove** or Delete, and **Locate…** a file that is not found (it is grey). It replaces the DBC Databases dialog.

### Fixed

- **A log that is not found can be removed.** Its menu item says **Remove**, Delete works on any selection of the Logs tab, and a Locate that was still running no longer brings a removed log back.

### Changed

- **Channel Mapping is part of the same panel.** **Measurement → Channel Mapping…** shows the sets next to the DBC files and every edit applies to the open logs at once; there is no Save or Cancel.
- **Graph buttons live on the graph toolbar.** Fit, Fit X, Fit Y, Zoom In, Zoom Out and the two cursor buttons are no longer repeated in **View**; their shortcuts work as before.
- **The exe shows what it is.** `CanToolbox.exe` carries its version, product name and copyright in Properties → Details; the release download is still named `CanToolbox-<version>.exe`.
- **Shorter About and Help.** **About** names what the app does in one paragraph and links the documentation, releases and issues.

### Removed

- **Help → Documentation on GitHub** and **Help → GitHub Repository**; the links are in **About**.
- The export dialog's line about file extensions.

## [2.7.0] - 2026-11-30

### Added

- **Online measurement.** **Measurement → Start Measurement** (F9) reads the configured Vector or PEAK PCAN channels: the trace, graph, statistics and bus load follow the frames as they arrive, **Follow** keeps the newest frame in view, and **Stop Measurement** (Esc, Shift+F9) opens the finished BLF capture as an ordinary log. It listens only by default; untick Listen only to let the interface acknowledge frames.
- **Hardware Configuration.** **Measurement → Hardware Configuration…** sets up the CAN interface channels (Vector, PEAK PCAN) a live capture will read: scan the drivers for channels, set CAN number, bitrate, CAN FD and the capture folder, with problems listed before OK.
- **Help links to GitHub.** **Help → Documentation on GitHub** opens the documentation page of the repository and **Help → GitHub Repository** opens the source and releases; **About** and the User Guide link to them too.

### Changed

- **Menus name their groups.** In **View → Display** the three Hex / Dec / Symbolic pairs sit under greyed headings **ID**, **Data** and **Signal values**, and the trace's **Filters** menu names **Channel**, **Source** and **Direction**; before, only lines told the groups apart.
- **Opening a workspace with missing files asks first.** DBC files and logs that are no longer at their stored path are listed in one window, where you can locate a replacement for each (a DBC may have another name), take same-named files from a folder, remove an entry, or skip. Replaced paths are written on the next Save; what stays missing is shown in the status bar and can be located later. The DBC Files window marks a DBC that is not found.
- **Clearer Graphics tabs.** A new-graphics button (Ctrl+T) sits right after the last tab instead of an ambiguous **+** at the far right, tabs close with **×** or a middle click, and the selected tab is underlined. An empty graph offers **Add Signals…**. Stepping to the next or previous change or sample says why it did nothing (no signal selected, no later change) in the toolbar for a few seconds.
- **Export moved to Tools.** **Tools → Export…** (Ctrl+E) and **Tools → Export Selection…** replace the entries in the File menu; **DBC Compare…** follows them in the same menu.
- **One search field above the trace.** The ID/name filter, the signal condition and the Find box are one field: type IDs, ranges, names or a signal condition (the label at its left shows which). **Filter** on filters the trace as before; off, Enter, **▶** (F3) and **◀** (Shift+F3) step through the matches. Channel, Source, Direction and error frames moved into one **Filters** menu. The **+** and **−** buttons are gone: **View → Expand All** and **Collapse All** replace them. A workspace saved with both an ID filter and a condition opens with the condition; Log Info names the filter that was left out. See `docs/migration-2.7.md`.
- **The User Guide is now a manual.** Help → User Guide (English and Tiếng Việt) and the README are shorter and follow what you do: open a log, read the trace, plot, work with several logs, export, compare DBCs. Menu names match the window, and a shortcut table is new.

## [2.6.1] - 2026-11-27

### Added

- **Workspace name in the title bar.** While a workspace is open, the window title reads **CAN Toolbox | name**, taken from its `name.cantoolbox.json` file, so several windows are easy to tell apart. It follows **Open Workspace…** and **Save Workspace…**; **New Workspace** goes back to **CAN Toolbox**.

## [2.6.0] - 2026-11-27

### Added

- **Several Graphics tabs.** **View → New Graphics** (or the **+** beside the tabs) adds a tab with its own signal list, groups, layout and Y ranges; double-click a tab or right-click it to rename or close it. Cursors, markers and the time range are shared, and only the tab on screen decodes and draws, so a busy tab does not slow the others. Workspaces save every tab (format 8); older workspaces open as one tab.

- **Sort the trace.** Click a column header to sort by it, click again to reverse, and click **Time** to return to time order (slot order in Fixed position). Equal values keep time order. Fixed position sorts its rows by what they show at cursor 1 and keeps that order while you move the cursor; marker rows show only in time order.

- **Markers.** Double-click the strip above the graph (or press **M**) to flag a moment; drag a flag to move it, right-click to edit, lock, hide or delete it, and manage them in the new **Markers** panel (go to, edit name/colour/group/comment, measure Δt between two). **Alt+←/→** jump to the previous/next marker. CANoe global markers in a BLF show up locked, and your own markers are saved in the workspace.

- **Markers in the trace.** In the chronological trace a marker is a row at its time (shaded, with its name and comment); choosing it moves cursor 1 to the marker, and its right-click menu edits it.

- **Pinned events.** Right-click a trace row → **Pin** keeps the frame in a strip above the trace; click it to jump there. Pins survive filters, offsets and reopening the workspace.

- **Reference event.** Right-click a trace row → **Set as Reference**: **Time → Δt to reference** shows signed times from it, and frames of the same message highlight the data bytes that differ. **Esc** clears it.

- **Detail View.** **View → Detail View** opens a panel under the trace with every field of the selected frame (times, ID, message name and comment, flags, source log, data bytes) and a table of its signals with value, raw `dec (0xHEX)`, unit and DBC comment; a marker row shows the marker.

- **Signal condition filter** in the trace: type `EngSpeed > 3000` or `GearLock == "LOCKED"` in the new field of the filter bar (combine with `and`, `or`, `not` and brackets; prefix `CAN2::` or `Message.` to pick one signal) and press Enter. Only frames that carry the signal and meet the condition stay; errors are shown at the field, and the condition is saved in the workspace.

- **Bitrates** per channel (**Measurement → Bitrates…**). A DBC that carries the database attributes `Baudrate` / `BaudrateCANFD` supplies them; what you type wins, and an empty cell falls back to the DBC. A DBC value outside 10–1000 kbit/s (10–15000 for the data phase) is ignored and explained in **Log Info**. Workspaces store the bitrates you typed.

- **Channel statistics.** **Statistics** has a **Channels** tab: frames, average and peak frames/s, error, remote, CAN FD and BRS frames, first and last time, and an estimated bus load (average and busiest second) per channel whose bitrate is known. The load follows ISO 11898-1 bit counts with stuffing; retransmissions and error frames are not in a log, so it is an estimate. It counts every frame of the log, whatever the trace filter says.

- **Bus load in the graph.** Right-click a channel in **Statistics → Channels** → **Plot Bus Load** (or take the *Bus* entry from the Signal Browser) to draw its estimated load in percent, one value per 100 ms, as a lane of its own. It needs the channel's bitrate: changing the bitrates redraws the lane, removing it takes the lane off the graph (the entry stays in the list), and the workspace saves the lane like any signal.

- **Drag from the trace to the graph.** Drag a message row onto the graph or the signal list to plot all its signals in a group named after the message; drag a signal row to plot that signal. Press on an already selected row to start the drag (pressing on another row still selects as before).

- **One-lane groups:** right-click a group → **Layout → One Lane** to draw its signals over each other on one shared Y axis (a `≡` marks the group). Each name in the lane's corner keeps its curve's colour, the hover tooltip lists every signal, and cursors and **Fit Y** work per lane. A lane draws at most 16 signals, and a lane that mixes units says so in its axis tooltip.
- **Stored Y ranges:** right-click a signal (or a one-lane group) in the list, or right-click its lane in the graph, → **Y Range** to choose **Auto** or **Fixed…**, **Store Current Scaling**, **Restore** the stored range, or **Fit Y Including Fixed**. **View → Default All Y** sets every lane back to Auto and keeps the stored ranges. **Fit Y** leaves fixed lanes alone, and the workspace saves each mode and range.

### Changed

- **Each lane's Y axis reads like CANoe.** The signal name and unit run up the left edge in the signal's colour, which the numbers and the axis line take too; a signal with a value table shows its texts (`Drive - D`) in place of numbers, and short minor ticks sit between the labels. A one-lane group names its signals side by side. The horizontal name in the lane corner is gone; every lane's axis now has the same width so the time axes line up.
- **A workspace opens even when its logs are gone.** Everything else is restored; the Logs tab lists the missing logs as **Not found** (or **Cannot read**), and **Locate…** points one at its new file with the offset, mapping and tick it had. Saving keeps them.
- **MF4 bus logging files open many times faster.** They are read column by column instead of frame by frame (22 times faster on a 200,000-frame file, same result). LIN and other non-CAN objects in them are counted in **Log Info** instead of being skipped silently.
- **Logs load every channel again; Channels… is gone.** A workspace's old channel choice is ignored and noted in **Log Info**; use the trace channel filter, then Export's filtered-frames option, to narrow down. Assigning a DBC no longer reads a log again.

- **Statistics opens in two tabs,** **Messages** (the table it always had) and **Channels**.

- **The graph is drawn from lanes, not from signals** (`SignalSet.lanes()`): groups, their layout, visibility and Y ranges decide what each plot shows. Workspaces store each group's layout and Y range; older files open with separate lanes and automatic ranges.

- **Expand All counts signals in the background** (one decode per kind of frame, not per frame): a trace of millions of rows expands in about a second without freezing the window and no longer asks first; Collapse All or a new filter cancels it.

- **Workspaces saved by this version use format 8** (markers, pinned events, signal conditions and graph lanes, several Graphics tabs); every older workspace still opens, and 2.5 and older refuse the new ones. See [docs/migration-2.6.md](docs/migration-2.6.md).

## [2.5.0] - 2026-11-26

### Added

- **Several logs in one measurement.** Tick logs in the Logs tab and they are merged into one trace, graph, statistics table and export, by date and time (a gap between files stays a gap) or by time stamp only (runs laid over each other); give a log an **Offset** to shift it. Two logs that overlap in time on the same channel are marked in the Logs tab, its tooltip and the status bar, and a log with no start time says so. Zoom, cursors and the signal list stay when you tick, untick or change an offset, mapping or merge mode.
- **Measurement → Add Logs… and Add Folder…** (or drop a folder on the window): add logs beside the ones already open, or every log of a folder with an optional subfolder scan, ordered by start time; unreadable files are listed in Log Info.
- **Source column and filter:** the trace has an optional **Source** column (right-click its header) and, with two or more merged logs, the filter bar a **Source** list.
- **Channel mapping** (Measurement → Channel Mapping…): named mapping sets move a log's channels (CAN 1 shown as CAN 3) right after reading, so DBC scopes, the trace, the graph, statistics and Export all use the new numbers; choose a set per log in the Logs panel. **Channels…** names the channels as shown (`CAN 3 (logged as 1)`), and two channels landing on one number are reported in Log Info.
- **The chronological trace is back**, beside Fixed position (**Mode** on the filter bar): every frame in time order, and it opens at once even on very long logs. Moving cursor 1 selects the frame at it, and selecting a frame moves cursor 1. A workspace remembers the mode.
- **Go to Time… (Ctrl+G)** in the View menu jumps cursor 1 to a time you type (seconds from the first frame, `HH:MM:SS.ffffff`, or `YYYY-MM-DD HH:MM:SS.ffffff`) and centres the graph on it; the trace follows.
- **Hover a plot to read its value:** the tooltip shows the signal, the time under the mouse and the value held there (the named value and the number behind it for signals with a value table).
- The graph toolbar now reads **t1** and **t2** beside Δt, for whichever cursors are shown.
- **Signal descriptions and regex search:** the Signal Browser shows each signal's DBC comment (hover a message or signal in the trace for it too), and both the browser search and the trace filter take a **.\*** toggle for regular expressions; an invalid pattern is marked and keeps the last result.
- **Signal list:** optional **Mean** and **Std** columns (over the visible time range), and groups can be dragged or moved with Move Up / Down / Top / Bottom.
- **File → New Workspace (Ctrl+N)**, and a prompt to save when you close, open another workspace or start a new one with unsaved changes.
- **Trace display options** (View menu and trace context menu): ID and data in hex or decimal, and symbolic names. **Settings → Trace** sets the timestamp decimals.
- **Copy (Ctrl+C)** copies the selected trace rows as tab-separated text with a header, and **File → Export Selection…** exports exactly the selected frames in any export format. The trace now accepts a multi-row selection.

### Changed

- **The Logs tab lists the logs as sources:** **Active**, **Source**, **Start**, **End**, **Offset**, **Channel Mapping**, **Frames**, **Channels**, **Path**. Double-clicking a log, or **Enable only this**, is the old *Set Active*: it shows that log alone.
- **Export picks a channel mapping set** instead of the old *Channel mapping* text box (the typed value is not carried over).
- **Signal names sit inside each plot**, horizontally in its top-left corner and in the colour of its curve, instead of rotated along the left axis, so long names read in full.
- **Workspaces saved by this version use format 6** (open logs become measurement sources; the trace mode and display options are stored). CAN Toolbox 2.4 and older refuse to open them; this version still opens every older workspace, with its active log as the only enabled source. See [docs/migration-2.5.md](docs/migration-2.5.md).
- Long logs open and filter faster, because the fixed-position trace is built in a fraction of the time.
- A new filter or another trace mode collapses the rows you had expanded. **←** collapses a row (or goes from a signal back to its frame) and **→** expands it.

### Removed

- **The log cache is gone.** Logs are always read from the file; **Settings → Log Loading** is removed, and the cache folder 2.4 wrote in its default place is deleted on the first start (a folder set with `CAN_TOOLBOX_CACHE_DIR` is left for you to delete).

## [2.4.0] - 2026-11-25

### Added

- **Long logs open faster.** A log opened once is kept in a cache on disk, so opening it again skips reading the file; the cache follows the file and is rebuilt when the log changes. **Settings → Log Loading** turns it off, sets its size (5 GB by default, oldest logs dropped first) and clears it. Compressed BLF data is now unpacked on several cores.
- **Load only the buses you debug.** A log loads only the channels that have a DBC, or every channel when a DBC covers all of them. **Channels…** in the Logs tab picks others (with the frame count of each), the status bar says which were loaded, and a workspace remembers the choice. Export writes the loaded channels.
- The first log after start-up no longer waits for the decoder to compile; that happens in the background once the window is open.
- **Graphics open like CANoe.** A log opens on its last 50 s with cursor 1 on the last frame, and a scroll bar under the graph moves along the log. **Fit** shows at most 1000 s around what is on screen, and zooming out stops there too, so a long log never draws all at once. Both lengths are in **Settings → Graph**.
- **Ctrl+.** shows one cursor and **Ctrl+,** two; pressing the same shortcut again hides them.
- **Fit**, **Fit X** and **Fit Y** are three buttons on the graph toolbar instead of a drop-down.

### Changed

- **Adding, removing or hiding a signal no longer redraws the graph.** The other plots, the zoom and the cursors stay where they are, and every signal in the list (ticked or not) is decoded in the background, so ticking one shows it at once. The graph no longer stutters after a long log loads.
- **The trace is a fixed-position trace at cursor 1**: one row per channel and ID, showing its newest frame at or before the cursor. Moving the cursor updates the rows and keeps expanded rows open; a message that has not appeared yet stays in its place, greyed. **Breaking:** the **Chronological** mode is gone, and a workspace that saved it opens in fixed position. Clicking a trace row no longer moves the cursor; use **Set cursor here** in its menu.
- **DBC Files…** lists each DBC by its file name, with the folder beside it.
- The release history now starts at 1.0.0.
- **Logs no longer load every bus when your DBCs name channels.** With DBCs assigned only to some channels, the other channels are left out of the trace, the graph and Export (raw BLF/ASC/MF4 cuts included). Open **Channels…** in the Logs tab and press **All** to load everything again for that log; the choice is kept in the workspace. Nothing changes while a DBC is assigned to all channels or none is loaded.

## [2.3.0] - 2026-11-19

### Added

- **Sample dots and missed samples on the graph.** Every sample is marked with a dot while the zoom leaves room for them (**Show samples** on the graph toolbar turns them off). A hold longer than 1.5 send periods is drawn dashed, so lost frames stand out; a late frame that the next one makes up for is not counted. The period is the DBC cycle time when the log agrees with it, otherwise the measured one; signals sent on event are never dashed. A missed stretch shorter than a few pixels shows once you zoom in.
- **Cursors land on samples.** Dragging a cursor snaps it to the nearest sample of the plot it is dragged in; hold **Shift** to place it freely. **←** / **→** step cursor 1 one sample at a time.

## [2.2.0] - 2026-11-18

### Added

- **Open more than BLF, ASC and MF4.** PEAK `.trc` traces, candump `.log` files and CSV open in the trace as well, from **File → Open Log…** or by dropping them on the window. A CSV written by **Export** opens again here; it carries no error-state-indicator flag.
- The signal list has a **y** column: the plain number behind **Value** at cursor 1, so a signal with a value table shows both its name and its number.
- **Settings → Cursor width** sets how thick the measurement cursors are drawn, from 1 to 4 px. They are 2 px by default now, which also makes them easier to grab.

### Changed

- **Value** and **Value2** are what the old **Cursor 1** and **Cursor 2** columns are called, and a value-table entry reads as its name alone — `GEAR_OFF`, not `GEAR_OFF (0)`. The number moved to **y**.
- Rows in the signal list are banded, and its checkboxes follow the theme like every other check box in the app instead of using the Windows one.
- Switching a cursor on brings it to the middle of what is on screen instead of leaving it at the start of the log. Cursor 2 lands beside cursor 1 so the two lines never hide each other.
- **Export** writes the file name you type, with nothing added: **MAT signals** and a **Simulink Dataset** are `<name>.mat`. All three `.mat` formats therefore share one name, so ticking more than one of them in a run leaves only the last. A mapping that declares both an input and an output interface still writes `<name>_input.mat` and `<name>_output.mat`, because those are two different files.
- The signal list's column layout is remembered under a new key; the one saved by 2.1 is dropped, because the list gained a column.

### Fixed

- **Ctrl+click plot mode** no longer loses the signal you picked first: Ctrl+clicking a second one now adds to the selection instead of replacing it, and the selection survives adding, removing or moving a signal.

## [2.1.0] - 2026-11-18

### Added

- **Several logs at once.** Open Log, Recent Logs and dropping files add to the list instead of replacing it; the new **Logs** panel beside the trace lists name, duration, frames, channels and path, makes one active on a double-click, and exports, reloads or closes any of them from its menu. The trace, the graph and the status bar follow the active log, the signal list stays as it is, and a signal the active log does not carry is greyed out.
- **Expand a trace row** to read the signals of that frame, decoded where you are looking. Expand All and Collapse All are on the filter bar and in the right-click menu, and a trace with more than 100,000 rows asks before expanding.
- Group rows in the signal list are tinted across the whole row, so a group stands out from the signals in it.
- A **signal list beside the graph**: group signals, tick what is plotted, and read each one's value at both cursors with Min, Max and Delta over the measured span or the visible range. Right-click for groups, Move to Group, Delete and a Ctrl+click plot mode where the selection is what the graph shows; drag to reorder or regroup, and hide columns from the header menu.
- The **Signal Browser** is its own window now, with Channel and Message filters beside the search box, and several signals can be added at once.
- **File → Recent Logs** reopens any of the last eight logs you had open.
- The graph has its own toolbar: Fit (with Fit X and Fit Y in its menu), zoom, both cursors, **◀ / ▶** to step cursor 1 through the value changes of the selected signal, remove or clear plots, and **Image** to save the plots as a PNG or copy them to the clipboard. Δt sits at the end of it.
- **Settings → Line width** sets how thick the curves are drawn, from 1 to 4 px.

### Changed

- **Ctrl+click plot mode** no longer fights the checkboxes: while it is on, every signal is ticked and the ticks do nothing — the selected rows are what the graph draws. Turning it off gives the checkboxes the decision back.
- Workspaces keep every open log and which one was active, plus the groups, the colour of each signal and what is hidden (format 3). Workspaces saved by 2.0 still open: their one log comes back as the only log and their signals as one ungrouped list.
- The filter bar lives in the Trace panel, where it belongs; it is always there instead of being a toolbar you switch on.
- The window lost its toolbar: opening logs, DBCs, workspaces and Export are in **File**, and everything about the graph is on the graph.
- Plots are shorter and name their signal on the left axis, in the colour of the curve, with a rule between lanes — so more signals fit on screen.
- New light and dark palettes: a flat instrument grey in light, editor greys in dark, with crisper toolbars and plot backgrounds.
- The Excel report is titled **DBC Comparison Report**; the comparison is also published as its own app, [dbc-compare-tool](https://github.com/longvo92/dbc-compare-tool), and the report no longer names the toolbox it ran from.

### Removed

- The **Signal Values** panel: the trace shows a frame's signals under the frame itself.

## [2.0.0] - 2026-11-17

### Added

- A **log viewer**, and it is now the app itself: open BLF, ASC or MF4 logs as a CANoe-style trace with per-channel DBCs, decoded signal values, ID/range/name filters, find, fixed-position mode, absolute or relative time and per-message statistics.
- **Graphics**: plot DBC signals on a shared time axis with sample-and-hold steps, a cursor synchronized with the trace and a second cursor for differences.
- **Workspaces** save and reopen the log, DBCs, trace settings, plotted signals and cursors.
- One **Export** window for the open log: pick the range (whole log, between cursors or the trace filter), add a channel map and a time base, tick the formats to write — BLF, ASC, MF4, CSV, MAT frames, MAT signals, Simulink Dataset — and they are all written from the same cut.
- Mapping files can be written as **YAML, JSON or TXT**; all three describe the same thing. **Save upgraded config…** rewrites an older file in the new schema, and **Save Excel template…** writes a workbook with the fixed columns.
- Log Viewer toolbar icons for **Fit**, **Fit X**, **Fit Y**, zoom and the two cursors. Fit X shows the whole log, Fit Y rescales every plot to the time range on screen, and Fit does both.
- Right-click the trace to plot every signal of a message, move the cursor, or open **Signal Values**, **Statistics**, **Log Info** and the signal search as their own windows.
- **Settings…** gathers the preferences that are not part of one job: GUI and report language, the theme and the MATLAB executable with **Detect** and **Check Environment**.
- A **dark theme**: follow Windows, or pick Light or Dark yourself. Trace, graphics and every dialog change with it.

### Changed

- Signal export now decodes the frames the Log Viewer already holds, so a range or a trace filter applies to MAT signals and Datasets too.
- The MATLAB executable moved from the BLF → MAT window into **Settings**; the one you had set is carried over.
- The app opens straight into the Log Viewer, on a minimal screen: toolbar, Graphics and Trace. The filter bar, Signal Browser, Signal Values, Statistics and Log Info are one click away in **View**, and the layout comes back the way you left it.
- **DBC Compare** opens from the **Tools** menu in its own window, so a comparison can run while you read a log.
- Converting to MAT reads and decodes logs many times faster; the MAT layouts are unchanged.
- The conversion log names BLF content that MAT files cannot carry, such as markers or comments.

### Removed

- The **BLF → MAT** window; everything it did is in **Export**, which works on the log you have open. Converting a whole folder in one run is gone.
- Free-form Excel workbooks (chosen sheets, guessed columns, custom header rows) and separate input/output TXT schemas. Excel now follows the fixed template, and the TXT syntax is the mapping schema itself.
- The zipapp download; the Windows `.exe` is the only release artifact.

## [1.0.0] - 2026-11-16

DBC Compare Tool becomes **CAN Toolbox** and absorbs the BLF to MAT converter (blf2mat 0.1.3).

### Added

- **BLF → MAT** tab: convert BLF files or folders to MAT files or Simulink Datasets, with optional DBC, Excel, TXT and YAML definitions, a sheet picker, MATLAB detection and an environment check.
- The interface and help are available in English and Vietnamese for both tools.

### Changed

- One window with **DBC Compare** and **BLF → MAT** tabs. The app, download and repository are renamed CAN Toolbox.
- Python 3.11 or newer is required to run from source; all dependencies, including PySide6, install with the app.
- The BLF converter reads Excel mappings without pandas, which keeps the download smaller.
- MATLAB no longer opens a console window while packaging Datasets.

### Removed

- The command line: `dbc-compare-tool`, `run_cli.bat` and the `blf-to-mat` command. Keep DBC Compare Tool 0.8.0 for scripted comparisons, or call `can_toolbox.dbc_compare.pipeline.run_comparison` and `can_toolbox.blf_mat.options.run_conversion` from Python.

### Migration

- Python imports move from `dbc_compare_tool.core` / `.report` to `can_toolbox.dbc_compare.core` / `.report`, and from `blf_to_mat` to `can_toolbox.blf_mat`.
- Saved DBC Compare paths and language choices are copied from DBC Compare Tool on first start. `signal_mapping.yaml` is loaded from beside the app instead of beside the `.pyz` archive.
