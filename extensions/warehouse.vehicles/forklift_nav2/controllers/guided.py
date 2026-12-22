"""The guided AGV controller (architecture slide 51, Version 8 slide 11): follows a route-graph path exactly and docks.

Tracks the path's nearest point with curvature feedforward plus lateral and heading feedback (pure pursuit would cut a 4 m arc by about
lookahead^2 / 2R, beyond the 0.10 m AGV target). The path is split at its cusps into pieces driven forward or in reverse; each piece
ends in a stop. Speed: the loaded or unloaded cruise speed, ramped within the acceleration limit, slowed before a curve so the same limit
holds sideways, slowed on a stopping curve, and held to the docking speed over the final approach. Output is the front-axle twist (base_link) the forklift's command gate turns into rear
steering. Pure Python: runs in the ROS worker and in pytest.
"""
import math
from dataclasses import dataclass

from ..baseline import motion, robot_class, values

WHEELBASE, MAX_STEERING = 1.3937475, math.radians(60)  # the forklift rig; the command gate (control.py) uses the same
STEP = 0.05  # m between path samples
K_LATERAL, K_HEADING = 1.0, 1.8  # per m^2, per m: critically damped (zeta 0.9) in path length, so the same at every speed
END_TOLERANCE = 0.03  # m short of a piece end at which it counts as reached; the stop ramps in the rest
TEST_SPEED, TEST_ACCEL = 2.5, 1.0  # tests and dry runs (owner 2026-12-21): fleet_stacks.TEST_FORKLIFT_SPEED, the forklift's tuned ax_max
PLAN_BRAKE = 0.8  # stopping curves use 80 % of the deceleration limit, so the limited speed can follow them without lag


@dataclass(frozen=True)
class Limits:
    cruise_loaded: float
    cruise_unloaded: float
    accel: float  # m/s^2, also used to brake and as the sideways limit in curves
    docking_speed: float
    reverse_speed: float = 0.5  # m/s; not on the slides: the reversing speed kept since 2026-12-17
    dock_distance: float = 2.0  # m of final approach at docking speed
    off_path: float = 0.75  # m from the path at which the controller fails rather than drive on
    max_curvature: float = 0.9 * math.tan(MAX_STEERING) / WHEELBASE  # 1/m, 10 % inside what the command gate accepts

    @classmethod
    def for_role(cls, role, test=False):
        """The slide values from the parameter baseline; `test` (testMotion) drives faster, but docks at the same speed."""
        cls_name, v = robot_class(role), values()
        docking = v[f"motion.{cls_name}.docking_speed"]
        if test:
            return cls(TEST_SPEED, TEST_SPEED, TEST_ACCEL, docking)
        return cls(v[f"motion.{cls_name}.speed_loaded"], motion(role)["speed"], motion(role)["accel"], docking)


@dataclass(frozen=True)
class Command:
    linear: float  # m/s, negative in reverse
    angular: float  # rad/s
    gear: str  # forward or reverse
    cross_track: float  # m, left of the path positive
    progress: float  # m driven along the whole path
    remaining: float  # m left along the whole path
    done: bool = False
    outcome: str = ""  # succeeded, failed or stopped once done
    reason: str = ""


def _densify(points):
    dense = [tuple(map(float, points[0]))]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        n = max(1, math.ceil(math.hypot(x1 - x0, y1 - y0) / STEP))
        dense += [(x0 + (x1 - x0) * i / n, y0 + (y1 - y0) * i / n) for i in range(1, n + 1)]
    return [p for i, p in enumerate(dense) if i == 0 or math.dist(p, dense[i - 1]) > 1e-6]


def pieces(points):
    """Split a path where travel turns back on itself: lists of points that share each cusp point."""
    result, start = [], 0
    for i in range(1, len(points) - 1):
        a = (points[i][0] - points[i - 1][0], points[i][1] - points[i - 1][1])
        b = (points[i + 1][0] - points[i][0], points[i + 1][1] - points[i][1])
        if a[0] * b[0] + a[1] * b[1] < 0:
            result.append(points[start:i + 1])
            start = i
    return result + [points[start:]]


class _Piece:
    def __init__(self, points, offset, accel):
        self.points = points
        self.s = [0.0]
        for a, b in zip(points, points[1:]):
            self.s.append(self.s[-1] + math.dist(a, b))
        self.heading = [math.atan2(b[1] - a[1], b[0] - a[0]) for a, b in zip(points, points[1:])]
        self.heading.append(self.heading[-1])
        turn = [0.0] + [math.remainder(self.heading[i] - self.heading[i - 1], math.tau) / max(self.s[i] - self.s[i - 1], 1e-6)
                        for i in range(1, len(points))]
        w = 3  # smooth the polyline's curvature over +-3 samples (0.3 m)
        self.curvature = [sum(turn[max(0, i - w):i + w + 1]) / len(turn[max(0, i - w):i + w + 1]) for i in range(len(turn))]
        # the fastest speed at each sample that keeps v^2 * curvature within `accel` there and can still brake for the curves ahead
        self.speed = [math.sqrt(accel / max(abs(k), 1e-6)) for k in self.curvature]
        for i in range(len(points) - 2, -1, -1):
            self.speed[i] = min(self.speed[i], math.sqrt(self.speed[i + 1] ** 2 + 2 * PLAN_BRAKE * accel * (self.s[i + 1] - self.s[i])))
        self.offset = offset  # path length before this piece
        self.length = self.s[-1]


