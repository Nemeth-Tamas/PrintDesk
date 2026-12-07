import os
import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import date
import base64
import binascii
import hmac
from dataclasses import asdict
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pathlib import Path

from app.printer.backend import create_printer
from app.session_api import session_router
from app.printer.snmp import PrinterError
from app.printer.health import hardware_health
from app.printer.meter import PhysicalMeter

VERSION = "1.0.0"
printer = create_printer()
BACKEND = os.getenv("PRINTER_BACKEND", "mock")
LIVE_ENABLED = BACKEND == "snmp" and os.getenv("PRINTDESK_LIVE_BILLING", "0") == "1"
AUTH_USER = os.getenv("PRINTDESK_AUTH_USER", "")
AUTH_PASSWORD = os.getenv("PRINTDESK_AUTH_PASSWORD", "")
if bool(AUTH_USER) != bool(AUTH_PASSWORD):
    raise RuntimeError("Both PrintDesk authentication settings must be configured")
if AUTH_USER and (":" in AUTH_USER or len(AUTH_PASSWORD) < 12):
    raise RuntimeError("Invalid PrintDesk authentication settings")

DB_PATH = os.getenv("PRINTDESK_DB", "/data/sessions.db")
METER_INTERVAL = int(os.getenv("PRINTDESK_METER_INTERVAL", "60"))
if not 15 <= METER_INTERVAL <= 3600:
    raise RuntimeError("Invalid physical meter interval")
METER_SOURCE = os.getenv("PRINTER_HOST", "unconfigured") + ":" + os.getenv("PRINTER_PORT", "161")
meter = PhysicalMeter(DB_PATH, METER_SOURCE, METER_INTERVAL)


@asynccontextmanager
async def lifespan(app):
    stop = asyncio.Event()
    async def monitor():
        while not stop.is_set():
            try:
                await asyncio.to_thread(meter.sample)
            except Exception:
                logging.getLogger("printdesk.meter").exception("Physical meter sample failed")
            try:
                await asyncio.wait_for(stop.wait(), timeout=METER_INTERVAL)
            except asyncio.TimeoutError:
                pass
    task = asyncio.create_task(monitor())
    try:
        yield
    finally:
        stop.set()
        await task


app = FastAPI(
    lifespan=lifespan,
    title="CELLNET PrintDesk",
    version=VERSION,
)
app.include_router(session_router(printer, BACKEND, DB_PATH, live_enabled=LIVE_ENABLED))


@app.middleware("http")
async def access_control(request: Request, call_next):
    if AUTH_USER and request.url.path != "/api/health":
        valid = False
        header = request.headers.get("authorization", "")
        try:
            scheme, encoded = header.split(" ", 1)
            if scheme.lower() == "basic":
                decoded = base64.b64decode(encoded, validate=True)
                valid = hmac.compare_digest(decoded, (AUTH_USER + ":" + AUTH_PASSWORD).encode("utf-8"))
        except (ValueError, binascii.Error):
            pass
        if not valid:
            return JSONResponse({"detail":"Authentication required"}, status_code=401,
                                headers={"WWW-Authenticate": 'Basic realm="PrintDesk", charset="UTF-8"',
                                         "Cache-Control":"no-store"})
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "service": "printdesk",
        "auth_enabled": bool(AUTH_USER),
        "version": VERSION,
        "printer_backend": BACKEND,
        "live_billing": LIVE_ENABLED,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/api/printer/counters")
def printer_counters():
    try:
        snapshot = printer.read()
    except PrinterError:
        raise HTTPException(status_code=503, detail="Printer counters unavailable") from None
    return {
        "backend": os.getenv("PRINTER_BACKEND", "mock"),
        "counters": asdict(snapshot),
    }


@app.get("/api/printer/consumption")
def physical_consumption(day: date | None = None):
    return meter.report(day.isoformat() if day else None)


@app.get("/api/printer/health")
def printer_health():
    return hardware_health()


@app.get("/", response_class=FileResponse)
def dashboard():
    return FileResponse(
        Path(__file__).parent / "static" / "index.html",
        media_type="text/html",
        headers={"Cache-Control": "no-store"},
    )
