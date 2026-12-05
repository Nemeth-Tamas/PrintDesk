# CELLNET PrintDesk

Internal, self-hosted print session tracking and pricing
application for CELLNET Kft.

## Objectives

- Read Xerox hardware impression counters via SNMP.
- Track customer printing and copying sessions.
- Distinguish A4/A3 and monochrome/color impressions.
- Calculate customer prices in HUF.
- Support manual corrections and discounts.
- Persist sessions and transaction history.
- Provide a Hungarian-language web interface.
- Operate without external cloud dependencies.

## Stack

- Python / FastAPI
- Net-SNMP
- SQLite
- HTML / CSS / JavaScript
- Docker Compose

## Deployment

- Host: echo1
- HTTP port: 8095
- Printer: Xerox VersaLink C7025
- Timezone: Europe/Budapest

## Development status

- [Monday handover / resume instructions](docs/HANDOVER.md)
- [Milestones and detailed implementation status](docs/STATUS.md)

Current committed application: v0.9.0. M5.1 deployment acceptance is pending. Physical print calibration and guarded real billing remain pending; mock mode is the default billing backend. Read-only printer diagnostics and consumption monitoring are independent of billing.
