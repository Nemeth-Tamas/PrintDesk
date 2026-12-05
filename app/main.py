import os
from dataclasses import asdict
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pathlib import Path

from app.printer.backend import create_printer
from app.session_api import session_router
from app.printer.snmp import PrinterError

VERSION = "0.7.2"
printer = create_printer()

app = FastAPI(
    title="CELLNET PrintDesk",
    version=VERSION,
)
app.include_router(session_router(printer, os.getenv("PRINTER_BACKEND", "mock"),
                                  os.getenv("PRINTDESK_DB", "/data/sessions.db")))


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "service": "printdesk",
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


@app.get("/", response_class=FileResponse)
def dashboard():
    return FileResponse(
        Path(__file__).parent / "static" / "index.html",
        media_type="text/html",
        headers={"Cache-Control": "no-store"},
    )
