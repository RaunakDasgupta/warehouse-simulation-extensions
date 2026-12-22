"""The route map of Setup > Routes (wireframes R02-R08): the floor, the candidate's lanes, the route being edited, holding points,
controlled areas, the chosen item and the located issue. An RGBA array for an omni.ui ByteImageProvider, and the view that turns a click on
it back into a place in the warehouse; pure numpy."""
from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np

try:  # inside Kit the FMS package is importable
    from warehouse_fms import route_network as rn
except ImportError:  # tests register the module under its plain name
    import route_network as rn

BACKGROUND, WALL, LANE = (30, 33, 36, 255), (62, 67, 73, 255), (95, 102, 110, 255)
ONE_WAY, TWO_WAY, ZONE = (118, 185, 0, 255), (80, 150, 255, 255), (240, 170, 40, 255)  # slide 20: green one-way, blue two-way, amber areas
ROUTE, HOLDING, JUNCTION = (70, 92, 30, 255), (255, 210, 90, 255), (230, 230, 230, 255)
PORT, SELECTED, ISSUE = (190, 150, 255, 255), (255, 255, 255, 255), (235, 70, 60, 255)


@dataclass(frozen=True)
class View:
    """The part of the warehouse the map shows: its centre (map metres), pixels per metre and size."""

    cx: float
    cy: float
    scale: float
    width: int
    height: int

    def at(self, x, y):
        return int(round(self.width / 2 + (x - self.cx) * self.scale)), int(round(self.height / 2 - (y - self.cy) * self.scale))

    def world(self, px, py):
        return self.cx + (px - self.width / 2) / self.scale, self.cy - (py - self.height / 2) / self.scale

    def zoom(self, factor, about=None):
        cx, cy = about or (self.cx, self.cy)
        return replace(self, cx=cx, cy=cy, scale=min(max(self.scale * factor, 0.5), 200.0))

    def pan(self, dpx, dpy):
        return replace(self, cx=self.cx - dpx / self.scale, cy=self.cy + dpy / self.scale)


def _named(network, route_name):
    named = network.routes.get(route_name) if route_name else None
    return named, rn.route(network, named.source, named.destination, named.role) if named else None


