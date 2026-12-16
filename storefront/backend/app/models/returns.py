"""What the shop keeps of fulfilment once the warehouse extensions run the warehouse (plan WS): customers' return requests and the
event log of orders, returns and stock receipts. Loads, missions, slots, transports, runs and route revisions live in the extensions'
own ledger (warehouse.wms ledger.py), not here."""
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, JsonType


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


class JourneyEvent(Base):
    """What happened to an order, a return or a stock receipt, in order (accepted, committed, progress, cancelled, ...)."""

    __tablename__ = "journey_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), index=True)
    event: Mapped[str] = mapped_column(String(40))
    detail: Mapped[dict | None] = mapped_column(JsonType)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
