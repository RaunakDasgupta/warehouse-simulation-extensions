"""Finite-curvature hybrid A* and low-speed rear-steering path tracking."""

import heapq
import math

import numpy as np

from .navigation import PlanningCancelled, RoutePlanner, inflate_free
from .physics import MAX_STEERING, WHEELBASE

MIN_RADIUS = WHEELBASE / math.tan(MAX_STEERING)
STEP = 0.4
ARRIVAL_BUFFER = 0.2


def angle(value):
    return (value + math.pi) % (2 * math.pi) - math.pi


def track(pose, target, speed):
    if not all(math.isfinite(v) for v in (*pose, *target, speed)) or speed <= 0:
        raise ValueError("Tracking requires finite poses and a positive speed")
    dx, dy = target[0] - pose[0], target[1] - pose[1]
    lateral = -math.sin(pose[2]) * dx + math.cos(pose[2]) * dy
    curvature = max(-1 / MIN_RADIUS, min(1 / MIN_RADIUS, 2 * lateral / max(0.1, dx * dx + dy * dy)))
    velocity = math.copysign(speed, target[3])
    return velocity, velocity * curvature


def tracking_target(pose, points, index, speed):
    gear = points[index][3]
    candidates = []
    for candidate in range(index, min(index + 4, len(points))):
        if points[candidate][3] != gear:
            break
        before, after = points[candidate - 1], points[candidate]
        dx, dy = after[0] - before[0], after[1] - before[1]
        length_squared = dx * dx + dy * dy
        if not length_squared:
            raise ValueError("Steering route contains a zero-length segment")
        fraction = max(0, min(1, ((pose[0] - before[0]) * dx + (pose[1] - before[1]) * dy)
                             / length_squared))
        distance = math.dist(pose[:2], (before[0] + fraction * dx, before[1] + fraction * dy))
        candidates.append((distance, candidate))
    deviation, index = min(candidates)
    target = points[index]
    for following in range(index + 1, len(points)):
        if points[following][3] != gear or math.dist(pose[:2], target[:2]) >= STEP:
            break
        target = points[following]
    return index, target, deviation


