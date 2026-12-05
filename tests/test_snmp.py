import subprocess
import unittest
from unittest.mock import patch

from app.printer.snmp import BASE, SUFFIXES, PrinterError, SNMPPrinter


SAMPLE = "425065\n10446\n414619\n525\n1991\n2516\n427581\n"


class SNMPTests(unittest.TestCase):
    def setUp(self):
        self.printer = SNMPPrinter("127.0.0.1", "test-community")

    @patch("app.printer.snmp.subprocess.run")
    def test_snapshot_and_order(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, SAMPLE, "")
        snapshot = self.printer.read()
        self.assertEqual(snapshot.total, 425065)
        self.assertEqual(snapshot.color, 10446)
        self.assertEqual(snapshot.bw, 414619)
        self.assertEqual(snapshot.large_color, 525)
        self.assertEqual(snapshot.large_bw, 1991)
        self.assertEqual(snapshot.large_total, 2516)
        self.assertEqual(snapshot.a4_equivalent, 427581)
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[0], "snmpget")
        self.assertEqual(cmd[-7:], [f"{BASE}.{s}" for s in SUFFIXES])

    @patch("app.printer.snmp.subprocess.run")
    def test_bad_output(self, run):
        for output in (SAMPLE.replace("425065", "No Such Instance"),
                       SAMPLE.replace("425065", "425066"),
                       SAMPLE.replace("2516", "2517"),
                       SAMPLE.replace("525", "-1"),
                       "1\n2\n"):
            with self.subTest(output=output):
                run.return_value = subprocess.CompletedProcess([], 0, output, "")
                with self.assertRaises(PrinterError):
                    self.printer.read()

    @patch("app.printer.snmp.subprocess.run")
    def test_request_failure(self, run):
        run.return_value = subprocess.CompletedProcess([], 1, "", "test-community")
        with self.assertRaises(PrinterError) as ctx:
            self.printer.read()
        self.assertNotIn("test-community", str(ctx.exception))

    @patch("app.printer.snmp.subprocess.run")
    def test_timeout(self, run):
        run.side_effect = subprocess.TimeoutExpired(["snmpget"], 3)
        with self.assertRaises(PrinterError):
            self.printer.read()

    def test_missing_community(self):
        with self.assertRaises(PrinterError):
            SNMPPrinter("127.0.0.1", "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
