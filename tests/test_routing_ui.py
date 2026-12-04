"""GUI for Ignore Routed Messages: the routing pairs dialog, its settings and the run options."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QDialog
except ImportError:
    HAS_QT = False
else:
    HAS_QT = True
    from can_toolbox.ui.compare_tab import CompareTab, RoutingPairsDialog

pytestmark = pytest.mark.gui

_UI = "can_toolbox.ui.compare_tab"
_DBC = '''VERSION ""
BU_: {node} Tester
BO_ 100 Status: 8 {node}
 SG_ Counter : 0|8@1+ (1,0) [0|255] "" Tester
'''


def _select(dialog, row, first, second):
    for column, node in enumerate((first, second)):
        combo = dialog.table.cellWidget(row, column)
        combo.setCurrentIndex(combo.findData(node))


@unittest.skipUnless(HAS_QT, "PySide6 is unavailable")
class RoutingDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_saves_normalized_pairs_and_skips_untouched_rows(self):
        dialog = RoutingPairsDialog(None, ["IVC_D", "IVC_P", "GW_A", "GW_B"])
        for _ in range(3):
            dialog.add_row()
        _select(dialog, 0, "IVC_P", "IVC_D")
        _select(dialog, 1, "GW_B", "GW_A")
        with patch(f"{_UI}.QMessageBox.warning") as warning:
            dialog._on_save()
        warning.assert_not_called()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(dialog.pairs(), (("GW_A", "GW_B"), ("IVC_D", "IVC_P")))
        dialog.deleteLater()

    def test_rejects_half_filled_and_self_pairs(self):
        for nodes in (("IVC_P", None), ("IVC_P", "IVC_P")):
            with self.subTest(nodes=nodes):
                dialog = RoutingPairsDialog(None, ["IVC_D", "IVC_P"])
                dialog.add_row()
                _select(dialog, 0, *nodes)
                with patch(f"{_UI}.QMessageBox.warning") as warning:
                    dialog._on_save()
                warning.assert_called_once()
                self.assertNotEqual(dialog.result(), QDialog.DialogCode.Accepted)
                dialog.deleteLater()

    def test_restores_previous_pairs_even_with_nodes_absent_from_the_inputs(self):
        dialog = RoutingPairsDialog(None, ["IVC_P"], (("IVC_D", "IVC_P"),))
        self.assertEqual(dialog.table.rowCount(), 1)
        self.assertEqual(
            [dialog.table.cellWidget(0, column).currentData() for column in range(2)], ["IVC_D", "IVC_P"],
        )
        dialog.table.selectRow(0)
        dialog._remove_selected()
        self.assertEqual(dialog.table.rowCount(), 0)
        dialog.deleteLater()


@unittest.skipUnless(HAS_QT, "PySide6 is unavailable")
class RoutingTabTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for side in ("old", "new"):
            folder = self.root / side
            folder.mkdir()
            (folder / "PCAN.dbc").write_text(_DBC.format(node="IVC_P"), encoding="utf-8")
            (folder / "DiagCAN.dbc").write_text(_DBC.format(node="IVC_D"), encoding="utf-8")
        self.settings_path = str(self.root / "settings.ini")
        self.tab = self._open()

    def _open(self):
        # The tab alone, so the test runs the same in every app that hosts it.
        tab = CompareTab(QSettings(self.settings_path, QSettings.Format.IniFormat))
        self.addCleanup(self._close, tab)
        return tab

    def _close(self, tab):
        tab.wait_for_workers()
        tab.deleteLater()
        self.app.processEvents()

    def _folders(self, tab):
        tab.input_mode.setCurrentIndex(tab.input_mode.findData("folders"))
        tab.old_input.setText(str(self.root / "old"))
        tab.new_input.setText(str(self.root / "new"))

    def test_controls_follow_the_input_mode(self):
        self._folders(self.tab)
        self.assertTrue(self.tab.routing_checkbox.isEnabled())
        self.assertTrue(self.tab.routing_button.isEnabled())
        self.tab.input_mode.setCurrentIndex(self.tab.input_mode.findData("files"))
        self.assertFalse(self.tab.routing_checkbox.isEnabled())
        self.assertFalse(self.tab.routing_button.isEnabled())
        self.tab.routing_checkbox.setChecked(True)
        self.assertFalse(self.tab._routing_active())

    def test_dialog_pairs_and_checkbox_persist_across_windows(self):
        self._folders(self.tab)
        self.tab.routing_checkbox.setChecked(True)
        self.tab._ecu_load_mode = "routing"
        self.tab._ecu_load_inputs = self.tab._current_inputs()
        with patch(f"{_UI}.RoutingPairsDialog") as dialog_type:
            dialog_type.return_value.exec.return_value = QDialog.DialogCode.Accepted
            dialog_type.return_value.pairs.return_value = (("IVC_D", "IVC_P"),)
            self.tab._on_ecu_nodes_loaded(["IVC_D", "IVC_P", "Tester"], ["IVC_D", "IVC_P", "Tester"])
        self.assertEqual(dialog_type.call_args.args[1], ["IVC_D", "IVC_P", "Tester"])
        self.assertEqual(self.tab.routing_hint.text(), "IVC_D <-> IVC_P")
        self.tab._settings.sync()

        restored = self._open()
        self.assertTrue(restored.routing_checkbox.isChecked())
        self.assertEqual(restored._routing_pairs, (("IVC_D", "IVC_P"),))

    def test_unreadable_saved_pairs_are_dropped_with_a_log_line(self):
        self.tab._settings.setValue("compare/routing_pairs", "[[\"A\", \"A\"]]")
        self.tab._settings.sync()
        restored = self._open()
        self.assertEqual(restored._routing_pairs, ())
        self.assertIn("Saved routing pairs ignored", restored.log_view.toPlainText())

    def test_run_passes_the_routing_options_only_in_folders_mode(self):
        self._folders(self.tab)
        self.tab._routing_pairs = (("IVC_D", "IVC_P"),)
        self.tab.routing_checkbox.setChecked(True)
        with patch(f"{_UI}.CompareWorker") as worker_type:
            self.tab._run_compare()
        self.assertTrue(worker_type.call_args.kwargs["ignore_routed"])
        self.assertEqual(worker_type.call_args.kwargs["routing_pairs"], (("IVC_D", "IVC_P"),))
        self.tab.worker = None  # The mock would otherwise look like a running task on close.
        self.tab._set_actions_enabled(True)

        self.tab.input_mode.setCurrentIndex(self.tab.input_mode.findData("files"))
        self.tab.old_input.setText(str(self.root / "old" / "PCAN.dbc"))
        self.tab.new_input.setText(str(self.root / "new" / "PCAN.dbc"))
        with patch(f"{_UI}.CompareWorker") as worker_type:
            self.tab._run_compare()
        self.assertFalse(worker_type.call_args.kwargs["ignore_routed"])
        self.tab.worker = None  # The mock would otherwise look like a running task on close.
        self.tab._set_actions_enabled(True)


if __name__ == "__main__":
    unittest.main()
