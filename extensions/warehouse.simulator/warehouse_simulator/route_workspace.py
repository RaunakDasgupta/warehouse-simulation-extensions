"""Route planning the way the approved wireframe walks it (R01-R08): the routes library, authoring steps on a candidate network,
the five validation checks, and the status line of each screen. Every edit returns a new canonical network dict, so the candidate's
hash changes and a previous validation no longer counts. Pure Python, so pytest covers it."""
from __future__ import annotations

import copy
import json
import math

try:  # inside Kit the FMS package is importable
    from warehouse_fms import route_generator as gen, route_network as rn
except ImportError:  # tests register the modules under their plain names
    import route_generator as gen
    import route_network as rn

PROFILES = {"pallet": "Forklift AGV · pallet", "carton": "Nova Carter AMR · carton", "trolley": "iw.hub AMR · trolley"}
CHECKS = (("Graph connectivity and reachability", ("structure", "connectivity")),
          ("Loaded clearance and turning feasibility", ("clearance", "turns")),
          ("Direction, speed and vehicle/load permissions", ("direction", "permissions")),
          ("Conflict resource IDs and waiting locations", ("resources", "holding")),
          ("ApproachPose and DockPose links", ("docking",)))
RULES = ("role", "one_way", "max_speed", "resource")


def canonical(net: dict) -> dict:
    return rn.Network.from_dict(net).to_dict()


def node(net: dict, node_id: str) -> dict:
    found = next((n for n in net["nodes"] if n["id"] == node_id), None)
    if found is None:
        raise ValueError(f"No node {node_id} in the network")
    return found


def route(net: dict, name: str) -> dict:
    found = next((r for r in net.get("routes", []) if r["name"] == name), None)
    if found is None:
        raise ValueError(f"No route named {name}")
    return found


def _edit(net):
    data = copy.deepcopy(net)
    data.setdefault("routes", [])
    return data


def new_route(net: dict, name: str, source: str, destination: str, role: str = "pallet") -> dict:
    """R02A: a route between two access points (their port nodes: the authored approach, linked to the dock pose)."""
    name = name.strip()
    if not name or any(r["name"] == name for r in net.get("routes", [])):
        raise ValueError(f"A route named {name!r} already exists" if name else "Name the route")
    for end in (source, destination):
        if node(net, end)["kind"] != "port":
            raise ValueError(f"{end} is not a port: a route starts and ends at access points")
    if source == destination:
        raise ValueError("A route needs two different access points")
    data = _edit(net)
    data["routes"].append({"name": name, "source": source, "destination": destination, "edges": [], "role": role, "one_way": True,
                           "max_speed": None, "resource": None})
    return canonical(data)


def from_missions(net: dict, journeys) -> dict:
    """The library's first routes: one per scene mission over the existing lanes, for those that have no route yet."""
    known, ports = {r["name"] for r in net.get("routes", [])}, {n["id"] for n in net["nodes"] if n["kind"] == "port"}
    for mission, role, source, destination in journeys:
        if mission not in known and {source, destination} <= ports:
            net = new_route(net, mission, source, destination, role)
    return net


def place_holding(net: dict, name: str | None, xy) -> tuple[dict, str]:
    """R02B: a holding point before a junction, where a loaded vehicle waits outside the controlled zone."""
    if name:
        route(net, name)
    taken = {n["id"] for n in net["nodes"]}
    node_id = next(f"H{i:02d}" for i in range(1, 1000) if f"H{i:02d}" not in taken)
    data = _edit(net)
    data["nodes"].append({"id": node_id, "kind": "holding", "x": float(xy[0]), "y": float(xy[1]), "port": None})
    return canonical(data), node_id


