# Simulink Dataset export

**Simulink Dataset** turns a cut of a CAN log into a MATLAB `.mat` file holding a
`Simulink.SimulationData.Dataset` named `Scenario`: one element per interface, each with one
`timeseries` per signal, ready to feed a model's inputs. It is one of the output formats of
**Tools → Export…** (see the [User Guide](../resources/help/user_guide.md#export)).

If you only need the decoded values in MATLAB and do not need a Dataset object, export
**MAT signals** instead: the same decoding, written as plain structs, with no MATLAB installed.

## What you need

- **MATLAB with Simulink** on the same computer. CAN Toolbox starts it once, headless
  (`matlab -batch`), to build the Dataset objects. Nothing else of MATLAB is used.
- **A DBC file** assigned in the viewer (**File → DBC Files…**). It decodes the CAN values. A definitions file
  is optional.
- A log (or a cut of one) that has frames for those signals.

CAN Toolbox uses the **MATLAB executable** set in **Settings → Settings…** (MATLAB section). When
that is blank it looks for `matlab` on the `PATH`, then for the newest `R*\bin\matlab.exe` under
`C:\Program Files\MATLAB`; **Detect** in the Settings window shows what it would use. A path that is
set but does not exist is an error, not a reason to look elsewhere. Without MATLAB the export stops
with "MATLAB was not found. Set the executable in Settings, or export MAT files instead of a
Dataset."

## Export steps

1. Open the log, assign the DBC files, and optionally set the cut (time range, cursors or the
   trace filter) in the Export dialog.
2. In **Output formats** tick **Simulink Dataset (*.mat)**. To choose the interfaces yourself, pick a file under
   **Definitions file** (**Export example…** writes one from your DBCs).
3. Choose the **Output folder** and **File name**, then **Export**.

The cut is made once and every ticked format is written from it. A DBC assigned to one channel
decodes only that channel.

## How the interfaces are defined

- **DBC names** (no definitions file, or **Use a definitions file** unticked). Every DBC message becomes an
  interface named after the message, and every signal an element named after the signal (names are made valid
  MATLAB names; clashes get `_2`, `_3`). All elements are `double`.
- **Definitions file** (Excel, CSV, YAML, JSON or TXT). You name the interfaces (`input` or `output` side), the
  elements, each element's data type and which CAN signal, in which message, feeds it, plus an optional
  **Value Map**, **Formula** or **Constant**. The columns and keys are listed in the
  [User Guide](../resources/help/user_guide.md#signal-definitions); `examples/blf/` holds samples.
- Data types follow the definition (`double`, `single`, `boolean`, `int8`…`uint64`). Integers are
  rounded to the nearest and saturate; they do not wrap.

## What the file contains

```matlab
S = load('drive.mat');                  % the variable is Scenario
Scenario = S.Scenario;
Scenario.getElementNames                % one name per interface
bus = Scenario{1};                      % a struct: one timeseries per element
bus.VehicleSpeed.Time(1:3)
bus.VehicleSpeed.Data(1:3)
```

- Time is in **seconds from the first frame of the cut**; the first frame written is t = 0. The
  **Time base** choice of the Export dialog does not change it.
- Each `timeseries` uses **zero-order hold** interpolation, which matches a signal that keeps its
  value until the next frame.
- With a definitions file, an **input** element whose first sample is after 0 s gets a sample of 0 at t = 0, so
  the model has a defined value from the start. The Value Map and formula apply to the logged samples only, not
  to that 0. Outputs get no added sample.
- An element that has no CAN signal, or whose signal never appears in the cut, is not left out:
  it holds a default (0, or `false`) for the whole duration, untouched by the Value Map and formula. The export
  log gives counts, such as `warnings: no_mapping=3`, for `no_mapping`, `not_in_dbc` and `no_blf_samples`.
- A CAN Signal or Message no assigned DBC has is listed before the export. If you continue, the element holds a
  plain 0 and the log names it.
- When a signal name exists in several DBC messages, the one with the most samples in the cut is
  decoded, and `ambiguous_dbc` counts the cases where more than one had frames.
- Input and output sides are written to separate files when the definitions have both
  (`<name>_input.mat`, `<name>_output.mat`); with one side the file is just `<name>.mat`.
- Files are saved as `-v7.3` MAT files.

## Using it in Simulink

This is regular MATLAB and Simulink usage, not something CAN Toolbox checks for you:

```matlab
load('drive.mat');                      % Scenario
out = sim('MyModel', 'LoadExternalInput', 'on', 'ExternalInput', 'Scenario');
```

Or open **Model Configuration Parameters → Data Import/Export**, tick **Input** and enter
`Scenario`. In the Signal Editor, **Import** accepts the `.mat` file; for one signal, a `From
Workspace` block takes a single `timeseries` such as `Scenario{1}.VehicleSpeed`.

## When it fails

| Message | What to do |
| --- | --- |
| MATLAB was not found | Set the executable in **Settings → Settings…** (MATLAB section), or export MAT signals. |
| MATLAB executable does not exist: … | The path in Settings points at nothing; correct it, or clear it to use `PATH` and the install folders. |
| MAT signals and Simulink Dataset need a DBC file … | Assign a DBC in the viewer, or export MAT frames. |
| MATLAB Dataset packaging failed with exit code N | MATLAB's own output is shown in the export log. Check the licence (Simulink) and that the output folder is writable. |
| Signals show only defaults | The CAN Signal is blank or not in the DBC (`no_mapping` / `not_in_dbc` in the log), or the DBC is assigned to a channel that has no frames of it (`no_blf_samples`). |

## What is verified

The conversion, the element and status rules and the file names are covered by tests. The
MATLAB step is tested with a mocked MATLAB only, so a run against a licensed MATLAB and Simulink
installation is a separate check that has to be done on your machine.
