import tempfile
import unittest
from pathlib import Path

from app.pricing import KEYS, DEFAULT_RATES, PricingError, quote
from app.printer.backend import MockPrinter
from app.sessions import SessionEngine, SessionConflict


class PricingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "sessions.db"
        self.printer = MockPrinter()
        self.engine = SessionEngine(self.path, self.printer, "test", sheet_aware=True)
        self.engine.set_tiers([])  # isolate baseline tariff tests from volume policy
        self.sid = self.engine.start()["id"]

    def review(self):
        self.printer.advance_sheets(a4_bw=10, a4_bw_duplex=5, a4_color=3)
        self.printer.advance_sheets(a3_bw=2, service="copying")
        return self.engine.stop(self.sid)

    def test_default_quote(self):
        self.review()
        result = self.engine.preview(self.sid)
        self.assertEqual(result["subtotal"], 2440)
        self.assertEqual(result["total"], 2440)
        self.assertEqual(result["quantities"]["a4_bw_duplex"], 5)
        self.assertFalse(result["manual"])

    def test_student_discount(self):
        self.review()
        result = self.engine.preview(self.sid, student=True)
        self.assertEqual(result["total"], 2074)
        self.assertEqual(result["discount_amount"], 366)

    def test_half_up_rounding(self):
        self.review()
        quantities = dict.fromkeys(KEYS, 0)
        quantities["a4_bw_simplex"] = 1
        self.assertEqual(self.engine.preview(self.sid, quantities=quantities,
                            reason="test", student=True)["total"], 43)

    def test_correction_requires_reason(self):
        self.review()
        q = self.engine.preview(self.sid)["quantities"]
        q["a4_bw_simplex"] -= 1
        with self.assertRaises(PricingError):
            self.engine.preview(self.sid, quantities=q)
        result = self.engine.preview(self.sid, quantities=q, reason="Misprint")
        self.assertTrue(result["manual"])
        self.assertEqual(result["total"], 2390)
        self.assertEqual(result["detected_quantities"]["a4_bw_simplex"], 10)

    def test_missing_duplex_rate(self):
        self.printer.advance_sheets(a4_color_duplex=2)
        self.engine.stop(self.sid)
        with self.assertRaises(PricingError):
            self.engine.preview(self.sid)
        result = self.engine.preview(self.sid, rates={"a4_color_duplex": 900})
        self.assertEqual(result["total"], 1800)

    def test_ambiguity_requires_manual_quantities(self):
        self.printer.advance_sheets(a4_bw=3, a3_bw=2, a4_bw_duplex=2)
        self.engine.stop(self.sid)
        with self.assertRaises(PricingError):
            self.engine.preview(self.sid)
        quantities = dict.fromkeys(KEYS, 0)
        quantities.update(a4_bw_simplex=3, a3_bw_simplex=2, a4_bw_duplex=2)
        result = self.engine.preview(self.sid, quantities=quantities, reason="Checked sheets")
        self.assertIsNone(result["detected_quantities"])
        self.assertEqual(result["total"], 410)

    def test_invalid_inputs(self):
        self.review()
        for rates in ({"invalid": 5}, {"a4_bw_simplex": -1},
                      {"a4_bw_simplex": True}, {"a4_bw_simplex": 1.5}):
            with self.assertRaises(PricingError):
                self.engine.preview(self.sid, rates=rates)

    def test_complete_and_persist(self):
        self.review()
        result = self.engine.complete(self.sid, student=True)
        self.assertEqual(result["state"], "completed")
        self.assertEqual(result["checkout"]["total"], 2074)
        self.assertIsNone(self.engine.current())
        with self.assertRaises(SessionConflict):
            self.engine.complete(self.sid)
        reopened = SessionEngine(self.path, self.printer, "test", sheet_aware=True)
        with reopened._transaction() as db:
            row = reopened._view(db.execute("SELECT * FROM sessions WHERE id=?",
                                             (self.sid,)).fetchone())
        self.assertEqual(row, result)
        self.assertEqual(reopened.start()["state"], "active")

    def test_invalid_checkout_preserves_review(self):
        self.printer.advance_sheets(a3_color_duplex=1)
        self.engine.stop(self.sid)
        before = self.engine.current()
        with self.assertRaises(PricingError):
            self.engine.complete(self.sid)
        self.assertEqual(self.engine.current(), before)

    def test_no_checkout_while_active(self):
        with self.assertRaises(SessionConflict):
            self.engine.complete(self.sid)


if __name__ == "__main__":
    unittest.main(verbosity=2)
