"""What stands in a vehicle's way, other vehicles included (TR-16; architecture slides 36, 57 and 109).

Isaac 6.0.1 crashes with the scene's own planar lidar on (`lidar_guard`), so the scan is made of PhysX ray casts from the live vehicle:
the same rays, without that sensor. `scan` runs in Kit. `ahead` and `Watch` run in the vehicle's ROS worker, which drives or holds the
vehicle. Pure Python; `physx_raycast` is the only part that needs Kit."""
import math
from dataclasses import dataclass, fields

import numpy as np

from .baseline import values

BEAMS, RANGE = 180, 10.0  # one ray every 2 degrees, metres from the vehicle's centre
HEIGHTS = (0.31, 0.9)  # m above the floor: the scene's lidar mount, and what hangs over it (a load, a raised fork)
SIDE_MARGIN = 0.1  # m kept free on each side of the vehicle's loaded size
LASER_PER_BEAM = 4  # the published scan is finer, so that Nav2's costmap clears every cell between two rays
STEP = 0.1  # m between the places tried along the path


@dataclass(frozen=True)
class Limits:
    """The editable values of architecture slides 70, 109 and 110; the defaults serve tests only."""
    scan_rate: float = 10.0  # Hz of simulation time
    scan_timeout: float = 1.0  # s; an older scan stops the vehicle
    stop_distance: float = 1.0  # m left between the vehicle and the obstacle
    slowdown_distance: float = 4.0  # m from the obstacle at which an AMR slows down; an AGV brakes along its own stopping curve
    slowdown_speed: float = 0.5  # m/s
    clear_time: float = 1.0  # s the way must stay clear before it drives on
    blocked_timeout: float = 10.0  # s before an AMR looks for a way round

    @classmethod
    def from_baseline(cls):
        return cls(**{f.name: float(values()[f"obstacles.{f.name}"]) for f in fields(cls)})


def physx_raycast():
    """raycast(origin, direction, metres) -> (metres, prim path) or None, on the running simulation's collision shapes."""
    import carb
    from omni.physx import get_physx_scene_query_interface

    query = get_physx_scene_query_interface()

    def cast(origin, direction, distance):
        hit = query.raycast_closest(carb.Float3(*origin), carb.Float3(*direction), distance)
        return (hit["distance"], str(hit["rigidBody"] or hit["collision"])) if hit["hit"] else None
    return cast


def scan(pose, radius, peers, raycast, on_map, robots, own=None, floor=0.0):
    """The obstacles around a vehicle at pose (x, y, heading): [(beam, metres from its centre, name)], one per beam that hit something.
    `radius`: its loaded size, inside which everything is the vehicle itself. `peers`: the other vehicles, name -> ((x, y), loaded
    radius); they count at that size even where their asset has no collision shape. `on_map(x, y)`: a wall or rack the lanes were
    already validated against. `robots`: prim path -> vehicle, to name what a ray hit. `floor`: the height of the floor it stands on."""
    x, y, heading = pose
    near = [(name, px - x, py - y, size) for name, ((px, py), size) in peers.items() if math.hypot(px - x, py - y) - size < RANGE]
    hits = []
    for beam in range(BEAMS):
        c, s = math.cos(heading + math.tau * beam / BEAMS), math.sin(heading + math.tau * beam / BEAMS)
        best = None
        for z in HEIGHTS:
            found = raycast((x + radius * c, y + radius * s, floor + z), (c, s, 0.0), RANGE - radius)
            if found is None:
                continue
            metres, path = radius + found[0], found[1]
            name = next((v for root, v in robots.items() if path == root or path.startswith(root + "/")), None)
            if (own and name == own) or (best and metres >= best[0]) or (name is None and on_map(x + metres * c, y + metres * s)):
                continue
            best = metres, name or _label(path)
        for name, px, py, size in near:
            along, across = px * c + py * s, abs(py * c - px * s)
            if along > 0 and across < size:
                metres = max(0.0, along - math.sqrt(size * size - across * across))
                if metres < (best[0] if best else RANGE):
                    best = metres, name
        if best:
            hits.append((beam, best[0], best[1]))
    return hits


def _label(path):
    """/World/Pallet_7/Geometry/Mesh -> Pallet_7."""
    parts = [p for p in path.split("/") if p]
    return parts[1] if len(parts) > 1 else path


def points(pose, hits):
    """The hits as [(x, y, name)] in the map frame."""
    x, y, heading = pose
    return [(x + r * math.cos(heading + math.tau * beam / BEAMS), y + r * math.sin(heading + math.tau * beam / BEAMS), name)
            for beam, r, name in hits]


def laser_ranges(hits):
    """The ranges of a sensor_msgs/LaserScan that starts straight ahead; inf where nothing was hit."""
    ranges = [math.inf] * (BEAMS * LASER_PER_BEAM)
    for beam, metres, _ in hits:
        ranges[beam * LASER_PER_BEAM:(beam + 1) * LASER_PER_BEAM] = [metres] * LASER_PER_BEAM
    return ranges


def ahead(path, at, seen, width):
    """(metres the vehicle can still drive along `path` from `at`, the name of what is then `width` from its centre), or None when nothing
    is in its way. What it only drives away from, or passes, is not in its way."""
    if not seen or not path:
        return None
    places, travelled, previous = [(0.0, *at)], 0.0, at
    for current in path:
        length = math.dist(previous, current)
        steps = math.ceil(length / STEP)
        places += [(travelled + length * k / steps, previous[0] + (current[0] - previous[0]) * k / steps,
                    previous[1] + (current[1] - previous[1]) * k / steps) for k in range(1, steps + 1)]
        travelled, previous = travelled + length, current
        if travelled > RANGE:
            break
    places, hits = np.array(places), np.array([(x, y) for x, y, _ in seen])
    apart = np.hypot(places[:, None, 1] - hits[None, :, 0], places[:, None, 2] - hits[None, :, 1])
    meets = apart < np.minimum(width, apart[0] - 0.02)  # closer than now, so not something it is leaving
    rows = np.flatnonzero(meets.any(axis=1))
    if not len(rows):
        return None
    first = rows[0]
    return float(places[first, 0]), seen[int(np.where(meets[first], apart[first], np.inf).argmin())][2]


class Watch:
    """Whether a vehicle may drive on, and why not. `tell(event="blocked", by=...)` and `tell(event="clear")` report every change."""

    def __init__(self, limits, radius, tell):
        self.limits, self.width, self.tell = limits, radius + SIDE_MARGIN, tell
        self.blocked, self.clear_since = None, None

    def free(self, path, at, seen, age, now):
        """Metres it may drive before it has to stand (inf: nothing in the way); 0 from when it is blocked until the way has stayed clear."""
        found = (0.0, "no obstacle scan") if age > self.limits.scan_timeout else ahead(path, at, seen, self.width)
        room = math.inf if found is None else max(0.0, found[0] - self.limits.stop_distance)
        if room <= 0.0:
            self.clear_since = None
            if self.blocked != found[1]:
                self.blocked = found[1]
                self.tell(event="blocked", by=self.blocked)
        elif self.blocked is not None:
            self.clear_since = now if self.clear_since is None else self.clear_since
            if now - self.clear_since < self.limits.clear_time:
                return 0.0
            self.clear()
        return room

    def open(self, path, at, seen):
        """Whether another path is free as far as the vehicle sees; changes nothing."""
        return ahead(path, at, seen, self.width) is None

    def clear(self):
        if self.blocked is not None:
            self.blocked = self.clear_since = None
            self.tell(event="clear")
