"""Route planning the way the approved wireframe walks it (R01-R08): the routes library, authoring steps on a candidate network,
the five validation checks, and the status line of each screen. Every edit returns a new canonical network dict, so the candidate's
hash changes and a previous validation no longer counts. Pure Python, so pytest covers it."""
from __future__ import annotations

import copy
import json

try:  # inside Kit the FMS package is importable
    from warehouse_fms import route_network as rn
except ImportError:  # tests register the module under its plain name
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


def place_holding(net: dict, name: str, xy) -> tuple[dict, str]:
    """R02B: a holding point before a junction, where a loaded vehicle waits outside the controlled zone."""
    route(net, name)
    taken = {n["id"] for n in net["nodes"]}
    node_id = next(f"H{i:02d}" for i in range(1, 1000) if f"H{i:02d}" not in taken)
    data = _edit(net)
    data["nodes"].append({"id": node_id, "kind": "holding", "x": float(xy[0]), "y": float(xy[1]), "port": None})
    return canonical(data), node_id


def add_lane(net: dict, name: str, a: str, b: str) -> dict:
    """R02: a straight lane from a to b that this route owns; it carries the route's direction and vehicle/load profile."""
    owner, start, end = route(net, name), node(net, a), node(net, b)
    lane = f"L_{a}_{b}"
    if any(e["id"] == lane for e in net["edges"]):
        raise ValueError(f"Lane {lane} already exists")
    data = _edit(net)
    data["edges"].append({"id": lane, "a": a, "b": b, "points": [[start["x"], start["y"]], [end["x"], end["y"]]],
                          "one_way": owner["one_way"], "roles": [owner["role"]], "resource": None})
    route(data, name)["edges"].append(lane)
    return canonical(data)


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
    """R04B: move a node; the ends of its lanes follow, so the guide regenerates."""
    data = _edit(net)
    moved = node(data, node_id)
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
    linked = {e["a"] for e in data["edges"]} | {e["b"] for e in data["edges"]}
    data["nodes"] = [n for n in data["nodes"] if n["id"] in linked or n["kind"] not in ("holding", "via")]
    return canonical(data)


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
