# Migrating to CAN Toolbox 2.5

Version 2.5 turns the open logs into the sources of one **measurement**, as CANoe's Offline Mode
does: each log can be enabled, shifted by an offset and given a channel mapping, and the enabled
logs are merged into the one trace, graph and export you see. A single log behaves exactly as before.

## What changes

| Before | Now | What to do |
|---|---|---|
| One **active** log: the trace, graph and status bar show only that log | Every open log is a source; the **enabled** sources are merged. With one enabled source nothing differs | Nothing. Double-clicking a log, or **Enable only this**, is the old *Set Active* |
| Workspace format 5 (`log`, `logs`, `active`, `channels`) | Format 6, one `measurement` block (sources, merge mode, channel mapping sets) | Older workspaces open as they are: the log that was active becomes the only enabled source, the others open disabled. Workspaces saved by 2.5 do not open in 2.4 and older |
| Export had a *Channel mapping* text box (`1=2, 2=1`) | Export has a **Channel mapping** list of the sets made in **Measurement → Channel Mapping…**; **None** writes the channels as shown | Make a set with the pairs you used to type. The typed value was never stored, so no workspace or setting needs converting |
| Logs tab: Name, Duration, Frames, Channels, Path | **Active** (tick to enable), **Source**, **Start**, **End**, **Offset**, **Channel Mapping**, **Frames**, **Channels**, **Path** | Nothing. Tick several logs to merge them; **Measurement → Merge by Date/Time / Time Stamp Only** picks how |
| Opening a log made it the only one shown | Opening a log still shows it alone; **Measurement → Add Logs…** and **Add Folder…** add logs beside the enabled ones | Use Add Logs… when you want them merged |
| `canlog.export.parse_channel_map` (`ValueError`) | `canlog.channel_map.parse_pairs` (`ChannelMapError`, a `ValueError`) returning `ChannelPair`s | Replace the import; the accepted text (`1=2`, `1>2`, `1->2`, `1→2`) is the same |
