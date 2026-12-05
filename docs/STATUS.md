# Development status

## Completed

- [x] M0: SNMP counter discovery
- [x] M1.1: Deployment environment verification

## In progress

- [x] M1.2: Repository initialization
- [x] M1.3: Docker application scaffold
- [x] M1.4: SNMP printer adapter (5/5 tests and live Docker-to-Xerox read passed)
- [x] M1.5: Mock printer adapter (11/11 cumulative tests, mixed simulation and API read passed)

## Upcoming

- [x] M2: Session engine and persistence (mock mode accepted)
  - [x] M2.1: SQLite state machine (20/20 cumulative tests and persistent mixed-session simulation passed)
  - [x] M2.1a: Duplex/sheet counter discovery (all 23 queried values returned)
  - [x] M2.1b: Extended 29-counter snapshot and sheet allocation (27/27 tests and live counter verification passed)
  - [x] M2.1c: Sheet-aware session persistence and simulator (34/34 tests and duplex persistence passed)
  - [x] M2.2: HTTP session lifecycle, counter-source identity and finalization safeguards (38/38 tests and HTTP acceptance passed)
- [x] M3: Pricing engine and Hungarian dashboard (mock mode accepted)
  - [x] M3.1: Pricing engine, quote and persistent checkout (48/48 tests and HTTP checkout passed)
  - [x] M3.2: Hungarian operator dashboard and per-session editable rates (48/48 tests, browser lifecycle and 80 mm print preview passed)
  - [x] M3.2a: Automatic quote validation and enhanced thermal slip (48/48 tests and operator acceptance passed)
- [ ] M4: History, statistics and CSV export
  - [x] M4.1: Persistent tariff settings and completed-session reprint (53/53 tests and server acceptance; full browser tariff/reprint verification pending)
  - [x] M4.2: Live estimate, volume discounts and paper statistics (v0.7.1; 63/63 tests and server acceptance passed; operator identified visual refinements)
  - [ ] M4.2b: Stable polling and clear custom discount controls (v0.7.2; acceptance pending)
  - [ ] M4.2a: CSV export, extended reporting and operator shortcuts
- [ ] M4.3: Dedicated 80 mm thermal printer integration and physical acceptance
- [ ] M5: Live read-only printer integration
- [ ] M6: Physical printing acceptance tests

## Known limitations

- Large impressions assumed to represent A3.
- Physical impression counting not yet calibrated.
- Printer idle detection not yet validated.
- Customer sessions use global printer counters.
- No production billing until calibration passes.

## SNMP snapshot adapter

The read-only v2c adapter uses one GET request for seven counters, with base OID `.1.3.6.1.4.1.253.8.53.13.2.1.6.1.20` and suffixes `1, 33, 34, 43, 44, 47, 200` in that order. The sample values reconcile total and large impressions. A4-equivalent values are retained for diagnostics, not used as physical impression counts. The adapter rejects incomplete, nonnumeric or inconsistent snapshots. Community configuration is local and must not be committed.

Acceptance: execute `docker compose exec -T printdesk python - < tests/test_snmp.py` and explicitly read the live printer with `docker compose exec -T printdesk python -m app.printer.snmp` after setting local SNMP configuration. The application stays in mock mode until later integration. No physical print or billing validation is claimed.

## Mock printer and backend selection

`app/printer/backend.py` provides a shared `read()` interface, a thread-safe in-memory simulator seeded with the observed Xerox snapshot, explicit offline/recovery simulation, and a factory selecting `mock` or `snmp` from configuration. Mock counters reset on process restart; do not use mock sessions for billing. The simulator assumes one extra A4-equivalent per large impression. API `GET /api/printer/counters` returns the configured backend and current snapshot, or HTTP 503 on a printer read failure. No simulator mutation is exposed over HTTP. The default deployment remains mock. M1.5 acceptance requires both unit test suites and successful mock API read on echo1.

## Session persistence (M2.1)

