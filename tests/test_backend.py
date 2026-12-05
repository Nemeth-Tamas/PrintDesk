import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from app.printer.backend import MockPrinter, create_printer
from app.printer.snmp import PrinterError, SNMPPrinter


class BackendTests(unittest.TestCase):
    def test_baseline(self):
        printer = MockPrinter()
        self.assertEqual(printer.read().total, 425065)
        self.assertEqual(printer.read().large_total, 2516)

    def test_mixed_impressions(self):
        printer = MockPrinter()
        start = printer.read()
        end = printer.advance(a4_bw=12, a4_color=3, a3_bw=2, a3_color=1)
        for key, expected in {
            "total": 18, "bw": 14, "color": 4,
            "large_bw": 2, "large_color": 1, "large_total": 3,
            "a4_equivalent": 21,
        }.items():
            self.assertEqual(getattr(end, key) - getattr(start, key), expected)

    def test_invalid_quantity_does_not_mutate(self):
        printer = MockPrinter()
        for value in (-1, 1.5, True, "2"):
            with self.assertRaises(PrinterError):
                printer.advance(a4_bw=value)
        self.assertEqual(printer.read().total, 425065)

    def test_offline_and_recovery(self):
        printer = MockPrinter()
        printer.set_online(False)
        with self.assertRaises(PrinterError):
            printer.read()
        with self.assertRaises(PrinterError):
            printer.advance(a4_bw=1)
        printer.set_online(True)
        self.assertEqual(printer.read().total, 425065)

    def test_concurrent_increments(self):
        printer = MockPrinter()
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda _: printer.advance(a4_bw=1), range(100)))
        self.assertEqual(printer.read().total, 425165)

    def test_factory(self):
        with patch.dict(os.environ, {"PRINTER_BACKEND": "mock"}):
            self.assertIsInstance(create_printer(), MockPrinter)
        with patch.dict(os.environ, {
            "PRINTER_BACKEND": "snmp", "PRINTER_HOST": "127.0.0.1",
            "SNMP_COMMUNITY": "test", "SNMP_VERSION": "2c"
        }):
            self.assertIsInstance(create_printer(), SNMPPrinter)
        with patch.dict(os.environ, {"PRINTER_BACKEND": "invalid"}):
            with self.assertRaises(PrinterError):
                create_printer()


if __name__ == "__main__":
    unittest.main(verbosity=2)
