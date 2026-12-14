"""Emergency finish of the current live session using small SNMP GETs.

Run via docker compose exec -T printdesk python - < scripts/recover_live_session.py
ONLY after the operator has confirmed the printer is idle and the job finished.
Does not print, cancel, restart, change tariffs, or complete a sale.
"""
import json
import os
import urllib.request
from app.printer.snmp import SNMPPrinter
from app.sessions import SessionEngine

base = "http://127.0.0.1:8000"
with urllib.request.urlopen(base+"/api/sessions/current", timeout=20) as r:
    current = json.load(r)
row = current["session"]
if not row or row["state"] != "active" or not current["source_matches"] or not row["source_id"].startswith("live:"):
    raise SystemExit("No matching active live session; no change made.")
p = SNMPPrinter.from_env()
read = p.read_values

def small_reads(oids):
    oids = tuple(oids)
    return tuple(v for i in range(0,len(oids),7) for v in read(oids[i:i+7]))

p.read_values = small_reads
engine = SessionEngine(os.getenv("PRINTDESK_DB","/data/sessions.db"),p,row["source_id"],sheet_aware=True)
saved = engine.stop_stable(row["id"],settle_seconds=3)
print(json.dumps(saved["sheet_summary"],indent=2))
print("Session frozen in review:",saved["id"])
print("No checkout completed. Refresh the browser and verify the quantities and price.")