def add_lane(net: dict, name: str | None, a: str, b: str) -> dict:
    """R02: a straight lane from a to b that this route owns; it carries the route's direction and vehicle/load profile. Without a route
    it is a two-way lane for the forklift AGVs."""
    owner, start, end = route(net, name) if name else {"one_way": False, "role": "pallet"}, node(net, a), node(net, b)
    if a == b:
        raise ValueError("A lane needs two different points")
    lane_id = f"L_{a}_{b}"
    if any(e["id"] == lane_id for e in net["edges"]):
        raise ValueError(f"Lane {lane_id} already exists")
    data = _edit(net)
    data["edges"].append({"id": lane_id, "a": a, "b": b, "points": [[start["x"], start["y"]], [end["x"], end["y"]]],
                          "one_way": owner["one_way"], "roles": [owner["role"]], "resource": None})
    if name:
        route(data, name)["edges"].append(lane_id)
    return canonical(data)


def draw_lane(net: dict, name: str | None, start: str, to) -> tuple[dict, str]:
    """R02 on the map: a lane from node `start` to another node, or to a place on the floor, where it makes a holding point. Returns the
    node reached, so the next click goes on from there."""
    if not isinstance(to, str):
        net, to = place_holding(net, name, to)
    return add_lane(net, name, start, to), to


def lane(net: dict, lane_id: str) -> dict:
    found = next((e for e in net["edges"] if e["id"] == lane_id), None)
    if found is None:
        raise ValueError(f"No lane {lane_id} in the network")
    return found


def move_point(net: dict, lane_id: str, index: int, xy) -> dict:
    """Reshape a lane: move one of its bends, or its end (a node: every lane that ends there follows)."""
    edge = lane(net, lane_id)
    if index in (0, len(edge["points"]) - 1):
        end = node(net, edge["a"] if index == 0 else edge["b"])
        return move_node(net, end["id"], xy[0] - end["x"], xy[1] - end["y"])
    data = _edit(net)
    lane(data, lane_id)["points"][index] = [float(xy[0]), float(xy[1])]
    return canonical(data)


def _nearest_on(points, xy) -> tuple[float, int]:
    """(distance from xy to a polyline, index of its nearest segment)."""
    best = (math.inf, 0)
    for i, (p, q) in enumerate(zip(points, points[1:])):
        dx, dy = q[0] - p[0], q[1] - p[1]
        t = max(0.0, min(1.0, ((xy[0] - p[0]) * dx + (xy[1] - p[1]) * dy) / ((dx * dx + dy * dy) or 1.0)))
        best = min(best, (math.dist(xy, (p[0] + t * dx, p[1] + t * dy)), i))
    return best


def add_point(net: dict, lane_id: str, xy) -> tuple[dict, int]:
    """A new bend in a lane, between the two points it lies nearest to; returns its index."""
    index = _nearest_on(lane(net, lane_id)["points"], xy)[1] + 1
    data = _edit(net)
    lane(data, lane_id)["points"].insert(index, [float(xy[0]), float(xy[1])])
    return canonical(data), index


def remove_point(net: dict, lane_id: str, index: int) -> dict:
    if not 0 < index < len(lane(net, lane_id)["points"]) - 1:
        raise ValueError("That is the end of the lane: move it, or delete the lane")
    data = _edit(net)
    del lane(data, lane_id)["points"][index]
    return canonical(data)


AREA_HALF = 3.5  # m: half the side of a junction's controlled area, as in the authored network (route_generator.Params.junction_half)
HOLD_MIN = 3.0  # m along the lane from a junction to where a vehicle waits (route_network.Spec.hold_min)


def _approach(points, centre, end: dict) -> float | None:
    """How far from a new junction, along its lane `points`, the holding point goes: just outside the area. None: the lane's own end
    `end` already is a place to wait there."""
    length, distance = sum(math.dist(p, q) for p, q in zip(points, points[1:])), HOLD_MIN
    outside = lambda x, y: max(abs(x - centre[0]), abs(y - centre[1])) >= AREA_HALF + 0.5
    while distance <= length - 1.0:
        if outside(*gen._split_at(points, distance)[0][-1]):
            return distance
        distance += 0.5
    if end["kind"] in ("holding", "port", "dock") and length >= HOLD_MIN and outside(end["x"], end["y"]):
        return None
    raise ValueError(f"Too narrow for a junction: it is too close to {end['id']}")


