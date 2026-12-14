"""Conservative footprint inflation and four-connected A* station routing."""

import heapq
import math

import numpy as np


class PlanningCancelled(Exception):
    pass


def inflate_free(free, padding):
    blocked = np.pad(~free, padding, constant_values=True)
    integral = np.pad(blocked.astype(np.int32), ((1, 0), (1, 0)))
    np.cumsum(integral, axis=0, out=integral)
    np.cumsum(integral, axis=1, out=integral)
    width = 2 * padding + 1
    sums = (integral[width:, width:] - integral[:-width, width:]
            - integral[width:, :-width] + integral[:-width, :-width])
    return sums == 0


class RoutePlanner:
    def __init__(self, data, origin, resolution, radius, clearance=0.15):
        if not all(math.isfinite(v) for v in (*origin, resolution, radius, clearance)):
            raise ValueError("Navigation geometry must be finite")
        if resolution <= 0 or radius < 0 or clearance < 0:
            raise ValueError("Resolution must be positive; footprint and clearance must be non-negative")
        if data.ndim != 2 or not data.size:
            raise ValueError("Navigation requires a nonempty 2D occupancy grid")
        self.origin = tuple(origin)
        self.resolution = resolution
        # A square containing the swept circle is conservative for every heading.
        # One extra cell protects subcell motion and obstacle discretization.
        padding = math.ceil((radius + clearance) / resolution) + 1
        self.arrival_distance = max(padding * resolution + 0.5, radius + clearance + 2 * resolution)
        self.free = inflate_free(data == 255, padding)

    def cell(self, position):
        if not all(math.isfinite(v) for v in position):
            raise ValueError("Route position must be finite")
        x, y = (math.floor((v - a) / self.resolution) for v, a in zip(position, self.origin))
        if not (0 <= y < self.free.shape[0] and 0 <= x < self.free.shape[1]):
            raise ValueError("Route position is outside the occupancy map")
        return x, y

    def world(self, cell):
        return tuple(a + (v + 0.5) * self.resolution for a, v in zip(self.origin, cell))

    @staticmethod
    def _bounds_offsets(position, station):
        lower, upper = station["bounds_min_m"], station["bounds_max_m"]
        return tuple(max(a - v, 0, v - b) for v, a, b in zip(position, lower, upper))

    @staticmethod
    def distance_to_bounds(position, station):
        return math.hypot(*RoutePlanner._bounds_offsets(position, station))

    @staticmethod
    def validate_station(station):
        if "waypoint_m" in station:
            point, tolerance = station["waypoint_m"], station.get("tolerance_m", 0.5)
            if len(point) != 2 or not all(math.isfinite(v) for v in (*point, tolerance)) or tolerance <= 0:
                raise ValueError("Waypoint must contain finite XY coordinates and a positive tolerance")
            return
        targets = station.get("approach_bounds", [station])
        if not targets:
            raise ValueError("Station has no conveyor approach bounds")
        for target in targets:
            lower, upper = target.get("bounds_min_m", []), target.get("bounds_max_m", [])
            if (len(lower) < 2 or len(upper) < 2
                    or not all(math.isfinite(v) for v in (*lower[:2], *upper[:2]))
                    or any(a > b for a, b in zip(lower[:2], upper[:2]))):
                raise ValueError("Station bounds must be finite and ordered")

    def goal_distance(self, position, station):
        if "waypoint_m" in station:
            return max(0, math.dist(position, station["waypoint_m"]) - station.get("tolerance_m", 0.5))
        distance = min(self.distance_to_bounds(position, target)
                       for target in station.get("approach_bounds", [station]))
        return max(0, distance - self.arrival_distance)

    def validate_start(self, start):
        first = self.cell(start)
        if not self.free[first[1], first[0]]:
            raise ValueError("Forklift footprint does not fit at its current position; inspect the map and clearance")
        return first

    def route(self, start, station, cancel=None):
        self.validate_station(station)
        first = self.validate_start(start)

        def heuristic(cell):
            position = self.world(cell)
            if "waypoint_m" in station:
                distance = sum(abs(a - b) for a, b in zip(position, station["waypoint_m"]))
                tolerance = station.get("tolerance_m", 0.5)
            else:
                distance = min(sum(self._bounds_offsets(position, target))
                               for target in station.get("approach_bounds", [station]))
                tolerance = self.arrival_distance
            # L1 matches four-connected movement; the rounded goal can reduce L1 by at most sqrt(2)*r.
            return math.ceil(max(0, distance - math.sqrt(2) * tolerance) / self.resolution)

        queue = [(heuristic(first), 0, first)]
        costs = {first: 0}
        parents = {}
        visited = 0
        while queue:
            if cancel is not None and cancel.is_set():
                raise PlanningCancelled("Route planning stopped")
            _, negative_cost, current = heapq.heappop(queue)
            cost = -negative_cost
            if cost != costs[current]:
                continue
            visited += 1
            if visited > 1_000_000:
                raise ValueError("Route search exceeds one million cells; increase map resolution")
            if self.goal_distance(self.world(current), station) == 0:
                cells = [current]
                while cells[-1] != first:
                    cells.append(parents[cells[-1]])
                cells.reverse()
                turns = [cells[0]]
                for index in range(1, len(cells) - 1):
                    before, now, after = cells[index - 1:index + 2]
                    if (now[0] - before[0], now[1] - before[1]) != (after[0] - now[0], after[1] - now[1]):
                        turns.append(now)
                if cells[-1] != turns[-1]:
                    turns.append(cells[-1])
                points = [tuple(start)]
                for cell in turns:
                    point = self.world(cell)
                    if point != points[-1]:
                        points.append(point)
                return points
            x, y = current
            for neighbor in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                nx, ny = neighbor
                if not (0 <= ny < self.free.shape[0] and 0 <= nx < self.free.shape[1] and self.free[ny, nx]):
                    continue
                next_cost = cost + 1
                if next_cost < costs.get(neighbor, math.inf):
                    costs[neighbor] = next_cost
                    parents[neighbor] = current
                    heapq.heappush(queue, (next_cost + heuristic(neighbor), -next_cost, neighbor))
        raise ValueError("No safe route close enough to this station in the inflated occupancy map")

    def plan(self, start, stations, cancel=None):
        if cancel is not None and cancel.is_set():
            raise PlanningCancelled("Route planning stopped")
        legs = []
        for name in ("h2", "z02", "z03"):
            if name not in stations:
                raise ValueError(f"Occupancy map is missing station: {name}")
            try:
                points = self.route(start, stations[name], cancel)
            except ValueError as error:
                raise ValueError(f"{name.upper()}: {error}") from error
            legs.append((name, points))
            start = points[-1]
        return legs