`app/sessions.py` stores raw baseline, last-observed and ending snapshots plus derived quantities in SQLite. An immediate write transaction and partial unique index enforce one open session across connections. States implemented: active, review, cancelled; completed is reserved for pricing/checkout. Explicit cancellation retains the audit record. Stale IDs, source changes, counter regression and inconsistent deltas reject transitions; failed reads leave the previous record intact. `stop()` is a low-level freeze operation, not a printer idle guarantee. Physical finalization checks are deferred to M2.2/M5. Counter stream identity is passed by the caller; a future API must give each volatile mock instance a fresh identity and use a verified stable device identity for hardware. The engine is not yet attached to the HTTP application. Acceptance: rebuild and run `docker compose exec -T printdesk python - < tests/test_sessions.py` plus existing suites. Tests use temporary SQLite databases and never contact the printer.

## Duplex pricing requirement (M2.1a)

Confirmed A4 monochrome tariff is per physical sheet: 50 HUF simplex, 60 HUF duplex. Do not equate impressions with billable sheets. The original Xerox walk exposes overall sheets/duplex at value OID prefix `.1.3.6.1.4.1.253.8.53.13.2.1.6.1.20` suffixes 38,39; black printed impressions/sheets/duplex/large sheets at 7,8,9,10; printed sheets/duplex at 15,16; color printed impressions/sheets/duplex/large sheets at 29,30,31,32. Copy counters use `.1.3.6.1.4.1.253.8.53.13.2.1.6.103.20` suffixes 3,4,5,6 (black), 15,16 (all sheets/duplex), 25,26,27,28 (color). Initial lifetime total 425065 impressions vs 350189 sheets + 74871 duplex = 425060, a difference of 5; do not enforce equality on absolute lifetime readings. Color-specific sheet/impression counts also differ, potentially due to mixed-color classification. Large sheets and duplex sheets are separate marginals, not an exact size-by-duplex cross-tab. Collect raw counters and derive only unambiguous session counts; for ambiguous jobs require operator allocation or verified job-level metadata. Keep rates configurable and preserve impression counts for auditing. Physical calibration pending (including mixed color, odd-length duplex, and A3 duplex). M2.2 deferred until sheet-count model is addressed. No pricing code changes yet.

## Sheet-aware adapter (M2.1b)

`app/printer/sheets.py` reads the original seven impression counters plus 22 additional overall/print/copy counters in one GET. `BillingSnapshot` preserves raw data; `sheet_summary()` computes session deltas and feasible A3-duplex allocation bounds independently for print/copy and black/color sheet groups. Exact allocation is produced only when the sheet marginals uniquely determine it. Ambiguous allocations are not guessed; inconsistent impression or sheet classifications generate review warnings. Counter decreases and impossible subsets raise errors. The model intentionally does not assume mixed-color sheet classification is equivalent to per-side classification, or use large impression deltas to force a duplex allocation before calibration. Existing session API/model is unchanged; extended snapshots are not yet persisted in sessions, and mock mode is unchanged. Acceptance: all four test suites (27 tests), followed by `docker compose exec -T printdesk python -m app.printer.sheets` for a read-only live check. Physical calibration and billing remain pending.

## Sheet-aware sessions (M2.1c)

Both printer backends now expose `read_billing()`. Mock `advance_sheets()` accepts simplex and duplex counts separately by size and color, and a printing/copying service; each simulated duplex sheet has two impressions of the same color. Legacy `advance()` remains compatible and simulates simplex only. `SessionEngine(..., sheet_aware=True)` saves nested 29-counter snapshots in existing SQLite JSON fields and exposes a derived `sheet_summary` alongside legacy impression quantities. Source and snapshot-format changes reject active-session capture; old impression-only records remain readable. The sheet-aware option must be enabled when wiring the HTTP session engine. No pricing, idle detection or production billing is enabled. Acceptance: all five test suites (34 tests) including `tests/test_sheet_sessions.py`. Mock state is still volatile; a new mock source identity is required after a process restart.

## Session HTTP API (M2.2)

