# User Guide

CAN Toolbox opens on the **Log Viewer**: a trace of your CAN log, a graph of its signals and
the panels around them. Everything about a log is in the **File**, **View** and **Measurement**
menus, and **Tools → Export…** writes the result. **Tools → DBC Compare…** opens the DBC comparison
in its own window, and **Settings → Settings…** holds the language, the theme (follow Windows, Light or Dark), the graph line and
cursor widths and the MATLAB executable.

## Quick start

1. **Open Log** on the toolbar (Ctrl+O), or drop `.blf`, `.asc`, `.mf4`, `.trc` (PEAK), `.log`
   (candump) or `.csv` (Export, CANedge/CANsub (mdf2csv)) files on the window.
2. **Add DBC** on the toolbar to decode signals.
3. Expand a frame in the trace and double-click a signal to plot it, or pick signals with
   **Add Signals** on the toolbar.
4. **Export** on the toolbar (Ctrl+E) writes the part of the log you need in the formats you need.

While the graph is empty, the button in the middle of it takes you to the next step.

**Ctrl+K** (**View → Command Palette…**) opens a search box: type a few words of a command, a recent log
or a signal, then press Enter to run it, open it or plot it. Esc closes the box.

## Opening logs and DBC files

- Several files can be opened or dropped at once. They are read one after another in the
  background; **Cancel** stops the queue. **File → Recent Logs** reopens the last eight, and
  **Reload** (F5) reads the log on screen again.
- Logs add up rather than replace each other. The **Logs** panel, at the top of the left column, lists every open log; see
  *Several logs at once*.
- A log loads every channel it holds. To narrow down, use the trace's **Channel** filter.
- **File → DBC Files…** (or **View → DBC Files**) shows **Channels → CAN** with **All channels** and
  each channel of the open logs, and the databases under the channel each one decodes.
  Right-click a channel and choose **Add Database…**, or drop `.dbc` files on it. Drag a file onto
  another channel, or use its right-click **Assign to Channel**, to move it; **Remove** (or Delete)
  drops it. A file that is not found is grey: double-click it or use **Locate…** to point at its
  new place. A database on a channel wins over one on **All channels**. Dropping `.dbc` files on the
  window adds them for all channels.
- Each open log keeps its frames in memory, so close the logs you are done with.

## The trace

The trace opens in a window of its own beside the graph; **View → Trace** shows or hides it. It
lists every frame: time, channel, ID (extended IDs end in `x`, as in CANoe), message
name, direction, type, DLC and data. Error frames are red.

- **Mode** chooses how frames are listed. **Fixed position** (the default) shows one row per
  channel and ID with its newest frame at or before cursor 1, like CANoe's fixed-position trace;
  a message that has not appeared yet is greyed. **Chronological** lists every frame in time
  order, and cursor 1 follows the selected frame.
- **Time** shows relative time, **Absolute** wall-clock time (when the log records its start) or
  **Δt to reference**.
