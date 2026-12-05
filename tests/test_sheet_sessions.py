import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from dataclasses import replace

from app.printer.backend import MockPrinter
from app.printer.snmp import PrinterError
from app.sessions import SessionEngine, SessionConflict


class SheetSessionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "sessions.db"
        self.printer = MockPrinter()
        self.engine = SessionEngine(self.path, self.printer, "mock-test", sheet_aware=True)

    def test_duplex_print_and_copy(self):
        sid = self.engine.start()["id"]
        self.printer.advance_sheets(a4_bw=10, a4_bw_duplex=5)
        self.printer.advance_sheets(a3_color_duplex=2, service="copying")
        row = self.engine.stop(sid)
        summary = row["sheet_summary"]
        self.assertEqual(row["quantities"], dict(a4_bw=20,a4_color=0,a3_bw=0,a3_color=4))
        self.assertEqual((summary["sheets"], summary["duplex"]), (17,7))
        self.assertFalse(summary["requires_review"])
        self.assertEqual(summary["groups"]["printing_bw"]["allocation"],
                         dict(a4_simplex=10,a4_duplex=5,a3_simplex=0,a3_duplex=0))
        self.assertEqual(summary["groups"]["copying_color"]["allocation"]["a3_duplex"], 2)

    def test_persistence_and_frozen_review(self):
        sid = self.engine.start()["id"]
        self.printer.advance_sheets(a4_bw_duplex=3)
        row = self.engine.observe(sid)
        reopened = SessionEngine(self.path, self.printer, "mock-test", sheet_aware=True)
        self.assertEqual(reopened.current(), row)
        frozen = reopened.stop(sid)
        self.printer.advance_sheets(a4_bw=99)
        self.assertEqual(reopened.current(), frozen)

    def test_ambiguity_persisted(self):
        sid = self.engine.start()["id"]
        self.printer.advance_sheets(a4_bw=3, a3_bw=2, a4_bw_duplex=2)
        row = self.engine.stop(sid)
        summary = row["sheet_summary"]
        self.assertTrue(summary["requires_review"])
        self.assertIsNone(summary["groups"]["printing_bw"]["allocation"])
        self.assertTrue(SessionEngine(
            self.path,self.printer,"mock-test",sheet_aware=True
        ).current()["sheet_summary"]["requires_review"])

    def test_source_and_format_guard(self):
        sid = self.engine.start()["id"]
        legacy = SessionEngine(self.path, self.printer, "mock-test")
        with self.assertRaises(SessionConflict):
            legacy.stop(sid)
        other = SessionEngine(self.path, MockPrinter(), "new-source", sheet_aware=True)
        with self.assertRaises(SessionConflict):
            other.stop(sid)
        self.assertEqual(self.engine.current()["state"], "active")

    def test_sheet_counter_regression(self):
        sid = self.engine.start()["id"]
        self.printer.advance_sheets(a4_bw_duplex=3)
        row = self.engine.observe(sid)
        snapshot = self.printer.read_billing()
        with patch.object(self.printer, "read_billing", return_value=replace(
            snapshot, sheets=snapshot.sheets-1
        )):
            with self.assertRaises(PrinterError):
                self.engine.stop(sid)
        self.assertEqual(self.engine.current(), row)

    def test_offline_stop(self):
        row = self.engine.start()
        self.printer.set_online(False)
        with self.assertRaises(PrinterError):
            self.engine.stop(row["id"])
        self.assertEqual(self.engine.current(), row)
        self.printer.set_online(True)
        self.assertEqual(self.engine.stop(row["id"])["state"], "review")

    def test_legacy_advance_updates_sheet_counters(self):
        start = self.printer.read_billing()
        self.printer.advance(a4_bw=3, a3_color=2)
        end = self.printer.read_billing()
        self.assertEqual(end.sheets-start.sheets, 5)
        self.assertEqual(end.duplex, start.duplex)
        self.assertEqual(end.printing.color_large-start.printing.color_large, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
