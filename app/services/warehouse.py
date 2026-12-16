"""The warehouse ledger the Isaac Sim extensions drive through /simulation.

Every step is accepted here before the scene moves. Rows that two requests can race on are locked in one order: the order first, then its
mission and loads, then slots, then products, so a cancel, a pickup and a receipt for the same order run one after the other.
"""
import re
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, selectinload

from app.core.errors import ApiError
from app.models.order import Order, OrderItem
from app.models.payment import Payment
from app.models.product import Product, StockLocation
from app.models.user import User
from app.models.warehouse import JourneyEvent, Load, Mission, ReturnRequest, RouteRevision, SideEffect, SimRun, Slot, Transport
from app.schemas.order import Address, OrderCreate, OrderGroupIn, OrderLineIn
from app.services import orders as order_service

LIVE = ("planned", "placed", "in_transit")
FAILED = frozenset({"mission_failed", "nav2_failed", "timed_out", "cancelled"})
TERMINAL = FAILED | {"pickup_complete"}
HANDOFF = {"carton": "SHIPPING_IN", "pallet": "OUTBOUND_PALLET"}
STATUS = re.compile(r"[a-z][a-z0-9_]{1,39}")
DEMO_ADDRESS = Address(full_name="Demo Customer", phone="9876543210", line1="1 Warehouse Road", city="Pune", state="Maharashtra", pin="411001")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).astimezone(timezone.utc).isoformat()


def _number(code: str, prefix: str, what: str) -> int:
    match = re.fullmatch(prefix + r"_?(\d+)", str(code).strip(), flags=re.IGNORECASE)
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


# ---- runs and fencing -------------------------------------------------------------------------------------------------------

def open_run(db: Session) -> SimRun | None:
    return db.scalar(select(SimRun).where(SimRun.state != "stopped").order_by(SimRun.id.desc()).limit(1))


def check_epoch(db: Session, epoch: int | None) -> None:
    """A message carrying the epoch of an older run is refused, so a worker left over from it cannot move this run's loads."""
    if epoch is None:
        return
    latest = db.scalar(select(func.max(SimRun.epoch)))
    if latest is not None and epoch != latest:
        raise ApiError(409, f"Epoch {epoch} is stale: the current run is at epoch {latest}.")


def run_out(db: Session, run: SimRun) -> dict:
    in_flight = db.scalars(select(Mission.id).where(Mission.run_code == run.code, Mission.status.not_in(TERMINAL | {"pending"}))).all()
    return {"runId": run.code, "state": run.state, "epoch": run.epoch, "manifestSha256": run.manifest_sha256,
            "sceneSha256": run.scene_sha256, "createdAt": _iso(run.created_at), "inFlightMissions": list(in_flight)}


def current_run(db: Session) -> dict | None:
    run = open_run(db)
    return run_out(db, run) if run else None


def create_run(db: Session, manifest: str, scene: str) -> dict:
    if open_run(db) is not None:
        raise ApiError(409, "A run is already open. Stop it before initializing another.")
    run = SimRun(state="ready", epoch=(db.scalar(select(func.max(SimRun.epoch))) or 0) + 1, manifest_sha256=manifest, scene_sha256=scene,
                 created_at=_now())
    db.add(run)
    db.commit()
    return run_out(db, run)


RUN_MOVES = {"start": ({"ready", "paused"}, "running"), "pause": ({"running"}, "paused"), "stop": ({"ready", "running", "paused"}, "stopped")}


def run_action(db: Session, action: str) -> dict:
    if action not in RUN_MOVES:
        raise ApiError(404, f"Unknown run action {action}.")
    run = open_run(db)
    if run is None:
        raise ApiError(404, "No open run. Initialize one first.")
    allowed, target = RUN_MOVES[action]
    if run.state not in allowed:
        raise ApiError(409, f"Cannot {action} a run that is {run.state}.")
    run.state = target
    db.commit()
    return run_out(db, run)


def record_effect(db: Session, key: str, mission_id: int | None, kind: str, epoch: int) -> dict:
    run = open_run(db)
    if run is None:
        raise ApiError(409, "No open run to record the effect in.")
    check_epoch(db, epoch)
    effect = db.get(SideEffect, key)
    if effect is None:
        effect = SideEffect(key=key, run_id=run.id, mission_id=mission_id, kind=kind, epoch=epoch)
        db.add(effect)
        db.commit()
    return _effect_out(effect)


