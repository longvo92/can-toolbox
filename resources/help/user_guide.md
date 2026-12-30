# User Guide

CAN Toolbox opens on the **Log Viewer**: **Graphics** with its signal list in the main window, and the **Trace** of
your log in a window of its own.

![The signal list and graph, with the Trace docked on the left](images/en/main_window.png)

| Where | What |
|---|---|
| **File**, **View**, **Measurement** | Everything about a log; **View** also opens every other panel |
| **Tools → Export…** | Writes the result |
| **Tools → DBC Compare…** | The DBC comparison, in its own window |
| **Settings → Settings…** | Language, theme (follow Windows, Light or Dark), how the trace writes IDs, data, values and times, line and cursor width, graph limits, the decimals of Mean and Std, MATLAB executable |
| Search field in the menu bar | Any command, recent log or signal (Ctrl+K) |

## Quick start

1. **File → Open Log…** (Ctrl+O), or drop `.blf`, `.asc`, `.mf4`, `.trc` (PEAK), `.log`
   (candump) or `.csv` (Export, CANedge/CANsub (mdf2csv)) files on the window.
2. **File → Add DBC…** to decode signals.
3. Expand a frame in the trace and double-click a signal to plot it, or pick signals with
   **View → Signal Browser**.
4. **Tools → Export…** (Ctrl+E) writes the part of the log you need.

While the graph is empty, the middle of it says what is missing, and its button takes you to the next step.

No log at hand? **Explore sample data** on a new, empty window opens a built-in log and DBC with VehSpeed and EngSpeed
plotted. **Sample data — Close** in the status bar empties the window again, and so does opening your own log.

The status bar shows the active logs, their channels and frame count; click it to open **Logs**. **Warnings: N**
appears there when something was skipped or failed; click it to read the warnings in **Log Info**.

### Find any command

Click the search field in the middle of the menu bar, or press **Ctrl+K**, and type a few words of a command, a
recent log or a signal. The list opens right under the field. Enter runs, opens or plots the choice; Esc closes it.

![The command list under the search field](images/en/command_search.png)

## Panels

The main window shows Graphics, and the Trace floats beside it. **View** opens the other panels, each as a window of
its own:

- **Logs**, **DBC Files**, **Markers**, **Statistics**, **Log Info** and **Signal Browser**.
- To keep Graphics on one monitor and Trace on another, drag the floating Trace by its Windows title bar to the
  second monitor. Use the maximize button to fill that screen.
- The two-window button at the top right of a docked panel floats it in a window of its own, and **Dock** in that
  window puts it back; **Ctrl+Shift+D** does both for the panel you are working in. Where panels share one place
  as tabs, the button floats the one on screen.
- You can also drag a panel's title into the main window to dock it on the left or right, or out of it to float it,
  or double-click the title. Where you leave the **Trace** is remembered; after closing it, bring it back with
  **View → Trace**.
- **View → Layout → Graphics Focus** (Ctrl+Shift+F, or its button above the graph) hides the signal list of every tab
  so the plots take its room; the same again, or **Layout → Normal**, brings it back at its width.
- A narrow window folds away the docked panels (not the Trace) and brings them back when widened.
- **View → Reset Panel Layout** puts the panels and the signal list back as in a new window. Logs, DBC files, tabs,
  signals and markers stay.

## Opening logs and DBC files

- Several files can be opened or dropped at once. They are read one after another in the
  background; **Cancel** stops the current file and the queue, and keeps the logs already read. **File → Recent Logs** reopens the last eight, and
  **Reload** (F5) reads the log on screen again.
- A newly opened or dropped log becomes the only active one; the earlier ones stay in **Logs** (see *Several logs
  at once*). A log loads every channel it holds; narrow down with the trace's **Channel** filter.
- While you drag files, signals or messages, the place under the mouse says what releasing them does and what is
  left out. Press Esc to cancel.
- Each open log keeps its frames in memory, so close the logs you are done with.

### DBC Files

**File → DBC Files…** (or **View → DBC Files**) lists **Channels → CAN** with **All channels** and each channel of
the open logs, and the databases under the channel each one decodes.

![The DBC Files panel](images/en/dbc_files.png)