def fit(net: dict, route_name: str | None, width: int, height: int, role: str | None = None, margin: float = 0.08) -> View:
    """The view that shows the whole route, or without one every lane `role` may use (every node when there is no role)."""
    network = rn.Network.from_dict(net)
    named, found = _named(network, route_name)
    points = list(found.points) if found else []
    if named:
        points += [p for e in named.edges for p in network.edges[e].points] + [
            (network.nodes[n].x, network.nodes[n].y) for n in (named.source, named.destination) if n in network.nodes]
    elif role:
        points = [p for e in network.edges.values() if role in e.roles for p in e.points]
    points = points or [(n.x, n.y) for n in network.nodes.values()] or [(0.0, 0.0)]
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    room = 1 + 2 * margin
    scale = min(width / (max(max(xs) - min(xs), 4.0) * room), height / (max(max(ys) - min(ys), 4.0) * room))
    return View((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, scale, width, height)


def _dot(image, px, py, radius, colour, ring=False):
    h, w = image.shape[:2]
    x0, x1, y0, y1 = max(int(px - radius), 0), min(int(px + radius) + 1, w), max(int(py - radius), 0), min(int(py + radius) + 1, h)
    if x0 >= x1 or y0 >= y1:
        return
    yy, xx = np.ogrid[y0:y1, x0:x1]
    distance = (xx - px) ** 2 + (yy - py) ** 2
    mask = (distance <= radius * radius) & ((distance >= (radius - 2) ** 2) if ring else True)
    image[y0:y1, x0:x1][mask] = colour


def _line(image, a, b, colour, thickness):
    steps = max(abs(b[0] - a[0]), abs(b[1] - a[1]), 1)
    for t in np.linspace(0.0, 1.0, steps + 1):
        _dot(image, a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, thickness, colour)


def _arrow(image, view, points, colour):
    """An arrowhead halfway along a one-way lane."""
    lengths = [np.hypot(q[0] - p[0], q[1] - p[1]) for p, q in zip(points, points[1:])]
    i = int(np.argmax(lengths))
    (ax, ay), (bx, by) = view.at(*points[i]), view.at(*points[i + 1])
    size = np.hypot(bx - ax, by - ay)
    if size < 14:
        return
    ux, uy, mx, my = (bx - ax) / size, (by - ay) / size, (ax + bx) / 2, (ay + by) / 2
    for side in (1, -1):
        _line(image, (round(mx + 5 * ux), round(my + 5 * uy)), (round(mx - 5 * ux - side * 6 * uy), round(my - 5 * uy + side * 6 * ux)), colour, 1)


def _ground(image, view, floor):
    """Shade what is not free floor in the occupancy map, so a lane is not drawn through a rack unseen."""
    x = view.cx + (np.arange(view.width) - view.width / 2) / view.scale
    y = view.cy - (np.arange(view.height) - view.height / 2) / view.scale
    cols, rows = np.floor((x - floor.ox) / floor.res).astype(int), floor.rows - 1 - np.floor((y - floor.oy) / floor.res).astype(int)
    inside = ((rows >= 0) & (rows < floor.rows))[:, None] & ((cols >= 0) & (cols < floor.cols))[None, :]
    free = floor.free[np.ix_(np.clip(rows, 0, floor.rows - 1), np.clip(cols, 0, floor.cols - 1))]
    image[~(free & inside)] = WALL


def render(net: dict, route_name: str | None, issue_at=None, width: int = 520, height: int = 300, view: View | None = None,
           role: str | None = None, selected=None, floor=None) -> np.ndarray:
    """`role`: the vehicle type whose lanes are coloured (the others stay grey); `selected`: what route_workspace.pick returned."""
    image = np.empty((height, width, 4), dtype=np.uint8)
    image[:] = BACKGROUND
    network = rn.Network.from_dict(net)
    named, found = _named(network, route_name)
    view = view or fit(net, route_name, width, height, role)
    at = view.at
    if floor is not None:
        _ground(image, view, floor)
    for zone in network.resources.values():
        if role and zone.kind != "junction" and zone.name != (named and named.resource):
            continue
        (x0, y0), (x1, y1) = at(zone.bounds[0], zone.bounds[3]), at(zone.bounds[2], zone.bounds[1])
        for a, b in (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))):
            _line(image, a, b, ZONE, 0)
    path = [found.points] if found else [network.edges[e].points for e in (named.edges if named else ())]
    for points in path:
        for p, q in zip(points, points[1:]):
            _line(image, at(*p), at(*q), ROUTE, 5)
    chosen = selected[1] if selected and selected[0] in ("lane", "point") else None
    for edge in sorted(network.edges.values(), key=lambda e: (e.id == chosen, role is None or role in e.roles)):
        used = role is None or role in edge.roles
        colour = SELECTED if edge.id == chosen else LANE if not used else ONE_WAY if edge.one_way else TWO_WAY
        for p, q in zip(edge.points, edge.points[1:]):
            _line(image, at(*p), at(*q), colour, 1)
        if edge.one_way and used:
            _arrow(image, view, edge.points, colour)
        if used and role:
            for p in edge.points[1:-1]:
                _dot(image, *at(*p), 3 if edge.id == chosen else 2, colour)
    ends = {n for e in network.edges.values() if role is None or role in e.roles for n in (e.a, e.b)}
    loose = set(network.nodes) - {n for e in network.edges.values() for n in (e.a, e.b)}
    for node in network.nodes.values():
        colour = {"holding": HOLDING, "junction": JUNCTION, "port": PORT, "dock": PORT}.get(node.kind)
        if colour and node.id in ends | loose:
            _dot(image, *at(node.x, node.y), 4, colour)
    spot = None
    if selected and selected[0] == "node" and selected[1] in network.nodes:
        spot = network.nodes[selected[1]].x, network.nodes[selected[1]].y
    elif selected and selected[0] == "point" and chosen in network.edges and selected[2] < len(network.edges[chosen].points):
        spot = network.edges[chosen].points[selected[2]]
    if spot:
        _dot(image, *at(*spot), 8, SELECTED, ring=True)
    if issue_at is not None:
        _dot(image, *at(*issue_at), 11, ISSUE, ring=True)
    return image
