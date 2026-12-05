# Development status

## Completed

- [x] M0: SNMP counter discovery
- [x] M1.1: Deployment environment verification

## In progress

- [x] M1.2: Repository initialization
- [x] M1.3: Docker application scaffold
- [ ] M1.4: SNMP printer adapter (implemented; echo1 acceptance pending)
- [ ] M1.5: Mock printer adapter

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
