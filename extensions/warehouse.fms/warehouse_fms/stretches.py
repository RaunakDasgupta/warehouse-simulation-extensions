"""A granted route, stretch by stretch (architecture slides 100 and 107, TR-06 to TR-10, TR-13): the planned route only announces intent;
the vehicle gets the next stretch while it drives and waits at the ungranted boundary. Pure Python."""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
import math

from .fleet_traffic import CREEP_MARGIN, TRACKING_MARGIN, FleetTraffic, corridor, leaves, started_in

SLICE = 1.0  # m: a route is granted and given back in slices of about this length
HORIZON = 25.0  # m a vehicle holds ahead of itself; more than its braking distance, so on a free route it never slows down
MIN_GAIN = 3.0  # m: a shorter extension is not worth a stop and a start
THROUGH = 75.0  # m a vehicle may be granted at once to get through a lane that another one needs later
STOP_SHORT = 0.3  # m left before the end of a stretch; the grant itself reaches TRACKING_MARGIN further than the vehicle


def length(points):
    return sum(math.dist(a[:2], b[:2]) for a, b in zip(points, points[1:]))


def cut(points, start, end):
    """The part of a polyline between two distances along it."""
    result, along = [], 0.0
    for a, b in zip(points, points[1:]):
        size = math.dist(a, b)
        if size and along + size >= start and along <= end:
            at = lambda s: (a[0] + (b[0] - a[0]) * s, a[1] + (b[1] - a[1]) * s)
            if not result:
                result.append(at(max(0.0, (start - along) / size)))
            result.append(at(min(1.0, (end - along) / size)))
        along += size
    return result or [tuple(points[0][:2])]


def _to_line(p, points):
    best = math.inf
    for a, b in zip(points, points[1:]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy or 1.0)))
        best = min(best, math.dist(p, (a[0] + t * dx, a[1] + t * dy)))
    return best