def add_junction(net: dict, lane_id: str, xy) -> tuple[dict, str]:
    """A junction where a new lane can branch off: the lane is cut at its nearest point to xy, and gets the controlled area and a holding
    point on each side. A route that owned the lane owns its pieces."""
    edge, taken = lane(net, lane_id), {n["id"] for n in net["nodes"]} | {r["name"] for r in net["resources"]}
    points = [tuple(p) for p in edge["points"]]
    _, i = _nearest_on(points, xy)
    (px, py), (qx, qy) = points[i], points[i + 1]
    t = max(0.0, min(1.0, ((xy[0] - px) * (qx - px) + (xy[1] - py) * (qy - py)) / ((qx - px) ** 2 + (qy - py) ** 2 or 1.0)))
    x, y = px + t * (qx - px), py + t * (qy - py)
    area = [x - AREA_HALF, y - AREA_HALF, x + AREA_HALF, y + AREA_HALF]
    for other in net["resources"]:
        b = other["bounds"]
        if other["kind"] == "junction" and area[0] < b[2] and b[0] < area[2] and area[1] < b[3] and b[1] < area[3]:
            raise ValueError(f"Too narrow for a junction: it is too close to {other['name']}")
    before, after = points[:i + 1] + [(x, y)], [(x, y)] + points[i + 1:]
    name = next(f"J{k}" for k in range(1, 1000) if f"J{k}" not in taken)
    data = _edit(net)
    data["nodes"].append({"id": name, "kind": "junction", "x": x, "y": y, "port": None})
    data["resources"].append({"name": name, "kind": "junction", "bounds": area})
    pieces, back = [], _approach(before[::-1], (x, y), node(net, edge["a"]))
    ahead = _approach(after, (x, y), node(net, edge["b"]))
    ends = [edge["a"], name, edge["b"]]
    if back is not None:
        near, far = gen._split_at(before[::-1], back)
        data, hold = place_holding(data, None, near[-1])
        pieces, before, ends = [far[::-1]], near[::-1], [edge["a"], hold, name, edge["b"]]
    pieces.append(before)
    if ahead is not None:
        near, far = gen._split_at(after, ahead)
        data, hold = place_holding(data, None, near[-1])
        pieces, ends = [*pieces, near, far], [*ends[:-1], hold, edge["b"]]
    else:
        pieces.append(after)
    data = _edit(data)
    made = [{**edge, "id": f"{lane_id}_{k}", "a": a, "b": b, "points": [list(p) for p in piece]}
            for k, (a, b, piece) in enumerate(zip(ends, ends[1:], pieces), 1)]
    data["edges"] = [e for e in data["edges"] if e["id"] != lane_id] + made
    for owner in data["routes"]:
        if lane_id in owner["edges"]:
            owner["edges"] = [e for e in owner["edges"] if e != lane_id] + [e["id"] for e in made]
    return canonical(data), name


def set_lane(net: dict, lane_id: str, direction: str | None = None, role: str | None = None, allowed: bool = True) -> dict:
    """Who may use a lane, and which way: "two-way", "forward" (as drawn) or "backward" (the lane is turned round)."""
    data = _edit(net)
    edge = lane(data, lane_id)
    if direction == "backward":
        edge["a"], edge["b"], edge["points"] = edge["b"], edge["a"], edge["points"][::-1]
    if direction:
        edge["one_way"] = direction != "two-way"
    if role:
        edge["roles"] = sorted(set(edge["roles"]) | {role} if allowed else set(edge["roles"]) - {role})
        if not edge["roles"]:
            raise ValueError("No other vehicle uses this lane: delete the lane instead")
    return canonical(data)


def _drop_loose_nodes(data: dict) -> dict:
    linked = {end for e in data["edges"] for end in (e["a"], e["b"])}
    data["nodes"] = [n for n in data["nodes"] if n["id"] in linked or n["kind"] not in ("holding", "via")]
    return canonical(data)