def verify_effect(db: Session, key: str, observed: bool) -> dict:
    effect = db.get(SideEffect, key)
    if effect is None:
        raise ApiError(404, f"No effect {key}.")
    effect.observed = observed
    db.commit()
    return _effect_out(effect)


def _effect_out(e: SideEffect) -> dict:
    return {"key": e.key, "missionId": e.mission_id, "kind": e.kind, "epoch": e.epoch, "observed": e.observed}


# ---- missions ---------------------------------------------------------------------------------------------------------------

def mission_out(m: Mission) -> dict:
    """The simulator's last report (vehicle, origin, destination, progress, poses...) with the ledger's own fields on top."""
    return {**(m.report or {}), "missionId": m.id, "orderId": f"ORD_{m.order_id:04d}", "cartonId": m.load_id, "status": m.status,
            "runId": m.run_code, "epoch": m.epoch, "error": m.error}


def _mission_id(value: str) -> int:
    try:
        return int(value)
    except ValueError:
        raise ApiError(404, f"No mission {value}.") from None


def get_mission(db: Session, mission_id: str) -> dict:
    mission = db.get(Mission, _mission_id(mission_id))
    if mission is None:
        raise ApiError(404, f"No mission {mission_id}.")
    return mission_out(mission)


def latest_mission(db: Session) -> dict | None:
    mission = db.scalar(select(Mission).order_by(Mission.updated_at.desc(), Mission.id.desc()).limit(1))
    return mission_out(mission) if mission else None


def claim(db: Session, order_code: str | None = None) -> dict | None:
    """Claim the oldest pending mission (of one order, if given). None when there is none or an open run is not running."""
    run = open_run(db)
    if run is not None and run.state != "running":
        return None
    stmt = (select(Mission).join(Order, Order.id == Mission.order_id)
            .where(Mission.status == "pending", Order.commitment.in_(("open", "committed")), Order.deleted_at.is_(None))
            .order_by(Mission.id).limit(1).with_for_update(skip_locked=True, of=Mission))
    if order_code:
        stmt = stmt.where(Mission.order_id == order_service.parse_code(order_code))
    for _ in range(5):
        mission = db.scalar(stmt)
        if mission is None:
            return None
        # compare-and-set: only one claimer moves it off pending, also where row locks are ignored (SQLite)
        values = {"status": "mission_claimed", "updated_at": _now()} | ({"run_code": run.code, "epoch": run.epoch} if run else {})
        won = db.execute(update(Mission).where(Mission.id == mission.id, Mission.status == "pending").values(**values)).rowcount == 1
        if won:
            break
        db.rollback()
    else:
        return None
    db.refresh(mission)
    order = db.get(Order, mission.order_id)
    order.step = max(order.step, 1)  # Preparing
    log(db, mission.load_id, "mission_claimed", mission=mission.id, run=mission.run_code)
    db.commit()
    return mission_out(mission)


def update_mission(db: Session, mission_id: str, body: dict) -> dict:
    status = str(body.get("status") or "")
    if not STATUS.fullmatch(status):
        raise ApiError(422, "Check the request: status must be a lower_case word such as carton_ready.")
    found = db.get(Mission, _mission_id(mission_id))
    if found is None:
        raise ApiError(404, f"No mission {mission_id}.")
    order = _lock_order(db, found.order_id)
    mission = db.get(Mission, found.id, with_for_update=True, populate_existing=True)
    check_epoch(db, body.get("epoch"))
    report = {k: v for k, v in body.items() if k not in ("status", "error")} or None
    if mission.status == status:  # a retry of a report that was already accepted
        mission.report = report or mission.report
        db.commit()
        return mission_out(mission)
    if mission.status in TERMINAL:
        raise ApiError(409, f"Mission {mission.id} is already {mission.status}.")
    if status == "pending":
        raise ApiError(409, "A claimed mission cannot go back to pending.")
    if status == "pickup_complete":
        if order.commitment in ("cancelling", "cancelled"):
            raise ApiError(409, f"{order.code} is being cancelled: do not pick it up.")
        order.commitment = "committed"
    mission.status, mission.error, mission.report, mission.updated_at = status, body.get("error"), report, _now()
    if body.get("runId"):
        mission.run_code = str(body["runId"])[:20]
    if body.get("epoch") is not None:
        mission.epoch = body["epoch"]
    log(db, mission.load_id, status, mission=mission.id)
    db.commit()
    return mission_out(mission)


# ---- slots and loads --------------------------------------------------------------------------------------------------------

