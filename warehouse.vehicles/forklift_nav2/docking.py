"""Static semantic clearance checks for Nav2's low-speed docking maneuvers."""

import math

import numpy as np

FORK_TIP = 1.30
DOCK_GAP = 0.115
MIN_DOCK_GAP = 0.09
MAX_DOCK_GAP = 0.14
MAX_PRECISION_SPEED = 0.36
STAGING_DISTANCE = 2.0
ENVELOPE = (-1.70, -0.58, 1.34, 0.58)
REAR_DOCK_GAP = 0.125
MIN_REAR_GAP = 0.10
MAX_REAR_GAP = 0.15
TARGET_PADDING = 0.03
OTHER_PADDING = 0.15


def angle(value):
    return (value + math.pi) % (2 * math.pi) - math.pi


def dock_pose(component, yaw, lateral_offset):
    lower, upper = component["bounds_min_m"], component["bounds_max_m"]
    if yaw == math.pi / 2:
        return (lower[0] + lateral_offset, lower[1] - FORK_TIP - DOCK_GAP, yaw)
    if yaw == math.pi:
        return (upper[0] + FORK_TIP + DOCK_GAP, lower[1] + lateral_offset, yaw)
    raise ValueError("The commissioned conveyor service face must face north or west")


def staging_pose(goal, *, reverse=False):
    x, y, yaw = goal
    distance = STAGING_DISTANCE if reverse else -STAGING_DISTANCE
    return (x + distance * math.cos(yaw), y + distance * math.sin(yaw), yaw)


def dock_reached(pose, goal):
    dx, dy = pose[0] - goal[0], pose[1] - goal[1]
    longitudinal = dx * math.cos(goal[2]) + dy * math.sin(goal[2])
    lateral = -dx * math.sin(goal[2]) + dy * math.cos(goal[2])
    heading = abs(angle(pose[2] - goal[2]))
    # Include the nearer fork's rotation when testing the accepted gap.
    gap = DOCK_GAP - longitudinal + FORK_TIP * (1 - math.cos(heading))
    spread = 0.55 * math.sin(heading)
    return (abs(lateral) <= 0.025 and heading <= 0.04 and
            MIN_DOCK_GAP <= gap - spread and gap + spread <= MAX_DOCK_GAP)


def rear_dock_reached(pose, goal):
    dx, dy = pose[0] - goal[0], pose[1] - goal[1]
    longitudinal = dx * math.cos(goal[2]) + dy * math.sin(goal[2])
    lateral = -dx * math.sin(goal[2]) + dy * math.cos(goal[2])
    heading = abs(angle(pose[2] - goal[2]))
    gap = REAR_DOCK_GAP + longitudinal - ENVELOPE[0] * (1 - math.cos(heading))
    spread = ENVELOPE[3] * math.sin(heading)
    return (abs(lateral) <= 0.025 and heading <= 0.04 and
            MIN_REAR_GAP <= gap - spread and gap + spread <= MAX_REAR_GAP)


def approach_path(start, goal, *, reverse=False):
    if not all(math.isfinite(value) for value in (*start, *goal)):
        raise ValueError("Docking path requires finite poses")
    if (rear_dock_reached if reverse else dock_reached)(start, goal):
        return []
    direction = -1 if reverse else 1
    distance = math.dist(start[:2], goal[:2])
    forward = (goal[0] - start[0]) * math.cos(goal[2]) + (goal[1] - start[1]) * math.sin(goal[2])
    lateral = -(goal[0] - start[0]) * math.sin(goal[2]) + (goal[1] - start[1]) * math.cos(goal[2])
    if (not 0.5 <= direction * forward <= 2.6 or abs(lateral) > 0.3 or
            abs(angle(start[2] - goal[2])) > 0.4):
        raise ValueError("Forklift is outside the verified precision staging envelope")
    handle = direction * min(0.8, distance / 2)
    points = [start[:2],
              (start[0] + handle * math.cos(start[2]), start[1] + handle * math.sin(start[2])),
              (goal[0] - handle * math.cos(goal[2]), goal[1] - handle * math.sin(goal[2])),
              goal[:2]]
    path = []
    for t in np.linspace(0, 1, math.ceil(distance / 0.005) + 1):
        p = [sum(weight * point[i] for weight, point in zip(
            ((1-t)**3, 3*(1-t)**2*t, 3*(1-t)*t*t, t**3), points)) for i in range(2)]
        d = [3 * ((1-t)**2 * (points[1][i] - points[0][i]) +
                  2*(1-t)*t * (points[2][i] - points[1][i]) +
                  t*t * (points[3][i] - points[2][i])) for i in range(2)]
        dd = [6 * ((1-t) * (points[2][i] - 2*points[1][i] + points[0][i]) +
                   t * (points[3][i] - 2*points[2][i] + points[1][i])) for i in range(2)]
        norm = math.hypot(*d)
        if (norm < 1e-6 or direction * (d[0] * math.cos(goal[2]) + d[1] * math.sin(goal[2])) <= 0 or
                abs(d[0]*dd[1] - d[1]*dd[0]) / norm**3 > 0.5):
            raise ValueError("Precision path exceeds the verified 2 m turning radius")
        path.append((float(p[0]), float(p[1]), math.atan2(direction * d[1], direction * d[0])))
    return path


