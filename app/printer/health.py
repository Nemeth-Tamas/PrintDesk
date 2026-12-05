"""Read-only hardware diagnostics, independent of the mock billing backend."""
from dataclasses import asdict
from datetime import datetime, timezone
import os
import re
import subprocess

from app.printer.snmp import SNMPPrinter, PrinterError

SUPPLY = ".1.3.6.1.2.1.43.11.1.1"
STATUS = ".1.3.6.1.2.1.25.3.5.1.1"


def parse_walk(output, prefix):
    rows = {}
    for line in output.splitlines():
        match = re.match(r"^(\.[\d.]+)\s+=\s+([^:]+):\s*(.*)$", line)
        if not match or not match[1].startswith(prefix + "."):
            continue
        suffix = match[1][len(prefix)+1:]
        value = match[3].strip()
        if match[2] == "INTEGER":
            try:
                value = int(value)
            except ValueError:
                continue
        else:
            value = value.strip('"')
        rows[suffix] = value
    return rows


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
        result.append(item)
    return sorted(result, key=lambda x: x["index"])


def walk(printer, oid):
    try:
        p = subprocess.run(["snmpwalk", "-v2c", "-c", printer.community,
                            "-On", "-Oe", "-t", "1", "-r", "0",
                            f"udp:{printer.host}:{printer.port}", oid],
                           capture_output=True, text=True, timeout=8,
                           env={**os.environ,"LC_ALL":"C"})
    except (OSError, subprocess.TimeoutExpired):
        raise PrinterError("Diagnostic request timed out") from None
    if p.returncode:
        raise PrinterError("Diagnostic request failed")
    return parse_walk(p.stdout, oid)


def hardware_health():
    result = {"timestamp": datetime.now(timezone.utc).isoformat(),
              "online": False, "counters": None, "supplies": [], "statuses": [],
              "warnings": [], "source": "physical_snmp"}
    try:
        printer = SNMPPrinter.from_env()
        result["counters"] = asdict(printer.read())
        result["online"] = True
    except (PrinterError, ValueError, KeyError):
        result["warnings"].append("A fizikai nyomtató számlálói nem elérhetők.")
        return result
    for oid, key in ((SUPPLY,"supplies"),(STATUS,"statuses")):
        try:
            rows = walk(printer, oid)
            if key == "supplies":
                result[key] = supply_rows(rows)
            else:
                result[key] = [{"index":k,"code":v} for k,v in rows.items() if type(v) is int]
            if not result[key]:
                result["warnings"].append("Nincs adat: " + key)
        except PrinterError:
            result["warnings"].append("Nem elérhető: " + key)
    return result