class SteeringPlanner:
    def __init__(self, data, origin, resolution, radius):
        self.grid = RoutePlanner(data, origin, resolution, radius)
        self.arrival_free = inflate_free(self.grid.free, math.ceil(ARRIVAL_BUFFER / resolution))

    def _goal_regions(self, station):
        grid = self.grid
        if "waypoint_m" in station:
            point = station["waypoint_m"]
            targets = [{"bounds_min_m": point, "bounds_max_m": point}]
            radius = station.get("tolerance_m", 0.5)
        else:
            targets = station.get("approach_bounds", [station])
            radius = grid.arrival_distance
        regions = []
        height, width = grid.free.shape
        for target in targets:
            lower, upper = target["bounds_min_m"], target["bounds_max_m"]
            x0, y0 = (max(0, math.floor((v - radius - a) / grid.resolution))
                      for v, a in zip(lower[:2], grid.origin))
            x1, y1 = (min(size, math.ceil((v + radius - a) / grid.resolution))
                      for v, a, size in zip(upper[:2], grid.origin, (width, height)))
            if x0 >= x1 or y0 >= y1:
                continue
            xs = grid.origin[0] + np.arange(x0, x1) * grid.resolution
            ys = grid.origin[1] + np.arange(y0, y1) * grid.resolution
            dx = np.maximum(np.maximum(lower[0] - xs - grid.resolution, 0), xs - upper[0])
            dy = np.maximum(np.maximum(lower[1] - ys - grid.resolution, 0), ys - upper[1])
            possible = self.arrival_free[y0:y1, x0:x1] & (np.hypot(dx[None, :], dy[:, None]) <= radius)
            edges = np.diff(np.pad(possible.astype(np.int8), ((0, 0), (1, 1))), axis=1)
            rows, starts = np.nonzero(edges == 1)
            _, ends = np.nonzero(edges == -1)
            regions.extend((xs[start], ys[row], grid.origin[0] + (x0 + end) * grid.resolution,
                            ys[row] + grid.resolution) for row, start, end in zip(rows, starts, ends))
        if not regions:
            raise ValueError("No footprint-clear approach cells leave room for tracking and braking")
        return np.asarray(regions)

    def route(self, start, station, cancel=None, following=None, *, face_target=False):
        if not all(math.isfinite(v) for v in start):
            raise ValueError("Starting pose must be finite")
        self.grid.validate_station(station)
        x, y = self.grid.validate_start(start[:2])
        if not self.arrival_free[y, x]:
            raise ValueError("Forklift lacks tracking clearance at its current position; Reset before planning")
        if following is not None:
            self.grid.validate_station(following)
        regions = self._goal_regions(station)

        def goal(pose):
            if self.grid.goal_distance(pose[:2], station) != 0:
                return False
            if face_target and (pose[3] != 1 or abs(angle(pose[2] - target_heading(pose, station))) > math.pi / 4):
                return False
            return departure_ready(pose)

        def key(pose):
            return (round(pose[0] / 0.2), round(pose[1] / 0.2),
                    round(angle(pose[2]) / (math.pi / 18)) % 36, pose[3],
                    goal(pose))

        def heuristic(pose):
            # Cell rectangles contain every admissible goal pose, including subcell goals.
            dx = np.maximum(np.maximum(regions[:, 0] - pose[0], 0), pose[0] - regions[:, 2])
            dy = np.maximum(np.maximum(regions[:, 1] - pose[1], 0), pose[1] - regions[:, 3])
            return float(np.hypot(dx, dy).min())

        def target_heading(pose, destination):
            if "waypoint_m" in destination:
                target = destination["waypoint_m"]
            else:
                targets = (tuple(max(a, min(v, b)) for v, a, b in
                                 zip(pose[:2], bounds["bounds_min_m"], bounds["bounds_max_m"]))
                           for bounds in destination.get("approach_bounds", [destination]))
                target = min(targets, key=lambda point: math.dist(pose[:2], point))
            return math.atan2(target[1] - pose[1], target[0] - pose[0])

        def departure_ready(pose):
            x, y = self.grid.cell(pose[:2])
            if not self.arrival_free[y, x]:
                return False
            if following is None:
                return True
            if pose[3] != 1 or abs(angle(pose[2] - target_heading(pose, following))) > math.pi / 4:
                return False
            samples = math.ceil(STEP / (self.grid.resolution / 2))
            return all(valid((pose[0] + STEP * index / samples * math.cos(pose[2]),
                              pose[1] + STEP * index / samples * math.sin(pose[2])))
                       for index in range(1, samples + 1))

        def valid(pose):
            try:
                x, y = self.grid.cell(pose[:2])
            except ValueError:
                return False
            return self.arrival_free[y, x]

        first = (*start, 1)
        poses, costs, parents = {key(first): first}, {key(first): 0.0}, {}
        counter = 0
        queue = [(heuristic(first), 0.0, counter, key(first))]
        while queue:
            if cancel is not None and cancel.is_set():
                raise PlanningCancelled("Steering route planning stopped")
            _, negative_cost, _, current = heapq.heappop(queue)
            cost = -negative_cost
            if cost != costs[current]:
                continue
            pose = poses[current]
            if goal(pose):
                points = [pose]
                while current in parents:
                    current = parents[current]
                    points.append(poses[current])
                points.reverse()
                if face_target and "waypoint_m" not in station:
                    targets = station.get("approach_bounds", [station])
                    distance = min(self.grid.distance_to_bounds(pose[:2], target) for target in targets)
                    step = self.grid.resolution / 2
                    while True:
                        if cancel is not None and cancel.is_set():
                            raise PlanningCancelled("Steering route planning stopped")
                        candidate = (pose[0] + step * math.cos(pose[2]),
                                     pose[1] + step * math.sin(pose[2]), pose[2], 1)
                        next_distance = min(self.grid.distance_to_bounds(candidate[:2], target)
                                            for target in targets)
                        if next_distance >= distance - 1e-9 or not valid(candidate) or not goal(candidate):
                            break
                        pose, distance = candidate, next_distance
                    if pose != points[-1]:
                        points.append(pose)
                return points
            if len(costs) > 250_000:
                raise ValueError("Steering search limit reached; no verified drivable route")
            for gear in (1, -1):
                for curvature in (0, -0.5 / MIN_RADIUS, 0.5 / MIN_RADIUS, -1 / MIN_RADIUS, 1 / MIN_RADIUS):
                    x, y, yaw = pose[:3]
                    samples = math.ceil(STEP / min(self.grid.resolution / 2, 0.05))
                    distance = gear * STEP / samples
                    feasible = True
                    for _ in range(samples):
                        mid = yaw + curvature * distance / 2
                        x += distance * math.cos(mid)
                        y += distance * math.sin(mid)
                        yaw = angle(yaw + curvature * distance)
                        if not valid((x, y)):
                            feasible = False
                            break
                    if not feasible:
                        continue
                    neighbor = (x, y, yaw, gear)
                    identity = key(neighbor)
                    next_cost = cost + STEP * (1 if gear == 1 else 1.4) + (0.6 if gear != pose[3] else 0)
                    if next_cost >= costs.get(identity, math.inf):
                        continue
                    costs[identity], poses[identity], parents[identity] = next_cost, neighbor, current
                    counter += 1
                    heapq.heappush(queue, (next_cost + heuristic(neighbor), -next_cost, counter, identity))
        raise ValueError("No steering-feasible route in the inflated occupancy map")

    def plan(self, start, stations, cancel=None):
        legs = []
        names = ("h2", "z02", "z03")
        for name in names:
            if name not in stations:
                raise ValueError(f"Occupancy map is missing station: {name}")
        for index, name in enumerate(names):
            following = stations[names[index + 1]] if index + 1 < len(names) else None
            points = self.route(start, stations[name], cancel, following)
            legs.append((name, points))
            start = points[-1][:3]
        return legs
