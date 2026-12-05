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

See docs/STATUS.md.

Physical print calibration is pending.
Mock mode is the default development backend.