def slot_out(s: Slot) -> dict:
    return {"port": s.port, "role": s.role, "system": s.system, "state": s.state, "loadId": s.load_id, "vehicle": s.vehicle,
            "blocked": s.blocked, "note": s.note}


def load_out(l: Load, mission_status: str | None = None) -> dict:
    return {"id": l.id, "orderId": f"ORD_{l.order_id:04d}", "kind": l.kind, "state": l.state, "location": l.location,
            "vehicle": l.vehicle, "receivedAt": _iso(l.received_at), "missionStatus": mission_status}


def _mission_status(db: Session, load_id: str) -> str | None:
    return db.scalar(select(Mission.status).where(Mission.load_id == load_id).order_by(Mission.id.desc()).limit(1))


def list_slots(db: Session) -> list[dict]:
    return [slot_out(s) for s in db.scalars(select(Slot).order_by(Slot.port))]


def list_loads(db: Session) -> list[dict]:
    statuses = dict(db.execute(select(Mission.load_id, Mission.status).order_by(Mission.id)).all())  # the newest mission wins
    return [load_out(l, statuses.get(l.id)) for l in db.scalars(select(Load).order_by(Load.id))]


def sync_slots(db: Session, ports: list[dict]) -> list[dict]:
    """Register the scene's ports. A port already known keeps its state: only its role and system are updated."""
    for item in ports:
        port = str(item.get("port") or "").strip()
        if not port or len(port) > 40:
            raise ApiError(422, "Check the request: every port needs a name of up to 40 characters.")
        slot = db.get(Slot, port)
        if slot is None:
            db.add(Slot(port=port, role=str(item.get("role") or ""), system=str(item.get("system") or ""), state="empty", blocked=False))
        else:
            slot.role, slot.system = str(item.get("role") or slot.role), str(item.get("system") or slot.system)
    db.commit()
    return list_slots(db)


def _slot(db: Session, port: str) -> Slot:
    slot = db.get(Slot, port, with_for_update=True, populate_existing=True)
    if slot is None:
        raise ApiError(404, f"No slot {port}. Sync the scene's ports first.")
    return slot


def _load(db: Session, code: str) -> Load:
    load = db.get(Load, code)
    if load is None:
        raise ApiError(404, f"No load {code}.")
    return load


def _busy(slot: Slot) -> str:
    return f"{slot.port} is {slot.state}" + (f" by {slot.load_id}" if slot.load_id else "") + (" and blocked" if slot.blocked else "")


def slot_action(db: Session, port: str, action: str, body: dict) -> dict:
    """reserve, spawn, departure, placement: one leg of a load through the port ledger. Each is safe to retry."""
    check_epoch(db, body.get("epoch"))
    code, vehicle = str(body.get("loadId") or ""), body.get("vehicle")
    if not code:
        raise ApiError(422, "Check the request: loadId is required.")
    load = _load(db, code)
    order = _lock_order(db, load.order_id)
    load = db.get(Load, code, with_for_update=True, populate_existing=True)
    slot = _slot(db, port)
    held = slot.load_id == code
    if action == "reserve":
        if held and slot.state in ("reserved", "occupied"):
            return slot_out(slot)
        if load.state not in LIVE or order.commitment in ("cancelling", "cancelled"):
            raise ApiError(409, f"{code} is {load.state} and its order is {order.commitment}: nothing to reserve for.")
        if slot.state != "empty" or slot.blocked:
            raise ApiError(409, _busy(slot))
        slot.state, slot.load_id, slot.vehicle = "reserved", code, vehicle
    elif action == "spawn":
        if held and slot.state == "occupied":
            return slot_out(slot)
        if not (held and slot.state == "reserved") or load.state != "planned":
            raise ApiError(409, f"{code} can only be created at {port} while it is planned and the slot is reserved for it ({_busy(slot)}).")
        slot.state = "occupied"
        load.state, load.location = "placed", port
    elif action == "departure":
        if not (held and slot.state == "occupied"):
            if load.state in ("in_transit", "at_shipping", "cancelled") and not held:
                return slot_out(slot)  # already left
            raise ApiError(409, f"{code} is not at {port} ({_busy(slot)}).")
        slot.state, slot.load_id, slot.vehicle = "empty", None, None
        if load.state == "placed":
            load.state, load.location, load.vehicle = "in_transit", None, vehicle
    elif action == "placement":
        if held and slot.state == "occupied":
            return slot_out(slot)
        if not (held and slot.state == "reserved"):
            raise ApiError(409, f"{port} is not reserved for {code} ({_busy(slot)}).")
        if load.state != "in_transit":
            raise ApiError(409, f"{code} is {load.state}" + (f" at {load.location}" if load.location else "") + ": it has not left its source.")
        slot.state, slot.vehicle = "occupied", vehicle
        load.state, load.location, load.vehicle = "placed", port, None
        if port == "PACKING_OUT":
            order.step = max(order.step, 2)  # Packed
    else:
        raise ApiError(404, f"Unknown slot action {action}.")
    log(db, code, f"slot_{action}", port=port, vehicle=vehicle)
    db.commit()
    return slot_out(slot)


