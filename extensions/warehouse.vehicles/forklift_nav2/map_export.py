"""Export and validate the commissioned occupancy map without launching Isaac."""

import argparse
import asyncio
from datetime import datetime
import json
import hashlib
import logging
import math
from pathlib import Path

from pxr import Usd
import yaml

if __package__:
    from .map_config import map_config_for_stage
    from .shared import load
else:
    from map_config import map_config_for_stage
    from shared import load

occupancy = load("occupancy")


def source_fingerprint(stage):
    layer = stage.GetRootLayer()
    if isinstance(layer.realPath, str) and Path(layer.realPath).is_file():
        with Path(layer.realPath).open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest(), layer.dirty
    return layer.ExportToString()


async def export_scene(scene, resolution=0.05):
    if not math.isfinite(resolution) or resolution <= 0:
        raise ValueError("Map resolution must be finite and positive")
    stage = Usd.Stage.Open(str(scene))
    if stage is None:
        raise ValueError(f"Cannot open the warehouse scene: {scene}")
    original = source_fingerprint(stage)
    robot_path, floor_path, landmarks, semantic_targets = map_config_for_stage(stage)

    class Context:
        def get_stage(self):
            return stage

        def get_stage_loading_status(self):
            return (0, 0, 0)

    class Timeline:
        def is_stopped(self):
            return True

        def stop(self):
            pass

    async def next_update():
        await asyncio.sleep(0)

    def progress(message, value):
        print(f"MAP_PROGRESS {value:.2f} {message}", flush=True)

    references = occupancy.SceneReferenceRepairs(stage)
    try:
        output = occupancy.MAP_DIRECTORY / datetime.now().strftime("map-%Y%m%d-%H%M%S-%f")
        directory = await occupancy.generate_map(
            Context(), Timeline(), next_update, output, robot_path, floor_path, landmarks,
            resolution=resolution, scene_repairs=references.records,
            semantic_targets=semantic_targets, progress=progress,
        )
        validation = occupancy.MapPreparation(
            stage, robot_path, floor_path, landmarks, resolution=resolution,
        )
        try:
            validation.prepare_geometry()
            _, metadata, restored = occupancy.find_existing_map(
                stage, [directory], robot_path, floor_path, landmarks,
            )
        finally:
            validation.close()
        if restored != directory:
            raise ValueError("Map validation restored a different export")
        config = yaml.safe_load((directory / "map.yaml").read_text(encoding="ascii"))
        expected = {
            "image": "map.png", "mode": "trinary", "resolution": metadata["resolution_m"],
            "origin": [*metadata["origin_m"], 0.0], "negate": 0,
            "occupied_thresh": 0.65, "free_thresh": 0.196,
        }
        if config != expected:
            raise ValueError("Nav2 map YAML does not match the exported occupancy metadata")
        regions = metadata["semantic_obstacles"]["regions"]
        for region in regions:
            occupancy.load_obstacle_masks(directory, region["prim"])
        print("MAP_VALIDATED", json.dumps({
            "directory": str(directory), "resolution_m": metadata["resolution_m"],
            "size_cells": metadata["size_cells"], "occupied_cells": metadata["occupied_cells"],
            "free_cells": metadata["free_cells"], "unknown_cells": metadata["unknown_cells"],
            "semantic_regions": len(regions),
        }), flush=True)
        return directory
    finally:
        references.close()
        if source_fingerprint(stage) != original:
            raise RuntimeError("Map generation changed the source USD root layer")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scene", type=Path,
                        default=Path(__file__).resolve().parents[1] / "scenes" / "Final_Assembly.usd")
    parser.add_argument("--resolution", type=float, default=0.05)
    args = parser.parse_args()
    try:
        directory = asyncio.run(export_scene(args.scene, args.resolution))
    except (OSError, ValueError, RuntimeError):
        logging.exception("Map export failed; no map was confirmed for navigation")
        return 1
    print("MAP_COMPLETE", directory, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
