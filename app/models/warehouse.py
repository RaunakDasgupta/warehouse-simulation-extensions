"""The warehouse ledger behind /simulation: loads, missions, port slots, transports, returns, runs, route revisions and the journey log.

The storefront is the source of truth for the Isaac Sim extensions: they move objects in the scene only after these rows accept the step.
"""
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, JsonType


class SimRun(Base):
    """One simulation run. `epoch` grows with every run, so a message from an older run is refused (fencing)."""

    __tablename__ = "sim_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    state: Mapped[str] = mapped_column(String(20), default="ready")  # ready, running, paused, stopped
    epoch: Mapped[int] = mapped_column(Integer)
    manifest_sha256: Mapped[str] = mapped_column(String(64))
    scene_sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    @property
    def code(self) -> str:
        return f"RUN_{self.id:04d}"


class Load(Base):
    """The physical thing that moves for an order: a carton (retail) or a pallet (bulk). Its id is also the scene object's name."""

    __tablename__ = "loads"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # CARTON_1001, PALLET_1002
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    kind: Mapped[str] = mapped_column(String(10))  # carton or pallet
    state: Mapped[str] = mapped_column(String(12), default="planned")  # planned, placed, in_transit, at_shipping, cancelled
    location: Mapped[str | None] = mapped_column(String(40))
    vehicle: Mapped[str | None] = mapped_column(String(40))
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Mission(Base):
    """The picking mission of a retail order, claimed and reported on by the extensions."""

    __tablename__ = "missions"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    load_id: Mapped[str] = mapped_column(ForeignKey("loads.id"))
    status: Mapped[str] = mapped_column(String(40), default="pending", index=True)
    run_code: Mapped[str | None] = mapped_column(String(20))
    epoch: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(String(500))
    report: Mapped[dict | None] = mapped_column(JsonType)  # the last telemetry the simulator sent
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), index=True)


class Slot(Base):
    """One port in the scene (AUTOSTORE_OUT, PACKING_IN...). At most one load reserves or occupies it."""

    __tablename__ = "slots"

    port: Mapped[str] = mapped_column(String(40), primary_key=True)
    role: Mapped[str] = mapped_column(String(30), default="")
    system: Mapped[str] = mapped_column(String(40), default="")
    state: Mapped[str] = mapped_column(String(12), default="empty")  # empty, reserved, occupied, unknown
    load_id: Mapped[str | None] = mapped_column(String(40))
    vehicle: Mapped[str | None] = mapped_column(String(40))
    blocked: Mapped[bool] = mapped_column(Boolean, default=False)
    note: Mapped[str | None] = mapped_column(String(200))


class Transport(Base):
    """A move that is not an order's load: a replenishment (stock to the Stingray buffer) or a trolley of retail orders."""

    __tablename__ = "transports"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(15))  # replenishment or trolley
    state: Mapped[str] = mapped_column(String(12), default="requested")  # requested, accepted, aborted
    source: Mapped[str] = mapped_column(String(40))
    destination: Mapped[str | None] = mapped_column(String(40))
    product_id: Mapped[str | None] = mapped_column(ForeignKey("products.id"))
    qty: Mapped[int] = mapped_column(Integer, default=0)
    system_id: Mapped[str | None] = mapped_column(String(40))
    location_id: Mapped[str | None] = mapped_column(String(60))
    order_ids: Mapped[list | None] = mapped_column(JsonType)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    @property
    def code(self) -> str:
        return f"TR_{self.id:04d}"


class ReturnRequest(Base):
    __tablename__ = "returns"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    lines: Mapped[list] = mapped_column(JsonType)  # [{"sku": ..., "qty": ...}]
    state: Mapped[str] = mapped_column(String(12), default="requested")  # requested, accepted, rejected, uncertain
    reason: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    @property
    def code(self) -> str:
        return f"RET_{self.id:04d}"


class SideEffect(Base):
    """Something the simulator is about to do in the scene (create a load object...), recorded first and verified after."""

    __tablename__ = "sim_effects"

    key: Mapped[str] = mapped_column(String(120), primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("sim_runs.id"))
    mission_id: Mapped[int | None] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(40))
    epoch: Mapped[int] = mapped_column(Integer)
    observed: Mapped[bool | None] = mapped_column(Boolean)


class RouteRevision(Base):
    """A saved route network. Only a validated draft can be activated, and only while no traffic resource is held."""

    __tablename__ = "route_revisions"

    number: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    network: Mapped[dict] = mapped_column(JsonType)
    network_hash: Mapped[str] = mapped_column(String(128))
    note: Mapped[str | None] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(10), default="draft")  # draft, active, retired
    validation: Mapped[dict | None] = mapped_column(JsonType)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class JourneyEvent(Base):
    """What happened to a load, order or transport, in order. GET /simulation/journeys/{code} reads it."""

    __tablename__ = "journey_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), index=True)
    event: Mapped[str] = mapped_column(String(40))
    detail: Mapped[dict | None] = mapped_column(JsonType)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
