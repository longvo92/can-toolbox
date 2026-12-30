# Graphics v2 trial

The approved desktop reference is CAN-Toolbox-v2.html. Replace Balanced and Analysis with Normal. Keep Graphics focus. Preserve the native offline Qt application and existing commands, workspace and settings compatibility. The demo data belongs in a synthetic test fixture. Never seed a user's workspace.

## P1 — Read real measurements at scale

1. Default Trace to a separate floating dock on first use. Support explicit dock, float, close and reopen. Restore user choices and constrain floating geometry to available screens. Normal restores the user's resizable signal splitter. Graphics focus hides only Signals and restores the previous width on exit. Do not move Trace when switching tabs or modes.
2. Keep one SignalSet, SignalPanel and GraphPanel per tab. Use a dense tree with roughly 23 logical pixels per row at standard DPI, font-aware sizing, swatch, checkbox, Signal, C1, C2, signed delta and Unit. Preserve optional statistics, numeric alignment, full-name tooltips, existing grouping and one-cursor behavior. Clearly distinguish missing values from zero.
3. Replace the offline 20-curve ceiling in stacked view with vertically scrollable readable lanes. Exercise 100 visible signals in ten groups. Bound active plots to the viewport plus a small buffer, reuse cached series, draw only the active page, retain lane identity, scale, colors, groups, cursor positions, markers and gaps through scrolling. Keep live capture safeguards and disclose any limits. Keep overlay and shared-axis capabilities with honest units.
4. Show samples is essential. Preserve its setting and toolbar action, default on. Draw markers at actual decoded sample timestamps and values when spacing permits, including after scroll, zoom, theme and tab changes. Avoid synthetic points, interpolation across gaps or confusing cursor intersections with samples. Test sparse, dense to zoomed, irregular timestamps, gaps and disabled markers. Verify visually with a zoomed screenshot.
5. Apply graphite and indigo tokens in theme.py, blue, orange, teal, violet first. Ensure small labels meet 4.5 to 1 and curves 3 to 1 on their backgrounds. Keep markers and cursors distinct in both themes. Make active state and primary actions easy to identify.

## P2 — Organize and compare

1. Per-tab search by signal or group, expand and collapse all, tri-state group visibility, show and hide matching rows, Ctrl and Shift selection. Preserve selection, expansion, filter and scroll on tab switches. Grouping and plot lanes must remain independently controllable. Retain manual group creation, rename and drag ordering.
2. Keep add, rename, close and duplicate tab. Copy or move selected signals between tabs, preserve assignments and handle duplicates and cancellation without loss. Support dropping onto a destination tab. Sync time and cursors by default with an independent mode. Leave measurement and Trace shared. Persist durable layout and tab configuration with backward-compatible defaults.
3. Improve Export hierarchy and primary action. Collapse irrelevant definitions controls for raw formats, retain selections, summarize range, channels and selected formats accurately. Preserve validation and single-cut export. Keep actions reachable on short screens.

## P3 — Desktop polish and trial gate

Keep dedicated toolbar buttons for Fit, Fit X, Fit Y, Zoom In and Zoom Out. Verify independent time and value fitting, fixed Y behavior and existing shortcuts. Preserve the cursor, change navigation and sample commands even where the HTML omits them.

1. Refine spacing, icons, localized tooltips and shortcuts. Check EN and VI clipping, both themes, 1366×768 and high DPI. Use native menu and command palette access. Update guides in both languages, decisions, architecture and changelog.
2. Exercise 100 unique signals, ten groups and six tabs including All, Powertrain, Battery, Thermal, Braking and E-drive. Verify last lane, switching back, reloading a workspace, focus restore, dock persistence, filter, copy and move, sync and sample markers. Add deterministic work-count regression tests for offscreen plots and hidden tabs. Keep golden files and performance budgets unchanged.
3. Run targeted tests per task, full pytest, Ruff, GUI smoke and applicable speed checks. Build an isolated local Windows trial with scripts/build.py build_exe and separate dist and work directories. Smoke-test the packaged GUI and report any unverified workflows or remaining issues. No publication.
