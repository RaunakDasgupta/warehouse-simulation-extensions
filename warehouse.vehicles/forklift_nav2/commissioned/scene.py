"""World-space kinematic demonstration on a disposable USD session sublayer."""

import math

from pxr import Gf, Sdf, Usd, UsdGeom

from .motion import Sequence


def _world(prim):
    return UsdGeom.XformCache().GetLocalToWorldTransform(prim)


def _pose(base, marker):
    result = Gf.Transform(base)
    result.SetTranslation(marker.ExtractTranslation())
    result.SetRotation(marker.ExtractRotation())
    return result.GetMatrix()


def _interpolate(start, end, amount):
    a, b = Gf.Transform(start), Gf.Transform(end)
    result = Gf.Transform(start)
    result.SetTranslation(a.GetTranslation() * (1.0 - amount) + b.GetTranslation() * amount)
    result.SetRotation(Gf.Rotation(Gf.Slerp(amount, a.GetRotation().GetQuat(), b.GetRotation().GetQuat())))
    return result.GetMatrix()


def _duration(start, end, speed, meters_per_unit):
    distance = (end.ExtractTranslation() - start.ExtractTranslation()).GetLength() * meters_per_unit
    a, b = start.ExtractRotationQuat(), end.ExtractRotationQuat()
    dot = a.GetReal() * b.GetReal() + Gf.Dot(a.GetImaginary(), b.GetImaginary())
    angle = 2.0 * math.acos(min(1.0, abs(dot)))
    return max(distance / speed, angle / math.radians(45.0))


def _prim(stage, path, label):
    validity = Sdf.Path.IsValidPathString(path)
    if not (validity[0] if isinstance(validity, tuple) else validity):
        raise ValueError(f"{label} is not a valid USD prim path: {path}")
    sdf_path = Sdf.Path(path)
    if not sdf_path.IsAbsolutePath() or not sdf_path.IsPrimPath():
        raise ValueError(f"{label} must be an absolute prim path: {path}")
    prim = stage.GetPrimAtPath(sdf_path)
    if not prim or not UsdGeom.Xformable(prim):
        raise ValueError(f"{label} must be an existing transformable prim: {path}")
    return prim


def _set_world(stage, layer, prim, matrix):
    xform = UsdGeom.Xformable(prim)
    parent = prim.GetParent()
    reset_stack = xform.GetResetXformStack()
    parent_world = _world(parent) if parent and not reset_stack else Gf.Matrix4d(1.0)
    if abs(parent_world.GetDeterminant()) < 1e-12:
        raise ValueError(f"Parent transform is singular: {prim.GetPath()}")
    local = matrix * parent_world.GetInverse()
    with Usd.EditContext(stage, layer):
        op = xform.MakeMatrixXform()
        if not op:
            raise RuntimeError(f"Cannot control {prim.GetPath()}; a stronger USD opinion may override the simulation layer")
        op.Set(local)
        xform.SetResetXformStack(reset_stack)
    actual = _world(prim)
    if not Gf.IsClose(actual, matrix, 1e-5):
        raise RuntimeError(f"Cannot control {prim.GetPath()}; a stronger USD opinion may override the simulation layer")


