"""One warehouse service per Kit process (plan WS.4): the ledger on PostgreSQL and the order sync. It is on when WAREHOUSE_LEDGER_URL
is set; then the FMS, the Simulator, the station flow and the WMS views call it instead of the storefront's /simulation routes. Without
it they keep calling the storefront as before. Kit-free apart from reading three settings when it is first needed.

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

    def __getattr__(self, name):
        return getattr(self.ledger, name) if hasattr(Ledger, name) and not name.startswith("_") else getattr(self.client, name)

    def slot_departure(self, port: str, load_id: str, vehicle: str, epoch: int | None = None):
        order = self.ledger.order_of(load_id)
        if order is not None and order["commitment"] != "committed":  # only the first departure, from the source, finds it uncommitted
            self.sync.commit(order["code"])  # ConflictError when the customer's cancel came first: the load stays
        return self.ledger.slot_departure(port, load_id, vehicle, epoch)

    def step(self, now: float) -> dict:
        """One order-sync pass (worker thread). The first one also gives a new ledger the scenario's stock."""
        if not self._seeded:
            self.ledger.seed_inventory(getattr(self.sync.source, "inventory", []))
            self._seeded = True
        return self.sync.step(now)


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


def current() -> Warehouse | None:
    return _service


def reset() -> None:
    """Close the service (extension shutdown, tests)."""
    global _service
    with _lock:
        if _service is not None:
            _service.ledger.close()
        _service = None
