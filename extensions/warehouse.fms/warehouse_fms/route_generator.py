"""A first-draft route network built from the real occupancy map and the real docking poses.

The draft is a starting point for an operator: it is validated with the same rules as any edit, saved as a revision and only
activated when the fleet is clear. Pure numpy, so the tool and the tests share it.
"""
from __future__ import annotations

import heapq
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

try:
    from . import route_network as rn
except ImportError:  # loaded by path: the caller registers `route_network` first
    import route_network as rn

SQRT2 = math.sqrt(2.0)
CHAMFER_SAFETY = 0.92  # the two-weight chamfer distance overestimates by up to about 8%
MOVES = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]


@dataclass(frozen=True)
class Params:
    pad: float = 0.1  # extra margin beyond the loaded envelope when choosing lanes
    leash: float = 9.0  # every port or dock leaves along one lane this long before anything can branch off it
    merge: float = 7.0  # junctions closer than this become one controlled junction
    hold: float = 6.0  # distance from a junction to its holding points
    junction_half: float = 3.5  # half the side of a junction's capacity-one area
    simplify: float = 0.5  # metres of path deviation allowed when reducing a lane to a few points
    wall_margin: float = 3.0  # lanes prefer to stay this far from walls
    reuse: float = 0.4  # cost factor for cells an earlier lane already uses, so routes share lanes
    hold_min: float = 3.0
    approach: float = 4.0  # straight run into a port along its docking heading


