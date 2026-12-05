"""Printer backend contract, deterministic simulator and backend factory."""
from dataclasses import replace
from datetime import datetime, timezone
from threading import RLock
from typing import Protocol
import os

from app.printer.snmp import CounterSnapshot, PrinterError, SNMPPrinter


class Printer(Protocol):
    def read(self) -> CounterSnapshot: ...


def utc_now():
    return datetime.now(timezone.utc).isoformat()


class MockPrinter:
    """In-memory simulator; never communicates with physical hardware."""

    def __init__(self):
        self._lock = RLock()
        self._snapshot = CounterSnapshot(
            425065, 10446, 414619, 525, 1991, 2516, 427581, utc_now()
        )
        self._online = True

    def read(self) -> CounterSnapshot:
        with self._lock:
            if not self._online:
                raise PrinterError("Mock printer offline")
            return replace(self._snapshot, timestamp=utc_now())

    def advance(self, *, a4_bw=0, a4_color=0, a3_bw=0, a3_color=0):
        quantities = (a4_bw, a4_color, a3_bw, a3_color)
        if any(type(n) is not int or n < 0 for n in quantities):
            raise PrinterError("Impression quantities must be nonnegative integers")
        with self._lock:
            old = self.read()
            total = sum(quantities)
            large = a3_bw + a3_color
            self._snapshot = CounterSnapshot(
                total=old.total + total,
                color=old.color + a4_color + a3_color,
                bw=old.bw + a4_bw + a3_bw,
                large_color=old.large_color + a3_color,
                large_bw=old.large_bw + a3_bw,
                large_total=old.large_total + large,
                a4_equivalent=old.a4_equivalent + total + large,
                timestamp=utc_now(),
            )
            return self._snapshot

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
