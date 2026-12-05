"""Run explicitly against the deployed mock application; uses synthetic data only."""
import base64
import csv
import io
import json
import os
import sqlite3
import tempfile
import urllib.request
from pathlib import Path
from uuid import uuid4

BASE = "http://127.0.0.1:8000"
HEADERS = {"X-PrintDesk-Action": "1", "Content-Type": "application/json"}
user, password = os.getenv("PRINTDESK_AUTH_USER"), os.getenv("PRINTDESK_AUTH_PASSWORD")
if user and password:
    HEADERS["Authorization"] = "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()


def request(path, method="GET", body=None, raw=False):
    req = urllib.request.Request(BASE + path, method=method, headers=HEADERS,
                                data=json.dumps(body).encode() if body is not None else None)
    with urllib.request.urlopen(req, timeout=40) as response:
        return response.read() if raw else json.load(response)


health = request("/api/health")
assert health["version"] == "0.8.1" and health["printer_backend"] == "mock"
assert request("/api/sessions/current")["session"] is None, "Finish or cancel the existing session yourself before acceptance."
assert set(request("/api/services")["catalog"]) == {"scan", "laminate_a4", "laminate_a3", "binding"}
before = request("/api/statistics")
cid = sid = None
try:
    customer = request("/api/customers", "POST", {"name":"TEST acceptance "+str(uuid4())[:8],
                        "discounts":{"a4_bw":20}})
    cid = customer["id"]
    row = request("/api/sessions/service", "POST")
    sid = row["id"]
    assert row["kind"] == "service" and row["state"] == "review"
    options = {"customer_id":cid,"items":[
        {"kind":"scan","quantity":3,"rate":100},
        {"kind":"custom","name":"TEST tétel","quantity":1,"rate":50},
    ]}
    q = request(f"/api/sessions/{sid}/quote","POST",options)
    assert q["total"] == 350 and q["service_subtotal"] == 350
    assert q["customer"]["id"] == cid and sum(q["quantities"].values()) == 0
    row = request(f"/api/sessions/{sid}/complete","POST",{**options,"expected_total":350})
    assert row["state"] == "completed" and row["checkout"] == q
    print("Optional customer + service-only checkout: PASS")
    current = request("/api/statistics")
    assert current["revenue"] == before["revenue"] + 350
    assert current["physical_sheets"] == before["physical_sheets"]
    request(f"/api/sessions/completed/{sid}/void","POST",{"reason":"Automated mock acceptance"})
    saved = request(f"/api/sessions/completed/{sid}")
    assert saved["checkout"] == q and saved["void"]["reason"] == "Automated mock acceptance"
    assert request("/api/statistics")["revenue"] == before["revenue"]
    print("Audit-preserving void + paper totals: PASS")
    raw = request("/api/admin/export.csv", raw=True)
    records = list(csv.reader(io.StringIO(raw.decode("utf-8-sig")),delimiter=";"))
    assert any(r[0] == sid and r[3] == "void" for r in records[1:])
    assert customer["name"].encode() not in raw
    print("CSV export: PASS")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)/"backup.db"
        path.write_bytes(request("/api/admin/backup",raw=True))
        with sqlite3.connect(path) as db:
            assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert db.execute("SELECT COUNT(*) FROM voids WHERE session_id=?",(sid,)).fetchone()[0] == 1
    print("SQLite online backup integrity: PASS")
finally:
    if sid:
        current = request("/api/sessions/current")["session"]
        if current and current["id"] == sid:
            request(f"/api/sessions/{sid}/cancel","POST")
        elif current is None:
            try:
                saved = request(f"/api/sessions/completed/{sid}")
                if not saved.get("void"):
                    request(f"/api/sessions/completed/{sid}/void","POST",{"reason":"Mock acceptance cleanup"})
            except urllib.error.HTTPError as error:
                if error.code != 404:
                    raise
    if cid:
        request(f"/api/customers/{cid}/archive","POST")

printer = request("/api/printer/health")
assert printer["source"] == "physical_snmp"
print("=== PHYSICAL XEROX DIAGNOSTICS ===")
print(json.dumps(printer, ensure_ascii=False, indent=2))
if not printer["online"]:
    print("Physical printer unavailable; hardware acceptance remains pending.")
elif not printer["supplies"]:
    print("Counters reachable; supplies unsupported/unverified.")
else:
    print("Physical printer and reported supply rows received; verify displayed values.")
html = request("/",raw=True).decode()
for marker in ("startService","customerPanel","navPrinter","navAdmin","serviceRateRows","renderReceipt"):
    assert marker in html
print("New workspace HTTP response: PASS")
print("=== M4.4 SERVER ACCEPTANCE PASS ===")