def mark_unknown(db: Session, port: str, reason: str) -> dict:
    slot = _slot(db, port)
    slot.state, slot.note = "unknown", (reason or "")[:200]
    db.commit()
    return slot_out(slot)


def reconcile_slot(db: Session, port: str, observed: str, load_id: str | None = None) -> dict:
    """An operator looked at the port: it is empty, or holds the named load."""
    slot = _slot(db, port)
    if observed == "empty":
        slot.state, slot.load_id, slot.vehicle = "empty", None, None
    elif observed == "occupied" and load_id:
        load = db.get(Load, load_id, with_for_update=True)
        if load is None or load.state not in LIVE:
            raise ApiError(409, f"{load_id} is not a live load.")
        slot.state, slot.load_id, slot.vehicle = "occupied", load_id, None
        load.state, load.location = "placed", port
    else:
        raise ApiError(422, "Check the request: observed must be empty, or occupied with a loadId.")
    slot.note = None
    db.commit()
    return slot_out(slot)


def receipt(db: Session, code: str, location: str, run_id: str | None = None, epoch: int | None = None) -> dict:
    """The load reached its handoff port (cartons SHIPPING_IN, pallets OUTBOUND_PALLET): the order is ready for dispatch."""
    check_epoch(db, epoch)
    order = _lock_order(db, _load(db, code).order_id)
    load = db.get(Load, code, with_for_update=True, populate_existing=True)
    if load.state == "at_shipping":
        if load.location != location:
            raise ApiError(409, f"{code} was already received at {load.location}.")
        return load_out(load, _mission_status(db, load.id))
    if location != HANDOFF[load.kind]:
        raise ApiError(409, f"A {load.kind} is received at {HANDOFF[load.kind]}, not {location}.")
    if order.commitment in ("cancelling", "cancelled"):
        raise ApiError(409, f"{order.code} is {order.commitment}.")
    slot = db.get(Slot, location)
    if slot is not None and not (slot.state == "occupied" and slot.load_id == code):
        raise ApiError(409, f"{code} is not placed at {location} ({_busy(slot)}).")
    load.state, load.location, load.vehicle, load.received_at = "at_shipping", location, None, _now()
    order.commitment, order.step = "committed", 3  # Ready for dispatch
    log(db, code, "load_at_shipping" if load.kind == "carton" else "load_at_outbound", port=location, run=run_id)
    db.commit()
    return load_out(load, _mission_status(db, load.id))


def _drop(db: Session, load: Load) -> None:
    for slot in db.scalars(select(Slot).where(Slot.load_id == load.id).order_by(Slot.port).with_for_update()):
        slot.state, slot.load_id, slot.vehicle = "empty", None, None
    for mission in db.scalars(select(Mission).where(Mission.load_id == load.id).with_for_update()):
        if mission.status not in TERMINAL:
            mission.status, mission.updated_at = "cancelled", _now()
    load.state, load.location, load.vehicle = "cancelled", None, None
    log(db, load.id, "cancelled")


def _restock(db: Session, order: Order) -> None:
    products = _lock_products(db, [i.product_id for i in order.items])
    for item in order.items:
        put_stock(products[item.product_id], item.qty)


def cancel(db: Session, code: str, user) -> Order:
    """A customer cancels. Untouched orders are cancelled at once; once the warehouse has started, the order waits in cancelling
    until the warehouse discards its load; once picked up, on a trolley or received, it can no longer be cancelled."""
    from app.models.employee import Employee

    order = _lock_order(db, order_service.parse_code(code))
    if order.deleted_at is not None or (not isinstance(user, Employee) and order.user_id != user.id):
        raise ApiError(404, "Order not found.")
    if order.commitment in ("cancelling", "cancelled"):
        return order
    if order.commitment == "committed":
        raise ApiError(409, "This order is already with the warehouse and can no longer be cancelled.")
    loads = list(db.scalars(select(Load).where(Load.order_id == order.id).order_by(Load.id).with_for_update()))
    missions = list(db.scalars(select(Mission).where(Mission.order_id == order.id).with_for_update()))
    if any(l.state == "at_shipping" for l in loads):
        raise ApiError(409, "This order is already with the warehouse and can no longer be cancelled.")
    started = (order.accepted_at is not None  # the warehouse took it (thin order API): it confirms the discard
               or any(m.status != "pending" and m.status not in FAILED for m in missions) or any(l.state in ("placed", "in_transit") for l in loads))
    if started:
        order.commitment = "cancelling"
    else:
        for load in loads:
            _drop(db, load)
        order.commitment = "cancelled"
        _restock(db, order)
    log(db, order.code, order.commitment)
    db.commit()
    db.refresh(order)
    return order


