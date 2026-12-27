"""Explore sample data: the shipped log and DBC, and the way back to an empty session.

The two files are opened from a per-user folder (:func:`~can_toolbox.app_paths.sample_directory`), so a saved
sample workspace reopens and the folder a one-file exe unpacks to is never stored. A session counts as the sample
while one of those files is open, queued or assigned: the status bar labels it, its paths stay out of the recent
logs and the stored DBC list, and opening anything else empties the session first, so no sample frame or
assignment is carried into the user's data.
"""

from __future__ import annotations

from pathlib import Path

from can_toolbox import app_paths
from can_toolbox.canlog.paths import same_path
from can_toolbox.canlog.refs import SignalRef
from can_toolbox.ui.logview.dialogs import SETTINGS_PREFIX
from can_toolbox.ui.logview.guidance import Failure

# Vehicle speed and engine speed, each following its message like any signal added from the list.
SIGNALS = (SignalRef(1, 0x200, "Vehicle", "VehSpeed").follow(), SignalRef(1, 0x100, "Engine", "EngSpeed").follow())


class SampleController:
    def __init__(self, window) -> None:
        self.window = window
        self._to_plot = ""  # the sample log whose signals are plotted when it has been read

    def forget(self) -> None:
        """The session was emptied: nothing of the sample is waited for."""
        self._to_plot = ""

    def is_sample(self, path) -> bool:
        return bool(path) and same_path(Path(path).parent, app_paths.sample_directory())

    def active(self) -> bool:
        """Whether a sample file is open, queued, missing or assigned."""
        window = self.window
        reads = window.source_control.reads
        paths = [entry.path for entry in window.logs]
        paths += [item.path for item in window.logs.missing]
        paths += reads.queue
        paths += [reads.running.path] if reads.running is not None else []
        paths += [path for path, _channel in window.dbc_assignments]
        return any(self.is_sample(path) for path in paths)

    def fresh(self) -> bool:
        """An empty session: the only one the sample is offered in."""
        window = self.window
        control = window.workspace_control
        return (not window.is_online() and not len(window.logs) and not window.logs.missing
                and not window.dbc_assignments and control.path is None and control.pending is None
                and not control.has_content())

    def real_log_path(self) -> str:
        """The log a file dialog starts from: never a sample file, whose folder is the app's own."""
        path = self.window.log_path
        if not self.is_sample(path):
            return path
        return self.window._settings.value(SETTINGS_PREFIX + "last_log", "", type=str)

    def explore(self) -> None:
        """Open the sample log with its DBC and plot two signals, through the same steps a user takes."""
        window = self.window
        if not self.fresh() or window.is_busy():
            return
        try:
            log, dbc = app_paths.materialize_sample()
        except OSError as error:
            self._report(error)
            return
        self._to_plot = str(log)
        window.dbc_assignments = [(str(dbc), 0)]
        window.open_logs([str(log)])

    def restore_files(self, workspace) -> str:
        """A workspace saved on the sample opens again even when the sample folder was emptied. Returns why the
        files could not be put there (``""`` when they are, or the workspace does not use them)."""
        paths = [source.path for source in workspace.sources] + [path for path, _channel in workspace.dbcs]
        if not any(self.is_sample(path) for path in paths):
            return ""
        try:
            app_paths.materialize_sample()
        except OSError as error:
            return str(error)
        return ""

    def loaded(self, path: str) -> None:
        """A log was read: plot the sample's two signals when it is the sample asked for."""
        if not self._to_plot or not same_path(path, self._to_plot):
            return
        self._to_plot = ""
        window = self.window
        for ref in SIGNALS:
            window.plot_signal(ref, quiet=True)
        window.workspace_control.mark_clean()  # the sample as opened is not unsaved work
        if all(window.signals.entry_for(ref) is not None for ref in SIGNALS):
            window._set_status("Sample data opened: VehSpeed and EngSpeed are plotted.")
        else:
            window._set_status("Sample data opened, but its signals could not be plotted.")

    def leave_for(self, paths) -> bool:
        """``paths`` are about to be opened: empty a sample session first when they are not its own files.
        ``False`` when the session stays, so nothing may be opened."""
        return not self.would_leave(paths) or self.leave()

    def would_leave(self, paths) -> bool:
        """Whether opening ``paths`` closes the sample session first."""
        window = self.window
        pending = window.workspace_control.pending
        expected = [source.path for source in pending.sources] if pending is not None else []
        others = [path for path in paths
                  if path and not self.is_sample(path) and window.source_control.reads.located_by(path) is None
                  and not any(same_path(path, known) for known in expected)]
        return bool(others) and self.active()

    def leave_blocked(self) -> bool:
        """A task that cannot be cancelled runs: the session cannot be emptied."""
        control = self.window.source_control
        loading = control.reads.running is not None or control.building
        return self.window.is_busy() and not loading

    def leave(self) -> bool:
        """Back to an empty session. DBC files the user added and the export definitions stay."""
        window = self.window
        control = window.source_control
        if self.leave_blocked():
            window._set_status("Wait for the running task to finish.")
            return False
        if not window.workspace_control.confirm_discard():
            return False
        if window.is_busy():
            control.cancel_load()
        kept = [(path, channel) for path, channel in window.dbc_assignments if not self.is_sample(path)]
        definitions = window.export_definitions
        use_definitions = window.export_use_definitions
        window.workspace_control.reset()
        window.export_definitions = definitions
        window.export_use_definitions = use_definitions
        window.dbc_assignments = kept
        window.workspace_control.mark_clean()
        return True

    def close(self) -> None:
        """The status bar's way out of the sample."""
        if self.leave():
            self.window._set_status("Sample data closed.")

    def _report(self, error: OSError) -> None:
        window = self.window
        name = Path(error.filename).name if error.filename else app_paths.SAMPLE_FILES[0]
        window.source_control.failure = Failure(name, str(error))
        window._set_status("Cannot open the sample data: {error}", error=error)
        window._update_next_step()
