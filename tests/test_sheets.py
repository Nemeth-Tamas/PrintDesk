import subprocess
import unittest
from dataclasses import replace
from unittest.mock import patch

from app.printer.snmp import SNMPPrinter, PrinterError
from app.printer.sheets import OIDS, allocation, read_billing_snapshot, sheet_summary


VALUES = (
    425065, 10446, 414619, 525, 1991, 2516, 427581, 350189, 74871,
    349239, 293524, 54507, 626, 302000, 56739, 9505, 8476, 2232, 495,
    65380, 47586, 17793, 749, 48189, 18132, 941, 603, 339, 17,
)


class SheetTests(unittest.TestCase):
    def baseline(self):
        with patch("app.printer.snmp.subprocess.run") as run:
            run.return_value = subprocess.CompletedProcess(
                [], 0, "\n".join(map(str, VALUES)), ""
            )
            snap = read_billing_snapshot(SNMPPrinter("127.0.0.1", "test"))
            self.assertEqual(run.call_count, 1)
            self.assertEqual(run.call_args.args[0][-29:], list(OIDS))
            return snap

    def test_full_request_timeout_falls_back_to_small_batches(self):
        printer = SNMPPrinter("127.0.0.1", "test")
        values = dict(zip(OIDS, VALUES))
        def respond(command, **kwargs):
            requested = command[command.index("udp:127.0.0.1:161")+1:]
            if len(requested) > 7:
                return subprocess.CompletedProcess(command, 1, "", "Timeout: No Response")
            return subprocess.CompletedProcess(command, 0,
                "\n".join(str(values[oid]) for oid in requested), "")
        with patch("app.printer.snmp.subprocess.run", side_effect=respond) as run:
            snap = printer.read_billing()
            self.assertEqual(snap.sheets, 350189)
            self.assertEqual(snap.copying.bw_duplex, 17793)
            self.assertEqual(run.call_count, 6)
            printer.read_billing()
            self.assertEqual(run.call_count, 11)

    def test_chunk_failure_does_not_return_partial_snapshot(self):
        printer = SNMPPrinter("127.0.0.1", "test")
        printer._billing_chunked = True
        values = dict(zip(OIDS, VALUES))
        def respond(command, **kwargs):
            requested = command[command.index("udp:127.0.0.1:161")+1:]
            if OIDS[14] in requested:
                return subprocess.CompletedProcess(command, 1, "", "Timeout")
            return subprocess.CompletedProcess(command, 0,
                "\n".join(str(values[oid]) for oid in requested), "")
        with patch("app.printer.snmp.subprocess.run", side_effect=respond):
            with self.assertRaises(PrinterError):
                printer.read_billing()

    def test_baseline_and_zero_difference(self):
        start = self.baseline()
        self.assertEqual(start.sheets, 350189)
        self.assertEqual(start.copying.bw_duplex, 17793)
        self.assertFalse(sheet_summary(start, start)["requires_review"])

    def test_simplex_and_duplex_exact(self):
        self.assertEqual(allocation(15, 5, 0).allocate(),
                         dict(a4_simplex=10, a4_duplex=5, a3_simplex=0, a3_duplex=0))
        self.assertEqual(allocation(4, 4, 2).allocate(),
                         dict(a4_simplex=0, a4_duplex=2, a3_simplex=0, a3_duplex=2))

    def test_ambiguous_allocation(self):
        result = allocation(10, 4, 3)
        self.assertFalse(result.exact)
        self.assertEqual((result.large_duplex_min, result.large_duplex_max), (0, 3))
        with self.assertRaises(PrinterError):
            result.allocate()
        self.assertEqual(result.allocate(2),
                         dict(a4_simplex=5, a4_duplex=2, a3_simplex=1, a3_duplex=2))
        with self.assertRaises(PrinterError):
            result.allocate(4)

    def test_invalid_subsets(self):
        for args in ((2, 3, 0), (2, 0, 3), (-1, 0, 0)):
            with self.assertRaises(PrinterError):
                allocation(*args)

    def test_a4_bw_mixed_sides(self):
        start = self.baseline()
        end = replace(start, sheets=start.sheets+15, duplex=start.duplex+5,
            impressions=replace(start.impressions, total=start.impressions.total+20,
                bw=start.impressions.bw+20, a4_equivalent=start.impressions.a4_equivalent+20),
            printing=replace(start.printing, bw_impressions=start.printing.bw_impressions+20,
                bw_sheets=start.printing.bw_sheets+15, bw_duplex=start.printing.bw_duplex+5,
                sheets=start.printing.sheets+15, duplex=start.printing.duplex+5))
        summary = sheet_summary(start, end)
        self.assertFalse(summary["requires_review"])
        self.assertEqual(summary["groups"]["printing_bw"]["allocation"]["a4_simplex"], 10)
        self.assertEqual(summary["groups"]["printing_bw"]["allocation"]["a4_duplex"], 5)

    def test_unreconciled_color_requires_review(self):
        start = self.baseline()
        end = replace(start, sheets=start.sheets+1, duplex=start.duplex+1,
            impressions=replace(start.impressions, total=start.impressions.total+2,
                bw=start.impressions.bw+1, color=start.impressions.color+1,
                a4_equivalent=start.impressions.a4_equivalent+2),
            printing=replace(start.printing, bw_impressions=start.printing.bw_impressions+1,
                color_impressions=start.printing.color_impressions+1,
                color_sheets=start.printing.color_sheets+1,
                color_duplex=start.printing.color_duplex+1,
                sheets=start.printing.sheets+1, duplex=start.printing.duplex+1))
        self.assertTrue(sheet_summary(start, end)["requires_review"])

    def test_counter_regression(self):
        start = self.baseline()
        with self.assertRaises(PrinterError):
            sheet_summary(start, replace(start, sheets=start.sheets-1))


if __name__ == "__main__":
    unittest.main(verbosity=2)
