"""Mock-only HTTP session lifecycle until real hardware calibration."""
from dataclasses import asdict
from datetime import date
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Header, Depends
from pydantic import BaseModel, ConfigDict, Field

from app.printer.backend import MockPrinter
from app.printer.snmp import PrinterError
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


class CheckoutOptions(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    quantities: dict[str, int] | None = None
    rates: dict[str, int | None] | None = None
    student: bool = False
    custom_discounts: dict[str, int] | None = None
    reason: str = Field(default="", max_length=500)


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


def session_router(printer, backend, db_path):
    router = APIRouter(prefix="/api")
    engine = SessionEngine(db_path, printer, f"mock:{uuid4()}", sheet_aware=True)
    enabled = backend == "mock" and isinstance(printer, MockPrinter)

    def mock_only():
        if not enabled:
            raise HTTPException(403, "Live sessions disabled pending hardware calibration")

    def mutation_guard(x_printdesk_action: Literal["1"] = Header(...)):
        mock_only()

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
        mock_only()
        row = call(engine.current)
        return {
            "session": row,
            "source_matches": row is None or row["source_id"] == engine.source_id,
            "backend": backend,
        }

    @router.post("/sessions/start", status_code=201, dependencies=[Depends(mutation_guard)])
    def start():
        return call(engine.start)

    @router.post("/sessions/{session_id}/observe", dependencies=[Depends(mutation_guard)])
    def observe(session_id: str):
        return call(engine.observe, session_id)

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
        mock_only()
        return {"tiers": call(engine.tiers), "policy": "per_group_unit_huf"}

    @router.put("/pricing/volume", dependencies=[Depends(mutation_guard)])
    def update_volume(options: VolumeSettings):
        return {"tiers": call(engine.set_tiers, [t.model_dump() for t in options.tiers])}

    @router.get("/sessions/{session_id}/estimate")
    def estimate(session_id: str, student: bool = False):
        mock_only()
        return call(engine.estimate, session_id, student=student)

    @router.get("/statistics")
    def statistics(day: date | None = None):
        mock_only()
        return call(engine.statistics, day.isoformat() if day else None)

    @router.get("/sessions/completed")
    def completed(limit: int = 30, offset: int = 0):
        mock_only()
        if not 1 <= limit <= 100 or not 0 <= offset <= 1000000:
            raise HTTPException(422, "Invalid pagination")
        return {"sessions": call(engine.completed, limit, offset)}

    @router.get("/sessions/completed/{session_id}")
    def completed_detail(session_id: str):
        mock_only()
        row = call(engine.completed_by_id, session_id)
        if row is None:
            raise HTTPException(404, "Completed session not found")
        return row

    @router.post("/sessions/{session_id}/quote", dependencies=[Depends(mutation_guard)])
    def preview(session_id: str, options: CheckoutOptions):
        return call(engine.preview, session_id, **options.model_dump())

    @router.post("/sessions/{session_id}/complete", dependencies=[Depends(mutation_guard)])
    def complete(session_id: str, options: CompleteOptions):
        return call(engine.complete, session_id, **options.model_dump())

    @router.post("/mock/advance", dependencies=[Depends(mutation_guard)])
    def advance(simulation: Simulation):
        return asdict(call(printer.advance_sheets, **simulation.model_dump()))

    return router
