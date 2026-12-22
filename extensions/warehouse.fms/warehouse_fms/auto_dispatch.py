"""What the FMS does by itself while a run is running: which load needs a scene object, a vehicle, the emulated packing step, its shipping
receipt or its dispatch. Pure functions over the rows the storefront reports (loads, slots, transports), so pytest covers every rule without Kit."""
from __future__ import annotations

import math
from dataclasses import dataclass

PACK_SECONDS = 6.0
OVERFLOW_POINTS, STARVED_POINTS = 4.0, 2.0  # priority points; less than the most a long wait can add (Policy.aging_cap)
DISPATCH_SECONDS = 10.0  # how long a received load stands at its port before the truck takes it
DISPATCH = "DISPATCH"  # the slot ledger's name for the truck, like PACKING_STATION
PACKING_STATION = "PACKING"  # the slot ledger's name for the emulated packing step (it is not a vehicle)
# Two forklift lanes (owner, 2026-12-17: separate pick-up and drop-off places for both forklifts): new pallets take turns between the two
# ASRS conveyors (a busy one is skipped), and each lane's route takes its pallet to that lane's own outbound drop.
SOURCES = {"carton": ("AUTOSTORE_OUT",), "pallet": ("ASRS_OUT", "ASRS_OUT_2")}
LEGS = {("carton", "AUTOSTORE_OUT"): "RetailToPacking", ("carton", "PACKING_OUT"): "RetailToShipping", ("pallet", "ASRS_OUT"): "BulkToOutbound",
        ("pallet", "ASRS_OUT_2"): "BulkToOutbound2"}
HANDOFF = {"carton": ("SHIPPING_IN",), "pallet": ("OUTBOUND_PALLET", "OUTBOUND_PALLET_2")}  # where a load is received and shipped
TRANSPORT_ROUTES = {("replenishment", "INBOUND_OUT"): "InboundToStingray", ("replenishment", "ASRS_OUT"): "AsrsToStingray",
                    ("trolley", "SORTING_OUT"): "TrolleyToStaging", ("trolley", "TROLLEY_STAGING"): "TrolleyToDispatch",
                    ("empty_trolley", "TROLLEY_DISPATCH"): "TrolleyReturn"}
TROLLEYS = ("trolley", "empty_trolley")
TROLLEY_STOPS = {"TROLLEY_STAGING": "trolley_release", "TROLLEY_DISPATCH": "trolley_dispatch"}  # where a full one waits -> what ends the wait


@dataclass(frozen=True)
class Action:
    kind: str  # spawn | dispatch | pack_start | pack_done | receipt | ship_start | ship | dispatch_transport | trolley_release | trolley_dispatch
    load: str
    port: str = ""
    route: str = ""
    order: str = ""


def kind_of(load_id: str) -> str | None:
    return "carton" if load_id.startswith("CARTON_") else "pallet" if load_id.startswith("PALLET_") else None


def trolley_turn(transports) -> str | None:
    """The one trolley that may move now: the empty one coming back, then a full one past the sorter, then the oldest at the sorter.
    shortcut: one trolley in the loop at a time, as there is one trolley AMR; reserve places at the buffer and dock when there are more."""
    live = [t for t in transports if t.get("kind") in TROLLEYS and (t.get("state") == "requested" or in_buffer_or_dock(t))]
    rank = lambda t: (t["kind"] != "empty_trolley", t.get("source") == "SORTING_OUT" and t["state"] == "requested", str(t.get("id")))
    return min(live, key=rank)["id"] if live else None


def in_buffer_or_dock(transport) -> bool:
    """A full trolley set down where it only waits: its journey is not over."""
    return transport.get("kind") == "trolley" and transport.get("state") == "accepted" and transport.get("destination") in TROLLEY_STOPS


