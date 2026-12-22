from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class ApiRequest(Base):
    """The recorded answer to a checkout or cancellation of API v1.0: the same request sent again gets it back, never a second effect."""

    __tablename__ = "api_requests"

    kind: Mapped[str] = mapped_column(String(12), primary_key=True)  # checkout or cancellation
    run_id: Mapped[str] = mapped_column(String(40), primary_key=True)  # "" while no warehouse run was reported
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id"))
    request_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[int] = mapped_column(Integer)
    body: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class WarehouseRun(Base):
    """The one run the warehouse last reported (a single row). None yet: the shop sells, and the warehouse picks the orders up later."""

    __tablename__ = "warehouse_run"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    run_id: Mapped[str] = mapped_column(String(40))
    state: Mapped[str] = mapped_column(String(20))