def delete_lane(net: dict, lane_id: str) -> dict:
    """Remove a lane, and a holding point nothing else leads to. Validation then says whether every journey still has a way."""
    lane(net, lane_id)
    data = _edit(net)
    data["edges"] = [e for e in data["edges"] if e["id"] != lane_id]
    for owner in data["routes"]:
        owner["edges"] = [e for e in owner["edges"] if e != lane_id]
    return _drop_loose_nodes(data)


def pick(net: dict, xy, reach: float, role: str = "pallet") -> tuple | None:
    """What a click on the map means, within `reach` metres: ("node", id), ("point", lane, index) or ("lane", lane), in that order. Only
    lanes `role` may use answer; a place with no lane yet does too."""
    edges = [e for e in net["edges"] if role in e["roles"]]
    others = {end for e in net["edges"] for end in (e["a"], e["b"])} - {end for e in edges for end in (e["a"], e["b"])}
    found = [(math.dist(xy, (n["x"], n["y"])), ("node", n["id"])) for n in net["nodes"] if n["id"] not in others]
    found = [f for f in found if f[0] <= reach] or [(math.dist(xy, p), ("point", e["id"], i)) for e in edges
                                                    for i, p in enumerate(e["points"][1:-1], 1)]
    found = [f for f in found if f[0] <= reach] or [(_nearest_on(e["points"], xy)[0], ("lane", e["id"])) for e in edges]
    return min((f for f in found if f[0] <= reach), default=(0, None))[1]


def set_rules(net: dict, name: str, **rules) -> dict:
    """R03: vehicle and load profile, direction, maximum loaded speed and conflict resource (scenario inputs; validation checks them)."""
    unknown = set(rules) - set(RULES)
    if unknown:
        raise ValueError(f"Unknown route rule {', '.join(sorted(unknown))}")
    data = _edit(net)
    owner = route(data, name)
    owner.update(rules)
    for edge in data["edges"]:
        if edge["id"] in owner["edges"]:
            edge["one_way"], edge["roles"] = bool(owner["one_way"]), [owner["role"]]
    return canonical(data)


def move_node(net: dict, node_id: str, dx: float, dy: float) -> dict:
    """R04B: move a node; the ends of its lanes follow, so the guide regenerates, and so does a junction's controlled area. Ports and
    docks belong to the scene."""
    data = _edit(net)
    moved = node(data, node_id)
    if moved["kind"] in ("port", "dock"):
        raise ValueError(f"{node_id} is fixed to its docking pose in the scene: move the points before it")
    if moved["kind"] == "junction":
        network = rn.Network.from_dict(net)
        area = network.junction_resource(network.nodes[node_id])
        for zone in data["resources"]:
            if zone["name"] == area:
                zone["bounds"] = [v + (dy if i % 2 else dx) for i, v in enumerate(zone["bounds"])]
    moved["x"], moved["y"] = moved["x"] + dx, moved["y"] + dy
    for edge in data["edges"]:
        if edge["a"] == node_id:
            edge["points"][0] = [moved["x"], moved["y"]]
        if edge["b"] == node_id:
            edge["points"][-1] = [moved["x"], moved["y"]]
    return canonical(data)


def duplicate_route(net: dict, name: str, new_name: str) -> dict:
    """R01 Duplicate: the same endpoints and rules under a new name; it owns no lanes yet."""
    source = route(net, name)
    data = new_route(net, new_name, source["source"], source["destination"], source["role"])
    return set_rules(data, new_name.strip(), **{k: source[k] for k in RULES})


