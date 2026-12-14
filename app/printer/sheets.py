"""Physical-sheet counters and conservative size/duplex allocation.

Color/mono sheet classifications are kept separate from impression counts.
No pricing decisions are made here.
"""
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json

from app.printer.snmp import BASE, SUFFIXES, CounterSnapshot, PrinterError, SNMPPrinter

COPY_BASE = ".1.3.6.1.4.1.253.8.53.13.2.1.6.103.20"
PRINT_SUFFIXES = (7, 8, 9, 10, 15, 16, 29, 30, 31, 32)
COPY_SUFFIXES = (3, 4, 5, 6, 15, 16, 25, 26, 27, 28)
OIDS = (
    *(f"{BASE}.{s}" for s in (*SUFFIXES, 38, 39, *PRINT_SUFFIXES)),
    *(f"{COPY_BASE}.{s}" for s in COPY_SUFFIXES),
)


@dataclass(frozen=True)
class SheetGroup:
    bw_impressions: int
    bw_sheets: int
    bw_duplex: int
    bw_large: int
    sheets: int
    duplex: int
    color_impressions: int
    color_sheets: int
    color_duplex: int
    color_large: int

    def __post_init__(self):
        if any(type(n) is not int or n < 0 for n in asdict(self).values()):
            raise PrinterError("Invalid sheet counters")


@dataclass(frozen=True)
class BillingSnapshot:
    impressions: CounterSnapshot
    sheets: int
    duplex: int
    printing: SheetGroup
    copying: SheetGroup

    def __post_init__(self):
        if any(type(n) is not int or n < 0 for n in (self.sheets, self.duplex)):
            raise PrinterError("Invalid overall sheet counters")


def read_billing_snapshot(printer: SNMPPrinter) -> BillingSnapshot:
    """Read all 29 counters, with smaller GET fallback on transport failure."""
    values = printer.read_billing_values(OIDS)
    return BillingSnapshot(
        CounterSnapshot(*values[:7], timestamp=datetime.now(timezone.utc).isoformat()),
        values[7], values[8],
        SheetGroup(*values[9:19]),
        SheetGroup(*values[19:29]),
    )


@dataclass(frozen=True)
class SheetAllocation:
    sheets: int
    duplex: int
    large: int
    large_duplex_min: int
    large_duplex_max: int

    @property
    def exact(self):
        return self.large_duplex_min == self.large_duplex_max

    def allocate(self, large_duplex=None):
        if large_duplex is None:
            if not self.exact:
                raise PrinterError("Size/duplex allocation requires operator review")
            large_duplex = self.large_duplex_min
        if type(large_duplex) is not int or not (
            self.large_duplex_min <= large_duplex <= self.large_duplex_max
        ):
            raise PrinterError("Invalid large duplex allocation")
        return {
            "a4_simplex": self.sheets - self.large - self.duplex + large_duplex,
            "a4_duplex": self.duplex - large_duplex,
            "a3_simplex": self.large - large_duplex,
            "a3_duplex": large_duplex,
        }


def allocation(sheets, duplex, large):
    if any(type(n) is not int or n < 0 for n in (sheets, duplex, large)):
        raise PrinterError("Invalid sheet differences")
    if duplex > sheets or large > sheets:
        raise PrinterError("Sheet subsets exceed total sheets")
    return SheetAllocation(sheets, duplex, large,
                           max(0, duplex + large - sheets), min(duplex, large))


def difference(start, end):
    result = {key: n - getattr(start, key) for key, n in asdict(end).items()
              if key != "timestamp"}
    if any(n < 0 for n in result.values()):
        raise PrinterError("Counter decreased; manual review required")
    return result


def sheet_summary(start: BillingSnapshot, end: BillingSnapshot):
    """Report exact or bounded allocations; discrepancies require review.

    The size assumption (large=A3, regular=A4) and hardware duplex
    semantics must be physically calibrated before using for billing.
    """
    sides = difference(start.impressions, end.impressions)
    sheets = end.sheets - start.sheets
    duplex = end.duplex - start.duplex
    if not 0 <= duplex <= sheets:
        raise PrinterError("Invalid overall sheet differences")
    warnings = []
    groups = {}
    deltas = {}
    for service in ("printing", "copying"):
        delta = difference(getattr(start, service), getattr(end, service))
        deltas[service] = delta
        if (delta["bw_sheets"] + delta["color_sheets"] != delta["sheets"]
                or delta["bw_duplex"] + delta["color_duplex"] != delta["duplex"]):
            warnings.append(f"{service}: sheet classifications do not reconcile")
        if delta["bw_impressions"] + delta["color_impressions"] != delta["sheets"] + delta["duplex"]:
            warnings.append(f"{service}: impressions and sheet sides do not reconcile")
        for color in ("bw", "color"):
            key = f"{service}_{color}"
            group = allocation(delta[f"{color}_sheets"], delta[f"{color}_duplex"],
                               delta[f"{color}_large"])
            groups[key] = group
            if not group.exact:
                warnings.append(f"{key}: size/duplex allocation ambiguous")
            if delta[f"{color}_impressions"] != group.sheets + group.duplex:
                warnings.append(f"{key}: impression and sheet color classifications differ")
    if sum(d["sheets"] for d in deltas.values()) != sheets:
        warnings.append("Print/copy sheets do not account for overall sheets")
    if sum(d["duplex"] for d in deltas.values()) != duplex:
        warnings.append("Print/copy duplex sheets do not account for overall duplex")
    if sides["total"] != sheets + duplex:
        warnings.append("Overall impressions and sheet sides do not reconcile")
    for color in ("bw", "color"):
        if sum(d[f"{color}_impressions"] for d in deltas.values()) != sides[color]:
            warnings.append(f"{color}: print/copy impressions do not match overall impressions")
        large = sum(g.large for k, g in groups.items() if k.endswith("_" + color))
        if sides["large_" + color] < large or sides["large_" + color] > large * 2:
            warnings.append(f"{color}: large impressions and sheets do not reconcile")
    return {
        "sheets": sheets,
        "duplex": duplex,
        "impression_delta": sides,
        "groups": {
            name: {**asdict(group), "exact": group.exact,
                   "allocation": group.allocate() if group.exact else None}
            for name, group in groups.items()
        },
        "warnings": warnings,
        "requires_review": bool(warnings),
    }


if __name__ == "__main__":
    try:
        snapshot = read_billing_snapshot(SNMPPrinter.from_env())
        print(json.dumps(asdict(snapshot), indent=2))
    except (PrinterError, ValueError, KeyError) as exc:
        raise SystemExit(f"Billing snapshot failed: {exc}") from None
