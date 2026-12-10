"""Loaded envelopes from the scene's real geometry (bounding boxes), per vehicle role.

Usage: python envelopes.py [--write-report FILE]

Reads `Final_Assembly.usd` (never writes it), measures each vehicle's extent about its own origin, adds the carried load, and
prints the radius `warehouse:loadedRadius` should hold. The load is assumed centred on the vehicle's forward axis at the
distance given in LOAD_OFFSET: a geometric estimate to review, not a live measurement. Nothing here sets a commissioning flag.
"""
import argparse
import json
import sys
from pathlib import Path

from pxr import Usd, UsdGeom

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "warehouse.fms" / "warehouse_fms"))
import commissioning  # noqa: E402

VEHICLES = {"AGV_01": ("pallet", "SkuPallet"), "AGV_02": ("pallet", "SkuPallet"), "AMR_01": ("carton", "OpenCarton"),
            "AMR_02": ("carton", "OpenCarton"), "AMR_03": ("trolley", "CarriedTrolley")}
# distance of the load centre ahead of the vehicle origin: forks carry the pallet beyond the chassis, AMRs carry on top
LOAD_OFFSET = {"pallet": 1.5, "carton": 0.0, "trolley": 0.0}
MARGIN = 0.1


def measure(stage_path):
    mask = Usd.StagePopulationMask(["/World/Fleet", "/World/Forklift_B01_PR_V_NVD_01", "/World/Nova_Carter"])
    stage = Usd.Stage.OpenMasked(str(stage_path), mask, Usd.Stage.LoadAll)
    cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default"], useExtentsHint=False)
    templates = stage.GetPrimAtPath("/World/Fleet/LoadTemplates")
    out = {}
    for name, (role, template) in VEHICLES.items():
        record = stage.GetPrimAtPath(f"/World/Fleet/Vehicles/{name}")
        robot = record if role == "pallet" else stage.GetPrimAtPath(f"/World/Fleet/Vehicles/{name}/Robot")
        if not robot or not robot.IsActive():
            out[name] = {"role": role, "error": "robot geometry is not loaded"}
            continue
        box = cache.ComputeUntransformedBound(robot).ComputeAlignedRange()
        size = templates.GetPrimAtPath(template).GetAttribute("warehouse:sizeMeters").Get()
        ahead = LOAD_OFFSET[role]
        load = commissioning.box_corners((ahead - size[0] / 2, -size[1] / 2), (ahead + size[0] / 2, size[1] / 2))
        vehicle = commissioning.box_corners(tuple(box.GetMin())[:2], tuple(box.GetMax())[:2])
        out[name] = {"role": role, "vehicleMin": [round(v, 3) for v in box.GetMin()[:2]], "vehicleMax": [round(v, 3) for v in box.GetMax()[:2]],
                     "load": template, "loadSize": list(size), "loadedRadius": commissioning.loaded_radius(vehicle, load, MARGIN)}
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--write-report")
    args = parser.parse_args()
    result = measure(ROOT / "warehouse.simulator" / "Final_Assembly.usd")
    for name, item in result.items():
        print(name, json.dumps(item))
    if args.write_report:
        Path(args.write_report).write_text(json.dumps(result, indent=2), encoding="utf-8")
