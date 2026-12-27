"""The trace's signal condition: parse and bind on the GUI thread, evaluate on a worker, hand the window a mask."""

from __future__ import annotations

import dataclasses

import numpy as np

from can_toolbox.ui.logview.tasks import Task


class ConditionController:
    """Owns the applied condition text and the frames it passes; the window asks it for both.

    ``text`` is the condition in force ("" for none) and ``mask`` the frames it passes in the view on
    screen, or ``None`` while it is being worked out: the trace then shows no condition, and the
    status bar says so, instead of filtering everything away.
    """

    def __init__(self, window) -> None:
        self.window = window
        self.text = ""
        self.mask: np.ndarray | None = None
        self.worker: Task | None = None
        self.error = ""  # why the text in force cannot be used on the log on screen
        self._generation = 0
        window.filters.condition_changed.connect(self.edited)

    def _mark(self, message: str | None) -> None:
        self.window.filters.set_condition_error(message)

    # -- what the window reads ------------------------------------------------------

    def apply_to(self, frame_filter):
        """``frame_filter`` with the condition and its mask."""
        return dataclasses.replace(frame_filter, condition=self.text, frames=self.mask)

    def status_note(self) -> tuple[str, dict] | None:
        """What the status bar says while the condition in force is not applied to the trace."""
        if not self.text or self.mask is not None:
            return None
        if self.worker is not None:
            return "Applying the signal condition…", {}
        if self.error:
            return "Signal condition not applied: {error}", {"error": self.error}
        return None

    # -- changes --------------------------------------------------------------------

    def edited(self) -> None:
        """The user pressed Enter in the field or cleared it. Text that cannot be used leaves the condition
        in force as it is and marks the field."""
        from can_toolbox.canlog.condition import ConditionError, bind, parse_condition

        text = self.window.filters.condition_text().strip()
        try:
            parsed = parse_condition(text)
            source = self.window.source
            if parsed is not None and source is not None:
                bind(parsed, source)
        except ConditionError as error:
            self._show_error(error)
            return
        self._mark(None)
        if text == self.text and (self.mask is not None or self.worker is not None or not text):
            return
        self.text = text
        self.start()

    def restore(self, text: str) -> None:
        """A workspace sets the condition; it is worked out when its view is there (:meth:`view_changed`)."""
        self.text = text.strip()
        self._cancel()
        self.mask = None
        self._generation += 1

    def clear(self) -> None:
        self.restore("")

    def view_changed(self) -> None:
        """Another view or new DBCs are on screen: bind and evaluate the condition again. The caller
        applies the filter; until the result arrives the trace shows the frames without the condition."""
        self.start(apply_now=False)

    def find_mask(self, condition) -> np.ndarray:
        """The frames ``condition`` (parsed, not bound) passes in the view on screen, for stepping through
        matches while the trace is not filtered by it; evaluated here, so a very long log pauses the window."""
        from can_toolbox.canlog.condition import bind, evaluate

        source = self.window.source
        if source is None:
            raise ValueError("No log is open")
        if self.window.is_online():
            raise ValueError("Signal conditions apply after Stop")
        return evaluate(bind(condition, source), source)

    # -- work -----------------------------------------------------------------------

    def start(self, apply_now: bool = True) -> None:
        from can_toolbox.canlog.condition import ConditionError, bind, evaluate, parse_condition

        window = self.window
        self._cancel()
        self._generation += 1
        generation = self._generation
        refresh = apply_now and self.mask is not None
        self.mask = None
        self.error = ''
        if window.is_online():
            # A capture has no finished table to evaluate over; the condition applies to the opened log after Stop.
            self.error = window._tr("Signal conditions apply after Stop")
            self._mark(None)
            if refresh:
                window._apply_filter()
            return
        source = window.source
        if not self.text or window.view is None or source is None:
            self._mark(None)
            if refresh:
                window._apply_filter()
            return
        try:
            bound = bind(parse_condition(self.text), source)
        except ConditionError as error:
            # Text that the log on screen cannot use: say so, and show the trace without it.
            self._show_error(error)
            self.error = str(error)
            if refresh:
                window._apply_filter()
            return
        self._mark(None)
        view = window.view
        if refresh:
            window._apply_filter()
        window._set_status("Applying the signal condition…")
        worker = Task(lambda task: evaluate(bound, source, task.cancelled.is_set))
        worker.succeeded.connect(lambda mask: self._done(worker, generation, view, mask))
        worker.failed.connect(lambda message: self._failed(worker, generation, message))
        self.worker = worker
        window._update_trace_strip()
        worker.start()

    def _done(self, worker, generation: int, view, mask) -> None:
        if worker is not self.worker or generation != self._generation or self.window.view is not view:
            return
        self._release(worker)
        self.mask = mask
        self.window._apply_filter()

    def _failed(self, worker, generation: int, message: str) -> None:
        if worker is not self.worker or generation != self._generation:
            return
        self._release(worker)
        # Like a condition that cannot be read: the field is marked and later filters still say it is not applied.
        self.error = message
        self._mark(message)
        self.window._apply_filter()
        self.window._set_status("Cannot apply the signal condition: {error}", error=message)

    def _show_error(self, error) -> None:
        text = str(error)
        if error.position >= 0:
            text = self.window._tr("{message} (at {position})", message=text, position=error.position + 1)
        self._mark(text)

    def _cancel(self) -> None:
        """Stop a running evaluation; its thread is kept until it ends."""
        old, self.worker = self.worker, None
        if old is not None and old.isRunning():
            old.cancelled.set()
            self._retire(old)

    def _release(self, worker) -> None:
        self.worker = None
        if worker.isRunning():
            self._retire(worker)

    def _retire(self, worker) -> None:
        retired = self.window._retired
        retired.append(worker)
        worker.finished.connect(lambda: retired.remove(worker) if worker in retired else None)
