"""What the window does with a workspace: the file it came from, unsaved changes, Open, Save and New."""

from __future__ import annotations

import dataclasses
import os
from pathlib import Path

from PySide6.QtWidgets import QMessageBox

from can_toolbox.canlog.markers import MarkerSet
from can_toolbox.canlog.paths import path_key
from can_toolbox.canlog.workspace import PlottedSignal, SignalGroup, TraceDisplay
from can_toolbox.ui.logview.dialogs import SETTINGS_PREFIX, WORKSPACE_FILTER
from can_toolbox.ui.logview.graph_pages import GraphPage
from can_toolbox.ui.logview.log_entries import MissingSource
from can_toolbox.ui.widgets import ask_question

# "0" turns off the Save / Discard / Cancel question before the workspace is replaced (tests set it).
SAVE_PROMPT_ENV = "CAN_TOOLBOX_SAVE_PROMPT"


def _plotted(entry, drawn) -> PlottedSignal:
    """What a workspace stores: whether this signal is drawn, and its colour."""
    return PlottedSignal(entry.ref, entry in drawn, entry.color_index, entry.y_range)


class WorkspaceController:
    """Owns the workspace file of the window and what it held when it was opened or saved (``is_dirty``)."""

    def __init__(self, window) -> None:
        self.window = window
        # The workspace file opened or saved in this session, and what it held then (see is_dirty).
        self.path: Path | None = None
        self.saved = None
        # A workspace being opened: its logs load one by one and the rest is restored after the last.
        self.pending = None
        self.pending_path: Path | None = None
        self.pending_replaced = False  # the workspace being opened had missing files replaced
        # Finishes a workspace once its merged view exists, and whether its missing files were replaced.
        self.deferred = None
        self.deferred_replaced = False

    def finish_pending(self) -> None:
        """The last log of a workspace being opened was read (or failed): restore everything else."""
        if self.pending is None:
            return
        workspace, self.pending = self.pending, None
        path, self.pending_path = self.pending_path, None
        replaced, self.pending_replaced = self.pending_replaced, False
        self.apply(workspace)
        self.path = path
        self.update_title()
        if self.deferred is None:
            self.mark_opened(replaced)
        else:
            self.deferred_replaced = replaced  # the merged view is still to come: not clean until it has been applied
        if not self.window.logs.entries and self.window.logs.missing:
            gone = all(item.reason == "not_found" for item in self.window.logs.missing)
            self.window._set_status("Workspace opened; logs not found: {paths}" if gone
                                    else "Workspace opened; logs not open: {paths}",
                                    paths=", ".join(item.path for item in self.window.logs.missing))

    def mark_opened(self, replaced: bool) -> None:
        """The workspace is on screen as its file describes it: that is the saved state."""
        self.mark_clean()
        if replaced:
            self.saved = None  # replaced paths are a change: Save writes them

    def finish_deferred(self) -> None:
        """The merged view of a workspace being opened was built: restore the rest of it."""
        workspace, self.deferred = self.deferred, None
        replaced, self.deferred_replaced = self.deferred_replaced, False
        self.restore_view_settings(workspace)
        self.mark_opened(replaced)

    def abandon_deferred(self, reason: str) -> None:
        """The merged view a workspace waits for will not come (it failed or was cancelled).

        Its signals, markers, pins and filters were never restored, so the window does not show that workspace:
        it is detached from its file, and Save asks for a new name instead of writing this state over the file. The
        logs that are open stay open.
        """
        if self.deferred is None:
            return
        from can_toolbox.canlog.workspace import SUFFIX

        name = "" if self.path is None else self.path.name.removesuffix(SUFFIX)
        self.deferred = None
        self.deferred_replaced = False
        self.path = None
        self.update_title()
        self.window._set_status("Workspace {name} was not fully opened ({reason}); the file was left unchanged.",
                                name=name, reason=reason)

    def update_title(self) -> None:
        """``CAN Toolbox | <name>`` while a workspace file is open, the application name alone otherwise."""
        from can_toolbox.canlog.workspace import SUFFIX

        path = self.path
        self.window.setWindowTitle("CAN Toolbox" if path is None else f"CAN Toolbox | {path.name.removesuffix(SUFFIX)}")

    def ordered_sources(self):
        """The open logs and the missing ones, in the order the workspace listed them (new logs last)."""
        from can_toolbox.canlog.workspace import SourceEntry

        sources = [SourceEntry(path=entry.path, enabled=entry.enabled, offset_ns=entry.offset_ns)
                   for entry in self.window.logs]
        sources += [item.source for item in self.window.logs.missing if self.window.logs.find(item.path) is None]
        return tuple(sorted(sources, key=lambda source: self.window.logs.rank(source.path)))

    def graphics_page(self, page):
        from can_toolbox.canlog.workspace import GraphicsPage

        drawn = set(page.signals.chosen_entries())  # a live cap does not untick anything in the file
        # Cursors of its own only while the tabs are not synchronized, and only a tab that has been placed.
        own = not self.window.sync_tabs_action.isChecked() and (
            page.placed_cursors or page is self.window.pages.current)
        return GraphicsPage(
            cursors=tuple(page.graph.cursor_time) if own else None,
            measure=own and page.graph.measuring,
            name=page.name,
            signals=tuple(_plotted(entry, drawn) for entry in page.signals.root),
            groups=tuple(
                SignalGroup(group.name, tuple(_plotted(entry, drawn) for entry in group.entries), group.expanded,
                            group.layout, group.y_range)
                for group in page.signals.groups
            ),
            plot_mode=page.panel.plot_mode,
        )

    def current(self):
        from can_toolbox.canlog.workspace import Workspace

        return Workspace(
            sources=self.ordered_sources(),
            merge_mode=self.window.logs.merge_mode,
            bitrates=tuple(sorted(self.window.bitrates.items())),
            dbcs=tuple(self.window.dbc_assignments),
            filter=self.window.filters.frame_text(),
            channel=self.window.filters.channel(),
            direction=self.window.filters.direction(),
            errors=self.window.filters.errors(),
            mode=self.window.filters.mode(),
            time=self.window.filters.time_mode(),
            graphics=tuple(self.graphics_page(page) for page in self.window.pages.pages),
            active_graphics=self.window.pages.pages.index(self.window.pages.current),
            cursors=tuple(self.window.graph.cursor_time),
            measure=self.window.graph.measuring,
            sync_tabs=self.window.sync_tabs_action.isChecked(),
            display=self.window.model.display,
            filter_regex=self.window.filters.filter_regex(),
            filter_case=self.window.filters.filter_case(),
            filter_word=self.window.filters.filter_word(),
            condition=self.window.condition.text,
            markers=MarkerSet(self.window.markers.user(), self.window.markers.start_time),
            pins=tuple(self.window.pins),
            reference=self.window.reference,
            export_definitions=self.window.export_definitions,
            export_use_definitions=self.window.export_use_definitions,
        )

    @staticmethod
    def comparable(workspace):
        """A workspace without its cursors and active tab: moving a cursor or changing tab is not a change to save."""
        pages = tuple(dataclasses.replace(page, cursors=None, measure=False) for page in workspace.graphics)
        return dataclasses.replace(workspace, cursors=(0.0, 0.0), measure=False, active_graphics=0, graphics=pages)

    def mark_clean(self) -> None:
        """Take the current state as the saved one."""
        self.saved = self.comparable(self.current())

    def is_dirty(self) -> bool:
        """Whether the workspace differs from what was last opened, saved or started empty.

        Computed on demand (closing, New, Open), not on every edit.
        """
        return self.comparable(self.current()) != self.saved

    def ask_save_changes(self):
        """The Save / Discard / Cancel question; the tests replace this."""
        buttons = QMessageBox.StandardButton
        return ask_question(
            self.window,
            self.window._tr,
            self.window._tr("Unsaved Workspace"),
            self.window._tr("The workspace has unsaved changes. Save them first?"),
            buttons.Save | buttons.Discard | buttons.Cancel,
            buttons.Save,
        )

    def has_content(self) -> bool:
        """Signals or markers made by the user: they outlive the log they were made on."""
        return bool(self.window.markers.user()) or any(
            page.signals.groups or page.signals.entries() for page in self.window.pages.pages)

    def confirm_discard(self) -> bool:
        """Ask what to do with unsaved changes before they are replaced; ``False`` means stop.

        Nothing is asked for a clean workspace, or for a session with no file, no log and nothing built in it.
        """
        if os.environ.get(SAVE_PROMPT_ENV, "1") == "0":
            return True
        if self.path is None and self.window.view is None and not self.has_content():
            return True
        if self.pending is not None:
            return True  # a workspace is still loading: the window holds a half-built state, not worth saving
        if not self.is_dirty():
            return True
        choice = self.ask_save_changes()
        if choice == QMessageBox.StandardButton.Discard:
            return True
        if choice != QMessageBox.StandardButton.Save:
            return False
        if self.path is not None:
            return self.save(self.path)
        return self.save_as()

    def new(self) -> bool:
        """Start an empty session after the unsaved changes are dealt with; ``False`` when stopped."""
        if self.window.is_busy() or not self.confirm_discard():
            return False
        self.reset()
        self.window._set_status("New workspace.")
        return True

    def reset(self) -> None:
        """Back to the state of a fresh window: no logs, signals, DBCs or trace settings."""
        self.pending = None
        self.pending_path = None
        self.window.sort_control.reset()
        self.window.pages.reset()
        self.window.sync_tabs_action.setChecked(True)
        self.window.signals.clear()
        self.window.signal_panel.set_plot_mode(False, [])
        self.window.logs.clear()
        self.window.logs.merge_mode = "date_time"
        self.window.source_control.reset()
        self.window.sample_control.forget()
        self.deferred = None
        self.deferred_replaced = False
        self.window.merge_date_time_action.setChecked(True)
        self.window.dbc_assignments = []
        self.window.export_definitions = ""
        self.window.export_use_definitions = True
        self.window.bitrates = {}
        self.window.filters.restore_display_modes("fixed", "relative")
        self.window._set_display(TraceDisplay())
        self.window.filters.restore_filters("", 0, "all", True, False)
        self.window.condition.clear()
        self.window.graph.restore_cursors(0.0, 0.0, False)
        self.window.marker_control.clear()
        self.window.undo_control.forget()  # nothing of the workspace that was left comes back
        self.window.pins = []
        self.window.reference = None
        self.window.log_path = ""
        self.window._session_notes = []
        self.window._export_warnings = []
        self.window._dbc_load_error = ""
        self.window.info.clear()
        self.window._update_file_label()
        self.window._show_current_view()
        self.path = None
        self.update_title()
        self.mark_clean()

    def save_as(self) -> bool:
        """Ask where to save; ``False`` when the dialog is cancelled or the save fails."""
        from PySide6.QtWidgets import QFileDialog

        from can_toolbox.canlog.workspace import SUFFIX

        start = str(self.path or "") or self.window._settings.value(
            SETTINGS_PREFIX + "last_workspace", "", type=str)
        log_path = self.window.sample_control.real_log_path()
        if not start and log_path:
            start = str(Path(log_path).with_name(Path(log_path).stem + SUFFIX))
        path, _ = QFileDialog.getSaveFileName(self.window, self.window._tr("Save Workspace…"), start, WORKSPACE_FILTER)
        return bool(path) and self.save(Path(path))

    def save(self, path: Path) -> bool:
        from can_toolbox.canlog.workspace import SUFFIX, save_workspace

        if not path.name.endswith(SUFFIX):
            path = path.with_name(path.name.removesuffix(".json") + SUFFIX)
        try:
            save_workspace(path, self.current())
        except OSError as exc:
            self.window._set_status("Cannot save the workspace: {error}", error=exc)
            return False
        self.window._settings.setValue(SETTINGS_PREFIX + "last_workspace", str(path))
        self.path = path
        self.update_title()
        self.mark_clean()
        self.window._remember_workspace(path)
        self.window._set_status("Workspace saved: {name}", name=path.name)
        return True

    def choose(self) -> None:
        from PySide6.QtWidgets import QFileDialog

        start = self.window._settings.value(SETTINGS_PREFIX + "last_workspace", "", type=str)
        path, _ = QFileDialog.getOpenFileName(self.window, self.window._tr("Open Workspace…"), start, WORKSPACE_FILTER)
        if path:
            self.open(Path(path))

    def open(self, path: Path) -> None:
        if self.window._blocked_online():
            return
        from can_toolbox.canlog.missing import apply_replacements, find_missing
        from can_toolbox.canlog.workspace import WorkspaceError, load_workspace

        if self.window.is_busy():
            return
        try:
            workspace = load_workspace(path)
        except WorkspaceError as exc:
            self.window._set_status("Cannot open the workspace: {error}", error=exc)
            return
        if not self.confirm_discard():
            return
        replaced = False
        answer = []
        sample_error = self.window.sample_control.restore_files(workspace)
        if missing_files := find_missing(workspace):
            answer = self.window._ask_missing_files(missing_files, opening=True)
            if answer is None:
                return
            if answer:
                workspace = apply_replacements(workspace, answer)
                replaced = True
        self.window._settings.setValue(SETTINGS_PREFIX + "last_workspace", str(path))
        self.window._remember_workspace(path)
        # From here the window no longer matches the file it came from: if this workspace does not
        # open, a later Save must ask where to write instead of overwriting that file.
        # The previous session's graph pages, markers, pins, condition and filters go now, as for File > New: a
        # workspace that opens only in part must not leave them to be saved under this one's name.
        # A file from before 2.14 says nothing about the definitions: the window keeps its own.
        definitions = self.window.export_definitions
        use_definitions = self.window.export_use_definitions
        self.reset()
        if sample_error:  # the files are listed as missing below; this says why
            self.window._add_session_note(
                f"[!] {self.window._tr('Cannot open the sample data: {error}', error=sample_error)}")
        self.window.dbc_assignments = list(workspace.dbcs)
        self.window.export_definitions = (definitions if workspace.export_definitions is None
                                          else workspace.export_definitions)
        self.window.export_use_definitions = (use_definitions if workspace.export_use_definitions is None
                                              else workspace.export_use_definitions)
        self.window.filters.restore_display_modes(workspace.mode, workspace.time)
        self.window._set_display(workspace.display)
        present = [source for source in workspace.sources if Path(source.path).is_file()]
        missing = [source for source in workspace.sources if source not in present]
        self.pending = workspace
        self.pending_path = path
        self.pending_replaced = replaced
        # Known before the logs load, so a view shown on the way does not drop the Δt mode.
        self.window.reference = workspace.reference
        self.window.logs.source_order = [source.path for source in workspace.sources]
        self.window.logs.set_missing(MissingSource(source) for source in missing)
        for source in missing:
            self.window._add_session_note(f"[!] {self.window._tr('Not found: {paths}', paths=source.path)}")
        if missing:
            self.window._set_status("Not found: {paths}", paths=", ".join(source.path for source in missing))
        self.window.report_removed_logs(answer)
        self.window.logs.merge_mode = workspace.merge_mode
        self.window.bitrates = dict(workspace.bitrates)
        if present:
            self.window.open_logs([source.path for source in present])
        else:
            # Nothing to read: the rest of the workspace opens with an empty trace and graph.
            self.window._update_file_label()
            self.window._show_current_view()
            self.finish_pending()

    def apply(self, workspace) -> None:
        """Restore trace settings, the signal list and the cursors once the logs are loaded."""
        by_path = {path_key(entry.path): entry for entry in self.window.logs}
        for source in workspace.sources:
            entry = by_path.get(path_key(source.path))
            if entry is not None:
                entry.offset_ns = source.offset_ns
        enabled = [by_path[path_key(source.path)] for source in workspace.sources
                   if source.enabled and path_key(source.path) in by_path]
        self.window.logs.set_enabled_only(enabled)
        self.window.merge_date_time_action.setChecked(workspace.merge_mode == "date_time")
        self.window.merge_timestamp_action.setChecked(workspace.merge_mode != "date_time")
        for note in workspace.notes:
            self.window._add_session_note(note)
        if self.window.logs.merging:
            # The signal list is restored against the merged view, once it is built.
            self.deferred = workspace
            self.window.source_control.request_build()
            return
        self.restore_view_settings(workspace)

    def restore_page(self, page: GraphPage, stored_page, missing: list[str]) -> None:
        signals = page.signals
        with signals.batch():  # one rebuild, however many signals the page stored
            signals.clear()

            def restore(plotted, group) -> None:
                # A signal stored on a channel (before 2.9) follows its message like one added now; two channels
                # of one signal become one entry.
                ref = plotted.ref.follow()
                added = signals.add(ref, group, visible=plotted.visible, color_index=plotted.color,
                                    y_range=plotted.y_range)
                if added is None and ref is not plotted.ref:
                    self.window._add_session_note(self.window._tr(
                        "{signal} ({message}) was stored for several channels; it is listed once and follows its "
                        "message.", signal=ref.signal, message=ref.message))
                if not self.window._in_log(ref) and ref.signal not in missing:
                    missing.append(ref.signal)

            for stored in stored_page.groups:
                group = signals.new_group(stored.name)
                group.expanded = stored.expanded
                signals.set_layout(group, stored.layout)
                signals.set_y_range(group, stored.y_range)
                for plotted in stored.signals:
                    restore(plotted, group)
            for plotted in stored_page.signals:
                restore(plotted, None)
        if stored_page.plot_mode:
            # The checkboxes mean nothing in plot mode, so hand the panel the
            # rows that were drawn; a rebuild must not be able to lose them.
            drawn = [entry for entry in signals.entries() if entry.visible]
            page.panel.set_plot_mode(True, drawn)
        else:
            page.panel.set_plot_mode(False, [])

    def restore_view_settings(self, workspace) -> None:
        """The trace settings, signal list and cursors of a workspace, for the view that is on screen."""
        # The search holds one query: a workspace saved with both an ID filter and a condition (version
        # 2.6.1 and older) keeps the condition and says so.
        text = workspace.condition or workspace.filter
        if workspace.condition and workspace.filter:
            self.window._add_session_note("[!] " + self.window._tr(
                'Workspace trace filter "{text}" not applied: the search holds one query; '
                'the signal condition is applied.', text=workspace.filter))
        # The ".*" toggle belongs to an ID filter; a condition is never a regular expression.
        self.window.filters.restore_filters(text, workspace.channel, workspace.direction, workspace.errors,
                                     workspace.filter_regex and not workspace.condition,
                                     workspace.filter_case and not workspace.condition,
                                     workspace.filter_word and not workspace.condition)
        self.window.condition.restore(workspace.condition)
        self.window.condition.view_changed()
        self.window.pins = list(workspace.pins)
        self.window._refresh_pins()
        self.window.reference = workspace.reference
        self.window._refresh_reference(restoring=True)
        self.window._apply_filter()
        missing: list[str] = []
        first = self.window.pages.reset()
        # Pages fill while still hidden except the first, which is the one on screen until the active tab is shown.
        pages = [first] + [self.window.pages.add(activate=False) for _ in workspace.graphics[1:]]
        wanted = pages[workspace.active_graphics]
        if wanted is not first:
            self.window.pages.set_current(wanted)
        for page, stored_page in zip(pages, workspace.graphics):
            self.window.pages.rename(page, stored_page.name)
            self.restore_page(page, stored_page, missing)
        self.window._refresh_graph()
        self.window.graph.restore_cursors(*workspace.cursors, workspace.measure)
        self.window.sync_tabs_action.setChecked(workspace.sync_tabs)
        for page, stored_page in zip(pages, workspace.graphics):
            page.placed_range = False  # not saved: a tab opens on the time of the tab on screen
            page.placed_cursors = page is wanted or (not workspace.sync_tabs and stored_page.cursors is not None)
            if page is not wanted and page.placed_cursors:
                page.graph.restore_cursors(*stored_page.cursors, stored_page.measure)
        self.window.marker_control.restore(workspace.markers)
        self.window.undo_control.forget()  # the lists and markers were replaced: older removals are stale
        self.window._cursor_moved(workspace.cursors[0])
        if missing:
            self.window._set_status("Workspace opened; not found in this log: {signals}", signals=", ".join(missing))
