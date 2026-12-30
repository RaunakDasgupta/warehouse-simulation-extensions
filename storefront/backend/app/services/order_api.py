"""The shop's side of fulfilment (plan WS): the warehouse extensions run the warehouse and read orders here; the shop keeps orders, their
status, cancellation, returns and sellable stock. The warehouse reads the order feed and reports back through the thin order API; every
call is safe to retry: repeating an accepted change returns the same result. Rows two requests race on are locked in one order (the
order, then its products), so a cancel and a commit for the same order run one after the other."""
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.errors import ApiError
from app.models import Order, OrderItem, Product, StockLocation, User
from app.models.returns import JourneyEvent, ReturnRequest
from app.services import orders as order_service

OVERLAP = timedelta(seconds=10)  # a change committed just behind the cursor is read again; the version tells the warehouse it saw it
LIMIT = 500
DEMO_EMAIL = "demo@warehouse.invalid"  # the customer of the orders the warehouse asks for; nobody can sign in as them


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime | None) -> datetime | None:
    return value.replace(tzinfo=timezone.utc) if value is not None and value.tzinfo is None else value


def _iso(value: datetime | None) -> str | None:
    return _aware(value).isoformat() if value is not None else None


def _changed(order: Order) -> datetime:
    return _aware(order.changed_at or order.created_at)


def _number(code: str, prefix: str, what: str) -> int:
    match = re.fullmatch(rf"{prefix}_(\d+)", str(code).strip().upper())
    if not match:
        raise ApiError(404, f"No {what} {code}.")
    return int(match.group(1))


def log(db: Session, code: str, event: str, **detail) -> None:
    db.add(JourneyEvent(code=code, event=event, detail={k: v for k, v in detail.items() if v is not None} or None, at=_now()))


def _lock_order(db: Session, order_id: int) -> Order:
    order = db.scalar(select(Order).where(Order.id == order_id).with_for_update().execution_options(populate_existing=True))
    if order is None:
        raise ApiError(404, "Order not found.")
    return order


def _lock_products(db: Session, ids) -> dict[str, Product]:
    stmt = select(Product).where(Product.id.in_(sorted(set(ids)))).order_by(Product.id).options(selectinload(Product.locations)).with_for_update()
    return {p.id: p for p in db.scalars(stmt.execution_options(populate_existing=True))}


def put_stock(product: Product, qty: int, system: str | None = None, location: str | None = None) -> None:
    """Add sellable units, keeping the product's stock and its available locations in step (named place, else the fullest one)."""
    product.stock += qty
    if system:
        place = next((l for l in product.locations if l.system_id == system and l.location_id == location), None)
        if place is None:
            place = StockLocation(system_id=system, location_id=location or "DEFAULT", quantity=0, uom="EA", status="AVAILABLE")
            product.locations.append(place)
        place.quantity += qty
        return
    available = [l for l in product.locations if l.status.upper() == "AVAILABLE"]
    if available:
        max(available, key=lambda l: l.quantity).quantity += qty


def _product_by_sku(db: Session, sku: str) -> Product:
    found = db.scalar(select(Product.id).where(func.lower(Product.sku) == sku.strip().lower(), Product.deleted_at.is_(None)))
    if found is None:
        raise ApiError(404, f"No product with SKU {sku}.")
    return _lock_products(db, [found])[found]


def _restock(db: Session, order: Order) -> None:
    products = _lock_products(db, [i.product_id for i in order.items])
    for item in order.items:
        put_stock(products[item.product_id], item.qty)


# ---- the order feed and the warehouse's reports ------------------------------------------------------------------------------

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


def demo_order(db: Session, channel: str) -> dict:
    """One unit of the best stocked product of `channel`, so a run has work without anybody shopping. Without payment and address, like the
    simulated checkout of API v1.0."""
    user = db.scalar(select(User).where(User.email == DEMO_EMAIL))
    if user is None:
        user = User(name="Warehouse demo", email=DEMO_EMAIL, password_hash="!", is_active=False)
        db.add(user)
        db.flush()
    waiting = db.scalar(select(Order).where(Order.user_id == user.id, Order.channel == channel, Order.accepted_at.is_(None),
                                            Order.commitment == "open", Order.deleted_at.is_(None)).order_by(Order.id))
    if waiting is not None:
        return order_out(db, waiting)
    best = db.scalar(select(Product.id).where(Product.channel == channel, Product.deleted_at.is_(None), Product.stock > 0)
                     .order_by(Product.stock.desc(), Product.id))
    product = _lock_products(db, [best])[best] if best else None
    if product is None or product.stock < 1:
        raise ApiError(409, f"No {channel} product is in stock.")
    order = Order(user_id=user.id, channel=channel, step=0, total=product.price, customer_name=user.name, customer_email=user.email,
                  ship_full_name=user.name, ship_phone="", ship_line1="", ship_city="", ship_state="", ship_pin="", created_at=_now())
    order.items.append(OrderItem(product_id=product.id, name=product.name, size=product.size, unit_price=product.price, qty=1))
    order_service._take_stock(product, 1)
    db.add(order)
    db.flush()
    log(db, order.code, "placed", channel=channel, demo=True)
    db.commit()
    return order_out(db, order)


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
        order.accepted_at = _now()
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
    order.commitment = "cancelled"
    _restock(db, order)
    log(db, order.code, "cancelled")
    db.commit()
    return order_out(db, order)


