# Latest checkpoint — 2026-12-07

The historical Saturday handover below is retained for context. **Current committed version is v1.0.0.** Physical calibration evidence and operator color-meter billing policy are in [PHYSICAL_CALIBRATION.md](PHYSICAL_CALIBRATION.md); latest status is in [STATUS.md](STATUS.md). No further physical testing requested today. To deploy after finishing any open mock session: `cd "$HOME/printdesk" && git pull --ff-only origin main && bash scripts/enable_live.sh`. Software regression and read-only smoke must pass before live operation; deployment is not yet confirmed. A3/color-copy review safeguards remain, color duplex tariffs need operator input, and direct thermal printing remains pending hardware details. Do not follow the older v0.9.0 activation procedure below for the current release.

---

# PrintDesk — Monday handover

**Prepared:** Saturday, 2026-12-05 (Europe/Budapest)  
**Resume:** Monday, 2026-12-07, at the CELLNET shop  
**Repository:** Nemeth-Tamas/PrintDesk, private, main  
**Application:** v0.9.0; last implementation/status checkpoint 68125b6716b2dd3c2e19d1081202a12abc197e3c.

## 1. Read this first

This is a handover, not a production release. The operator said to continue Monday. No further code/deployment changes were made as part of this handover. The last confirmed working browser version was v0.8.1. v0.9.0 is committed; its deployment and M5.1 acceptance output have not been supplied. Do not mark the 87 tests passed until output is received.

The user wants the assistant to edit GitHub directly and then give **one executable shell block per milestone** for the operator to run on echo1 and return the results. Fetch the actual current source before editing; do not recreate the project, rely on obsolete chat snippets or change unrelated services. Keep status documentation updated after acceptance. The operator is technically experienced and prefers concise, practical instructions.

## 2. Deployment and constraints

- Host echo1, Ubuntu 24.04, user notmikee, checkout /home/notmikee/printdesk.
- Docker Compose service/container printdesk; host 192.168.2.3:8095 -> container port 8000.
- Xerox VersaLink C7025 at 192.168.2.201, SNMP v2c port 161. Community is already configured in local .env; never commit or print it.
- SQLite /data/sessions.db in persistent Compose volume printdesk_data. Do not use docker compose down -v or delete/reset the database.
- Desired local DNS name nyomtat.ntsexp.local. A record to echo1 plus :8095 works if configured; bare HTTP hostname needs a local reverse proxy on port 80. No DNS/proxy change has been performed by the assistant.
- Operator expressly wants local HTTP only, no login, no HTTPS, no scheduled backups, no inventory, no profitability tracking. Keep on trusted internal network; optional authentication code remains dormant. Manual backup and CSV are available.
- Hungarian UI, HUF prices, Budapest local date/time. No mandatory customer identification.
- No fiscal cash-register integration; 80 mm slip is an internal print summary, not a nyugta or számla.
- Actual printer must only be read by SNMP. Never send SNMP SET or physical print jobs from automation unless the operator explicitly initiates a physical test.

## 3. What works / acceptance state

- M0–M3: SNMP discovery, mock counter adapter, persistent SQLite lifecycle, duplex-aware quantity calculation, review, pricing, student discount, automatic quotes, Hungarian dashboard, browser 80 mm print layout accepted.
- M4.1: persistent tariff settings and history/reprint, server acceptance 53 tests.
- M4.2: per-category fixed HUF discounts, live quote and completed-session statistics, 63/63 tests and server acceptance explicitly supplied.
- M4.2b: quiet polling and explicit minus-prefixed discount inputs with price previews; operator reported working.
- M4.4/M4.4a: services, optional customer profiles, CSV, manual SQLite backup, audit-preserving void, real printer diagnostics, Hungarian hex decoding, CMYK cards. Operator reported v0.8.1 working; full 77-test output not supplied.
- M5.1: v0.9.0 adds actual physical meter, elapsed timer and shortcuts, ten additional tests. **87 cumulative tests expected, not yet verified.** Start here Monday.
- M5.2/M6: physical calibration and guarded real billing integration remain pending.
- M4.3: automatic 80 mm output remains pending exact printer model and connection. Browser printing currently works.

## 4. Monday first action — verify deployment

Finish or cancel any open mock session in the browser yourself before rebuilding, especially if it is active (mock counter source identity changes on restart). Do not cancel an unknown session automatically. Run this one block on echo1:

