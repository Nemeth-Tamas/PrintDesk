import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.pricing import PricingError
from app.printer.backend import MockPrinter
from app.printer.health import SUPPLY, ALERT, parse_walk, supply_rows, hardware_health, alert_rows
from app.printer.snmp import PrinterError
from app.sessions import SessionEngine, SessionConflict


class ShopTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "db"
        self.printer = MockPrinter()
        self.engine = self.reopen()

    def reopen(self):
        return SessionEngine(self.path, self.printer, "mock:test", sheet_aware=True)

    def test_service_only_offline_and_no_paper(self):
        self.printer.set_online(False)
        sid = self.engine.start_service()["id"]
        self.assertEqual(self.engine.current()["kind"], "service")
        with self.assertRaises(PricingError):
            self.engine.preview(sid)
        c = self.engine.complete(sid, items=[dict(kind="scan", quantity=3, rate=100)])["checkout"]
        self.assertEqual(c["total"], 300)
        self.assertIsNone(c["customer"])
        stats = self.engine.statistics()
        self.assertEqual(stats["service_revenue"], 300)
        self.assertEqual(stats["physical_sheets"], 0)
        self.assertEqual(stats["missing_measurements"], 0)

    def test_scanning_free_default_and_override(self):
        sid = self.engine.start_service()["id"]
        self.assertEqual(self.engine.preview(sid,items=[dict(kind="scan",quantity=2)])["total"],0)
        self.assertEqual(self.engine.preview(sid,items=[dict(kind="scan",quantity=2,rate=100)])["total"],200)

    def test_service_catalog_persistence_and_mixed_checkout(self):
        self.engine.set_catalog({"scan": 100, "binding": 500})
        self.assertEqual(self.reopen().catalog()["scan"]["rate"], 100)
        sid = self.engine.start()["id"]
        self.printer.advance_sheets(a4_bw=2)
        self.engine.stop(sid)
        items = [dict(kind="scan", quantity=2), dict(kind="custom", name="Egyedi", quantity=1, rate=80)]
        c = self.engine.complete(sid, items=items, student=True)["checkout"]
        self.assertEqual(c["total"], 365)
        self.assertEqual(c["discount_amount"], 15)
        self.assertEqual(c["service_subtotal"], 280)
        self.engine.set_catalog({"scan": 250})
        self.assertEqual(self.reopen().completed_by_id(sid)["checkout"], c)

    def test_invalid_service_does_not_finish(self):
        sid = self.engine.start_service()["id"]
        for item in (dict(kind="binding",quantity=1), dict(kind="custom",name="",quantity=1,rate=10),
                     dict(kind="scan",quantity=0,rate=10), dict(kind="scan",quantity=1,rate=-1)):
            with self.assertRaises(PricingError):
                self.engine.complete(sid, items=[item])
            self.assertEqual(self.engine.current()["state"], "review")

    def test_single_open_session(self):
        sid = self.engine.start_service()["id"]
        with self.assertRaises(SessionConflict):
            self.engine.start()
        self.engine.cancel(sid)
        self.assertEqual(self.engine.start()["state"], "active")

    def test_optional_customer_snapshot_and_archive(self):
        customer = self.engine.save_customer("TEST ügyfél", {"a4_bw": 20})
        sid = self.engine.start()["id"]
        self.printer.advance_sheets(a4_bw=25)
        self.engine.stop(sid)
        c = self.engine.complete(sid, customer_id=customer["id"])["checkout"]
        self.assertEqual(c["total"], 750)
        self.assertEqual(c["customer"]["name"], "TEST ügyfél")
        self.engine.save_customer("New name", {"a4_bw": 1}, customer_id=customer["id"])
        self.engine.archive_customer(customer["id"])
        self.assertEqual(self.engine.customers(), [])
        self.assertEqual(self.reopen().completed_by_id(sid)["checkout"], c)

    def test_explicit_customer_override(self):
        customer = self.engine.save_customer("TEST", {"a4_bw":20})
        sid = self.engine.start()["id"]
        self.printer.advance_sheets(a4_bw=10)
        self.engine.stop(sid)
        self.assertEqual(self.engine.preview(sid,customer_id=customer["id"],
                         custom_discounts={})["total"],450)
        self.assertEqual(self.engine.preview(sid,customer_id=customer["id"],
                         custom_discounts={"a4_bw":5})["total"],450)

    def test_void_preserves_paper_and_original_total(self):
        sid = self.engine.start()["id"]
        self.printer.advance_sheets(a4_bw=5)
        self.engine.stop(sid)
        original = self.engine.complete(sid)["checkout"]
        self.engine.void_checkout(sid,"Test correction")
        row = self.reopen().completed_by_id(sid)
        self.assertEqual(row["checkout"],original)
        self.assertEqual(row["void"]["reason"],"Test correction")
        stats = self.engine.statistics()
        self.assertEqual(stats["revenue"],0)
        self.assertEqual(stats["transactions"],0)
        self.assertEqual(stats["voided_transactions"],1)
        self.assertEqual(stats["physical_sheets"],5)
        self.assertEqual(stats["billed_sheets"],0)
        with self.assertRaises(SessionConflict):
            self.engine.void_checkout(sid,"Duplicate")

    def test_service_only_rejects_print_quantities(self):
        from app.pricing import KEYS
        sid = self.engine.start_service()["id"]
        q = dict.fromkeys(KEYS,0)
        q["a4_bw_simplex"] = 1
        with self.assertRaises(PricingError):
            self.engine.preview(sid, quantities=q, reason="test",
                                items=[dict(kind="scan",quantity=1,rate=100)])


