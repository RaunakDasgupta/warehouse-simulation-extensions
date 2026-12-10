"""Create a standalone geometry/physics assembly for single-file map generation."""

import argparse
from contextlib import contextmanager
import logging
from pathlib import Path
import tempfile

from pxr import Sdf, Usd, UsdGeom

if __package__:
    from .map_config import FLOOR_PRIM, FORKLIFT_PRIM, LANDMARKS
    from .shared import load
else:
    from map_config import FLOOR_PRIM, FORKLIFT_PRIM, LANDMARKS
    from shared import load

occupancy = load("occupancy")


def external_layers(layer):
    assets = set(layer.subLayerPaths)

    def inspect(path):
        prim = layer.GetPrimAtPath(path)
        if prim is not None:
            for arcs in (prim.referenceList, prim.payloadList):
                assets.update(arc.assetPath for arc in arcs.GetAppliedItems() if arc.assetPath)

    layer.Traverse("/", inspect)
    return assets


@contextmanager
def _prepare_mapping_scene(stage):
    references = occupancy.SceneReferenceRepairs(stage)
    geometry = None
    try:
        geometry = occupancy.MapPreparation(
            stage, FORKLIFT_PRIM, FLOOR_PRIM, LANDMARKS,
        ).prepare_geometry()
        floor = stage.GetPrimAtPath(FLOOR_PRIM)
        occupancy.floor_h2_waypoint(stage, floor)
        with Usd.EditContext(stage, geometry.layer):
            floor.SetCustomDataByKey("warehouseForklift:h2Blueprint", occupancy.H2_BLUEPRINT)
            cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"])
            for zone in ("z02", "z03"):
                for component in geometry._approach_bounds(stage.GetPrimAtPath(LANDMARKS[zone]), cache):
                    stage.GetPrimAtPath(component["prim"]).SetCustomDataByKey("warehouseForklift:mapComponent", True)
        yield
    finally:
        if geometry is not None:
            geometry.close()
        references.close()


def export_scene(scene, output):
    scene, output = Path(scene).resolve(), Path(output).resolve()
    if scene == output:
        raise ValueError("Standalone export must not replace the source assembly")
    if output.exists():
        raise FileExistsError(f"Standalone destination already exists: {output}")
    stage = Usd.Stage.Open(str(scene))
    if stage is None:
        raise ValueError(f"Cannot open the warehouse scene: {scene}")
    original = stage.GetRootLayer().ExportToString()
    with _prepare_mapping_scene(stage):
        signature = occupancy.geometry_signature(stage, FORKLIFT_PRIM)
        flattened = stage.Flatten()
        if external_layers(flattened):
            raise ValueError("Flattened assembly still references external USD layers")
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".standalone-", dir=output.parent) as temporary:
            candidate = Path(temporary) / output.name
            if not flattened.Export(str(candidate)):
                raise RuntimeError("Standalone assembly export failed")
            layer = Sdf.Layer.OpenAsAnonymous(str(candidate))
            standalone = Usd.Stage.Open(layer)
            if occupancy.geometry_signature(standalone, FORKLIFT_PRIM) != signature:
                raise ValueError("Standalone export changed the mapped geometry")
            if stage.GetRootLayer().ExportToString() != original:
                raise RuntimeError("Standalone export changed the source assembly")
            candidate.rename(output)
    if stage.GetRootLayer().ExportToString() != original:
        raise RuntimeError("Standalone export changed the source assembly")
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scene", required=True, type=Path)
    parser.add_argument("--output", type=Path,
                        default=Path(__file__).resolve().parents[1] / "scenes" / "Final_Assembly.usd")
    args = parser.parse_args()
    try:
        result = export_scene(args.scene, args.output)
    except (OSError, ValueError, RuntimeError):
        logging.exception("Standalone scene export failed")
        return 1
    print("STANDALONE_SCENE_COMPLETE", result, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
