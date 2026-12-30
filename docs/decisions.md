# Decisions

Choices the owner has settled, with the reason. Do not reopen them or ask again; the owner may change one at any time, and then its line here is replaced. One line per decision. How things work is in [architecture.md](architecture.md), what changed for users in the [changelog](../CHANGELOG.md).

## Product

| Decision | Why |
|---|---|
| Main user is the owner and colleagues doing MBD; GitHub users come second (2026-12-22) | The app is built for daily work with real logs |
| Live measurement receives and records only: no sending, replay or simulation (2026-12-22) | It is a viewer, not a CANoe replacement on the bus |
| CAN and CAN FD with DBC only (2026-12-22) | Other buses and formats wait until the owner needs them |
| Workspaces and settings always open in newer versions; other formats may break with a changelog entry (2026-12-22) | Losing a setup costs the user work; compatibility code for unused formats costs more than it gives |
| One exe, GUI only, no command line (2.0) | One thing to build, test and explain |
| DBC comparison is developed in dbc-compare-tool and vendored here | The smaller app stays available on its own, with one source of truth |

## Logs and DBC

| Decision | Why |
|---|---|
| Every channel of a log is loaded; there is no channel choice (2.6) | Frames left out without the user noticing mislead |
| No channel mapping (removed in 2.9) | Redoing it for each bus configuration was too much work; plotted signals follow their message instead |
| A message on several channels is drawn from the lowest one, and the status bar says so (2.9) | Predictable, and the user is told |
| DBCs are not assigned to channels automatically | "All channels" already covers it |
| Vector and PCAN first for live capture (2.7) | These are the interfaces used at work |
| Files a workspace names that are gone are asked for, as CANoe does; the workspace still works without them | A missing log must not block the rest |

## Trace and graphics

| Decision | Why |
|---|---|
| Several Graphics tabs; only the one on screen decodes and draws | Speed |
| On an open log every ticked signal is drawn, in lanes of readable height that scroll, with markers on real samples; only a running measurement is limited to 20 (2026-12-30) | Inspect large groups without compressing the plots; live must keep up |
| Every signal in the list shows its value at the cursors, drawn or not (2.14.1); a running measurement decodes only the drawn ones of a list past 20. Min, Max and the other statistics are columns to switch on (2026-12-30) | Blank values hide information; a dense list reads faster |
| A lane's name always runs up the left edge, cut with … in the middle in a low lane; never level beside the values (replaces 2.13) | Beside a value text it reads as one sentence; signals of one message often differ at the end |
| One cursor or two, as exclusive buttons; the value label shows only near a cursor line | Fewer things moving on screen |
| The Trace starts floating and docks on request. Normal shows the signal list at the width the user gave it; Graphics Focus hides only that list (2026-12-30) | Give Graphics space while keeping the user's layout |
| Graphics tabs share time and cursors by default, with a switch for independent tabs; markers and the Trace are always shared (2026-12-30) | Comparing tabs is the usual case |
| Show a float control on dockable panels, including the active panel in a tab group, and a dock control when floating | New users should discover separate windows without guessing a drag gesture |
| Trace search and DBC Lookup share one VS Code style find bar (2.15) | One way to search, familiar to engineers |
| DBC Lookup is its own window in Tools and searches the files in DBC Files, no log needed (2.15) | It is a separate task from reading a log |

## Export

| Decision | Why |
|---|---|
| One signal-definitions file, optional: Excel, CSV, YAML, JSON or TXT; no merging and nothing picked up beside the exe (2.14) | Two sources that override each other confuse |
| Names missing from the DBCs are listed before the export, and the user continues or cancels (2.14) | Zeros written silently mislead |
| Example files explain their own columns and rules (2.14) | Users fill them in without the guide |

## Interface

| Decision | Why |
|---|---|
| Guide users through opening a log, adding a DBC and plotting a signal in the empty graph | New users need to see that raw traffic loaded and what they can do next |
| Show the load summary inline and keep Log Info available on demand | A popup can obscure the next step |
| Bundle the sample BLF and DBC inside the single exe for Explore sample data | A first-time user can try plotting offline without downloading files |
| Keep a clickable active measurement summary visible after plotting | Users need to know which logs contribute to the data |
| Show existing shortcuts in localized tooltips | Users can learn keyboard actions while using the mouse |
| Menus hold commands, options are in Settings; the Settings menu stays (2.14) | Options scattered over menus were hard to find |
| No icon toolbar and no Start button; no View entry for the command palette (2.13) | They repeated what the menus or the menu bar already show |
