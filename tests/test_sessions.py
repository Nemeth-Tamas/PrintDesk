import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from app.printer.backend import MockPrinter
from app.printer.snmp import PrinterError
from app.sessions import SessionEngine, SessionConflict


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "sessions.db"
        self.printer = MockPrinter()
        self.engine = SessionEngine(self.path, self.printer, "mock-test")

    def test_idle_and_start(self):
        self.assertIsNone(self.engine.current())
        row = self.engine.start()
        self.assertEqual(row["state"], "active")
        self.assertEqual(row["start_snapshot"]["total"], 425065)
        self.assertEqual(sum(row["quantities"].values()), 0)

    def test_mixed_session_and_frozen_review(self):
        sid = self.engine.start()["id"]
        self.printer.advance(a4_bw=12, a4_color=3, a3_bw=2, a3_color=1)
        expected = dict(a4_bw=12, a4_color=3, a3_bw=2, a3_color=1)
        self.assertEqual(self.engine.observe(sid)["quantities"], expected)
        review = self.engine.stop(sid)
        self.assertEqual(review["state"], "review")
        self.assertEqual(review["quantities"], expected)
        self.printer.advance(a4_bw=9)
        self.assertEqual(self.engine.current(), review)
        with self.assertRaises(SessionConflict):
            self.engine.start()

    def test_reopen_database(self):
        sid = self.engine.start()["id"]
        self.printer.advance(a4_bw=4)
        other = SessionEngine(self.path, self.printer, "mock-test")
        self.assertEqual(other.current()["id"], sid)
        self.assertEqual(other.stop(sid)["quantities"]["a4_bw"], 4)

    def test_wrong_source_and_stale_id(self):
        sid = self.engine.start()["id"]
        other = SessionEngine(self.path, MockPrinter(), "new-instance")
        with self.assertRaises(SessionConflict):
            other.stop(sid)
        with self.assertRaises(SessionConflict):
            self.engine.stop("wrong-id")
        self.assertEqual(self.engine.current()["state"], "active")

    def test_cancel_and_restart(self):
        sid = self.engine.start()["id"]
        self.assertEqual(self.engine.cancel(sid)["state"], "cancelled")
        self.assertIsNone(self.engine.current())
        self.assertNotEqual(self.engine.start()["id"], sid)
        with self.assertRaises(SessionConflict):
            self.engine.cancel(sid)

    def test_offline_start(self):
        self.printer.set_online(False)
        with self.assertRaises(PrinterError):
            self.engine.start()
        self.assertIsNone(self.engine.current())

    def test_offline_stop_preserves_session(self):
        row = self.engine.start()
        self.printer.set_online(False)
        with self.assertRaises(PrinterError):
            self.engine.stop(row["id"])
        self.assertEqual(self.engine.current(), row)
        self.printer.set_online(True)
        self.assertEqual(self.engine.stop(row["id"])["state"], "review")

    def test_counter_regression(self):
        sid = self.engine.start()["id"]
        self.printer.advance(a4_bw=5)
        row = self.engine.observe(sid)
        with patch.object(self.printer, "read", return_value=MockPrinter().read()):
            with self.assertRaises(PrinterError):
                self.engine.stop(sid)
        self.assertEqual(self.engine.current(), row)

    def test_concurrent_start(self):
        def start(_):
            try:
                return self.engine.start()["id"]
            except SessionConflict:
                return None
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(start, range(8)))
        self.assertEqual(sum(r is not None for r in results), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
