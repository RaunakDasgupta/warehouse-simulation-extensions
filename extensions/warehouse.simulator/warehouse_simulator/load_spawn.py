"""Creating, finding and checking load objects in the scene. Pure USD (no Kit), so pytest can exercise it."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

from pxr import Gf, Sdf, Usd, UsdGeom, UsdPhysics

FLEET = "/World/Fleet"
LOADS = "/World/Loads"
STRING = Sdf.ValueTypeNames.String
NEAR_METRES = 0.75


@dataclass(frozen=True)
class PortInfo:
    name: str
    path: str
    role: str | None
    system: str | None
    placement: str
    template: str | None
    placement_validated: bool


def _target(prim, name):
    rel = prim.GetRelationship("warehouse:" + name)
    targets = rel.GetTargets() if rel else []
    return str(targets[0]) if len(targets) == 1 else None


def _attribute(prim, name):
    attr = prim.GetAttribute("warehouse:" + name)
    return attr.Get() if attr else None


def port_info(stage: Usd.Stage, name: str) -> PortInfo:
    port = stage.GetPrimAtPath(f"{FLEET}/Ports/{name}")
    if not port:
        raise ValueError(f"Unknown port {name}")
    placement = _target(port, "placementXform") or str(port.GetPath())  # without a marker, fall back to the approach pose
    marker = stage.GetPrimAtPath(placement)
    return PortInfo(name, str(port.GetPath()), _attribute(port, "portRole"), _attribute(port, "system"), placement,
                    _target(port, "spawnTemplate"), bool(marker and _attribute(marker, "placementValidated") is True))


def _world(stage: Usd.Stage, path: str) -> Gf.Matrix4d:
    return UsdGeom.XformCache().GetLocalToWorldTransform(stage.GetPrimAtPath(path))


def spawn_load(stage: Usd.Stage, port_name: str, load_id: str, contents: list[dict]) -> str:
    """Create the object for `load_id` at the port's placement, once. A repeat returns the existing object."""
    if not re.fullmatch(r"[A-Za-z0-9_]+", load_id or ""):
        raise ValueError(f"Invalid load ID {load_id!r}")
    info = port_info(stage, port_name)
    if info.role != "source_release":
        raise ValueError(f"{port_name} is not an approved source (role: {info.role or 'not authored'})")
    template = stage.GetPrimAtPath(info.template) if info.template else None
    if not template:
        raise ValueError(f"{port_name} has no load template")
    path = f"{LOADS}/{load_id}"
    existing = stage.GetPrimAtPath(path)
    if existing:
        if _attribute(existing, "port") == port_name and _attribute(existing, "loadId") == load_id:
            return path
        raise ValueError(f"{path} already exists for {_attribute(existing, 'port')}")
    if not stage.GetPrimAtPath(LOADS):
        UsdGeom.Xform.Define(stage, LOADS)
    prim = UsdGeom.Xform.Define(stage, path).GetPrim()
    UsdGeom.Xformable(prim).AddTransformOp().Set(_world(stage, info.placement))
    cartons = list(dict.fromkeys(row["carton"] for row in contents if row.get("carton")))
    if cartons:
        _stand_cartons(stage, prim, template, cartons)
    else:
        prim.GetReferences().AddInternalReference(template.GetPath())
    prim.CreateAttribute("warehouse:loadId", STRING).Set(load_id)
    prim.CreateAttribute("warehouse:port", STRING).Set(port_name)
    prim.CreateAttribute("warehouse:templateKind", STRING).Set(str(_attribute(template, "templateKind") or ""))
    prim.CreateAttribute("warehouse:contents", STRING).Set(json.dumps(contents, sort_keys=True))
    _no_collisions(prim)
    return path


def _stand_cartons(stage: Usd.Stage, prim: Usd.Prim, template: Usd.Prim, cartons: list[str]) -> None:
    """A batch: its cartons two by two at half the template's size, so all four stand on one tote's footprint and the vehicle's loaded
    radius stays as measured."""
    length, width, _ = _attribute(template, "sizeMeters")
    for k, carton in enumerate(cartons):
        part = UsdGeom.Xform.Define(stage, prim.GetPath().AppendChild(carton)).GetPrim()
        part.GetReferences().AddInternalReference(template.GetPath())
        at = Gf.Vec3d((k % 2 - 0.5) * length / 2, (k // 2 - 0.5) * width / 2, 0)
        UsdGeom.Xformable(part).AddTransformOp().Set(Gf.Matrix4d().SetScale(0.5) * Gf.Matrix4d().SetTranslate(at))


def _no_collisions(prim: Usd.Prim) -> None:
    """The templates copy the warehouse's own art, colliders included. A load rides on its vehicle by having its transform set, so a
    collider would shove that vehicle: switch them off on this copy (in the edit target; the scene's own boxes keep theirs)."""
    while instances := [p for p in Usd.PrimRange(prim) if p.IsInstance()]:  # nested ones appear as outer ones open
        with Sdf.ChangeBlock():
            for part in instances:
                part.SetInstanceable(False)  # an instance proxy cannot be edited
    colliders = [p for p in Usd.PrimRange(prim) if p.HasAPI(UsdPhysics.CollisionAPI)]
    with Sdf.ChangeBlock():
        for part in colliders:
            UsdPhysics.CollisionAPI(part).CreateCollisionEnabledAttr(False)


def _carriers(stage: Usd.Stage):
    for prim in stage.Traverse():
        load_id = _attribute(prim, "loadId")
        if load_id and not str(prim.GetPath()).startswith(FLEET):
            yield prim, load_id


def scene_loads(stage: Usd.Stage) -> dict[str, str | None]:
    """{load ID: port it was created at} for every load object in the scene."""
    return {load_id: _attribute(prim, "port") for prim, load_id in _carriers(stage)}


def duplicates(stage: Usd.Stage) -> list[str]:
    seen: dict[str, int] = {}
    for _, load_id in _carriers(stage):
        seen[load_id] = seen.get(load_id, 0) + 1
    return sorted(load_id for load_id, count in seen.items() if count > 1)


def occupants(stage: Usd.Stage, port_name: str, radius: float = NEAR_METRES) -> list[str]:
    """Load IDs whose object currently sits within `radius` metres of the port's placement (x, y)."""
    centre = _world(stage, port_info(stage, port_name).placement).ExtractTranslation()
    cache = UsdGeom.XformCache()
    found = []
    for prim, load_id in _carriers(stage):
        spot = cache.GetLocalToWorldTransform(prim).ExtractTranslation()
        if (spot[0] - centre[0]) ** 2 + (spot[1] - centre[1]) ** 2 <= radius ** 2 and load_id not in found:
            found.append(load_id)
    return sorted(found)