class PrinterHealthTests(unittest.TestCase):
    def test_supply_parse_and_unknown_values(self):
        output = '\n'.join([
            f'{SUPPLY}.6.1.1 = STRING: "Black Toner"',
            f'{SUPPLY}.8.1.1 = INTEGER: 1000',
            f'{SUPPLY}.9.1.1 = INTEGER: 420',
            f'{SUPPLY}.6.1.2 = STRING: "Waste toner"',
            f'{SUPPLY}.8.1.2 = INTEGER: 100',
            f'{SUPPLY}.9.1.2 = INTEGER: -3',
            f'{SUPPLY}.4.1.2 = INTEGER: 4',
        ])
        rows = supply_rows(parse_walk(output,SUPPLY))
        self.assertEqual(rows[0]["percent"],42)
        self.assertIsNone(rows[1]["percent"])
        self.assertEqual(rows[1]["class"],4)

    def test_wrapped_hex_hungarian_supply(self):
        name = "Enciánkék festék"
        hexbytes = (name + "\x00").encode().hex(" ").upper()
        chunks = hexbytes.split()
        output = f"{SUPPLY}.6.1.7 = Hex-STRING: " + " ".join(chunks[:8]) + "\n  " + " ".join(chunks[8:])
        rows = parse_walk(output, SUPPLY)
        self.assertEqual(rows["6.1.7"],name)
        rows.update({"8.1.7":15000,"9.1.7":3600})
        supply = supply_rows(rows)[0]
        self.assertEqual(supply["label"],"Cián toner")
        self.assertEqual(supply["percent"],24)
        self.assertTrue(supply["low_estimate"])
        self.assertIn("106R03748",supply["reference_parts"])

    def test_non_numeric_supply_is_not_fake_percent(self):
        rows = {"6.1.8":"Hulladékkazetta","4.1.8":4,"9.1.8":-3,"8.1.8":30000}
        item = supply_rows(rows)[0]
        self.assertIsNone(item["percent"])
        self.assertEqual(item["level_state"],"some_space")
        self.assertEqual(item["slot"],"R5")
        self.assertFalse(item["low_estimate"])

    def test_alert_parsing(self):
        output = "\n".join([f"{ALERT}.2.1.42 = INTEGER: 4",
                           f"{ALERT}.4.1.42 = INTEGER: 11",
                           f"{ALERT}.5.1.42 = INTEGER: 7",
                           f"{ALERT}.7.1.42 = INTEGER: 1104",
                           f'{ALERT}.8.1.42 = STRING: "Toner low"'])
        alert = alert_rows(parse_walk(output, ALERT))[0]
        self.assertEqual(alert["group_index"],7)
        self.assertEqual(alert["code"],1104)
        self.assertEqual(alert["description"],"Toner low")

    def test_unavailable_physical_printer(self):
        with patch("app.printer.health.SNMPPrinter.from_env",side_effect=PrinterError("offline")):
            result = hardware_health()
        self.assertFalse(result["online"])
        self.assertIsNone(result["counters"])
        self.assertTrue(result["warnings"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
