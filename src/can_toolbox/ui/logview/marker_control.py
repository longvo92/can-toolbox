"""What the window does with markers: one MarkerSet, shown on the graph, in the trace and in the Markers panel."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QDialog, QMenu, QMessageBox

from can_toolbox.canlog.markers import MAX_MARKERS, MarkerError, MarkerOrigin, MarkerSet
from can_toolbox.ui.logview.markers_panel import MarkerDialog
from can_toolbox.ui.widgets import ask_question


class MarkerController:
    """Owns the window's :class:`MarkerSet`; every change goes through :meth:`set_markers`."""

    def __init__(self, window) -> None:
        self.window = window
        self.markers = MarkerSet()

    # -- time base -----------------------------------------------------------------

    def _origin(self) -> int:
        view = self.window.view
        return view.origin_ns if view is not None else 0

    def seconds_of(self, time_ns: int) -> float:
        """A marker's time as seconds on the graph's axis (0 at the first frame)."""
        return (time_ns - self._origin()) / 1e9

    def ns_of(self, seconds: float) -> int:
        return self._origin() + int(round(seconds * 1e9))

    def source_name(self, source: int | None) -> str:
        view = self.window.view
        if view is None or source is None:
            return ""
        measurement = getattr(view.log, "measurement", None)
        if measurement is not None and 0 <= source < len(measurement.sources):
            return Path(measurement.sources[source].path).name
        return Path(view.log.path).name

    # -- state ---------------------------------------------------------------------

    def set_markers(self, markers: MarkerSet) -> None:
        """The one place the set changes: the graph, the panel and the trace follow."""
        self.markers = markers
        window = self.window
        window.graph.set_markers(self._marks())
        window.markers_panel.set_markers(markers, self.seconds_of, self.source_name)
        window.markers_changed()

    def _marks(self) -> list:
        from can_toolbox.ui.graph_markers import MarkerMark

        tr = self.window._tr
        marks = []
        for marker in self.markers.visible():
            seconds = self.seconds_of(marker.time_ns)
            lines = [marker.name, tr("t = {t} s", t=f"{seconds:.6f}")]
            if marker.group:
                lines.append(f"{tr('Group')}: {marker.group}")
            if marker.comment:
                lines.append(marker.comment)
            if marker.origin is MarkerOrigin.LOG:
                lines.append(tr("from {file}", file=self.source_name(marker.source)))
            marks.append(MarkerMark(marker.id, seconds, marker.name, marker.color, marker.locked, "\n".join(lines)))
        return marks

    def refresh_view(self) -> None:
        """The view on screen changed: keep the user's markers at their wall-clock time, read the log's again."""
        view = self.window.view
        if view is None:
            self.set_markers(self.markers.remove_log())
            return
        markers = self.markers.rebased(view.frames.start_time)
        markers, left_out = markers.with_log_markers(getattr(view.log, "markers", ()))
        if left_out:
            tr = self.window._tr
            self.window._add_session_note(
                "[!] " + tr("{count} markers past the limit of {limit} were not shown", count=left_out, limit=MAX_MARKERS))
        self.set_markers(markers)

    def restore(self, markers: MarkerSet) -> None:
        """A workspace's markers replace the user's; the log's are read from the view again."""
        self.markers = markers
        self.refresh_view()

    def clear(self) -> None:
        self.markers = MarkerSet()
        self.refresh_view()

    def log_marker_count(self) -> int:
        return len(self.markers.log())

    # -- changes -------------------------------------------------------------------

    def _apply(self, change, *arguments, **keywords) -> bool:
        try:
            result = change(*arguments, **keywords)
        except MarkerError as exc:
            self.window._set_status("{error}", error=str(exc))
            return False
        self.set_markers(result)
        return True

    def add_at(self, seconds: float, name: str = "", **fields) -> int | None:
        """A user marker at ``seconds``; its id, or ``None`` when it could not be added."""
        if self.window.view is None:
            return None
        try:
            markers, marker = self.markers.add(self.ns_of(seconds), name, **fields)
        except MarkerError as exc:
            self.window._set_status("{error}", error=str(exc))
            return None
        self.set_markers(markers)
        self.window._set_status("Added {name} at {t} s", name=marker.name, t=f"{seconds:.6f}")
        return marker.id

    def add_at_cursor(self) -> int | None:
        return self.add_at(self.window.graph.cursor_time[0])

    def new_dialog(self, seconds: float | None = None) -> int | None:
        """New Marker…: ask for the details, with the time at ``seconds`` (default cursor 1)."""
        window = self.window
        if window.view is None:
            return None
        seconds = window.graph.cursor_time[0] if seconds is None else seconds
        dialog = MarkerDialog(window, window._binder, None, seconds)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return None
            fields = dialog.fields()
        finally:
            dialog.deleteLater()
        return self.add_at(fields.seconds, fields.name, color=fields.color, comment=fields.comment,
                           group=fields.group)

    def edit_dialog(self, marker_id: int) -> bool:
        window = self.window
        try:
            marker = self.markers.get(marker_id)
        except MarkerError as exc:
            window._set_status("{error}", error=str(exc))
            return False
        if marker.origin is MarkerOrigin.LOG:
            window._set_status("Markers from the log are locked: hide them instead.")
            return False
        dialog = MarkerDialog(window, window._binder, marker, 0.0, seconds_of=self.seconds_of)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return False
            fields = dialog.fields()
        finally:
            dialog.deleteLater()
        return self.edit(marker_id, fields.name, fields.color, fields.comment, fields.group, fields.seconds)

    def edit(self, marker_id: int, name: str, color, comment: str, group: str, seconds: float | None = None) -> bool:
        try:
            markers = self.markers.edit(marker_id, name=name, color=color, comment=comment, group=group)
            marker = markers.get(marker_id)
            if seconds is not None and not marker.locked and self.ns_of(seconds) != marker.time_ns:
                markers = markers.move(marker_id, self.ns_of(seconds))
        except MarkerError as exc:
            self.window._set_status("{error}", error=str(exc))
            return False
        self.set_markers(markers)
        return True

    def moved(self, marker_id: int, seconds: float) -> bool:
        """A marker dragged on the graph landed on ``seconds``."""
        try:
            marker = self.markers.get(marker_id)
        except MarkerError:
            return False
        if marker.locked:
            self.refused(marker_id)
            return False
        return self._apply(self.markers.move, marker_id, self.ns_of(seconds))

    def refused(self, marker_id: int) -> None:
        try:
            marker = self.markers.get(marker_id)
        except MarkerError:
            return
        if marker.origin is MarkerOrigin.LOG:
            self.window._set_status("Markers from the log are locked: hide them instead.")
        else:
            self.window._set_status("{name} is locked.", name=marker.name)

    def delete(self, ids) -> bool:
        ids = list(ids)
        if any(self._is_log(marker_id) for marker_id in ids):
            self.window._set_status("Markers from the log are locked: hide them instead.")
            return False
        doomed = tuple(marker for marker in self.markers.user() if marker.id in ids)
        start_time = self.markers.start_time
        if not self._apply(self.markers.remove, ids):
            return False
        if doomed:
            self.window.undo_control.markers_removed(MarkerSet(doomed, start_time))
        return True

    def _is_log(self, marker_id: int) -> bool:
        try:
            return self.markers.get(marker_id).origin is MarkerOrigin.LOG
        except MarkerError:
            return False

    def delete_all(self, confirm: bool = True) -> bool:
        """Delete All: the user's markers, after a question when there are any; the log's stay."""
        count = len(self.markers.user())
        if not count:
            return False
        window = self.window
        if confirm:
            tr = window._tr
            answer = ask_question(
                window, tr, tr("Delete All Markers"),
                tr("Delete {count} markers? Markers from the log stay.", count=count),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.NoButton,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return False
        removed = MarkerSet(self.markers.user(), self.markers.start_time)
        self.set_markers(self.markers.remove_user())
        window.undo_control.markers_removed(removed)
        return True

    def set_visible(self, ids, visible: bool) -> None:
        self._apply(self.markers.set_visible, list(ids), visible)

    def show_all(self) -> None:
        self.set_markers(self.markers.show_all())

    def lock(self, marker_id: int, locked: bool) -> None:
        self._apply(self.markers.edit, marker_id, locked=locked)

    # -- navigation ----------------------------------------------------------------

    def go_to(self, marker_id: int) -> None:
        window = self.window
        try:
            marker = self.markers.get(marker_id)
        except MarkerError:
            return
        if window.view is None:
            return
        window.graph.go_to(self.seconds_of(marker.time_ns))
        window._update_signal_values()

    def step(self, forward: bool) -> bool:
        """Cursor 1 to the next or previous visible marker; ``False`` at the end."""
        window = self.window
        if window.view is None:
            return False
        found = self.markers.neighbour(window._cursor_ns(), forward=forward)
        if found is None:
            window._set_status("No more markers.")
            return False
        self.go_to(found.id)
        return True

    def measure(self, first: int, second: int) -> None:
        """Both cursors on two markers; Δt reads between them."""
        window = self.window
        try:
            a, b = self.markers.get(first), self.markers.get(second)
        except MarkerError:
            return
        t_a, t_b = sorted((self.seconds_of(a.time_ns), self.seconds_of(b.time_ns)))
        window.graph.restore_cursors(t_a, t_b, True)
        window._cursor_moved(t_a)
        window._update_signal_values()
        window._set_status("Δt = {delta} s", delta=f"{t_b - t_a:.6f}")

    # -- menu ----------------------------------------------------------------------

    def show_menu(self, marker_id, point, seconds: float) -> None:
        window = self.window
        tr = window._tr
        menu = QMenu(window)
        if marker_id is not None:
            marker = self.markers.get(marker_id)
            log = marker.origin is MarkerOrigin.LOG
            edit = menu.addAction(tr("Edit…"))
            delete = menu.addAction(tr("Delete"))
            hide = menu.addAction(tr("Hide"))
            lock = menu.addAction(tr("Unlock") if marker.locked else tr("Lock"))
            menu.addSeparator()
            cursor1 = menu.addAction(tr("Set Cursor 1 Here"))
            cursor2 = menu.addAction(tr("Set Cursor 2 Here"))
            for action in (edit, delete, lock):
                action.setEnabled(not log)
                if log:
                    action.setToolTip(tr("Markers from the log are locked: hide them instead."))
            chosen = menu.exec(point)
            if chosen is edit:
                self.edit_dialog(marker_id)
            elif chosen is delete:
                self.delete([marker_id])
            elif chosen is hide:
                self.set_visible([marker_id], False)
            elif chosen is lock:
                self.lock(marker_id, not marker.locked)
            elif chosen in (cursor1, cursor2):
                t = self.seconds_of(marker.time_ns)
                if chosen is cursor1:
                    window.graph.set_cursor(t)
                    window._cursor_moved(t)
                else:
                    first = window.graph.cursor_time[0]
                    window.graph.restore_cursors(first, t, True)
                window._update_signal_values()
            return
        new = menu.addAction(tr("New Marker Here…"))
        show_all = menu.addAction(tr("Show All Markers"))
        delete_all = menu.addAction(tr("Delete All Markers"))
        panel = menu.addAction(tr("Markers Panel"))
        delete_all.setEnabled(bool(self.markers.user()))
        chosen = menu.exec(point)
        if chosen is new:
            self.new_dialog(seconds)
        elif chosen is show_all:
            self.show_all()
        elif chosen is delete_all:
            self.delete_all()
        elif chosen is panel:
            window.open_panel(window.markers_dock)
