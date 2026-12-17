"""The schematic map beside the route editor (wireframes R02-R08): the candidate's lanes, the route being edited, its holding points,
its conflict resource and the located issue, framed on the route. An RGBA array for an omni.ui ByteImageProvider; pure numpy."""
from __future__ import annotations

import numpy as np

try:  # inside Kit the FMS package is importable
    from warehouse_fms import route_network as rn
except ImportError:  # tests register the module under its plain name
    import route_network as rn

BACKGROUND, LANE, ROUTE = (30, 33, 36, 255), (95, 102, 110, 255), (118, 185, 0, 255)
HOLDING, JUNCTION, ZONE, ISSUE = (240, 170, 40, 255), (230, 230, 230, 255), (80, 150, 255, 255), (235, 70, 60, 255)


def _frame(points, width, height, margin=0.15):
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    span = max(x1 - x0, y1 - y0, 4.0) * (1 + 2 * margin)
    scale = min(width, height) / span
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    return lambda x, y: (int(round(width / 2 + (x - cx) * scale)), int(round(height / 2 - (y - cy) * scale)))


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


def render(net: dict, route_name: str | None, issue_at=None, width: int = 520, height: int = 300) -> np.ndarray:
    image = np.empty((height, width, 4), dtype=np.uint8)
    image[:] = BACKGROUND
    network = rn.Network.from_dict(net)
    named = network.routes.get(route_name) if route_name else None
    found = rn.route(network, named.source, named.destination, named.role) if named else None
    focus = list(found.points) if found else [(n.x, n.y) for n in network.nodes.values()] if named is None else []
    if named and not found:
        focus = [p for e in named.edges for p in network.edges[e].points] + [
            (network.nodes[n].x, network.nodes[n].y) for n in (named.source, named.destination) if n in network.nodes]
    if not focus:
        return image
    at = _frame(focus, width, height)
    for edge in network.edges.values():
        for p, q in zip(edge.points, edge.points[1:]):
            _line(image, at(*p), at(*q), LANE, 1)
    resource = network.resources.get(named.resource) if named and named.resource else None
    if resource:
        (x0, y0), (x1, y1) = at(resource.bounds[0], resource.bounds[3]), at(resource.bounds[2], resource.bounds[1])
        for a, b in (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))):
            _line(image, a, b, ZONE, 1)
    path = list(found.points) if found else [p for e in (named.edges if named else ()) for p in network.edges[e].points]
    for p, q in zip(path, path[1:]):
        _line(image, at(*p), at(*q), ROUTE, 2)
    for node in network.nodes.values():
        colour = {"holding": HOLDING, "junction": JUNCTION, "port": ROUTE}.get(node.kind)
        if colour:
            _dot(image, *at(node.x, node.y), 4, colour)
    if issue_at is not None:
        _dot(image, *at(*issue_at), 11, ISSUE, ring=True)
    return image
