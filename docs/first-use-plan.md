# CAN Toolbox usability plan

Help a first-time user open a log, verify raw traffic, decode a signal, plot it and export a time range without coaching. Keep the existing shortcuts and workspace flow fast for returning users. This is a plan, not a record of shipped behavior. Complete and verify each step before moving to the next.

## Status (2026-12-28)

Steps 2 to 9 are implemented and covered by automated tests (step 2a as written; native checks as listed below). The boxes stay unchecked where only a person or a device can confirm them:

- Steps 1 and 10 need first-time and experienced users. Not run.
- Native mouse drag, double-click redocking, a second monitor and drag from Explorer are not verified.
- At 1366×768 with 125% or 150% scaling, eight data bytes do not fit without sideways scrolling in the trace.
- Dataset export is verified only with a mocked MATLAB.

## Milestone A — First successful plot

### 1. Establish a baseline

- [ ] Use temporary settings and examples/sample/city_drive.blf with vehicle.dbc. Repeat with a saved workspace. Record the actual window, including floating Log Info, at 100%, 125% and 150% scaling.
- [ ] Ask a first-time user to find evidence of traffic and plot a signal. Give them the files and the goal, without naming controls. Record time, wrong turns, requests for help and the first point of hesitation locally.
- [ ] Capture the current sample outcome of 11,520 frames and six fixed-position rows. Check raw bytes, the selected cursor time and chronological mode independently. Investigate the earlier scripted shutdown failure before relying on that harness.

### 2. Make the next action accurate

- [ ] Extend the existing next-step logic in ui/logview/window.py and the empty graph in ui/graphics.py. Use the current measurement and completed worker results. An assignment alone cannot establish readiness.
- [ ] Drive the following text and action from one shared state. Keep raw Trace usable while a database loads. Avoid re-reading logs or decoding every signal to populate a hint.

| State | Information and action |
|---|---|
| No log, including DBC loaded first | Open Log and supported drop hint. Preserve existing assignments. |
| Reading | Show current file and queue position. Identify any earlier data still visible. |
| Read failed, cancelled or no supported frames | Distinguish each outcome. Show reason, skipped objects where available and an appropriate retry or file choice. |
| Raw traffic | Show active log count or filename, frame count, duration and channels. Explain that Trace already works and offer Add DBC for signals. |
| DBC loading | Show progress or activity until the current request finishes. |
| DBC missing, invalid or partially loaded | Identify affected files and open DBC Files for repair. Preserve usable assignments. |
| No matching messages | Offer DBC Files and channel checks. Only assert a mismatch after checking eligible IDs and channels, including standard vs extended IDs. |
| Matches available | Offer Add Signals and explain how to expand a Trace row. A matching ID alone does not prove successful decoding. |
| Plot populated | Remove guidance. Keep failures visible, including existing signals unavailable in a replacement log. |

- [ ] Test rapid replacement, stale callbacks, multiple logs, DBC before log, all signals hidden and a new empty Graphics tab.
- [ ] Show the summary inline after loading. Keep detailed Log Info available through View and respect panels the user already opened or docked. Avoid unsolicited popups covering the next action. Keep warnings visible even when Log Info is closed.
- [ ] Keep a compact, clickable summary visible after plotting. Show active log count, distinct channels and frame total from the same merged measurement as Trace, independent of Trace filters. Open Logs on activation. Verify add, disable, re-enable, close, failed load and zero active logs. Do not count queued files as loaded.
- [ ] Pass when a slow or broken DBC never produces premature success and the next action works with the keyboard and mouse.

#### 2a. Explore sample data offline

- [ ] Add a secondary Explore sample data action on a fresh empty screen. Open city_drive.blf with vehicle.dbc and plot VehSpeed and EngSpeed through the normal workflow. Label the sample clearly. Keep it separate from real logs, preloaded assignments and unsaved work. Provide a clear way back to an empty session.
- [ ] Bundle exactly those two tracked files from examples/sample in scripts/build.py using the existing one-file data mechanism. Fail the build if either file is missing. No separate download, network access or companion folder.
- [ ] Resolve sample files in development and packaged runs. Keep temporary extraction paths out of recent files and saved workspaces. Verify a saved sample workspace reopens after restart. Report missing or unreadable samples explicitly.
- [ ] Copy only the built exe to a clean folder outside the repository. Launch offline, verify both plots and units, restart, reopen the saved sample, then open a real log and confirm no sample frames or assignments carry over.

### 3. Explain Trace and search results

- [ ] Keep Fixed position as default. Label its rows as channel/ID pairs at the cursor. Make Chronological easy to switch to. Keep frame totals separate from displayed rows, expanded signals and search hits.
- [ ] Show active channel, source, direction and query restrictions compactly. Find navigates hits. Filter limits rows. Provide a clear action for the relevant restriction and a way to clear all Trace filters.
- [ ] Give distinct feedback for zero matches, invalid expressions, searches in progress, hidden sources and read failures. Keep the user's query editable on error.
- [ ] Pass when the sample's six rows are understandable and a user can recover from a zero-result filter without reopening the file.

### 4. Make the first signal easy to plot

