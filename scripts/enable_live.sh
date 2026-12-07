#!/usr/bin/env bash
# Explicit operator activation. No print jobs or live sales are created.
set -euo pipefail
cd "$(dirname "$0")/.."
base="http://192.168.2.3:8095"
check_idle() {
  curl -fsS --max-time 10 "$base/api/sessions/current" | python3 -c 'import json,sys; assert json.load(sys.stdin)["session"] is None, "Finish or cancel the open session first"'
}
check_idle
echo "=== BUILD LIVE-CAPABLE IMAGE ==="
docker compose build printdesk
echo "=== SOFTWARE-ONLY REGRESSION ==="
docker compose run --rm --no-deps -T --entrypoint sh -v "$PWD/tests:/tmp/printdesk-tests:ro" printdesk -c 'set -e; for t in /tmp/printdesk-tests/test_*.py; do echo "=== $t ==="; python - < "$t"; done'
check_idle
echo "=== ENABLE LIVE BILLING ==="
backup="$(mktemp "$HOME/.printdesk-env-pre-live.XXXXXX")"
cp .env "$backup"
chmod 600 "$backup"
echo "Local configuration backup: $backup"
python3 - <<'PY'
from pathlib import Path
import re
p = Path(".env")
data = p.read_text()
for key, value in {"PRINTER_BACKEND":"snmp","PRINTDESK_LIVE_BILLING":"1"}.items():
    pattern = rf"(?m)^[ \t]*(?:export[ \t]+)?{key}[ \t]*=.*$"
    data = re.sub(pattern, "", data)
    data = data.rstrip() + "\n" + key + "=" + value + "\n"
p.write_text(data)
PY
rollback() {
  echo "Live startup/read-only check failed. Restoring previous configuration."
  cp "$backup" .env
  docker compose up -d --wait --wait-timeout 120 || true
}
if ! docker compose up -d --wait --wait-timeout 120; then
  rollback
  exit 1
fi
if ! python3 - <<'PY'
import json, urllib.request, urllib.error
base = "http://192.168.2.3:8095"
def get(path):
    with urllib.request.urlopen(base+path,timeout=20) as r:
        return json.load(r)
h=get("/api/health")
assert h["version"]=="1.0.0" and h["printer_backend"]=="snmp" and h["live_billing"] is True
assert get("/api/sessions/current")["session"] is None
assert get("/api/statistics")["scope"]=="completed_live_sessions"
assert get("/api/printer/counters")["backend"]=="snmp"
assert get("/api/pricing/defaults")["currency"]=="HUF"
assert "sessions" in get("/api/sessions/completed")
# Confirm simulator is rejected, with a zero-output request even on a defective implementation.
req=urllib.request.Request(base+"/api/mock/advance", data=b"{}",method="POST",
    headers={"X-PrintDesk-Action":"1","Content-Type":"application/json"})
try:
    urllib.request.urlopen(req,timeout=10)
except urllib.error.HTTPError as e:
    assert e.code==403,e.code
else:
    raise AssertionError("Simulation endpoint was not blocked")
print(json.dumps(h,indent=2))
print("=== LIVE MODE READ-ONLY ACCEPTANCE PASS ===")
PY
then
  rollback
  exit 1
fi
echo "=== PRINTDESK LIVE ENABLED; NO PRINT JOBS SENT ==="