```bash
(
set -e
cd "$HOME/printdesk"
echo "=== BEFORE ==="
git status --short --branch
git log -1 --oneline
curl -fsS http://192.168.2.3:8095/api/health || true
echo
echo "=== PULL ==="
git pull --ff-only origin main
echo "=== BUILD ==="
docker compose up -d --build --wait --wait-timeout 120
echo "=== REGRESSION ==="
for test in tests/test_*.py; do
  echo "=== $test ==="
  docker compose exec -T printdesk python - < "$test"
done
echo "=== M5.1 PHYSICAL METER ==="
python3 - <<'PY'
import json, time, urllib.request
base = "http://192.168.2.3:8095"
def get(path):
    with urllib.request.urlopen(base+path, timeout=15) as r:
        return json.load(r)
health = get("/api/health")
assert health["version"] == "0.9.0"
assert health["printer_backend"] == "mock"
for _ in range(10):
    meter = get("/api/printer/consumption")
    if (meter.get("state") or {}).get("last_success"):
        break
    time.sleep(2)
print(json.dumps(health, indent=2))
print(json.dumps(meter, indent=2, ensure_ascii=False))
assert meter["scope"] == "physical_snmp"
assert (meter.get("state") or {}).get("last_success"), "Physical baseline unavailable"
assert meter["a4_sheets"]+meter["a3_sheets"]+meter["unclassified_sheets"] == meter["sheets"]
assert meter["bw"]+meter["color"] == meter["impressions"]
with urllib.request.urlopen(base+"/", timeout=10) as r:
    html = r.read().decode()
for marker in ("meterMetrics","renderMeter","updateElapsed","sessionElapsed",'event.key==="F2"','event.key==="F4"'):
    assert marker in html
print("=== M5.1 SERVER ACCEPTANCE PASS ===")
PY
)
```

If already deployed, the command is still safe after finishing an open session; it preserves the volume. If version has advanced, inspect actual source rather than blindly weakening the version assertion. If a test fails stop and fix that milestone. Optional separate shop HTTP acceptance: docker compose exec -T printdesk python - < tests/check_http_shop.py (creates and then voids a synthetic test sale and archives its customer; requires no open session).

Verify Statisztika shows actual usage separately from mock totals, last successful reading, and monitoring start. Verify F2 start, F3 service-only start, F4 stop with confirmation, F8 latest summary print, and no shortcuts when editing fields. Meter runs independently every 60 seconds by default, configurable PRINTDESK_METER_INTERVAL=15..3600. No extra container.

## 5. Monday physical calibration — next after M5.1

**Do not enable billing by merely setting PRINTER_BACKEND=snmp.** The current HTTP session router intentionally rejects nonmock operation. Physical meter and diagnostics already read real hardware while billing stays mock. First collect evidence with controlled physical jobs. Avoid concurrent print/copy output. Ensure the device is idle before baseline and after each job; check two snapshots agree (ignore timestamps). Record actual sheets, sides and color, including whether the blank reverse side was physically printed.

For each baseline/after sample use:
```bash
cd "$HOME/printdesk"
docker compose exec -T printdesk python -m app.printer.sheets
```
This reads 29 values, no printer write. Save raw JSON or paste it into chat together with the exact job name and expected physical output. Take snapshots before and after each distinct job; do not batch all jobs into one delta. A future assistant may create a small calibration harness under docs/tests to save paired samples and compare automatically. Do not invent results.

Suggested minimal matrix (operator initiates jobs manually):

| Job | Expected sheets | Expected impressions | Expected duplex sheets |
|---|---:|---:|---:|
| A4 B/W simplex, 2 pages | 2 | 2 | 0 |
| A4 B/W duplex, 4 printed sides | 2 | 4 | 2 |
| A4 B/W duplex, odd 3-page document | 2 | 3 | normally 1; verify device behavior |
| A4 color simplex, 1 genuinely colored page | 1 | 1 | 0 |
| A4 color duplex, 2 genuinely colored sides | 1 | 2 | 1 |
| A3 B/W simplex | 1 | 1 | 0 |
| A3 B/W duplex | 1 | 2 | 1 |
| A3 color simplex | 1 | 1 | 0 |
| A3 color duplex | 1 | 2 | 1 |
| Copy A4 B/W simplex | 1 | 1 | 0 |
| Copy A4 B/W duplex, two printed sides | 1 | 2 | 1 |

If practical, separately test color copying, A3 copying, mixed B/W+color sides on one sheet, auto-color versus explicit monochrome, odd duplex color job, cancellation/misprint and mixed A4/A3 job. Scan-only should not affect paper counters. Tests may consume toner/paper; use minimal documents. Expected counts are hypotheses, not observed hardware behavior. Treat mixed or unexpected classifications as review-required, not automatically billable. Verify idle/status OID and counter settling duration using actual jobs. Check whether 60-second polling interferes with energy-saving sleep.

Last observed idle hardware baseline on Saturday: impressions 425065, black 414619, color 10446, large 2516 (black 1991, color 525), A4-equivalent 427581; sheets 350189, duplex 74871. These are historical reference only, never Monday's assumed starting baseline.

## 6. Counter mapping and caveats

app/printer/snmp.py: BASE .1.3.6.1.4.1.253.8.53.13.2.1.6.1.20
suffixes 1 total, 33 color, 34 B/W, 43 large color, 44 large B/W, 47 total large, 200 A4-equivalent.
app/printer/sheets.py: same BASE 38 overall sheets, 39 overall duplex; printing suffixes 7,8,9,10,15,16,29,30,31,32; COPY_BASE .1.3.6.1.4.1.253.8.53.13.2.1.6.103.20 suffixes 3,4,5,6,15,16,25,26,27,28.
Each print/copy group is bw impressions, bw sheets, bw duplex, bw large sheets, total sheets, total duplex, color impressions, color sheets, color duplex, color large sheets, in that order.
Large=A3 and ordinary=A4 are assumptions. Lifetime totals have small discrepancies; use delta reconciliation, not naive division. Size/duplex overlap can be underdetermined: use bounds max(0,duplex+large-sheets)..min(duplex,large) and require manual review if ambiguous. Color/mono classification may differ between sheet and side counters. Never automatically bill uncertain quantities. Counter decrease/reset, source change or failed reads must not silently produce a bill.

