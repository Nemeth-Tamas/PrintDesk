"""Live-mode guards exercised against synthetic counters; never prints."""
import tempfile
from dataclasses import replace
import unittest
from pathlib import Path
from unittest.mock import patch

from app.printer.backend import MockPrinter
from app.pricing import PricingError, KEYS
from app.printer.snmp import PrinterError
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

    def test_large_job_transient_lag_and_transport_recovery(self):
        sid = self.live.start()["id"]
        self.printer.advance_sheets(a4_bw_duplex=86)
        good = self.live.observe(sid)
        snap = self.printer.read_billing()
        lagged = replace(snap, impressions=replace(snap.impressions,
            total=snap.impressions.total+1, bw=snap.impressions.bw+1,
            a4_equivalent=snap.impressions.a4_equivalent+1))
        with patch.object(self.printer,"read_billing",return_value=lagged):
            with self.assertRaises(PrinterError):
                self.live.observe(sid)
        self.assertEqual(self.live.current(),good)
        self.printer.set_online(False)
        with self.assertRaises(PrinterError):
            self.live.observe(sid)
        self.assertEqual(self.live.current(),good)
        self.printer.set_online(True)
        self.printer.advance_sheets(a4_bw_duplex=8)
        row = self.live.stop_stable(sid)
        self.assertEqual(row["sheet_summary"]["sheets"],94)
        self.assertEqual(row["sheet_summary"]["impression_delta"]["total"],188)
        self.assertEqual(self.live.preview(sid)["total"],4700)

    def test_automatic_quote_and_expected_total(self):
        sid = self.live.start()["id"]
        self.printer.advance_sheets(a4_bw_duplex=1)
        self.live.stop_stable(sid)
        q = self.live.preview(sid)
        self.assertEqual(q["total"],60)
        with self.assertRaises(SessionConflict):
            self.live.complete(sid)
        self.assertEqual(self.live.complete(sid,
                         expected_total=60)["checkout"]["total"],60)

    def test_odd_color_classification_follows_meter(self):
        sid = self.live.start()["id"]
        self.printer.advance_sheets(a4_color=1,a4_color_duplex=1)
        self.live.stop_stable(sid)
        q = self.live.preview(sid,rates={"a4_color_duplex":600})
        self.assertEqual(q["quantities"]["a4_color_simplex"],1)
        self.assertEqual(q["quantities"]["a4_color_duplex"],1)
        self.assertEqual(q["total"],1100)
        self.assertEqual(q["color_classification_policy"],"printer_counters")

    def test_unverified_a3_requires_reason(self):
        sid = self.live.start()["id"]
        self.printer.advance_sheets(a3_bw=1)
        self.live.stop_stable(sid)
        with self.assertRaises(PricingError):
            self.live.preview(sid,)
        self.assertEqual(self.live.preview(sid,
            reason="A3 checked physically")["total"],70)

    def test_color_copy_requires_reason(self):
        sid = self.live.start()["id"]
        self.printer.advance_sheets(a4_color=1,service="copying")
        self.live.stop_stable(sid)
        with self.assertRaises(PricingError):
            self.live.preview(sid,)
        self.assertEqual(self.live.preview(sid,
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
        self.assertEqual(restarted.preview(sid,)["total"],50)

    def test_service_offline(self):
        self.printer.set_online(False)
        sid = self.live.start_service()["id"]
        self.assertEqual(self.live.complete(sid,items=[dict(kind="scan",quantity=1)],
                         expected_total=0)["checkout"]["total"],0)


if __name__=="__main__":
    unittest.main(verbosity=2)
