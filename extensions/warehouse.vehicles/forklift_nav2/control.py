"""Fail-closed ROS twist gate for the graph's rear-steering conversion."""

import collections
import math

from .controllers.guided import MAX_STEERING, WHEELBASE

FORKLIFT_LIMIT = 3.0  # m/s; forklifts cruise at 2.5 (2026-12-17), the rest is room for the controller's overshoot
REAR_RADIUS = 0.1578989  # m, the driven rear wheel


def wheel_command(linear, angular):
    """Convert the front-axle base_link twist into rear steering radians and wheel rad/s."""
    if not all(math.isfinite(v) for v in (linear, angular)):
        raise ValueError("cmd_vel must contain finite values")
    if abs(linear) < 1e-6:
        if abs(angular) > 1e-6:
            raise ValueError("Rear-steered forklift cannot rotate in place")
        return 0.0, 0.0
    steering = math.atan(-WHEELBASE * angular / linear)
    if abs(steering) > MAX_STEERING + 1e-9:
        raise ValueError("cmd_vel exceeds the forklift's 60-degree steering limit")
    return steering, linear / (REAR_RADIUS * math.cos(steering))


class CommandGate:
    def __init__(self, timeout=0.5):
        self.armed = False
        self.latest = None
        self.timeout = timeout  # simulation seconds without a fresh command before the drive stops
        self.events = collections.deque(maxlen=40)  # recent commands and the timeout, for diagnosis: (sim time, linear x, yaw rate) or ("timeout", ...)

    def arm(self, enabled):
        self.armed = enabled
        self.latest = None

    def receive(self, linear, angular, now):
        try:
            if not all(math.isfinite(v) for v in (*linear, *angular, now)):
                raise ValueError("ROS velocity commands must be finite")
            if any(abs(v) > 1e-8 for v in (*linear[1:], *angular[:2])):
                raise ValueError("Forklift commands support only linear.x and angular.z")
            if abs(linear[0]) > FORKLIFT_LIMIT:
                raise ValueError(f"ROS command exceeds the {FORKLIFT_LIMIT} m/s forklift limit")
            velocity, yaw_rate = linear[0], angular[2]
            if abs(velocity) < 0.03 and abs(yaw_rate) < 0.03:
                velocity, yaw_rate = 0.0, 0.0
            elif abs(velocity) < 0.03 or abs(math.atan(WHEELBASE * yaw_rate / velocity)) > MAX_STEERING:
                # A turn a rear-steered forklift cannot make (dry run 8: Pure Pursuit near a port) is not a fault: hold still and stay
                # armed, so Nav2's progress check fails this job instead of the lost controls interlocking the whole fleet.
                self.events.append(("refused", round(now, 2), round(velocity, 3), round(yaw_rate, 3)))
                velocity, yaw_rate = 0.0, 0.0
            wheel_command(velocity, yaw_rate)
        except ValueError as error:
            self.events.append(("rejected", round(now, 2), str(error)[:60]))
            self.arm(False)
            raise
        if self.armed:
            self.latest = (velocity, yaw_rate, now)
            self.events.append((round(now, 2), round(velocity, 3), round(yaw_rate, 3)))

    def twist(self, now):
        if not self.armed or self.latest is None:
            return 0.0, 0.0
        if now - self.latest[2] > self.timeout and self.latest[:2] != (0.0, 0.0):
            self.events.append(("timeout", round(now, 2), round(self.latest[2], 2)))
            self.arm(False)
            raise ValueError("ROS command timeout; wheel drive stopped. Stop and restart navigation.")
        return self.latest[:2]
