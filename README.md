<div align="center">

# CAN Toolbox

**Read CAN logs like a trace, plot the signals, cut and convert them — and compare DBC baselines in Excel.**

[![CI](https://github.com/longvo92/can-toolbox/actions/workflows/test.yml/badge.svg?branch=main)](https://github.com/longvo92/can-toolbox/actions/workflows/test.yml)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-22A699.svg)](LICENSE)

[Download](https://github.com/longvo92/can-toolbox/releases/latest) · [Quick start](#quick-start) · [User Guide](resources/help/user_guide.md) · [Migrating from 1.0](docs/migration-2.0.md) · [Changelog](CHANGELOG.md)

</div>

A Windows desktop app for CAN work. Open a BLF, ASC, MF4 (e.g. [CANedge](https://www.csselectronics.com/products/can-bus-data-logger-4g-lte-canedge3-gnss)), PEAK TRC, candump or CSV log as a
CANoe-style trace decoded with your DBC files, plot its signals with measurement cursors, and
write the part you need as BLF, ASC, MF4, CSV, MATLAB data or a Simulink Dataset. A DBC
comparison that reports changes in Excel is built in.

![Log Viewer](docs/screenshot_logview.png)

## Features

| Area | Use it to |
|---|---|
| Trace | Read frames and expand them into decoded signals; filter by ID, name or signal condition; sort, find, pin and compare frames |
| Graphics | Plot signals in groups and tabs, read values at two cursors, add markers, save the plots as a PNG |
| Several logs | Keep logs open together, merge them by date/time or time stamp, shift or renumber channels |
| Export | Cut by range, cursors or trace filter and write every format you need from the same cut |
| DBC Compare | Compare DBC files or whole baselines, pair renamed files and ECU nodes, hide gateway-routed copies, review OLD/NEW values in Excel |
| Everywhere | Light and dark theme, English or Tiếng Việt, drag & drop, saved workspaces |

<div align="center">

![Export](docs/screenshot_export.png)

</div>

## Quick start

1. Download the Windows `.exe` from [Releases](https://github.com/longvo92/can-toolbox/releases/latest) and open it. No Python is needed.
2. **File → Open Log…**, or drop log files on the window, then **File → DBC Files…** to assign databases.
3. Expand a frame to read its signals; double-click a signal in **View → Signal Browser** to plot it.
4. **Tools → Export…** writes the formats you tick.
5. **Tools → DBC Compare…** opens the comparison; **Settings → Settings…** holds language, theme and MATLAB.

Sample DBCs are in [examples/old](examples/old) and [examples/new](examples/new); mapping examples are in [examples/blf](examples/blf).

## Outputs

| Job | Output |
|---|---|
| Export, frame formats | `<name>.blf`, `.asc`, `.mf4`, `.csv`, or `.mat` with a `Frames` struct |
| Export, MAT signals | `<name>.mat`, or `<name>_input.mat` and `<name>_output.mat` |
| Export, Simulink Dataset | `<name>.mat`, written through MATLAB |
| DBC Compare | `compared_<old>_vs_<new>.xlsx` beside NEW, or a path you choose |

## Requirements and install

- Windows. MATLAB is needed only for the Simulink Dataset format.
- To run from source, use Python 3.11+:

```powershell
git clone https://github.com/longvo92/can-toolbox.git
cd can-toolbox
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\run_gui.bat
```

## Limitations

- GUI only; there is no command line mode.
- MAT frames, MAT signals and a Dataset all write `<name>.mat`; ticking more than one in a run leaves the last.
- The viewer never replays or simulates a log. BLF objects other than CAN frames are listed in **Log Info**, not shown or exported.
- DBC rename detection is heuristic; review Medium and Low confidence rows.

## Documentation

- [User Guide](resources/help/user_guide.md) · [Hướng dẫn tiếng Việt](resources/help/user_guide_vi.md)
- [Migrating from 1.0](docs/migration-2.0.md) · [Simulink Dataset export](docs/simulink-dataset.md) · [Architecture](docs/architecture.md) · [Changelog](CHANGELOG.md)

Only need DBC comparison? [dbc-compare-tool](https://github.com/longvo92/dbc-compare-tool) is the smaller app with the same engine and report; this repository vendors its code.

## License

[MIT](LICENSE) · Long Vo Thien