def discard(db: Session, code: str, epoch: int | None = None) -> dict:
    """The warehouse removed the scene object of a load whose order is being cancelled; the cancel completes when no load is left."""
    check_epoch(db, epoch)
    order = _lock_order(db, _load(db, code).order_id)
    load = db.get(Load, code, with_for_update=True, populate_existing=True)
    if load.state == "cancelled":
        return load_out(load, _mission_status(db, load.id))
    if order.commitment != "cancelling":
        raise ApiError(409, f"{order.code} is {order.commitment}, not being cancelled: its load is kept.")
    _drop(db, load)
    db.flush()
    if not db.scalar(select(func.count()).select_from(Load).where(Load.order_id == order.id, Load.state.in_(LIVE))):
        order.commitment = "cancelled"
        _restock(db, order)
        log(db, order.code, "cancelled")
    db.commit()
    return load_out(load, _mission_status(db, load.id))


def journey(db: Session, code: str) -> list[dict]:
    events = list(db.scalars(select(JourneyEvent).where(JourneyEvent.code == code).order_by(JourneyEvent.id)))
    if not events:
        raise ApiError(404, f"Nothing has happened to {code}.")
    return [{"event": e.event, "at": _iso(e.at), "detail": e.detail} for e in events]


# ---- transports -------------------------------------------------------------------------------------------------------------

def transport_out(db: Session, t: Transport) -> dict:
    sku = db.scalar(select(Product.sku).where(Product.id == t.product_id)) if t.product_id else None
    return {"id": t.code, "kind": t.kind, "state": t.state, "source": t.source, "destination": t.destination, "sku": sku, "qty": t.qty,
            "systemId": t.system_id, "locationId": t.location_id, "orderIds": t.order_ids or [], "createdAt": _iso(t.created_at)}


def list_transports(db: Session) -> list[dict]:
    return [transport_out(db, t) for t in db.scalars(select(Transport).order_by(Transport.id))]


def _product_by_sku(db: Session, sku: str) -> Product:
    found = db.scalar(select(Product.id).where(func.lower(Product.sku) == sku.strip().lower(), Product.deleted_at.is_(None)))
    if found is None:
        raise ApiError(404, f"No product with SKU {sku}.")
    return _lock_products(db, [found])[found]


def request_replenishment(db: Session, sku: str, qty: int, source: str, system_id: str, location_id: str) -> dict:
    """Move stock from a storage location towards the Stingray buffer. The units are held (not sellable) while they travel."""
    product = _product_by_sku(db, sku)
    place = next((l for l in product.locations if l.system_id == system_id and l.location_id == location_id), None)
    if place is None:
        raise ApiError(404, f"{sku} has no stock at {system_id}/{location_id}.")
    if place.quantity < qty or product.stock < qty:
        raise ApiError(409, f"Only {min(place.quantity, product.stock)} of {sku} can leave {system_id}/{location_id}.")
    place.quantity -= qty
    product.stock -= qty
    transport = Transport(kind="replenishment", state="requested", source=source, product_id=product.id, qty=qty, system_id=system_id,
                          location_id=location_id, created_at=_now())
    db.add(transport)
    db.flush()
    log(db, transport.code, "requested", sku=product.sku, qty=qty, source=source)
    db.commit()
    return transport_out(db, transport)


