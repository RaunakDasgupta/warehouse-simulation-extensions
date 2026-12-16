"""/simulation: the warehouse ledger the Isaac Sim extensions (warehouse.wms client) call. Thin routes over app.services.warehouse."""
import hmac
from typing import Literal

from fastapi import APIRouter, Depends, Header, Response
from pydantic import ConfigDict, Field
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import ApiError
from app.db.session import get_db
from app.schemas.common import CamelModel
from app.services import order_api, warehouse as wh


def worker(authorization: str | None = Header(None, include_in_schema=False)) -> None:
    """Only the extensions, which send WAREHOUSE_MISSION_TOKEN, may use /simulation; without a token set it is switched off."""
    token = get_settings().warehouse_mission_token
    if not token:
        raise ApiError(503, "The warehouse simulation API is off: set WAREHOUSE_MISSION_TOKEN on the server.")
    if not hmac.compare_digest((authorization or "").encode(), f"Bearer {token}".encode()):
        raise ApiError(401, "Send the warehouse token: Authorization: Bearer <WAREHOUSE_MISSION_TOKEN>.")


router = APIRouter(prefix="/simulation", tags=["Warehouse simulation"], dependencies=[Depends(worker)])


def _maybe(value):
    """No row is 204 No Content (the extensions read it as None)."""
    return Response(status_code=204) if value is None else value


class Fenced(CamelModel):
    epoch: int | None = None


class SlotStep(Fenced):
    load_id: str = Field(min_length=1, max_length=40)
    vehicle: str | None = Field(None, max_length=40)


class PortIn(CamelModel):
    port: str = Field(min_length=1, max_length=40)
    role: str = ""
    system: str = ""


class SlotSync(CamelModel):
    ports: list[PortIn] = Field(max_length=200)


class Unknown(CamelModel):
    reason: str = ""


class Observed(CamelModel):
    observed: Literal["empty", "occupied"]
    load_id: str | None = None


class Receipt(Fenced):
    location: str = Field(min_length=1, max_length=40)
    run_id: str | None = None


class MissionReport(Fenced):
    """status plus anything else the simulator reports (progress, poses), which is kept as the mission's last report."""

    model_config = ConfigDict(extra="allow")
    status: str
    run_id: str | None = None
    error: str | None = Field(None, max_length=500)


class RunIn(CamelModel):
    manifest_sha256: str = Field(min_length=1, max_length=64)
    scene_sha256: str = Field(min_length=1, max_length=64)


class EffectIn(CamelModel):
    key: str = Field(min_length=1, max_length=120)
    mission_id: int | None = None
    kind: str = Field(min_length=1, max_length=40)
    epoch: int


class Verify(CamelModel):
    observed: bool


class Replenish(CamelModel):
    sku: str = Field(min_length=1)
    qty: int = Field(ge=1, le=100_000)
    source: str = Field(min_length=1, max_length=40)
    system_id: str = Field(min_length=1, max_length=40)
    location_id: str = Field(min_length=1, max_length=60)


class Trolley(CamelModel):
    order_ids: list[str] = Field(min_length=1, max_length=50)


class Accept(CamelModel):
    location: str = Field(min_length=1, max_length=40)


class ReturnLine(CamelModel):
    sku: str = Field(min_length=1)
    qty: int = Field(ge=1, le=10_000)


class ReturnIn(CamelModel):
    order_id: str
    lines: list[ReturnLine] = Field(min_length=1, max_length=200)


class Decision(CamelModel):
    outcome: Literal["accepted", "rejected", "uncertain"]
    reason: str | None = Field(None, max_length=200)


class RouteIn(CamelModel):
    network: dict
    network_hash: str = Field(min_length=1, max_length=128)
    note: str | None = Field(None, max_length=300)


class Validation(CamelModel):
    network_hash: str
    passed: bool
    issues: list[dict] = []


class Clearance(CamelModel):
    held_resources: list[str] = []
    active_jobs: int = 0


class Activate(CamelModel):
    clearance: Clearance


class Seed(CamelModel):
    retail: int = Field(2, ge=0, le=20)
    bulk: int = Field(1, ge=0, le=20)
    replenishments: int = Field(2, ge=0, le=20)


# ---- missions and status ---------------------------------------------------------------------------------------------------

@router.get("/status", summary="The most recently updated mission")
def status(db: Session = Depends(get_db)):
    return _maybe(wh.latest_mission(db))


@router.get("/missions/next", summary="Claim the next pending mission",
            description="Optionally `?order=ORD_1001` for that order's mission. 204 when none is pending or an open run is not running.")
def next_mission(order: str | None = None, db: Session = Depends(get_db)):
    return _maybe(wh.claim(db, order))