class DockGuard:
    def __init__(self, origin, resolution, target, other):
        if (target.shape != other.shape or target.ndim != 2 or not target.size or
                not math.isfinite(resolution) or resolution <= 0 or
                not all(math.isfinite(value) for value in origin)):
            raise ValueError("Invalid precision obstacle masks")
        self.origin, self.resolution = origin, resolution
        self.integrals = []
        for mask in (target, other):
            integral = np.pad(mask.astype(np.int32), ((1, 0), (1, 0)))
            np.cumsum(integral, axis=0, out=integral)
            np.cumsum(integral, axis=1, out=integral)
            self.integrals.append(integral)

    def check(self, pose):
        if len(pose) != 3 or not all(math.isfinite(value) for value in pose):
            raise ValueError("Precision docking requires a finite measured pose")
        x, y, yaw = pose
        c, s = math.cos(yaw), math.sin(yaw)
        for integral, padding, name in zip(
                self.integrals, (TARGET_PADDING, OTHER_PADDING), ("target", "other/unknown")):
            vertices = [(x + a * c - b * s, y + a * s + b * c)
                        for a in (ENVELOPE[0] - padding, ENVELOPE[2] + padding)
                        for b in (ENVELOPE[1] - padding, ENVELOPE[3] + padding)]
            low = [math.floor((min(p[i] for p in vertices) - self.origin[i]) / self.resolution)
                   for i in range(2)]
            high = [math.ceil((max(p[i] for p in vertices) - self.origin[i]) / self.resolution)
                    for i in range(2)]
            x0, y0 = low
            x1, y1 = high
            if x0 < 0 or y0 < 0 or x1 >= integral.shape[1] or y1 >= integral.shape[0]:
                raise ValueError("Forklift envelope is outside the detailed docking map")
            if integral[y1, x1] - integral[y0, x1] - integral[y1, x0] + integral[y0, x0]:
                raise ValueError(f"Precision docking clearance blocked by {name} geometry")

    def corridor(self, goal, distance=STAGING_DISTANCE, *, reverse=False):
        direction = 1 if reverse else -1
        for offset in np.linspace(0, distance, math.ceil(distance / self.resolution) + 1):
            self.check((goal[0] + direction * offset * math.cos(goal[2]),
                        goal[1] + direction * offset * math.sin(goal[2]), goal[2]))

    def sweep(self, pose, velocity, yaw_rate):
        if not all(math.isfinite(value) for value in (velocity, yaw_rate)):
            raise ValueError("Invalid precision velocity command")
        if abs(velocity) > MAX_PRECISION_SPEED + 0.001:
            raise ValueError(f"Precision maneuver exceeds its {MAX_PRECISION_SPEED:g} m/s speed limit")
        x, y, yaw = pose
        # Half a second covers command latency and the measured stopping drift.
        steps = max(1, math.ceil((abs(velocity) + 2 * abs(yaw_rate)) * 0.5 / self.resolution))
        delta = 0.5 / steps
        self.check(pose)
        for _ in range(steps):
            mid = yaw + yaw_rate * delta / 2
            x += velocity * delta * math.cos(mid)
            y += velocity * delta * math.sin(mid)
            yaw += yaw_rate * delta
            self.check((x, y, yaw))
