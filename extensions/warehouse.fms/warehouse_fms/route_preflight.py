"""Read-only preflight for the PPT fleet stage contract."""

import math
import re


FLEET = "/World/Fleet"
PORTS = FLEET + "/Ports"
MISSIONS = FLEET + "/Missions"
VEHICLES = FLEET + "/Vehicles"
ROUTES = frozenset({
    "RetailToPacking", "RetailToShipping", "BulkToOutbound", "BulkToOutbound2",
    "InboundToStingray", "AsrsToStingray", "TrolleyToStaging", "TrolleyToDispatch", "TrolleyReturn",
})
VEHICLE_ROLES = {"AGV_01": "pallet", "AGV_02": "pallet", "AMR_01": "carton",
                 "AMR_02": "carton", "AMR_03": "trolley"}
ROS_NAME = re.compile(r"[A-Za-z_][A-Za-z_0-9]*(?:/[A-Za-z_][A-Za-z_0-9]*)*")


def _prim(stage, path):
    prim = stage.GetPrimAtPath(path)
    if not prim or not (prim.IsDefined() and prim.IsActive() and prim.IsLoaded()) or prim.IsAbstract():
        raise ValueError(f"{path}: expected an active, loaded, defined prim")
    return prim


def _attr(prim, name, kind, time):
    attr = prim.GetAttribute("warehouse:" + name)
    if not attr or not attr.IsCustom() or attr.GetTypeName() != kind or attr.Get(time) is None:
        raise ValueError(f"{prim.GetPath()}.warehouse:{name}: expected authored {kind}")
    return attr.Get(time)


def _target(prim, name, parent=None):
    rel = prim.GetRelationship("warehouse:" + name)
    paths = rel.GetTargets() if rel and rel.IsCustom() else []
    label = f"{prim.GetPath()}.warehouse:{name}"
    if len(paths) != 1 or not paths[0].IsAbsolutePath() or not paths[0].IsPrimPath():
        raise ValueError(f"{label}: expected exactly one direct prim target")
    path = paths[0]
    if parent is not None and str(path.GetParentPath()) != parent:
        raise ValueError(f"{label}: expected a direct child of {parent}, got {path}")
    self_bound_robot = name == "robot" and path == prim.GetPath()
    if parent is None and not self_bound_robot and (
        str(path) in ("/World", FLEET, PORTS, VEHICLES, MISSIONS)
        or str(path.GetParentPath()) in (PORTS, VEHICLES, MISSIONS)
    ):
        raise ValueError(f"{label}: expected a scene {name}, not a fleet record ({path})")
    return _prim(prim.GetStage(), path)