def request_trolley(db: Session, order_codes: list[str]) -> dict:
    """Put open retail orders on one trolley, all or none. They are committed: no longer cancellable."""
    ids = sorted({order_service.parse_code(c) for c in order_codes})
    if not ids:
        raise ApiError(422, "Check the request: orderIds must name at least one order.")
    orders = list(db.scalars(select(Order).where(Order.id.in_(ids), Order.deleted_at.is_(None)).order_by(Order.id).with_for_update()
                             .execution_options(populate_existing=True)))
    if len(orders) != len(ids):
        raise ApiError(404, "One of the orders does not exist.")
    refused = [o.code for o in orders if o.channel != "retail" or o.commitment != "open"]
    if refused:
        raise ApiError(409, f"{', '.join(refused)} cannot go on a trolley: only open retail orders can.")
    for order in orders:
        order.commitment = "committed"
        log(db, order.code, "on_trolley")
    transport = Transport(kind="trolley", state="requested", source="SORTING_OUT", destination=None, qty=len(orders),
                          order_ids=[o.code for o in orders], created_at=_now())
    db.add(transport)
    db.flush()
    log(db, transport.code, "requested", orders=transport.order_ids)
    db.commit()
    return transport_out(db, transport)


def _lock_transport(db: Session, code: str) -> Transport:
    transport = db.get(Transport, _number(code, "TR", "transport"), with_for_update=True, populate_existing=True)
    if transport is None:
        raise ApiError(404, f"No transport {code}.")
    return transport


def accept_transport(db: Session, code: str, location: str) -> dict:
    transport = _lock_transport(db, code)
    if transport.state == "accepted" and transport.destination == location:
        return transport_out(db, transport)
    if transport.state != "requested":
        raise ApiError(409, f"{transport.code} is already {transport.state}.")
    if transport.kind == "replenishment":
        put_stock(_lock_products(db, [transport.product_id])[transport.product_id], transport.qty, "STINGRAY", location)
    transport.state, transport.destination = "accepted", location
    log(db, transport.code, "accepted", port=location)
    db.commit()
    return transport_out(db, transport)


def abort_transport(db: Session, code: str) -> dict:
    """The move is called off: replenished units go back where they came from, trolley orders become cancellable again."""
    transport = _lock_transport(db, code)
    if transport.state == "aborted":
        return transport_out(db, transport)
    if transport.state != "requested":
        raise ApiError(409, f"{transport.code} is already {transport.state}.")
    if transport.kind == "replenishment":
        put_stock(_lock_products(db, [transport.product_id])[transport.product_id], transport.qty, transport.system_id, transport.location_id)
    else:
        ids = sorted(order_service.parse_code(c) for c in transport.order_ids or [])
        for order in db.scalars(select(Order).where(Order.id.in_(ids)).order_by(Order.id).with_for_update()):
            if order.commitment == "committed" and all(l.state in LIVE for l in order.loads):
                order.commitment = "open"
    transport.state = "aborted"
    log(db, transport.code, "aborted")
    db.commit()
    return transport_out(db, transport)


# ---- returns ----------------------------------------------------------------------------------------------------------------

def return_out(r: ReturnRequest) -> dict:
    return {"id": r.code, "orderId": f"ORD_{r.order_id:04d}", "lines": r.lines, "state": r.state, "reason": r.reason,
            "createdAt": _iso(r.created_at)}


def list_returns(db: Session) -> list[dict]:
    return [return_out(r) for r in db.scalars(select(ReturnRequest).order_by(ReturnRequest.id))]


def request_return(db: Session, order_code: str, lines: list[dict]) -> dict:
    """Return units of a shipped order: never more of a SKU than was ordered, counting earlier returns that were not rejected."""
    order = _lock_order(db, order_service.parse_code(order_code))
    if not order.loads or any(l.state != "at_shipping" for l in order.loads):
        raise ApiError(409, f"{order.code} has not shipped yet, so nothing can be returned.")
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
    log(db, request.code, "requested", order=order.code)
    db.commit()
    return return_out(request)


def decide_return(db: Session, code: str, outcome: str, reason: str | None) -> dict:
    """accepted: the units are sellable again; uncertain: they go to quarantine; rejected: nothing comes back. Decided once."""
    request = db.get(ReturnRequest, _number(code, "RET", "return"), with_for_update=True, populate_existing=True)
    if request is None:
        raise ApiError(404, f"No return {code}.")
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
    log(db, request.code, outcome, reason=reason)
    db.commit()
    return return_out(request)


# ---- stock and reconciliation -----------------------------------------------------------------------------------------------

