"""Optional service items and customer profiles; no mandatory customer identity."""
from app.pricing import PricingError, validate_custom

SERVICE_DEFAULTS = {
    "scan": {"name": "Szkennelés", "unit": "oldal", "rate": None},
    "laminate_a4": {"name": "A4 laminálás", "unit": "db", "rate": None},
    "laminate_a3": {"name": "A3 laminálás", "unit": "db", "rate": None},
    "binding": {"name": "Kötés / spirálozás", "unit": "db", "rate": None},
}


def clean_text(value, limit, required=True):
    if not isinstance(value, str) or len(value) > limit or any(ord(c) < 32 for c in value):
        raise PricingError("Invalid text")
    value = value.strip()
    if required and not value:
        raise PricingError("Missing name or description")
    return value


def validate_catalog(rates):
    if not isinstance(rates, dict) or set(rates) - set(SERVICE_DEFAULTS):
        raise PricingError("Unknown service")
    for value in rates.values():
        if value is not None and (type(value) is not int or not 0 <= value <= 1000000):
            raise PricingError("Invalid service price")
    return dict(rates)


def service_lines(items, catalog):
    if items is None:
        return []
    if not isinstance(items, list) or len(items) > 50:
        raise PricingError("Invalid service items")
    result = []
    for item in items:
        if not isinstance(item, dict) or set(item) - {"kind", "name", "quantity", "rate"}:
            raise PricingError("Invalid service item")
        kind, quantity = item.get("kind"), item.get("quantity")
        if type(quantity) is not int or not 1 <= quantity <= 100000:
            raise PricingError("Invalid service quantity")
        if kind == "custom":
            name, unit, default = clean_text(item.get("name", ""), 120), "db", None
        elif kind in catalog:
            name, unit, default = (catalog[kind][k] for k in ("name", "unit", "rate"))
        else:
            raise PricingError("Unknown service")
        rate = item.get("rate")
        if rate is None:
            rate = default
        if type(rate) is not int or not 0 <= rate <= 1000000:
            raise PricingError("Missing or invalid service price")
        result.append(dict(kind=kind, name=name, unit=unit, quantity=quantity,
                           rate=rate, total=quantity * rate))
    return result


def customer_data(name, discounts, note=""):
    return {"name": clean_text(name, 100), "discounts": validate_custom(discounts),
            "note": clean_text(note, 500, required=False)}
