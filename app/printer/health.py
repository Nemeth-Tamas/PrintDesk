"""Read-only hardware diagnostics, independent of the mock billing backend."""
from dataclasses import asdict
from datetime import datetime, timezone
import os
import re
import subprocess

from app.printer.snmp import SNMPPrinter, PrinterError

SUPPLY = ".1.3.6.1.2.1.43.11.1.1"
STATUS = ".1.3.6.1.2.1.25.3.5.1.1"
ALERT = ".1.3.6.1.2.1.43.18.1.1"


def parse_walk(output, prefix):
    """Decode Net-SNMP STRING and potentially wrapped Hex-STRING descriptions."""
    records = []
    for line in output.splitlines():
        match = re.match(r"^(\.[\d.]+)\s+=\s+([^:]+):\s*(.*)$", line)
        if match:
            records.append([match[1], match[2].strip(), match[3].strip()])
        elif (records and records[-1][1] == "Hex-STRING"
              and re.fullmatch(r"\s*(?:[0-9A-Fa-f]{2}\s*)+", line)):
            records[-1][2] += " " + line.strip()
    rows = {}
    for oid, kind, value in records:
        if not oid.startswith(prefix + "."):
            continue
        suffix = oid[len(prefix)+1:]
        if kind == "INTEGER":
            try:
                value = int(value)
            except ValueError:
                continue
        elif kind == "Hex-STRING":
            try:
                value = bytes.fromhex(value).decode("utf-8", errors="replace").rstrip("\x00 ").strip()
            except ValueError:
                continue
        else:
            value = value.strip('"').strip()
        rows[suffix] = value
    return rows


# Friendly labels and reference part numbers from the operator's C7025
# web-interface screenshots. These are not live installed-part readings.
TONERS = {
    "black": ("Fekete toner", "106R03745", "106R03749", "K"),
    "cyan": ("Cián toner", "106R03748", "106R03752", "C"),
    "magenta": ("Magenta toner", "106R03747", "106R03751", "M"),
    "yellow": ("Sárga toner", "106R03746", "106R03750", "Y"),
}


def describe_supply(item):
    name = item["name"]
    lower = name.casefold()
    color = next((color for color, terms in (
        ("black", ("fekete", "black")),
        ("cyan", ("encián", "cián", "cyan")),
        ("magenta", ("magenta",)),
        ("yellow", ("sárga", "yellow")),
    ) if any(term in lower for term in terms)), None)
    label, group, parts, slot = name, "other", [], None
    if color and any(term in lower for term in ("festék", "toner", "fest")) and not any(
            term in lower for term in ("dob", "drum", "hulladék", "waste")):
        label, extra, high, slot = TONERS[color]
        group, parts = "toner", [extra, high]
    elif "dob" in lower or "drum" in lower:
        group, parts = "drum", ["113R00780"]
        label = (TONERS[color][0].replace("toner", "dobkazetta") if color else "Dobkazetta")
        if color == "black":
            slot = "R1"
    elif "hulladék" in lower or "waste" in lower:
        label, group, parts, slot = "Hulladékfesték-kazetta", "maintenance", ["115R00128"], "R5"
    elif "átvivőszalag" in lower or "transfer belt" in lower:
        label, group, parts, slot = "Átviteli szalag", "maintenance", ["115R00127"], "R6"
    elif "átvivőhenger" in lower or "transfer roller" in lower:
        label, group, parts, slot = "Átviteli henger", "maintenance", ["115R00126"], "R7"
    elif "beéget" in lower or "fuser" in lower:
        label, group, parts, slot = "Beégetőegység", "maintenance", ["115R00115"], "R8"
    item.update(label=label, group=group, color=color, slot=slot, reference_parts=parts)
    if item.get("percent") is not None:
        item["level_state"] = "measured"
    elif item.get("level") == -3:
        item["level_state"] = "some_space" if item.get("class") == 4 else "some_remaining"
    else:
        item["level_state"] = "unknown"
    # Local threshold, explicitly not a device-reported alert.
    item["low_estimate"] = item.get("percent") is not None and item["percent"] <= 25
    return item


def alert_rows(rows):
    alerts = {}
    for suffix, value in rows.items():
        field, sep, index = suffix.partition(".")
        key = {"2":"severity", "4":"group", "5":"group_index",
               "7":"code", "8":"description"}.get(field)
        if sep and key:
            alerts.setdefault(index, {"index": index})[key] = value
    return [a for a in alerts.values() if "code" in a or a.get("description")]


def supply_rows(rows):
    supplies = {}
    for suffix, value in rows.items():
        field, sep, index = suffix.partition(".")
        key = {"4":"class", "5":"type", "6":"name", "7":"unit",
               "8":"maximum", "9":"level"}.get(field)
        if sep and key:
            supplies.setdefault(index, {"index": index})[key] = value
    result = []
    for item in supplies.values():
        if "name" not in item:
            continue
        level, maximum = item.get("level"), item.get("maximum")
        item["percent"] = (round(100 * level / maximum, 1)
                           if type(level) is int and type(maximum) is int
                           and 0 <= level <= maximum and maximum > 0 else None)
        result.append(describe_supply(item))
    return sorted(result, key=lambda x: tuple(int(n) for n in x["index"].split(".")))


def walk(printer, oid):
    try:
        p = subprocess.run(["snmpwalk", "-v2c", "-c", printer.community,
                            "-On", "-Oe", "-t", "1", "-r", "0",
                            f"udp:{printer.host}:{printer.port}", oid],
                           capture_output=True, text=True, timeout=8,
                           env={**os.environ,"LC_ALL":"C"})
    except (OSError, subprocess.TimeoutExpired):
        raise PrinterError("Diagnostic request timed out") from None
    if p.returncode or "No Such Object" in p.stdout or "No Such Instance" in p.stdout:
        raise PrinterError("Diagnostic request failed")
    return parse_walk(p.stdout, oid)


def hardware_health():
    result = {"timestamp": datetime.now(timezone.utc).isoformat(),
              "online": False, "counters": None, "supplies": [], "statuses": [],
              "warnings": [], "alerts": [], "alerts_available": False, "source": "physical_snmp"}
    try:
        printer = SNMPPrinter.from_env()
        result["counters"] = asdict(printer.read())
        result["online"] = True
    except (PrinterError, ValueError, KeyError):
        result["warnings"].append("A fizikai nyomtató számlálói nem elérhetők.")
        return result
    for oid, key in ((SUPPLY,"supplies"),(STATUS,"statuses"),(ALERT,"alerts")):
        try:
            rows = walk(printer, oid)
            if key == "supplies":
                result[key] = supply_rows(rows)
            elif key == "alerts":
                result[key] = alert_rows(rows)
                result["alerts_available"] = True
            else:
                result[key] = [{"index":k,"code":v} for k,v in rows.items() if type(v) is int]
            if not result[key] and key != "alerts":
                result["warnings"].append("Nincs adat: " + key)
        except PrinterError:
            result["warnings"].append("Nem elérhető: " + key)
    for item in result["supplies"]:
        device, _, supply_index = item["index"].partition(".")
        item["alerts"] = [a for a in result["alerts"] if a.get("group") == 11
                          and str(a.get("group_index")) == supply_index
                          and a["index"].split(".")[0] == device]
    return result
