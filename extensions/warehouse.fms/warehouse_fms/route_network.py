"""The authored route network: lanes between docking nodes, controlled junctions with holding points, validation and routing.

Pure Python (no USD, no ROS) so the Simulator, the FMS and the tests all use the same rules. Coordinates are map metres.
"""
from __future__ import annotations

import hashlib
import heapq
import json
import math
from dataclasses import dataclass, field, replace
from typing import Callable

ROLES = ("pallet", "carton", "trolley")
NODE_KINDS = ("port", "dock", "junction", "holding", "via")
JUNCTION_DEGREE = 3
DEFAULT_MAX_TURN = {"pallet": 70.0, "carton": 180.0, "trolley": 180.0}
# the tightest loaded turn a role can steer (fleet_stacks.TURNING_RADIUS: the forklift's Smac minimum_turning_radius); the Carters turn in place
DEFAULT_TURN_RADIUS = {"pallet": 2.0}
# fastest loaded speed a route may set: the forklift command gate rejects more (fleet_stacks.FORKLIFT_LIMIT); AMR limits not commissioned yet
DEFAULT_MAX_SPEED = {"pallet": 2.25}


@dataclass(frozen=True)
class Node:
    id: str
    kind: str
    x: float
    y: float
    port: str | None = None  # the port (or charge dock) this node is the docking point of


@dataclass(frozen=True)
class Edge:
    id: str
    a: str
    b: str
    points: tuple
    one_way: bool = False  # travel only from a to b
    roles: tuple = ROLES
    resource: str | None = None  # a capacity-one lane (narrow or one-way) this edge belongs to


@dataclass(frozen=True)
class Resource:
    name: str
    kind: str  # junction or lane
    bounds: tuple


@dataclass(frozen=True)
class Issue:
    code: str  # structure, connectivity, direction, clearance, turns, permissions, resources, holding or docking
    subject: str
    message: str
    at: tuple | None = None  # map point to highlight, when the issue has one


@dataclass(frozen=True)
class NamedRoute:
    """An operator route (wireframe R01-R03): its endpoints, the lanes it owns and the rules it carries."""

    name: str
    source: str  # port node ids
    destination: str
    edges: tuple = ()  # lanes drawn for this route; the rest of its path runs over shared lanes
    role: str = "pallet"  # vehicle and load profile
    one_way: bool = True
    max_speed: float | None = None  # loaded, m/s
    resource: str | None = None  # the conflict resource it enters exclusively


@dataclass(frozen=True)
class Route:
    nodes: list
    edges: list
    points: list
    length: float
    resources: list


@dataclass
class Spec:
    """What the network must satisfy: the scene's docking poses, the journeys and the measured vehicle envelopes."""

    ports: dict
    docks: dict  # name -> (x, y, role)
    journeys: list  # (name, role, source port, destination port)
    radii: dict
    clearance: Callable | None = None  # free space (metres) around a polyline; None skips the check
    max_turn_deg: dict = field(default_factory=lambda: dict(DEFAULT_MAX_TURN))
    dock_tol: float = 0.25
    hold_min: float = 3.0
    turn_radius: dict = field(default_factory=lambda: dict(DEFAULT_TURN_RADIUS))
    max_speed: dict = field(default_factory=lambda: dict(DEFAULT_MAX_SPEED))
    poses: dict = field(default_factory=dict)  # port -> (x, y, yaw) of its docked vehicle, for the drive check of the guided AGVs


def _xy(value):
    return (float(value[0]), float(value[1]))


