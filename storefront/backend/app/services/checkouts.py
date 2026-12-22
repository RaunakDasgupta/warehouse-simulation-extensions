"""API v1.0 (architecture slides 63, 64, 93 to 95, 104). The shop decides, records its answer in the same transaction as the order, and gives
that answer again to a repeated request. The storefront's own pages keep using POST /orders, which also takes the demo payment."""
import hashlib
import json
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.errors import ApiError
from app.models.contract import ApiRequest, WarehouseRun
from app.models.employee import Employee
from app.models.order import Order, OrderItem
from app.models.product import Product
from app.models.returns import JourneyEvent
from app.schemas.checkout import CancellationIn, CheckoutIn
from app.services import order_api
from app.services import orders as order_service

STATES = ("ALLOCATED", "PREPARING", "PACKED", "READY_FOR_DISPATCH")  # Order.step
CANCELLED = {"cancelling": "CANCEL_PENDING_RETURN", "cancelled": "CANCELLED"}  # Order.commitment


class Refused(Exception):
    """A business decision against the request: it is recorded like a success."""

    def __init__(self, reason_code: str, message: str, **detail):
        super().__init__(message)
        self.body = {"message": message, "reason_code": reason_code, **detail}


def report_run(db: Session, run_id: str, state: str) -> dict:
    db.merge(WarehouseRun(id=1, run_id=run_id, state=state))
    db.commit()
    return {"runId": run_id, "state": state}


def _catalog_revision(db: Session) -> str:
    """Changes when a product, its price or its channel changes; not when stock is sold."""
    rows = db.execute(select(Product.sku, Product.name, Product.price, Product.channel).where(Product.deleted_at.is_(None)).order_by(Product.sku))
    return hashlib.sha256(json.dumps([[str(value) for value in row] for row in rows]).encode()).hexdigest()[:16]


def session(db: Session) -> dict:
    run = db.get(WarehouseRun, 1)
    return {"schema_version": 1, "run_id": run.run_id if run else None, "state": run.state if run else None, "catalog_revision": _catalog_revision(db)}


def order_view(order: Order, skus: dict[str, str]) -> dict:
    return {"order_id": order.code, "state": CANCELLED.get(order.commitment) or STATES[order.step], "revision": order.version,
            "lines": [{"sku_id": skus.get(i.product_id, i.product_id), "quantity": i.qty} for i in order.items]}


def _skus(db: Session, order: Order) -> dict[str, str]:
    return dict(db.execute(select(Product.id, Product.sku).where(Product.id.in_([i.product_id for i in order.items]))).all())


def _owned(db: Session, code: str, user) -> Order:
    order = db.scalar(select(Order).where(Order.id == order_service.parse_code(code), Order.deleted_at.is_(None)).options(selectinload(Order.items)))
    if order is None or (not isinstance(user, Employee) and order.user_id != user.id):
        raise ApiError(404, "Order not found.")
    return order


def order_status(db: Session, code: str, user) -> dict:
    order = _owned(db, code, user)
    return order_view(order, _skus(db, order))


def _recorded(row: ApiRequest, user, fingerprint: str) -> tuple[int, dict]:
    if row.user_id != user.id or row.request_hash != fingerprint:
        return 409, {"message": "This ID was already used for a different request. Use a new one.", "reason_code": "IDEMPOTENCY_CONFLICT"}
    return row.status, row.body


def _once(db: Session, kind: str, request_id: str, data, user, decide, order_id: int | None = None) -> tuple[int, dict]:
    """Run `decide(row)` -> (status, body) once for this ID; the answer, also a refusal, is kept with what it changed."""
    fingerprint = hashlib.sha256(data.model_dump_json().encode()).hexdigest()
    key = (kind, data.run_id or "", request_id)
    known = db.get(ApiRequest, key)
    if known is not None:
        return _recorded(known, user, fingerprint)
    row = ApiRequest(kind=kind, run_id=key[1], id=request_id, user_id=user.id, request_hash=fingerprint, order_id=order_id, status=0, body={})
    db.add(row)
    try:
        db.flush()  # the same request arriving twice at once: the second waits here for the first
    except IntegrityError:
        db.rollback()
        return _recorded(db.get(ApiRequest, key), user, fingerprint)
    try:
        with db.begin_nested():
            row.status, row.body = decide(row)
    except Refused as refused:
        row.status, row.body = 409, refused.body
    answer = row.status, row.body
    db.commit()
    return answer


