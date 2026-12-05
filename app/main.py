import os
from dataclasses import asdict
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse

from app.printer.backend import create_printer
from app.session_api import session_router
from app.printer.snmp import PrinterError

VERSION = "0.3.0"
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


@app.get("/", response_class=HTMLResponse)
def dashboard():
    return """
    <!DOCTYPE html>
    <html lang="hu">
    <head>
        <meta charset="utf-8">
        <meta name="viewport"
              content="width=device-width, initial-scale=1">
        <title>CELLNET PrintDesk</title>
        <style>
            body {
                font-family: system-ui, sans-serif;
                background: #101218;
                color: #e8eaf0;
                display: grid;
                place-items: center;
                min-height: 100vh;
                margin: 0;
            }
            main {
                padding: 32px;
                background: #1b1e27;
                border: 1px solid #303541;
                border-radius: 16px;
                text-align: center;
            }
            .status { color: #4ade80; }
            small { color: #9ca3af; }
        </style>
    </head>
    <body>
        <main>
            <h1>CELLNET PrintDesk</h1>
            <p>Xerox VersaLink C7025</p>
            <p class="status">A szolgáltatás működik</p>
            <p>Fejlesztői üzemmód</p>
            <small>v0.3.0</small>
        </main>
    </body>
    </html>
    """
