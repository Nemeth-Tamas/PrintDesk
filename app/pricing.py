"""Integer-HUF pricing for physical sheets. Never infer unresolved quantities."""
from decimal import Decimal, ROUND_HALF_UP


class PricingError(ValueError):
    pass


KEYS = tuple(f"{size}_{color}_{plex}" for size in ("a4", "a3")
             for color in ("bw", "color") for plex in ("simplex", "duplex"))
DEFAULT_RATES = dict(zip(KEYS, (50, 60, 500, None, 70, 80, 1000, None)))


def validate_rates(rates):
    if not isinstance(rates, dict) or set(rates) - set(KEYS):
        raise PricingError("Unknown rate category")
    for price in rates.values():
        if price is not None and (type(price) is not int or not 0 <= price <= 1000000):
            raise PricingError("Invalid HUF rate")
    return dict(rates)


def validate_tiers(tiers):
    if not isinstance(tiers, list) or len(tiers) > 30:
        raise PricingError("Invalid volume discount tiers")
    result = []
    seen = set()
    for tier in tiers:
        if not isinstance(tier, dict) or set(tier) != {"min_sheets", "percent"}:
            raise PricingError("Invalid volume discount tier")
        minimum, percent = tier["min_sheets"], tier["percent"]
        if (type(minimum) is not int or not 1 <= minimum <= 800000
                or type(percent) is not int or not 1 <= percent <= 100
                or minimum in seen):
            raise PricingError("Invalid or duplicate volume discount threshold")
        seen.add(minimum)
        result.append(dict(tier))
    result.sort(key=lambda t: t["min_sheets"])
    if any(a["percent"] >= b["percent"] for a, b in zip(result, result[1:])):
        raise PricingError("Volume discount percentages must increase")
    return result


def detected_quantities(summary):
    if not summary or summary["requires_review"]:
        return None
    result = dict.fromkeys(KEYS, 0)
    for name, group in summary["groups"].items():
        color = name.rsplit("_", 1)[1]
        if group["allocation"] is None:
            return None
        for key, quantity in group["allocation"].items():
            size, plex = key.split("_")
            result[f"{size}_{color}_{plex}"] += quantity
    return result


def quote(summary, *, quantities=None, rates=None, student=False, reason="", tiers=None):
    """Build a reproducible quote; a manual correction always requires a reason."""
    detected = detected_quantities(summary)
    if type(student) is not bool:
        raise PricingError("Invalid student discount flag")
    if not isinstance(reason, str) or len(reason) > 500:
        raise PricingError("Invalid correction reason")
    if quantities is None:
        if detected is None:
            raise PricingError("Manual sheet quantities required")
        quantities = detected.copy()
    if not isinstance(quantities, dict) or set(quantities) != set(KEYS):
        raise PricingError("Provide all eight sheet quantities")
    if any(type(n) is not int or not 0 <= n <= 100000 for n in quantities.values()):
        raise PricingError("Invalid sheet quantity")
    manual = detected is None or quantities != detected
    if manual and not reason.strip():
        raise PricingError("Manual quantities require a correction reason")
    if rates is None:
        rates = {}
    prices = {**DEFAULT_RATES, **validate_rates(rates)}
    for key, price in prices.items():
        if price is None and quantities[key]:
            raise PricingError(f"Missing rate: {key}")
    lines = {k: quantities[k] * (prices[k] or 0) for k in KEYS}
    subtotal = sum(lines.values())
    tiers = validate_tiers([] if tiers is None else tiers)
    sheet_count = sum(quantities.values())
    volume_percent = max((t["percent"] for t in tiers if sheet_count >= t["min_sheets"]), default=0)
    student_percent = 15 if student else 0
    discount_percent = max(student_percent, volume_percent)
    discount_type = ("student" if student_percent and student_percent >= volume_percent
                     else "volume" if volume_percent else "none")
    total = int((Decimal(subtotal) * (100 - discount_percent) / 100)
                .quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return {
        "currency": "HUF", "unit": "sheet",
        "detected_quantities": detected, "quantities": dict(quantities),
        "rates": prices, "line_totals": lines, "subtotal": subtotal,
        "student": student, "discount_percent": discount_percent,
        "discount_type": discount_type, "volume_percent": volume_percent,
        "volume_tiers": tiers,
        "discount_amount": subtotal - total, "total": total,
        "manual": manual, "reason": reason.strip(),
        "counter_warnings": list(summary["warnings"]) if summary else ["No sheet summary"],
    }
