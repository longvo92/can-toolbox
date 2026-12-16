"""A load reports how far it is: from the first container of the file to the sorted view, never a bar that waits."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6.QtCore")  # the task that carries the progress is a QThread

from can_toolbox.ui.logview.tasks import READ_SHARE, Task, load_view  # noqa: E402
from tests import blf_factory as bf  # noqa: E402

pytestmark = pytest.mark.gui


def _blf(tmp_path, count: int = 30000):
    objects = [bf.obj(1, bf.can_message(1, 0x100 + index % 8, bytes([index % 256])), 1 + index * 1000)
               for index in range(count)]
    return bf.write_blf(tmp_path / "many.blf", objects)


def test_a_task_does_not_repeat_the_same_progress():
    task = Task(lambda _task: None)
    seen = []
    task.progress.connect(seen.append)
    for fraction in (0.0, 0.0004, 0.5, 0.5001, 0.5, 1.0, 1.5):
        task.report_fraction(fraction)
    assert seen == [0, 500, 1000]


def test_a_log_of_many_containers_moves_the_bar_and_ends_at_the_full_bar(tmp_path):
    path = _blf(tmp_path)
    task = Task(lambda _task: None)
    seen = []
    task.progress.connect(seen.append)
    load_view(path, [], task)
    assert seen == sorted(seen), "the bar went backwards"
    assert seen[-1] == 1000
    assert int(1000 * READ_SHARE) in seen  # the read is done, sorting and the DBCs follow
    assert len(set(seen)) >= 3  # not a bar that jumps from empty to full
