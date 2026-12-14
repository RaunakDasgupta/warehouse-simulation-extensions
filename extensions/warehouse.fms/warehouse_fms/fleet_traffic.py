"""Conservative, capacity-one grants for the actual paths returned by Nav2."""

from dataclasses import dataclass
from functools import lru_cache
import math


CELL = 0.5
TRACKING_MARGIN = 0.6


class DirectionConflict(ValueError):
    """A valid candidate path cannot be granted under the authored traffic rules."""


def _point(value):
    if len(value) != 2 or not all(isinstance(n, (int, float)) and math.isfinite(n) and abs(n) <= 10_000 for n in value):
        raise ValueError("Invalid metric map point")
    return tuple(value)


@lru_cache(maxsize=32)
def _disk(radius):
    if not math.isfinite(radius) or not 0 < radius <= 10:
        raise ValueError("Expected a positive measured vehicle envelope (at most 10 m)")
    # Include quantization of both cells and the gap between path samples.
    limit = radius / CELL + math.sqrt(2) + 0.25
    r = math.ceil(limit)
    return [(x, y) for x in range(-r, r+1) for y in range(-r, r+1) if x*x+y*y <= limit*limit]


def corridor(points, radius):
    if not 1 <= len(points) <= 20_000:
        raise ValueError("Missing or excessive Nav2 path")
    offsets = _disk(radius)
    previous = _point(points[0])
    cells = set()
    length = 0
    for pair in points:
        current = _point(pair)
        dx, dy = current[0]-previous[0], current[1]-previous[1]
        distance = math.hypot(dx, dy)
        length += distance
        if length > 1000:
            raise ValueError("Path exceeds the warehouse travel envelope")
        count = max(1, math.ceil(distance / (CELL/2)))
        for i in range(count+1):
            cells.add((math.floor((previous[0]+dx*i/count)/CELL), math.floor((previous[1]+dy*i/count)/CELL)))
        previous = current
    return {(x+i, y+j) for x, y in cells for i, j in offsets}


@dataclass(frozen=True)
class Zone:
    name: str
    bounds: tuple
    direction: tuple | None = None

    def __post_init__(self):
        x, y, xx, yy = self.bounds
        if not (all(math.isfinite(v) for v in self.bounds) and x < xx and y < yy):
            raise ValueError(f"{self.name}: invalid traffic zone bounds")
        if self.direction is not None and math.hypot(*_point(self.direction)) == 0:
            raise ValueError(f"{self.name}: empty one-way direction")

    def intersects(self, a, b, padding):
        t0, t1 = 0.0, 1.0
        for v, w, low, high in zip(a, b, self.bounds[:2], self.bounds[2:]):
            low, high = low-padding, high+padding
            if w == v:
                if not low <= v <= high:
                    return False
            else:
                enter, leave = sorted(((low-v)/(w-v), (high-v)/(w-v)))
                t0, t1 = max(t0, enter), min(t1, leave)
                if t0 > t1:
                    return False
        return True


class FleetTraffic:
    def __init__(self):
        self.grants = {}

    @staticmethod
    def proposal(points, radius, zones):
        padded = radius + TRACKING_MARGIN
        cells = corridor(points, padded)
        touched = set()
        for zone in zones:
            for a, b in zip(points, points[1:] or points):
                if zone.intersects(a, b, padded):
                    touched.add(zone.name)
                    if zone.direction and sum((v-u)*d for u, v, d in zip(a, b, zone.direction)) < -1e-6:
                        raise DirectionConflict(f"Path travels against one-way lane {zone.name}")
        return cells, touched

    def reserve(self, robot, points, field, zones, proposal=None):
        position, radius = field[robot]
        if math.dist(position, points[0]) > TRACKING_MARGIN:
            raise ValueError("Robot moved since planning; request a fresh path")
        cells, touched = proposal if proposal is not None else self.proposal(points, radius, zones)
        for other, (occupied, held) in self.grants.items():
            if other == robot:
                continue  # a path planned again on the way replaces this vehicle's grant; until it is clear the old one stays
            shared = touched & held
            if shared:
                return f"Waiting for {other} at {', '.join(sorted(shared))}"
            if not cells.isdisjoint(occupied):
                return f"Waiting for {other}'s travel corridor"
        for other, (xy, size) in field.items():
            if other != robot:
                if not cells.isdisjoint(corridor([xy], size)):
                    return f"Waiting for {other} to clear the path"
                for zone in zones:
                    if zone.name in touched and zone.intersects(xy, xy, size):
                        return f"Waiting for {other} to clear {zone.name}"
        self.grants[robot] = cells, touched
        return ""

    @staticmethod
    def standing_on(robot, cells, field, zones=()):
        """The other vehicles whose body is on these cells (or in these zones) now, whatever else holds the path."""
        return [other for other, (xy, size) in field.items() if other != robot and (
            not cells.isdisjoint(corridor([xy], size)) or any(z.intersects(xy, xy, size) for z in zones))]

    @staticmethod
    def conflict(one, other):
        """Two proposals that cannot be granted at the same time."""
        return not one[1].isdisjoint(other[1]) or not one[0].isdisjoint(other[0])

    def release(self, robot):
        self.grants.pop(robot, None)