class GuidedController:
    def __init__(self, path, limits, loaded):
        dense = _densify(path)
        self.pieces, offset = [], 0.0
        for points in pieces(dense):
            piece = _Piece(points, offset, limits.accel)
            self.pieces.append(piece)
            offset += piece.length
        self.total = offset
        self.limits = limits
        self.cruise = limits.cruise_loaded if loaded else limits.cruise_unloaded
        self.current, self.index, self.speed = 0, None, 0.0
        self.gear = None
        self.stopping = False
        self.finished = None

    def stop(self):
        """Ramp to a standstill; the command reports `stopped` once the speed is zero (the lifecycle's motion-stop confirmation)."""
        self.stopping = True

    def ahead(self):
        """The points still to drive in the current direction (up to the next cusp)."""
        return self.pieces[self.current].points[self.index or 0:]

    def left(self):
        """Metres still to drive to the end of the whole path."""
        piece = self.pieces[self.current]
        return self.total - piece.offset - piece.s[self.index or 0]

    def _nearest(self, piece, x, y):
        if self.index is None:  # first look: the whole piece
            candidates = range(len(piece.points))
        else:
            end = self.index
            while end + 1 < len(piece.points) and piece.s[end + 1] - piece.s[self.index] <= 2.0:
                end += 1
            candidates = range(self.index, end + 1)
        self.index = min(candidates, key=lambda i: (piece.points[i][0] - x) ** 2 + (piece.points[i][1] - y) ** 2)
        return self.index

    def step(self, pose, dt, clear=math.inf):
        """`clear`: metres it may drive before an obstacle; it brakes to a stand there and drives on once there is room (TR-16: AGVs wait)."""
        if self.finished:
            return self.finished
        x, y, theta = pose
        piece = self.pieces[self.current]
        i = self._nearest(piece, x, y)
        qx, qy = piece.points[i]
        path_heading = piece.heading[i]
        if self.gear is None:  # the first piece's gear: whichever way the vehicle already faces along it
            self.gear = "reverse" if math.cos(theta - path_heading) < 0 else "forward"
        cross = -math.sin(path_heading) * (x - qx) + math.cos(path_heading) * (y - qy)
        along = math.cos(path_heading) * (x - qx) + math.sin(path_heading) * (y - qy)  # projected, so distances are continuous
        done_here = min(max(piece.s[i] + along, 0.0), piece.length)
        progress = piece.offset + done_here
        left, final_left = piece.length - done_here, self.total - progress
        if math.hypot(x - qx, y - qy) > self.limits.off_path:
            self.speed = 0.0
            self.finished = Command(0.0, 0.0, self.gear, cross, progress, final_left, True, "failed",
                                    f"off the path by {math.hypot(x - qx, y - qy):.2f} m")
            return self.finished
        heading = theta + (math.pi if self.gear == "reverse" else 0.0)  # the direction of travel
        heading_error = math.remainder(heading - path_heading, math.tau)
        curvature = piece.curvature[i] - K_LATERAL * cross - K_HEADING * heading_error
        curvature = max(-self.limits.max_curvature, min(self.limits.max_curvature, curvature))
        brake = PLAN_BRAKE * self.limits.accel
        if self.stopping or left <= END_TOLERANCE:
            target = 0.0
        else:
            target = min(self.cruise, self.limits.reverse_speed) if self.gear == "reverse" else self.cruise
            target = min(target, piece.speed[i], math.sqrt(2 * brake * max(left - END_TOLERANCE, 0.0)) + self.limits.accel * dt)
            if self.current + 1 == len(self.pieces):
                dd, docking = self.limits.dock_distance, self.limits.docking_speed
                target = min(target, docking if final_left <= dd else math.sqrt(docking ** 2 + 2 * brake * (final_left - dd)))
            target = min(target, math.sqrt(2 * brake * max(clear, 0.0)))
        waiting = target <= 0.0 and not self.stopping and left > END_TOLERANCE  # for an obstacle: not the end of a piece
        self.speed = max(self.speed - self.limits.accel * dt, min(self.speed + self.limits.accel * dt, target))
        sign = -1.0 if self.gear == "reverse" else 1.0
        # the vehicle turns the same way whichever way it drives: in reverse the curvature is about the direction of travel
        command = Command(sign * self.speed, self.speed * curvature, self.gear, cross, progress, final_left)
        if self.speed > 0.0 or target > 0.0 or waiting:
            return command
        if self.stopping:
            self.finished = Command(0.0, 0.0, self.gear, cross, progress, final_left, True, "stopped")
        elif self.current + 1 == len(self.pieces):
            self.finished = Command(0.0, 0.0, self.gear, cross, self.total, 0.0, True, "succeeded")
        else:  # stopped at a cusp: the next piece runs the other way
            self.current, self.index = self.current + 1, None
            self.gear = "forward" if self.gear == "reverse" else "reverse"
            return command
        return self.finished
