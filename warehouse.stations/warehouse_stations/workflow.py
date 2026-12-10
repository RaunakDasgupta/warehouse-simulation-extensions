"""AutoStore retrieval and carton-transfer choreography."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return min(high, max(low, value))


def _lerp(start: list[float], end: list[float], progress: float) -> list[float]:
    amount = _clamp(progress)
    smooth = amount * amount * (3.0 - 2.0 * amount)
    return [float(a) + (float(b) - float(a)) * smooth for a, b in zip(start, end)]


def _route_pose(points: list[list[float]], progress: float) -> tuple[list[float], float]:
    cumulative = [0.0]
    for start, end in zip(points, points[1:]):
        cumulative.append(cumulative[-1] + math.dist(start[:2], end[:2]))
    target = _clamp(progress) * cumulative[-1]
    for index in range(len(points) - 1):
        if target <= cumulative[index + 1]:
            span = cumulative[index + 1] - cumulative[index]
            local = 0.0 if span == 0 else (target - cumulative[index]) / span
            start, end = points[index], points[index + 1]
            pose = _lerp(start, end, local)
            yaw = math.degrees(math.atan2(end[1] - start[1], end[0] - start[0]))
            return pose, yaw
    start, end = points[-2], points[-1]
    return list(end), math.degrees(math.atan2(end[1] - start[1], end[0] - start[0]))


@dataclass(frozen=True)
class MissionFrame:
    status: str
    progress: float
    retrieval_bot_pose: list[float]
    carton_pose: list[float]
    vehicle_pose: list[float]
    vehicle_yaw: float


class StationWorkflow:
    DURATIONS = (2.0, 3.0, 3.0, 3.0, 1.0, 16.0, 2.0)

    @classmethod
    def retrieval_frame(cls, config: dict[str, Any], elapsed: float) -> MissionFrame:
        # A long render frame must not advance a ROS-controlled vehicle by animation.
        return cls.frame(config, min(elapsed, sum(cls.DURATIONS[:4])))

    @classmethod
    def frame(cls, config: dict[str, Any], elapsed: float) -> MissionFrame:
        boundaries = [cls.DURATIONS[0]]
        for duration in cls.DURATIONS[1:]:
            boundaries.append(boundaries[-1] + duration)
        total = boundaries[-1]
        t = _clamp(elapsed, 0.0, total)
        bin_pose = list(config["bin_pickup_pose"])
        grid_pose = list(config["grid_top_pose"])
        port_pose = list(config["port_top_pose"])
        bot_pose = list(config["autostore_bot_home_pose"])
        carton_pose = bin_pose
        vehicle_pose = list(config["robot_start_pose"])
        yaw = 0.0

        if t < boundaries[0]:
            status = "autostore_robot_to_bin"
            bot_pose = _lerp(bot_pose, grid_pose, t / cls.DURATIONS[0])
        elif t < boundaries[1]:
            status = "autostore_retrieving"
            bot_pose = grid_pose
            carton_pose = _lerp(
                bin_pose, [grid_pose[0], grid_pose[1], grid_pose[2] - 0.35],
                (t - boundaries[0]) / cls.DURATIONS[1],
            )
        elif t < boundaries[2]:
            status = "autostore_shuttling"
            amount = (t - boundaries[1]) / cls.DURATIONS[2]
            bot_pose = _lerp(grid_pose, port_pose, amount)
            carton_pose = [bot_pose[0], bot_pose[1], bot_pose[2] - 0.35]
        elif t < boundaries[3]:
            status = "autostore_lowering"
            bot_pose = port_pose
            carton_pose = _lerp(
                [port_pose[0], port_pose[1], port_pose[2] - 0.35],
                list(config["box_drop_pose"]),
                (t - boundaries[2]) / cls.DURATIONS[3],
            )
        elif t < boundaries[4]:
            status = "carton_ready"
            bot_pose = port_pose
            carton_pose = list(config["box_drop_pose"])
        elif t < boundaries[5]:
            status = "nova_carter_navigating"
            bot_pose = port_pose
            carton_pose = list(config["box_drop_pose"])
            vehicle_pose, yaw = _route_pose(
                config["robot_waypoints"], (t - boundaries[4]) / cls.DURATIONS[5],
            )
        elif t < boundaries[6]:
            status = "docked_loading"
            bot_pose = port_pose
            vehicle_pose, yaw = _route_pose(config["robot_waypoints"], 1.0)
            loaded_pose = [vehicle_pose[0], vehicle_pose[1], vehicle_pose[2] + 1.2]
            carton_pose = _lerp(
                list(config["box_drop_pose"]), loaded_pose,
                (t - boundaries[5]) / cls.DURATIONS[6],
            )
        else:
            status = "pickup_complete"
            bot_pose = port_pose
            vehicle_pose, yaw = _route_pose(config["robot_waypoints"], 1.0)
            carton_pose = [vehicle_pose[0], vehicle_pose[1], vehicle_pose[2] + 1.2]

        return MissionFrame(status, t / total, bot_pose, carton_pose, vehicle_pose, yaw)
