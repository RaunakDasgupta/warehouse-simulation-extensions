"""Routes the FMS hands a worker to follow exactly, instead of asking Nav2 to plan. Pure Python (no ROS)."""
from __future__ import annotations

import math

LEGS = 2
MAX_POINTS = 5000
LIMIT_M = 10_000  # nothing in the warehouse is farther than this from the map origin


def validate_routes(request: dict):
    """The authored polylines in a `plan` request, or None when the worker should plan with Nav2."""
    routes = request.get("routes")
    if routes is None:
        return None
    legs = len(request.get("goals") or ()) or LEGS  # a step-aside has one goal
    if not isinstance(routes, list) or len(routes) != legs:
        raise ValueError("routes must hold exactly one polyline per leg")
    checked = []
    for leg in routes:
        if not isinstance(leg, list) or not 2 <= len(leg) <= MAX_POINTS:
            raise ValueError("each route needs between 2 and 5000 points")
        polyline = []
        for point in leg:
            if (not isinstance(point, (list, tuple)) or len(point) != 2 or
                    not all(type(v) in (int, float) and math.isfinite(v) and abs(v) <= LIMIT_M for v in point)):
                raise ValueError("route points must be finite map metres [x, y]")
            polyline.append((float(point[0]), float(point[1])))
        checked.append(polyline)
    return checked


def densify(points, step: float = 0.2) -> list:
    """Points at most `step` apart along the polyline, keeping every original vertex."""
    dense = [tuple(points[0])]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        count = max(1, math.ceil(math.hypot(x1 - x0, y1 - y0) / step))
        dense += [(x0 + (x1 - x0) * i / count, y0 + (y1 - y0) * i / count) for i in range(1, count + 1)]
    return dense


def poses(points, goal_yaw: float) -> list:
    """(x, y, yaw) along the route, each facing the next point; the last pose takes the goal's heading."""
    result = []
    for (x, y), (nx, ny) in zip(points, points[1:]):
        result.append((x, y, math.atan2(ny - y, nx - x)))
    x, y = points[-1]
    result.append((x, y, goal_yaw))
    return result


def direction_pieces(points):
    """Split a path at its cusps (where travel turns back on itself), the same test Nav2's RPP uses: [(first, last), ...] index
    ranges that share the cusp point. Pure pursuit cannot cross a cusp on a real vehicle: its lookahead shrinks to the cusp, and a few
    centimetres of overshoot put the target behind it, so it rocks forward and back. Driving each piece as its own goal makes the
    vehicle stop at the cusp, then set off the other way, as a forklift changes direction."""
    pieces, first, previous = [], 0, None  # previous: the last step longer than 1 mm (repeated points are not a change of direction)
    for i in range(1, len(points)):
        step = (points[i][0] - points[i - 1][0], points[i][1] - points[i - 1][1])
        if math.hypot(*step) < 1e-3:
            continue
        if previous and previous[0] * step[0] + previous[1] * step[1] < 0:
            pieces.append((first, i - 1))
            first = i - 1
        previous = step
    return pieces + [(first, len(points) - 1)]