def stock(db: Session) -> list[dict]:
    """Per SKU: available (sellable now), reserved (ordered, not yet shipped), in transit (replenishment), quarantined, and their total."""
    reserved = dict(db.execute(
        select(OrderItem.product_id, func.sum(OrderItem.qty)).join(Order, Order.id == OrderItem.order_id).join(Load, Load.order_id == Order.id)
        .where(Order.commitment != "cancelled", Order.deleted_at.is_(None), Load.state.in_(LIVE)).group_by(OrderItem.product_id)).all())
    moving = dict(db.execute(select(Transport.product_id, func.sum(Transport.qty))
                             .where(Transport.kind == "replenishment", Transport.state == "requested").group_by(Transport.product_id)).all())
    rows = []
    for p in db.scalars(select(Product).where(Product.deleted_at.is_(None)).order_by(Product.sku)):
        held, travelling = int(reserved.get(p.id) or 0), int(moving.get(p.id) or 0)
        rows.append({"sku": p.sku, "name": p.name, "available": p.stock, "reserved": held, "inTransit": travelling,
                     "quarantined": p.quarantined, "total": p.stock + held + travelling + p.quarantined})
    return rows


def reconciliation(db: Session) -> dict:
    """Cross-checks of the ledger. `ok` is true when no issue is found."""
    issues: list[str] = []
    for p in db.scalars(select(Product).where(Product.deleted_at.is_(None)).options(selectinload(Product.locations))):
        if p.stock < 0 or p.quarantined < 0:
            issues.append(f"{p.sku}: negative stock ({p.stock}) or quarantine ({p.quarantined})")
        if p.locations:
            held = sum(l.quantity for l in p.locations if l.status.upper() == "AVAILABLE")
            if held != p.stock:
                issues.append(f"{p.sku}: stock is {p.stock} but its available locations hold {held}")
    loads = {l.id: l for l in db.scalars(select(Load))}
    slots = {s.port: s for s in db.scalars(select(Slot))}
    for s in slots.values():
        load = loads.get(s.load_id) if s.load_id else None
        if s.state == "occupied" and (load is None or load.location != s.port or load.state not in ("placed", "at_shipping")):
            issues.append(f"{s.port} is occupied by {s.load_id}, but that load is not there")
        if s.state == "reserved" and (load is None or load.state not in LIVE):
            issues.append(f"{s.port} is reserved for {s.load_id}, which is not a live load")
    for l in loads.values():
        if l.state == "placed" and l.location in slots and slots[l.location].load_id != l.id:
            issues.append(f"{l.id} is placed at {l.location}, but the slot does not hold it")
    cancelled = select(Order.id).where(Order.commitment == "cancelled")
    for l in db.scalars(select(Load).where(Load.order_id.in_(cancelled), Load.state.in_(LIVE))):
        issues.append(f"{l.id} is still {l.state}, but its order is cancelled")
    for m in db.scalars(select(Mission).where(Mission.order_id.in_(cancelled), Mission.status.not_in(TERMINAL))):
        issues.append(f"mission {m.id} is {m.status}, but its order is cancelled")
    return {"ok": not issues, "issues": issues, "checkedAt": _iso(_now())}


# ---- route revisions --------------------------------------------------------------------------------------------------------

def revision_out(r: RouteRevision, network: bool = True) -> dict:
    out = {"number": r.number, "status": r.status, "networkHash": r.network_hash, "note": r.note, "validation": r.validation,
           "nodes": len(r.network["nodes"]), "edges": len(r.network["edges"]), "createdAt": _iso(r.created_at)}
    if network:
        out["network"] = r.network
    return out


def route_history(db: Session) -> list[dict]:
    return [revision_out(r, network=False) for r in db.scalars(select(RouteRevision).order_by(RouteRevision.number.desc()))]


def active_route(db: Session) -> dict | None:
    revision = db.scalar(select(RouteRevision).where(RouteRevision.status == "active"))
    return revision_out(revision) if revision else None


def save_route(db: Session, network: dict, network_hash: str, note: str | None) -> dict:
    if not isinstance(network.get("nodes"), list) or not isinstance(network.get("edges"), list):
        raise ApiError(422, "Check the request: network needs nodes and edges lists.")
    same = db.scalar(select(RouteRevision).where(RouteRevision.network_hash == network_hash, RouteRevision.status != "retired"))
    if same is not None:
        return revision_out(same)
    # shortcut: two saves at the same instant would race on the number (one gets a 500); there is one route editor, add a lock if that changes
    revision = RouteRevision(number=(db.scalar(select(func.max(RouteRevision.number))) or 0) + 1, network=network, network_hash=network_hash,
                             note=note, status="draft", created_at=_now())
    db.add(revision)
    db.commit()
    return revision_out(revision)


def _revision(db: Session, number: int) -> RouteRevision:
    revision = db.get(RouteRevision, number, with_for_update=True)
    if revision is None:
        raise ApiError(404, f"No route revision {number}.")
    return revision


