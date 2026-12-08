"""What the window does with its sources: open, add, enable, offset, merge and locate logs, and read them one at a time.

The open logs are a :class:`LogSet`; this controller drives the one worker that reads them or builds their merged
view, and keeps the state of that work. The reads, offsets and builds it has pending are cleared by
:meth:`reset` (a new workspace).
"""

from __future__ import annotations

import dataclasses
import math
from functools import partial
from pathlib import Path

from PySide6.QtWidgets import QDialog

from can_toolbox.canlog.workspace import OFFSET_LIMIT_S
from can_toolbox.ui.logview.dialogs import LOG_FILTER, SETTINGS_PREFIX
from can_toolbox.ui.logview.log_set import LogEntry, MissingSource
from can_toolbox.ui.logview.tasks import Task, build_merged_view, load_view, rebuild_view


class SourceController:
    """Owns the queue of logs to read, the merged-view build and the notes about a batch of added logs."""

    def __init__(self, window) -> None:
        self.window = window
        # Per-session state: a new workspace clears it in reset() (batch and loading_* belong to one read and
        # end with it); add new state there as well.
        self.queue: list[str] = []
        # Logs to shift again from memory (an offset change) instead of reading the file.
        self.rebuild_paths: set[str] = set()
        self.loading_offset = 0
        self.requested_offset: dict[str, int] = {}
        # Logs read for Add Logs / Add Folder: enabled beside the others instead of alone.
        self.add_also: set[str] = set()
        # Missing logs being pointed at a file: ``{new path: MissingSource}`` until that file is read.
        self.locating: dict[str, MissingSource] = {}
        # True while the read in progress is a Locate; if its missing log is removed meanwhile, the result is dropped.
        self.loading_locate = False
        # The merged view is built on the one worker, after loads; a change asks for another build and
        # a result older than the last request is dropped.
        self.build_pending = False
        self.build_generation = 0
        self.build_dbcs: list = []
        # Zoom and cursors a change of settings hands on to the view that replaces the one on screen.
        self.inherited: tuple | None = None
        # The logs of the folder being added, and the ones among them that could not be read.
        self.batch_paths: set[str] = set()
        self.batch_failed: list[tuple[str, str]] = []
        # What to say about a folder once the merged view of it is on screen (that view sets its own status).
        self.batch_status: tuple[str, dict] | None = None
        # True while the worker builds a merged view.
        self.building = False
        # The DBC set the running load was started with.
        self.loading_dbcs: list[tuple[str, int]] = []

    def reset(self) -> None:
        """Forget the pending reads, offsets and builds of the session (a new workspace)."""
        self.queue.clear()
        self.requested_offset.clear()
        self.add_also.clear()
        self.locating.clear()
        self.rebuild_paths.clear()
        self.build_pending = False
        self.inherited = None

    def open_logs(self, paths) -> None:
        """Open several logs: one worker at a time, in the order they were given."""
        if self.window._blocked_online():
            return
        queued = []
        for path in paths:
            # A log already waiting is read once, at its first place in the queue.
            if path and str(Path(path)) not in queued and str(Path(path)) not in self.queue:
                queued.append(str(Path(path)))
        if not queued:
            return
        if self.window.is_busy():
            # A load is running: the whole batch keeps its order behind it.
            self.queue.extend(queued)
            return
        self.queue.extend(queued[1:])
        self.open_log(queued[0])

    def open_log(self, path: str) -> None:
        """Read a log, or rebuild its view from what is in memory when only its offset changed."""
        if not path:
            return
        if self.window.is_busy():
            self.queue.append(str(Path(path)))
            return
        self.window.open_folder_button.hide()
        self.window.log_path = str(Path(path))
        self.loading_locate = self.window.log_path in self.locating
        self.window._settings.setValue(SETTINGS_PREFIX + "last_log", self.window.log_path)
        self.window._remember_log(self.window.log_path)
        self.window._update_file_label()
        assignments = self.window._assignments()
        self.loading_dbcs = list(self.window.dbc_assignments)
        log_path = Path(self.window.log_path)
        offset_ns = self.source_offset(self.window.log_path)
        self.loading_offset = offset_ns
        known = self.window.logs.find(self.window.log_path)
        if self.window.log_path in self.rebuild_paths and known is not None:
            # Shift the frames in memory again, do not read the file.
            log = known.log
            work = lambda task: rebuild_view(log, assignments, task, offset_ns=offset_ns)  # noqa: E731
            status = "Applying the offset to {name}…"
        else:
            work = lambda task: load_view(log_path, assignments, task, offset_ns=offset_ns)  # noqa: E731
            status = "Reading {name}…"
        self.rebuild_paths.discard(self.window.log_path)
        self.window._retire_worker()
        self.window.worker = Task(work)
        self.window.worker.progress.connect(self.window.progress.setValue)
        self.window.worker.succeeded.connect(self.on_loaded)
        self.window.worker.failed.connect(self.on_failed)
        self.window.worker.finished.connect(partial(self.on_worker_finished, self.window.worker))
        self.window.progress.setValue(0)
        self.window.progress.show()
        self.window.cancel_button.show()
        self.window._set_status(status, name=log_path.name)
        self.window.worker.start()
        self.window.busy_changed.emit(True)
        self.window._set_controls_enabled()

    def source_offset(self, path: str) -> int:
        """Offset of a log: a change just asked for, the open source's, or the one a workspace being opened
        gives it."""
        key = str(Path(path))
        known = self.window.logs.find(path)
        if known is not None:
            return self.requested_offset.get(key, known.offset_ns)
        located = self.locating.get(key)
        if located is not None:
            return located.source.offset_ns
        pending = self.window.workspace_control.pending
        for source in pending.sources if pending is not None else ():
            if str(Path(source.path)) == key:
                return source.offset_ns
        return 0

    def enable_only(self, entry) -> None:
        """Show one log on its own, with the zoom and cursors it had (the old *Set Active*)."""
        if entry is None or self.window.is_busy():
            self.window.logs_panel.refresh()
            return
        self.inherited = None
        self.window.logs.set_active(entry)
        self.window._update_file_label()

    def enable_all(self) -> None:
        if self.window.is_busy() or not len(self.window.logs):
            return
        self.window._snapshot_graph_state()
        self.window.logs.enable_all()
        self.enabled_changed()

    def disable_sources(self, entries) -> None:
        if self.window.is_busy():
            self.window.logs_panel.refresh()
            return
        self.window._snapshot_graph_state()
        self.window.logs.set_enabled_only([entry for entry in self.window.logs.enabled_entries() if entry not in set(entries)])
        self.enabled_changed()

    def set_source_enabled(self, entry, enabled: bool) -> None:
        """Tick or untick a log: the enabled logs are merged, and the zoom and cursors stay."""
        if entry is None or self.window.is_busy() or entry.enabled == enabled:
            self.window.logs_panel.refresh()
            return
        self.window._snapshot_graph_state()
        self.window.logs.set_enabled(entry, enabled)
        self.enabled_changed()

    def enabled_changed(self) -> None:
        self.window._update_file_label()
        if self.window.logs.merging:
            self.request_build()
        elif self.window.logs.current is not None:
            self.window._show_current_view()  # a single log shows at once, with the zoom it inherits

    def set_merge_mode(self, mode: str) -> None:
        """Merge by date/time or by time stamp only; with several enabled logs the view is built again."""
        if self.window._blocked_online():
            return
        if mode == self.window.logs.merge_mode:
            return
        if self.window.is_busy():
            self.window.merge_date_time_action.setChecked(self.window.logs.merge_mode == "date_time")
            self.window.merge_timestamp_action.setChecked(self.window.logs.merge_mode != "date_time")
            return
        self.window.logs.merge_mode = mode
        self.window.merge_date_time_action.setChecked(mode == "date_time")
        self.window.merge_timestamp_action.setChecked(mode != "date_time")
        if self.window.logs.merging:
            self.window._snapshot_graph_state()
            self.request_build()

    def set_source_offset_text(self, entry, text: str) -> None:
        """Offset in seconds as typed in the Logs panel (a decimal comma is fine, negative too)."""
        try:
            seconds = float(text.strip().replace(",", "."))
            if not math.isfinite(seconds) or abs(seconds) > OFFSET_LIMIT_S:
                raise ValueError(text)
        except ValueError:
            self.window._set_status("The offset is a number of seconds, for example 1.5 or -0.25: {text}", text=text.strip())
            self.window.logs_panel.refresh()
            return
        self.set_source_offset(entry, round(seconds * 1e9))

    def set_source_offset(self, entry, offset_ns: int) -> None:
        """Shift one log in time; its own view and, when enabled with others, the merged view follow."""
        if entry is None or self.window.is_busy() or offset_ns == entry.offset_ns:
            self.window.logs_panel.refresh()
            return
        key = str(Path(entry.path))
        self.requested_offset[key] = offset_ns
        self.rebuild_paths.add(key)
        if entry.enabled:
            self.window._snapshot_graph_state()
        self.open_logs([entry.path])

    def request_build(self) -> None:
        """Ask for the merged view of the enabled logs; it is built once the worker is free."""
        self.queue_build()
        if self.build_pending and not self.window.is_busy():
            self.start_build()

    def queue_build(self) -> None:
        """Note that the merged view is out of date; the worker builds it when it is free (never between
        the files of a batch)."""
        if not self.window.logs.merging:
            self.build_pending = False
            return
        self.build_generation += 1
        self.build_pending = True

    def abandon_merge(self) -> None:
        """A merged build was cancelled or failed: show one log again instead of a merge that is not there.

        The enabled logs would otherwise stay ticked and labelled merged while the trace, statistics and
        Export still covered only the log that was on screen.
        """
        self.build_pending = False
        self.window.workspace_control.deferred = None
        self.inherited = None
        self.batch_status = None
        enabled = self.window.logs.enabled_entries()
        if len(enabled) < 2:
            return
        shown = self.window.logs.current if isinstance(self.window.logs.current, LogEntry) else None
        self.window.logs.set_enabled_only([shown if shown in enabled else enabled[0]])
        self.window._update_file_label()
        self.window.logs_panel.refresh()

    def start_build(self) -> None:
        if not self.window.logs.merging or self.window.workspace_control.pending is not None:
            if not self.window.logs.merging:
                self.build_pending = False
            return
        self.build_pending = False
        generation = self.build_generation
        measurement = self.window.logs.measurement()
        assignments = self.window._assignments()
        self.build_dbcs = list(self.window.dbc_assignments)
        self.window._retire_worker()
        self.window.worker = Task(lambda task: build_merged_view(measurement, assignments, task))
        self.window.worker.progress.connect(self.window.progress.setValue)
        self.window.worker.succeeded.connect(lambda view: self.on_built(generation, view))
        self.window.worker.failed.connect(self.on_build_failed)
        self.window.worker.finished.connect(partial(self.on_worker_finished, self.window.worker))
        self.window.progress.setValue(0)
        self.window.progress.show()
        self.window.cancel_button.show()
        self.window._set_status("Merging {count} logs…", count=len(self.window.logs.enabled_entries()))
        self.building = True
        self.window.worker.start()
        self.window.busy_changed.emit(True)
        self.window._set_controls_enabled()

    def on_built(self, generation: int, view) -> None:
        if generation != self.build_generation or not self.window.logs.merging:
            return  # the enabled logs changed while this was built; the newer build follows
        if self.build_dbcs != self.window.dbc_assignments:
            from can_toolbox.canlog.database import LogDatabase

            view.set_database(LogDatabase.load(self.window._assignments()))
        if self.window.logs.current is not None and self.inherited is None:
            self.window._snapshot_graph_state()
        self.window.logs.set_merged_view(view)
        if self.window.workspace_control.deferred is not None:
            workspace, self.window.workspace_control.deferred = self.window.workspace_control.deferred, None
            self.window.workspace_control.restore_view_settings(workspace)
            self.window.workspace_control.mark_clean()
        if self.batch_status is not None:
            status, self.batch_status = self.batch_status, None
            self.window._set_status(status[0], **status[1])
        if view.log.warnings or view.log.issues:
            self.window._show_log_notes()

    def on_build_failed(self, message: str) -> None:
        self.abandon_merge()
        self.window._set_status("Could not merge the logs: {error}", error=message)

    def merge_notes(self) -> list[tuple[str, str]]:
        """Time overlaps and logs without a start time in the merged view on screen, as ``(kind, text)``.

        Empty unless the merged view is shown and still matches the open logs.
        """
        state = self.window.logs.merged
        if state is None or self.window.logs.current is not state or not self.window.logs.merging:
            return []
        measured = state.view.log
        sources = measured.measurement.sources
        if len(sources) != len(self.window.logs.entries) or any(
                source.log is not entry.log for source, entry in zip(sources, self.window.logs.entries)):
            return []
        names = [entry.name for entry in self.window.logs.entries]
        origin = state.view.origin_ns
        notes = []
        for item in measured.overlaps:
            notes.append(("overlap", self.window._tr(
                "Time overlap on CAN {channel}: {first} and {second} ({start}–{end} s)",
                channel=item.channel, first=names[item.first], second=names[item.second],
                start=f"{(item.start_ns - origin) / 1e9:.3f}", end=f"{(item.end_ns - origin) / 1e9:.3f}")))
        for issue in measured.issues:
            notes.append(("no_start_time", self.window._tr(
                "{name} has no absolute start time and is not merged by date/time", name=names[issue.source])))
        return notes

    def merge_entry_notes(self) -> dict:
        """The same findings per log, worded for the Logs panel: ``{entry: [(kind, text)]}``."""
        state = self.window.logs.merged
        if not self.merge_notes():
            return {}
        measured = state.view.log
        entries = self.window.logs.entries
        origin = state.view.origin_ns
        found: dict = {}
        for item in measured.overlaps:
            span = (f"{(item.start_ns - origin) / 1e9:.3f}", f"{(item.end_ns - origin) / 1e9:.3f}")
            for mine, other in ((item.first, item.second), (item.second, item.first)):
                found.setdefault(entries[mine], []).append(("overlap", self.window._tr(
                    "Overlaps {other} on CAN {channel} from {start} s to {end} s",
                    other=entries[other].name, channel=item.channel, start=span[0], end=span[1])))
        for issue in measured.issues:
            found.setdefault(entries[issue.source], []).append(("no_start_time", self.window._tr(
                "No absolute start time: not merged by date/time. Choose Measurement → Merge by Time Stamp Only.")))
        return found

    def update_merge_notice(self) -> None:
        """The first overlap or missing start time in the status bar, ``(+N more)`` for the rest."""
        notes = self.merge_notes()
        if not notes:
            self.window.merge_label.hide()
            return
        text = notes[0][1] + (self.window._tr(" (+{count} more)", count=len(notes) - 1) if len(notes) > 1 else "")
        self.window.merge_label.setText(text)
        self.window.merge_label.setToolTip("\n".join(note for _kind, note in notes))
        self.window.merge_label.show()

    def choose_added_logs(self) -> None:
        from PySide6.QtWidgets import QFileDialog

        start = str(Path(self.window.log_path).parent) if self.window.log_path else ""
        paths, _ = QFileDialog.getOpenFileNames(self.window, self.window._tr("Add Logs…"), start, LOG_FILTER)
        if paths:
            self.add_logs(paths)

    def choose_added_folder(self, folder: str = "") -> None:
        """Ask for a folder of logs (pre-filled when one was dropped) and add what it holds."""
        from can_toolbox.ui.logview.dialogs import AddFolderDialog

        start = str(Path(self.window.log_path).parent) if self.window.log_path else ""
        dialog = AddFolderDialog(self.window, self.window._binder, start, folder if isinstance(folder, str) else "")
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            files = [str(path) for path in dialog.files()]
        finally:
            dialog.deleteLater()
        self.add_logs(files, batch=True)

    def add_logs(self, paths, batch: bool = False) -> None:
        """Add logs to the measurement and enable them beside the ones already enabled.

        A ``batch`` (a folder) is reported as a whole when it is done: logs that could not be read are
        listed in Log Info, and the new logs are ordered by when they start.
        """
        if self.window._blocked_online():
            return
        fresh = []
        for path in paths:
            known = self.window.logs.find(path)
            if known is not None:
                if not known.enabled and not self.window.is_busy():
                    self.window.logs.set_enabled(known, True)
                continue
            fresh.append(str(Path(path)))
        if fresh:
            self.add_also.update(fresh)
            if batch:
                if not self.batch_paths:
                    self.batch_failed = []  # a folder added while another still loads adds to its report
                self.batch_paths.update(fresh)
            self.open_logs(fresh)
        if self.window.logs.merging:
            self.window._snapshot_graph_state()
            self.request_build()

    def discard_dropped_locate(self) -> bool:
        """True when the read that just ended was a Locate whose missing log was removed meanwhile."""
        if not self.loading_locate or self.window.log_path in self.locating:
            return False
        self.loading_locate = False
        self.requested_offset.pop(self.window.log_path, None)
        self.add_also.discard(self.window.log_path)
        self.window._set_status("Removed {name}", name=Path(self.window.log_path).name)
        return True

    def on_loaded(self, loaded) -> None:
        if self.discard_dropped_locate():
            return
        view = loaded.view
        if self.window.logs.current is not None:
            # The window binds what is on screen again below; it keeps its zoom and
            # cursors whether it or another log was (re)loaded.
            self.window._remember_graph_state()
        if self.loading_dbcs != self.window.dbc_assignments:
            # The DBCs changed while this log was read: give it the current set.
            from can_toolbox.canlog.database import LogDatabase

            view.set_database(LogDatabase.load(self.window._assignments()))
        offset_ns = self.loading_offset
        self.requested_offset.pop(self.window.log_path, None)
        also = self.window.log_path in self.add_also
        self.add_also.discard(self.window.log_path)
        located = self.locating.pop(self.window.log_path, None)
        # A located log keeps what the workspace stored: enabled beside the others, or off when it was off.
        enabled = None if located is None else bool(located.source.enabled)
        entry = self.window.logs.add(self.window.log_path, loaded, offset_ns=offset_ns, exclusive=not also,
                              enabled=enabled)
        if located is not None:
            self.relocated(located, self.window.log_path)
        # A reload of the log already shown changes no current state, so bind again here.
        self.window._show_current_view()
        if entry.enabled and self.window.logs.merging:
            self.queue_build()
        if not self.queue:
            self.window.workspace_control.finish_pending()
        if view.log.warnings or view.database.errors:
            self.window._show_log_notes()

    def relocated(self, missing: MissingSource, path: str) -> None:
        """A missing log was read from ``path``: it is no longer missing, and pins and the reference follow it."""
        old = str(Path(missing.path))
        self.window.logs.forget_missing([old])
        self.window.logs.replace_in_order(old, path)
        self.window.pins = [dataclasses.replace(key, source=path) if str(Path(key.source)) == old else key
                     for key in self.window.pins]
        if self.window.reference is not None and str(Path(self.window.reference.source)) == old:
            self.window.reference = dataclasses.replace(self.window.reference, source=path)
        self.window._refresh_pins()
        self.window._refresh_reference()
        self.window._set_status("Located {name}", name=Path(path).name)

    def locate_source(self, missing: MissingSource, path: str) -> bool:
        """Read ``path`` in place of a log of the workspace that is missing, with the offset and enabled state the
        workspace stored. False (with the reason in the status) when it cannot be used."""
        return self.locate_sources([(missing, path)]) == 1

    def locate_sources(self, pairs: list[tuple[MissingSource, str]]) -> int:
        """Locate several missing logs with one read. Each usable path is read in place of its missing log; the
        others leave the reason in the status. Returns how many paths were accepted."""
        from can_toolbox.canlog.reader import SUPPORTED_SUFFIXES

        if self.window.is_busy():
            self.window._set_status("Wait for the running task to finish.")
            return 0
        keys: list[str] = []
        for missing, path in pairs:
            key = str(Path(path))
            if not Path(path).is_file():
                self.window._set_status("Not found: {paths}", paths=key)
            elif Path(path).suffix.lower() not in SUPPORTED_SUFFIXES:
                self.window._set_status("Unsupported log format: {name}", name=Path(path).name)
            elif self.window.logs.find(key) is not None or key in self.locating:
                self.window._set_status("{name} is already open.", name=Path(path).name)
            else:
                self.locating[key] = missing
                keys.append(key)
        if keys:
            self.open_logs(keys)
        return len(keys)

    def locate_dialog(self, missing: MissingSource) -> None:
        from PySide6.QtWidgets import QFileDialog

        start = str(Path(missing.path).parent) if Path(missing.path).parent.is_dir() else ""
        path, _ = QFileDialog.getOpenFileName(self.window, self.window._tr("Locate {name}", name=missing.name), start, LOG_FILTER)
        if path:
            self.locate_source(missing, path)

    def on_failed(self, message: str) -> None:
        if self.discard_dropped_locate():
            self.window.logs_panel.refresh()
            return
        located = self.locating.pop(self.window.log_path, None)
        if located is not None:
            # Still missing; the error belongs to the file just chosen, not to the stored path.
            error = f"{Path(self.window.log_path).name}: {message}"
            self.window.logs.add_missing(dataclasses.replace(located, error=error))
        pending = self.window.workspace_control.pending
        if pending is not None:
            # A log of a workspace that cannot be read is a missing log: the workspace still opens.
            key = str(Path(self.window.log_path))
            stored = next((source for source in pending.sources if str(Path(source.path)) == key), None)
            if stored is not None:
                self.window.logs.add_missing(MissingSource(stored, "unreadable", message))
                self.window._add_session_note(
                    f"[!] {self.window._tr('Could not read {path}: {error}', path=self.window.log_path, error=message)}")
        else:
            self.window.workspace_control.pending_path = None
        # An offset that was asked for but not applied: the Logs panel shows what the log really has.
        self.requested_offset.pop(self.window.log_path, None)
        self.add_also.discard(self.window.log_path)
        self.rebuild_paths.discard(self.window.log_path)
        if self.window.log_path in self.batch_paths:
            self.batch_failed.append((self.window.log_path, message))
        self.window.logs_panel.refresh()
        self.window._set_status("Could not open the log: {error}", error=message)

    def on_worker_finished(self, worker=None) -> None:
        if worker is not None:
            worker.mark_delivered()
        if worker is not None and worker is not self.window.worker:
            return  # a worker that another one has already replaced; the newer one carries on
        self.building = False
        self.window.progress.hide()
        self.window.cancel_button.hide()
        self.window.busy_changed.emit(False)
        self.window._set_controls_enabled()
        if self.queue:
            self.open_log(self.queue.pop(0))
        else:
            self.window.workspace_control.finish_pending()
            self.finish_batch()
            if self.build_pending:
                self.start_build()

    def finish_batch(self) -> None:
        """A folder was added: order its logs by start, list the unreadable ones and say what happened."""
        if not self.batch_paths:
            return
        paths, failed = self.batch_paths, self.batch_failed
        self.batch_paths, self.batch_failed = set(), []
        added = [entry for entry in self.window.logs.entries if str(Path(entry.path)) in paths]
        if len(added) > 1:
            from can_toolbox.canlog.measurement import Source, start_order

            ordered = [added[index] for index in start_order([Source(entry.log) for entry in added])]
            slots = iter(ordered)
            members = set(added)
            self.window.logs.reorder([next(slots) if entry in members else entry for entry in self.window.logs.entries])
            if self.window.logs.merging:
                self.build_generation += 1
                self.build_pending = True
        for path, error in failed:
            self.window._add_session_note(f"[!] {self.window._tr('Could not read {path}: {error}', path=path, error=error)}")
        if failed:
            status = ("Added {count} logs; {failed} could not be read (see Log Info).",
                      {"count": len(added), "failed": len(failed)})
        else:
            status = ("Added {count} logs.", {"count": len(added)})
        if self.build_pending:
            self.batch_status = status
        else:
            self.window._set_status(status[0], **status[1])
        if self.window.view is not None:
            self.window._show_info()

    def cancel_load(self) -> None:
        was_building = self.building and bool(self.window.worker is not None and self.window.worker.active)
        self.queue.clear()
        self.requested_offset.clear()
        self.add_also.clear()
        self.locating.clear()
        self.rebuild_paths.clear()
        self.batch_paths.clear()
        self.batch_failed = []
        self.batch_status = None
        self.build_pending = False
        if self.window.workspace_control.pending is not None:
            self.window.logs.set_missing([])  # the half-opened workspace is dropped, its missing logs with it
        self.window.workspace_control.pending = None
        self.window.workspace_control.pending_path = None
        self.window.workspace_control.deferred = None
        self.inherited = None
        self.window.logs_panel.refresh()
        if self.window.worker is not None and self.window.worker.active:
            self.window.worker.cancelled.set()
            if was_building:
                self.abandon_merge()
            self.window._set_status("Cancelled.")
