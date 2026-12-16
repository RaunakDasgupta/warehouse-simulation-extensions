"""Read-only operator snapshot. The mission API exposes the latest mission, not a queue listing."""

from dataclasses import dataclass, field

from .client import WmsClient


@dataclass
class Snapshot:
    orders: list = field(default_factory=list)
    products: dict = field(default_factory=dict)
    latest: dict | None = None
    stock: list = field(default_factory=list)
    loads: list = field(default_factory=list)
    slots: list = field(default_factory=list)
    transports: list = field(default_factory=list)
    returns: list = field(default_factory=list)
    reconciliation: dict | None = None
    errors: dict = field(default_factory=dict)


SECTIONS = ("orders", "products", "transport", "stock", "loads", "slots", "transports", "returns", "reconciliation")


def _rows(value, section, keys):
    if not isinstance(value, list) or not all(isinstance(row, dict) and keys <= row.keys() for row in value):
        raise ValueError(f"Invalid {section} response from storefront")
    return value


def observe(base_url, api=None):
    """The shop's order and product lists come from the storefront; everything else from the warehouse ledger (`api`, the service of
    warehouse_wms.service, or its stand-in that says what to set)."""
    snapshot = Snapshot()
    shop = WmsClient(lambda: base_url)
    client = api
    for section in SECTIONS:
        try:
            if section in ("orders", "products") and not base_url:
                raise ValueError("Storefront API URL is not configured")
            if client is None and section not in ("orders", "products"):
                raise RuntimeError("The warehouse ledger is not set up: set WAREHOUSE_LEDGER_URL to the store's database")
            if section == "orders":
                orders = shop.storefront_rows(section)
                if any(not isinstance(o.get("items"), list) or not all(
                    isinstance(item, dict) and {"id", "name", "qty"} <= item.keys()
                    for item in o["items"]
                ) for o in orders):
                    raise ValueError("Invalid order items from storefront")
                snapshot.orders = orders
            elif section == "products":
                snapshot.products = {p["id"]: p for p in shop.storefront_rows(section)}
            elif section == "transport":
                state = client.status()
                if state is not None and (not isinstance(state, dict) or not state.get("orderId")
                                          or "missionId" not in state or not state.get("status")):
                    raise ValueError("Invalid mission status response")
                snapshot.latest = state
            elif section == "stock":
                snapshot.stock = _rows(client.stock(), section, {"sku", "name", "total", "reserved", "available"})
            elif section == "loads":
                snapshot.loads = _rows(client.loads(), section, {"id", "orderId"})
            elif section == "transports":
                snapshot.transports = _rows(client.transports(), section, {"id", "kind", "state"})
            elif section == "returns":
                snapshot.returns = _rows(client.returns(), section, {"id", "orderId", "state"})
            elif section == "reconciliation":
                result = client.reconciliation()
                if not isinstance(result, dict) or not isinstance(result.get("issues"), list) or "ok" not in result:
                    raise ValueError("Invalid reconciliation response")
                snapshot.reconciliation = result
            else:
                snapshot.slots = _rows(client.slots(), section, {"port", "state"})
        except (OSError, ValueError, RuntimeError) as error:
            snapshot.errors[section] = str(error)
    return snapshot


def order_step(order):
    steps = ("Confirmed", "Preparing", "Packed", "Ready for dispatch")
    step = order.get("step")
    return steps[step] if type(step) is int and 0 <= step < len(steps) else "Not reported"


def contents(snapshot, order):
    lines = []
    for item in order.get("items") or []:
        product = snapshot.products.get(item["id"], {})
        lines.append(f"{product.get('sku', item['id'])}  |  {item['name']}  |  "
                     f"Qty: {item['qty']}  |  Available: {product.get('stock', 'not reported')}")
    return "\n".join(lines) or "No line items reported."


def transport_text(snapshot, order_id=None):
    if "transport" in snapshot.errors:
        return f"Unavailable: {snapshot.errors['transport']}"
    mission = snapshot.latest
    if not mission:
        return "No mission reported by the storefront."
    if order_id is not None and mission["orderId"] != order_id:
        return "The latest mission is for another order. No transport details available for this selection."
    fields = (("Mission", "missionId"), ("Order", "orderId"), ("Load", "cartonId"),
              ("Origin", "origin"), ("Destination", "destination"), ("Vehicle", "vehicle"),
              ("Status", "status"), ("Progress (%)", "progress"), ("Error", "error"))
    return "\n".join(f"{label}: {mission.get(key, 'not reported')}" for label, key in fields
                     if key != "error" or mission.get(key))
