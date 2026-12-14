"""Closed-loop PhysX drive control; only Reset changes the articulation pose."""

import math
from types import SimpleNamespace

from pxr import Gf, Usd, UsdGeom, UsdPhysics

from .physics import FRONT_Y, rear_drive
from .scene import _set_world
from .steering_navigation import track, tracking_target

MAX_SPEED = 1.5
MAX_LATERAL_ACCELERATION = 1.35
BRAKING_DECELERATION = 0.5


def _default_root_world(root):
    cache = UsdGeom.XformCache()
    authored = root.GetCustomDataByKey("warehouse:defaultRootTransform")
    if authored is not None and not isinstance(authored, Gf.Matrix4d):
        raise ValueError("The commissioned default forklift transform is invalid")
    return (authored * cache.GetLocalToWorldTransform(root.GetParent())
            if authored is not None else cache.GetLocalToWorldTransform(root))


class PhysicalMotion:
    physical = True

    def __init__(self, stage, path, legs, planner, speed=MAX_SPEED):
        if not math.isfinite(speed) or not 0 < speed <= MAX_SPEED:
            raise ValueError(f"Physics speed must be greater than zero and at most {MAX_SPEED} m/s")
        self.stage, self.path, self.speed = stage, path, speed
        self.legs, self.planner = legs, planner
        self.sequence = SimpleNamespace(progress=0.0)
        self.robot = None
        self.needs_replan = False
        self.leg = 0
        self.point = 1
        self.wait = 0
        self.last_distance = math.inf
        self.stalled = 0
        root = stage.GetPrimAtPath(path)
        root_world = _default_root_world(root)
        base = Gf.Matrix4d(1).SetTranslate(Gf.Vec3d(-FRONT_Y, 0, 0)) * root_world
        p, q = base.ExtractTranslation(), base.ExtractRotationQuat()
        self.default_position = [[float(v) for v in p]]
        self.default_orientation = [[q.GetReal(), *q.GetImaginary()]]

    @staticmethod
    def reset_stopped(stage, path):
        root = stage.GetPrimAtPath(path)
        if not root or root.GetCustomDataByKey("warehouse:defaultRootTransform") is None:
            raise ValueError("The commissioned default forklift pose is missing; reopen the commissioned USD")
        root_world = _default_root_world(root)
        bodies = {p.GetPath(): p for p in Usd.PrimRange(root) if p.HasAPI(UsdPhysics.RigidBodyAPI)}
        chassis = root.GetPath().AppendChild("Chassis")
        if chassis not in bodies:
            raise ValueError("The commissioned forklift chassis is missing")
        poses = {chassis: Gf.Matrix4d(1).SetTranslate(Gf.Vec3d(-FRONT_Y, 0, 0))}
        pending = []
        for prim in Usd.PrimRange(root):
            if not prim.IsA(UsdPhysics.Joint):
                continue
            joint = UsdPhysics.Joint(prim)
            parent, child = joint.GetBody0Rel().GetTargets(), joint.GetBody1Rel().GetTargets()
            if len(parent) != 1 or len(child) != 1 or parent[0] not in bodies or child[0] not in bodies:
                raise ValueError(f"Invalid forklift reset joint bodies: {prim.GetPath()}")
            frames = []
            for position, rotation in (
                (joint.GetLocalPos0Attr().Get(), joint.GetLocalRot0Attr().Get()),
                (joint.GetLocalPos1Attr().Get(), joint.GetLocalRot1Attr().Get()),
            ):
                frame = Gf.Matrix4d(1).SetRotate(Gf.Rotation(rotation))
                frame.SetTranslateOnly(Gf.Vec3d(position))
                frames.append(frame)
            pending.append((prim, parent[0], child[0], frames[1].GetInverse() * frames[0]))
        joints = [item[0] for item in pending]
        while pending:
            remaining = []
            for prim, parent, child, relative in pending:
                if parent not in poses:
                    remaining.append((prim, parent, child, relative))
                    continue
                if child in poses:
                    raise ValueError("The forklift reset joints must form a tree rooted at the chassis")
                poses[child] = relative * poses[parent]
            if len(remaining) == len(pending):
                raise ValueError("The forklift reset joints are disconnected from the chassis")
            pending = remaining
        if poses.keys() != bodies.keys():
            raise ValueError("The forklift reset joint tree does not cover every rigid link")
        layer = stage.GetSessionLayer()
        _set_world(stage, layer, root, root_world)
        for body_path, pose in poses.items():
            _set_world(stage, layer, bodies[body_path], pose * root_world)
            with Usd.EditContext(stage, layer):
                api = UsdPhysics.RigidBodyAPI(bodies[body_path])
                api.CreateVelocityAttr(Gf.Vec3f(0))
                api.CreateAngularVelocityAttr(Gf.Vec3f(0))
        with Usd.EditContext(stage, layer):
            for prim in joints:
                drive = UsdPhysics.DriveAPI.Get(prim, "angular")
                if drive:
                    drive.CreateTargetPositionAttr(0)
                    drive.CreateTargetVelocityAttr(0)
                for name in ("state:angular:physics:position", "state:angular:physics:velocity"):
                    attr = prim.GetAttribute(name)
                    if attr:
                        attr.Set(0)

    def bind(self):
        from isaacsim.core.experimental.prims import Articulation

        self.robot = Articulation(self.path)
        self.steering = self.robot.get_dof_indices("Steering")
        self.drive = self.robot.get_dof_indices("RearDrive")
        self.command(0, 0)

    def pose(self):
        positions, orientations = self.robot.get_world_poses()
        p, q = positions.numpy()[0], orientations.numpy()[0]
        yaw = math.atan2(2 * (q[0] * q[3] + q[1] * q[2]), 1 - 2 * (q[2] ** 2 + q[3] ** 2))
        return float(p[0]), float(p[1]), yaw

    def command(self, velocity, yaw_rate):
        steering, speed = rear_drive(velocity, yaw_rate)
        self.robot.set_dof_position_targets([[steering]], dof_indices=self.steering)
        self.robot.set_dof_velocity_targets([[speed]], dof_indices=self.drive)
        self.steering_target, self.wheel_target = steering, speed

    def advance(self, delta):
        if not math.isfinite(delta) or delta < 0:
            raise ValueError("Physics update duration must be finite and nonnegative")
        pose = self.pose()
        x, y = self.planner.grid.cell(pose[:2])
        if not self.planner.grid.free[y, x]:
            raise ValueError("Measured forklift footprint left verified free space; Stop and regenerate the map")
        if self.leg >= len(self.legs):
            self.command(0, 0)
            self.sequence.progress = 1
            return "Complete - movement finished. Press Reset to run again.", 1, True
        name, points = self.legs[self.leg]
        if self.point >= len(points):
            self.command(0, 0)
            self.wait += delta
            if self.wait >= 1:
                self.leg += 1
                self.point, self.wait, self.stalled, self.last_distance = 1, 0, 0, math.inf
            return "Waypoint reached - forklift paused briefly", self.sequence.progress, False
        point, target, deviation = tracking_target(pose, points, self.point, self.speed)
        if point != self.point:
            self.point = point
            self.last_distance, self.stalled = math.inf, 0
        waypoint = points[self.point]
        distance = math.dist(pose[:2], waypoint[:2])
        if distance < 0.12:
            self.point += 1
            self.last_distance, self.stalled = math.inf, 0
            self.command(0, 0)
        else:
            if deviation > 1:
                raise ValueError(f"Forklift deviated {deviation:.3f} m from its steering route; replan from its measured pose")
            # Measure cumulative progress, not a frame-rate-dependent minimum displacement.
            if distance < self.last_distance - 0.01:
                self.last_distance, self.stalled = distance, 0
            else:
                self.stalled += delta
            if self.stalled > 10:
                steering = float(self.robot.get_dof_positions(dof_indices=self.steering).numpy()[0, 0])
                wheel = float(self.robot.get_dof_velocities(dof_indices=self.drive).numpy()[0, 0])
                raise ValueError(
                    f"Wheel drive is stalled: less than 0.01 m progress toward the waypoint in "
                    f"{self.stalled:.1f} s; pose=({pose[0]:.3f}, {pose[1]:.3f}, {pose[2]:.3f}), "
                    f"waypoint=({waypoint[0]:.3f}, {waypoint[1]:.3f}), distance={distance:.3f} m; "
                    f"lookahead=({target[0]:.3f}, {target[1]:.3f}); "
                    f"steering={steering:.3f} rad (target {self.steering_target:.3f}), "
                    f"rear wheel={wheel:.3f} rad/s (target {self.wheel_target:.3f}). "
                    "Inspect tire contacts and warehouse collisions before restarting."
                )
            stop_distance = distance
            for before, after in zip(points[self.point:], points[self.point + 1:]):
                if after[3] != waypoint[3]:
                    break
                stop_distance += math.dist(before[:2], after[:2])
            speed = min(self.speed, stop_distance * 2,
                        math.sqrt(2 * BRAKING_DECELERATION * stop_distance))
            velocity, yaw_rate = track(pose, target, speed)
            lateral_acceleration = abs(velocity * yaw_rate)
            if lateral_acceleration > MAX_LATERAL_ACCELERATION:
                scale = math.sqrt(MAX_LATERAL_ACCELERATION / lateral_acceleration)
                velocity, yaw_rate = velocity * scale, yaw_rate * scale
            for index in range(1, 11):
                dt = index * 0.02
                mid = pose[2] + yaw_rate * dt / 2
                x, y = self.planner.grid.cell((
                    pose[0] + velocity * dt * math.cos(mid),
                    pose[1] + velocity * dt * math.sin(mid),
                ))
                if not self.planner.grid.free[y, x]:
                    raise ValueError("Wheel command would leave verified free space; replan before continuing")
            self.command(velocity, yaw_rate)
        self.sequence.progress = (self.leg + min(1, self.point / max(1, len(points)))) / len(self.legs)
        return "Forklift moving along the planned route", self.sequence.progress, False

    def reset(self):
        self.needs_replan = True
        self.command(0, 0)
        self.robot.set_dof_positions(0)
        self.robot.set_dof_velocities(0)
        self.robot.set_world_poses(self.default_position, self.default_orientation)
        self.robot.set_velocities([[0, 0, 0]], [[0, 0, 0]])
        self._synchronize_reset()
        self.leg, self.point, self.wait = 0, 1, 0
        self.last_distance, self.stalled = math.inf, 0
        self.sequence.progress = 0

    def _synchronize_reset(self):
        import omni.physx
        from isaacsim.core.simulation_manager import SimulationManager

        view = SimulationManager.get_physics_simulation_view()
        if view is None:
            raise RuntimeError("Physics is not initialized; cannot verify the forklift reset")
        view.update_articulations_kinematic()
        omni.physx.get_physx_interface().update_transformations(True, True, True)
        q = self.default_orientation[0]
        expected = Gf.Matrix4d(1).SetRotate(Gf.Rotation(Gf.Quatd(q[0], Gf.Vec3d(*q[1:]))))
        expected.SetTranslateOnly(Gf.Vec3d(*self.default_position[0]))
        actual = UsdGeom.XformCache().GetLocalToWorldTransform(self.stage.GetPrimAtPath(self.path + "/Chassis"))
        if not Gf.IsClose(actual, expected, 1e-4):
            raise RuntimeError("Forklift reset did not reach the visible chassis; reset was not completed")

    def close(self):
        if self.robot is not None:
            import omni.timeline
            import omni.usd

            if omni.usd.get_context().get_stage() == self.stage and not omni.timeline.get_timeline_interface().is_stopped():
                self.command(0, 0)
