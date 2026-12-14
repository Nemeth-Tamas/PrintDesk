"""Explicitly gated live and mock session lifecycle."""
from dataclasses import asdict
from datetime import date
from contextlib import closing
import csv
import io
import sqlite3
import tempfile
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Header, Depends
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from app.printer.backend import MockPrinter
from app.printer.snmp import PrinterError, SNMPPrinter
from app.sessions import SessionEngine, SessionConflict
from app.pricing import PricingError


class ConfirmStop(BaseModel):
    model_config = ConfigDict(extra="forbid")
    printing_finished: Literal[True]


class Simulation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    a4_bw: int = Field(default=0, ge=0, le=10000)
    a4_color: int = Field(default=0, ge=0, le=10000)
    a3_bw: int = Field(default=0, ge=0, le=10000)
    a3_color: int = Field(default=0, ge=0, le=10000)
    a4_bw_duplex: int = Field(default=0, ge=0, le=10000)
    a4_color_duplex: int = Field(default=0, ge=0, le=10000)
    a3_bw_duplex: int = Field(default=0, ge=0, le=10000)
    a3_color_duplex: int = Field(default=0, ge=0, le=10000)
    service: Literal["printing", "copying"] = "printing"


class ServiceItem(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    kind: str
    name: str = Field(default="", max_length=120)
    quantity: int = Field(ge=1, le=100000)
    rate: int | None = Field(default=None, ge=0, le=1000000)


class CustomerOptions(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str = Field(min_length=1, max_length=100)
    discounts: dict[str, int] = Field(default_factory=dict)
    note: str = Field(default="", max_length=500)


class VoidOptions(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    reason: str = Field(min_length=1, max_length=500)


class CheckoutOptions(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    quantities: dict[str, int] | None = None
    rates: dict[str, int | None] | None = None
    student: bool = False
    custom_discounts: dict[str, int] | None = None
    reason: str = Field(default="", max_length=500)
    classification_confirmed: bool = False
    customer_id: str | None = Field(default=None, max_length=64)
    items: list[ServiceItem] = Field(default_factory=list, max_length=50)


class CompleteOptions(CheckoutOptions):
    expected_total: int | None = Field(default=None, ge=0)


class VolumeTier(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    group: Literal["a4_bw", "a4_color", "a3_bw", "a3_color"]
    min_sheets: int
    off_huf: int


class VolumeSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    tiers: list[VolumeTier] = Field(max_length=60)


class TariffSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    rates: dict[str, int | None]


def session_router(printer, backend, db_path, *, live_enabled=False):
    router = APIRouter(prefix="/api")
    mock = backend == "mock" and isinstance(printer, MockPrinter)
    live = backend == "snmp" and isinstance(printer, SNMPPrinter) and live_enabled
    enabled = mock or live
    engine = SessionEngine(db_path, printer, f"{'live' if live else 'mock'}:{uuid4()}", sheet_aware=True)

    def billing_enabled():
        if not enabled:
            raise HTTPException(403, "Live sessions require explicit activation")

    def mutation_guard(x_printdesk_action: Literal["1"] = Header(...)):
        billing_enabled()

    def call(function, *args, **kwargs):
        try:
            return function(*args, **kwargs)
        except PricingError as exc:
            raise HTTPException(422, str(exc)) from None
        except SessionConflict as exc:
            raise HTTPException(409, str(exc)) from None
        except PrinterError as exc:
            raise HTTPException(503, str(exc)) from None

    @router.get("/sessions/current")
    def current():
        billing_enabled()
        row = call(engine.current)
        return {
            "session": row,
            "source_matches": row is None or row["source_id"] == engine.source_id,
            "backend": backend,
        }

    @router.post("/sessions/start", status_code=201, dependencies=[Depends(mutation_guard)])
    def start():
        return call(engine.start)

    @router.post("/sessions/service", status_code=201, dependencies=[Depends(mutation_guard)])
    def service_start():
        return call(engine.start_service)

    @router.get("/services")
    def services():
        billing_enabled()
        return {"catalog": call(engine.catalog)}

    @router.put("/services", dependencies=[Depends(mutation_guard)])
    def update_services(options: TariffSettings):
        return {"catalog": call(engine.set_catalog, options.rates)}

    @router.get("/customers")
    def customers():
        billing_enabled()
        return {"customers": call(engine.customers)}

    @router.post("/customers", status_code=201, dependencies=[Depends(mutation_guard)])
    def create_customer(options: CustomerOptions):
        return call(engine.save_customer, **options.model_dump())

    @router.put("/customers/{customer_id}", dependencies=[Depends(mutation_guard)])
    def update_customer(customer_id: str, options: CustomerOptions):
        return call(engine.save_customer, customer_id=customer_id, **options.model_dump())

    @router.post("/customers/{customer_id}/archive", dependencies=[Depends(mutation_guard)])
    def archive_customer(customer_id: str):
        return call(engine.archive_customer, customer_id)

    @router.post("/sessions/{session_id}/observe", dependencies=[Depends(mutation_guard)])
    def observe(session_id: str):
        if not live:
            return call(engine.observe, session_id)
        try:
            return engine.observe(session_id)
        except SessionConflict as exc:
            raise HTTPException(409, str(exc)) from None
        except PrinterError as exc:
            # Expected transient failure while a job is running. Explicitly
            # identify stale readings; never turn a failed final read into a sale.
            row = call(engine.current)
            if (not row or row["id"] != session_id or row["state"] != "active"
                    or row["source_id"] != engine.source_id):
                raise HTTPException(409, "Session changed during observation") from None
            return {**row, "observation_error": str(exc), "observation_stale": True}

    @router.post("/sessions/{session_id}/stop", dependencies=[Depends(mutation_guard)])
    def stop(session_id: str, confirmation: ConfirmStop):
        return call(engine.stop_stable, session_id)

    @router.post("/sessions/{session_id}/cancel", dependencies=[Depends(mutation_guard)])
    def cancel(session_id: str):
        return call(engine.cancel, session_id)

    @router.get("/pricing/defaults")
    def pricing_defaults():
        return {"rates": call(engine.rates), "currency": "HUF", "unit": "sheet",
                "student_discount_percent": 15}

    @router.put("/pricing/defaults", dependencies=[Depends(mutation_guard)])
    def update_pricing(options: TariffSettings):
        return {"rates": call(engine.set_rates, options.rates)}

    @router.get("/pricing/volume")
    def volume_settings():
        billing_enabled()
        return {"tiers": call(engine.tiers), "policy": "per_group_unit_huf"}

    @router.put("/pricing/volume", dependencies=[Depends(mutation_guard)])
    def update_volume(options: VolumeSettings):
        return {"tiers": call(engine.set_tiers, [t.model_dump() for t in options.tiers])}

    @router.get("/sessions/{session_id}/estimate")
    def estimate(session_id: str, student: bool = False):
        billing_enabled()
        return call(engine.estimate, session_id, student=student)

    @router.get("/statistics")
    def statistics(day: date | None = None):
        billing_enabled()
        return call(engine.statistics, day.isoformat() if day else None)

    @router.get("/sessions/completed")
    def completed(limit: int = 30, offset: int = 0):
        billing_enabled()
        if not 1 <= limit <= 100 or not 0 <= offset <= 1000000:
            raise HTTPException(422, "Invalid pagination")
        return {"sessions": call(engine.completed, limit, offset)}

    @router.get("/sessions/completed/{session_id}")
    def completed_detail(session_id: str):
        billing_enabled()
        row = call(engine.completed_by_id, session_id)
        if row is None:
            raise HTTPException(404, "Completed session not found")
        return row

    @router.post("/sessions/completed/{session_id}/void", dependencies=[Depends(mutation_guard)])
    def void(session_id: str, options: VoidOptions):
        return call(engine.void_checkout, session_id, options.reason)

    @router.get("/admin/export.csv")
    def export_csv():
        billing_enabled()
        output = io.StringIO()
        writer = csv.writer(output, delimiter=";")
        writer.writerow(["Azonosító", "Időpont (UTC)", "Típus", "Állapot",
                         "Lap", "Szolgáltatások (Ft)", "Kedvezmény (Ft)", "Összeg (Ft)"])
        # One snapshot, no customer PII or spreadsheet formula inputs.
        with engine._transaction() as db:
            rows = db.execute("SELECT id,updated_at,kind,checkout FROM sessions "
                              "WHERE state='completed' AND checkout IS NOT NULL AND source_id LIKE ? "
                              "ORDER BY updated_at,id", (engine.source_pattern,))
            import json
            for row in rows:
                c = json.loads(row["checkout"])
                writer.writerow([row["id"], row["updated_at"], row["kind"],
                    "void" if engine._void(db,row["id"]) else "completed",
                    sum(c["quantities"].values()), c.get("service_subtotal",0),
                    c["discount_amount"], c["total"]])
        return Response(output.getvalue().encode("utf-8-sig"), media_type="text/csv",
                        headers={"Content-Disposition": "attachment; filename=printdesk-" + ("live" if live else "test") + ".csv",
                                 "Cache-Control":"no-store"})

    @router.get("/admin/backup")
    def backup():
        billing_enabled()
        # SQLite online backup includes committed state even if the source uses WAL.
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "printdesk.db"
            with closing(sqlite3.connect(engine.path)) as source, closing(sqlite3.connect(target)) as destination:
                source.backup(destination)
            data = target.read_bytes()
        return Response(data, media_type="application/vnd.sqlite3",
                        headers={"Content-Disposition": "attachment; filename=printdesk-backup.db",
                                 "Cache-Control":"no-store"})

    @router.post("/sessions/{session_id}/quote", dependencies=[Depends(mutation_guard)])
    def preview(session_id: str, options: CheckoutOptions):
        return call(engine.preview, session_id, **options.model_dump())

    @router.post("/sessions/{session_id}/complete", dependencies=[Depends(mutation_guard)])
    def complete(session_id: str, options: CompleteOptions):
        return call(engine.complete, session_id, **options.model_dump())

    @router.post("/mock/advance", dependencies=[Depends(mutation_guard)])
    def advance(simulation: Simulation):
        if not mock:
            raise HTTPException(403, "Simulation is disabled in live mode")
        return asdict(call(printer.advance_sheets, **simulation.model_dump()))

    return router
