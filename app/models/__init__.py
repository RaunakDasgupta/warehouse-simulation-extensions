"""Importing every model here makes sure `create_all` sees all of the tables."""
from app.models.import_job import ImportJob
from app.models.order import Order, OrderItem
from app.models.payment import Payment
from app.models.product import Product, StockLocation
from app.models.employee import Employee
from app.models.user import User
from app.models.warehouse import JourneyEvent, Load, Mission, ReturnRequest, RouteRevision, SideEffect, SimRun, Slot, Transport

__all__ = ["Employee", "ImportJob", "Order", "OrderItem", "Payment", "Product", "StockLocation", "User", "JourneyEvent", "Load", "Mission", "ReturnRequest", "RouteRevision", "SideEffect", "SimRun", "Slot", "Transport"]
