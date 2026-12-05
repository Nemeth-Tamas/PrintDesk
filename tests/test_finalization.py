import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.printer.backend import MockPrinter
from app.printer.snmp import PrinterError
from app.sessions import SessionEngine, SessionConflict


class FinalizationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.printer = MockPrinter()
        self.engine = SessionEngine(Path(tmp.name) / "db", self.printer,
                                    "test", sheet_aware=True)
        self.sid = self.engine.start()["id"]

    def test_stable_stop(self):
        self.printer.advance_sheets(a4_bw_duplex=5)
        row = self.engine.stop_stable(self.sid, settle_seconds=0)
        self.assertEqual(row["state"], "review")
        self.assertEqual(row["sheet_summary"]["duplex"], 5)

    def test_changing_counters_keep_active(self):
        before = self.engine.current()
        with patch("app.sessions.time.sleep",
                   side_effect=lambda _: self.printer.advance_sheets(a4_bw=1)):
            with self.assertRaises(SessionConflict):
                self.engine.stop_stable(self.sid)
        self.assertEqual(self.engine.current(), before)
        self.assertEqual(self.engine.stop_stable(self.sid, settle_seconds=0)
                         ["sheet_summary"]["sheets"], 1)

    def test_second_read_failure_keeps_active(self):
        before = self.engine.current()
        with patch("app.sessions.time.sleep",
                   side_effect=lambda _: self.printer.set_online(False)):
            with self.assertRaises(PrinterError):
                self.engine.stop_stable(self.sid)
        self.assertEqual(self.engine.current(), before)

    def test_invalid_interval(self):
        with self.assertRaises(ValueError):
            self.engine.stop_stable(self.sid, settle_seconds=-1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
