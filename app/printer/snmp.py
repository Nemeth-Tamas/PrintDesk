"""Read-only Xerox impression counters and shared snapshot model."""
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
import json
import os
import re
import subprocess
from threading import RLock

# Serialize read requests within the application, including the physical meter.
_READ_LOCK = RLock()


class PrinterError(RuntimeError):
    """Printer unavailable or returned invalid data."""


@dataclass(frozen=True)
class CounterSnapshot:
    total: int
    color: int
    bw: int
    large_color: int
    large_bw: int
    large_total: int
    a4_equivalent: int
    timestamp: str

    def __post_init__(self):
        values = asdict(self)
        values.pop("timestamp")
        if any(type(v) is not int or v < 0 for v in values.values()):
            raise PrinterError("Invalid counter values")
        if self.total != self.color + self.bw:
            raise PrinterError("Total and color/mono counters disagree")
        if self.large_total != self.large_color + self.large_bw:
            raise PrinterError("Large impression counters disagree")
        if self.large_color > self.color or self.large_bw > self.bw:
            raise PrinterError("Large impressions exceed overall impressions")


BASE = ".1.3.6.1.4.1.253.8.53.13.2.1.6.1.20"
SUFFIXES = (1, 33, 34, 43, 44, 47, 200)


class SNMPPrinter:
    def __init__(self, host, community, port=161, timeout=2, retries=1):
        if not community:
            raise PrinterError("SNMP community is not configured")
        if not 1 <= port <= 65535 or not 0 < timeout <= 10 or not 0 <= retries <= 3:
            raise PrinterError("Invalid SNMP connection settings")
        self.host = host
        self.community = community
        self.port = port
        self.timeout = timeout
        self.retries = retries
        self._billing_chunked = False

    @classmethod
    def from_env(cls):
        if os.getenv("SNMP_VERSION", "2c") != "2c":
            raise PrinterError("Only SNMP v2c is supported by this adapter")
        return cls(
            host=os.environ["PRINTER_HOST"],
            community=os.getenv("SNMP_COMMUNITY", ""),
            port=int(os.getenv("PRINTER_PORT", "161")),
            timeout=float(os.getenv("SNMP_TIMEOUT", "2")),
            retries=int(os.getenv("SNMP_RETRIES", "1")),
        )

    def read_values(self, oids):
        with _READ_LOCK:
            return self._read_values(tuple(oids))

    def _read_values(self, oids):
        command = [
            "snmpget", "-v2c", "-c", self.community, "-Oqv",
            "-t", str(self.timeout), "-r", str(self.retries),
            f"udp:{self.host}:{self.port}",
            *oids,
        ]
        try:
            result = subprocess.run(
                command, capture_output=True, text=True, check=False,
                timeout=self.timeout * (self.retries + 1) + 3,
                env={**os.environ, "LC_ALL": "C"},
            )
        except (OSError, subprocess.TimeoutExpired):
            raise PrinterError("SNMP client unavailable or timed out") from None
        if result.returncode:
            if "timeout" in result.stderr.lower() or "no response" in result.stderr.lower():
                raise PrinterError("SNMP response timeout")
            raise PrinterError("SNMP request failed")
        lines = result.stdout.splitlines()
        if len(lines) != len(oids) or any(
            re.fullmatch(r"[0-9]+", line.strip()) is None for line in lines
        ):
            raise PrinterError("Missing or nonnumeric SNMP counters")
        return tuple(int(line) for line in lines)

    def read_billing_values(self, oids):
        """Try one GET, then smaller requests; never reuse partial results."""
        oids = tuple(oids)
        with _READ_LOCK:
            if not self._billing_chunked:
                try:
                    return self.read_values(oids)
                except PrinterError:
                    self._billing_chunked = True
            return tuple(value for i in range(0, len(oids), 7)
                         for value in self.read_values(oids[i:i+7]))

    def read_billing(self):
        from app.printer.sheets import read_billing_snapshot
        return read_billing_snapshot(self)

    def read(self):
        return CounterSnapshot(
            *self.read_values(f"{BASE}.{suffix}" for suffix in SUFFIXES),
            timestamp=datetime.now(timezone.utc).isoformat(),
        )


if __name__ == "__main__":
    try:
        print(json.dumps(asdict(SNMPPrinter.from_env().read()), indent=2))
    except (PrinterError, ValueError, KeyError) as exc:
        raise SystemExit(f"Printer read failed: {exc}") from None