@router.get("/missions/{mission_id}", summary="A mission")
def mission(mission_id: str, db: Session = Depends(get_db)):
    return wh.get_mission(db, mission_id)


@router.patch("/missions/{mission_id}", summary="Report a mission's progress",
              description="pickup_complete commits the order (no longer cancellable) and is refused while the order is being cancelled.")
def update_mission(mission_id: str, data: MissionReport, db: Session = Depends(get_db)):
    return wh.update_mission(db, mission_id, data.model_dump(by_alias=True, exclude_none=True))


# ---- runs -------------------------------------------------------------------------------------------------------------------

@router.get("/runs/current", summary="The open run")
def current_run(db: Session = Depends(get_db)):
    return _maybe(wh.current_run(db))


@router.post("/runs", status_code=201, summary="Initialize a run", description="Its epoch is one more than any earlier run's.")
def create_run(data: RunIn, db: Session = Depends(get_db)):
    return wh.create_run(db, data.manifest_sha256, data.scene_sha256)


@router.post("/runs/current/effects", summary="Record a scene effect before making it")
def record_effect(data: EffectIn, db: Session = Depends(get_db)):
    return wh.record_effect(db, data.key, data.mission_id, data.kind, data.epoch)


@router.post("/runs/current/effects/{key}/verify", summary="Say whether the effect was seen in the scene")
def verify_effect(key: str, data: Verify, db: Session = Depends(get_db)):
    return wh.verify_effect(db, key, data.observed)


@router.post("/runs/current/{action}", summary="start, pause or stop the open run")
def run_action(action: Literal["start", "pause", "stop"], db: Session = Depends(get_db)):
    return wh.run_action(db, action)


# ---- slots and loads --------------------------------------------------------------------------------------------------------

@router.get("/slots", summary="The port slots")
def slots(db: Session = Depends(get_db)):
    return wh.list_slots(db)


@router.post("/slots/sync", summary="Register the scene's ports")
def sync_slots(data: SlotSync, db: Session = Depends(get_db)):
    return wh.sync_slots(db, [p.model_dump() for p in data.ports])


@router.post("/slots/{port}/mark-unknown", summary="Nobody knows what is at this port")
def mark_unknown(port: str, data: Unknown, db: Session = Depends(get_db)):
    return wh.mark_unknown(db, port, data.reason)


@router.post("/slots/{port}/reconcile", summary="Record what an operator saw at the port")
def reconcile_slot(port: str, data: Observed, db: Session = Depends(get_db)):
    return wh.reconcile_slot(db, port, data.observed, data.load_id)


@router.post("/slots/{port}/{action}", summary="reserve, spawn, departure or placement of a load at a port",
             description="One port holds one load. 409 when the port or the load is not in the state the step needs; a retry of an "
                         "accepted step returns 200.")
def slot_action(port: str, action: Literal["reserve", "spawn", "departure", "placement"], data: SlotStep, db: Session = Depends(get_db)):
    return wh.slot_action(db, port, action, data.model_dump(by_alias=True))


@router.get("/loads", summary="Every load")
def loads(db: Session = Depends(get_db)):
    return wh.list_loads(db)


@router.post("/loads/{code}/receipt", summary="The load reached its handoff port",
             description="Cartons at SHIPPING_IN (they must be placed there), pallets at OUTBOUND_PALLET. The order becomes Ready for dispatch.")
def load_receipt(code: str, data: Receipt, db: Session = Depends(get_db)):
    return wh.receipt(db, code, data.location, data.run_id, data.epoch)


@router.post("/loads/{code}/discard", summary="The scene object of a cancelling order's load was removed")
def discard_load(code: str, data: Fenced | None = None, db: Session = Depends(get_db)):
    return wh.discard(db, code, data.epoch if data else None)


@router.get("/journeys/{code}", summary="What happened to a load, order, transport or return, in order")
def journey(code: str, db: Session = Depends(get_db)):
    return wh.journey(db, code)


# ---- transports, returns, stock ---------------------------------------------------------------------------------------------

@router.get("/transports", summary="Replenishments and trolleys")
def transports(db: Session = Depends(get_db)):
    return wh.list_transports(db)


@router.post("/transports/replenishment", status_code=201, summary="Move stock to the Stingray buffer")
def replenishment(data: Replenish, db: Session = Depends(get_db)):
    return wh.request_replenishment(db, data.sku, data.qty, data.source, data.system_id, data.location_id)


@router.post("/transports/trolley", status_code=201, summary="Put open retail orders on a trolley (all or none)")
def trolley(data: Trolley, db: Session = Depends(get_db)):
    return wh.request_trolley(db, data.order_ids)


@router.post("/transports/{code}/accept", summary="The transport arrived")
def accept_transport(code: str, data: Accept, db: Session = Depends(get_db)):
    return wh.accept_transport(db, code, data.location)


