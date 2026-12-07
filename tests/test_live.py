"""Live-mode guards exercised against synthetic counters; never prints."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.printer.backend import MockPrinter
from app.pricing import PricingError, KEYS
from app.sessions import SessionEngine, SessionConflict


class LiveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/"db"
        self.printer = MockPrinter()
        self.live = SessionEngine(self.path,self.printer,"live:test",sheet_aware=True)
        self.mock = SessionEngine(self.path,self.printer,"mock:test",sheet_aware=True)
        p = patch("app.sessions.time.sleep")
        p.start()
        self.addCleanup(p.stop)

    def test_confirm_and_expected_total(self):
        sid = self.live.start()["id"]
        self.printer.advance_sheets(a4_bw_duplex=1)
        self.live.stop_stable(sid)
        with self.assertRaises(PricingError):
            self.live.preview(sid)
        q = self.live.preview(sid,classification_confirmed=True)
        self.assertEqual(q["total"],60)
        with self.assertRaises(SessionConflict):
            self.live.complete(sid,classification_confirmed=True)
        self.assertEqual(self.live.complete(sid,classification_confirmed=True,
                         expected_total=60)["checkout"]["total"],60)

    def test_odd_color_classification_manual_correction(self):
        sid = self.live.start()["id"]
        self.printer.advance_sheets(a4_color=1,a4_color_duplex=1)
        self.live.stop_stable(sid)
        q = dict.fromkeys(KEYS,0)
        q["a4_bw_simplex"], q["a4_bw_duplex"] = 1,1
        self.assertEqual(self.live.preview(sid,classification_confirmed=True,
            quantities=q,reason="Actually monochrome")["total"],110)

    def test_unverified_a3_requires_reason(self):
        sid = self.live.start()["id"]
        self.printer.advance_sheets(a3_bw=1)
        self.live.stop_stable(sid)
        with self.assertRaises(PricingError):
            self.live.preview(sid,classification_confirmed=True)
        self.assertEqual(self.live.preview(sid,classification_confirmed=True,
            reason="A3 checked physically")["total"],70)

    def test_color_copy_requires_reason(self):
        sid = self.live.start()["id"]
        self.printer.advance_sheets(a4_color=1,service="copying")
        self.live.stop_stable(sid)
        with self.assertRaises(PricingError):
            self.live.preview(sid,classification_confirmed=True)
        self.assertEqual(self.live.preview(sid,classification_confirmed=True,
            reason="Color copy checked")["total"],500)

    def test_separate_history_and_revenue(self):
        sid = self.mock.start_service()["id"]
        item = [dict(kind="scan",quantity=1,rate=100)]
        self.mock.complete(sid,items=item)
        live_id = self.live.start_service()["id"]
        self.live.complete(live_id,items=item,expected_total=100)
        self.assertEqual([r["id"] for r in self.live.completed()],[live_id])
        self.assertEqual([r["id"] for r in self.mock.completed()],[sid])
        self.assertIsNone(self.live.completed_by_id(sid))
        self.assertEqual(self.live.statistics()["revenue"],100)
        self.assertEqual(self.mock.statistics()["revenue"],100)
        with self.assertRaises(SessionConflict):
            self.live.void_checkout(sid,"wrong mode")

    def test_cross_mode_review_blocked(self):
        sid = self.mock.start_service()["id"]
        with self.assertRaises(SessionConflict):
            self.live.complete(sid,items=[dict(kind="scan",quantity=1,rate=100)],
                               expected_total=100)
        self.mock.cancel(sid)

    def test_restart_blocks_active_not_frozen_review(self):
        sid = self.live.start()["id"]
        restarted = SessionEngine(self.path,self.printer,"live:restart",sheet_aware=True)
        with self.assertRaises(SessionConflict):
            restarted.observe(sid)
        self.printer.advance_sheets(a4_bw=1)
        self.live.stop_stable(sid)
        self.assertEqual(restarted.preview(sid,classification_confirmed=True)["total"],50)

    def test_service_offline(self):
        self.printer.set_online(False)
        sid = self.live.start_service()["id"]
        self.assertEqual(self.live.complete(sid,items=[dict(kind="scan",quantity=1)],
                         expected_total=0)["checkout"]["total"],0)


if __name__=="__main__":
    unittest.main(verbosity=2)
