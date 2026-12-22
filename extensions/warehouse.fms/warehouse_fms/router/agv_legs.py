"""Pallet AGV legs over the route graph, for the guided controller (RB.4; Version 8 slides 07 and 26).

A leg is the graph's shortest pallet route with its corners filleted to the loaded turning radius, joined at each end by Dubins curves
(the shortest paths with that radius): out of a docked source port in reverse (back out, swing onto the lane with the nose along the
route, then a cusp), and into the goal port forward to a staging pose, then a straight docking run. Several join points are tried and
the shortest leg that passes the clearance check wins. Pure Python; coordinates are map metres.
"""
import heapq
import math
from dataclasses import dataclass

from .. import route_network as rn

STEP = 0.1  # m between returned points
STAGING = 2.0  # m of straight docking run (the guided controller's docking distance)
JOINS = (2.0, 3.0, 4.0, 6.0, 8.0, 10.0, 12.0, 15.0)  # m from the end junction where a Dubins curve may meet the lane
FREE_ZONE = JOINS[-1]  # m: corners this near either end may be replaced by the end curves, so the search lets them through
SNAP = 12.0  # m: how far an undocked vehicle may stand from the graph, as after a step-aside (yield_spot.RINGS); the map check still applies
# m: the tightest corner a leg may keep where the lanes leave no room for the planning radius. The forklift steers 60 degrees on a 1.39 m
# wheelbase (0.80 m); the guided controller stays inside 0.89 m (controllers.guided.Limits.max_curvature); a test keeps this above both
MIN_RADIUS = 1.0


def length(points):
    return sum(math.dist(a, b) for a, b in zip(points, points[1:]))


def _mod(a):
    return a % math.tau


def dubins(start, goal, radius):
    """The shortest forward path from pose `start` to pose `goal` (x, y, yaw) with turns of `radius`: poses about STEP apart."""
    dx, dy = goal[0] - start[0], goal[1] - start[1]
    d = math.hypot(dx, dy) / radius
    theta = math.atan2(dy, dx) if d > 1e-9 else 0.0
    a, b = _mod(start[2] - theta), _mod(goal[2] - theta)
    sa, sb, ca, cb, cab = math.sin(a), math.sin(b), math.cos(a), math.cos(b), math.cos(a - b)
    words = []
    p2 = 2 + d * d - 2 * cab + 2 * d * (sa - sb)
    if p2 >= 0:
        t = math.atan2(cb - ca, d + sa - sb)
        words.append(("LSL", (_mod(-a + t), math.sqrt(p2), _mod(b - t))))
    p2 = 2 + d * d - 2 * cab + 2 * d * (sb - sa)
    if p2 >= 0:
        t = math.atan2(ca - cb, d - sa + sb)
        words.append(("RSR", (_mod(a - t), math.sqrt(p2), _mod(-b + t))))
    p2 = -2 + d * d + 2 * cab + 2 * d * (sa + sb)
    if p2 >= 0:
        p = math.sqrt(p2)
        t = math.atan2(-ca - cb, d + sa + sb) - math.atan2(-2.0, p)
        words.append(("LSR", (_mod(-a + t), p, _mod(-b + t))))
    p2 = -2 + d * d + 2 * cab - 2 * d * (sa + sb)
    if p2 >= 0:
        p = math.sqrt(p2)
        t = math.atan2(ca + cb, d - sa - sb) - math.atan2(2.0, p)
        words.append(("RSL", (_mod(a - t), p, _mod(b - t))))
    c = (6 - d * d + 2 * cab + 2 * d * (sa - sb)) / 8
    if abs(c) <= 1:
        p = _mod(math.tau - math.acos(c))
        t = _mod(a - math.atan2(ca - cb, d - sa + sb) + p / 2)
        words.append(("RLR", (t, p, _mod(a - b - t + p))))
    c = (6 - d * d + 2 * cab + 2 * d * (sb - sa)) / 8
    if abs(c) <= 1:
        p = _mod(math.tau - math.acos(c))
        t = _mod(-a - math.atan2(ca - cb, d + sa - sb) + p / 2)
        words.append(("LRL", (t, p, _mod(b - a - t + p))))
    best = None
    for word, lengths in words:
        poses = _sample(start, word, [v * radius for v in lengths], radius)
        x, y, th = poses[-1]
        if math.hypot(x - goal[0], y - goal[1]) > 1e-6 or abs(math.remainder(th - goal[2], math.tau)) > 1e-6:
            continue  # a word whose closed form does not apply to these poses
        total = sum(lengths)
        if best is None or total < best[0]:
            best = (total, poses)
    if best is None:
        raise ValueError("no Dubins path between the poses")
    return best[1]