class Demonstration:
    def __init__(self, stage, forklift_path, pallet_path, approach_paths, pickup_path, waypoint_paths, drop_path, speed, lift_m):
        if UsdGeom.GetStageUpAxis(stage) != UsdGeom.Tokens.z:
            raise ValueError("This demonstration requires a Z-up stage")
        meters_per_unit = UsdGeom.GetStageMetersPerUnit(stage)
        if not all(math.isfinite(x) and x > 0 for x in (speed, lift_m, meters_per_unit)):
            raise ValueError("Speed, lift height and stage units must be finite and greater than zero")
        self.stage = stage
        self.robot = _prim(stage, forklift_path, "Forklift")
        self.pallet = _prim(stage, pallet_path, "Pallet")
        markers = [_prim(stage, path, "Route marker") for path in [*approach_paths, pickup_path, *waypoint_paths, drop_path]]
        for prim in (self.robot, self.pallet):
            if prim.IsInstanceProxy() or prim.IsPrototype():
                raise ValueError(f"Cannot animate an instance proxy or prototype: {prim.GetPath()}")
        robot_path, load_path = self.robot.GetPath(), self.pallet.GetPath()
        if robot_path.HasPrefix(load_path) or load_path.HasPrefix(robot_path):
            raise ValueError("Forklift and pallet must be separate prims")
        for marker in markers:
            if marker.GetPath().HasPrefix(robot_path) or marker.GetPath().HasPrefix(load_path):
                raise ValueError("Route markers must not be children of the forklift or pallet")

        self.robot_start = _world(self.robot)
        self.load_start = _world(self.pallet)
        targets = [_pose(self.robot_start, _world(marker)) for marker in markers]
        pickup_index = len(approach_paths)
        self.pickup = targets[pickup_index]
        self.drop = targets[-1]
        self.offset = self.load_start * self.pickup.GetInverse()
        self.lift = lift_m / meters_per_unit
        self.segments = {}
        phases = []
        previous = self.robot_start
        for index, target in enumerate(targets):
            if index == pickup_index + 1:
                phases.append(("lift", lift_m / 0.2))
            name = f"move_{index}"
            self.segments[name] = (previous, target, index > pickup_index)
            phases.append((name, _duration(previous, target, speed, meters_per_unit)))
            previous = target
        phases.append(("lower", lift_m / 0.2))
        self.sequence = Sequence(phases)
        self.layer = Sdf.Layer.CreateAnonymous("forklift-demo.usda")
        self._closed = False
        stage.GetSessionLayer().subLayerPaths.insert(0, self.layer.identifier)

    def advance(self, delta):
        name, amount = self.sequence.advance(delta)
        if name in self.segments:
            start, end, carrying = self.segments[name]
            robot = _interpolate(start, end, amount)
            load = self._carried(robot, self.lift) if carrying else self.load_start
            status = "Carrying to Z03" if carrying else "Approaching Z02"
        elif name == "lift":
            robot = self.pickup
            load = self._carried(robot, self.lift * amount)
            status = "Picking up pallet at Z02"
        else:
            robot = self.drop
            load = self._carried(robot, self.lift * (1.0 - amount)) if name == "lower" else self._carried(robot, 0.0)
            status = "Placing pallet at Z03" if name == "lower" else "Complete - pallet placed at Z03"
        _set_world(self.stage, self.layer, self.robot, robot)
        _set_world(self.stage, self.layer, self.pallet, load)
        return status, self.sequence.progress, name == "complete"

    def _carried(self, robot, height):
        return self.offset * robot * Gf.Matrix4d(1.0).SetTranslate(Gf.Vec3d(0, 0, height))

    def close(self):
        if not self._closed:
            paths = self.stage.GetSessionLayer().subLayerPaths
            if self.layer.identifier in paths:
                paths.remove(self.layer.identifier)
            self._closed = True


def forklift_radius(stage, path):
    """Radius about the root covering the world-space bounds at every yaw."""
    prim = _prim(stage, path, "Forklift")
    if prim.IsInstanceProxy() or prim.IsPrototype():
        raise ValueError("Forklift root cannot be an instance proxy or prototype")
    purposes = (UsdGeom.Tokens.default_, UsdGeom.Tokens.render)
    cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), purposes)
    root = _world(prim).ExtractTranslation()
    units = UsdGeom.GetStageMetersPerUnit(stage)
    distances = []
    for child in Usd.PrimRange(prim, Usd.TraverseInstanceProxies()):
        if not child.IsA(UsdGeom.Boundable):
            continue
        imageable = UsdGeom.Imageable(child)
        if imageable.ComputeVisibility() == UsdGeom.Tokens.invisible or imageable.ComputePurpose() not in purposes:
            continue
        bounds = cache.ComputeWorldBound(child)
        extent, transform = bounds.GetRange(), bounds.GetMatrix()
        if extent.IsEmpty():
            continue
        for x in (extent.GetMin()[0], extent.GetMax()[0]):
            for y in (extent.GetMin()[1], extent.GetMax()[1]):
                for z in (extent.GetMin()[2], extent.GetMax()[2]):
                    corner = transform.Transform(Gf.Vec3d(x, y, z))
                    distances.append(math.hypot(corner[0] - root[0], corner[1] - root[1]) * units)
    if not distances:
        raise ValueError("Forklift must have loaded geometry to compute its turning footprint")
    return max(distances)


