"""Files a workspace names that are gone: found, matched by name in a folder, replaced or dropped."""

from __future__ import annotations

import dataclasses
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from can_toolbox.canlog.events import EventKey
from can_toolbox.canlog.missing import MissingFile, Replacement, apply_replacements, find_missing, match_by_name
from can_toolbox.canlog.workspace import SourceEntry, Workspace


def _key(source: str) -> EventKey:
    return EventKey(source=source, channel=1, key=0x100, time_ns=5)


class MissingFilesTests(unittest.TestCase):
    def setUp(self) -> None:
        self._dir = TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.root = Path(self._dir.name)
        self.good_dbc = self.root / "good.dbc"
        self.good_dbc.write_text("VERSION")
        self.good_log = self.root / "good.blf"
        self.good_log.write_bytes(b"x")
        self.gone_dbc = str(self.root / "gone" / "old.dbc")
        self.gone_log = str(self.root / "gone" / "drive.blf")
        self.workspace = Workspace(
            sources=(SourceEntry(str(self.good_log)),
                     SourceEntry(self.gone_log, enabled=False, offset_ns=7)),
            dbcs=((str(self.good_dbc), 0), (self.gone_dbc, 2)),
            pins=(_key(self.gone_log), _key(str(self.good_log))),
            reference=_key(self.gone_log),
        )

    def test_a_missing_definitions_file_is_listed_after_the_logs_and_can_be_replaced(self) -> None:
        workspace = Workspace(export_definitions=str(self.root / "gone.csv"))
        item = MissingFile("definitions", str(self.root / "gone.csv"))
        self.assertEqual(find_missing(workspace), (item,))
        self.assertEqual(find_missing(dataclasses.replace(workspace, export_use_definitions=False)), ())
        replaced = apply_replacements(workspace, [Replacement(item, str(self.root / "new.csv"))])
        self.assertEqual(replaced.export_definitions, str(self.root / "new.csv"))
        self.assertEqual(apply_replacements(workspace, [Replacement(item, None)]).export_definitions, "")

    def test_finds_exactly_the_files_that_are_not_there_in_workspace_order(self):
        self.assertEqual(find_missing(self.workspace),
                         (MissingFile("dbc", self.gone_dbc, 2), MissingFile("log", self.gone_log)))
        self.assertEqual(find_missing(Workspace()), ())

    def test_replacing_keeps_the_channel_offset_enabled_state_and_follows_pins(self):
        new_dbc, new_log = self.root / "new.dbc", self.root / "drive2.blf"
        result = apply_replacements(self.workspace, [
            Replacement(MissingFile("dbc", self.gone_dbc, 2), str(new_dbc)),
            Replacement(MissingFile("log", self.gone_log), str(new_log)),
        ])
        self.assertEqual(result.dbcs, ((str(self.good_dbc), 0), (str(new_dbc), 2)))
        self.assertEqual(result.sources[1], SourceEntry(str(new_log), enabled=False, offset_ns=7))
        self.assertEqual([pin.source for pin in result.pins], [str(new_log), str(self.good_log)])
        self.assertEqual(result.reference.source, str(new_log))

    def test_removing_drops_only_that_entry_and_its_pins(self):
        result = apply_replacements(self.workspace, [Replacement(MissingFile("log", self.gone_log))])
        self.assertEqual([source.path for source in result.sources], [str(self.good_log)])
        self.assertEqual([pin.source for pin in result.pins], [str(self.good_log)])
        self.assertIsNone(result.reference)
        self.assertEqual(result.dbcs, self.workspace.dbcs)

    def test_entries_without_a_replacement_stay_as_they_are(self):
        self.assertEqual(apply_replacements(self.workspace, []), self.workspace)

    def test_the_same_dbc_on_two_channels_is_replaced_per_entry(self):
        workspace = dataclasses.replace(self.workspace, dbcs=((self.gone_dbc, 1), (self.gone_dbc, 2)))
        result = apply_replacements(workspace, [Replacement(MissingFile("dbc", self.gone_dbc, 2), None)])
        self.assertEqual(result.dbcs, ((self.gone_dbc, 1),))

    def test_match_by_name_looks_in_the_folder_and_below_and_ignores_case(self):
        deeper = self.root / "archive" / "2026"
        deeper.mkdir(parents=True)
        (deeper / "OLD.DBC").write_text("x")
        (self.root / "other.txt").write_text("x")
        items = find_missing(self.workspace)
        matches = match_by_name(items, self.root)
        self.assertEqual(matches, {items[0]: str(deeper / "OLD.DBC")})
        self.assertEqual(match_by_name(items, self.root / "nothing"), {})

    def test_the_module_imports_no_gui_and_no_numba(self):
        code = ("import sys, can_toolbox.canlog.missing;"
                "bad=[m for m in ('PySide6','numba','cantools') if m in sys.modules];"
                "sys.exit(1 if bad else 0)")
        self.assertEqual(subprocess.run([sys.executable, "-c", code]).returncode, 0)


if __name__ == "__main__":
    unittest.main()
