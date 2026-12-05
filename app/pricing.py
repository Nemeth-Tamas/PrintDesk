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


GROUPS = ("a4_bw", "a4_color", "a3_bw", "a3_color")
DEFAULT_TIERS = [
    {"group": "a4_bw", "min_sheets": 10, "off_huf": 5},
    {"group": "a4_bw", "min_sheets": 25, "off_huf": 10},
    {"group": "a4_color", "min_sheets": 10, "off_huf": 100},
    {"group": "a4_color", "min_sheets": 25, "off_huf": 200},
]


def validate_tiers(tiers):
    if not isinstance(tiers, list) or len(tiers) > 60:
        raise PricingError("Invalid volume discount tiers")
    result, seen = [], set()
    for tier in tiers:
        if not isinstance(tier, dict) or set(tier) != {"group", "min_sheets", "off_huf"}:
            raise PricingError("Invalid volume discount tier")
        group, minimum, off = tier["group"], tier["min_sheets"], tier["off_huf"]
        if (group not in GROUPS or type(minimum) is not int or not 1 <= minimum <= 200000
                or type(off) is not int or not 1 <= off <= 1000000
                or (group, minimum) in seen):
            raise PricingError("Invalid or duplicate volume discount threshold")
        seen.add((group, minimum))
        result.append(dict(tier))
    result.sort(key=lambda t: (GROUPS.index(t["group"]), t["min_sheets"]))
    if any(a["group"] == b["group"] and a["off_huf"] >= b["off_huf"]
           for a, b in zip(result, result[1:])):
        raise PricingError("Volume discounts must increase within each group")
    return result


def validate_custom(custom):
    if custom is None:
        return {}
    if not isinstance(custom, dict) or set(custom) - set(GROUPS):
        raise PricingError("Unknown custom discount group")
    if any(type(n) is not int or not 0 <= n <= 1000000 for n in custom.values()):
        raise PricingError("Invalid custom HUF discount")
    return dict(custom)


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


def quote(summary, *, quantities=None, rates=None, student=False, reason="", tiers=None, custom_discounts=None):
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
    custom = validate_custom(custom_discounts)
    group_counts = {g: sum(quantities[k] for k in KEYS if k.rsplit("_", 1)[0] == g)
                    for g in GROUPS}
    volume = {g: max((t["off_huf"] for t in tiers if t["group"] == g
                       and group_counts[g] >= t["min_sheets"]), default=0) for g in GROUPS}
    unit_discounts, discount_sources = {}, {}
    discounts = {"volume": Decimal(0), "custom": Decimal(0), "student": Decimal(0)}
    for k in KEYS:
        group = k.rsplit("_", 1)[0]
        price = prices[k] or 0
        flat = min(price, custom.get(group, volume[group]))
        student_off = Decimal(price) * Decimal("0.15") if student else Decimal(0)
        if student_off >= flat and student_off > 0:
            off, source = student_off, "student"
        elif flat:
            off, source = Decimal(flat), "custom" if group in custom else "volume"
        else:
            off, source = Decimal(0), "none"
        unit_discounts[k] = str(off)
        discount_sources[k] = source
        if source != "none":
            discounts[source] += off * quantities[k]
    total = int((Decimal(subtotal) - sum(discounts.values())).quantize(
        Decimal("1"), rounding=ROUND_HALF_UP))
    applied = [kind for kind, amount in discounts.items() if amount]
    discount_type = applied[0] if len(applied) == 1 else "mixed" if applied else "none"
    discount_percent = 15 if discount_type == "student" else 0
    return {
        "currency": "HUF", "unit": "sheet",
        "detected_quantities": detected, "quantities": dict(quantities),
        "rates": prices, "line_totals": lines, "subtotal": subtotal,
        "student": student, "discount_percent": discount_percent,
        "discount_type": discount_type, "volume_tiers": tiers,
        "group_counts": group_counts, "volume_unit_discounts": volume,
        "custom_discounts": custom, "unit_discounts": unit_discounts,
        "discount_sources": discount_sources,
        "discount_breakdown": {k: str(v) for k, v in discounts.items()},
        "discount_amount": subtotal - total, "total": total,
        "manual": manual, "reason": reason.strip(),
        "counter_warnings": list(summary["warnings"]) if summary else ["No sheet summary"],
    }