class RouteMotion:
    """Follow planned XY segments, rotating in place before each translation."""

    def __init__(self, stage, path, legs, speed=1.0, forward_axis="Y"):
        if UsdGeom.GetStageUpAxis(stage) != UsdGeom.Tokens.z:
            raise ValueError("Forklift movement requires a Z-up stage")
        units = UsdGeom.GetStageMetersPerUnit(stage)
        if not all(math.isfinite(v) and v > 0 for v in (speed, units)):
            raise ValueError("Movement speed and stage units must be finite and positive")
        axes = {"X": Gf.Vec3d(1, 0, 0), "Y": Gf.Vec3d(0, 1, 0),
                "-X": Gf.Vec3d(-1, 0, 0), "-Y": Gf.Vec3d(0, -1, 0)}
        if forward_axis not in axes:
            raise ValueError("Forward axis must be X, Y, -X or -Y")
        self.stage = stage
        self.robot = _prim(stage, path, "Forklift")
        self.start_pose = _world(self.robot)
        self.segments = {}
        phases = []
        previous = self.start_pose
        for station, points in legs:
            if not points or any(not all(math.isfinite(v) for v in p) for p in points):
                raise ValueError("Route points must be finite XY positions")
            current = previous.ExtractTranslation()
            if math.dist(points[0], (current[0] * units, current[1] * units)) > 1e-5:
                raise ValueError("Route does not start at the current forklift pose")
            for point in points[1:]:
                position = previous.ExtractTranslation()
                dx, dy = point[0] / units - position[0], point[1] / units - position[1]
                if math.hypot(dx, dy) < 1e-9:
                    continue
                forward = previous.TransformDir(axes[forward_axis])
                if math.hypot(forward[0], forward[1]) < 1e-9:
                    raise ValueError("Forklift forward axis must lie in the floor plane")
                angle = math.degrees(math.atan2(dy, dx) - math.atan2(forward[1], forward[0]))
                rotation = Gf.Matrix4d(1).SetRotate(Gf.Rotation(Gf.Vec3d(0, 0, 1), angle))
                # Rotate around the robot root, not around the warehouse origin.
                rotated = previous * Gf.Matrix4d(1).SetTranslate(-position) * rotation
                rotated *= Gf.Matrix4d(1).SetTranslate(position)
                target = Gf.Matrix4d(rotated)
                target.SetTranslateOnly(Gf.Vec3d(point[0] / units, point[1] / units, position[2]))
                for end in (rotated, target):
                    name = str(len(self.segments))
                    self.segments[name] = (previous, end, station)
                    phases.append((name, _duration(previous, end, speed, units)))
                    previous = end
            name = str(len(self.segments))
            self.segments[name] = (previous, previous, station)
            phases.append((name, 1.0))
        if not phases:
            raise ValueError("Route must visit at least one station")
        self.sequence = Sequence(phases)
        self.end_pose = previous
        self.layer = Sdf.Layer.CreateAnonymous("forklift-route.usda")
        stage.GetSessionLayer().subLayerPaths.insert(0, self.layer.identifier)

    def advance(self, delta):
        name, amount = self.sequence.advance(delta)
        if name == "complete":
            matrix = self.end_pose
            status = "Complete - movement finished. Press Reset to run again."
        else:
            start, end, station = self.segments[name]
            matrix = _interpolate(start, end, amount)
            status = "Forklift moving along the planned route" if start != end else "Waypoint reached - forklift paused briefly"
        _set_world(self.stage, self.layer, self.robot, matrix)
        return status, self.sequence.progress, name == "complete"

    def close(self):
        paths = self.stage.GetSessionLayer().subLayerPaths
        if self.layer.identifier in paths:
            paths.remove(self.layer.identifier)
