"""/simulation: the thin order API the warehouse extensions call (plan WS). The warehouse ledger itself lives in the extensions
(warehouse.wms ledger.py); the shop only hands out orders and hears back what the customer must see."""
import hmac
from typing import Literal

from fastapi import APIRouter, Depends, Header
from pydantic import Field
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import ApiError
from app.db.session import get_db
from app.schemas.common import CamelModel
from app.services import checkouts, order_api


def worker(authorization: str | None = Header(None, include_in_schema=False)) -> None:
    """Only the warehouse extensions, which send WAREHOUSE_MISSION_TOKEN, may use /simulation; without a token set it is off."""
    token = get_settings().warehouse_mission_token
    if not token:
        raise ApiError(503, "The warehouse simulation API is off: set WAREHOUSE_MISSION_TOKEN on the server.")
    if not hmac.compare_digest((authorization or "").encode(), f"Bearer {token}".encode()):
        raise ApiError(401, "Send the warehouse token: Authorization: Bearer <WAREHOUSE_MISSION_TOKEN>.")


router = APIRouter(prefix="/simulation", tags=["Warehouse order API"], dependencies=[Depends(worker)])


class Progress(CamelModel):
    step: int = Field(ge=1, le=3)  # Preparing, Packed, Ready for dispatch


class Outcome(CamelModel):
    outcome: Literal["accepted", "rejected", "uncertain"]
    reason: str | None = Field(None, max_length=200)


class Receipt(CamelModel):
    receipt_id: str = Field(min_length=1, max_length=40)
    sku: str = Field(min_length=1, max_length=60)
    qty: int = Field(ge=1, le=100_000)


class Run(CamelModel):
    run_id: str = Field(min_length=1, max_length=40)
    state: str = Field(min_length=1, max_length=20)


class DemoOrder(CamelModel):
    channel: Literal["retail", "bulk"]


@router.post("/demo-orders", summary="Place a one-unit order for the warehouse's demo customer",
             description="So a run always has a carton for an AMR and a pallet for an AGV. The best stocked product of the channel; 409 when nothing "
                         "is in stock. While the warehouse has not accepted the last one, that one is returned again.")
def demo_order(body: DemoOrder, db: Session = Depends(get_db)):
    return order_api.demo_order(db, body.channel)


@router.put("/run", summary="The warehouse's current run and its state (GET /session passes it on)")
def report_run(body: Run, db: Session = Depends(get_db)):
    return checkouts.report_run(db, body.run_id, body.state)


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


@router.get("/stock/locations", summary="The catalog's stock locations, for a new warehouse ledger's bays",
            description="Per SKU: system, location, quantity and status from the catalog import. The extensions read it once, when their "
                        "ledger holds no stock yet; after that the ledger keeps its own bays.")
def stock_locations(db: Session = Depends(get_db)):
    return order_api.stock_locations(db)