- **Expand a frame** (the arrow, double-click or →) to read its decoded signals: the name in
  **Name**, the physical value or value-table text in **Data**. **View → Expand All** and
  **Collapse All** (also in the trace's right-click menu) do it for every frame.
- **Sort** by clicking a column header; click again to reverse and click **Time** to go back to
  time order. Equal values keep their time order.
- **View → Display** switches IDs and data between hex and decimal, and signal values between
  symbolic and numeric.
- **View → Detail View** (also in the right-click menu) opens a panel under the trace with
  everything about the selected frame: times, channel, ID, message name and comment, flags,
  source log, data bytes and a table of its signals with value, raw value, unit and DBC comment.
- **Source** (right-click the trace header) shows which log each frame came from.

### Filter and find

One field above the trace does both jobs. Type IDs, ranges and name fragments, for example
`100, 200-2FF, 18FF00x, Engine`, or a **signal condition**; the label at its left shows which one
it took (**ID** or **ƒ**). Press Enter to apply. **Show** narrows the trace by **Channel**,
**Direction** and **Show error frames**; the **.\*** button reads the text as a regular expression.

- Put `!` before a term to hide what it matches: `!100`, `!100-1FF`, `!Engine`.
- Signal and message names are suggested as you type; press ↓ in the empty field for your last ten
  searches.
- Right-click a frame → **Show only this message** or **Hide this message**.
- **N IDs without a DBC** in the status bar filters the trace to those IDs.

A signal condition keeps the frames whose decoded signals meet a test:

```text
EngSpeed > 3000
GearLock == "LOCKED"
CAN2::Brake.Pressure >= 10 and not Gear == 0
```

Use `==`, `!=`, `<`, `<=`, `>`, `>=` against a number (`0x1F` works) or a value-table text, and
combine tests with `and`, `or`, `not` and brackets. Prefix `CAN2::` or `Message.` to pick one
signal. A frame that does not carry the signal never passes, so `and` between two messages
matches nothing; use `or`. A mistake is marked at the field and the previous condition stays on.

Choose **Find** instead of **Filter** to keep every frame on screen and step through the matches: Enter or
**▶** (F3) goes to the next matching frame, **◀** (Shift+F3) to the previous one. Ctrl+F puts the
cursor in the field.

### Pin, reference and copy

- **Pin** (right-click a frame) keeps it in a strip above the trace. Choosing a pinned frame moves
  cursor 1 and the graph there. **Unpin** and **Unpin All** are in the strip's menu.
- **Set as Reference** marks one frame to compare with: **Time → Δt to reference** shows signed
  times from it, and other frames of the same message highlight the data bytes that differ.
  **Esc** clears it.
- **Copy** (Ctrl+C) copies the selected rows; **Export Selection…** exports just those frames.

## Plotting signals

Open **View → Signal Browser**, which has a search box and **Channel** and **Message** filters.
Double-click a signal, drag a selection onto the graph, or click **Add to Graph**. Ctrl+C (or
right-click → **Copy Name**) copies the names of the selected signals and messages; **Copy** copies
the rows. In the trace,
double-click a signal row (or right-click it → **Plot this signal**) to plot just that signal. You can also
drag a message row from the trace onto the graph or the signal list to plot all its signals in a
group named after the message. Each signal gets its own plot on a shared time axis and holds its
value until the next frame. A Graphics tab holds up to 20 signals, and its plots share the height of
the graph.

A plotted signal belongs to its message, not to a channel: open a log where that bus was logged on
another channel and the signal is drawn from there, with the channel in its tooltip. When the
message is on several channels the lowest one is drawn and the status bar says so; assign the DBC
to the channel you want.

### The signal list

The list beside the graph holds what is plotted. Each row shows the signal in the colour of its
curve, its **Value** at cursor 1 (the value-table text where there is one), the value at cursor 2 in **Value2**, and **Min**, **Max** and **Delta** over the span
between the cursors while measuring, otherwise over the time range on screen. Untick a row to
keep the signal without drawing it. A signal that the log on screen does not carry is greyed out
and not drawn. In a narrow list **Min** and **Max** make way for the name; widen the list to
see them again. Right-click the list header to show or hide columns, such as **y** (the plain
number).

Right-click the list for **Copy Name** (also Ctrl+C), **Copy**, **Add Signals…**, **New Group**,
**Rename**, **Delete**, **Move to Group**, **Expand/Collapse All** and **Ctrl+click plot mode** (the
selected rows are exactly what the graph draws). Drag rows to reorder them or move them between
groups; Delete removes them.

### Layout and Y axis

- A group gives each signal its own lane. **Layout → One Lane** (group right-click menu) draws
  the group's ticked signals over each other on one shared Y axis. A lane holds at most 16
  signals.
- The Y axis reads like CANoe: the signal name and unit run up its edge in the signal's colour,
  and a signal with a value table shows its texts instead of numbers.
- **Y Range** (right-click a signal or a lane) chooses **Auto**, which follows the data, or
  **Fixed…**, which shows the minimum and maximum you type. **Store Current Scaling** and
  **Restore** bring a stored range back after zooming. **View → Default All Y** sets every lane
  back to Auto.
- **View → New Graphics** (Ctrl+T, or the new-graphics button after the last tab) adds a Graphics
  tab with its own signals, groups and layout. Double-click a tab to rename it; its **×** or a
  middle click closes it. Cursors, markers
  and the time range are shared by all tabs.
- **Bus load** of a channel plots as a signal too: right-click the channel in **Statistics →
  Channels → Plot Bus Load**. It needs the channel's bitrate (see *Bitrates*).

### Graph toolbar and cursors

| Button | Does |
|---|---|
| **Fit** / **Fit X** / **Fit Y** | Fit both axes, the time axis only, or the plots only |
| **Zoom in / out** | Scale the time axis around cursor 1 |
| **Cursor 1 / Cursor 2** | Show the main cursor and the measurement cursor |
| **◀ / ▶** | Move cursor 1 to the previous or next value change of the selected signal |
| **Show samples** | Mark every sample with a dot, when the zoom leaves room |
| **Remove Plot** | Drop the selected plot; right-click a plot → **Clear Graph** drops all of them |
| **Image ▾** | Save the plots as a PNG or copy them to the clipboard |

- A log opens on its last 50 s with cursor 1 on its last frame. The scroll bar under the graph
  moves along the log; zooming out stops at 1000 s (**Settings → Graph** changes both).
- Drag a cursor and it snaps to the nearest sample; hold **Shift** to place it freely. ← / →
  step cursor 1 one sample of the selected signal.
- **View → Go to Time…** (Ctrl+G) puts cursor 1 on a time you type: seconds from the first
  frame (`12.5`), a time of day (`12:34:56.789`) or a date and time (`2024-05-01 12:34:56.789`).
  The last two need a log with a start time.
- Rest the mouse on a cursor line in a plot to read the plot's signal and its value at that cursor.
- With **Cursor 2** on, the readout lists the value at each cursor, their difference and Δt.
- A dashed stretch of curve means samples went missing: the value was held for more than 1.5
  send periods. Signals sent on event are never dashed.

### Markers

A marker flags a moment. Double-click the strip above the plots, or press **M** with the graph
focused, to add one at cursor 1. Drag a flag to move it; right-click it to edit, lock, hide or
delete it. **View → Markers** lists them all: edit name, colour, group and comment, or pick two
and **Measure Δt**. **Alt+←** / **Alt+→** jump to the previous or next marker. Markers stored in
the log (CANoe global markers) are locked: you can hide them but not move or delete them. In the
chronological trace, markers appear as rows at their time.

## Statistics and bitrates

**Statistics**, **Log Info** and **Markers** share one tabbed area right of the graph; drag a panel
to the left side or out of the window to float it. A narrow window folds away the side panels and
brings them back when it is widened.

**View → Statistics** has two tabs. **Messages** lists counts and cycle times per message.
**Channels** lists frames, frames per second (average and busiest second), error, remote, CAN FD
and BRS frames, and the estimated bus load of every channel. **View → Log Info** shows the file,
start time, DBCs, the log of the last export and anything the reader skipped, such as LIN
objects.

### Bitrates

The bus load is an estimate from the bits of each frame, including stuffing; a log holds no
retransmissions or error frames. It counts every frame of the log, whatever the trace filter
says, and it needs the channel's bitrate. **Measurement → Bitrates…** lists the channels with a
**Nominal** and a **Data** (CAN FD) bitrate in kbit/s. A DBC with the attributes `Baudrate` and
`BaudrateCANFD` supplies them; a value you type wins. A channel without a bitrate shows no load,
with the reason as a tooltip.

## Several logs at once

Every open log is a source of one **measurement**, as in CANoe's Offline Mode. The sources
ticked as **Active** in the **Logs** panel are merged into one trace, graph, statistics table and
export. With one ticked source nothing differs from opening that log alone.

- **Measurement → Add Logs…** opens logs and ticks them beside the others. **Add Folder…** (or
  dropping a folder) adds every log in a folder, optionally with subfolders, ordered by start
  time, and warns before reading a lot of data (more than 20 files or 1 GB).
- Double-click a row, or use **Enable only this**, to look at one log alone. The row menu also
  has **Enable All**, **Disable**, **Export…**, **Reload** and **Close**. A log that is not found says **Remove** instead; Delete does the same as
  either.
- **Merge by Date/Time** (default) puts every log at its own start time, so a gap between files
  stays a gap. **Merge by Time Stamp Only** starts every log at 0 and lays the runs over each
  other. A log without an absolute start time (candump or CSV without a date) is left out of a
  date merge and flagged; use *Time Stamp Only* or give it an **Offset**.
- **Offset:** double-click the cell and type seconds (`1.5`, `-0.25`) to shift one log.
- **Overlaps:** two active logs with frames of the same channel in the same time span are
  flagged in the Logs tab and the status bar. Nothing is blocked.

## Setting up CAN interface channels

**Measurement → Hardware Configuration…** says which channel of a CAN interface (Vector or PEAK
PCAN) is shown as which **CAN n**. It listens only while **Listen only** is ticked (the default);
without it the interface acknowledges frames like any other node.

- **Scan** asks the installed drivers for their channels; double-click one to add it as a row. A
  missing driver is named in the text under the list (install the Vector Driver Setup or the PEAK
  PCAN driver).
- **Add** and **Remove** edit the rows by hand. Each row has the **CAN** number, the **Interface**,
  the **Channel** (Vector: the channel number, with the device **Serial** when more than one device
  is connected; PCAN: a name such as `PCAN_USBBUS1`), the **Bitrate** in kbit/s, **CAN FD** with its
  **Data** bitrate, and **Listen only**. The bitrate must match the bus: PCAN accepts only its fixed
  set of rates.
- All rows must use the same kind of interface: do not mix Vector and PCAN.
- Problems in the table are listed at the bottom and **OK** stays disabled until there are none.

## Measuring live

After the hardware is set up, **Start** at the right end of the toolbar (or **Measurement → Start
Measurement**, F9) opens the interfaces and the trace, graph and statistics fill as frames arrive. The same
button is then **Stop**; it (or **Stop Measurement**, Esc or Shift+F9) ends the measurement and
opens the finished capture as an ordinary log, so everything above works on it. The file is a BLF named
`capture_<date>_<time>.blf` in the **Capture folder** of the hardware dialog (default
`Documents\CAN Toolbox\Captures`); closing the window while measuring also finishes it.

- **Follow** keeps the newest frame in view; scrolling up leaves it, scrolling to the bottom takes
  it up again.
- The status bar shows the elapsed time, the frame count and the load of each channel.
- Plot signals as you would from a log; the graph shows the newest two minutes.
- Opening, adding or closing logs, Export and workspaces wait for **Stop**. Signal
  conditions apply to the capture once it is open.

## Workspaces

A workspace is one `.cantoolbox.json` file that remembers your session: the logs, DBC
assignments, trace settings, plotted signals, markers, pins, bitrates and cursors.

- **File → Save Workspace…** (Ctrl+S) writes it; **Open Workspace…**, **Recent Workspaces**, or
  dropping the file on the window, brings it back; **New Workspace** (Ctrl+N) starts clean.
- Paths are stored relative to the workspace file, so a project folder can be moved or shared.
- When a workspace names DBC files or logs that are no longer there, a **Files not found** window
  lists them before anything loads. Pick a replacement for each with **Locate…** (the file may have
  another name), let **Find in folder…** take same-named files from a folder you choose, or
  **Remove** an entry; **Open** applies the choices, **Skip** opens the workspace without them. Save
  writes the new paths. What is still missing shows as **Missing files** in the status bar (click it
  to choose again) and, for logs, as **Not found** in the Logs tab.

## Export

**Tools → Export…** (Ctrl+E) writes the active logs, merged, from one cut into every format you
tick. **Export…** in a Logs-tab row exports that log alone; **Export Selection…** in the trace
menu exports only the selected frames.

1. **Range:** the whole log, the span between the two graph cursors, or a from/to in seconds.
   Tick **Only frames shown in the trace** to apply the current filter.
2. **Time base** keeps the original times or starts at 0.
3. **Output formats:** BLF, ASC, MF4, CSV, **MAT frames**, **MAT signals**, **Simulink Dataset**.
   The two signal formats decode the cut and need definitions: the DBCs assigned in the viewer,
   a mapping config, an Excel template, or any combination.
4. **Output:** a folder and one file name, written as you type it. Each format adds its own
   extension. When you tick two or more of MAT frames, MAT signals and Simulink Dataset, each
   adds `_frames`, `_signals` or `_dataset` to the name. Export asks before it replaces a file.
5. After the export, **Open folder** in the status bar shows the files.

| Inputs | Files |
|---|---|
| No definitions | `<name>.mat` with a `Frames` struct, plus any frame formats you ticked |
| DBCs only | `<name>.mat`: one group per message, its signals inside |
| Mapping config or Excel template | `<name>.mat`, or `<name>_input.mat` and `<name>_output.mat` when you declared both sides |

A BLF cut keeps CAN and CAN FD frames, error frames, channels, direction and nanosecond times;
markers, comments and non-CAN objects are not copied, and **Log Info** names them. ASC keeps its
start time to the millisecond and stores no ID or data for error frames. Signals keep their CAN
timestamps; nothing is resampled. A Simulink Dataset needs MATLAB; everything else does not. What
it contains and how to feed it to a model is in the
[Simulink Dataset guide](https://github.com/longvo92/can-toolbox/blob/main/docs/simulink-dataset.md).

### Mapping files

A mapping config is one schema, written as YAML, JSON or TXT. Each element names its datatype
and, optionally, the CAN signal it comes from, a `formula` applied after decoding, a
`status_mapping` applied first, or a constant `value` that is never decoded.

```yaml
version: 2
interfaces:
  - name: VehicleInputs
    side: input
    elements:
      - element: VehicleSpeed
        dtype: single
        can_signal: VehicleSpeedCAN
        formula: "/10"
      - element: Enable
        dtype: boolean
        value: true
```

The Excel template has sheets **Inputs** and **Outputs**, a header in row 1 and the columns
`Interface | Data Element | CAN Signal | Datatype | Formula | Status Mapping | Enabled`. **Save
Excel template…** writes an empty one; **Save upgraded config…** rewrites an older config in the
current schema. Where a config and a template describe the same element, the config wins.
`excel_skip_keywords` drops template rows containing one of the words. A `signal_mapping.yaml`
(or `.json`, `.txt`) beside the app is used when no config is chosen. Files written for 1.0 still
load; see [Migrating from 1.0](https://github.com/longvo92/can-toolbox/blob/main/docs/migration-2.0.md).

## DBC Compare

1. **Tools → DBC Compare…**, then choose **Files** or **Folders** and select the OLD and NEW
   inputs of the same type.
2. In **Settings → Settings…** choose the **GUI Language** and **Report Language**. Leave
   **Report Path** empty to save `compared_<old>_vs_<new>.xlsx` beside NEW, or choose a path.
3. In folder mode, **Manual Pairing…** forces DBC pairs or marks OLD files **Removed**. Saved
   pairs override automatic matching; unlisted OLD files count as removed and unreferenced NEW
   files as added.
4. **ECU Pairing…** renames ECU nodes for the comparison; the report keeps the original names.
5. Enable **ECU Focus** to scan both inputs, then check the nodes to include with **Select
   ECUs…**. A selected transmitter includes all its changed signals; a selected receiver
   includes only its own signals. Changing the inputs or the ECU pairing clears the selection.
6. Enable **Include Unchanged** to also list unchanged messages and signals.
7. In folder mode, enable **Ignore Routed Messages** to hide gateway copies (see below).
8. Click **Run Compare**; the report is written automatically. Click **Open Report**.

The finished status shows file errors and pairs that need review. **Report incomplete** means
some inputs could not be compared, and zero changes in such a report does not mean equality.

### How matching works

Same-path DBCs are paired first, then renamed files are searched for. Inside paired files
messages match by frame key, then name, then a rename score; signals match by name, then a rename
score. Rename confidence (**High**, **Medium**, **Low**) is a heuristic, so review Medium and Low
rows. A message moved to another DBC or a signal moved to another message appears as
Added/Removed.

### Routed messages

A gateway ECU receives a message on one bus and sends it again on another bus. Each bus is one
DBC in the folder, so the same change shows up twice. **Ignore Routed Messages** hides the copy
and keeps the original. A message is a routed copy when another DBC of the same baseline has a
message with the **same name** that a node of the ECU **receives**, and the same ECU **sends**
this copy.

The ECU can have a different node name on each bus. In **Routing Pairs…**, pair those names, for
example `IVC_P` (PCAN) with `IVC_D` (DiagCAN). Nodes with the same name on two buses are joined
without a pair. A row is hidden only when its message is routed on every side where it exists, so
a routing that changes between OLD and NEW stays visible. **Summary** lists the pairs, how many
routed messages were hidden and each routed copy found.

### The Excel report

- **Summary** comes first: Complete or Incomplete, the matching policy, change totals, coverage,
  file diagnostics and ECU mappings.
- **DBC Overview** appears in folder reports only. **Message Details** and **Signal Details**
  can be filtered by type, CAN ID or ECU; rename rows show their confidence and match reason.
- Names have separate OLD and NEW columns. Other fields show an equal value once, or a change as
  `old->new`. **Changed Properties** lists the deltas, for example `Start Bit: 56->57; Length:
  8->16`.
- Close the workbook before running the comparison again. Duplicate message names, frame keys or
  signal names are parse errors: a direct-file comparison stops, a folder comparison produces a
  partial report.

## Keyboard shortcuts

| Keys | Does |
|---|---|
| Ctrl+K | Command palette: run a command, open a recent log or plot a signal |
| Ctrl+O / F5 | Open a log / reload it |
| Ctrl+N / Ctrl+S | New workspace / save workspace |
| Ctrl+E | Export |
| Ctrl+G | Go to Time |
| Ctrl+F / F3 / Shift+F3 | Search the trace / next match / previous match |
| Ctrl+T | New Graphics |
| Ctrl+0, Ctrl+Shift+X, Ctrl+Shift+Y | Fit, Fit X, Fit Y |
| Ctrl++ / Ctrl+- | Zoom in / out |
| Ctrl+. / Ctrl+, | One cursor / two cursors |
| ← / → | Step cursor 1 one sample |
| M, Alt+← / Alt+→ | Add a marker; previous / next marker |
| F9 / Esc, Shift+F9 | Start / stop a measurement (in the trace, Esc clears a reference frame first) |

## More documentation

The [README](https://github.com/longvo92/can-toolbox#documentation) links this guide, the Vietnamese guide,
[Migrating from 1.0](https://github.com/longvo92/can-toolbox/blob/main/docs/migration-2.0.md),
the architecture notes and the changelog; [Releases](https://github.com/longvo92/can-toolbox/releases) has the downloads.

## Good to know

- The viewer never replays or simulates a log.
- BLF objects other than CAN frames (LIN, Ethernet, comments) are listed in **Log Info** but are
  not shown in the trace or copied into a cut.
- DBC rename detection is heuristic; moves across messages or files show as Added/Removed.
- A CSV written by Export opens again here but has no error-state-indicator flag.