| Do | How |
|---|---|
| Add | Right-click a channel → **Add Database…**, or drop `.dbc` files on it |
| Move | Drag a file onto another channel, or right-click → **Assign to Channel** |
| Remove | **Remove** (or Delete) |
| Find a missing file | It is grey: double-click it or **Locate…** |
| See why a file cannot be read | It is red: rest the mouse on it. The status bar counts them under **DBC files not read** |

A database on a channel wins over one on **All channels**. Dropping `.dbc` files on the window adds them for all
channels.

### Look up a DBC

**Tools → DBC Lookup…** opens a full-screen window that searches every message and signal of the files in this list, with no log open. **Search in**
picks all files or one; **Add DBC…**, or a `.dbc` file dropped on the window, adds a file to the list.

The search bar works like a code editor's: **Aa** matches case, **ab** whole words, **.\*** reads the text as a
regular expression (a bad pattern outlines the bar in red and keeps the last results). The text is looked for in names,
IDs (hex or decimal), comments, units, value tables (`2 = Drive`), sender and receiver nodes and attributes. The
matched text is highlighted, and **Found in** names a match that no column shows. Select a row for the start
bit, factor, range and comments; its value table has a pane of its own. **Add to Graph** (or a double-click) draws the signal when the open log
has its message.

## The trace

It lists every frame: time, channel, ID (extended IDs end in `x`, as in CANoe), message name, direction, type, DLC
and data. Error frames are red. **View → Trace** shows or hides it.

- **Mode:** **Fixed position** (default) shows one row per channel and ID with its newest frame at or before the
  cursor, like CANoe's fixed-position trace; a message that has not appeared yet is greyed. **Chronological** lists
  every frame in time order, and the cursor follows the selected frame. The line above the rows names the mode;
  **Show every frame** there switches to Chronological.
- **Time:** relative, **Absolute** (when the log records its start) or **Δt to reference**.
- **Expand a frame** (the arrow, double-click or →) to read its decoded signals. **View → Expand All** and
  **Collapse All** do it for every frame.
- **Sort** by clicking a column header; click again to reverse, click **Time** to go back to time order.
- In a narrow Trace, the filter row's controls that do not fit are in the menu at its right end.
- Right-click the trace → **Display** switches IDs and data between hex and decimal, and signal values between
  symbolic and numeric; **Settings → Settings…** (**Trace**) has the same choices and sets 3, 6 or 9 decimals for
  times (3 by default).
- **Source** (right-click the header) shows which log each frame came from.
- The **Detail** button at the end of the filter row opens a panel under the trace with everything about the
  selected frame: times, channel, ID, message name and comment, flags, source log, data bytes and a table of its
  signals with value, raw value, unit and DBC comment.

### Filter and find

One field above the trace does both jobs. Type IDs, ranges and name fragments, for example
`100, 200-2FF, 18FF00x, Engine`, or a **signal condition**; the label at its left shows which one
it took (**ID** or **ƒ**). Press Enter to apply. **Show** narrows the trace by **Channel**,
**Direction** and **Show error frames**.

The filters in force are listed above the rows: click one (**✕**) to remove it, or **Clear all filters** (also
**View → Find → Clear Trace Filters**). The same place says when no frame passes, when the text cannot be used (the
last valid filter stays) and when a log is switched off or could not be read.

A name fragment matches the name of a message **or of one of its signals**: `EngSpeed` finds the frames of the
message that carries it. The three buttons inside the field work like a code editor's find bar: **Aa** matches
case, **ab** whole words only (`Eng` does not find `Engine`), **.\*** reads the text as a regular expression, also
searched in signal names. Changing one applies it at once; the ✕ empties the field.

- `!` before a term hides what it matches: `!100`, `!100-1FF`, `!Engine`.
- Names are suggested as you type; press ↓ in the empty field for your last ten searches.
- Right-click a frame → **Show only this message** or **Hide this message**.
- **N IDs without a DBC** in the status bar filters the trace to those IDs.

A signal condition keeps the frames whose decoded signals meet a test:

```text
EngSpeed > 3000
GearLock == "LOCKED"
CAN2::Brake.Pressure >= 10 and not Gear == 0
```

Use `==`, `!=`, `<`, `<=`, `>`, `>=` against a number (`0x1F` works) or a value-table text, and combine tests with
`and`, `or`, `not` and brackets. Prefix `CAN2::` or `Message.` to pick one signal. A frame that does not carry
the signal never passes, so `and` between two messages matches nothing; use `or`. A mistake is marked at the
field and the previous condition stays on.