class Grid:
    """Free space of the map: `free[row, col]`, row 0 at the top (north), `res` metres per cell, (ox, oy) the south-west corner."""

    def __init__(self, free: np.ndarray, res: float, ox: float, oy: float):
        self.free, self.res, self.ox, self.oy = free, res, ox, oy
        self.rows, self.cols = free.shape
        self.dist = _distance_cells(free) * res * CHAMFER_SAFETY
        self.clear = np.maximum(self.dist - res / 2.0, 0.0)

    @classmethod
    def from_map(cls, yaml_path, factor: int = 5) -> "Grid":
        import yaml
        from PIL import Image

        path = Path(yaml_path)
        meta = yaml.safe_load(path.read_text(encoding="utf-8"))
        with Image.open(path.parent / meta["image"]) as image:
            pixels = np.array(image.convert("L"))
        rows, cols = (pixels.shape[0] // factor) * factor, (pixels.shape[1] // factor) * factor
        # a coarse cell is free only if every pixel in it is free (unknown counts as blocked)
        free = (pixels[:rows, :cols] == 255).reshape(rows // factor, factor, cols // factor, factor).all(axis=(1, 3))
        pad_rows = pixels.shape[0] - rows  # the crop removes the southern edge: shift the origin so north stays aligned
        return cls(free, meta["resolution"] * factor, meta["origin"][0], meta["origin"][1] + pad_rows * meta["resolution"])

    def cell(self, x: float, y: float):
        return (self.rows - 1 - math.floor((y - self.oy) / self.res), math.floor((x - self.ox) / self.res))

    def xy(self, cell):
        return (self.ox + (cell[1] + 0.5) * self.res, self.oy + (self.rows - 1 - cell[0] + 0.5) * self.res)

    def clearance_at(self, x: float, y: float) -> float:
        row, col = self.cell(x, y)
        return float(self.clear[row, col]) if 0 <= row < self.rows and 0 <= col < self.cols else 0.0


def _distance_cells(free: np.ndarray) -> np.ndarray:
    """Two-pass chamfer distance (in cells) from each free cell to the nearest blocked cell."""
    big = 1e9
    d = np.where(free, big, 0.0)
    rows, cols = d.shape
    idx = np.arange(cols, dtype=float)
    for r in range(rows):  # top to bottom, then left to right
        if r:
            up = d[r - 1]
            best = np.minimum(d[r], up + 1.0)
            best[1:] = np.minimum(best[1:], up[:-1] + SQRT2)
            best[:-1] = np.minimum(best[:-1], up[1:] + SQRT2)
            d[r] = best
        d[r] = np.minimum.accumulate(d[r] - idx) + idx
    for r in range(rows - 1, -1, -1):  # bottom to top, then right to left
        if r < rows - 1:
            down = d[r + 1]
            best = np.minimum(d[r], down + 1.0)
            best[1:] = np.minimum(best[1:], down[:-1] + SQRT2)
            best[:-1] = np.minimum(best[:-1], down[1:] + SQRT2)
            d[r] = best
        d[r] = (np.minimum.accumulate(d[r][::-1] - idx) + idx)[::-1]
    return np.where(free, d, 0.0)


class Clearance:
    """Free space around a polyline: the tightest clearance among points sampled along it."""

    def __init__(self, grid: Grid, step: float = 0.25):
        self.grid, self.step = grid, step

    def __call__(self, points) -> float:
        worst = math.inf
        for (x0, y0), (x1, y1) in zip(points, points[1:]):
            count = max(1, math.ceil(math.hypot(x1 - x0, y1 - y0) / self.step))
            for i in range(count + 1):
                worst = min(worst, self.grid.clearance_at(x0 + (x1 - x0) * i / count, y0 + (y1 - y0) * i / count))
        return worst


def _astar(grid: Grid, passable, penalty, shared, start, goal, reuse, blocked=frozenset()):
    rows, cols = grid.rows, grid.cols
    if not passable[start] or not passable[goal]:
        return None
    best = {start: 0.0}
    queue = [(0.0, 0.0, start)]
    came: dict = {}
    while queue:
        _, cost, cell = heapq.heappop(queue)
        if cell == goal:
            path = [cell]
            while path[-1] in came:
                path.append(came[path[-1]])
            return path[::-1]
        if cost > best.get(cell, math.inf):
            continue
        r, c = cell
        for dr, dc in MOVES:
            nr, nc = r + dr, c + dc
            if not (0 <= nr < rows and 0 <= nc < cols) or not passable[nr, nc] or (nr, nc) in blocked:
                continue
            if dr and dc and not (passable[r, nc] and passable[nr, c]):
                continue  # no cutting corners through walls
            step = (SQRT2 if dr and dc else 1.0) * (1.0 + penalty[nr, nc]) * (reuse if (nr, nc) in shared else 1.0)
            new = cost + step
            if new < best.get((nr, nc), math.inf):
                best[(nr, nc)], came[(nr, nc)] = new, cell
                h = max(abs(goal[0] - nr), abs(goal[1] - nc)) + (SQRT2 - 1.0) * min(abs(goal[0] - nr), abs(goal[1] - nc))
                heapq.heappush(queue, (new + h * reuse * 0.9, new, (nr, nc)))
    return None


def _nearest_passable(grid: Grid, passable, cell, limit_m=6.0):
    reach = math.ceil(limit_m / grid.res)
    best = None
    for dr in range(-reach, reach + 1):
        for dc in range(-reach, reach + 1):
            r, c = cell[0] + dr, cell[1] + dc
            if 0 <= r < grid.rows and 0 <= c < grid.cols and passable[r, c]:
                d = math.hypot(dr, dc)
                if d * grid.res <= limit_m and (best is None or d < best[0]):
                    best = (d, (r, c))
    return best[1] if best else None


def _length(grid: Grid, cells) -> float:
    return sum(math.hypot(a[0] - b[0], a[1] - b[1]) for a, b in zip(cells, cells[1:])) * grid.res


def _simplify(points, tolerance):
    if len(points) < 3:
        return list(points)
    (x0, y0), (x1, y1) = points[0], points[-1]
    length = math.hypot(x1 - x0, y1 - y0) or 1e-9
    worst, at = 0.0, 0
    for i, (x, y) in enumerate(points[1:-1], 1):
        distance = abs((x1 - x0) * (y0 - y) - (x0 - x) * (y1 - y0)) / length
        if distance > worst:
            worst, at = distance, i
    if worst <= tolerance:
        return [points[0], points[-1]]
    return _simplify(points[:at + 1], tolerance)[:-1] + _simplify(points[at:], tolerance)


def _cut_corners(points, limit_deg, reach=2.5):
    """Replace vertices that turn more than `limit_deg` with two gentler ones, a few metres either side."""
    for _ in range(4):
        out, changed = [points[0]], False
        for a, b, c in zip(points, points[1:], points[2:]):
            if rn._turn_deg(a, b, c) > limit_deg:
                la, lc = math.dist(a, b), math.dist(b, c)
                ra, rc = min(reach, la / 2.0) / la, min(reach, lc / 2.0) / lc
                out += [(b[0] + (a[0] - b[0]) * ra, b[1] + (a[1] - b[1]) * ra), (b[0] + (c[0] - b[0]) * rc, b[1] + (c[1] - b[1]) * rc)]
                changed = True
            else:
                out.append(b)
        out.append(points[-1])
        points = out
        if not changed:
            break
    return points


def _split_at(points, distance):
    """Split a polyline at `distance` along it; returns (first part, second part)."""
    walked = 0.0
    for i, (p, q) in enumerate(zip(points, points[1:])):
        seg = math.dist(p, q)
        if walked + seg >= distance:
            t = (distance - walked) / seg if seg else 0.0
            at = (p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t)
            return points[:i + 1] + [at], [at] + points[i + 1:]
        walked += seg
    return points, [points[-1]]


def _disk_cells(grid: Grid, xy, radius: float) -> set:
    centre = grid.cell(*xy)
    reach = math.ceil(radius / grid.res)
    return {(centre[0] + dr, centre[1] + dc) for dr in range(-reach, reach + 1) for dc in range(-reach, reach + 1)
            if math.hypot(dr, dc) * grid.res <= radius}


@dataclass
class Result:
    network: dict
    issues: list = field(default_factory=list)
    unrouted: list = field(default_factory=list)
    trace: dict = field(default_factory=dict)  # leash cells per anchor and the cells folded into each junction, for diagnosis


def generate(grid: Grid, ports: dict, docks: dict, journeys: list, radii: dict, params: Params, headings: dict | None = None) -> Result:
    clearance = Clearance(grid)
    passable, penalty = {}, {}
    for role, radius in radii.items():
        need = radius + params.pad
        passable[role] = grid.clear >= need
        penalty[role] = np.clip((params.wall_margin - (grid.clear - need)) / params.wall_margin, 0.0, 1.0) * 3.0

    anchors = {name: (xy[0], xy[1], "port") for name, xy in ports.items()}
    anchors.update({name: (x, y, "dock") for name, (x, y, _) in docks.items()})
    headings = headings or {}
    requests = [(src, dst, role, name) for name, role, src, dst in journeys]
    sources = {}
    for _, role, src, _ in journeys:
        sources.setdefault(role, [])
        if src not in sources[role]:
            sources[role].append(src)
    for name, (_, _, role) in docks.items():
        requests += [(name, src, role, f"{name}->{src}") for src in sources.get(role, [])]

    shared: set = set()
    leashes: dict = {}  # anchor -> its cells leaving the anchor (the one lane it owns)
    paths, unrouted = [], []

    def approach(name, role):
        """(cell to route from, cells before it). A docked port is driven into along its heading, so lanes meet it in line."""
        if name in leashes:
            return leashes[name][-1], []
        x, y, _ = anchors[name]
        base = _nearest_passable(grid, passable[role], grid.cell(x, y))
        if base is None:
            return None, []
        cells = [base]
        if name in headings:
            dx, dy = -math.cos(headings[name]), -math.sin(headings[name])
            for k in range(1, int(params.approach / grid.res) + 1):
                cell = grid.cell(x + dx * k * grid.res, y + dy * k * grid.res)
                if not (0 <= cell[0] < grid.rows and 0 <= cell[1] < grid.cols and passable[role][cell]):
                    break
                if cell != cells[-1]:
                    cells.append(cell)
        return cells[-1], cells[:-1]

    def cut_leash(cells):
        cut, walked = [cells[0]], 0.0
        for prev, cell in zip(cells, cells[1:]):
            walked += math.hypot(prev[0] - cell[0], prev[1] - cell[1]) * grid.res
            cut.append(cell)
            if walked >= params.leash:
                break
        return cut

    for src, dst, role, label in requests:
        if role not in passable or src not in anchors or dst not in anchors:
            unrouted.append(label)
            continue
        a, head = approach(src, role)
        b, tail = approach(dst, role)
        # a port's own lane is not a road: routes meet it only at its far end, so nothing branches off right beside a port
        foreign = {c for cells in leashes.values() for c in cells[:-1]}
        for name, (dx, dy, dock_role) in docks.items():  # a parked vehicle is an obstacle for every route that is not its own
            if name not in (src, dst):
                foreign |= _disk_cells(grid, (dx, dy), radii.get(dock_role, 1.0) + params.pad + 0.3)
        route_cells = (_astar(grid, passable[role], penalty[role], shared, a, b, params.reuse, foreign) if a and b else None)
        if route_cells is None:
            unrouted.append(label)
            continue
        full = (list(leashes[src][:-1]) if src in leashes else head) + route_cells
        full += (list(reversed(leashes[dst]))[1:] if dst in leashes else list(reversed(tail)))
        if src not in leashes:
            leashes[src] = cut_leash(full)
        if dst not in leashes:
            leashes[dst] = cut_leash(full[::-1])
        paths.append((full, src, dst))
        shared.update(full)
    # --- build the lane graph from the union of the routes
    adjacency: dict = {}
    for cells, _, _ in paths:
        for u, v in zip(cells, cells[1:]):
            if u != v:
                adjacency.setdefault(u, set()).add(v)
                adjacency.setdefault(v, set()).add(u)
    anchor_cell = {name: leashes[name][0] for name in leashes}
    key_cells = set(anchor_cell.values()) | {c for c, n in adjacency.items() if len(n) != 2}
    cell_anchor = {cell: name for name, cell in anchor_cell.items()}
    edges, seen = [], set()
    for u in key_cells:
        for n in adjacency.get(u, ()):
            chain, prev, cur = [u, n], u, n
            while cur not in key_cells:
                nxt = [m for m in adjacency[cur] if m != prev]
                if not nxt:
                    break
                prev, cur = cur, nxt[0]
                chain.append(cur)
            mark = (min(chain[0], chain[-1]), max(chain[0], chain[-1]), len(chain))
            if cur in key_cells and mark not in seen and chain[0] != chain[-1]:
                seen.add(mark)
                edges.append(chain)

    parent = {c: c for c in key_cells}

    def find(c):
        while parent[c] != c:
            parent[c] = parent[parent[c]]
            c = parent[c]
        return c

    for chain in edges:  # fold junctions that sit closer together than a junction needs
        if chain[0] not in cell_anchor and chain[-1] not in cell_anchor and _length(grid, chain) < params.merge:
            parent[find(chain[0])] = find(chain[-1])
    members: dict = {}
    for c in key_cells:
        members.setdefault(find(c), []).append(c)
    node_xy: dict = {}
    for root, cells in members.items():
        anchored = next((cell_anchor[c] for c in cells if c in cell_anchor), None)
        if anchored:
            node_xy[root] = anchors[anchored][:2]
        else:
            # a merged junction goes where its member cells are farthest from every port and dock, not at their average,
            # which can drift right up to an anchor
            pts = [grid.xy(c) for c in sorted(cells)]
            node_xy[root] = max(pts, key=lambda p: min(math.dist(p, (ax, ay)) for ax, ay, _ in anchors.values()))
    node_name: dict = {}
    for root, cells in members.items():
        anchored = next((cell_anchor[c] for c in cells if c in cell_anchor), None)
        node_name[root] = anchored
    lanes = []
    for chain in edges:
        a, b = find(chain[0]), find(chain[-1])
        if a == b:
            continue
        pts = [grid.xy(c) for c in chain]
        pts[0], pts[-1] = node_xy[a], node_xy[b]
        raw_clear = min(float(grid.clear[c]) for c in chain)
        for tolerance in (params.simplify, 0.25, 0.1, 0.0):  # simplify no further than the lane's free space allows
            poly = _cut_corners(_simplify(pts, tolerance), 45.0)
            if clearance(poly) >= raw_clear - 0.1:
                break
        lanes.append([a, b, poly])
    degree: dict = {}
    for a, b, _ in lanes:
        degree[a] = degree.get(a, 0) + 1
        degree[b] = degree.get(b, 0) + 1

    nodes: dict = {}
    resources: list = []
    junctions: dict = {}
    for i, root in enumerate(sorted(degree, key=lambda r: node_xy[r]), 1):
        x, y = node_xy[root]
        if node_name[root]:
            kind = anchors[node_name[root]][2]
            nodes[root] = {"id": node_name[root], "kind": kind, "x": x, "y": y, "port": node_name[root]}
        elif degree[root] >= rn.JUNCTION_DEGREE:
            name = f"J{len(junctions) + 1}"
            junctions[root] = name
            nodes[root] = {"id": name, "kind": "junction", "x": x, "y": y, "port": None}
            h = params.junction_half
            resources.append({"name": name, "kind": "junction", "bounds": [x - h, y - h, x + h, y + h]})
        else:
            nodes[root] = {"id": f"V{i}", "kind": "via", "x": x, "y": y, "port": None}

    out_nodes = {n["id"]: n for n in nodes.values()}
    out_edges, counter = [], 0

    def add_edge(a_id, b_id, pts):
        nonlocal counter
        counter += 1
        pts = _cut_corners(pts, 45.0)
        out_edges.append({"id": f"E{counter:03d}", "a": a_id, "b": b_id, "points": [list(p) for p in pts], "one_way": False,
                          "roles": [], "resource": None})

    for a, b, pts in lanes:
        cuts = []
        length = sum(math.dist(p, q) for p, q in zip(pts, pts[1:]))

        def hold_distance(from_start, junction_xy):
            """How far along the lane from the junction to put the holding point: outside the junction's area, as near as fits."""
            seq = pts if from_start else pts[::-1]
            other_is_junction = (b if from_start else a) in junctions
            limit = length / 2.0 if other_is_junction else length - 1.0  # keep 1 m between a port or dock and its holding point
            outside = params.junction_half + 0.5
            d = params.hold_min
            while d <= limit:
                spot = _split_at(seq, d)[0][-1]
                if abs(spot[0] - junction_xy[0]) >= outside or abs(spot[1] - junction_xy[1]) >= outside:
                    return d
                d += 0.5
            return min(params.hold, length / 3.0)

        for end, root in ((0, a), (1, b)):
            if root in junctions:
                d = hold_distance(end == 0, node_xy[root])
                cuts.append(d if end == 0 else length - d)
        cuts.sort()
        pieces, rest, base, previous_id = [], pts, 0.0, nodes[a]["id"]
        for k, cut in enumerate(cuts):
            first, rest = _split_at(rest, cut - base)
            base = cut
            hold_id = f"H{len(out_nodes) + 1}"
            out_nodes[hold_id] = {"id": hold_id, "kind": "holding", "x": first[-1][0], "y": first[-1][1], "port": None}
            pieces.append((previous_id, hold_id, first))
            previous_id = hold_id
        pieces.append((previous_id, nodes[b]["id"], rest))
        for from_id, to_id, piece in pieces:
            add_edge(from_id, to_id, piece)

    for edge in out_edges:  # roles come from measured clearance along the final polyline
        free = clearance([tuple(p) for p in edge["points"]])
        edge["roles"] = sorted(r for r, radius in radii.items() if free >= radius)
    network = {"nodes": sorted(out_nodes.values(), key=lambda n: n["id"]), "edges": out_edges, "resources": resources}
    net = rn.Network.from_dict(network)
    spec = rn.Spec(ports={n: tuple(xy) for n, xy in ports.items()}, docks=dict(docks), journeys=journeys, radii=radii,
                   clearance=clearance, hold_min=params.hold_min)
    trace = {"leash_end": {n: grid.xy(c[-1]) for n, c in leashes.items()},
             "clusters": {tuple(map(lambda v: round(v, 1), node_xy[r])): sorted({tuple(map(lambda v: round(v, 1), grid.xy(c))) for c in cells})
                          for r, cells in members.items() if len(cells) > 1}}
    return Result(net.to_dict(), rn.validate(net, spec), unrouted, trace)
