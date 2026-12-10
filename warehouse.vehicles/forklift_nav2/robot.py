"""Robot discovery without imposing a wheel rig on an existing asset."""

import re


def resolve_forklift(stage, path=None):
    from pxr import Sdf, UsdGeom, UsdPhysics

    if stage is None:
        raise ValueError("Open a scene containing a forklift first")
    if path is not None:
        if not Sdf.Path.IsValidPathString(path):
            raise ValueError("WAREHOUSE_FORKLIFT_PRIM must be an absolute prim path")
        selected = Sdf.Path(path)
        if not selected.IsAbsolutePath() or not selected.IsPrimPath():
            raise ValueError("WAREHOUSE_FORKLIFT_PRIM must be an absolute prim path")
        prim = stage.GetPrimAtPath(selected)
        if not prim or not prim.IsActive() or not prim.IsLoaded() or not prim.IsA(UsdGeom.Xformable):
            raise ValueError(f"Forklift prim is missing, inactive, unloaded or not transformable: {path}")
        return str(selected)
    named, articulated, tagged = [], [], []
    for prim in stage.Traverse():
        if not prim.IsLoaded():
            continue
        if prim.HasAPI(UsdPhysics.ArticulationRootAPI):
            articulated.append(prim.GetPath())
        if prim.IsA(UsdGeom.Xformable) and "forklift" in prim.GetName().lower():
            named.append(prim.GetPath())
            if prim.GetCustomDataByKey("warehouse:physicsRig") == 1:
                tagged.append(prim.GetPath())
    rigged = []
    for root in articulated:
        ancestors = [path for path in named if root.HasPrefix(path)]
        if ancestors:
            rigged.append(max(ancestors, key=lambda path: path.pathElementCount))
    candidates = tagged or rigged or [
        path for path in named if not any(path != parent and path.HasPrefix(parent) for parent in named)
    ]
    if len(candidates) != 1:
        raise ValueError("Select exactly one forklift using WAREHOUSE_FORKLIFT_PRIM; "
                         f"found {len(candidates)} candidate roots")
    return str(candidates[0])


def ros_namespace(value):
    if value == "/":
        return ""
    if not re.fullmatch(r"/?[A-Za-z_][A-Za-z_0-9]*(/[A-Za-z_][A-Za-z_0-9]*)*", value):
        raise ValueError("FORKLIFT_NAV2_NAMESPACE must be a valid ROS namespace")
    return "/" + value.lstrip("/")
