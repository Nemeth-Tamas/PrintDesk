import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.pricing import PricingError, validate_tiers
from app.printer.backend import MockPrinter
from app.sessions import SessionEngine, SessionConflict


class VolumeStatisticsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "db"
        self.printer = MockPrinter()
        self.engine = self.reopen()

    def reopen(self):
        return SessionEngine(self.path, self.printer, "mock:test", sheet_aware=True)

    def test_live_estimate_counts_sheets_not_sides(self):
        self.engine.set_tiers([{"min_sheets": 10, "percent": 5}])
        sid = self.engine.start()["id"]
        self.printer.advance_sheets(a4_bw_duplex=5)
        self.engine.observe(sid)
        self.assertEqual(self.engine.estimate(sid)["quote"]["total"], 300)
        self.printer.advance_sheets(a4_bw_duplex=5)
        self.engine.observe(sid)
        quote = self.engine.estimate(sid)["quote"]
        self.assertEqual(quote["total"], 570)
        self.assertEqual(quote["discount_type"], "volume")
        self.assertEqual(self.engine.stop(sid)["state"], "review")
        self.assertEqual(self.engine.preview(sid)["total"], 570)

    def test_best_discount_and_persistence(self):
        tiers = [{"min_sheets": 10, "percent": 5}, {"min_sheets": 20, "percent": 20}]
        self.engine.set_tiers(tiers)
        self.assertEqual(self.reopen().tiers(), tiers)
        sid = self.engine.start()["id"]
        self.printer.advance_sheets(a4_bw=20)
        self.engine.stop(sid)
        c = self.engine.complete(sid, student=True)["checkout"]
        self.assertEqual(c["total"], 800)
        self.assertEqual(c["discount_type"], "volume")
        self.engine.set_tiers([])
        self.assertEqual(self.engine.completed_by_id(sid)["checkout"], c)

    def test_student_wins(self):
        self.engine.set_tiers([{"min_sheets": 10, "percent": 5}])
        sid = self.engine.start()["id"]
        self.printer.advance_sheets(a4_bw=10)
        self.engine.stop(sid)
        c = self.engine.preview(sid, student=True)
        self.assertEqual(c["total"], 425)
        self.assertEqual(c["discount_type"], "student")

    def test_invalid_tiers_atomic(self):
        for tiers in ([{"min_sheets": 0, "percent": 5}],
                      [{"min_sheets": 1, "percent": 101}],
                      [{"min_sheets": 1, "percent": True}],
                      [{"min_sheets": 2, "percent": 5}, {"min_sheets": 2, "percent": 10}],
                      [{"min_sheets": 2, "percent": 10}, {"min_sheets": 3, "percent": 5}]):
            with self.assertRaises(PricingError):
                self.engine.set_tiers(tiers)
            self.assertEqual(self.engine.tiers(), [])

    def test_quote_change_blocks_checkout(self):
        sid = self.engine.start()["id"]
        self.printer.advance_sheets(a4_bw=10)
        self.engine.stop(sid)
        self.assertEqual(self.engine.preview(sid)["total"], 500)
        self.engine.set_tiers([{"min_sheets": 10, "percent": 10}])
        with self.assertRaises(SessionConflict):
            self.engine.complete(sid, expected_total=500)
        self.assertEqual(self.engine.current()["state"], "review")
        self.assertEqual(self.engine.complete(sid, expected_total=450)["checkout"]["total"], 450)

    def test_estimate_ambiguous_or_missing_rate(self):
        sid = self.engine.start()["id"]
        self.printer.advance_sheets(a4_color_duplex=1)
        self.engine.observe(sid)
        self.assertIsNone(self.engine.estimate(sid)["quote"])

    def test_statistics_raw_paper_vs_billed_and_local_date(self):
        sid = self.engine.start()["id"]
        self.printer.advance_sheets(a4_bw=10, a3_bw=2)
        self.engine.stop(sid)
        q = self.engine.preview(sid)["quantities"]
        q["a4_bw_simplex"] = 9
        with patch("app.sessions.now", return_value="2026-12-05T23:30:00+00:00"):
            self.engine.complete(sid, quantities=q, reason="Misprint")
        sid2 = self.engine.start()["id"]
        self.printer.advance_sheets(a4_bw=4)
        self.engine.observe(sid2)
        self.engine.cancel(sid2)
        stats = self.engine.statistics("2026-12-06")
        self.assertEqual(stats["transactions"], 1)
        self.assertEqual(stats["physical_sheets"], 12)
        self.assertEqual(stats["billed_sheets"], 11)
        self.assertEqual(stats["a4_sheets"], 10)
        self.assertEqual(stats["a3_sheets"], 2)
        self.assertEqual(stats["revenue"], 590)
        self.assertEqual(self.engine.statistics("2026-12-05")["transactions"], 0)
        self.assertEqual(self.engine.statistics()["physical_sheets"], 12)


if __name__ == "__main__":
    unittest.main(verbosity=2)
