from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Identity, Integer, Numeric, String, event, func
from sqlalchemy.orm import Mapped, mapped_column, object_session, relationship

from app.db.base import Base

# the four fulfilment steps; the storefront shows them as Confirmed, Preparing, Packed, Ready for dispatch
STEPS = ("Confirmed", "Preparing", "Packed", "Ready for dispatch")


class Order(Base):
    """One order. Retail and bulk items are fulfilled separately, so a checkout can create two of these."""

    __tablename__ = "orders"

    # the visible order number is ORD_ + this id (1001 and up), see `code`
    id: Mapped[int] = mapped_column(Integer, Identity(start=1001), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    payment_id: Mapped[int | None] = mapped_column(ForeignKey("payments.id"), index=True)
    channel: Mapped[str] = mapped_column(String(10))
    step: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # open: can be cancelled; committed: the warehouse has it (picked, on a trolley, or received); cancelling: waits for the
    # warehouse to remove its load; cancelled: stock is back
    commitment: Mapped[str] = mapped_column(String(12), default="open", server_default="open")
    # the warehouse took the order (thin order API): from then on a cancel waits for it to discard the load
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # every change bumps version and changed_at, so the warehouse's order feed can read only what changed since its cursor
    version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    # what the checkout asked for, so a retried checkout with the same payment gets the same orders back
    request_hash: Mapped[str | None] = mapped_column(String(64))
    total: Mapped[Decimal] = mapped_column(Numeric(12, 2))

    # who ordered, as of the order (the account's name can change later)
    customer_name: Mapped[str] = mapped_column(String(120))
    customer_email: Mapped[str] = mapped_column(String(254))

    # where it is going
    ship_full_name: Mapped[str] = mapped_column(String(120))
    ship_phone: Mapped[str] = mapped_column(String(30))
    ship_line1: Mapped[str] = mapped_column(String(200))
    ship_line2: Mapped[str] = mapped_column(String(200), default="", server_default="")
    ship_city: Mapped[str] = mapped_column(String(80), index=True)
    ship_state: Mapped[str] = mapped_column(String(80), index=True)
    ship_pin: Mapped[str] = mapped_column(String(10))

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)

    items: Mapped[list["OrderItem"]] = relationship(back_populates="order", cascade="all, delete-orphan", order_by="OrderItem.id")
    loads: Mapped[list["Load"]] = relationship(order_by="Load.id", lazy="selectin", viewonly=True)  # noqa: F821 (app.models.warehouse)

    __table_args__ = (
        CheckConstraint("step BETWEEN 0 AND 3", name="step_valid"),
        CheckConstraint("channel IN ('retail', 'bulk')", name="channel_valid"),
        CheckConstraint("total >= 0", name="total_not_negative"),
        CheckConstraint("commitment IN ('open', 'committed', 'cancelling', 'cancelled')", name="commitment_valid"),
    )

    @property
    def code(self) -> str:
        return f"ORD_{self.id:04d}"


class OrderItem(Base):
    """A line of an order. Name, size and price are copied from the product at the time, so later edits do not change old orders."""

    __tablename__ = "order_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    size: Mapped[str | None] = mapped_column(String(60))
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    qty: Mapped[int] = mapped_column(Integer)

    order: Mapped[Order] = relationship(back_populates="items")

    __table_args__ = (CheckConstraint("qty >= 1", name="qty_positive"),)


@event.listens_for(Order, "before_insert")
def _created(mapper, connection, order: Order) -> None:
    order.changed_at = datetime.now(timezone.utc)


@event.listens_for(Order, "before_update")
def _changed(mapper, connection, order: Order) -> None:
    if object_session(order).is_modified(order, include_collections=False):
        order.version = (order.version or 0) + 1
        order.changed_at = datetime.now(timezone.utc)