def preflight_route(stage, route_id, *, time_code, map_frame, endpoints=None):
    """Return candidate endpoints and ordered poses; map_frame must coincide with USD world. `endpoints` (label, role, source port,
    destination port) plans between two ports instead of a scene mission: the guided test of an operator route (wireframe R08)."""
    from pxr import Gf, Sdf, Usd, UsdGeom, UsdPhysics

    if endpoints is None and route_id not in ROUTES:
        raise ValueError(f"Unknown PPT route: {route_id!r}")
    if not stage:
        raise ValueError("An open fleet USD stage is required")
    if not isinstance(map_frame, str) or not ROS_NAME.fullmatch(map_frame):
        raise ValueError("Supply the world-aligned Nav2 map frame ID without a leading slash")
    if not isinstance(time_code, Usd.TimeCode):
        time_code = Usd.TimeCode(time_code)
    if not time_code.IsDefault() and not math.isfinite(time_code.GetValue()):
        raise ValueError("Invalid USD sample time")
    metres = UsdGeom.GetStageMetersPerUnit(stage)
    if UsdGeom.GetStageUpAxis(stage) != UsdGeom.Tokens.z or not math.isfinite(metres) or metres <= 0:
        raise ValueError("Expected a Z-up stage with positive finite metersPerUnit")
    types = Sdf.ValueTypeNames
    cache = UsdGeom.XformCache(time_code)

    def role(prim):
        value = _attr(prim, "role", types.Token, time_code)
        if value not in ("pallet", "carton", "trolley"):
            raise ValueError(f"{prim.GetPath()}: invalid warehouse:role {value!r}")
        return value

    def goal(port):
        if not port.IsA(UsdGeom.Xform):
            raise ValueError(f"{port.GetPath()}: port must be an Xform")
        station = _target(port, "station")
        if _attr(port, "dockingValidated", types.Bool, time_code) is not True:
            raise ValueError(f"{port.GetPath()}: docking is not validated")
        matrix = cache.GetLocalToWorldTransform(port)
        xyz = tuple(v * metres for v in matrix.ExtractTranslation())
        heading = matrix.TransformDir(Gf.Vec3d(1, 0, 0))
        if (not all(math.isfinite(v) for v in (*xyz, *heading))
                or math.hypot(*heading[:2]) <= 1e-12 * math.hypot(*heading)):
            raise ValueError(f"{port.GetPath()}: nonfinite pose or undefined planar +X heading")
        half = math.atan2(heading[1], heading[0]) / 2
        return {"port": str(port.GetPath()), "station": str(station.GetPath()),
                "frame_id": map_frame, "position": xyz,
                "orientation": (0.0, 0.0, math.sin(half), math.cos(half))}

    if endpoints is None:
        mission = _prim(stage, f"{MISSIONS}/{route_id}")
        label, required = str(mission.GetPath()), role(mission)
        source = _target(mission, "source", PORTS)
        dest = _target(mission, "destination", PORTS)
    else:
        label, required, source_name, dest_name = endpoints
        if required not in ("pallet", "carton", "trolley"):
            raise ValueError(f"{label}: invalid role {required!r}")
        source, dest = _prim(stage, f"{PORTS}/{source_name}"), _prim(stage, f"{PORTS}/{dest_name}")
    if source == dest:
        raise ValueError(f"{label}: source and destination must differ")
    goals = (goal(source), goal(dest))

    candidates, namespaces, rigs = [], set(), set()
    for vehicle_id, expected_role in VEHICLE_ROLES.items():
        vehicle = _prim(stage, f"{VEHICLES}/{vehicle_id}")
        vehicle_role = role(vehicle)
        if vehicle_role != expected_role:
            raise ValueError(f"{vehicle.GetPath()}: expected warehouse:role {expected_role}, got {vehicle_role}")
        robot = _target(vehicle, "robot")
        if (robot.GetPath().HasPrefix(Sdf.Path(VEHICLES)) and
                not robot.GetPath().HasPrefix(vehicle.GetPath())):
            raise ValueError(f"{vehicle.GetPath()}.warehouse:robot: target belongs to another vehicle")
        if not robot.IsA(UsdGeom.Xformable) or not any(
            part.HasAPI(UsdPhysics.ArticulationRootAPI) or part.HasAPI(UsdPhysics.RigidBodyAPI)
            for part in Usd.PrimRange(robot, Usd.TraverseInstanceProxies())
        ):
            raise ValueError(f"{vehicle.GetPath()}.warehouse:robot: {robot.GetPath()} is not a physical rig")
        rig = str(robot.GetPath())
        raw = _attr(vehicle, "rosNamespace", types.String, time_code)
        ns = raw.removeprefix("/")
        if not ROS_NAME.fullmatch(ns):
            raise ValueError(f"{vehicle.GetPath()}: invalid or root ROS namespace {raw!r}")
        if ns in namespaces or rig in rigs:
            raise ValueError(f"{vehicle.GetPath()}: ambiguous robot or namespace")
        namespaces.add(ns)
        rigs.add(rig)
        if vehicle_role == required:
            ready = vehicle.GetAttribute("warehouse:dispatchReady")
            candidates.append({"vehicle_id": vehicle_id, "robot": rig, "namespace": "/" + ns,
                               "dispatch_ready": bool(ready and ready.IsCustom()
                                                      and ready.GetTypeName() == types.Bool
                                                      and ready.Get(time_code) is True),
                               "action": f"/{ns}/navigate_to_pose"})
    if not candidates:
        raise ValueError(f"{label}: no compatible {required} vehicle")
    return {"route": label, "role": required, "vehicles": candidates,
            "action_type": "nav2_msgs/action/NavigateToPose", "goals": goals}
