"""One export on the worker: the format being written, the files it completed and how it ended.

The engine writes each file whole or not at all, so what a cancelled or failed run leaves behind is the list of
complete files, which is said in the status bar and in Log Info.
"""

from __future__ import annotations

from functools import partial
from pathlib import Path

from can_toolbox.ui.logview.tasks import Task

_FORMAT_NAMES = {"blf": "BLF", "asc": "ASC", "mf4": "MF4", "csv": "CSV", "mat": "MAT frames",
                 "signals": "MAT signals", "dataset": "Simulink Dataset"}


class ExportRun:
    def __init__(self, window, job, view) -> None:
        self.window = window
        self.job = job
        self.log: list = []  # engine lines for Log Info
        self.files: list[Path] = []  # complete on disk, also when the run does not finish
        self.result = None
        self.error = ""
        self.stopped = False  # the engine gave up because it was asked to
        self.task = Task(partial(self._work, view))
        self.task.progress.connect(window.progress.setValue)
        self.task.stage.connect(self._on_stage)
        self.task.finished.connect(self._on_finished)

    def _work(self, view, task: Task) -> None:
        """On the worker thread; the outcome is read once the thread is over, cancelled or not."""
        from can_toolbox.canlog.blf import ReadCancelled
        from can_toolbox.canlog.export import run_export

        try:
            self.result = run_export(
                view, self.job, progress=task.report, cancel=task.cancelled.is_set, log_callback=self.log.append,
                stage=lambda *stage: task.stage.emit(stage), file_callback=self.files.append,
            )
        except ReadCancelled:
            self.stopped = True
        except Exception as exc:  # said in the window by _on_finished, never swallowed
            self.error = str(exc) or type(exc).__name__

    def cancel(self) -> None:
        self.task.cancelled.set()
        self.window.cancel_button.setEnabled(False)
        self.window._set_status("Cancelling the export: waiting for the current step to end…")

    def _on_stage(self, stage) -> None:
        from can_toolbox.canlog.export import MEASURED_FORMATS

        window = self.window
        if self.task is not window.worker or self.task.cancelled.is_set():
            return
        fmt, index, count = stage
        window.start_progress(known=fmt in MEASURED_FORMATS)
        window._set_status("Exporting {name}: {format} ({index} of {count})…", name=self.job.base_name,
                           format=_FORMAT_NAMES[fmt], index=index, count=count)

    def _on_finished(self) -> None:
        window = self.window
        if window.export_run is self:
            window.export_run = None  # a kept run would keep the exported log in memory after it is closed
        if window._closing or self.task is not window.worker:
            return
        if self.result is not None:
            window._on_exported(self.result)
            if self.task.cancelled.is_set():
                window._set_status("The export finished before it could be cancelled: {count} file(s) written.",
                                   count=len(self.result.files))
            return
        names = ", ".join(path.name for path in self.files)
        asked = self.stopped and self.task.cancelled.is_set()
        if asked:
            status = (("Export cancelled. Complete files written: {files}", {"files": names}) if names
                      else ("Export cancelled. No file was written.", {}))
        else:
            error = self.error or "cancelled"
            status = (("Export failed: {error} · Complete files written: {files}", {"error": error, "files": names})
                      if names else ("Export failed: {error}", {"error": error}))
        window._set_status(status[0], **status[1])
        line = window._tr(status[0], **status[1])
        window.info.appendPlainText("\n".join([*(str(entry) for entry in self.log), f"[!] {line}"]))
        if self.files:
            window.export_folder = self.files[0].parent
            window.open_folder_button.show()
        if self.files or not asked:  # a cancel that left nothing is what was asked for, not a warning
            window._export_warnings = [line]
        window._update_next_step()