def urgency(source, destination, slots):
    """(points, why) a request gains now for what it does to the packing step (V8 slide 15: threatened overflow, station starvation).
    An order's dispatch cutoff is not ranked: the shop's orders carry none. Waiting time counts through the scheduler's aging."""
    state = {row.get("port"): row.get("state") for row in slots or []}
    put, out = state.get("PACKING_IN"), state.get("PACKING_OUT")
    if source == "PACKING_OUT" and put == "occupied" and out == "occupied":
        return OVERFLOW_POINTS, "packing is full on both sides"
    if destination == "PACKING_IN" and put == "empty" and out == "empty":
        return STARVED_POINTS, "packing has nothing to pack"
    return 0.0, ""


def plan_actions(loads, slots, busy, now: float, timers: dict, transports=(),
                 dispatch_seconds: float = DISPATCH_SECONDS, last_spawn: dict | None = None) -> list[Action]:
    """The next steps, oldest load first. `busy` holds the load/transport IDs already queued or being driven; `timers` maps a load to
    the simulation time its packing or its wait for dispatch began, and `now` is simulation time too. `last_spawn` maps a load kind to
    the source it was last created at; the next one starts looking at the source after it.
    Nothing here changes state: the caller performs an action and the ledger reflects it on the next read."""
    slot = {row.get("port"): row for row in slots or []}
    actions: list[Action] = []

    def timed(code, port, name, seconds, done):
        waited = now - timers.get(code, math.inf)
        if waited < 0:  # not started, or started before the timeline was stopped and set back to zero
            actions.append(Action(f"{name}_start", code, port=port))
        elif waited >= seconds:
            actions.append(Action(done, code, port=port))

    claimed_ports: set[str] = set()
    for load in sorted(loads or [], key=lambda row: str(row.get("id"))):
        code, kind, state, place = load.get("id", ""), kind_of(load.get("id", "")), load.get("state"), load.get("location")
        if kind is None or code in busy or slot.get(place, {}).get("blocked"):  # a station out of service starts nothing (V8 slide 18)
            continue
        if state == "planned":
            sources = SOURCES[kind]
            last = (last_spawn or {}).get(kind)
            if last in sources:
                start = sources.index(last) + 1
                sources = sources[start:] + sources[:start]
            port = next((p for p in sources if slot.get(p, {}).get("state") == "empty" and not slot.get(p, {}).get("blocked")
                         and p not in claimed_ports), None)
            if port is not None:
                claimed_ports.add(port)
                actions.append(Action("spawn", code, port=port, order=str(load.get("orderId", ""))))
        elif state == "placed" and slot.get(place, {}).get("loadId") == code:
            if (kind, place) in LEGS:
                actions.append(Action("dispatch", code, port=place, route=LEGS[(kind, place)], order=str(load.get("orderId", ""))))
            elif place == "PACKING_IN" and kind == "carton":
                timed(code, place, "pack", PACK_SECONDS, "pack_done")
            elif place in HANDOFF[kind]:
                actions.append(Action("receipt", code, port=place, order=str(load.get("orderId", ""))))
        elif state == "at_shipping" and place in HANDOFF[kind] and slot.get(place, {}).get("loadId") == code and slot[place]["state"] == "occupied":
            timed(code, place, "ship", dispatch_seconds, "ship")
    turn = trolley_turn(transports or [])
    for transport in sorted(transports or [], key=lambda row: str(row.get("id"))):
        if transport.get("kind") in TROLLEYS and (transport.get("id") != turn or turn in busy):
            continue
        if in_buffer_or_dock(transport):
            stop = transport["destination"]
            if slot.get(stop, {}).get("blocked"):
                continue
            timed(transport["id"], stop, "ship", dispatch_seconds, TROLLEY_STOPS[stop])
            continue
        route = TRANSPORT_ROUTES.get((transport.get("kind"), transport.get("source")))
        if route and transport.get("state") == "requested" and transport.get("id") not in busy and not slot.get(transport["source"], {}).get("blocked"):
            actions.append(Action("dispatch_transport", transport["id"], port=transport["source"], route=route))
    return actions