@dataclass
class Network:
    nodes: dict
    edges: dict
    resources: dict
    routes: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict) -> "Network":
        nodes = {n["id"]: Node(n["id"], n["kind"], float(n["x"]), float(n["y"]), n.get("port")) for n in data.get("nodes", [])}
        edges = {e["id"]: Edge(e["id"], e["a"], e["b"], tuple(_xy(p) for p in e["points"]), bool(e.get("one_way", False)),
                               tuple(e.get("roles", ROLES)), e.get("resource")) for e in data.get("edges", [])}
        resources = {r["name"]: Resource(r["name"], r["kind"], tuple(float(v) for v in r["bounds"]))
                     for r in data.get("resources", [])}
        routes = {r["name"]: NamedRoute(r["name"], r["source"], r["destination"], tuple(r.get("edges", ())), r.get("role", "pallet"),
                                        bool(r.get("one_way", True)), None if r.get("max_speed") is None else float(r["max_speed"]),
                                        r.get("resource")) for r in data.get("routes", [])}
        return cls(nodes, edges, resources, routes)

    def to_dict(self) -> dict:
        """Canonical form: the same network always serializes (and hashes) the same, whatever order it was authored in."""
        data = {
            "nodes": [{"id": n.id, "kind": n.kind, "x": n.x, "y": n.y, "port": n.port} for n in sorted(self.nodes.values(), key=lambda n: n.id)],
            "edges": [{"id": e.id, "a": e.a, "b": e.b, "points": [list(p) for p in e.points], "one_way": e.one_way,
                       "roles": sorted(e.roles), "resource": e.resource} for e in sorted(self.edges.values(), key=lambda e: e.id)],
            "resources": [{"name": r.name, "kind": r.kind, "bounds": list(r.bounds)}
                          for r in sorted(self.resources.values(), key=lambda r: r.name)],
        }
        if self.routes:  # only when there are any, so a network saved before named routes keeps its hash
            data["routes"] = [{"name": r.name, "source": r.source, "destination": r.destination, "edges": sorted(r.edges), "role": r.role,
                               "one_way": r.one_way, "max_speed": r.max_speed, "resource": r.resource}
                              for r in sorted(self.routes.values(), key=lambda r: r.name)]
        return data

    def hash(self) -> str:
        return hashlib.sha256(json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def _arcs(self, role: str):
        """Directed arcs usable by `role`: node -> [(neighbour, edge, forward)]."""
        graph: dict = {}
        for edge in self.edges.values():
            if role not in edge.roles:
                continue
            graph.setdefault(edge.a, []).append((edge.b, edge, True))
            if not edge.one_way:
                graph.setdefault(edge.b, []).append((edge.a, edge, False))
        return graph

    def junction_resource(self, node: Node) -> str | None:
        for resource in sorted(self.resources.values(), key=lambda r: r.name):
            x0, y0, x1, y1 = resource.bounds
            if resource.kind == "junction" and x0 <= node.x <= x1 and y0 <= node.y <= y1:
                return resource.name
        return None

    def junction_bounds(self, node: Node):
        resource = self.resources.get(self.junction_resource(node) or "")
        return resource.bounds if resource else None

    def zones(self) -> list[dict]:
        """The capacity-one areas for the fleet's traffic grants: junctions, and lanes with the direction of their one-way edges."""
        direction: dict = {}
        for edge in self.edges.values():
            if edge.resource and edge.one_way:
                (x0, y0), (x1, y1) = edge.points[0], edge.points[-1]
                length = math.hypot(x1 - x0, y1 - y0)
                if length > 0:
                    direction.setdefault(edge.resource, ((x1 - x0) / length, (y1 - y0) / length))
        return [{"name": r.name, "bounds": r.bounds, "direction": direction.get(r.name)}
                for r in sorted(self.resources.values(), key=lambda r: r.name)]


def nearest_node(network: Network, xy, max_distance: float, role: str | None = None) -> str | None:
    """The nearest node, or with `role` the nearest one on a lane that vehicle type may use."""
    allowed = None if role is None else {end for e in network.edges.values() if role in e.roles for end in (e.a, e.b)}
    best = min((n for n in network.nodes.values() if allowed is None or n.id in allowed), key=lambda n: math.dist((n.x, n.y), xy), default=None)
    return best.id if best and math.dist((best.x, best.y), xy) <= max_distance else None


WIDER = {"trolley": 0.6}  # m: a carried trolley's circle is that much larger than a carton AMR's (1.4 to 0.8), so it keeps the same margin
CORRIDOR_HALF_WIDTH, SPUR_HALF_WIDTH = 2.0, 1.5  # m: a 4 m main corridor and 3 m spurs to the ports and docks (V8 slide 08)


HERE = "HERE"


def joined(network: Network, xy, role: str, reach: float = 3.0) -> "Network":
    """The graph with a node HERE at the nearest point of the role's lanes, for a vehicle that stopped in the middle of a lane.
    ValueError when no lane of its own is within `reach` metres."""
    best = None
    for edge in network.edges.values():
        if role not in edge.roles:
            continue
        for i, (a, b) in enumerate(zip(edge.points, edge.points[1:])):
            size = (b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2
            t = max(0.0, min(1.0, ((xy[0] - a[0]) * (b[0] - a[0]) + (xy[1] - a[1]) * (b[1] - a[1])) / size)) if size else 0.0
            at = (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))
            if best is None or math.dist(xy, at) < best[0]:
                best = math.dist(xy, at), edge, i, at
    if best is None or best[0] > reach:
        raise ValueError(f"no {role} lane within {reach:g} m")
    _, edge, i, at = best
    halves = [replace(edge, id=f"{edge.id}<", b=HERE, points=(*edge.points[:i + 1], at)),
              replace(edge, id=f"{edge.id}>", a=HERE, points=(at, *edge.points[i + 1:]))]
    edges = {name: e for name, e in network.edges.items() if name != edge.id}
    return replace(network, nodes={**network.nodes, HERE: Node(HERE, "via", *at)}, edges={**edges, **{e.id: e for e in halves}})


def corridor(network: Network, role: str) -> list:
    """The floor a vehicle type may use: [(lane points, half width)]."""
    ends = {n.id for n in network.nodes.values() if n.kind in ("port", "dock")}
    return [(list(e.points), (SPUR_HALF_WIDTH if {e.a, e.b} & ends else CORRIDOR_HALF_WIDTH) + WIDER.get(role, 0.0))
            for e in sorted(network.edges.values(), key=lambda e: e.id) if role in e.roles]


def _oriented(edge: Edge, forward: bool):
    return list(edge.points) if forward else list(reversed(edge.points))


def _smooth_nodes(points, node_indices, limit_deg, reach=2.5):
    """Round the corners of a route where it turns inside a node (a junction): cut each too-sharp vertex into gentler ones.

    A cut vertex becomes two, which may still be too sharp for a very tight corner, so cutting repeats on the new vertices.
    """
    flexible = {points[i] for i in node_indices}
    for _ in range(4):
        changed = False
        for i in range(len(points) - 2, 0, -1):
            a, b, c = points[i - 1], points[i], points[i + 1]
            if b in flexible and _turn_deg(a, b, c) > limit_deg:
                la, lc = math.dist(a, b), math.dist(b, c)
                ra, rc = min(reach, la / 2.0) / la, min(reach, lc / 2.0) / lc
                new = [(b[0] + (a[0] - b[0]) * ra, b[1] + (a[1] - b[1]) * ra), (b[0] + (c[0] - b[0]) * rc, b[1] + (c[1] - b[1]) * rc)]
                points[i:i + 1] = new
                flexible.update(new)
                changed = True
        if not changed:
            break
    return points


DRAWN_COST = 0.1  # a metre on a lane the operator drew for this journey counts as this much, so it wins over a shorter shared way


def _named_for(network: Network, start: str, goal: str, role: str) -> list:
    """The operator's routes for the drive from access point `start` to `goal` (Setup > Routes)."""
    return [r for r in network.routes.values() if r.role == role and (
        (r.source, r.destination) == (start, goal) or not r.one_way and (r.destination, r.source) == (start, goal))]


def drawn_lanes(network: Network, start: str, goal: str, role: str) -> frozenset:
    """The lanes the operator drew for that drive."""
    return frozenset(e for r in _named_for(network, start, goal, role) for e in r.edges)


def loaded_speed(network: Network, start: str, goal: str, role: str) -> float | None:
    """The maximum loaded speed (m/s) the operator set for that drive (R03), or None: the vehicle's own loaded speed."""
    return min((r.max_speed for r in _named_for(network, start, goal, role) if r.max_speed), default=None)


def route(network: Network, start: str, goal: str, role: str, max_turn: float | None = None) -> Route | None:
    """Shortest directed route for `role` (a named route's own lanes come first), or None. With `max_turn`, corners inside nodes are
    rounded to that angle."""
    if start not in network.nodes or goal not in network.nodes:
        return None
    graph = network._arcs(role)
    drawn = drawn_lanes(network, start, goal, role)
    best, queue, previous = {start: 0.0}, [(0.0, start)], {}
    while queue:
        cost, node = heapq.heappop(queue)
        if node == goal:
            break
        if cost > best.get(node, math.inf):
            continue
        for neighbour, edge, forward in graph.get(node, ()):
            step = cost + sum(math.dist(p, q) for p, q in zip(edge.points, edge.points[1:])) * (DRAWN_COST if edge.id in drawn else 1.0)
            if step < best.get(neighbour, math.inf):
                best[neighbour], previous[neighbour] = step, (node, edge, forward)
                heapq.heappush(queue, (step, neighbour))
    if goal not in best:
        return None
    nodes, edges, forwards = [goal], [], []
    while nodes[-1] != start:
        node, edge, forward = previous[nodes[-1]]
        nodes.append(node)
        edges.append(edge)
        forwards.append(forward)
    nodes.reverse(), edges.reverse(), forwards.reverse()
    points = [(network.nodes[start].x, network.nodes[start].y)]
    resources: list = []
    node_indices: list = []

    def note(name):
        if name and name not in resources:
            resources.append(name)

    for node_id, edge, forward in zip(nodes, edges, forwards):
        if node_id != start:
            node_indices.append(len(points) - 1)  # the vertex where one lane hands over to the next
        points += [p for p in _oriented(edge, forward)[1:]]
        note(network.junction_resource(network.nodes[node_id]))
        note(edge.resource)
    note(network.junction_resource(network.nodes[goal]))
    metres = sum(math.dist(p, q) for p, q in zip(points, points[1:]))
    if max_turn is not None:
        points = _smooth_nodes(points, node_indices, max_turn)
    return Route(nodes, [e.id for e in edges], points, metres, resources)


def _inside(bounds, x: float, y: float) -> bool:
    return bool(bounds) and bounds[0] <= x <= bounds[2] and bounds[1] <= y <= bounds[3]


def plan_legs(network: Network, role: str, vehicle_xy, source: str, destination: str, max_turn: float | None = None,
              snap: float = 3.0) -> list:
    """The two legs of a job as map polylines: from where the vehicle stands to the source, then source to destination.

    Raises ValueError with the reason when the vehicle is off the network or a leg has no route for its role.
    """
    for name in (source, destination):
        if name not in network.nodes:
            raise ValueError(f"Unknown port node {name} in the route network")
    here = nearest_node(network, vehicle_xy, snap, role)
    if here is None:
        raise ValueError(f"The vehicle is not on the route network (no node within {snap:g} m of ({vehicle_xy[0]:.1f}, {vehicle_xy[1]:.1f}))")
    legs = []
    for start, goal in ((here, source), (source, destination)):
        found = route(network, start, goal, role, max_turn)
        if found is None:
            raise ValueError(f"No {role} route from {start} to {goal} that respects lane direction and roles")
        legs.append([tuple(p) for p in found.points])
    first = legs[0]
    if math.dist(vehicle_xy, first[0]) > 0.05:  # start from the vehicle's real position, then join the lane
        legs[0] = [_xy(vehicle_xy)] + first
    return legs


def _turn_deg(a, b, c) -> float:
    u, v = (b[0] - a[0], b[1] - a[1]), (c[0] - b[0], c[1] - b[1])
    if not (math.hypot(*u) and math.hypot(*v)):
        return 0.0
    cos = (u[0] * v[0] + u[1] * v[1]) / (math.hypot(*u) * math.hypot(*v))
    return math.degrees(math.acos(max(-1.0, min(1.0, cos))))


def _crossing(p, q, r, s):
    d = (q[0] - p[0]) * (s[1] - r[1]) - (q[1] - p[1]) * (s[0] - r[0])
    if abs(d) < 1e-12:
        return None
    t = ((r[0] - p[0]) * (s[1] - r[1]) - (r[1] - p[1]) * (s[0] - r[0])) / d
    u = ((r[0] - p[0]) * (q[1] - p[1]) - (r[1] - p[1]) * (q[0] - p[0])) / d
    return (p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1])) if 1e-9 < t < 1 - 1e-9 and 1e-9 < u < 1 - 1e-9 else None