def stock_receipt(db: Session, receipt_id: str, sku: str, qty: int) -> dict:
    """Units that became sellable in the warehouse (an accepted replenishment). Counted once per receipt id."""
    seen = db.scalar(select(JourneyEvent).where(JourneyEvent.code == receipt_id, JourneyEvent.event == "stock_receipt").limit(1))
    product = _product_by_sku(db, sku)
    if seen is None:
        put_stock(_lock_products(db, [product.id])[product.id], qty)
        log(db, receipt_id, "stock_receipt", sku=product.sku, qty=qty)
        db.commit()
    return {"receiptId": receipt_id, "sku": product.sku, "stock": product.stock}


# ---- the customer's side: cancel and return ----------------------------------------------------------------------------------

def cancel(db: Session, code: str, user) -> Order:
    """A customer cancels. Before the warehouse has accepted the order it is cancelled at once and its stock is back; after that it
    waits in `cancelling` until the warehouse discards its load (it confirms through `cancelled`); once committed (picked up, on a
    trolley) it can no longer be cancelled."""
    from app.models.employee import Employee

    order = _lock_order(db, order_service.parse_code(code))
    if order.deleted_at is not None or (not isinstance(user, Employee) and order.user_id != user.id):
        raise ApiError(404, "Order not found.")
    if order.commitment in ("cancelling", "cancelled"):
        return order
    if order.commitment == "committed":
        raise ApiError(409, "This order is already with the warehouse and can no longer be cancelled.")
    start_cancel(db, order)
    db.commit()
    db.refresh(order)
    return order


def start_cancel(db: Session, order: Order) -> None:
    """Of a locked, open order. The caller commits."""
    if order.accepted_at is None:
        order.commitment = "cancelled"
        _restock(db, order)
    else:
        order.commitment = "cancelling"
    log(db, order.code, order.commitment)


def return_out(r: ReturnRequest) -> dict:
    return {"id": r.code, "orderId": f"ORD_{r.order_id:04d}", "lines": r.lines, "state": r.state, "reason": r.reason,
            "createdAt": _iso(r.created_at)}


def request_return(db: Session, code: str, user, lines: list[dict]) -> dict:
    """A customer returns units of an order that is ready for dispatch: never more of a SKU than was ordered, counting earlier
    returns that were not rejected. The warehouse sees it in the order feed and inspects what comes back."""
    from app.models.employee import Employee

    order = _lock_order(db, order_service.parse_code(code))
    if order.deleted_at is not None or (not isinstance(user, Employee) and order.user_id != user.id):
        raise ApiError(404, "Order not found.")
    if order.step < 3 or order.commitment != "committed":
        raise ApiError(409, f"{order.code} has not been dispatched yet, so nothing can be returned.")
    skus = dict(db.execute(select(Product.id, Product.sku).where(Product.id.in_([i.product_id for i in order.items]))).all())
    ordered: dict[str, int] = defaultdict(int)
    for item in order.items:
        ordered[skus[item.product_id].lower()] += item.qty
    returned: dict[str, int] = defaultdict(int)
    for earlier in db.scalars(select(ReturnRequest).where(ReturnRequest.order_id == order.id, ReturnRequest.state != "rejected")):
        for line in earlier.lines:
            returned[line["sku"].lower()] += line["qty"]
    wanted: dict[str, int] = defaultdict(int)
    for line in lines:
        wanted[str(line["sku"]).strip().lower()] += int(line["qty"])
    for sku, qty in wanted.items():
        if sku not in ordered:
            raise ApiError(409, f"{sku} is not in {order.code}.")
        if returned[sku] + qty > ordered[sku]:
            raise ApiError(409, f"Only {ordered[sku] - returned[sku]} of {sku} can still be returned from {order.code}.")
    request = ReturnRequest(order_id=order.id, lines=[{"sku": s, "qty": q} for s, q in wanted.items()], state="requested", created_at=_now())
    db.add(request)
    db.flush()
    order.changed_at = _now()  # the warehouse reads the new return in the order feed
    log(db, request.code, "requested", order=order.code)
    db.commit()
    return return_out(request)


def return_outcome(db: Session, code: str, outcome: str, reason: str | None) -> dict:
    """The warehouse's inspection: accepted units are sellable again, uncertain ones go to quarantine, rejected ones do not come back.
    The same outcome again is a retry; a different one is refused."""
    request = db.get(ReturnRequest, _number(code, "RET", "return"), with_for_update=True, populate_existing=True)
    if request is None:
        raise ApiError(404, f"No return {code}.")
    if request.state == outcome:
        return return_out(request)
    if request.state != "requested":
        raise ApiError(409, f"{request.code} was already {request.state}.")
    if outcome != "rejected":
        for line in request.lines:
            product = _product_by_sku(db, line["sku"])
            if outcome == "accepted":
                put_stock(product, line["qty"])
            else:
                product.quarantined += line["qty"]
    request.state, request.reason = outcome, reason
    db.get(Order, request.order_id).changed_at = _now()  # the order feed shows the decided return
    log(db, request.code, outcome, reason=reason)
    db.commit()
    return return_out(request)


def stock_locations(db: Session) -> list[dict]:
    """Where the catalog says stock sits (system, location, quantity, status per SKU): read once by a new warehouse ledger for its bays.
    A product with no stock locations is one DEFAULT bay holding its sellable stock. From then on the ledger keeps its own bays."""
    rows = []
    for p in db.scalars(select(Product).where(Product.deleted_at.is_(None)).options(selectinload(Product.locations)).order_by(Product.sku)):
        places = [(l.system_id, l.location_id, l.quantity, l.status) for l in sorted(p.locations, key=lambda l: l.id)]
        for system, location, quantity, status in places or [("DEFAULT", "DEFAULT", p.stock, "AVAILABLE")]:
            rows.append({"sku": p.sku, "name": p.name, "channel": p.channel, "systemId": system, "locationId": location,
                         "quantity": quantity, "status": status})
    return rows