def checkout(db: Session, user, data: CheckoutIn) -> tuple[int, dict]:
    def decide(row):
        run = db.get(WarehouseRun, 1)
        if (run.run_id if run else None) != data.run_id:
            raise Refused("STALE_RUN", "The warehouse has started again. Reload the shop and check out once more.")
        if run and run.state == "recovery_hold":
            raise ApiError(503, "The warehouse is recovering. Try again in a moment.", "RECOVERY_HOLD")  # not recorded: may be sent again
        if data.catalog_revision != _catalog_revision(db):
            raise Refused("STALE_CATALOG", "The catalog changed. Reload the shop and check your cart.")
        wanted = {line.sku_id.lower(): line for line in data.lines}
        channel = data.order_type.lower()
        found = {p.sku.lower(): p for p in db.scalars(
            select(Product).where(func.lower(Product.sku).in_(list(wanted)), Product.deleted_at.is_(None), Product.channel == channel)
            .options(selectinload(Product.locations)).order_by(Product.id).with_for_update())}
        unknown = [line.sku_id for sku, line in wanted.items() if sku not in found]
        if unknown:
            raise ApiError(422, f"Not in the {channel} catalog: {', '.join(unknown)}.", "SKU_NOT_ORDERABLE")
        short = [{"sku_id": found[sku].sku, "requested": line.quantity, "available": found[sku].stock}
                 for sku, line in wanted.items() if found[sku].stock < line.quantity]
        if short:
            raise Refused("STOCK_SHORT", "Not enough stock: " + ", ".join(f"{s['sku_id']} ({s['available']} left)" for s in short), shortages=short)
        order = Order(
            user_id=user.id, channel=channel, step=0, request_hash=row.request_hash, customer_name=user.name, customer_email=user.email,
            total=sum((found[sku].price * line.quantity for sku, line in wanted.items()), Decimal(0)),
            # the contract carries no address and no payment (slide 93: simulated checkout, no last mile)
            ship_full_name=user.name, ship_phone="", ship_line1="", ship_city="", ship_state="", ship_pin="", created_at=datetime.now(timezone.utc))
        for sku, line in wanted.items():
            product = found[sku]
            order.items.append(OrderItem(product_id=product.id, name=product.name, size=product.size, unit_price=product.price, qty=line.quantity))
            order_service._take_stock(product, line.quantity)
        db.add(order)
        db.flush()
        row.order_id = order.id
        db.add(JourneyEvent(code=order.code, event="placed", detail={"channel": channel}, at=datetime.now(timezone.utc)))
        db.flush()
        return 201, {"schema_version": 1, "run_id": data.run_id, "checkout_id": data.checkout_id,
                     **order_view(order, {p.id: p.sku for p in found.values()})}
    return _once(db, "checkout", data.checkout_id, data, user, decide)


def cancel(db: Session, code: str, user, data: CancellationIn) -> tuple[int, dict]:
    order_id = _owned(db, code, user).id

    def decide(row):
        order = order_api._lock_order(db, order_service.parse_code(code))
        if order.commitment == "committed":
            raise Refused("CANCELLATION_CUTOFF", "Your order has been consolidated for dispatch and can no longer be cancelled.", revision=order.version)
        if order.commitment == "open":
            if order.version != data.expected_order_revision:
                raise Refused("ORDER_REVISION_CONFLICT", "The order changed in the meantime. Look at it again.", revision=order.version)
            order_api.start_cancel(db, order)
            db.flush()
        return 202, {"schema_version": 1, "cancellation_id": data.cancellation_id, "order_id": order.code, "state": "ACCEPTED",
                     "order_state": CANCELLED[order.commitment], "revision": order.version}
    return _once(db, "cancellation", data.cancellation_id, data, user, decide, order_id)


def _find(db: Session, kind: str, request_id: str, run_id: str | None, user) -> ApiRequest:
    where = [ApiRequest.kind == kind, ApiRequest.id == request_id] + ([ApiRequest.run_id == run_id] if run_id is not None else [])
    row = db.scalar(select(ApiRequest).where(*where).order_by(ApiRequest.created_at.desc()).limit(1))
    if row is None or (not isinstance(user, Employee) and row.user_id != user.id):
        raise ApiError(404, f"No {kind} with this ID.")
    return row


def checkout_status(db: Session, checkout_id: str, run_id: str | None, user) -> dict:
    """What became of a checkout whose answer was lost: the order as it is now, or the recorded refusal."""
    row = _find(db, "checkout", checkout_id, run_id, user)
    if row.order_id is None:
        return {"checkout_id": checkout_id, "state": "REJECTED", **row.body}
    order = db.get(Order, row.order_id)
    return {"checkout_id": checkout_id, **order_view(order, _skus(db, order))}


def cancellation_status(db: Session, cancellation_id: str, run_id: str | None, user) -> dict:
    """Accepted is not returned: COMPLETED only once the warehouse has removed the load and the stock is back."""
    row = _find(db, "cancellation", cancellation_id, run_id, user)
    order = db.get(Order, row.order_id)
    state = "REJECTED" if row.status != 202 else "COMPLETED" if order.commitment == "cancelled" else "RETURNING"
    refusal = {k: row.body[k] for k in ("reason_code", "message") if k in row.body}
    return {"cancellation_id": cancellation_id, "order_id": order.code, "state": state, "revision": order.version, **refusal}
