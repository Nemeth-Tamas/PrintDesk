# Development status

## Completed

- [x] M0: SNMP counter discovery
- [x] M1.1: Deployment environment verification

## In progress

- [ ] M1.2: Repository initialization
- [ ] M1.3: Docker application scaffold
- [ ] M1.4: SNMP printer adapter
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