def available_radius(a, b, c) -> float:
    """The largest arc that rounds the corner at b using at most half of each lane beside it (the other half may round the next corner)."""
    turn = math.radians(_turn_deg(a, b, c))
    if turn < math.radians(1.0):
        return math.inf
    return min(math.dist(a, b), math.dist(b, c)) / 2.0 / math.tan(turn / 2.0)


def _check_route(network: Network, spec: Spec, named: NamedRoute, add) -> None:
    """One operator route: endpoints, lanes, rules and loaded turns, checked together with the profile and the map (one request)."""
    for end in (named.source, named.destination):
        if network.nodes.get(end) is None or network.nodes[end].kind != "port":
            add("docking", named.name, f"{named.name}: {end} is not a port node of the network")
            return
    for edge_id in named.edges:
        if edge_id not in network.edges:
            add("structure", named.name, f"{named.name} owns the unknown lane {edge_id}")
            return
    if named.resource and named.resource not in network.resources:
        add("resources", named.name, f"{named.name}: conflict resource {named.resource} is not in the network")
    limit = spec.max_speed.get(named.role)
    if named.max_speed is not None and (named.max_speed <= 0 or limit is not None and named.max_speed > limit):
        add("permissions", named.name, f"{named.name}: maximum loaded speed {named.max_speed:g} m/s is outside the {named.role} limit"
            + (f" of {limit:g} m/s" if limit is not None else ""))
    required = spec.turn_radius.get(named.role)
    for start, goal in [(named.source, named.destination)] + ([] if named.one_way else [(named.destination, named.source)]):
        found = route(network, start, goal, named.role)
        if found is None:
            add("connectivity", named.name, f"No {named.role} route from {start} to {goal} that respects lane direction and roles")
            return
        # the turns the operator drew: corners on or next to the route's own lanes (shared lanes were checked when they were drawn)
        segments = []
        for node_id, edge_id in zip(found.nodes, found.edges):
            edge = network.edges[edge_id]
            points = _oriented(edge, edge.a == node_id)
            segments += [(p, q, edge_id in named.edges) for p, q in zip(points, points[1:]) if p != q]
        for (a, b, owned), (_, c, next_owned) in zip(segments, segments[1:]) if required else ():
            if (owned or next_owned) and _turn_deg(a, b, c) < 150.0:  # sharper is a cusp: the vehicle reverses there, it does not turn
                available = available_radius(a, b, c)
                if available < required:
                    where = nearest_node(network, b, 0.5) or f"({b[0]:.1f}, {b[1]:.1f})"
                    add("turns", where, f"Loaded turn at {where}: required radius {required:.1f} m, available {available:.1f} m", tuple(b))