def _sample(start, word, lengths, radius):
    x, y, th = start
    poses = [(x, y, th)]
    for kind, run in zip(word, lengths):
        n = max(1, math.ceil(run / STEP))
        x0, y0, th0 = x, y, th
        for i in range(1, n + 1):
            s = run * i / n
            if kind == "S":
                x, y, th = x0 + s * math.cos(th0), y0 + s * math.sin(th0), th0
            elif kind == "L":
                th = th0 + s / radius
                x, y = x0 + radius * (math.sin(th) - math.sin(th0)), y0 - radius * (math.cos(th) - math.cos(th0))
            else:
                th = th0 - s / radius
                x, y = x0 - radius * (math.sin(th) - math.sin(th0)), y0 + radius * (math.cos(th) - math.cos(th0))
            poses.append((x, y, th))
    return poses


def _turn(a, b, c):
    h1, h2 = math.atan2(b[1] - a[1], b[0] - a[0]), math.atan2(c[1] - b[1], c[0] - b[0])
    return math.remainder(h2 - h1, math.tau)


def _simplify(points):
    out = [points[0]]
    for p in points[1:]:
        if math.dist(p, out[-1]) < 1e-6:
            continue
        if len(out) >= 2 and abs(_turn(out[-2], out[-1], p)) < math.radians(0.5):
            out[-1] = p  # collinear: drop the middle vertex
        else:
            out.append(p)
    return out


def straighten(points, tolerance=0.15):
    """Douglas-Peucker: the fewest vertices within `tolerance` m of the lane, so grid-traced zigzags become long straight runs.
    The lanes keep at least 0.7 m of spare clearance (2.64 m against the 1.94 m pallet radius), so 0.15 m changes nothing that matters."""
    points = _simplify_dupes(list(points))
    if len(points) < 3:
        return points
    (ax, ay), (bx, by) = points[0], points[-1]
    span = math.hypot(bx - ax, by - ay)
    def off(p):
        if span < 1e-9:
            return math.dist(p, points[0])
        return abs((bx - ax) * (ay - p[1]) - (ax - p[0]) * (by - ay)) / span
    i = max(range(1, len(points) - 1), key=lambda k: off(points[k]))
    if off(points[i]) <= tolerance:
        return [points[0], points[-1]]
    return straighten(points[:i + 1], tolerance)[:-1] + straighten(points[i:], tolerance)


def fillet(points, radius, minimum=0.0):
    """Round each corner into an arc of `radius` (smaller where the lanes are too short for it). Ends and cusps stay as they are.
    Raises ValueError when a corner cannot be rounded to at least `minimum`."""
    pts = _simplify(list(points))
    out = [pts[0]]
    for i in range(1, len(pts) - 1):
        a, b, c = pts[i - 1], pts[i], pts[i + 1]
        turn = _turn(a, b, c)
        if abs(turn) > CUSP_TURN:  # a cusp: the vehicle stops and reverses here
            out.append(b)
            continue
        tangent = min(radius * math.tan(abs(turn) / 2), math.dist(a, b) / 2, math.dist(b, c) / 2)
        r = tangent / math.tan(abs(turn) / 2)
        if r < minimum - 1e-9:
            raise ValueError(f"a {math.degrees(abs(turn)):.0f}-degree corner at ({b[0]:.1f}, {b[1]:.1f}) rounds to {r:.2f} m only")
        ua = ((a[0] - b[0]) / math.dist(a, b), (a[1] - b[1]) / math.dist(a, b))
        heading = math.atan2(-ua[1], -ua[0])
        x, y = b[0] + ua[0] * tangent, b[1] + ua[1] * tangent
        out.append((x, y))
        n = max(2, math.ceil(r * abs(turn) / STEP))
        for k in range(1, n + 1):
            out.append(_sample((x, y, heading), "L" if turn > 0 else "R", [r * abs(turn) * k / n], r)[-1][:2])
    out.append(pts[-1])
    return _simplify_dupes(out)