class Stretch:
    """One planned path in slices. Slice k ends at `ends[k]` metres, at the point `at[k]`; `holds` are the numbers of slices after which
    the vehicle may wait: outside every junction and clear of the ports' approaches (`keep_clear`: [(points, half width)]), or its goal."""

    def __init__(self, points, radius, zones, keep_clear=()):
        self.points, self.radius = points, radius
        self.length = length(points)
        self.count = max(1, math.ceil(self.length / SLICE))
        self.ends = [self.length * (k + 1) / self.count for k in range(self.count)]
        self.travelled = [0.0]
        for a, b in zip(points, points[1:]):
            self.travelled.append(self.travelled[-1] + math.dist(a, b))
        self.cells, self.touched, self.at = [], [], []
        for k in range(self.count):
            start = self.ends[k - 1] if k else 0.0
            i, n = max(0, bisect_left(self.travelled, start) - 1), bisect_left(self.travelled, self.ends[k]) + 1
            part = cut(points[i:n + 1], start - self.travelled[i], self.ends[k] - self.travelled[i])
            cells, touched = FleetTraffic.proposal(part, radius, zones)
            self.cells.append(cells)
            self.touched.append(touched)
            self.at.append(part[-1])
        goal = self.at[-1]
        self.parked = corridor([goal], radius + CREEP_MARGIN), {z.name for z in zones if z.intersects(goal, goal, radius)}
        self.last_cell = {c: k for k, cells in enumerate(self.cells) for c in cells}  # the last slice that needs each cell
        self.last_junction = {z: k for k, touched in enumerate(self.touched) for z in touched}
        self.holds = [k + 1 for k, p in enumerate(self.at) if k + 1 == self.count or not (
            self.touched[k] or any(_to_line(p, line) < width + radius for line, width in keep_clear))]

    def beyond(self, hold):
        """Places to wait after `hold`, nearest first, MIN_GAIN apart, as far as THROUGH."""
        result, last = [], hold
        for h in self.holds:
            if last + MIN_GAIN / SLICE <= h <= hold + (THROUGH - HORIZON) / SLICE:
                result.append(h)
                last = h
        return result

    def span(self, first, last):
        """(cells, junctions) of the slices first .. last-1, as a grant holds them."""
        return set().union(*self.cells[first:last]), set().union(*self.touched[first:last])

    def standing(self, until, onward=()):
        """The vehicle waiting after `until` slices, with `onward` still to drive after this path. At its goal it has no grant any more."""
        if until >= self.count:
            return Standing(tuple(onward), self.at[-1], *self.parked, self.radius)
        return Standing(((self, until), *onward), self.at[until - 1], self.cells[until - 1], self.touched[until - 1])

    def slice_of(self, index):
        """The slice in which path point `index` lies."""
        return min(self.count - 1, int(self.travelled[index] / self.length * self.count)) if self.length else 0

    def short(self, until):
        """Metres before the end of the path where a vehicle granted `until` slices has to stand."""
        return 0.0 if until >= self.count else round(self.length - self.ends[until - 1] + STOP_SHORT, 2)

    def blocked(self, first, last, robot, field, zones, traffic, ahead):
        """(slices free from `first` on, why the next one is not). `ahead`: [(vehicle, wanted)] of those that have waited longer."""
        bodies = [(other, xy, size, corridor([xy], size + CREEP_MARGIN), {z.name for z in zones if z.intersects(xy, xy, size)
                                                                          and not (first == 0 and started_in(z, self.points, self.radius))})
                  for other, (xy, size) in field.items()
                  if other != robot and not (first == 0 and leaves(self.points, self.radius + TRACKING_MARGIN, xy, size))]
        here = self.at[first - 1] if first else self.points[0]  # a vehicle that stands in a barred area may leave it
        areas = [(area, why) for area, why in traffic.barred(robot) if not area.intersects(here, here, self.radius)]
        for k in range(first, last):
            cells, touched, p = self.cells[k], self.touched[k], self.at[k]
            for area, why in areas:
                if area.intersects(p, p, self.radius + TRACKING_MARGIN + SLICE):
                    return k, why
            for other, (occupied, held) in traffic.grants.items():
                if other != robot:
                    if touched & held:
                        return k, f"Waiting for {other} at {', '.join(sorted(touched & held))}"
                    if not cells.isdisjoint(occupied):
                        return k, f"Waiting for {other}'s travel corridor"
            for other, _, _, body, inside in bodies:
                if not cells.isdisjoint(body):
                    return k, f"Waiting for {other} to clear the path"
                if touched & inside:
                    return k, f"Waiting for {other} to clear {', '.join(sorted(touched & inside))}"
            for other, wanted in ahead:
                if touched & wanted[1] or not cells.isdisjoint(wanted[0]):
                    return k, f"Waiting for {other}, which has waited longer"
        return last, ""

    def meets(self, first, cells, junctions):
        """Whether the path from slice `first` on needs any of these cells or junctions."""
        return any(self.last_junction.get(z, -1) >= first for z in junctions) or any(self.last_cell.get(c, -1) >= first for c in cells)


@dataclass(frozen=True)
class Standing:
    """A vehicle where it waits: what is left of its job and its way home, as [(Stretch, slices behind it)], and what it holds there. `body`:
    its radius if it holds no grant, so that a path that starts next to it may drive away."""
    tour: tuple
    xy: tuple
    cells: set
    junctions: set
    body: float | None = None

    def needs(self, other):
        """Whether what this vehicle still has to drive runs into the other one where that stands."""
        return any(path.meets(first, other.cells, other.junctions) and not (
            other.body is not None and first == 0 and leaves(path.points, path.radius + TRACKING_MARGIN, other.xy, other.body))
            for path, first in self.tour)


def stuck(places, known=None, changed=None):
    """places: vehicle -> Standing. The vehicles for which no order exists in which they all finish their jobs and drive home, one after
    another, while the others stand still. A grant that adds one to them would lead into a deadlock. `known`: answers per pair of an
    earlier call, still valid for every vehicle but `changed`."""
    known = {} if known is None else known

    def needs(v, o):
        if changed in (v, o):
            return places[v].needs(places[o])
        if (v, o) not in known:
            known[v, o] = places[v].needs(places[o])
        return known[v, o]

    left, moved = set(places), True
    while moved:
        moved = False
        for v in sorted(left):
            if not any(needs(v, o) for o in left if o != v):
                left.discard(v)
                moved = True
    return left