Version 0.3.0 exposes mock-only current/start/observe/stop/cancel and simulator advance endpoints, using `/data/sessions.db` (overridable via PRINTDESK_DB). Every mutating request requires `X-PrintDesk-Action: 1` as a basic cross-origin form submission safeguard; it is not authentication. Mock process identity changes on restart, preventing active sessions from silently continuing with reset mock counters; cancellation remains possible. Stop requires explicit `printing_finished: true` and two identical raw counter samples separated by two seconds, excluding timestamps. A changing or unavailable counter stream rejects finalization without changing the saved active session. Stable counters do not establish physical idle; live mutation endpoints are disabled entirely until device identity and physical finalization are verified. No completed/paid transition or pricing yet. Acceptance: six regression suites (38 tests) plus HTTP lifecycle exercise in mock mode, canceling the test session after verification. Dashboard still scaffold. No production billing.

## Pricing and checkout (M3.1)

Version 0.4.0 adds eight per-sheet price categories. Defaults: A4 BW simplex/duplex 50/60, A3 BW 70/80, A4 color simplex 500, A3 color simplex 1000 HUF. Color duplex prices are unset and must be explicitly supplied for nonzero quantities. A3 and color defaults are provisional; all rates can be overridden per quote. Student discount 15%, rounded once to nearest whole HUF half-up; cash-register rounding/payment is out of scope. No prepaid discount handling. Ambiguous or inconsistent counters require all eight manually entered quantities and a reason; changing detected quantities also requires a reason. Raw snapshots stay unchanged. SQLite migration adds a nullable checkout JSON column; completion atomically persists the calculated quote and releases the open session. Duplicate completion is rejected. Mock records remain identified by mock source IDs; no real billing enabled. GET /api/pricing/defaults, POST /api/sessions/{id}/quote and /complete (same mutation header and mock guard). Quote is non-persistent; defaults are not yet editable persistently. Acceptance: seven suites (48 tests) and HTTP checkout exercise. No UI beyond scaffold, no receipt/payment integration.

## Hungarian dashboard and 80 mm output (M3.2)

Version 0.5.0 serves a self-contained responsive Hungarian dashboard with start/stop/cancel, two-second active-session polling, developer simulator controls, impression and sheet metrics, manual eight-category quantities and per-session prices, student discount, server-validated quote and checkout. Editing any quote input invalidates approval; checkout sends the approved options. No live session operations are enabled yet. A completed mock checkout can print an itemized 72 mm-wide content layout for 80 mm roll paper via the browser print dialog; select the thermal printer and 80 mm paper in its driver, disable browser headers/footers, and validate margins on hardware. Slip is explicitly marked test and non-fiscal, not a receipt or invoice. Direct or silent printing, printer protocol/connection discovery, cut control, and reprinting from persisted history are deferred. Last completed checkout is retained only in the current page; database record persists. Authentication and persistent tariff settings remain pending. Acceptance: all 48 regression tests, verify dashboard HTTP response, exercise a mock session in browser and verify print preview (no physical output necessary). No browser acceptance claimed until operator tests it.

## Dashboard refinements (M3.2a)

Operator accepted v0.5.0 dashboard, simulated print/copy lifecycle, 2300 HUF normal total, 1955 HUF student checkout, and browser print preview. Requested removal of manual quote button and more polished thermal output. v0.5.1 automatically requests a server quote 300 ms after entering review or changing quantities, rates, student flag, or correction reason. Revision checks discard stale asynchronous responses; completion stays disabled until the current inputs pass server validation. Transient network/server failures are retried; invalid prices/quantities require operator correction. The 80 mm browser slip uses a typographic CELLNET wordmark, itemized quantity/unit price, separators, prominent boxed total, discount percentage, local timestamp, short session ID, and thank-you footer. This is not an official logo or fiscal receipt; test label retained. No direct thermal connection/cutter or reprint history yet. Acceptance: 48 regression tests, verify v0.5.1, check automatic recalculation and print preview in browser, including an invalid input case. Physical print acceptance pending.

## Persistent tariff settings and history (M4.1)

Version 0.6.0 adds Pult / Előzmények / Árlista navigation, larger primary controls and clearer counter emphasis. SQLite settings table persists the eight default tariffs; PUT /api/pricing/defaults validates and merges rate updates transactionally. Session quotes use saved defaults plus explicit overrides. Existing completed checkout JSON stays immutable. GET /api/sessions/completed and GET /api/sessions/completed/{id} retrieve only completed mock-source records with stored checkout data. History supports pagination and browser reprinting using saved data, including after reload. Existing test records are retained and labeled TESZT. Price changes do not alter open review inputs or historical totals; a new review loads current cached defaults. Color duplex rates remain unset unless configured. Acceptance: 53 tests, verify persistent settings after reopening database, browse and reprint an existing test record, verify a newly simulated session uses edited defaults. No statistics/export, real billing, authentication or direct thermal output yet. Keep on trusted internal network.

