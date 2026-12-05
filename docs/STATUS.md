# Development status

## Completed

- [x] M0: SNMP counter discovery
- [x] M1.1: Deployment environment verification

## In progress

- [x] M1.2: Repository initialization
- [x] M1.3: Docker application scaffold
- [x] M1.4: SNMP printer adapter (5/5 tests and live Docker-to-Xerox read passed)
- [ ] M1.5: Mock printer adapter (implemented; acceptance pending)

## Upcoming

- [ ] M2: Session engine and persistence
- [ ] M3: Pricing engine and Hungarian dashboard
- [ ] M4: History, statistics and CSV export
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
