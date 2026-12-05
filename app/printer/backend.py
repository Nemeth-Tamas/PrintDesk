"""Printer backend contract, deterministic simulator and backend factory."""
from dataclasses import replace
from datetime import datetime, timezone
from threading import RLock
from typing import Protocol
import os

from app.printer.snmp import CounterSnapshot, PrinterError, SNMPPrinter
from app.printer.sheets import BillingSnapshot, SheetGroup


class Printer(Protocol):
    def read(self) -> CounterSnapshot: ...
    def read_billing(self) -> BillingSnapshot: ...


def utc_now():
    return datetime.now(timezone.utc).isoformat()


class MockPrinter:
    """In-memory simulator; never communicates with physical hardware."""

    def __init__(self):
        self._lock = RLock()
        self._snapshot = CounterSnapshot(
            425065, 10446, 414619, 525, 1991, 2516, 427581, utc_now()
        )
        self._billing = BillingSnapshot(
            self._snapshot, 350189, 74871,
            SheetGroup(349239, 293524, 54507, 626, 302000, 56739, 9505, 8476, 2232, 495),
            SheetGroup(65380, 47586, 17793, 749, 48189, 18132, 941, 603, 339, 17),
        )
        self._online = True

    def read(self) -> CounterSnapshot:
        with self._lock:
            if not self._online:
                raise PrinterError("Mock printer offline")
            return replace(self._snapshot, timestamp=utc_now())

    def read_billing(self) -> BillingSnapshot:
        with self._lock:
            return replace(self._billing, impressions=self.read())

    def advance(self, *, a4_bw=0, a4_color=0, a3_bw=0, a3_color=0):
        """Legacy simulator interface: every impression is a simplex sheet."""
        return self.advance_sheets(
            a4_bw=a4_bw, a4_color=a4_color, a3_bw=a3_bw, a3_color=a3_color
        ).impressions

    def advance_sheets(self, *, a4_bw=0, a4_color=0, a3_bw=0, a3_color=0,
                       a4_bw_duplex=0, a4_color_duplex=0,
                       a3_bw_duplex=0, a3_color_duplex=0, service="printing"):
        """Simplex and duplex sheet counts; both duplex sides have the same color."""
        quantities = (a4_bw, a4_color, a3_bw, a3_color,
                      a4_bw_duplex, a4_color_duplex, a3_bw_duplex, a3_color_duplex)
        if any(type(n) is not int or n < 0 for n in quantities):
            raise PrinterError("Sheet quantities must be nonnegative integers")
        if service not in ("printing", "copying"):
            raise PrinterError("Unknown output service")
        with self._lock:
            old = self.read_billing()
            imp = old.impressions
            bw_d = a4_bw_duplex + a3_bw_duplex
            color_d = a4_color_duplex + a3_color_duplex
            bw_s = a4_bw + a3_bw + bw_d
            color_s = a4_color + a3_color + color_d
            bw_i, color_i = bw_s + bw_d, color_s + color_d
            large_bw = a3_bw + 2 * a3_bw_duplex
            large_color = a3_color + 2 * a3_color_duplex
            total, large = bw_i + color_i, large_bw + large_color
            duplex, sheets = bw_d + color_d, bw_s + color_s
            snap = CounterSnapshot(
                imp.total + total, imp.color + color_i, imp.bw + bw_i,
                imp.large_color + large_color, imp.large_bw + large_bw,
                imp.large_total + large, imp.a4_equivalent + total + large, utc_now(),
            )
            group = getattr(old, service)
            updated = SheetGroup(
                group.bw_impressions + bw_i, group.bw_sheets + bw_s,
                group.bw_duplex + bw_d, group.bw_large + a3_bw + a3_bw_duplex,
                group.sheets + sheets, group.duplex + duplex,
                group.color_impressions + color_i, group.color_sheets + color_s,
                group.color_duplex + color_d, group.color_large + a3_color + a3_color_duplex,
            )
            self._billing = replace(
                old, impressions=snap, sheets=old.sheets + sheets,
                duplex=old.duplex + duplex, **{service: updated}
            )
            self._snapshot = snap
            return self._billing

    def set_online(self, online: bool):
        with self._lock:
            self._online = online


def create_printer() -> Printer:
    backend = os.getenv("PRINTER_BACKEND", "mock")
    if backend == "mock":
        return MockPrinter()
    if backend == "snmp":
        return SNMPPrinter.from_env()
    raise PrinterError("Unknown printer backend")