Choose **Find** instead of **Filter** to keep every frame on screen and step through the matches: Enter or **▶**
(F3) for the next, **◀** (Shift+F3) for the previous. Ctrl+F puts the cursor in the field.

### Pin, reference and copy

- **Pin** (right-click a frame) keeps it in a strip above the trace; choosing it moves the cursor and the graph
  there. **Unpin** and **Unpin All** are in the strip's menu.
- **Set as Reference** marks one frame to compare with: **Time → Δt to reference** shows signed times from it, and
  other frames of the same message highlight the data bytes that differ. **Esc** clears it.
- **Copy** (Ctrl+C) copies the selected rows; **Export Selection…** exports just those frames.

## Plotting signals

Open **View → Signal Browser**, which has a search box and **Channel** and **Message** filters.

![The Signal Browser](images/en/signal_browser.png)

| To plot | Do |
|---|---|
| One signal | Click the plot button on its row (**Enter** from the keyboard), double-click it, or drag it onto the graph |
| All signals of a message | Select the message row and click **Add to Graph** |
| From the trace | Double-click a signal row, or right-click → **Plot this signal** |
| A whole message from the trace | Drag its row onto the graph or the signal list: a group named after the message |

In the Signal Browser a dot marks a signal the active Graphics tab draws, and a ring one that is in its list but
not drawn: tick it in the signal list beside the graph.

Ctrl+C (or right-click → **Copy Name**) copies the names of the selected rows; **Copy** copies the rows.
Each signal gets its own lane on a shared time axis and holds its value until the next frame. When the lanes do not
all fit, scroll them with the bar at the right of the graph or **Shift+wheel**; selecting a signal in the list brings
its lane into view. While measuring live, a tab draws at most 20 signals.

A plotted signal belongs to its message, not to a channel: open a log where that bus was logged on another
channel and the signal is drawn from there. When the message is on several channels the lowest one is drawn and
the status bar says so; assign the DBC to the channel you want.

### The signal list

The list beside the graph appears with the first signal (to open it empty, drag the left edge of the graph). It
holds what is plotted: the colour of each curve, the value at cursor 1 (**C1**, the value-table text where there is
one) and at cursor 2 (**C2**), their difference (**Δ**) and the **Unit**. **—** means there is no value, for example
before the first sample. Untick a row to keep a signal without drawing it. A signal the log does not carry is greyed
out. Right-click the header for more columns: **Min**, **Max**, **Mean** and **Std** (between the cursors, otherwise
over the time on screen) and **y** (the plain number).

The search box above the list shows the signals whose name, or group name, contains what you type; Esc clears it.
Each tab has its own search.

Right-click the list for **Copy Name**, **Copy**, **Add Signals…**, **New Group**, **Rename**, **Delete**,
**Move to Group**, **Copy to Tab**, **Move to Tab**, **Show Matching** / **Hide Matching** (while searching),
**Expand/Collapse All** and **Ctrl+click plot mode** (the selected rows are exactly what the graph draws). Drag rows
to reorder them or move them between groups, or onto another tab to copy or move them there.

**View → Undo Remove** (Ctrl+Z) puts removed signals, groups and markers back where they were, newest first, up to
20 removals. A new or opened workspace has nothing to undo, and closing a tab forgets its removals. In a text field
Ctrl+Z undoes your typing.

### Layout and Y axis

- A group gives each signal its own lane. **Layout → One Lane** (group menu) draws the ticked signals over each
  other on one shared Y axis (up to 16 per lane).
- The Y axis reads like CANoe: name and unit run up its edge in the signal's colour; a signal with a value table
  shows its texts.
- **Y Range** (right-click a signal or a lane): **Auto**, or **Fixed…** with the minimum and maximum you type.
  **Store Current Scaling** and **Restore** bring a range back after zooming; **View → Graphics → Default All Y**
  sets every lane back to Auto.
- **Line Width** in **Settings → Settings…** (**Graph**) sets the curve thickness for every tab (1 to 4 px).
- The **+** after the last Graphics tab (Ctrl+T) adds a tab with its own signals, groups and layout. Double-click a
  tab to rename it; right-click → **Duplicate** copies it; **×** or a middle click closes it.
