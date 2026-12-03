# Migrating to CAN Toolbox 2.10

Version 2.10 makes export safer and tidies the window.

## What changes

| Before | Now | What to do |
|---|---|---|
| MAT frames, MAT signals and Simulink Dataset all wrote `<name>.mat`; the last one ticked won | With two or more ticked: `<name>_frames.mat`, `<name>_signals.mat`, `<name>_dataset.mat`. With input and output sides: `<name>_dataset_input.mat`, `<name>_dataset_output.mat` and so on. With one ticked the names are unchanged | Update scripts that read `<name>.mat` from such a run |
| Existing files were replaced silently | Export asks first; **No** keeps them | Nothing |
| The signal list showed the **y** column | Hidden; right-click the list header to show it. Saved column widths reset once | Nothing |

## Window layout

| Before | Now | What to do |
|---|---|---|
| Logs and DBC Files were tabs beside the trace | A left column | A saved window layout resets once |
| Statistics and Log Info opened as floating windows | Docked, one tab group with Markers, right of the trace | Drag a tab out to float it |
| | Below 1200 px of width the side panels are folded away | Open one from **View** |

## Trace search

| Before | Now | What to do |
|---|---|---|
| A **Filter** button, on or off | **Filter** / **Find**; ◀ ▶ work in Find | Nothing |
| **Filters** menu | **Show** | Nothing |
| A term starting with `!` was a name fragment | It excludes what it matches. A workspace saved with such a search shows no frames in 2.9 | Nothing |

## For code that drives the engine or the window

- `ExportJob` has `overwrite` (default `False`), `stem(fmt)` and `candidate_paths()`. `run_export`
  raises `FileExistsError` before writing anything when a candidate exists and `overwrite` is false.
- `blf_mat.converter.convert` returns the list of files it wrote instead of an int.