PhysicalMeter stores samples in the main database, separate from customer sessions. No backfill before first observed baseline. Cross-midnight intervals are unassigned to a day but included all-time. Gaps and resets flagged. Device identity currently host:port only; before replacement or real billing, use verified stable device identity (e.g. serial if available). Real observed sheet-count behavior may require adjustment of meter reconciliation and billing logic after calibration.

## 7. Implement guarded live billing only after evidence

Read current app/session_api.py, app/sessions.py, app/printer/sheets.py and app/static/index.html before implementing. Current mock-only routes, source IDs, history/statistics filters, UI test labels and reprint labels all need coordinated changes; simply switching backend is insufficient. Prefer explicit opt-in calibration/production enablement, source identity bound to actual hardware, separate test and live records/reports, no mock simulation routes in live mode, stable idle-aware baseline/final reads, explicit operator confirmation and fail-closed counter ambiguity handling. Preserve service-only transactions even if printer offline. Keep test records visibly marked; never present a mock total as real revenue. Plan tests for restarts, invalid source, unsettled counters, overlapping external jobs and offline finalization. Global hardware counters cannot attribute a concurrent third-party job to a customer; operator must control output during a session.

## 8. Pricing / workflow requirements (do not regress)

Physical paper sheets, not printed sides, are billed. HUF base rates A4 B/W 50 simplex /60 duplex; A3 B/W 70/80; A4 color simplex 500; A3 color simplex 1000; color duplex unset until operator supplies rate. A4 B/W volume reduction 5 Ft/lap at 10 sheets, 10 at 25; A4 color 100 at 10, 200 at 25. Groups size+color, simplex+duplex combined for thresholds. Applies to every sheet in that group. A3 tiers unconfigured. Custom amount is HUF reduction from base, replaces volume in that group, blank auto, zero no volume; floor zero. Student 15% competes per line, no stacking, final integer HUF half-up. Saved optional customer profiles prefill editable discounts. Existing checkout snapshots immutable. No discount on services. Scan default free 0 Ft (unless saved override); manually entered scan quantity/price, A4/A3 lamination, binding, custom item. Other service rates not guessed. Walk-in without customer selection works. Browser drafts are not persisted until checkout. Void reason mandatory, original record retained, excludes revenue not actual paper, not fiscal storno.

## 9. Thermal printer and other remaining tasks

Ask operator at shop for exact 80 mm make/model, interface (USB to Windows, USB to echo1, Ethernet/Wi-Fi), printer queue name and whether cutter supported. Current 80 mm browser summary is good and includes test labels. Prefer actual supported transport: TCP ESC/POS if network device supports it, CUPS if Linux queue, or small local Windows agent/shared queue if USB Windows. Do not guess ESC/POS support or send blind bytes. Preserve checkout before printing; record print attempt separately, no automatic retry after uncertain delivery, explicit reprint. Automatic/manual/disabled selectable if needed. No fiscal integration. Physical test of paper width, Hungarian glyphs, cutter and failure recovery pending.

Printer-health verified Saturday screenshots: toner K63/C24/M33/Y59%, cyan reorder, drums K88 and other three 61%, maintenance R5–R8 OK on Xerox UI. Values will change. Current page decodes UTF-8 hex strings, groups supplies, displays local 25% threshold separately from actual alerts, and uses reference part numbers rather than live installed-part IDs. No need to overbuild admin or reports.

## 10. Repository map

- app/main.py: app startup, physical meter lifespan, hardware health and counters endpoints.
- app/printer/{snmp,sheets,backend,health,meter}.py: live adapters, simulator, diagnostics, physical usage.
- app/sessions.py: persistent sessions, tariffs, customers, voids, statistics.
- app/pricing.py and app/shop.py: pricing, discount tiers, validated services.
- app/session_api.py: HTTP guards and lifecycle, history, administration/export.
- app/static/index.html: Hungarian single-page UI and 80 mm layout.
- tests/test_*.py: regression suite, run each within container via stdin.
- tests/check_http_shop.py: optional synthetic HTTP acceptance.
- docs/STATUS.md: milestone chronology and detailed notes.
- .env.example: safe config defaults; actual .env ignored.
- compose.yaml: persistent volume, LAN binding; do not disrupt other echo1 apps.

**New chat starter:** "Continue CELLNET PrintDesk from Nemeth-Tamas/PrintDesk main, read docs/HANDOVER.md and docs/STATUS.md. Start with M5.1 deployment acceptance if not yet verified, then physical Xerox calibration. Edit GitHub directly; one executable command block per milestone. Keep billing mock until physical evidence."