@router.post("/transports/{code}/abort", summary="Call the transport off")
def abort_transport(code: str, db: Session = Depends(get_db)):
    return wh.abort_transport(db, code)


@router.get("/returns", summary="Return requests")
def returns(db: Session = Depends(get_db)):
    return wh.list_returns(db)


@router.post("/returns", status_code=201, summary="Request a return of a shipped order")
def request_return(data: ReturnIn, db: Session = Depends(get_db)):
    return wh.request_return(db, data.order_id, [line.model_dump() for line in data.lines])


@router.post("/returns/{code}/decision", summary="Accept, reject or quarantine (uncertain) a return")
def decide_return(code: str, data: Decision, db: Session = Depends(get_db)):
    return wh.decide_return(db, code, data.outcome, data.reason)


@router.get("/stock", summary="Stock per SKU: available, reserved, in transit, quarantined, total")
def stock(db: Session = Depends(get_db)):
    return wh.stock(db)


@router.get("/reconciliation", summary="Cross-check the ledger")
def reconciliation(db: Session = Depends(get_db)):
    return wh.reconciliation(db)


# ---- routes and demo --------------------------------------------------------------------------------------------------------

@router.get("/routes/revisions", summary="Route revisions, newest first (without their networks)")
def route_history(db: Session = Depends(get_db)):
    return wh.route_history(db)


@router.get("/routes/active", summary="The active route revision")
def active_route(db: Session = Depends(get_db)):
    return _maybe(wh.active_route(db))


@router.post("/routes/revisions", summary="Save a route network as a draft revision")
def save_route(data: RouteIn, db: Session = Depends(get_db)):
    return wh.save_route(db, data.network, data.network_hash, data.note)


@router.post("/routes/revisions/{number}/validation", summary="Record a draft's validation")
def validate_route(number: int, data: Validation, db: Session = Depends(get_db)):
    return wh.validate_route(db, number, data.network_hash, data.passed, data.issues)


@router.post("/routes/revisions/{number}/activate", summary="Make a validated draft the active network (fleet idle only)")
def activate_route(number: int, data: Activate, db: Session = Depends(get_db)):
    return wh.activate_route(db, number, data.clearance.held_resources, data.clearance.active_jobs)


@router.post("/demo/seed", summary="Place demo orders and replenishments so a run has work")
def seed_demo(data: Seed, db: Session = Depends(get_db)):
    return wh.seed_demo(db, data.retail, data.bulk, data.replenishments)


# ---- thin order API (plan WS): the shop's side once the extensions run the warehouse ------------------------------------------

class Progress(CamelModel):
    step: int = Field(ge=1, le=3)  # Preparing, Packed, Ready for dispatch


class Outcome(CamelModel):
    outcome: Literal["accepted", "rejected", "uncertain"]
    reason: str | None = Field(None, max_length=200)


class Receipt(CamelModel):
    receipt_id: str = Field(min_length=1, max_length=40)
    sku: str = Field(min_length=1, max_length=60)
    qty: int = Field(ge=1, le=100_000)


@router.get("/orders", summary="Orders changed since a cursor",
            description="New and changed orders with lines, commitment, step and return requests, oldest change first. Pass the "
                        "previous `cursor` as `since`; changes just behind it are read again (compare `version`).")
def order_feed(since: str | None = None, db: Session = Depends(get_db)):
    return order_api.feed(db, since)


@router.post("/orders/{code}/accept", summary="The warehouse takes the order (409 once cancelled)")
def accept_order(code: str, db: Session = Depends(get_db)):
    return order_api.accept(db, code)


@router.post("/orders/{code}/commit", summary="At pickup: the order can no longer be cancelled (409 while a cancel waits)")
def commit_order(code: str, db: Session = Depends(get_db)):
    return order_api.commit(db, code)


@router.post("/orders/{code}/progress", summary="Move the customer-facing step up (never down)")
def order_progress(code: str, body: Progress, db: Session = Depends(get_db)):
    return order_api.progress(db, code, body.step)


@router.post("/orders/{code}/cancelled", summary="The warehouse discarded a cancelling order's load: cancel it and restock")
def order_cancelled(code: str, db: Session = Depends(get_db)):
    return order_api.cancelled(db, code)


@router.post("/returns/{code}/outcome", summary="A return's inspection outcome (the same outcome again is a retry)")
def return_outcome(code: str, body: Outcome, db: Session = Depends(get_db)):
    return order_api.return_outcome(db, code, body.outcome, body.reason)


@router.post("/stock/receipts", summary="Units that became sellable in the warehouse (counted once per receipt id)")
def stock_receipt(body: Receipt, db: Session = Depends(get_db)):
    return order_api.stock_receipt(db, body.receipt_id, body.sku, body.qty)
