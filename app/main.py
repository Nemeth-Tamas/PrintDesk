import os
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

VERSION = "0.8.1"
printer = create_printer()
AUTH_USER = os.getenv("PRINTDESK_AUTH_USER", "")
AUTH_PASSWORD = os.getenv("PRINTDESK_AUTH_PASSWORD", "")
if bool(AUTH_USER) != bool(AUTH_PASSWORD):
    raise RuntimeError("Both PrintDesk authentication settings must be configured")
if AUTH_USER and (":" in AUTH_USER or len(AUTH_PASSWORD) < 12):
    raise RuntimeError("Invalid PrintDesk authentication settings")

app = FastAPI(
    title="CELLNET PrintDesk",
    version=VERSION,
)
app.include_router(session_router(printer, os.getenv("PRINTER_BACKEND", "mock"),
                                  os.getenv("PRINTDESK_DB", "/data/sessions.db")))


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
        "printer_backend": os.getenv("PRINTER_BACKEND", "mock"),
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