## Live estimate, discounts and paper statistics (M4.2)

Version 0.7.0 adds server-derived active-session estimates from the last observed counters, a student toggle carried into the current review in the same browser, persistent configurable volume discount tiers (empty by default), and daily/all-time Budapest-date statistics for completed mock transactions. Volume thresholds use billable physical sheets, the highest qualifying tier applies to the whole subtotal, and the best of student or volume discounts wins without stacking. Percentages must increase with unique thresholds. Historic checkout JSON preserves rates, tiers and effective discount. UI submits expected_total on completion to reject changed totals; legacy API clients may omit it. Statistics distinguish raw captured physical sheets from corrected billed sheets, count A4/A3 size marginals where reconcilable, and exclude cancelled/unfinished/out-of-session output. Missing measurements are flagged. They are NOT total device consumption or real revenue. Existing thermal slips display effective discount type, including volume. Estimates unavailable on ambiguity, unset rates or errors; live physical operations remain disabled. Seven new unit tests (60 cumulative); browser and server acceptance pending. CSV export and direct thermal printer integration remain pending. Preferred thermal integration: server-side local print queue/CUPS or restricted ESC/POS adapter depending on device model, connection and protocol; USB Windows-only requires a local agent or shared queue. Persist print attempts separately from checkout and support explicit reprints, no blind retries after ambiguous delivery. No device chosen or print transport implemented yet.

## Per-type HUF discounts (v0.7.1, supersedes v0.7.0 percentage tiers)

Operator described A4 B/W reductions of 5 HUF at 10 pages, 10 HUF at 25 pages, and discretionary reductions such as 20 HUF for regular customers; color reductions 100 HUF at 10 and 200 HUF at 25, discretionary up to 400 HUF. Implementation assumption: threshold counts billable physical sheets, simplex and duplex combined within each size/color family, applies the selected unit reduction to every sheet in that family. Four independent ladders; initial A4 tiers seeded, A3 empty. Custom per-group reduction overrides the automatic volume reduction (zero disables that reduction); rates are floored at zero. Student 15% competes per line with the chosen flat reduction, never stacks, rounded once at final HUF total. The review UI exposes custom inputs, effective per-sheet discounts and aggregate saved discount. Live estimates use automatic tiers and student toggle only; custom prices entered in review. New settings key unit_discount_tiers preserves any old percentage settings without activating/converting them. Existing checkout snapshots and receipts retain stored totals, including legacy percentage discounts. Color duplex base rates remain unset unless configured. All mock-only; 63 cumulative regression tests expected, plus HTTP/browser acceptance. Bulk all-units tiers can make a larger order cheaper at a threshold; intentional pending operator confirmation. No fiscal integration or direct thermal output yet.

## Stable polling and custom-discount UX (v0.7.2)

Operator reported periodic visual jumpiness and confusion between a target unit price and a HUF reduction. The likely causes were polling via the foreground action wrapper (temporarily disabling all controls), blanking live price before every estimate, and clearing totals/details during quote recalculation. Background polling now has independent in-flight and action-revision guards, retains displayed counters and estimate until a result arrives, skips review, avoids rewriting unchanged counter text/visibility, and discards results superseded by a foreground action. Connection errors mark stale counters rather than inserting a transient error panel. Review keeps the last approved total visibly dimmed while recalculating; completion remains disabled until new server validation. Invalid results clear total. Four custom discount controls now have a visible minus prefix, explicit Ft/lap engedmény suffix, and immediate original-to-effective simplex/duplex price preview (including the selected student discount), with blank meaning automatic and zero replacing volume with no flat reduction. Pricing backend unchanged: custom replaces volume for that group, student competes without stacking. No browser timing measurement performed; verify focus, button stability, totals, and custom labels on actual operator browser. Expected 63 regression tests unchanged. Physical hardware and thermal integration still pending.
