import tempfile
import unittest
from pathlib import Path

from app.pricing import PricingError
from app.printer.backend import MockPrinter
from app.sessions import SessionEngine


class SettingsHistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "db"
        self.printer = MockPrinter()
        self.engine = self.reopen()

    def reopen(self):
        return SessionEngine(self.path, self.printer, "mock:test", sheet_aware=True)

    def checkout(self, quantity=1, **options):
        sid = self.engine.start()["id"]
        self.printer.advance_sheets(a4_bw=quantity)
        self.engine.stop(sid)
        return self.engine.complete(sid, **options)

    def test_persistent_rates(self):
        self.engine.set_rates({"a4_bw_simplex": 55, "a4_color_duplex": 900})
        self.assertEqual(self.reopen().rates()["a4_bw_simplex"], 55)
        self.assertEqual(self.reopen().rates()["a4_color_duplex"], 900)
        self.assertEqual(self.checkout(2)["checkout"]["total"], 110)

    def test_invalid_rate_atomic(self):
        before = self.engine.rates()
        for patch in ({"a4_bw_simplex": -1}, {"unknown": 10}, {"a4_bw_simplex": True}):
            with self.assertRaises(PricingError):
                self.engine.set_rates(patch)
            self.assertEqual(self.engine.rates(), before)

    def test_history_preserves_original_price(self):
        old = self.checkout(2)
        self.engine.set_rates({"a4_bw_simplex": 75})
        new = self.checkout(2)
        self.assertEqual(old["checkout"]["total"], 100)
        self.assertEqual(new["checkout"]["total"], 150)
        other = self.reopen()
        self.assertEqual(other.completed_by_id(old["id"]), old)
        self.assertEqual(other.completed(1)[0]["id"], new["id"])
        self.assertEqual(other.completed(1, 1)[0]["id"], old["id"])

    def test_exclude_cancelled_and_unfinished(self):
        sid = self.engine.start()["id"]
        self.engine.cancel(sid)
        active = self.engine.start()["id"]
        self.assertEqual(self.engine.completed(), [])
        self.assertIsNone(self.engine.completed_by_id(sid))
        self.assertIsNone(self.engine.completed_by_id(active))

    def test_explicit_session_override(self):
        self.engine.set_rates({"a4_bw_simplex": 75})
        row = self.checkout(2, rates={"a4_bw_simplex": 60})
        self.assertEqual(row["checkout"]["total"], 120)
        self.assertEqual(self.engine.rates()["a4_bw_simplex"], 75)


if __name__ == "__main__":
    unittest.main(verbosity=2)
