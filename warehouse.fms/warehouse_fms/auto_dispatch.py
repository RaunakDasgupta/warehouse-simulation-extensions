"""What the FMS does by itself while a run is running: which load needs a scene object, a vehicle, the emulated packing step or its shipping
receipt. Pure functions over the rows the storefront reports (loads, slots, transports), so pytest covers every rule without Kit."""
from __future__ import annotations

from dataclasses import dataclass

PACK_SECONDS = 6.0
PACKING_STATION = "PACKING"  # the slot ledger's name for the emulated packing step (it is not a vehicle)
SOURCES = {"carton": "AUTOSTORE_OUT", "pallet": "ASRS_OUT"}
LEGS = {("carton", "AUTOSTORE_OUT"): "RetailToPacking", ("carton", "PACKING_OUT"): "RetailToShipping", ("pallet", "ASRS_OUT"): "BulkToOutbound"}
HANDOFF = {"carton": "SHIPPING_IN", "pallet": "OUTBOUND_PALLET"}
TRANSPORT_ROUTES = {("replenishment", "INBOUND_OUT"): "InboundToStingray", ("replenishment", "ASRS_OUT"): "AsrsToStingray",
                    ("trolley", "SORTING_OUT"): "TrolleyToStaging"}


@dataclass(frozen=True)
class Action:
    kind: str  # spawn | dispatch | pack_start | pack_done | receipt | dispatch_transport
    load: str
    port: str = ""
    route: str = ""
    order: str = ""


def kind_of(load_id: str) -> str | None:
    return "carton" if load_id.startswith("CARTON_") else "pallet" if load_id.startswith("PALLET_") else None


def plan_actions(loads, slots, busy, now: float, pack_started: dict, transports=()) -> list[Action]:
    """The next steps, oldest load first. `busy` holds the load/transport IDs already queued or being driven; `pack_started` maps a load to
    the time its packing began. Nothing here changes state: the caller performs an action and the ledger reflects it on the next read."""
    slot = {row.get("port"): row for row in slots or []}
    actions: list[Action] = []
    claimed_ports: set[str] = set()
    for load in sorted(loads or [], key=lambda row: str(row.get("id"))):
        code, kind, state, place = load.get("id", ""), kind_of(load.get("id", "")), load.get("state"), load.get("location")
        if kind is None or code in busy:
            continue
        if state == "planned":
            port = SOURCES[kind]
            row = slot.get(port, {})
            if row.get("state") == "empty" and not row.get("blocked") and port not in claimed_ports:
                claimed_ports.add(port)
                actions.append(Action("spawn", code, port=port, order=str(load.get("orderId", ""))))
        elif state == "placed" and slot.get(place, {}).get("loadId") == code:
            if (kind, place) in LEGS:
                actions.append(Action("dispatch", code, port=place, route=LEGS[(kind, place)], order=str(load.get("orderId", ""))))
            elif place == "PACKING_IN" and kind == "carton":
                if code not in pack_started:
                    actions.append(Action("pack_start", code, port=place))
                elif now - pack_started[code] >= PACK_SECONDS:
                    actions.append(Action("pack_done", code, port=place))
            elif place == HANDOFF[kind]:
                actions.append(Action("receipt", code, port=place, order=str(load.get("orderId", ""))))
    for transport in sorted(transports or [], key=lambda row: str(row.get("id"))):
        route = TRANSPORT_ROUTES.get((transport.get("kind"), transport.get("source")))
        if route and transport.get("state") == "requested" and transport.get("id") not in busy:
            actions.append(Action("dispatch_transport", transport["id"], port=transport["source"], route=route))
    return actions
