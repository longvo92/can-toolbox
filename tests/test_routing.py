"""Ignore routed messages: a gateway ECU receives a message on one bus and sends it on another."""

from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from openpyxl import load_workbook

from can_toolbox.dbc_compare.core.models import DbcDatabase, Message, Signal
from can_toolbox.dbc_compare.core.routing import (
    find_routed_messages,
    normalize_routing_pairs,
    routing_groups,
)
from can_toolbox.dbc_compare.pipeline import compare_inputs, run_comparison

_PCAN = '''VERSION ""
BU_: EMS {gateway} Tester
BO_ 256 VehSpeed: 8 EMS
 SG_ Speed : 0|{bits}@1+ (1,0) [0|255] "" {receiver}
BO_ 257 EngState: 8 EMS
 SG_ State : 0|{bits}@1+ (1,0) [0|255] "" Tester
'''

_DIAG = '''VERSION ""
BU_: {sender} Tester
BO_ 512 VehSpeed: 8 {sender}
 SG_ Speed : 0|{bits}@1+ (1,0) [0|255] "" Tester
BO_ 513 IvcStatus: 8 {sender}
 SG_ Status : 0|{bits}@1+ (1,0) [0|255] "" Tester
'''


def _write_side(folder: Path, bits: int, *, gateway="IVC_P", receiver=None, sender="IVC_D", diag=_DIAG):
    folder.mkdir()
    receiver = receiver or gateway
    (folder / "PCAN.dbc").write_text(
        _PCAN.format(gateway=gateway, receiver=receiver, bits=bits), encoding="utf-8",
    )
    (folder / "DiagCAN.dbc").write_text(diag.format(sender=sender, bits=bits), encoding="utf-8")


def _path(change):
    old_path, new_path = change.file_pair_paths
    return new_path or old_path


def _signal_rows(result):
    return sorted((_path(change), change.parent_message, change.old_name or change.new_name)
                  for change in result.signal_changes)


def _message(name, transmitter, *receivers):
    signal = Signal("S", 0, 8, 1, "unsigned", False, 1, 0, 0, 255, "", tuple(receivers))
    return Message(name, 1, 8, transmitter, signals={"S": signal})


class RoutingPairTests(unittest.TestCase):
    def test_pairs_are_normalized_and_deduplicated(self):
        self.assertEqual(
            normalize_routing_pairs([("IVC_P", "IVC_D"), [" IVC_D ", "IVC_P"], ("A", "B")]),
            (("A", "B"), ("IVC_D", "IVC_P")),
        )

    def test_invalid_pairs_are_rejected(self):
        for pairs in (
            [("A", "A")], [("A", "")], [("A",)], [("A", "B", "C")], [("A", 1)], ["AB"], {"AB": 1}, "AB",
        ):
            with self.subTest(pairs=pairs), self.assertRaises(ValueError):
                normalize_routing_pairs(pairs)

    def test_groups_join_pairs_transitively(self):
        groups = routing_groups([("A", "B"), ("B", "C"), ("X", "Y")])
        self.assertEqual(groups["A"], frozenset("ABC"))
        self.assertEqual(groups["C"], frozenset("ABC"))
        self.assertEqual(groups["X"], frozenset("XY"))


