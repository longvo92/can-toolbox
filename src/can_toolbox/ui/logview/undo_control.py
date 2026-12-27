"""View → Undo Remove (Ctrl+Z): takes back the last signals, groups or markers the user removed.

Only removals are remembered, the newest :data:`UNDO_LIMIT` of them. The history belongs to the workspace on screen:
New Workspace, Open Workspace and leaving or entering the sample empty it, and closing a Graphics tab drops that tab's
steps.
"""

from __future__ import annotations

from collections import deque

from can_toolbox.canlog.markers import MarkerError, MarkerSet
from can_toolbox.ui.logview.graph_pages import GraphPage

UNDO_LIMIT = 20


class UndoController:
    """The window's removal history. A step is (Graphics page, ``Removal``) or (None, the removed ``MarkerSet``)."""

    def __init__(self, window) -> None:
        self.window = window
        self._steps: deque = deque(maxlen=UNDO_LIMIT)

    def __len__(self) -> int:
        return len(self._steps)

    def signals_removed(self, page: GraphPage, removal) -> None:
        self._steps.append((page, removal))
        self.update_action()

    def markers_removed(self, removed: MarkerSet) -> None:
        self._steps.append((None, removed))
        self.update_action()

    def forget(self) -> None:
        self._steps.clear()
        self.update_action()

    def forget_page(self, page: GraphPage) -> None:
        self._steps = deque((step for step in self._steps if step[0] is not page), maxlen=UNDO_LIMIT)
        self.update_action()

    def update_action(self) -> None:
        worker = self.window.worker
        working = bool(worker is not None and worker.active)
        self.window.undo_action.setEnabled(bool(self._steps) and not working)

    def undo(self) -> None:
        if not self._steps:
            return
        page, removed = self._steps[-1]
        if page is None:
            control = self.window.marker_control
            try:
                markers = control.markers.restore(removed)
            except MarkerError as exc:
                self.window._set_status("{error}", error=str(exc))  # the step stays: make room and undo again
                return
            self._steps.pop()
            control.set_markers(markers)
            self.window._set_status("Removed markers restored.")
        else:
            self._steps.pop()
            self.window.pages.set_current(page)  # what comes back is on screen
            # Set first: restore reports the cap of drawn signals, which must be what stays on screen.
            self.window._set_status("Removed signals restored.")
            if not page.signals.restore(removed):
                self.window._set_status("Nothing to restore: these signals are in the list again.")
        self.update_action()