def _simplify_dupes(points):
    return [p for i, p in enumerate(points) if i == 0 or math.dist(p, points[i - 1]) > 1e-9]


CUSP_TURN = math.radians(150)  # sharper than this is a change of direction; anything gentler is a corner `fillet` rounds


def _cusps(points):
    return [i for i in range(1, len(points) - 1) if abs(_turn(points[i - 1], points[i], points[i + 1])) > CUSP_TURN]


def _resample(points):
    """Points STEP apart within each forward or reverse piece, keeping every cusp exactly."""
    cuts = [0] + _cusps(points) + [len(points) - 1]
    out = []
    for first, last in zip(cuts, cuts[1:]):
        total = length(points[first:last + 1])
        n = max(1, math.ceil(total / STEP))
        if not out:
            out.append(points[first][:2])
        i, passed = first, 0.0  # one walk along the piece: long legs have thousands of points
        for k in range(1, n):
            s = total * k / n
            while i < last - 1 and passed + math.dist(points[i], points[i + 1]) < s:
                passed += math.dist(points[i], points[i + 1])
                i += 1
            (ax, ay), (bx, by) = points[i][:2], points[i + 1][:2]
            t = min(1.0, (s - passed) / (math.hypot(bx - ax, by - ay) or 1.0))
            out.append((ax + (bx - ax) * t, ay + (by - ay) * t))
        out.append(points[last][:2])
    return out


def _at(points, s):
    for a, b in zip(points, points[1:]):
        seg = math.dist(a, b)
        if s <= seg or b is points[-1]:
            f = min(s / seg, 1.0) if seg > 0 else 0.0
            return (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)
        s -= seg
    return points[-1]


def _s_of(points, xy):
    """Path length to the point nearest `xy`, between vertices too: straightening a lane drops the vertices of the nodes on it."""
    best, s, best_s = math.inf, 0.0, 0.0
    for a, b in zip(points, points[1:]):
        seg = math.dist(a, b)
        f = max(0.0, min(1.0, ((xy[0] - a[0]) * (b[0] - a[0]) + (xy[1] - a[1]) * (b[1] - a[1])) / (seg * seg))) if seg else 0.0
        off = math.dist(xy, (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f))
        if off < best - 1e-9:
            best, best_s = off, s + f * seg
        s += seg
    return best_s


def _cut(points, s0, s1):
    """The part of the polyline between path lengths s0 and s1."""
    out, s = [_at(points, s0)], 0.0
    for a, b in zip(points, points[1:]):
        s += math.dist(a, b)
        if s0 < s < s1:
            out.append(b)
    out.append(_at(points, s1))
    return _simplify_dupes(out)


def _heading_at(points, s, side):
    """Heading of the segment leaving path length s (side +1) or arriving at it (side -1), so a join on a vertex has no kink."""
    run = 0.0
    for a, b in zip(points, points[1:]):
        seg = math.dist(a, b)
        if seg > 0 and (run + seg > s + 1e-6 if side > 0 else run + seg >= s - 1e-6):
            return math.atan2(b[1] - a[1], b[0] - a[0])
        run += seg
    a, b = points[-2], points[-1]
    return math.atan2(b[1] - a[1], b[0] - a[0])


def _ends(edge, forward):
    """(heading, length) of the first and of the last straight run of an oriented edge."""
    pts = straighten(rn._oriented(edge, forward))
    (ax, ay), (bx, by) = pts[0], pts[1]
    (cx, cy), (dx, dy) = pts[-2], pts[-1]
    return (math.atan2(by - ay, bx - ax), math.dist(pts[0], pts[1])), (math.atan2(dy - cy, dx - cx), math.dist(pts[-2], pts[-1]))