class FindRoutedMessageTests(unittest.TestCase):
    def databases(self, *files):
        return {
            path: DbcDatabase(Path(path), {message.name: message for message in messages})
            for path, messages in files
        }

    def test_paired_gateway_copy_is_found(self):
        dbs = self.databases(
            ("PCAN.dbc", [_message("M", "EMS", "IVC_P")]),
            ("Diag.dbc", [_message("M", "IVC_D", "Tester")]),
        )
        routed = find_routed_messages("OLD", dbs, [("IVC_P", "IVC_D")])
        self.assertEqual(list(routed), [("Diag.dbc", "M")])
        item = routed[("Diag.dbc", "M")]
        self.assertEqual((item.source_path, item.receiver, item.transmitter), ("PCAN.dbc", "IVC_P", "IVC_D"))

    def test_unpaired_nodes_with_other_names_do_not_route(self):
        dbs = self.databases(
            ("PCAN.dbc", [_message("M", "EMS", "IVC_P")]),
            ("Diag.dbc", [_message("M", "IVC_D", "Tester")]),
        )
        self.assertEqual(find_routed_messages("OLD", dbs, []), {})

    def test_same_node_name_routes_without_a_pair(self):
        dbs = self.databases(
            ("PCAN.dbc", [_message("M", "EMS", "GW")]),
            ("Diag.dbc", [_message("M", "GW", "Tester")]),
        )
        self.assertEqual(list(find_routed_messages("OLD", dbs, [])), [("Diag.dbc", "M")])

    def test_one_dbc_and_undefined_nodes_never_route(self):
        same_file = self.databases(("Bus.dbc", [_message("M", "GW", "GW")]))
        self.assertEqual(find_routed_messages("OLD", same_file, []), {})
        undefined = self.databases(
            ("PCAN.dbc", [_message("M", "EMS", "Vector__XXX")]),
            ("Diag.dbc", [_message("M", "Vector__XXX", "Tester")]),
        )
        self.assertEqual(find_routed_messages("OLD", undefined, []), {})

    def test_copies_routing_into_each_other_keep_both(self):
        # Each copy looks routed from the other, so no original would remain.
        dbs = self.databases(
            ("A.dbc", [_message("M", "ECU1", "GW")]),
            ("B.dbc", [_message("M", "GW", "ECU1")]),
        )
        self.assertEqual(find_routed_messages("OLD", dbs, []), {})

    def test_ecu_sending_on_both_buses_is_not_routing(self):
        dbs = self.databases(
            ("PCAN.dbc", [_message("M", "IVC_P", "EMS")]),
            ("Diag.dbc", [_message("M", "IVC_D", "Tester")]),
        )
        self.assertEqual(find_routed_messages("OLD", dbs, [("IVC_P", "IVC_D")]), {})


class IgnoreRoutedComparisonTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.old, self.new = self.root / "old", self.root / "new"

    def test_routed_copy_rows_are_hidden_and_the_original_kept(self):
        _write_side(self.old, 8)
        _write_side(self.new, 6)
        full = compare_inputs(self.old, self.new)
        self.assertEqual(_signal_rows(full), [
            ("DiagCAN.dbc", "IvcStatus", "Status"),
            ("DiagCAN.dbc", "VehSpeed", "Speed"),
            ("PCAN.dbc", "EngState", "State"),
            ("PCAN.dbc", "VehSpeed", "Speed"),
        ])
        self.assertFalse(full.ignore_routed)

        result = compare_inputs(self.old, self.new, ignore_routed=True, routing_pairs=[("IVC_P", "IVC_D")])
        self.assertEqual(_signal_rows(result), [
            ("DiagCAN.dbc", "IvcStatus", "Status"),
            ("PCAN.dbc", "EngState", "State"),
            ("PCAN.dbc", "VehSpeed", "Speed"),
        ])
        self.assertTrue(result.ignore_routed)
        self.assertEqual(result.routing_pairs, (("IVC_D", "IVC_P"),))
        self.assertEqual(result.routed_messages_ignored, 1)
        self.assertEqual(
            [(item.side, item.dbc_path, item.message_name) for item in result.routed_messages],
            [("NEW", "DiagCAN.dbc", "VehSpeed"), ("OLD", "DiagCAN.dbc", "VehSpeed")],
        )
        self.assertEqual(result.summary()["Signals Modified"], 3)

    def test_without_the_pair_nothing_is_hidden(self):
        _write_side(self.old, 8)
        _write_side(self.new, 6)
        result = compare_inputs(self.old, self.new, ignore_routed=True)
        self.assertEqual(len(result.signal_changes), 4)
        self.assertEqual(result.routed_messages, [])

    def test_routing_on_one_side_only_keeps_the_row(self):
        _write_side(self.old, 8)
        # NEW: the gateway no longer receives VehSpeed on PCAN, so DiagCAN's copy is not routed.
        _write_side(self.new, 6, receiver="Tester")
        result = compare_inputs(self.old, self.new, ignore_routed=True, routing_pairs=[("IVC_P", "IVC_D")])
        self.assertIn(("DiagCAN.dbc", "VehSpeed", "Speed"), _signal_rows(result))
        self.assertEqual(result.routed_messages_ignored, 0)

    def test_empty_baseline_is_incomplete(self):
        self.old.mkdir()
        self.new.mkdir()
        result = compare_inputs(self.old, self.new)
        self.assertEqual([d.side for d in result.diagnostics], ["OLD", "NEW"])

    def test_distinct_value_tables_with_the_same_display_are_not_duplicates(self):
        _write_side(self.old, 8)
        _write_side(self.new, 8)
        for bus, message_id, values in (('PCAN.dbc', 256, '0 "A, 1=B"'), ('DiagCAN.dbc', 512, '0 "A" 1 "B"')):
            with (self.new / bus).open('a', encoding='utf-8') as stream:
                stream.write(f'VAL_ {message_id} Speed {values} ;\n')
        result = compare_inputs(self.old, self.new, ignore_routed=True, routing_pairs=[("IVC_P", "IVC_D")])
        self.assertEqual(len(result.signal_changes), 2)

    def test_copy_only_changes_remain_visible(self):
        _write_side(self.old, 8)
        _write_side(self.new, 8, diag=_DIAG.replace("512", "514").replace("(1,0)", "(2,0)", 1))
        result = compare_inputs(self.old, self.new, ignore_routed=True, routing_pairs=[("IVC_P", "IVC_D")])
        self.assertTrue(result.message_changes)
        self.assertIn(("DiagCAN.dbc", "VehSpeed", "Speed"), _signal_rows(result))

    def test_added_routed_message_without_matching_addition_stays(self):
        _write_side(self.old, 8, diag='''VERSION ""
BU_: {sender} Tester
BO_ 513 IvcStatus: 8 {sender}
 SG_ Status : 0|{bits}@1+ (1,0) [0|255] "" Tester
''')
        _write_side(self.new, 8)
        full = compare_inputs(self.old, self.new)
        self.assertEqual([(_path(c), c.change_type, c.new_name) for c in full.message_changes],
                         [("DiagCAN.dbc", "Added", "VehSpeed")])
        result = compare_inputs(self.old, self.new, ignore_routed=True, routing_pairs=[("IVC_P", "IVC_D")])
        self.assertEqual(result.message_changes, full.message_changes)
        self.assertEqual(result.signal_changes, full.signal_changes)
        self.assertEqual(result.routed_messages_ignored, 0)

    def test_manual_pairing_also_ignores_routed_messages(self):
        _write_side(self.old, 8)
        _write_side(self.new, 6)
        result = compare_inputs(
            self.old, self.new, pair_map={"PCAN.dbc": "PCAN.dbc", "DiagCAN.dbc": "DiagCAN.dbc"},
            ignore_routed=True, routing_pairs=[("IVC_P", "IVC_D")],
        )
        self.assertNotIn(("DiagCAN.dbc", "VehSpeed", "Speed"), _signal_rows(result))
        self.assertEqual(result.routed_messages_ignored, 1)

    def test_file_comparison_ignores_the_mode(self):
        _write_side(self.old, 8)
        _write_side(self.new, 6)
        result = compare_inputs(
            self.old / "DiagCAN.dbc", self.new / "DiagCAN.dbc",
            ignore_routed=True, routing_pairs=[("IVC_P", "IVC_D")],
        )
        self.assertFalse(result.ignore_routed)
        self.assertEqual(len(result.signal_changes), 2)

    def test_ecu_focus_keeps_the_only_visible_copy(self):
        _write_side(self.old, 8)
        _write_side(self.new, 6)
        result = compare_inputs(
            self.old, self.new, ignore_routed=True, routing_pairs=[("IVC_P", "IVC_D")], focus_nodes={"IVC_D"},
        )
        self.assertEqual(_signal_rows(result), [
            ("DiagCAN.dbc", "IvcStatus", "Status"), ("DiagCAN.dbc", "VehSpeed", "Speed"),
        ])

    def test_include_unchanged_hides_unchanged_copies_without_counting_them(self):
        _write_side(self.old, 8)
        _write_side(self.new, 8)
        result = compare_inputs(
            self.old, self.new, include_unchanged=True, ignore_routed=True, routing_pairs=[("IVC_P", "IVC_D")],
        )
        self.assertNotIn(("DiagCAN.dbc", "VehSpeed", "Speed"), _signal_rows(result))
        self.assertIn(("PCAN.dbc", "VehSpeed", "Speed"), _signal_rows(result))
        self.assertEqual(result.routed_messages_ignored, 0)

    def test_unreadable_source_dbc_on_one_side_keeps_the_copy_and_notes_it(self):
        _write_side(self.old, 8)
        _write_side(self.new, 6)
        (self.new / "PCAN.dbc").write_text("BO_ broken", encoding="utf-8")
        result, report = run_comparison(
            self.old, self.new, self.root / "partial.xlsx", ignore_routed=True, routing_pairs=[("IVC_P", "IVC_D")],
        )
        self.assertEqual(result.completeness, "Incomplete")
        # NEW has no readable original, so DiagCAN's VehSpeed is not routed there and its rows stay.
        self.assertIn(("DiagCAN.dbc", "VehSpeed", "Speed"), _signal_rows(result))
        workbook = load_workbook(report, read_only=True)
        summary = {row[0]: row[1] for row in workbook.worksheets[0].iter_rows(values_only=True) if row}
        workbook.close()
        self.assertEqual(summary["Routing Detection"], "Readable DBCs only")

    def test_report_summary_lists_the_mode_pairs_and_routed_messages(self):
        _write_side(self.old, 8)
        _write_side(self.new, 6)
        for language, labels in (
            ("en", ("Routed Messages Ignored", "Routing Pair", "Routed Message")),
            ("vi", ("Số message routing đã ẩn", "Cặp node routing", "Message routing")),
        ):
            with self.subTest(language=language):
                _, report = run_comparison(
                    self.old, self.new, self.root / f"report_{language}.xlsx", language=language,
                    ignore_routed=True, routing_pairs=[("IVC_P", "IVC_D")],
                )
                workbook = load_workbook(report, read_only=True)
                summary = {row[0]: row[1] for row in workbook.worksheets[0].iter_rows(values_only=True) if row}
                workbook.close()
                self.assertEqual(summary[labels[0]], 1)
                self.assertEqual(summary[labels[1]], "IVC_D <-> IVC_P")
                self.assertIn(labels[2], summary)
                self.assertEqual(summary["OLD DiagCAN.dbc: VehSpeed"], "PCAN.dbc (IVC_P -> IVC_D)")
                self.assertEqual(summary["NEW DiagCAN.dbc: VehSpeed"], "PCAN.dbc (IVC_P -> IVC_D)")

    def test_report_without_the_mode_has_no_routing_rows(self):
        _write_side(self.old, 8)
        _write_side(self.new, 6)
        _, report = run_comparison(self.old, self.new, self.root / "plain.xlsx")
        workbook = load_workbook(report, read_only=True)
        labels = {row[0] for row in workbook.worksheets[0].iter_rows(values_only=True) if row}
        workbook.close()
        self.assertFalse({"Routed Messages", "Routing Pair", "Routed Message"} & labels)


if __name__ == "__main__":
    unittest.main()