def validate_route(db: Session, number: int, network_hash: str, passed: bool, issues: list) -> dict:
    revision = _revision(db, number)
    if revision.network_hash != network_hash:
        raise ApiError(409, f"Revision {number} has a different network than the one validated.")
    if revision.status != "draft":
        raise ApiError(409, f"Revision {number} is {revision.status}; only a draft is validated.")
    revision.validation = {"passed": passed, "issues": issues, "at": _iso(_now())}
    db.commit()
    return revision_out(revision)


def activate_route(db: Session, number: int, held: list[str], active_jobs: int) -> dict:
    """The network is swapped only while the fleet is idle: no traffic resource held and no job running (a timeout proves nothing)."""
    revision = _revision(db, number)
    if revision.status == "active":
        return revision_out(revision)
    if revision.status != "draft" or not (revision.validation or {}).get("passed"):
        raise ApiError(409, f"Revision {number} must be a draft that passed validation.")
    if held or active_jobs:
        raise ApiError(409, f"Traffic still holds {', '.join(held) or 'nothing'} and {active_jobs} job(s) run: activate when the fleet is idle.")
    for other in db.scalars(select(RouteRevision).where(RouteRevision.status == "active").with_for_update()):
        other.status = "retired"
    revision.status = "active"
    db.commit()
    return revision_out(revision)


# ---- demo -------------------------------------------------------------------------------------------------------------------

PALLET_SOURCES = (("ASRS_OUT", "ASRS", "ASRS_BIN_1"), ("INBOUND_OUT", "INBOUND", "INBOUND_LANE_1"))


def _pallet_stock(db: Session, system: str, bay: str) -> StockLocation | None:
    """The fullest location of `system`. If it has none, up to 20 units of the best-stocked bulk product move there: the total stays the same."""
    stocked = (select(StockLocation).join(Product).where(Product.deleted_at.is_(None), StockLocation.quantity > 0, StockLocation.status == "AVAILABLE")
               .order_by(StockLocation.quantity.desc()).limit(1))
    here = stocked.where(func.upper(StockLocation.system_id).contains(system))
    place = db.scalar(here)
    if place is not None:
        return place
    spare = db.scalar(stocked.where(Product.channel == "bulk"))
    if spare is None:
        return None
    product = _lock_products(db, [spare.product_id])[spare.product_id]
    units = min(20, spare.quantity)
    spare.quantity -= units
    product.stock -= units
    put_stock(product, units, system, bay)
    db.flush()
    return db.scalar(here)


def seed_demo(db: Session, retail: int, bulk: int, replenishments: int) -> dict:
    """Place demo orders (one unit each, paid with a demo payment) and replenishment requests, so a run has work to show."""
    made: dict[str, list] = {"orders": [], "transports": [], "skipped": []}
    user = db.scalar(select(User).where(User.is_active).order_by(User.id))
    if user is None:
        made["skipped"].append("no customer account to place demo orders for")
    for channel, count in (("retail", retail), ("bulk", bulk)):
        if user is None or count <= 0:
            continue
        product = db.scalar(select(Product).where(Product.channel == channel, Product.deleted_at.is_(None), Product.stock >= count)
                            .order_by(Product.sku).limit(1))
        if product is None:
            made["skipped"].append(f"no {channel} product with {count} in stock")
            continue
        for _ in range(count):
            payment = Payment(ref=f"PAY_SIM{uuid4().hex[:10].upper()}", user_id=user.id, amount=Decimal(product.price), currency="INR",
                              status="succeeded", card_last4="0000")
            db.add(payment)
            db.commit()
            orders, _ = order_service.create_orders(db, user, OrderCreate(
                shipping=DEMO_ADDRESS, payment_ref=payment.ref, groups=[OrderGroupIn(channel=channel, items=[OrderLineIn(id=product.id, qty=1)])]))
            made["orders"] += [o.code for o in orders]
    for i in range(max(replenishments, 0)):  # one from each source in turn, or from the other one when only that has stock
        found = next(((source, place) for source, system, bay in (PALLET_SOURCES[i % 2], PALLET_SOURCES[i % 2 - 1])
                      if (place := _pallet_stock(db, system, bay)) is not None), None)
        if found is None:
            made["skipped"].append("no ASRS, inbound or bulk stock to replenish from")
            break
        source, place = found
        sku = db.scalar(select(Product.sku).where(Product.id == place.product_id))
        made["transports"].append(request_replenishment(db, sku, min(5, place.quantity), source, place.system_id, place.location_id)["id"])
    return made