def roundable(turn, run_in, run_out, radius):
    """Whether a corner of `turn` radians between straight runs of these lengths rounds to `radius` (each run lends at most half)."""
    turn = abs(turn)
    return turn < math.radians(1) or (turn < CUSP_TURN and radius * math.tan(turn / 2) <= min(run_in, run_out) / 2)


GEAR_CHANGE_COST = 15.0  # m of driving a cusp is worth avoiding (stop, change direction, set off)
CUSP_TOLERANCE = math.radians(30)  # a switchback within this of straight back may be taken as a cusp


@dataclass(frozen=True)
class AgvRoute:
    nodes: list
    edges: list
    points: list
    length: float
    resources: list
    cusps: list  # nodes where the AGV stops and changes direction


def agv_route(network, start, goal, radius, role="pallet", free_zone=FREE_ZONE):
    """Shortest pallet route over (node, gear) (ROUTING_DESIGN 6.3): every hand-over from one lane to the next either rounds to at
    least `radius` or, when the lanes double back within CUSP_TOLERANCE of straight back, is a cusp costing GEAR_CHANGE_COST. The turn
    at the junctions within FREE_ZONE of either end is free: the reverse sweep out of the source and the approach curve may take those
    (the leg's fillet and clearance checks decide). None if there is no such route."""
    if start not in network.nodes or goal not in network.nodes:
        return None
    arcs, drawn = network._arcs(role), rn.drawn_lanes(network, start, goal, role)
    target = network.nodes[goal]
    seen, queue, previous, tie = {}, [(0.0, 0, start, None)], {}, 0
    driven = {}  # metres from the start: the cost of a drawn lane is less than its length
    while queue:
        cost, _, node, arrived = heapq.heappop(queue)
        if node == goal:
            break
        if seen.get((node, arrived), math.inf) < cost:
            continue
        so_far = driven.get((node, arrived), 0.0)
        for neighbour, edge, forward in arcs.get(node, ()):
            gear, extra, cusp = "forward", 0.0, False
            if arrived is not None:
                in_edge, in_forward, in_gear, from_start, _ = arrived
                if edge.id == in_edge.id:
                    continue
                (out_heading, out_run), _ = _ends(edge, forward)
                _, (in_heading, in_run) = _ends(in_edge, in_forward)
                turn = math.remainder(out_heading - in_heading, math.tau)
                here = network.nodes[node]
                near_end = so_far <= free_zone or math.dist((here.x, here.y), (target.x, target.y)) <= free_zone
                gear = in_gear
                if from_start or near_end or neighbour == goal or roundable(turn, in_run, out_run, radius):
                    pass
                elif abs(math.remainder(turn - math.pi, math.tau)) <= CUSP_TOLERANCE:
                    gear, extra, cusp = ("reverse" if in_gear == "forward" else "forward"), GEAR_CHANGE_COST, True
                else:
                    continue
            state = (edge, forward, gear, node == start, cusp)
            step = cost + extra + length(edge.points) * (rn.DRAWN_COST if edge.id in drawn else 1.0)
            if step < seen.get((neighbour, state), math.inf):
                seen[(neighbour, state)] = step
                driven[(neighbour, state)] = so_far + extra + length(edge.points)
                previous[(neighbour, state)] = (node, arrived)
                tie += 1
                heapq.heappush(queue, (step, tie, neighbour, state))
    else:
        return None
    nodes, states, state = [goal], [], arrived
    while state is not None:
        states.append(state)
        node, state = previous[(nodes[-1], state)]
        nodes.append(node)
    nodes.reverse(), states.reverse()
    points = [(network.nodes[start].x, network.nodes[start].y)]
    for edge, forward, *_ in states:
        points += rn._oriented(edge, forward)[1:]
    resources = []
    for name in [network.junction_resource(network.nodes[n]) for n in nodes] + [st[0].resource for st in states]:
        if name and name not in resources:
            resources.append(name)
    cusps = [nodes[i] for i, st in enumerate(states) if st[4]]
    return AgvRoute(nodes, [st[0].id for st in states], points, cost, resources, cusps)


