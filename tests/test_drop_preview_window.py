"""Drag and drop: what the preview says is what releasing does, and it goes when the drag is over."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtCore")
import can  # noqa: E402
from PySide6.QtCore import QEvent, QMimeData, QPoint, QPointF, Qt, QUrl  # noqa: E402
from PySide6.QtGui import QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent, QDropEvent, QKeyEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from can_toolbox.canlog.refs import SignalRef  # noqa: E402
from can_toolbox.ui.graphics import MessageDrop, messages_to_mime, refs_to_mime  # noqa: E402
from can_toolbox.ui.logview.drop_plan import BUSY, plan_files  # noqa: E402
from tests.test_logview_window import (  # noqa: E402,F401  (fixtures)
    _DBC,
    _load,
    app,
    legacy,
    log_files,
    settings,
    wait_until,
    window,
)

pytestmark = pytest.mark.gui

RPM = SignalRef(1, 0x100, "Engine", "Rpm").follow()
GEAR = SignalRef(1, 0x100, "Engine", "Gear").follow()
ABSENT = SignalRef(1, 0x200, "Brake", "Pressure").follow()
ENGINE = MessageDrop(1, 0x100, "Engine", ("Rpm", "Gear"))


def _files(*paths) -> QMimeData:
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(path)) for path in paths])
    return mime


def _send(widget, kind, mime, point=QPoint(5, 5)) -> bool:
    """One drag event through Qt (so application filters see it); returns whether it was accepted."""
    position = QPointF(point) if kind is QDropEvent else point
    event = kind(position, Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    event.ignore()
    QApplication.sendEvent(widget, event)
    return event.isAccepted()


def _hover(widget, mime, point=QPoint(5, 5)) -> bool:
    """Drag ``mime`` onto ``widget``; returns whether a release there would be taken."""
    _send(widget, QDragEnterEvent, mime, point)
    return _send(widget, QDragMoveEvent, mime, point)


def _shown(owner) -> str:
    """The text of the preview of ``owner``, empty when none is up."""
    overlay = owner._drop_overlay
    return "" if overlay.isHidden() else overlay.label.text()


def _settle(window):  # noqa: F811
    wait_until(lambda: not window.is_busy() and window.dbc_worker is None and not window.is_decoding())


def _second_log(tmp_path, name="second.blf"):
    path = tmp_path / name
    with can.BLFWriter(path) as writer:
        writer.on_message_received(can.Message(timestamp=1_700_000_100, arbitration_id=0x100, is_extended_id=False,
                                               data=bytes(8), channel=0))
    return path


def _other_dbc(tmp_path):
    path = tmp_path / "other.dbc"
    path.write_text(_DBC, encoding="ascii")
    return path


def _enabled(window):  # noqa: F811
    return [entry.name for entry in window.logs.enabled_entries()]


def test_a_second_log_is_announced_as_the_only_active_one_and_becomes_it(window, log_files, tmp_path):  # noqa: F811
    mime = _files(log_files[0])
    assert _hover(window, mime) and _shown(window) == "Open log: drive.blf"
    _send(window, QDropEvent, mime)
    _settle(window)
    assert not _shown(window) and _enabled(window) == ["drive.blf"]

    second = _files(_second_log(tmp_path))
    assert _hover(window, second)
    assert _shown(window) == "Open log: second.blf\nThen only second.blf is active; other logs are switched off, " \
                             "not closed"
    _send(window, QDropEvent, second)
    _settle(window)
    assert _enabled(window) == ["second.blf"] and len(window.logs) == 2
    assert "switched off in Logs, not shown here: 1" in window.trace_strip.notice.text()

    assert _hover(window, mime) and _shown(window) == "Read again: drive.blf"
    _send(window, QDropEvent, mime)
    _settle(window)
    assert _enabled(window) == ["second.blf"]


def test_of_several_new_logs_the_one_named_is_the_one_left_active(window, log_files, tmp_path):  # noqa: F811
    mime = _files(log_files[0], _second_log(tmp_path))
    assert _hover(window, mime)
    assert "Then only second.blf is active" in _shown(window)
    _send(window, QDropEvent, mime)
    wait_until(lambda: len(window.logs) == 2 and not window.is_busy())
    _settle(window)
    assert _enabled(window) == ["second.blf"]


def test_a_dbc_dropped_on_the_window_goes_to_all_channels_as_announced(window, log_files, tmp_path):  # noqa: F811
    other = _other_dbc(tmp_path)
    mime = _files(other)
    assert _hover(window, mime) and _shown(window) == "Assign to All channels: other.dbc"
    _send(window, QDropEvent, mime)
    _settle(window)
    assert window.dbc_assignments == [(str(log_files[1]), 0), (str(other), 0)]

    assert _hover(window, mime) and _shown(window) == "Already assigned, DBC files are read again: other.dbc"
    _send(window, QDropEvent, mime)
    _settle(window)
    assert len(window.dbc_assignments) == 2


def test_a_dbc_dragged_onto_a_channel_is_announced_and_assigned_there(window, log_files, tmp_path):  # noqa: F811
    _load(window, log_files[0])
    other = _other_dbc(tmp_path)
    panel, tree = window.dbc_panel, window.dbc_panel.tree
    tree.resize(300, 300)
    tree.doItemsLayout()
    on_channel = tree.visualItemRect(panel.channel_node(1)).center()
    mime = _files(other, log_files[0])

    assert _hover(tree.viewport(), mime, on_channel)
    assert _shown(tree) == "Assign to Channel 1: other.dbc\nNot added, only DBC files here: drive.blf"
    _send(tree.viewport(), QDropEvent, mime, on_channel)
    _settle(window)
    assert (str(other), 1) in window.dbc_assignments and not _shown(tree)
    assert "[!] Dropped but not added. only DBC files here: drive.blf" in window.info.toPlainText()
    assert len(window.logs) == 1

    on_channel = tree.visualItemRect(panel.channel_node(1)).center()
    assert not _hover(tree.viewport(), _files(other), on_channel)
    assert _shown(tree) == "Already on Channel 1: other.dbc"
    assert not _hover(tree.viewport(), _files(other), QPoint(290, 290))
    assert _shown(tree) == "Drop on All channels or a channel."


def test_the_dbc_lookup_panel_announces_an_assignment_to_all_channels(window, log_files, tmp_path):  # noqa: F811
    other = _other_dbc(tmp_path)
    assert _hover(window.dbc_lookup, _files(other))
    assert _shown(window.dbc_lookup) == "Assign to All channels: other.dbc"
    _send(window.dbc_lookup, QDropEvent, _files(other))
    _settle(window)
    assert (str(other), 0) in window.dbc_assignments and not _shown(window.dbc_lookup)
    assert not _hover(window.dbc_lookup, _files(other))
    assert _shown(window.dbc_lookup) == "Already on All channels: other.dbc"


def test_a_workspace_opens_alone_and_replaces_the_session(window, log_files, tmp_path):  # noqa: F811
    _load(window, log_files[0])
    saved = tmp_path / "bench.cantoolbox.json"
    assert window.workspace_control.save(saved)
    window.workspace_control.reset()
    notes = tmp_path / "notes.txt"
    notes.write_text("not a log", encoding="utf-8")
    mime = _files(saved, notes)

    assert _hover(window, mime)
    assert _shown(window) == "Open workspace bench.cantoolbox.json: it replaces what is on screen\n" \
                             "Not added, a workspace opens alone: notes.txt"
    _send(window, QDropEvent, mime)
    wait_until(lambda: window.view is not None)
    _settle(window)
    assert _enabled(window) == ["drive.blf"] and not _shown(window)


def test_a_rejected_batch_is_explained_and_changes_nothing(window, tmp_path):  # noqa: F811
    notes = tmp_path / "notes.txt"
    notes.write_text("not a log", encoding="utf-8")
    mime = _files(notes)

    assert not _hover(window, mime)
    assert _shown(window) == "Not added, not a log, DBC, folder or workspace: notes.txt"
    assert window._drop_overlay.property("rejected")
    assert not _send(window, QDropEvent, mime)
    assert not _shown(window) and not len(window.logs)
    assert "Dropped but not added" in window.status_label.text()


def test_a_mixed_batch_adds_what_it_can_and_keeps_the_reason_for_the_rest(window, log_files, tmp_path):  # noqa: F811
    notes = tmp_path / "notes.txt"
    notes.write_text("not a log", encoding="utf-8")
    (tmp_path / "first").mkdir()
    (tmp_path / "extra").mkdir()
    mime = _files(log_files[0], notes)

    assert _hover(window, mime)
    assert _shown(window) == "Open log: drive.blf\nNot added, not a log, DBC, folder or workspace: notes.txt"
    assert not window._drop_overlay.property("rejected")
    _send(window, QDropEvent, mime)
    _settle(window)
    assert _enabled(window) == ["drive.blf"]
    assert "[!] Dropped but not added. not a log, DBC, folder or workspace: notes.txt" in window.info.toPlainText()

    assert _hover(window, _files(tmp_path / "first", tmp_path / "extra"))
    assert _shown(window) == "Add logs from folder first: confirm them in the next dialog\n" \
                             "Not added, one folder at a time: extra"


def test_a_folder_drop_opens_the_dialog_for_the_folder_announced(window, tmp_path, monkeypatch):  # noqa: F811
    folder = tmp_path / "logs"
    folder.mkdir()
    asked = []
    monkeypatch.setattr(window.source_control, "choose_added_folder", asked.append)

    assert _hover(window, _files(folder))
    assert _shown(window) == "Add logs from folder logs: confirm them in the next dialog"
    _send(window, QDropEvent, _files(folder))
    wait_until(lambda: asked)
    assert asked == [str(folder)] and not _shown(window)


def test_a_measurement_takes_a_dbc_but_no_log_folder_or_workspace(window, log_files, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(window, "is_online", lambda: True)
    folder = tmp_path / "logs"
    folder.mkdir()
    for refused in (_files(log_files[0]), _files(folder), _files(tmp_path / "x.cantoolbox.json")):
        assert not _hover(window, refused)
        assert _shown(window).startswith("Not added, stop the measurement first: ")

    other = _other_dbc(tmp_path)
    mime = _files(other, log_files[0])
    assert _hover(window, mime)
    assert _shown(window) == "Assign to All channels: other.dbc\nNot added, stop the measurement first: drive.blf"
    applied = []
    monkeypatch.setattr(window, "apply_databases", lambda: applied.append(True))
    _send(window, QDropEvent, mime)
    assert (str(other), 0) in window.dbc_assignments and applied and not len(window.logs)


def test_a_workspace_is_refused_while_a_task_runs(tmp_path):
    drop = plan_files([tmp_path / "bench.cantoolbox.json"], online=False, busy=True, assigned=[])
    assert not drop.accepted and drop.rejected == (("bench.cantoolbox.json", BUSY),)


def test_a_log_over_the_sample_data_says_the_sample_is_closed(window, log_files, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    window.dbc_assignments = []  # the sample is offered in an empty session only
    window.sample_control.explore()
    _settle(window)
    assert window.sample_control.active()
    mime = _files(log_files[0])

    assert _hover(window, mime) and _shown(window) == "The sample data is closed first\nOpen log: drive.blf"
    _send(window, QDropEvent, mime)
    _settle(window)
    assert [entry.name for entry in window.logs] == ["drive.blf"]


@pytest.mark.parametrize("how", ["leave", "escape"])
def test_the_preview_goes_when_the_drag_is_over(window, log_files, how):  # noqa: F811
    assert _hover(window, _files(log_files[0])) and _shown(window)
    if how == "leave":
        QApplication.sendEvent(window, QDragLeaveEvent())
    else:
        QApplication.sendEvent(window, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape,
                                                 Qt.KeyboardModifier.NoModifier))
    assert not _shown(window)


def test_the_preview_goes_after_a_log_that_cannot_be_read(window, tmp_path):  # noqa: F811
    broken = tmp_path / "broken.blf"
    broken.write_bytes(b"this is not a blf file")
    assert _hover(window, _files(broken)) and _shown(window) == "Open log: broken.blf"
    _send(window, QDropEvent, _files(broken))
    assert not _shown(window)
    _settle(window)
    assert not len(window.logs)


@pytest.mark.parametrize("area", ["empty_area", "canvas"])
def test_signals_dragged_onto_the_graph_are_announced_and_plotted(window, log_files, area):  # noqa: F811
    _load(window, log_files[0])
    graph = window.graph
    if area == "canvas":
        window.plot_signal(GEAR)
        target, names = graph.canvas.viewport(), "Rpm"
    else:
        target, names = graph.empty_area, "Rpm, Gear"
    mime = refs_to_mime([RPM, GEAR, ABSENT])

    assert _hover(target, mime)
    listed = "" if area == "empty_area" else "Already in the list: Gear\n"
    assert _shown(graph) == f"Plot in this Graphics tab: {names}\n{listed}Not in this log: Pressure"
    _send(target, QDropEvent, mime)
    wait_until(lambda: not window.is_decoding())
    assert sorted(entry.ref.signal for entry in window.signals.visible_entries()) == ["Gear", "Rpm"]
    assert not _shown(graph)

    assert not _hover(target, mime) and graph._drop_overlay.property("rejected")
    QApplication.sendEvent(target, QDragLeaveEvent())
    assert not _shown(graph)


def test_a_message_dragged_onto_the_graph_says_what_the_drawing_limit_leaves_out(window, log_files, monkeypatch):  # noqa: F811
    _load(window, log_files[0])
    room = 1
    monkeypatch.setattr(window.signals, "limit", 20)  # as while a measurement runs
    monkeypatch.setattr(window.signals, "room",
                        lambda: max(room - sum(entry.visible for entry in window.signals.entries()), 0))
    mime = messages_to_mime([ENGINE])

    assert _hover(window.graph.empty_area, mime)
    assert _shown(window.graph) == "Add 2 signals of Engine as a group\n" \
                                   "While measuring, a Graphics tab draws at most 20 signals; 1 will be listed, " \
                                   "not drawn"
    _send(window.graph.empty_area, QDropEvent, mime)
    wait_until(lambda: not window.is_decoding())
    assert len(window.signals.entries()) == 2 and len(window.signals.visible_entries()) == 1


def test_signals_dragged_onto_the_graph_without_a_log_are_refused(window):  # noqa: F811
    assert not _hover(window.graph.empty_area, refs_to_mime([RPM]))
    assert _shown(window.graph) == "Open a log first."


def test_a_message_that_the_log_does_not_have_is_said_so(window, log_files):  # noqa: F811
    _load(window, log_files[0])
    brake = MessageDrop(1, 0x200, "Brake", ("Pressure",))
    assert not _hover(window.graph.empty_area, messages_to_mime([brake]))
    assert _shown(window.graph) == "Cannot plot Brake: not in this log"
    window.graph.messages_dropped.emit([brake])
    assert window.status_label.text() == "Cannot plot Brake: not in this log"


def test_the_signal_list_announces_what_a_drop_adds_to_it(window, log_files):  # noqa: F811
    _load(window, log_files[0])
    window.plot_signal(GEAR)
    panel = window.signal_panel
    mime = refs_to_mime([RPM, GEAR])

    assert _hover(panel.view.viewport(), mime)
    assert _shown(panel) == "Add to the signal list: Rpm\nMove in the list: Gear"
    _send(panel.view.viewport(), QDropEvent, mime)
    wait_until(lambda: not window.is_decoding())
    assert sorted(entry.ref.signal for entry in window.signals.entries()) == ["Gear", "Rpm"]
    assert not _shown(panel)


def test_the_previews_do_not_take_the_drop_from_what_is_under_them(window, log_files):  # noqa: F811
    window.resize(1200, 800)
    assert _hover(window, _files(log_files[0]))
    overlay = window._drop_overlay
    assert overlay.geometry() == window.rect()
    assert window.childAt(window.rect().center()) not in (overlay, overlay.label)
    overlay.clear()
