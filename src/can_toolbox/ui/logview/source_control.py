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

from can_toolbox.canlog.paths import path_key, same_path
from can_toolbox.canlog.workspace import OFFSET_LIMIT_S
from can_toolbox.ui.logview.dialogs import LOG_FILTER, SETTINGS_PREFIX
from can_toolbox.ui.logview.guidance import Failure
from can_toolbox.ui.logview.log_entries import LogEntry, MissingSource
from can_toolbox.ui.logview.log_reads import LogReads, SourceRead
from can_toolbox.ui.logview.tasks import Task, build_merged_view, load_view, rebuild_view

_CANCELLING = "Cancelling…"  # until the cancelled worker is over


class SourceController:
    """Owns the queue of logs to read, the merged-view build and the notes about a batch of added logs."""

    def __init__(self, window) -> None:
        self.window = window
        # Per-session state: a new workspace clears it in reset(); add new state there as well.
        # The queue of logs to read, what was asked for them and the read in progress (a read carries its own
        # path, offset and DBCs: nothing a result needs is read from the window when it arrives).
        self.reads = LogReads()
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
        self._cancel_note: tuple[str, dict] = ("Cancelled.", {})  # said once the cancelled worker is over
        # The last read, when it failed or was cancelled and nothing has happened since (what the empty graph says),
        # and whether it was to be added beside the others; ``read_failures`` keeps every unreadable file for the
        # warnings until it is read after all: ``{path_key: (path, error)}``.
        self.failure: Failure | None = None
        self.failure_also = False
        self.read_failures: dict[str, tuple[str, str]] = {}

    def reset(self) -> None:
        """Forget the pending reads, offsets and builds of the session (a new workspace)."""
        self.reads.clear()
        self.build_pending = False
        self.inherited = None
        self.failure = None
        self.read_failures.clear()

    def forget_failure(self) -> None:
        """Something else is on screen now: the last failure is no longer what to act on."""
        self.failure = None

    def retry(self) -> None:
        """Read the file of the last failed or cancelled read again, beside the others if it was to be."""
        failure = self.failure
        if failure is None or not failure.retry or self.window._blocked_online():
            return
        if self.failure_also:
            self.reads.ask_also([failure.retry])
        self.open_log(failure.retry)

    def open_logs(self, paths) -> None:
        """Open several logs: one worker at a time, in the order they were given."""
        paths = list(paths)
        if self.window._blocked_online() or not self.window.sample_control.leave_for(paths):
            return
        queued: list[str] = []
        for path in paths:
            # A log already waiting is read once, at its first place in the queue (however its path is spelled).
            if path and not any(same_path(path, waiting) for waiting in (*queued, *self.reads.queue)):
                queued.append(str(Path(path)))
        if not queued:
            return
        if self.window.is_busy():
            # A load is running: the whole batch keeps its order behind it.
            self.reads.queue.extend(queued)
            self.window._update_next_step()  # the queue position counts the new files
            return
        self.reads.queue.extend(queued[1:])
        self.open_log(queued[0])

    def open_log(self, path: str) -> None:
        """Read a log, or rebuild its view from what is in memory when only its offset changed."""
        if not path or not self.window.sample_control.leave_for([path]):
            return
        if self.window.is_busy():
            self.reads.queue.append(str(Path(path)))
            self.window._update_next_step()
            return
        # A log that is open keeps its own spelling: one file has one path everywhere.
        known = self.window.logs.find(path)
        key = known.path if known is not None else str(Path(path))
        self.window.open_folder_button.hide()
        self.window.log_path = key  # what the window shows or opens; a result never reads it back
        if not self.window.sample_control.is_sample(key):  # the sample is no log of the user's
            self.window._settings.setValue(SETTINGS_PREFIX + "last_log", key)
            self.window._remember_log(key)
        self.window._update_file_label()
        assignments = self.window._assignments()
        offset_ns = self.source_offset(key)
        self.failure = None
        read = self.reads.begin(key, offset_ns=offset_ns, dbcs=self.window.dbc_assignments,
                                rebuild=self.reads.wants_rebuild(key) and known is not None)
        if read.rebuild:
            # Shift the frames in memory again, do not read the file.
            log = known.log
            work = lambda task: rebuild_view(log, assignments, task, offset_ns=offset_ns)  # noqa: E731
            status = "Applying the offset to {name}…"
        else:
            work = lambda task: load_view(Path(key), assignments, task, offset_ns=offset_ns)  # noqa: E731
            status = "Reading {name}…"
        self.window._retire_worker()
        self.window.worker = Task(work)
        self.window.worker.progress.connect(self.window.progress.setValue)
        self.window.worker.succeeded.connect(partial(self.on_loaded, read))
        self.window.worker.failed.connect(partial(self.on_failed, read))
        self.window.worker.stage.connect(partial(self.on_stage, read))
        self.window.worker.finished.connect(partial(self.on_worker_finished, self.window.worker))
        self.window.start_progress(known=not read.rebuild)
        self.window.cancel_button.show()
        self.window._set_status(status, name=Path(key).name)
        self.window.worker.start()
        self.window.busy_changed.emit(True)
        self.window._set_controls_enabled()

    def source_offset(self, path: str) -> int:
        """Offset of a log: a change just asked for, the open source's, or the one a workspace being opened
        gives it."""
        known = self.window.logs.find(path)
        if known is not None:
            return self.reads.offset_for(path, known.offset_ns)
        located = self.reads.located_by(path)
        if located is not None:
            return located.source.offset_ns
        pending = self.window.workspace_control.pending
        for source in pending.sources if pending is not None else ():
            if same_path(source.path, path):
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
        self.reads.ask_offset(entry.path, offset_ns)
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

    def abandon_merge(self, reason: str = "") -> None:
        """A merged build was cancelled or failed: show one log again instead of a merge that is not there.

        The enabled logs would otherwise stay ticked and labelled merged while the trace, statistics and
        Export still covered only the log that was on screen. A workspace waiting for this view is detached from
        its file (``reason`` says why), so Save cannot write the half-restored state over it.
        """
        self.build_pending = False
        self.window.workspace_control.abandon_deferred(reason)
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
        self.window.start_progress(known=False)  # merging cannot say how far it is
        self.window.cancel_button.show()
        self.window._set_status("Merging {count} logs…", count=len(self.window.logs.enabled_entries()))
        self.building = True
        self.window.worker.start()
        self.window.busy_changed.emit(True)
        self.window._set_controls_enabled()

    def on_built(self, generation: int, view) -> None:
        if not self.window.logs.merging:
            # Closing a log can leave fewer than two enabled while a merge is built: a workspace waiting for
            # this view will not get it.
            self.window.workspace_control.abandon_deferred(self.window._tr("the logs are no longer merged"))
            return
        if generation != self.build_generation:
            return  # the enabled logs changed while this was built; the newer build follows
        if self.build_dbcs != self.window.dbc_assignments:
            from can_toolbox.canlog.database import LogDatabase

            view.set_database(LogDatabase.load(self.window._assignments()))
        if self.window.logs.current is not None and self.inherited is None:
            self.window._snapshot_graph_state()
        self.window.logs.set_merged_view(view)
        if self.window.workspace_control.deferred is not None:
            self.window.workspace_control.finish_deferred()
        if self.batch_status is not None:
            status, self.batch_status = self.batch_status, None
            self.window._set_status(status[0], **status[1])

    def on_build_failed(self, message: str) -> None:
        opening = self.window.workspace_control.deferred is not None
        self.abandon_merge(self.window._tr("the logs could not be merged: {error}", error=message))
        if not opening:  # a workspace being opened says it in its own message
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

        log_path = self.window.sample_control.real_log_path()
        start = str(Path(log_path).parent) if log_path else ""
        paths, _ = QFileDialog.getOpenFileNames(self.window, self.window._tr("Add Logs…"), start, LOG_FILTER)
        if paths:
            self.add_logs(paths)

    def choose_added_folder(self, folder: str = "") -> None:
        """Ask for a folder of logs (pre-filled when one was dropped) and add what it holds."""
        from can_toolbox.ui.logview.dialogs import AddFolderDialog

        log_path = self.window.sample_control.real_log_path()
        start = str(Path(log_path).parent) if log_path else ""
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
        paths = list(paths)
        if self.window._blocked_online() or not self.window.sample_control.leave_for(paths):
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
            self.reads.ask_also(fresh)
            if batch:
                if not self.batch_paths:
                    self.batch_failed = []  # a folder added while another still loads adds to its report
                self.batch_paths.update(path_key(path) for path in fresh)
            self.open_logs(fresh)
        if self.window.logs.merging:
            self.window._snapshot_graph_state()
            self.request_build()

    def drop_withdrawn(self, read: SourceRead) -> None:
        """The result of a read whose log was closed meanwhile is not applied.

        The status no longer says the log is being read: a Locate and a window with nothing to show say that the
        log was removed, any other says what the window shows.
        """
        if read.locate or not self.window._loaded_summary:
            self.window._set_status("Removed {name}", name=Path(read.path).name)
        else:
            self.window._show_filter_status()
        self.window.logs_panel.refresh()

    def on_loaded(self, read: SourceRead, loaded) -> None:
        if read is not self.reads.running:
            return  # cancelled, reset or superseded while it was read
        if read.withdrawn:
            self.drop_withdrawn(read)
            return
        if str(Path(loaded.log.path)) != read.path:
            raise RuntimeError(f"The read of {read.path} returned the log {loaded.log.path}")
        intents = self.reads.settle(read)
        view = loaded.view
        self.read_failures.pop(path_key(read.path), None)
        self.window._dbc_load_error = ""  # this read loaded the assigned DBC files itself
        if self.window.logs.current is not None:
            # The window binds what is on screen again below; it keeps its zoom and
            # cursors whether it or another log was (re)loaded.
            self.window._remember_graph_state()
        if read.dbcs != self.window.dbc_assignments:
            # The DBCs changed while this log was read: give it the current set.
            from can_toolbox.canlog.database import LogDatabase

            view.set_database(LogDatabase.load(self.window._assignments()))
        located = intents.located
        # A located log keeps what the workspace stored: enabled beside the others, or off when it was off.
        enabled = None if located is None else bool(located.source.enabled)
        entry = self.window.logs.add(loaded, offset_ns=read.offset_ns, exclusive=not intents.also, enabled=enabled)
        if located is not None:
            self.relocated(located, read.path)
        # A reload of the log already shown changes no current state, so bind again here.
        self.window._show_current_view()
        if entry.enabled and self.window.logs.merging:
            self.queue_build()
        if not self.reads.queue:
            self.window.workspace_control.finish_pending()
        self.window.sample_control.loaded(read.path)

    def relocated(self, missing: MissingSource, path: str) -> None:
        """A missing log was read from ``path``: it is no longer missing, and pins and the reference follow it."""
        old = missing.path
        self.window.logs.forget_missing([old])
        self.window.logs.replace_in_order(old, path)
        self.window.pins = [dataclasses.replace(key, source=path) if same_path(key.source, old) else key
                            for key in self.window.pins]
        if self.window.reference is not None and same_path(self.window.reference.source, old):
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
            elif self.window.logs.find(key) is not None or self.reads.located_by(key) is not None:
                self.window._set_status("{name} is already open.", name=Path(path).name)
            else:
                self.reads.ask_locate(key, missing)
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

    def on_failed(self, read: SourceRead, message: str) -> None:
        if read is not self.reads.running:
            return  # cancelled, reset or superseded while it was read
        if read.withdrawn:
            self.drop_withdrawn(read)
            return
        intents = self.reads.settle(read)
        located = intents.located
        if located is not None:
            # Still missing; the error belongs to the file just chosen, not to the stored path.
            error = f"{Path(read.path).name}: {message}"
            self.window.logs.add_missing(dataclasses.replace(located, error=error))
        pending = self.window.workspace_control.pending
        if pending is not None:
            # A log of a workspace that cannot be read is a missing log: the workspace still opens.
            stored = next((source for source in pending.sources if same_path(source.path, read.path)), None)
            if stored is not None:
                self.window.logs.add_missing(MissingSource(stored, "unreadable", message))
                self.window._add_session_note(
                    f"[!] {self.window._tr('Could not read {path}: {error}', path=read.path, error=message)}")
        else:
            self.window.workspace_control.pending_path = None
        # An offset that was asked for but not applied: the Logs panel shows what the log really has.
        if path_key(read.path) in self.batch_paths:
            self.batch_failed.append((read.path, message))
        # A missing log and a workspace's log are located from "Missing files" and the Logs panel, not read again.
        retry = read.path if located is None and pending is None and Path(read.path).is_file() else ""
        self.failure, self.failure_also = Failure(Path(read.path).name, message, retry), intents.also
        self.read_failures[path_key(read.path)] = (read.path, message)
        self.window.logs_panel.refresh()
        self.window._set_status("Could not open the log: {error}", error=message)
        self.window._update_next_step()

    def on_stage(self, read: SourceRead, _stage) -> None:
        """The file is in memory; what is left cannot say how far it is."""
        worker = self.window.worker
        if self.reads.running is not read or worker is None or worker.cancelled.is_set():
            return
        self.window.start_progress(known=False)
        self.window._set_status("Preparing {name}…", name=Path(read.path).name)

    def on_worker_finished(self, worker=None) -> None:
        if worker is not None:
            worker.mark_delivered()
        if worker is not None and worker is not self.window.worker:
            return  # a worker that another one has already replaced; the newer one carries on
        if self.window._closing:
            return
        if self.window._status[0] == _CANCELLING:
            key, parameters = self._cancel_note
            self.window._set_status(key, **parameters)
        self.reads.end()
        self.building = False
        self.window.progress.hide()
        self.window.cancel_button.hide()
        self.window.cancel_button.setEnabled(True)
        self.window.busy_changed.emit(False)
        self.window._set_controls_enabled()
        if self.reads.queue:
            self.open_log(self.reads.queue.pop(0))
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
        added = [entry for entry in self.window.logs.entries if path_key(entry.path) in paths]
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

    def drop_waiting(self) -> None:
        """The window is closing: nothing waiting may start or be completed."""
        self.reads.clear()
        self.batch_paths.clear()
        self.build_pending = False
        self.window.workspace_control.pending = None
        self.window.workspace_control.pending_path = None

    def cancel_load(self) -> None:
        """Stop the running work. A load takes the files queued behind it along; an export does not."""
        export = self.window.export_run
        if export is not None and export.task is self.window.worker and export.task.active:
            export.cancel()
            return
        waiting = len(self.reads.queue)
        was_building = self.building and bool(self.window.worker is not None and self.window.worker.active)
        read = self.reads.running
        if read is not None and not read.withdrawn:
            retry = "" if read.locate or self.window.workspace_control.pending is not None else read.path
            self.failure = Failure(Path(read.path).name, retry=retry)
            self.failure_also = path_key(read.path) in self.reads.add_also
        self.reads.clear()
        self.batch_paths.clear()
        self.batch_failed = []
        self.batch_status = None
        self.build_pending = False
        if self.window.workspace_control.pending is not None:
            self.window.logs.set_missing([])  # the half-opened workspace is dropped, its missing logs with it
        self.window.workspace_control.pending = None
        self.window.workspace_control.pending_path = None
        self.inherited = None
        self.window.logs_panel.refresh()
        cancelled = self.window._tr("cancelled")
        if self.window.worker is not None and self.window.worker.active:
            self.window.worker.cancelled.set()
            self._cancel_note = (("Cancelled. Queued files not opened: {count}", {"count": waiting}) if waiting
                                 else ("Cancelled.", {}))
            if self.window.worker.isRunning():
                # The step under way (sorting, one DBC file) runs to its end; said until it has.
                self.window.cancel_button.setEnabled(False)
                self.window._set_status(_CANCELLING)
            else:
                self.window._set_status(self._cancel_note[0], **self._cancel_note[1])
            if was_building:
                self.abandon_merge(cancelled)
        # A workspace still waiting for a merged view that is not being built (its status says so, after "Cancelled.").
        self.window.workspace_control.abandon_deferred(cancelled)
        self.window._update_next_step()