def agv_leg(network, start, start_port, goal, goal_port, radius, clear=None):
    """Points for the guided controller from pose `start` to the docked pose `goal` at node `goal_port`, turning on `radius` (corners
    the lanes leave less room for keep at least MIN_RADIUS). `start_port` is the node the
    vehicle is docked at (it leaves in reverse) or None (it stands on open floor facing its way). `clear(points)` -> bool checks a
    candidate against the map. Raises ValueError with the reason when there is no clear pallet leg."""
    if goal_port not in network.nodes:
        raise ValueError(f"unknown goal node {goal_port}")
    origin = start_port or rn.nearest_node(network, start[:2], SNAP, "pallet")
    if origin is None:
        raise ValueError(f"the AGV at ({start[0]:.1f}, {start[1]:.1f}) is more than {SNAP:g} m from the route graph")
    problems = []
    for free_zone in (FREE_ZONE, 0.0):  # first let the end curves replace corners near the ports; failing that, search strictly
        route = agv_route(network, origin, goal_port, MIN_RADIUS, free_zone=free_zone)
        if route is None:
            problems.append(f"no pallet route from {origin} to {goal_port} whose corners round to {MIN_RADIUS:g} m")
            continue
        try:
            return _leg_on(route, network, start, start_port, goal, radius, clear, origin, goal_port)
        except ValueError as error:
            problems.append(str(error))
    raise ValueError(problems[-1] if problems[-1] != problems[0] and "no pallet route" in problems[-1] else problems[0])


def _leg_on(route, network, start, start_port, goal, radius, clear, origin, goal_port):
    cuts = [0] + _cusps(route.points) + [len(route.points) - 1]
    lane = []
    for first_i, last_i in zip(cuts, cuts[1:]):  # straighten each forward or reverse run on its own, so the cusps stay exact
        lane += straighten(route.points[first_i:last_i + 1])[0 if not lane else 1:]
    total = length(lane)
    cusp_s = [_s_of(lane, lane[i]) for i in _cusps(lane)]
    staging = (goal[0] - STAGING * math.cos(goal[2]), goal[1] - STAGING * math.sin(goal[2]), goal[2])
    dock_run = [(staging[0] + (goal[0] - staging[0]) * k / 20, staging[1] + (goal[1] - staging[1]) * k / 20) for k in range(21)]

    first = network.nodes[route.nodes[1]] if start_port and len(route.nodes) > 2 else None
    s_first = _s_of(lane, (first.x, first.y)) if first else 0.0
    last = network.nodes[route.nodes[-2]] if len(route.nodes) > 2 else None
    s_last = _s_of(lane, (last.x, last.y)) if last else total

    departures = []  # (pose where the lane is joined, the lane from there on, starting path length)
    if start_port:
        t = _heading_at(lane, s_first, +1)
        for k in JOINS:  # upstream of the first junction, on the line the route leaves it by
            join = (first.x - k * math.cos(t), first.y - k * math.sin(t))
            departures.append(((*join, t), [join], s_first))
        for k in JOINS:  # or further along the route
            if s_first + k < min([s_last] + cusp_s):
                departures.append(((*_at(lane, s_first + k), _heading_at(lane, s_first + k, +1)), [], s_first + k))
    else:
        for k in JOINS:
            if k < min([s_last] + cusp_s):
                departures.append(((*_at(lane, k), _heading_at(lane, k, +1)), [], k))
    reverse_at_end = len(cusp_s) % 2 == 1  # the gear of the last run decides which way the vehicle faces at an arrival join
    arrivals = [(s_last - k, (*_at(lane, s_last - k), _heading_at(lane, s_last - k, -1) + (math.pi if reverse_at_end else 0.0)))
                for k in JOINS if s_last - k > max([0.0] + cusp_s)]

    best, rejected, corner = None, 0, ""
    for join, prefix, s0 in departures:
        if start_port:  # reverse: a forward Dubins path for the vehicle turned round, driven backwards
            out = dubins((start[0], start[1], start[2] + math.pi), (join[0], join[1], join[2] + math.pi), radius)
        else:
            out = dubins(start, join, radius)
        for s1, arrive in arrivals:
            if s1 <= s0:
                continue
            try:
                middle = fillet(prefix + _cut(lane, s0, s1), radius, minimum=MIN_RADIUS)
            except ValueError as error:
                corner = str(error)
                continue
            into = dubins(arrive, staging, radius)
            points = _resample(_simplify_dupes([p[:2] for p in out] + middle + [p[:2] for p in into] + dock_run))
            if best is not None and length(points) >= best[0]:
                continue
            if clear is not None and not clear(points):
                rejected += 1
                continue
            best = (length(points), points)
    if best is None:
        why = f"{rejected} candidates hit something" + (f"; {corner}" if corner else "")
        raise ValueError(f"no clear pallet leg from {origin} to {goal_port} ({why})")
    return best[1]


