"""The floor plan behind the fleet RViz view (config/fleet_rviz.py): the scene's equipment, the Version 8 areas on it, the load points and the
Nav2 map, read in Kit and handed over as one JSON file, because the ROS side has no USD."""
import base64
import json
from pathlib import Path
import tempfile

from pxr import Usd, UsdGeom

from .baseline import FILE

SITE = FILE.with_name("site_v8.json")
_LANES = "/World/Inbound_outboundarea_final"
# area -> (kind, the equipment that stands there). Its outline is measured, because the scene is up to 10.5 m off the deck's plan;
# an area of open floor (None) is where the deck draws it. Areas the scene does not have (Z05, Z08, Z09, ...) are left out.
AREAS = {"Z01": ("dock", f"{_LANES}/InBound_Area"), "Z02": ("storage", "/World/ASRS_scene"), "Z03": ("work", "/World/Sortingconveyor_subassembly"),
         "Z06": ("work", "/World/Decanting_Station"), "Z07": ("storage", "/World/AutoStore_SubAssembly"),
         "Z10": ("storage", "/World/Stingray_Assembly_01"), "Z13": ("dock", f"{_LANES}/OutBound_Area"), "Z14": ("dock", None),
         "Z15": ("charging", None), "Z16": ("charging", None), "Z17": ("charging", None), "Z18": ("storage", "/World/Stingray_Assembly"),
         "H1": ("holding", None), "H2": ("holding", None)}
OCCUPIED, FREE = 55, 0  # RViz draws 100 as black: a rack is mid grey here, so that the areas and robots on it stay readable


def areas(stage):
    """[{id, name, kind, rect: (x0, y0, x1, y1) in the scene}]"""
    register = json.loads(SITE.read_text(encoding="utf-8"))
    (dx, dy), turned = register["frame"]["offset"], register["frame"]["rotationDeg"]
    if turned != -90:
        raise ValueError(f"site_v8.json: the fleet view expects a frame turned by -90 degrees, not {turned}")
    boxes = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_, UsdGeom.Tokens.render], useExtentsHint=True)
    found = []
    for zone in register["zones"]:
        kind, path = AREAS.get(zone["id"], (None, None))
        if kind is None:
            continue
        x, y, width, depth = zone["footprint"]
        rect = [y + dx, -(x + width) + dy, y + depth + dx, -x + dy]  # the deck's plan turned by -90 degrees
        box = boxes.ComputeWorldBound(prim).ComputeAlignedRange() if path and (prim := stage.GetPrimAtPath(path)) else None
        if box is not None and not box.IsEmpty():
            rect = [*box.GetMin()[:2], *box.GetMax()[:2]]
        found.append({"id": zone["id"], "name": zone["name"], "kind": kind, "rect": [round(v, 2) for v in rect]})
    return found


def ports(stage):
    """[{name, x, y}] of the points where loads are picked up and set down."""
    group, places = stage.GetPrimAtPath("/World/Fleet/Ports"), UsdGeom.XformCache()
    return [{"name": prim.GetName(), "x": round(at[0], 2), "y": round(at[1], 2)} for prim in (group.GetChildren() if group else ())
            for at in [places.GetLocalToWorldTransform(prim).ExtractTranslation()]]


def grid(yaml_path):
    """The map as an OccupancyGrid's fields, rows from the lowest y up."""
    import numpy as np
    import yaml
    from PIL import Image

    source = Path(yaml_path)
    meta = yaml.safe_load(source.read_text(encoding="utf-8"))
    pixels = np.array(Image.open(source.parent / meta["image"]).convert("L"))
    if meta.get("negate"):
        pixels = 255 - pixels
    cells = np.where(pixels < 100, OCCUPIED, FREE).astype(np.int8)[::-1]
    return {"resolution": float(meta["resolution"]), "origin": [float(v) for v in meta["origin"][:2]], "width": cells.shape[1],
            "height": cells.shape[0], "data": base64.b64encode(cells.tobytes()).decode("ascii")}


def write_status(status, folder=None):
    """What the FMS says about the fleet now ({line, fine, vehicles: {id: text}}), for the same view; written beside the floor plan."""
    path = Path(folder or Path(tempfile.gettempdir()) / "warehouse_fleet_maps") / "fleet_status.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(status), encoding="utf-8")
    return str(path)


def write_plan(stage, map_yaml, folder=None):
    """Write the floor plan to the temp folder (a file inside an extension makes Kit reload it) and return its path."""
    target = Path(folder or Path(tempfile.gettempdir()) / "warehouse_fleet_maps")
    target.mkdir(parents=True, exist_ok=True)
    path = target / "fleet_view.json"
    path.write_text(json.dumps({"areas": areas(stage), "ports": ports(stage), "map": grid(map_yaml)}), encoding="utf-8")
    return str(path)