def delete_route(net: dict, name: str, busy=()) -> dict:
    """R01 Delete: refused while the route's lanes or conflict resource are occupied or referenced; its own lanes go with it."""
    owner = route(net, name)
    blockers = sorted((set(owner["edges"]) | ({owner["resource"]} if owner["resource"] else set())) & set(busy))
    if blockers:
        raise ValueError(f"{name} is occupied or referenced: {', '.join(blockers)}")
    data = _edit(net)
    data["routes"] = [r for r in data["routes"] if r["name"] != name]
    data["edges"] = [e for e in data["edges"] if e["id"] not in owner["edges"]]
    return _drop_loose_nodes(data)


def export_text(net: dict) -> str:
    return json.dumps(canonical(net), indent=1, sort_keys=True)


def import_text(text: str) -> dict:
    """R01 Import: a network exported from here or another setup. Malformed input is refused, never half-loaded."""
    try:
        data = json.loads(text)
        if not isinstance(data.get("nodes"), list) or not isinstance(data.get("edges"), list):
            raise ValueError("needs nodes and edges lists")
        return canonical(data)
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise ValueError(f"Not a route network: {error}") from error


def check_groups(issues) -> list[tuple[str, bool, list[str]]]:
    """R04/R05: the validator's issues as the five checks, each passed or with the messages that fail it."""
    groups = []
    for title, codes in CHECKS:
        found = [i["message"] for i in issues if i["code"] in codes]
        groups.append((title, not found, found))
    known = {code for _, codes in CHECKS for code in codes}
    other = [i["message"] for i in issues if i["code"] not in known]
    if other:
        groups[0] = (groups[0][0], False, groups[0][2] + other)
    return groups


def route_rows(net: dict, active: dict | None) -> list[tuple[str, str, str]]:
    """R01: (route, direction, status). `active` is the active revision ({number, network}) or None."""
    before = {r["name"]: r for r in (active or {}).get("network", {}).get("routes", [])}
    lanes = {e["id"]: e for e in net["edges"]}
    old_lanes = {e["id"]: e for e in (active or {}).get("network", {}).get("edges", [])}
    rows = []
    for r in net.get("routes", []):
        old = before.get(r["name"])
        same = old == r and all(lanes.get(e) == old_lanes.get(e) for e in r["edges"])
        status = f"Active · r{active['number']}" if same else "Changed in draft" if old else "New in draft"
        rows.append((r["name"], "One-way" if r["one_way"] else "Two-way", status))
    rows += [(name, "One-way" if r["one_way"] else "Two-way", "Deleted in draft") for name, r in before.items()
             if not any(x["name"] == name for x in net.get("routes", []))]
    return sorted(rows)


def next_number(history) -> int:
    return max((r["number"] for r in history or []), default=0) + 1


def status_line(draft_hash: str, outcome, history, activation, configuration) -> str:
    """The footer of each screen: R01 (nothing changed), R02-R03 (draft), R04 (invalid), R05 (validated), R06 (saved), R07 (pending),
    R08 (activated)."""
    history = [r for r in history or [] if r.get("status") != "retired"]
    active = next((r for r in history if r["status"] == "active"), None)
    now = f"r{active['number']}" if active else "none"
    saved = next((r for r in history if r.get("networkHash") == draft_hash), None)
    if saved and saved["status"] == "active":
        if (activation or {}).get("number") == saved["number"]:
            return f"Saved r{saved['number']} · Active r{saved['number']} · Activation event recorded"
        setup = f"Configuration {configuration:02d}" if configuration else "No saved setup"
        return f"{setup} · Graph {now} active · No live graph changes"
    if saved:
        pending = activation if (activation or {}).get("number") == saved["number"] and activation.get("state") != "active" else None
        if pending:
            area = (pending.get("waiting") or (None,))[0]
            return f"Saved r{saved['number']} pending · Active {now} · " + (f"{area} occupied" if area else "checking clearance")
        return f"Saved r{saved['number']} · Active {now} · Activation not requested"
    draft = f"Draft r{next_number(history)}"
    if outcome is not None and outcome.hash == draft_hash:
        return f"{draft} {'validated' if outcome.passed else 'invalid'} · Active {now} unchanged"
    return f"{draft} · Active {now}"