DOCKED = 0.5  # m: an AGV this near a port or dock node stands docked there and leaves in reverse
DOCK_ZONE = 2.5  # m at each end of a leg left to the docking checks (a docked vehicle stands close to its equipment by design)


def clearance_check(clearance, radius):
    """clear(points) for agv_leg: the free space along a leg, outside the docking zones, must exceed the vehicle's loaded radius.
    `clearance(points)` -> metres (route_generator.Clearance on the fleet occupancy map)."""
    def clear(points):
        skip = int(round(DOCK_ZONE / STEP))
        body = points[skip:-skip] if len(points) > 2 * skip + 2 else points
        return clearance(body) >= radius
    return clear


def first_leg(network, start, goal, goal_port, clear=None, radius=rn.DEFAULT_TURN_RADIUS["pallet"]):
    """From where the AGV stands (docked at a port or dock, or on open floor) to the docked pose `goal` at `goal_port`."""
    docked = [n.id for n in network.nodes.values() if n.kind in ("port", "dock") and math.dist((n.x, n.y), start[:2]) <= DOCKED]
    try:
        return agv_leg(network, start, docked[0] if docked else None, goal, goal_port, radius, clear)
    except ValueError:
        if not docked or network.nodes[docked[0]].kind != "dock":
            raise
        return agv_leg(network, start, None, goal, goal_port, radius, clear)  # parked with its back to a wall: out forward


def job_legs(network, start, goals, clear=None, radius=rn.DEFAULT_TURN_RADIUS["pallet"]):
    """The two legs of a pallet job for the guided controller: the AGV's pose to the source port (empty), then source to destination
    (loaded). `goals` are the plan's two port goals (position, orientation quaternion, port path)."""
    poses = [(g["position"][0], g["position"][1], 2 * math.atan2(g["orientation"][2], g["orientation"][3])) for g in goals]
    names = [g["port"].rsplit("/", 1)[-1] for g in goals]
    first = first_leg(network, start, poses[0], names[0], clear, radius)
    second = agv_leg(network, poses[0], names[0], poses[1], names[1], radius, clear)
    return [first, second]


def undrivable(network, poses, journeys, clear, radius=rn.DEFAULT_TURN_RADIUS["pallet"]):
    """The loaded legs of the pallet journeys (source port, destination port), and the empty legs from every destination to every source,
    that the guided controller could not drive on these lanes: [(from, to, reason)]. `poses`: port -> its docked pose."""
    journeys = [(a, b) for a, b in journeys if a in poses and b in poses]
    empty = [(b, a) for a in sorted({a for a, _ in journeys}) for b in sorted({b for _, b in journeys})]
    problems = []
    for a, b in dict.fromkeys(journeys + empty):
        try:
            agv_leg(network, poses[a], a, poses[b], b, radius, clear)
        except ValueError as error:
            problems.append((a, b, str(error)))
    return problems


def aside_leg(start, spot, radius=rn.DEFAULT_TURN_RADIUS["pallet"], clear=None):
    """A parked AGV's step-aside from pose `start` to pose `spot`: the shorter clear curve of the two gears, off the route graph."""
    turned = [(x, y, yaw + math.pi) for x, y, yaw in (start, spot)]
    paths = [[p[:2] for p in dubins(*pair, radius)] for pair in ((start, spot), turned)]
    for path in sorted(paths, key=length):
        if clear is None or clear(path):
            return path
    raise ValueError(f"no clear step-aside to ({spot[0]:.1f}, {spot[1]:.1f})")