def validate(network: Network, spec: Spec) -> list[Issue]:
    issues: list[Issue] = []

    def add(code, subject, message, at=None):
        issues.append(Issue(code, subject, message, at))

    for edge in network.edges.values():
        for end, node_id in ((edge.points[0], edge.a), (edge.points[-1], edge.b)):
            node = network.nodes.get(node_id)
            if node is None:
                add("structure", edge.id, f"{edge.id} uses the unknown node {node_id}")
            elif math.dist(end, (node.x, node.y)) > 0.01:
                add("structure", edge.id, f"{edge.id} does not start or end at {node_id}")
        if edge.resource and edge.resource not in network.resources:
            add("structure", edge.id, f"{edge.id} names the unknown resource {edge.resource}")
    if any(i.code == "structure" for i in issues):
        return issues

    degree: dict = {n: 0 for n in network.nodes}
    for edge in network.edges.values():
        degree[edge.a] += 1
        degree[edge.b] += 1

    # junctions are controlled areas, and every way into one has a holding point to wait at
    for node in network.nodes.values():
        controlled = network.junction_resource(node)
        if node.kind == "junction" and controlled is None:
            add("resources", node.id, f"Junction {node.id} is not inside a junction resource")
        if node.kind != "junction" and degree[node.id] >= JUNCTION_DEGREE:
            add("resources", node.id, f"{node.id} joins {degree[node.id]} lanes but is not a controlled junction")
        if node.kind == "junction":
            for edge in network.edges.values():
                if node.id in (edge.a, edge.b):
                    other = network.nodes[edge.b if edge.a == node.id else edge.a]
                    lane_length = sum(math.dist(p, q) for p, q in zip(edge.points, edge.points[1:]))
                    if other.kind not in ("holding", "port", "dock"):
                        add("holding", other.id, f"{other.id} is the way into {node.id} but is not a holding point")
                    elif other.kind == "holding" and lane_length < spec.hold_min:
                        add("holding", other.id, f"{other.id} is {lane_length:.1f} m along the lane from {node.id}; a holding point needs {spec.hold_min:g} m")
                    elif other.kind == "holding" and _inside(network.junction_bounds(node), other.x, other.y):
                        add("holding", other.id, f"{other.id} is inside the area of {node.id}, so a waiting vehicle would block it")

    # lanes that cross away from a junction would let two vehicles meet with no grant
    edges = list(network.edges.values())
    for i, first in enumerate(edges):
        for second in edges[i + 1:]:
            if {first.a, first.b} & {second.a, second.b}:
                continue
            for p, q in zip(first.points, first.points[1:]):
                for r, s in zip(second.points, second.points[1:]):
                    spot = _crossing(p, q, r, s)
                    if spot and not any(res.kind == "junction" and res.bounds[0] <= spot[0] <= res.bounds[2]
                                        and res.bounds[1] <= spot[1] <= res.bounds[3] for res in network.resources.values()):
                        add("resources", f"{first.id}/{second.id}", f"{first.id} crosses {second.id} at ({spot[0]:.1f}, {spot[1]:.1f}) outside a junction")

    # direction: every node can be entered and left
    entered, left = set(), set()
    for edge in network.edges.values():
        left.add(edge.a), entered.add(edge.b)
        if not edge.one_way:
            left.add(edge.b), entered.add(edge.a)
    for node_id in network.nodes:
        if degree[node_id] and (node_id not in entered or node_id not in left):
            add("direction", node_id, f"{node_id} cannot be {'left' if node_id in entered else 'entered'} with the one-way lanes as drawn")

    # docking links
    port_nodes = {n.port: n for n in network.nodes.values() if n.kind == "port" and n.port}
    dock_nodes = {n.port: n for n in network.nodes.values() if n.kind == "dock" and n.port}
    for name, xy in spec.ports.items():
        node = port_nodes.get(name)
        if node is None:
            add("docking", name, f"Port {name} has no docking node in the network")
        elif math.dist((node.x, node.y), xy) > spec.dock_tol:
            add("docking", name, f"{node.id} is {math.dist((node.x, node.y), xy):.2f} m from the {name} docking pose")
        elif not degree[node.id]:
            add("docking", name, f"{node.id} is not linked to any lane")
    for name, (x, y, _) in spec.docks.items():
        node = dock_nodes.get(name)
        if node is None:
            add("docking", name, f"Charge dock {name} has no node in the network")
        elif math.dist((node.x, node.y), (x, y)) > spec.dock_tol:
            add("docking", name, f"{node.id} is {math.dist((node.x, node.y), (x, y)):.2f} m from dock {name}")
        elif not degree[node.id]:
            add("docking", name, f"{node.id} is not linked to any lane")
    for name, node in port_nodes.items():
        if name not in spec.ports:
            add("docking", name, f"Network node {node.id} names the unknown port {name}")

    # loaded clearance, per role allowed on each lane
    if spec.clearance is not None:
        for edge in network.edges.values():
            free = spec.clearance(edge.points)
            for role in edge.roles:
                if role in spec.radii and free < spec.radii[role]:
                    add("clearance", edge.id, f"{edge.id} has {free:.2f} m of clearance, less than the {role} envelope {spec.radii[role]:.2f} m")

    # every journey is drivable for its role, with turns the vehicle can make
    sources: dict = {}
    for name, role, source, destination in spec.journeys:
        start, goal = port_nodes.get(source), port_nodes.get(destination)
        found = route(network, start.id, goal.id, role, max_turn=spec.max_turn_deg.get(role)) if start and goal else None
        if found is None:
            add("connectivity", name, f"No {role} route from {source} to {destination} that respects lane direction and roles")
            continue
        sources.setdefault(role, set()).add(start.id)
        limit = spec.max_turn_deg.get(role, 180.0)
        for a, b, c in zip(found.points, found.points[1:], found.points[2:]):
            turn = _turn_deg(a, b, c)
            if turn > limit:
                add("turns", name, f"{name} turns {turn:.0f}° at ({b[0]:.1f}, {b[1]:.1f}); a {role} can turn at most {limit:.0f}°")
                break
    for named in sorted(network.routes.values(), key=lambda r: r.name):
        _check_route(network, spec, named, add)
    for name, (x, y, role) in spec.docks.items():
        node = dock_nodes.get(name)
        for source in sorted(sources.get(role, ())):
            if node and (route(network, node.id, source, role) is None or route(network, source, node.id, role) is None):
                add("connectivity", name, f"Charge dock {name} cannot reach, or be reached from, {source} for a {role}")
    return issues
