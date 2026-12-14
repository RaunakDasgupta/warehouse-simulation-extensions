"""Moves a load's scene object with the vehicle that carries it and puts it on the placement marker when it is set down. The object is the
one `load_spawn` created at /World/Loads/<load ID> with one transform op, so the same prim (and load ID) travels the whole journey."""
from __future__ import annotations

import math

from pxr import Gf, Usd, UsdGeom

LOADS = "/World/Loads"


def load_prim(stage: Usd.Stage, load_id: str):
    prim = stage.GetPrimAtPath(f"{LOADS}/{load_id}")
    return prim if prim else None


def _op(prim):
    ops = UsdGeom.Xformable(prim).GetOrderedXformOps()
    return ops[-1] if ops and ops[-1].GetOpType() == UsdGeom.XformOp.TypeTransform else None


def position(stage: Usd.Stage, load_id: str):
    prim = load_prim(stage, load_id)
    return tuple(UsdGeom.XformCache().GetLocalToWorldTransform(prim).ExtractTranslation()) if prim else None


def near(stage: Usd.Stage, load_id: str, xy, radius: float) -> bool:
    spot = position(stage, load_id)
    return spot is not None and math.dist(spot[:2], xy) <= radius


def carry(stage: Usd.Stage, load_id: str, xy) -> bool:
    """Put the object at the vehicle's x, y (keeping its height and heading). False when the load has no object or an unexpected transform."""
    prim = load_prim(stage, load_id)
    op = _op(prim) if prim else None
    if op is None:
        return False
    matrix = Gf.Matrix4d(op.Get())
    matrix.SetTranslateOnly(Gf.Vec3d(float(xy[0]), float(xy[1]), matrix.ExtractTranslation()[2]))
    op.Set(matrix)
    return True


def remove(stage: Usd.Stage, load_id: str) -> None:
    """Take the object out of the scene: the load has left the warehouse."""
    stage.RemovePrim(f"{LOADS}/{load_id}")


def snap_to(stage: Usd.Stage, load_id: str, target_path: str) -> bool:
    """Set the object down exactly on `target_path` (a port's placement marker)."""
    prim, target = load_prim(stage, load_id), stage.GetPrimAtPath(target_path)
    op = _op(prim) if prim else None
    if op is None or not target:
        return False
    op.Set(UsdGeom.XformCache().GetLocalToWorldTransform(target))
    return True