- [ ] After DBC load, reveal the existing expansion affordance. In Signal Browser, explain double-click and drag. Show a small plot action on hover or keyboard focus for eligible signal rows and indicate membership in the active Graphics tab.
- [ ] Reuse the existing plot path. Preserve selection, double-click, context menu, keyboard navigation and the 20-drawn-signal limit. Explain listed but hidden signals. Avoid per-row widgets or repeated full-list scans.
- [ ] Pass when one click adds exactly one signal, switching tabs updates its indicator and users can identify the plotted signal and unit.

## Milestone B — Layout and direct manipulation

### 5. Make floating panels discoverable

- [ ] Use one visible two-window icon in the upper right of each docked panel or active dock group. Reuse the native control where visible. Handle grouped panels whose title bars are hidden by _sync_dock_titles. A click floats only the active panel.
- [ ] Offer Dock when floating. Preserve title dragging, double-click, close, shortcuts and restored placement. Provide a localized tooltip, accessible name, keyboard action and a comfortable hit area. Avoid duplicate native buttons.
- [ ] Cover Trace, Logs, DBC Files, Markers, Statistics, Log Info and Signal Browser. Graphics remains central. Statistics sub-tabs do not float individually.
- [ ] Verify standalone, grouped, floating, redocked, hidden and restored states on Windows. Test a second monitor when available and recovery after disconnection.

### 6. Fit laptop screens

- [ ] Show the current keyboard shortcut in localized tooltips for existing controls and corresponding menu actions. Read shortcuts from the bound actions to avoid stale hints. Check Open Log, Find, New Graphics, Export and the command palette in EN and VI, including floating panels. Avoid duplicate shortcut text.

- [ ] Prioritize search, mode and active filter status. Move secondary actions into overflow before clipping. Keep raw bytes visible by reducing unused Name space when no DBC is present. Respect explicitly saved widths.
- [ ] Collapse unused signal-list space only for a truly empty list. Restore the prior splitter width on first addition. Preserve manually hidden lanes, user sizing and independent tab layouts.
- [ ] Pass at 1366×768 and 1920×1080 with supported scaling in EN and VI. Verify long names, light and dark themes, keyboard access and repeated narrow/wide transitions.

### 7. Preview drag and drop

- [ ] Derive previews from the same eligibility checks as the drop handler. Show whether logs will be added, a DBC assigned to all or one channel, or a signal plotted. Highlight a lane only where that operation is supported.
- [ ] Explain rejected files and mixed batches. Respect live measurement restrictions. Clear feedback on leave, Escape, failed drop and success.
- [ ] Pass when preview and actual result agree for files, folders, workspaces and signals. Verify dropping a second log makes the active source set obvious.

## Milestone C — Recovery and long operations

### 8. Restore a usable view

- [ ] Inventory menu and command palette actions first. Expose layout reset, time fit, Y reset and filter clearing with unambiguous scopes. Layout reset must preserve data, assignments, tabs, markers and plotted signals.
- [ ] Implement bounded undo for signal, group and marker removal in a separate change. Restore ordering, group membership, visibility and marker data through existing models. Define workspace boundaries and invalidate stale history. Keep text-field undo local.
- [ ] Pass when accidental deletion can be reversed without touching unrelated tabs or resurrecting a previous workspace.

### 9. Show real progress and safe cancellation

- [ ] Inventory queue cancellation and worker support per stage. Distinguish stopping queued files from interrupting the current operation. Show measured progress only with a reliable denominator. Otherwise show activity and the current stage.
- [ ] Add cooperative cancellation where safe for reading, DBC loading, decoding and export. Make non-interruptible stages explicit. Preserve completed results, identify partial output and prevent stale completion messages.
- [ ] Test cancellation during a batch, window close during processing, retry and export failure. Verify the UI remains responsive on a large synthetic log.

## Milestone D — Validate with users

### 10. Repeat the workflow without hints

- [ ] Proposed pilot with five new users. Ask each to verify traffic, plot one named signal, find a time interval, export it and reopen the setup. Then ask them to recover from a filter with no results and move Trace into a separate window.
- [ ] Proposed first-use target is four out of five reaching a correct plot within two minutes without help. Record time spent waiting for processing separately. Compare with step 1 and report actual observations. A small pilot is directional evidence.
- [ ] Ask an experienced user to change logs with existing assignments and plots, switch tabs and export. Check that no extra mandatory prompt or setup step was introduced. Verify the exported range against the selected timestamps.
- [ ] Revisit the most frequent failure first. Keep user observations separate from automated results and note any unavailable hardware or untested screen configuration.

## Checks for each delivery

- [ ] Add focused regression tests before each fix. Keep engine work outside Qt. Check startup imports, legacy settings and workspaces, localization, theme contrast and relevant GUI tests. Preserve golden files and performance budgets.
- [ ] Run from the source tree with PYTHONPATH=src and QT_QPA_PLATFORM=offscreen for automation. Run python -m pytest -q, python -m ruff check . and python scripts/smoke.py --gui at integration. Run the repository speed checks for affected hot paths and add work-count tests for performance fixes.
- [ ] Verify native Windows interactions and the packaged executable separately. Update both user guides for changed tasks, the changelog for visible changes and architecture notes for design changes. Report missing evidence explicitly.
