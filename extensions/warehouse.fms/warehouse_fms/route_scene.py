"""What the route network has to satisfy, read from the composed fleet scene (docking poses, journeys, parking positions)."""
from __future__ import annotations

import math

try:
    from . import route_network as rn
except ImportError:  # loaded by path: the caller registers `route_network` first
    import route_network as rn

FLEET = "/World/Fleet"
# Illustrative loaded envelopes (metres, incl. a 0.15 m margin) until each vehicle's loaded radius is measured at commissioning.
ILLUSTRATIVE_RADII = {"carton": 0.8, "trolley": 1.4, "pallet": 1.94}


def _world_xy(prim):
    from pxr import UsdGeom

    t = UsdGeom.XformCache().GetLocalToWorldTransform(prim).ExtractTranslation()
    return float(t[0]), float(t[1])


def _pose(prim):
    from pxr import UsdGeom

    matrix = UsdGeom.XformCache().GetLocalToWorldTransform(prim)
    at, ahead = matrix.ExtractTranslation(), matrix.TransformDir((1.0, 0.0, 0.0))
    return float(at[0]), float(at[1]), math.atan2(ahead[1], ahead[0])


def _target(prim, name):
    rel = prim.GetRelationship("warehouse:" + name)
    targets = rel.GetTargets() if rel else []
    return targets[0] if len(targets) == 1 else None


def port_headings(stage) -> dict:
    """The direction (radians, map frame) a vehicle faces when docked at each port: the port's +X axis."""
    import math

    from pxr import Gf, UsdGeom

    cache = UsdGeom.XformCache()
    result = {}
    for port in stage.GetPrimAtPath(f"{FLEET}/Ports").GetChildren():
        direction = cache.GetLocalToWorldTransform(port).TransformDir(Gf.Vec3d(1, 0, 0))
        result[port.GetName()] = math.atan2(direction[1], direction[0])
    return result


def scene_spec(stage, clearance=None, radii=None) -> rn.Spec:
    poses = {p.GetName(): _pose(p) for p in stage.GetPrimAtPath(f"{FLEET}/Ports").GetChildren()}
    ports = {name: pose[:2] for name, pose in poses.items()}
    journeys = []
    for mission in stage.GetPrimAtPath(f"{FLEET}/Missions").GetChildren():
        role = mission.GetAttribute("warehouse:role").Get()
        source, destination = _target(mission, "source"), _target(mission, "destination")
        if role and source and destination:
            journeys.append((mission.GetName(), role, source.name, destination.name))
    docks = {}
    for vehicle in stage.GetPrimAtPath(f"{FLEET}/Vehicles").GetChildren():
        robot = _target(vehicle, "robot")
        role = vehicle.GetAttribute("warehouse:role").Get()
        prim = stage.GetPrimAtPath(robot) if robot else None
        if prim and role:
            x, y = _world_xy(prim)
            docks[f"DOCK_{vehicle.GetName()}"] = (x, y, role)
    return rn.Spec(ports=ports, docks=docks, journeys=sorted(journeys), radii=dict(radii or ILLUSTRATIVE_RADII), clearance=clearance,
                   poses=poses)
