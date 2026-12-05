import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from app.printer.backend import MockPrinter
from app.printer.meter import PhysicalMeter, consumption
from app.printer.snmp import PrinterError


class MeterTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "db"
        self.printer = MockPrinter()
        self.meter = self.reopen()

    def reopen(self, source="xerox:test"):
        return PhysicalMeter(self.path, source, interval=60)

    def snapshot(self, stamp):
        s = self.printer.read_billing()
        return replace(s, impressions=replace(s.impressions, timestamp=stamp))

    def test_baseline_not_lifetime_usage(self):
        stamp = "2026-12-05T12:00:00+00:00"
        self.meter.record(self.snapshot(stamp))
        r = self.meter.report()
        self.assertEqual(r["sheets"], 0)
        self.assertEqual(r["state"]["first_seen"], stamp)
        self.assertEqual(r["state"]["last_success"], stamp)

    def test_persistent_mixed_output(self):
        self.meter.record(self.snapshot("2026-12-05T12:00:00+00:00"))
        self.printer.advance_sheets(a4_bw=3, a4_bw_duplex=2, a3_color_duplex=1)
        self.printer.advance_sheets(a3_bw=2, service="copying")
        self.reopen().record(self.snapshot("2026-12-05T12:01:00+00:00"))
        r = self.reopen().report("2026-12-05")
        self.assertEqual((r["sheets"], r["duplex"], r["impressions"]), (8,3,11))
        self.assertEqual((r["a4_sheets"], r["a3_sheets"], r["unclassified_sheets"]), (5,3,0))
        self.assertEqual(r["bw"]+r["color"],r["impressions"])

    def test_cross_midnight_is_not_assigned(self):
        self.meter.record(self.snapshot("2026-12-05T22:59:30+00:00"))
        self.printer.advance_sheets(a4_bw=7)
        self.meter.record(self.snapshot("2026-12-05T23:00:30+00:00"))
        self.assertEqual(self.meter.report()["sheets"],7)
        self.assertEqual(self.meter.report()["cross_day_sheets"],7)
        for day in ("2026-12-05","2026-12-06"):
            self.assertEqual(self.meter.report(day)["sheets"],0)

    def test_offline_gap_catches_up(self):
        self.meter.record(self.snapshot("2026-12-05T12:00:00+00:00"))
        self.meter.fail("offline")
        self.assertEqual(self.meter.report()["state"]["error"],"offline")
        self.printer.advance_sheets(a4_bw=12)
        self.reopen().record(self.snapshot("2026-12-05T12:10:00+00:00"))
        r = self.meter.report()
        self.assertEqual(r["sheets"],12)
        self.assertEqual(r["gaps"],1)
        self.assertIsNone(r["state"]["error"])

    def test_reset_and_recovery(self):
        self.meter.record(self.snapshot("2026-12-05T12:00:00+00:00"))
        self.printer.advance_sheets(a4_bw=10)
        self.meter.record(self.snapshot("2026-12-05T12:01:00+00:00"))
        self.printer = MockPrinter()
        self.meter.record(self.snapshot("2026-12-05T12:02:00+00:00"))
        self.printer.advance_sheets(a4_bw=2)
        self.meter.record(self.snapshot("2026-12-05T12:03:00+00:00"))
        r = self.meter.report()
        self.assertEqual(r["state"]["resets"],1)
        self.assertEqual(r["sheets"],12)

    def test_transient_inconsistency_retains_baseline(self):
        start = self.snapshot("2026-12-05T12:00:00+00:00")
        self.meter.record(start)
        self.printer.advance_sheets(a4_bw=4)
        settled = self.snapshot("2026-12-05T12:01:00+00:00")
        with self.assertRaises(PrinterError):
            self.meter.record(replace(settled,sheets=start.sheets))
        self.assertEqual(self.meter.report()["state"]["last_success"],start.impressions.timestamp)
        self.meter.record(settled)
        self.assertEqual(self.meter.report()["sheets"],4)

    def test_duplicate_and_out_of_order(self):
        s = self.snapshot("2026-12-05T12:00:00+00:00")
        self.meter.record(s)
        self.printer.advance_sheets(a4_bw=1)
        end = self.snapshot("2026-12-05T12:01:00+00:00")
        self.meter.record(end)
        self.meter.record(end)
        self.meter.record(s)
        self.assertEqual(self.meter.report()["sheets"],1)
        self.assertEqual(self.meter.report()["state"]["resets"],0)

    def test_other_source_isolated(self):
        self.meter.record(self.snapshot("2026-12-05T12:00:00+00:00"))
        self.printer.advance_sheets(a4_bw=1)
        self.meter.record(self.snapshot("2026-12-05T12:01:00+00:00"))
        other = self.reopen("other")
        other.record(self.snapshot("2026-12-05T12:02:00+00:00"))
        self.assertEqual(other.report()["sheets"],0)
        self.assertEqual(self.meter.report()["sheets"],1)

    def test_ambiguous_size_duplex_preserves_size_totals(self):
        start = self.snapshot("2026-12-05T12:00:00+00:00")
        self.printer.advance_sheets(a4_bw=3, a4_bw_duplex=2, a3_bw=2)
        end = self.snapshot("2026-12-05T12:01:00+00:00")
        r = consumption(start,end)
        self.assertEqual((r["a4_sheets"],r["a3_sheets"]),(5,2))

    def test_sample_failure_does_not_invent_baseline(self):
        with patch("app.printer.meter.SNMPPrinter.from_env",side_effect=PrinterError("offline")):
            self.meter.sample()
        r = self.meter.report()
        self.assertIsNone(r["state"]["last_success"])
        self.assertEqual(r["state"]["error"],"offline")
        self.assertEqual(r["sheets"],0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
