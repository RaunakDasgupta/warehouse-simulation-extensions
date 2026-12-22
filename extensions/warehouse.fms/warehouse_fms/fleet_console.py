"""The fleet console's decisions, apart from the Kit widgets: vehicle states for the scheduler, routes from the active network,
the held-resource list and the queue text."""
from __future__ import annotations

try:
    from . import fleet_scheduler as sch
    from . import route_network as rn
except ImportError:  # loaded by path: the caller registers both modules first
    import fleet_scheduler as sch
    import route_network as rn


MOVEMENTS = {  # route -> (heading, what it shows); the endpoints are read from the scene
    "RetailToPacking": ("Carton AMR", "AutoStore to packing: one order, a batch of four cartons. The same batch goes on to shipping."),
    "RetailToShipping": ("Carton AMR", "Packing to shipping. Two missions carry the same batch."),
    "BulkToOutbound": ("Forklift", "ASRS to the outbound pallet buffer. Reserve the connecting lane."),
    "BulkToOutbound2": ("Forklift", "The second ASRS conveyor to the second outbound place: the other forklift's lane."),
    "InboundToStingray": ("Forklift", "Inbound to the Stingray conveyor's north end. Reserve the connecting lane."),
    "AsrsToStingray": ("Forklift", "ASRS to storage Stingray. Reserve the connecting lane."),
    "TrolleyToStaging": ("Trolley AMR", "Sorting to trolley staging. The AMR carries the trolley."),
    "TrolleyToDispatch": ("Trolley AMR", "Trolley staging to the truck dock (D5): the same full trolley."),
    "TrolleyReturn": ("Trolley AMR", "An empty trolley from the truck dock back to sorting."),
}


def example_movements(stage, missions_path: str) -> list:
    """[(heading, 'SOURCE -> DESTINATION', note)] for every transport leg authored in the scene."""
    group = stage.GetPrimAtPath(missions_path) if stage else None
    items = []
    for route in group.GetChildren() if group else []:
        ends = []
        for side in ("source", "destination"):
            rel = route.GetRelationship("warehouse:" + side)
            targets = rel.GetTargets() if rel else []
            ends.append(targets[0].name if len(targets) == 1 else "unbound")
        heading, note = MOVEMENTS.get(route.GetName(), (route.GetName(), "Authored transport leg."))
        items.append((heading, f"{ends[0]} -> {ends[1]}", note))
    return items


def endpoints(plan: dict) -> tuple:
    """(source port, destination port) names of a checked journey leg."""
    ports = tuple(goal["port"].rsplit("/", 1)[-1] for goal in plan["goals"])
    return ports if len(ports) > 1 else (plan.get("from", ""), *ports)  # a job that goes on after a fault has one goal left


def vehicle_states(records, controls, busy, field, interlocked=(), charging=()) -> list:
    """records: [{id, role, approved, battery}]. A vehicle with no live position is placed at the origin and is not eligible."""
    states = []
    for record in records:
        vid = record["id"]
        live = field.get(vid)
        state = "fault" if vid in interlocked else "busy" if vid in busy else "charging" if vid in charging else "idle"
        states.append(sch.VehicleState(vid, record["role"], state, record.get("battery"), tuple(live[0]) if live else (0.0, 0.0),
                                       bool(record.get("approved")), vid in controls and live is not None))
    return states


def plan_routes(network, plan: dict, vehicle_xy, max_turn: dict):
    """An AMR job's two legs on the authored lanes, or None when Nav2 plans freely (no route revision is active). Pallet AGVs get
    guided legs from router.agv_legs instead (RB.4)."""
    if network is None or plan["role"] == "pallet":
        return None
    source, destination = endpoints(plan)
    return rn.plan_legs(network, plan["role"], vehicle_xy, source, destination, max_turn.get(plan["role"]))


def held_rows(grants: dict, jobs) -> list:
    """One line per held junction or lane: who holds it and who is waiting on it."""
    rows = []
    owners = {}
    for vehicle, (_, held) in grants.items():
        for name in held:
            owners.setdefault(name, vehicle)
    for name in sorted(owners):
        owner = owners[name]
        waiting = [f"{j.vehicle} — {j.detail}" for j in jobs
                   if j.vehicle != owner and j.state == "Waiting" and name in (j.detail or "")]
        rows.append(f"{name}: held by {owner}" + (f" (waiting: {'; '.join(waiting)})" if waiting else ""))
    return rows


def _number(value: float) -> str:
    return f"{value:g}" if value == int(value) else f"{value:.1f}"


def queue_rows(requests, now: float, policy, notes: dict) -> list:
    rows = []
    for request in sch.order_requests(requests, now, policy):
        row = (f"{request.load}: {request.route}, priority {_number(request.priority)} "
               f"(effective {_number(sch.effective_priority(request, now, policy))})")
        if request.id in notes:
            row += f" — {notes[request.id]}"
        rows.append(row)
    return rows


def new_load_error(load: str, in_use) -> str | None:
    load = load.strip()
    if not load or len(load) > 128:
        return "Enter a load / transport ID (1-128 characters)"
    return f"{load} is already queued or moving" if load in in_use else None