- All tabs show the same time range and cursors. Untick **View → Sync Time and Cursors Between Tabs** to let each tab
  keep its own; markers stay shared.
- **Bus load** of a channel plots as a signal too: **Statistics → Channels →** right-click → **Plot Bus Load**
  (needs the channel's bitrate, see *Bitrates*).

### Graph toolbar and cursors

![The graph toolbar with 2 Cursors on](images/en/graph_toolbar_two_cursors.png)

| Button | Does |
|---|---|
| **Fit** / **Fit X** / **Fit Y** | Fit both axes, the time axis only, or the plots only (the last two are also in **View → Graphics**) |
| **Zoom in / out** | Scale the time axis around the cursor |
| **Cursor** (Ctrl+.) | Show one cursor, t1 |
| **2 Cursors** (Ctrl+,) | Show t1, t2 and Δt |
| **◀ / ▶** | Move t1 to the previous or next value change of the selected signal |
| **Show samples** | Mark every sample with a dot, when the zoom leaves room |
| **Graphics Focus** | Hide or show the signal list |
| **Remove Plot** | Drop the selected plot; right-click a plot → **Clear Graph** drops all |
| **Image ▾** | Save the plots as a PNG or copy them to the clipboard |

- **Cursor** and **2 Cursors** switch each other off; switching the lit one off leaves no cursor.
- Drag a cursor and it snaps to the nearest sample; hold **Shift** to place it freely. ← / → step t1 one sample
  of the selected signal.
- **View → Find → Go to Time…** (Ctrl+G) puts t1 on a time you type: seconds from the first frame (`12.5`), a time of
  day (`12:34:56.789`) or a date and time (`2024-05-01 12:34:56.789`); the last two need a log with a start time.
- Rest the mouse on a cursor line to read the lane's signal and its value there.
- **Image ▾** adds the cursor times (t1, or t1, t2 and Δt) above the plots; with no cursor the picture is just
  the plots.
- A log opens on its last 50 s with t1 on its last frame. The scroll bar under the graph moves along the log;
  zooming out stops at 1000 s (**Settings → Graph** changes both, and how many decimals **Mean** and **Std** show).
- A dashed stretch of curve means samples went missing: the value was held for more than 1.5 send periods.
  Signals sent on event are never dashed.

### Markers

A marker flags a moment. Double-click the strip above the plots, or press **M** with the graph focused, to add
one at t1. Drag a flag to move it; right-click it to edit, lock, hide or delete it.

![The Markers panel](images/en/markers.png)

- Hover a flag to read the values of every plotted signal at its time; rest on its line in a lane to read that
  lane's values with the marker's name.
- **View → Markers** lists them all: edit name, colour, group and comment, or pick two and **Measure Δt**.
- **Alt+←** / **Alt+→** jump to the previous or next marker.
- Markers stored in the log (CANoe global markers) are locked: hide them, but not move or delete them.
  In the chronological trace they appear as rows.

## Statistics, Log Info and bitrates

**View → Statistics** has two tabs. **Messages** lists counts and cycle times per message, of
the frames the trace filter keeps (the tab then says **filtered**). **Channels** lists
frames, frames per second (average and busiest second), error, remote, CAN FD and BRS frames, and the estimated bus
load of every channel.

**View → Log Info** shows the file, start time, DBCs, the log of the last export and anything the reader skipped,
such as LIN objects.

![Log Info](images/en/log_info.png)

### Bitrates

The bus load is an estimate from the bits of each frame, including stuffing; a log holds no retransmissions or
error frames. It counts every frame of the log, whatever the trace filter says, and needs the channel's bitrate.
**Measurement → Bitrates…** lists the channels with a **Nominal** and a **Data** (CAN FD) bitrate in kbit/s. A DBC
with the attributes `Baudrate` and `BaudrateCANFD` supplies them; a value you type wins. A channel without a
bitrate shows no load, with the reason as a tooltip.

## Several logs at once

Every open log is a source of one **measurement**, as in CANoe's Offline Mode. The sources ticked as **Active** in
the **Logs** panel are merged into one trace, graph, statistics table and export. With one ticked source nothing
differs from opening that log alone.

- **File → Add Logs…** opens logs and ticks them beside the others. **Add Folder…** (or dropping a folder)
  adds every log in a folder, optionally with subfolders, ordered by start time, and warns before reading a lot
  of data (more than 20 files or 1 GB).
- Double-click a row, or **Enable only this**, to look at one log alone. The row menu also has **Enable All**,
  **Disable**, **Export…**, **Reload** and **Close**. A log that is not found says **Remove** instead.
- **Merge by Date/Time** (default) puts every log at its own start time, so a gap between files stays a gap.
  **Merge by Time Stamp Only** starts every log at 0 and lays the runs over each other. A log without an absolute
  start time is left out of a date merge and flagged; use *Time Stamp Only* or give it an **Offset**.
- **Offset:** double-click the cell and type seconds (`1.5`, `-0.25`) to shift one log.
- **Overlaps:** two active logs with frames of the same channel in the same time span are flagged in the Logs
  panel and the status bar. Nothing is blocked.

## Setting up CAN interface channels

**Measurement → Hardware Configuration…** says which channel of a CAN interface (Vector or PEAK PCAN) is shown as
which **CAN n**. It listens only while **Listen only** is ticked (the default); without it the interface
acknowledges frames like any other node.

- **Scan** asks the installed drivers for their channels; double-click one to add it as a row. A missing driver is
  named under the list (install the Vector Driver Setup or the PEAK PCAN driver).
- **Add** and **Remove** edit the rows by hand: **CAN** number, **Interface**, **Channel** (Vector: the number,
  with the device **Serial** when more than one is connected; PCAN: a name such as `PCAN_USBBUS1`), **Bitrate** in
  kbit/s, **CAN FD** with its **Data** bitrate, **Listen only**. The bitrate must match the bus.
- All rows must use the same kind of interface. Problems are listed at the bottom and **OK** stays disabled until
  there are none.

## Measuring live

After the hardware is set up, **Measurement → Start Measurement** (F9) opens the interfaces, and the trace, graph
and statistics fill as frames arrive. **Measurement → Stop Measurement** (Esc or Shift+F9) ends the measurement and
opens the finished capture as an ordinary log. The file is a BLF named `capture_<date>_<time>.blf` in the **Capture folder** of the hardware
dialog (default `Documents\CAN Toolbox\Captures`); closing the window while measuring also finishes it.

- **Follow** keeps the newest frame in view; scrolling up leaves it, scrolling to the bottom takes it up again.
- The status bar shows the elapsed time, the frame count and the load of each channel.
- Plot signals as from a log; the graph shows the newest two minutes.
- Opening, adding or closing logs, Export and workspaces wait for **Stop**.

## Workspaces

A workspace is one `.cantoolbox.json` file that remembers your session: logs, DBC assignments, the signal
definitions file, trace settings,
plotted signals, markers, pins, bitrates and cursors.

- **File → Save Workspace…** (Ctrl+S) writes it; **Open Workspace…**, **Recent Workspaces**, or dropping the file
  on the window brings it back; **New Workspace** (Ctrl+N) starts clean.
- Paths are stored relative to the workspace file, so a project folder can be moved or shared.
- When a workspace names DBC files, logs or a definitions file that are no longer there, a **Files not found** window lists them
  before anything loads: **Locate…** each one, or let **Find in folder…** take same-named files from a folder.
  **Skip** (**Open** once every file is located) removes the logs you left out from the workspace; a DBC left out
  stays listed as **Missing files** in the status bar (click it to choose again). Save the workspace to keep the
  change.

## Export

**Tools → Export…** (Ctrl+E) writes the active logs, merged, from one cut into every format you tick.
**Export…** in a Logs row exports that log alone; **Export Selection…** in the trace menu exports only the
selected frames.

![The Export dialog](images/en/export_dialog.png)

1. **Range:** the whole log, the span between the two cursors, or a from/to in seconds. Tick **Only frames shown
   in the trace** to apply the current filter.
2. **Time base** keeps the original times or starts at 0.
3. **Output formats:** BLF, ASC, MF4, CSV, **MAT frames**, **MAT signals**, **Simulink Dataset**. The two signal
   formats decode the cut, so they need a DBC file assigned in the viewer.
4. **Output:** a folder and one file name. Each format adds its own extension; two or more of MAT frames, MAT
   signals and Simulink Dataset add `_frames`, `_signals` or `_dataset`. Export asks before it replaces a file.
   The line above the buttons says what will be written: the range, how many frames, from which channels and as what.
5. **Open folder** in the status bar shows the files afterwards. **Cancel**, or an error, keeps only the files that
   are complete; the status bar and Log Info name them. Some steps, such as saving a MAT file, end before the export
   stops.

| Signal definitions | Files of **MAT signals** / **Simulink Dataset** |
|---|---|
| None, or **Use a definitions file** unticked | `<name>.mat`: one group per DBC message, its signals inside |
| A definitions file | `<name>.mat`, or `<name>_input.mat` and `<name>_output.mat` when it has both sides |

A BLF cut keeps CAN and CAN FD frames, error frames, channels, direction and nanosecond times; markers, comments
and non-CAN objects are not copied, and **Log Info** names them. ASC keeps its start time to the millisecond and
stores no ID or data for error frames. Signals keep their CAN timestamps; nothing is resampled. A message on several
channels is exported from the one the graph draws, the lowest; **Log Info** names it. A Simulink
Dataset needs MATLAB; everything else does not. What it contains and how to feed it to a model is in the
[Simulink Dataset guide](https://github.com/longvo92/can-toolbox/blob/main/docs/simulink-dataset.md).

### Signal definitions

A definitions file chooses what **MAT signals** and **Simulink Dataset** contain: the interfaces, their elements
and where each value comes from. It is one file: Excel (`.xlsx`), CSV, YAML, JSON or TXT.

1. Assign the DBC files, open **Export…** and press **Export example…**. Pick a format; the file lists every
   message and signal of those DBCs.
2. Delete what you do not need, rename interfaces and elements and fill in the empty fields. To add outputs, use
   the **Outputs** sheet, `output` in the `Side` column, or the empty output entry of a YAML, JSON or TXT file.
3. Choose the file under **Definitions file** and export. The workspace remembers it.

| Column (Excel, CSV) | Key (YAML, JSON, TXT) | Meaning |
|---|---|---|
| `Interface`, `Data Element` | `name`, `element` | The names in the MATLAB file |
| `CAN Signal` | `can_signal` | Signal name in the DBC. Blank: the element is not read from CAN and holds 0 |
| `Message` | `message` | Optional. Blank: the message with the most samples of that signal in the cut |
| `Datatype` | `dtype` | `double` (default), `single`, `boolean`, `int8` … `uint64` |
| `Value Map` | `value_map` | `CAN=model` pairs such as `0=1, 4=2`; values not listed are kept. Applied first |
| `Formula` | `formula` | Applied after the Value Map, `x` is the value: `/10`, `x*2+1`. In Excel write `x*-1`, not `-x` |
| `Constant` | `constant` | A fixed value instead of a CAN signal |
| `Enabled` | `enabled` | `FALSE` skips the row |

`Constant` cannot be used together with `CAN Signal`, `Message`, `Value Map` or `Formula`: the file is refused,
nothing is overridden. Excel example files explain this on their **Help** sheet, YAML and TXT in their comments.

Excel has the sheets **Inputs** and **Outputs**. A CSV file has one table with an extra `Side` column (`input` or
`output`); where Excel on your computer splits columns at `;`, open a `,` CSV through **Data → From Text/CSV**.
In YAML, JSON and TXT the side belongs to the interface:

```yaml
interfaces:
  - name: VehicleInputs
    side: input
    elements:
      - {element: VehicleSpeed, dtype: single, can_signal: VehicleSpeedCAN, formula: "/10"}
      - {element: Enable, dtype: boolean, constant: true}
```

If the file names a CAN Signal or Message that no assigned DBC has, **Export** lists them first: **Continue**
writes those elements as 0, **Cancel** exports nothing.

## DBC Compare

![The DBC Compare window](images/en/compare.png)

1. **Tools → DBC Compare…**, then choose **Files** or **Folders** and select the OLD and NEW inputs of the same
   type.
2. In **Settings → Settings…** choose the **GUI Language** and **Report Language**. Leave **Report Path** empty to
   save `compared_<old>_vs_<new>.xlsx` beside NEW, or choose a path.
3. In folder mode, **Manual Pairing…** forces DBC pairs or marks OLD files **Removed**. Saved pairs override
   automatic matching; unlisted OLD files count as removed and unreferenced NEW files as added.
4. **ECU Pairing…** renames ECU nodes for the comparison; the report keeps the original names.
5. **ECU Focus** scans both inputs; check the nodes to include with **Select ECUs…**. A selected transmitter
   includes all its changed signals; a selected receiver only its own. Changing the inputs or the ECU pairing clears
   the selection.
6. **Include Unchanged** also lists unchanged messages and signals.
7. In folder mode, **Ignore Routed Messages** hides gateway copies (see below).
8. Click **Run Compare**; the report is written automatically. Click **Open Report**.

The finished status shows file errors and pairs that need review. **Report incomplete** means some inputs could
not be compared, and zero changes in such a report does not mean equality.

### How matching works

Same-path DBCs are paired first, then renamed files are searched for. Inside paired files messages match by frame
key, then name, then a rename score; signals match by name, then a rename score. Rename confidence (**High**,
**Medium**, **Low**) is a heuristic, so review Medium and Low rows. A message moved to another DBC or a signal
moved to another message appears as Added/Removed.

### Routed messages

A gateway ECU receives a message on one bus and sends it again on another. Each bus is one DBC in the folder, so
the same change shows up twice. **Ignore Routed Messages** hides the copy and keeps the original. A message is a
routed copy when another DBC of the same baseline has a message with the **same name** that a node of the ECU
**receives**, and the same ECU **sends** this copy.

The ECU can have a different node name on each bus. In **Routing Pairs…**, pair those names, for example `IVC_P`
(PCAN) with `IVC_D` (DiagCAN). Nodes with the same name on two buses are joined without a pair. A row is hidden
only when its message is routed on every side where it exists, so a routing that changes between OLD and NEW stays
visible. **Summary** lists the pairs, how many routed messages were hidden and each routed copy found.

### The Excel report

- **Summary** comes first: Complete or Incomplete, the matching policy, change totals, coverage, file diagnostics
  and ECU mappings.
- **DBC Overview** appears in folder reports only. **Message Details** and **Signal Details** can be filtered by
  type, CAN ID or ECU; rename rows show their confidence and match reason.
- Names have separate OLD and NEW columns. Other fields show an equal value once, or a change as `old->new`.
  **Changed Properties** lists the deltas, for example `Start Bit: 56->57; Length: 8->16`.
- Close the workbook before running the comparison again. Duplicate message names, frame keys or signal names are
  parse errors: a direct-file comparison stops, a folder comparison produces a partial report.

## Keyboard shortcuts

| Keys | Does |
|---|---|
| Ctrl+K | Command search: run a command, open a recent log or plot a signal |
| Ctrl+O / F5 | Open a log / reload it |
| Ctrl+N / Ctrl+S | New workspace / save workspace |
| Ctrl+E | Export |
| Ctrl+G | Go to Time |
| Ctrl+F / F3 / Shift+F3 | Search the trace / next match / previous match |
| Ctrl+T | New Graphics |
| Ctrl+Shift+F | Graphics Focus |
| Shift+wheel | Scroll the lanes |
| Ctrl+Z | Undo Remove (signals, groups, markers) |
| Ctrl+0, Ctrl+Shift+X, Ctrl+Shift+Y | Fit, Fit X, Fit Y |
| Ctrl++ / Ctrl+- | Zoom in / out |
| Ctrl+. / Ctrl+, | Cursor / 2 Cursors (again to switch off) |
| ← / → | Step t1 one sample |
| M, Alt+← / Alt+→ | Add a marker; previous / next marker |
| F9 / Esc, Shift+F9 | Start / stop a measurement (in the trace, Esc clears a reference frame first) |

## More documentation

The [README](https://github.com/longvo92/can-toolbox#documentation) links this guide, the Vietnamese guide,
[Migrating from 1.0](https://github.com/longvo92/can-toolbox/blob/main/docs/migration-2.0.md), the architecture
notes and the changelog; [Releases](https://github.com/longvo92/can-toolbox/releases) has the downloads.

## Good to know

- The viewer never replays or simulates a log.
- BLF objects other than CAN frames (LIN, Ethernet, comments) are listed in **Log Info** but are not shown in the
  trace or copied into a cut.
- DBC rename detection is heuristic; moves across messages or files show as Added/Removed.
- A CSV written by Export opens again here but has no error-state-indicator flag.
