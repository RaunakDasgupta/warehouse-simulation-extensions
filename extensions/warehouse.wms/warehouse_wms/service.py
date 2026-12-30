"""One warehouse service per Kit process (plan WS): the ledger on PostgreSQL and the order sync. The FMS, the Simulator, the station
flow and the WMS views call it; WAREHOUSE_LEDGER_URL names the ledger's database. Without it there is no warehouse: `require` hands out
a stand-in whose every call says what to set. Kit-free apart from reading two settings when it is first needed.

Callers keep their WmsClient habits: a method the ledger has goes to the ledger, anything else (the shop's product and order lists,
the inventory-sheet check) to the storefront client. One more rule lives here: a load leaves its source port only after the shop has
committed its order, so a customer's cancel and the pickup cannot both win.
"""
from __future__ import annotations

import os
import threading
from typing import Callable

from .client import WmsClient
from .ledger import Ledger
from .order_sync import OrderSync, source_from

_lock = threading.Lock()
_service = None


class Warehouse:
    def __init__(self, ledger: Ledger, sync: OrderSync, client: WmsClient):
        self.ledger, self.sync, self.client = ledger, sync, client
        self._seeded = False
        self._run_told = None  # (run ID, state) the shop knows

    def __getattr__(self, name):
        return getattr(self.ledger, name) if hasattr(Ledger, name) and not name.startswith("_") else getattr(self.client, name)

    def slot_departure(self, port: str, load_id: str, vehicle: str, epoch: int | None = None):
        order = self.ledger.order_of(load_id)
        if order is not None and order["commitment"] != "committed":  # only the first departure, from the source, finds it uncommitted
            self.sync.commit(order["code"])  # ConflictError when the customer's cancel came first: the load stays
        return self.ledger.slot_departure(port, load_id, vehicle, epoch)

    def transport_departure(self, code: str):
        """A trolley leaves only after the shop has committed every order on it (all or none), so a customer's cancel cannot slip in."""
        transport = next((t for t in self.ledger.transports() if t["id"] == str(code).strip().upper()), None)
        if transport is not None and transport["state"] == "requested" and transport["source"] == "SORTING_OUT":
            for order_code in transport["orderIds"]:
                self.sync.commit(order_code)  # ConflictError if a cancel came first: the trolley stays requested

    def accept_transport(self, code: str, location: str):
        self.transport_departure(code)  # already done at the pick-up, unless an operator accepts a trolley no vehicle carried
        return self.ledger.accept_transport(code, location)

    def demo_order(self, channel: str) -> dict:
        """Orders stay the shop's: it places this one, and the next order sync brings it here."""
        return self.sync.source.demo_order(channel)

    def step(self, now: float) -> dict:
        """One order-sync pass (worker thread). The first one also gives a new ledger the scenario's stock."""
        if not self._seeded:
            self.ledger.seed_inventory(getattr(self.sync.source, "inventory", []))
            self._seeded = True
        self._tell_run()
        return self.sync.step(now)

    def _tell_run(self) -> None:
        """The shop checks new checkouts of API v1.0 against the open run (architecture slide 94)."""
        report, run = getattr(self.sync.source, "report_run", None), self.ledger.current_run()
        now = (run["runId"], run["state"]) if run else self._run_told and (self._run_told[0], "stopped")
        if report is None or now == self._run_told:
            return
        try:
            report(*now)
        except RuntimeError:
            return  # not delivered: the next step sends it again
        self._run_told = now


def _settings() -> tuple[str, str]:
    try:
        import carb

        settings = carb.settings.get_settings()
        return (settings.get_as_string("/exts/warehouse.wms/orderSource") or "storefront",
                settings.get_as_string("/exts/warehouse.wms/scenarioFile") or "")
    except ImportError:
        return "storefront", ""


def get(base_url: Callable[[], str]) -> Warehouse | None:
    """The process's warehouse service, made on first use; None when WAREHOUSE_LEDGER_URL is not set (the storefront runs the ledger)."""
    global _service
    with _lock:
        if _service is None and os.environ.get("WAREHOUSE_LEDGER_URL"):
            kind, scenario = _settings()
            client = WmsClient(base_url)
            source = source_from(kind, client.request, scenario or None)
            ledger = Ledger(os.environ["WAREHOUSE_LEDGER_URL"])
            _service = Warehouse(ledger, OrderSync(ledger, source), client)
        return _service


class Missing:
    """The warehouse when WAREHOUSE_LEDGER_URL is not set: every call raises a RuntimeError naming it (callers already show those)."""

    def __getattr__(self, name):
        def unavailable(*_, **__):
            raise RuntimeError("The warehouse ledger is not set up: set WAREHOUSE_LEDGER_URL to the store's database (DATABASE_URL in "
                               "storefront/backend/.env; see docs/WINDOWS_TEST.md) and restart Isaac Sim")
        return unavailable


def require(base_url: Callable[[], str]) -> Warehouse | Missing:
    """The warehouse service, or a stand-in that explains what is missing."""
    return get(base_url) or Missing()


def current() -> Warehouse | None:
    return _service


def reset() -> None:
    """Close the service (extension shutdown, tests)."""
    global _service
    with _lock:
        if _service is not None:
            _service.ledger.close()
        _service = None
