"""The thin order API (plan WS): what the warehouse extensions need from the shop once they run the warehouse themselves. The shop
keeps orders, their status, cancellation, returns and sellable stock; the warehouse reads the order feed and reports back. Every call
is safe to retry: repeating an accepted change returns the same result."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models import Order, Product
from app.models.warehouse import JourneyEvent, Load, ReturnRequest
from app.services import orders as order_service
from app.services.warehouse import (
    _drop, _lock_order, _lock_products, _number, _product_by_sku, _restock, decide_return, log, put_stock, return_out,
)

OVERLAP = timedelta(seconds=10)  # a change committed just behind the cursor is read again; the version tells the warehouse it saw it
LIMIT = 500


def _aware(value: datetime | None) -> datetime | None:
    return value.replace(tzinfo=timezone.utc) if value is not None and value.tzinfo is None else value


def _changed(order: Order) -> datetime:
    return _aware(order.changed_at or order.created_at)


def order_out(db: Session, order: Order, skus: dict[str, str] | None = None) -> dict:
    if skus is None:
        skus = dict(db.execute(select(Product.id, Product.sku).where(Product.id.in_([i.product_id for i in order.items]))).all())
    returns = db.scalars(select(ReturnRequest).where(ReturnRequest.order_id == order.id).order_by(ReturnRequest.id))
    return {
        "code": order.code, "channel": order.channel, "step": order.step, "commitment": order.commitment,
        "accepted": order.accepted_at is not None, "deleted": order.deleted_at is not None, "version": order.version or 0,
        "changedAt": _changed(order).isoformat(),
        "lines": [{"sku": skus.get(i.product_id, i.product_id), "name": i.name, "qty": i.qty} for i in order.items],
        "returns": [{"id": r.code, "state": r.state, "lines": r.lines} for r in returns],
    }


def feed(db: Session, since: str | None) -> dict:
    """Orders changed after `since` (ISO time, minus a small overlap), oldest change first, and the cursor for the next call."""
    stmt = select(Order).order_by(func.coalesce(Order.changed_at, Order.created_at), Order.id).limit(LIMIT)
    if since:
        try:
            cutoff = datetime.fromisoformat(since.replace("Z", "+00:00"))
        except ValueError:
            raise ApiError(422, "Check the request: since must be an ISO time, such as the cursor of the last page.")
        stmt = stmt.where(func.coalesce(Order.changed_at, Order.created_at) > _aware(cutoff) - OVERLAP)
    orders = list(db.scalars(stmt))
    ids = {i.product_id for o in orders for i in o.items}
    skus = dict(db.execute(select(Product.id, Product.sku).where(Product.id.in_(ids))).all()) if ids else {}
    cursor = max((_changed(o) for o in orders), default=None)
    return {"orders": [order_out(db, o, skus) for o in orders], "cursor": cursor.isoformat() if cursor else since}


def _order(db: Session, code: str) -> Order:
    order = _lock_order(db, order_service.parse_code(code))
    if order.deleted_at is not None:
        raise ApiError(404, f"No order {code}.")
    return order


def accept(db: Session, code: str) -> dict:
    """The warehouse takes the order. Refused once the customer has cancelled (the cancel won)."""
    order = _order(db, code)
    if order.commitment in ("cancelling", "cancelled"):
        raise ApiError(409, f"{order.code} is {order.commitment}: do not start it.")
    if order.accepted_at is None:
        order.accepted_at = datetime.now(timezone.utc)
        log(db, order.code, "accepted")
        db.commit()
    return order_out(db, order)


def commit(db: Session, code: str) -> dict:
    """At pickup: from here the order can no longer be cancelled. Refused while a cancel waits (the cancel won)."""
    order = _order(db, code)
    if order.commitment == "committed":
        return order_out(db, order)
    if order.commitment in ("cancelling", "cancelled"):
        raise ApiError(409, f"{order.code} is {order.commitment}: do not pick it up.")
    if order.accepted_at is None:
        raise ApiError(409, f"Accept {order.code} before committing it.")
    order.commitment = "committed"
    log(db, order.code, "committed")
    db.commit()
    return order_out(db, order)


def progress(db: Session, code: str, step: int) -> dict:
    """The customer-facing step only goes up: a late retry of an older step changes nothing."""
    order = _order(db, code)
    if order.accepted_at is None or order.commitment in ("cancelling", "cancelled"):
        raise ApiError(409, f"{order.code} is not being fulfilled ({'not accepted' if order.accepted_at is None else order.commitment}).")
    if step > order.step:
        order.step = step
        log(db, order.code, "progress", step=step)
        db.commit()
    return order_out(db, order)


def cancelled(db: Session, code: str) -> dict:
    """The warehouse has discarded what it made for a cancelling order: the order is cancelled and its stock is sellable again."""
    order = _order(db, code)
    if order.commitment == "cancelled":
        return order_out(db, order)
    if order.commitment != "cancelling":
        raise ApiError(409, f"{order.code} is {order.commitment}, not waiting for a cancel.")
    for load in db.scalars(select(Load).where(Load.order_id == order.id).order_by(Load.id).with_for_update()):
        if load.state != "cancelled":
            _drop(db, load)  # shortcut: the shop's load rows go away in WS.5; until then they follow the order
    order.commitment = "cancelled"
    _restock(db, order)
    log(db, order.code, "cancelled")
    db.commit()
    return order_out(db, order)


def return_outcome(db: Session, code: str, outcome: str, reason: str | None) -> dict:
    """accepted, rejected or uncertain after inspection; the same outcome again is a retry, a different one is refused."""
    request = db.get(ReturnRequest, _number(code, "RET", "return"))
    if request is None:
        raise ApiError(404, f"No return {code}.")
    if request.state == outcome:
        return return_out(request)
    result = decide_return(db, code, outcome, reason)
    order = db.get(Order, request.order_id)
    order.changed_at = datetime.now(timezone.utc)  # the order feed shows the decided return
    db.commit()
    return result


def stock_receipt(db: Session, receipt_id: str, sku: str, qty: int) -> dict:
    """Units that became sellable in the warehouse (an accepted replenishment). Counted once per receipt id."""
    seen = db.scalar(select(JourneyEvent).where(JourneyEvent.code == receipt_id, JourneyEvent.event == "stock_receipt").limit(1))
    product = _product_by_sku(db, sku)
    if seen is None:
        put_stock(_lock_products(db, [product.id])[product.id], qty)
        log(db, receipt_id, "stock_receipt", sku=product.sku, qty=qty)
        db.commit()
    return {"receiptId": receipt_id, "sku": product.sku, "stock": product.stock}
