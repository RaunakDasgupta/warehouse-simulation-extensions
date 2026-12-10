"""Height-aware static occupancy from the scene's original mesh geometry."""

import hashlib
import json
import logging
import math
import re
import time
from collections import deque
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from pxr import Gf, Sdf, Usd, UsdGeom, UsdPhysics, UsdShade

SEMANTIC_RESOLUTION = 0.01
SEMANTIC_MARGIN = 6.0
MAP_DIRECTORY = Path(__file__).resolve().parents[2] / "maps"
_APPROVED_ASSET_ALIASES = {
    "autostore_totebox_1.usd": "AutoStore_Totebox.usd",
    "grill_1.usd": "Grill.usd",
}
H2_BLUEPRINT = {"version": 1, "width": 612, "height": 372, "marker_x": 137.5, "marker_y": 145.5}


class MapGrid:
    """ROS grid in world XY; image rows are flipped only at export."""

    def __init__(self, lower, upper, resolution):
        if not math.isfinite(resolution) or resolution <= 0:
            raise ValueError("Map resolution must be finite and positive")
        if not all(math.isfinite(v) for v in (*lower, *upper)):
            raise ValueError("Map bounds must be finite")
        self.resolution = float(resolution)
        self.origin = tuple(float(v) for v in lower)
        width, height = (math.ceil((b - a) / resolution) for a, b in zip(lower, upper))
        if width <= 0 or height <= 0 or width * height > 20_000_000:
            raise ValueError("Map bounds must contain 1 to 20 million cells; increase resolution for larger scenes")
        self.data = np.full((height, width), 205, dtype=np.uint8)
        self.semantic_regions = None

    def mark(self, points, value):
        for offset in range(0, len(points), 65536):
            chunk = np.asarray(points[offset:offset + 65536], dtype=np.float64)
            if chunk.ndim != 2 or chunk.shape[1] != 3 or not np.isfinite(chunk).all():
                raise ValueError("Native generator returned invalid world positions")
            indices = np.floor((chunk[:, :2] - self.origin) / self.resolution + 1e-7).astype(np.int64)
            x, y = indices[:, 0], indices[:, 1]
            if ((x < 0) | (y < 0) | (x >= self.data.shape[1]) | (y >= self.data.shape[0])).any():
                raise ValueError("Native occupancy positions fall outside the exported map bounds")
            self.data[y, x] = value

    def value_at(self, position):
        if not all(math.isfinite(v) for v in position[:2]):
            raise ValueError("Map position must be finite")
        x, y = (math.floor((v - a) / self.resolution) for v, a in zip(position[:2], self.origin))
        if not (0 <= y < self.data.shape[0] and 0 <= x < self.data.shape[1]):
            raise ValueError("Position lies outside the occupancy map")
        return int(self.data[y, x])

    def validate(self, seed):
        if not (self.data == 255).any():
            raise ValueError("No free cells generated; check collision geometry and mapping height")
        if not (self.data == 0).any():
            raise ValueError("No occupied cells generated; refusing an obstacle-free map")
        if self.value_at(seed) != 255:
            raise ValueError("Forklift starting position is not free in the generated map")

    def save(self, directory, metadata):
        directory = Path(directory)
        # A unique export prevents a failed generation from leaving a stale map looking current.
        directory.mkdir(parents=True, exist_ok=False)
        Image.fromarray(np.flipud(self.data)).save(directory / "map.png")
        (directory / "map.yaml").write_text(
            f"image: map.png\nmode: trinary\nresolution: {self.resolution}\n"
            f"origin: [{self.origin[0]}, {self.origin[1]}, 0.0]\n"
            "negate: 0\noccupied_thresh: 0.65\nfree_thresh: 0.196\n",
            encoding="ascii",
        )
        metadata = dict(metadata, origin_m=list(self.origin), resolution_m=self.resolution,
                        size_cells=[self.data.shape[1], self.data.shape[0]],
                        occupied_cells=int((self.data == 0).sum()),
                        free_cells=int((self.data == 255).sum()),
                        unknown_cells=int((self.data == 205).sum()))
        if self.semantic_regions is not None:
            regions = []
            for index, region in enumerate(self.semantic_regions):
                entry = {key: value for key, value in region.items() if key not in ("target", "other")}
                for kind in ("target", "other"):
                    filename = f"semantic-{index:03d}-{kind}.png"
                    path = directory / filename
                    Image.fromarray(np.flipud(region[kind])).save(path)
                    entry[kind] = {"file": filename, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
                regions.append(entry)
            metadata["semantic_obstacles"] = {
                "version": 1, "map_sha256": hashlib.sha256((directory / "map.png").read_bytes()).hexdigest(),
                "regions_sha256": hashlib.sha256(json.dumps(
                    regions, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest(),
                "regions": regions,
            }
        (directory / "scene.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
        return directory

    @classmethod
    def load(cls, directory):
        directory = Path(directory)
        metadata = json.loads((directory / "scene.json").read_text(encoding="utf-8"))
        origin = metadata["origin_m"]
        resolution = metadata["resolution_m"]
        size = metadata["size_cells"]
        with Image.open(directory / "map.png") as image:
            if image.mode != "L" or list(image.size) != size:
                raise ValueError("Occupancy image does not match its generation metadata")
            data = np.flipud(np.asarray(image)).copy()
        if not np.isin(data, [0, 205, 255]).all():
            raise ValueError("Occupancy image contains unsupported cell states")
        grid = cls(origin, [a + n * resolution for a, n in zip(origin, size)], resolution)
        grid.data = data
        return grid, metadata


def load_obstacle_masks(directory, target):
    """Load target and non-target/unknown occupancy for a specific local map."""
    directory = Path(directory)
    _, metadata = MapGrid.load(directory)
    semantic = metadata.get("semantic_obstacles")
    if not isinstance(semantic, dict) or semantic.get("version") != 1:
        raise ValueError("Map has no supported semantic obstacles; regenerate it")
    if hashlib.sha256((directory / "map.png").read_bytes()).hexdigest() != semantic.get("map_sha256"):
        raise ValueError("Semantic map does not match the occupancy image")
    regions = semantic.get("regions")
    if not isinstance(regions, list):
        raise ValueError("Invalid semantic obstacle metadata")
    digest = hashlib.sha256(json.dumps(regions, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    if digest != semantic.get("regions_sha256"):
        raise ValueError("Semantic obstacle metadata checksum mismatch")
    matches = [region for region in regions if isinstance(region, dict) and region.get("prim") == target]
    if len(matches) != 1:
        raise ValueError(f"Semantic map has no unique target: {target}")
    region = matches[0]
    origin, size, resolution = region.get("origin_m"), region.get("size_cells"), region.get("resolution_m")
    if (not isinstance(origin, list) or len(origin) != 2 or
            not all(isinstance(value, (int, float)) and math.isfinite(value) for value in origin) or
            not isinstance(size, list) or len(size) != 2 or
            not all(type(value) is int and value > 0 for value in size) or size[0] * size[1] > 20_000_000 or
            not isinstance(resolution, (int, float)) or not math.isfinite(resolution) or resolution <= 0):
        raise ValueError("Invalid semantic map geometry")
    masks = []
    for kind in ("target", "other"):
        entry = region.get(kind)
        if not isinstance(entry, dict) or not isinstance(entry.get("file"), str):
            raise ValueError("Invalid semantic obstacle file metadata")
        filename = entry["file"]
        if not re.fullmatch(rf"semantic-\d+-{kind}\.png", filename):
            raise ValueError("Invalid semantic obstacle filename")
        try:
            path = directory / filename
            if hashlib.sha256(path.read_bytes()).hexdigest() != entry.get("sha256"):
                raise ValueError("Semantic obstacle image checksum mismatch")
            with Image.open(path) as image:
                if image.mode != "L" or list(image.size) != size:
                    raise ValueError("Semantic obstacle image dimensions do not match")
                data = np.flipud(np.asarray(image)).copy()
        except OSError as error:
            raise ValueError(f"Cannot read semantic obstacle image: {filename}") from error
        if not np.isin(data, [0, 255]).all():
            raise ValueError("Semantic obstacle image contains unsupported values")
        masks.append(data == 255)
    if not masks[0].any():
        raise ValueError(f"Semantic target has no mapped geometry: {target}")
    upper = [value + (count - 0.5) * resolution for value, count in zip(origin, size)]
    grid = MapGrid(origin, upper, resolution)
    grid.data = np.where(masks[0] | masks[1], 0, 255).astype(np.uint8)
    return grid, masks[0], masks[1]


def geometry_signature(stage, robot_path):
    digest = hashlib.sha256()
    digest.update(repr((UsdGeom.GetStageMetersPerUnit(stage), str(UsdGeom.GetStageUpAxis(stage)))).encode())
    transforms = UsdGeom.XformCache()
    values = {}
    robot = Sdf.Path(robot_path)
    attributes = ("points", "faceVertexCounts", "faceVertexIndices", "holeIndices", "subdivisionScheme",
                  "size", "radius", "height", "axis", "widths", "curveVertexCounts", "basis", "type", "wrap")
    prims = sorted((p for p in Usd.PrimRange(stage.GetPseudoRoot(), Usd.TraverseInstanceProxies())
                    if p.IsA(UsdGeom.Gprim) and not p.GetPath().HasPrefix(robot)
                    and not p.GetPath().HasPrefix(Sdf.Path("/Render"))), key=lambda p: str(p.GetPath()))
    for prim in prims:
        if UsdGeom.Imageable(prim).ComputeVisibility() == "invisible":
            continue
        digest.update(json.dumps((str(prim.GetPath()), prim.GetTypeName())).encode())
        digest.update(np.asarray(transforms.GetLocalToWorldTransform(prim), dtype=np.float64).tobytes())
        for name in attributes:
            attr = prim.GetAttribute(name)
            if not attr:
                continue
            key = (prim.GetTypeName(), name, tuple((s.layer.identifier, str(s.path)) for s in attr.GetPropertyStack()))
            if key not in values:
                value = attr.Get()
                if value is None or isinstance(value, str):
                    encoded = repr(value).encode()
                else:
                    array = np.asarray(value)
                    encoded = repr((array.dtype.str, array.shape)).encode() + array.tobytes()
                values[key] = hashlib.sha256(encoded).digest()
            digest.update(name.encode() + values[key])
    return digest.hexdigest()


def _validate_saved_scene(stage, grid, metadata, robot_path, floor_path, landmarks):
    source = stage.GetRootLayer().realPath or stage.GetRootLayer().identifier
    if metadata.get("scene") != source:
        raise ValueError("Saved map belongs to a different USD scene")
    if not str(metadata.get("method", "")).startswith("Original USD polygon"):
        raise ValueError("Saved map uses the inaccurate legacy native producer")
    units = UsdGeom.GetStageMetersPerUnit(stage)
    if (metadata.get("stage_meters_per_unit") != units or UsdGeom.GetStageUpAxis(stage) != "Z"
            or metadata.get("forklift_prim") != robot_path or metadata.get("floor_prim") != floor_path):
        raise ValueError("Saved map scene units or configured prims do not match")
    robot = _transformable(stage, robot_path)
    floor = _transformable(stage, floor_path)
    cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"])
    robot_bounds = cache.ComputeWorldBound(robot).ComputeAlignedRange()
    if robot_bounds.IsEmpty() or robot_bounds.GetMax()[2] * units > metadata["height_band_m"][1] + 1e-5:
        raise ValueError("Current forklift height exceeds the saved map's obstacle height band")
    bounds = cache.ComputeWorldBound(floor).ComputeAlignedRange()
    lower, upper = np.asarray(bounds.GetMin())[:2] * units, np.asarray(bounds.GetMax())[:2] * units
    mapped_upper = np.asarray(grid.origin) + np.asarray(grid.data.shape[::-1]) * grid.resolution
    if (bounds.IsEmpty() or not np.allclose(grid.origin, lower, rtol=0, atol=1e-5)
            or (mapped_upper < upper - 1e-5).any()
            or (mapped_upper - upper > grid.resolution + 1e-5).any()):
        raise ValueError("Saved map floor extent no longer matches the scene")
    for name, path in landmarks.items():
        station = metadata["landmarks"][name]
        prim = _transformable(stage, path)
        if station.get("prim") != path:
            raise ValueError(f"Saved {name.upper()} prim does not match configuration")
        if "waypoint_m" in station:
            point = (floor_h2_waypoint(stage, floor) if path == floor_path else
                     np.asarray(UsdGeom.XformCache().GetLocalToWorldTransform(prim).ExtractTranslation())[:2] * units)
            if not np.allclose(point, station["waypoint_m"], rtol=0, atol=1e-5):
                raise ValueError(f"Saved {name.upper()} waypoint changed")
        else:
            for target in (station, *station.get("approach_bounds", [])):
                component = _transformable(stage, target["prim"])
                bounds = cache.ComputeWorldBound(component).ComputeAlignedRange()
                if (bounds.IsEmpty()
                        or not np.allclose(np.asarray(bounds.GetMin()) * units, target["bounds_min_m"], rtol=0, atol=1e-5)
                        or not np.allclose(np.asarray(bounds.GetMax()) * units, target["bounds_max_m"], rtol=0, atol=1e-5)):
                    raise ValueError(f"Saved {name.upper()} geometry bounds changed")
    seed = UsdGeom.XformCache().GetLocalToWorldTransform(robot).ExtractTranslation()
    grid.validate(tuple(float(v) * units for v in seed[:2]))


def find_existing_map(stage, directories, robot_path, floor_path, landmarks):
    candidates = set()
    for root in directories:
        root = Path(root)
        candidates.update(path.parent for path in root.glob("map-*/scene.json"))
        if (root / "scene.json").is_file():
            candidates.add(root)
    signature = None
    legacy_baselines = []
    for directory in candidates:
        baseline = directory / "geometry.sha256"
        if baseline.is_file():
            try:
                metadata = json.loads((directory / "scene.json").read_text(encoding="utf-8"))
                source = stage.GetRootLayer().realPath or stage.GetRootLayer().identifier
                if metadata.get("scene") == source:
                    legacy_baselines.append(baseline.read_text(encoding="ascii").strip())
            except (OSError, ValueError) as error:
                logging.getLogger(__name__).warning("Cannot read saved geometry baseline %s: %s", baseline, error)
    for directory in sorted(candidates, key=lambda p: p.name, reverse=True):
        try:
            grid, metadata = MapGrid.load(directory)
            _validate_saved_scene(stage, grid, metadata, robot_path, floor_path, landmarks)
            if signature is None:
                signature = geometry_signature(stage, robot_path)
            baseline = directory / "geometry.sha256"
            saved = metadata.get("geometry_signature")
            if saved is None and baseline.is_file():
                saved = baseline.read_text(encoding="ascii").strip()
            if saved is not None and saved != signature:
                raise ValueError("Static obstacle geometry changed since this map was saved")
            if saved is None:
                if any(previous != signature for previous in legacy_baselines):
                    raise ValueError("Scene changed since a legacy map was first reused; regenerate before moving")
                logging.getLogger(__name__).warning(
                    "Reusing legacy direct map %s: source and landmark bounds match, but it predates geometry "
                    "fingerprints. Recording the current baseline; regenerate if other obstacles previously changed.",
                    directory,
                )
                baseline.write_text(signature, encoding="ascii")
            return grid, dict(metadata, geometry_signature=signature), directory
        except (OSError, ValueError, KeyError, TypeError) as error:
            logging.getLogger(__name__).warning("Cannot reuse occupancy map %s: %s", directory, error)
    raise ValueError("Generate an occupancy map: no compatible saved map was found for this scene")


def _transformable(stage, path):
    if not path or not Sdf.Path.IsValidPathString(path)[0]:
        raise ValueError(f"Invalid scene prim path: {path}")
    prim = stage.GetPrimAtPath(path)
    if not prim or not prim.IsActive() or not UsdGeom.Xformable(prim):
        raise ValueError(f"Select an existing, active transformable prim: {path}")
    return prim


def floor_h2_waypoint(stage, floor):
    meshes = [p for p in Usd.PrimRange(floor) if p.IsA(UsdGeom.Mesh)]
    if len(meshes) != 1:
        raise ValueError("H2 needs the supplied floor plane, or an explicit WAREHOUSE_H2_PRIM")
    prim = meshes[0]
    mesh = UsdGeom.Mesh(prim)
    points = mesh.GetPointsAttr().Get()
    indices = mesh.GetFaceVertexIndicesAttr().Get()
    uv = UsdGeom.PrimvarsAPI(prim).GetPrimvar("st")
    if (points is None or len(points) != 4 or list(indices or []) != [0, 1, 3, 2]
            or not uv or uv.GetInterpolation() != "faceVarying"
            or list(uv.ComputeFlattened()) != [Gf.Vec2f(0, 0), Gf.Vec2f(1, 0),
                                               Gf.Vec2f(1, 1), Gf.Vec2f(0, 1)]):
        raise ValueError("Floor UV layout changed; provide an explicit WAREHOUSE_H2_PRIM")
    material, _ = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()
    source = material.GetSurfaceOutput("mdl").GetConnectedSource() if material else None
    shader = UsdShade.Shader(source[0].GetPrim()) if source else UsdShade.Shader()
    texture = shader.GetInput("diffuse_texture").Get() if shader else None
    if not texture or Path(texture.path).name != "Ref2.png":
        raise ValueError("H2 floor blueprint is not Ref2.png; provide WAREHOUSE_H2_PRIM")
    for name, expected in (
        ("project_uvw", False), ("texture_scale", Gf.Vec2f(1)),
        ("texture_translate", Gf.Vec2f(0)), ("texture_rotate", 0),
    ):
        value = shader.GetInput(name).Get()
        if value is not None and value != expected:
            raise ValueError("Floor texture UV transform changed; provide WAREHOUSE_H2_PRIM")
    blueprint = floor.GetCustomDataByKey("warehouseForklift:h2Blueprint")
    if blueprint is not None:
        if blueprint != H2_BLUEPRINT:
            raise ValueError("Embedded H2 blueprint metadata changed; recommission the floor marker")
    else:
        asset = texture.resolvedPath or str(Path(stage.GetRootLayer().realPath).parent / texture.path)
        with Image.open(asset) as image:
            if image.size != (612, 372):
                raise ValueError("H2 floor blueprint size changed; provide WAREHOUSE_H2_PRIM")
    # Red H2 marker center in the supplied blueprint, converted through the actual floor UVs.
    u, v = 137.5 / 612, 1 - 145.5 / 372
    local = Gf.Vec3d(points[0]) + u * (Gf.Vec3d(points[1]) - Gf.Vec3d(points[0]))
    local += v * (Gf.Vec3d(points[2]) - Gf.Vec3d(points[0]))
    world = UsdGeom.XformCache().GetLocalToWorldTransform(prim).Transform(local)
    units = UsdGeom.GetStageMetersPerUnit(stage)
    return [float(world[0]) * units, float(world[1]) * units]


class SceneReferenceRepairs:
    """Keep approved replacements visible for both mapping and movement."""

    def __init__(self, stage):
        self.stage = stage
        self.records = []
        self.layer = Sdf.Layer.CreateAnonymous("forklift-approved-scene-repairs.usda")
        stage.GetSessionLayer().subLayerPaths.insert(0, self.layer.identifier)
        try:
            with Usd.EditContext(stage, self.layer):
                for prim in list(stage.TraverseAll()):
                    if not prim.IsActive():
                        continue
                    for error in prim.GetPrimIndex().localErrors:
                        if _verified_guard_replacement(prim, error):
                            continue
                        match = re.match(r"Unresolved reference prim path @([^@]+)@<([^>]+)>", str(error))
                        if not match:
                            continue
                        source, target = match.groups()
                        guard = (Path(source).name == "Stingray_Assembly.usd"
                                 and target == "/World/Fence/WireMachineGuard_A02_01")
                        truck = (Path(source).name == "Final_Assembly.usd"
                                 and target == "/World/Inbound_outboundarea_final/Truck/truck")
                        if not (guard or truck):
                            continue
                        references = prim.GetMetadata("references")
                        items = references.GetAppliedItems() if references else []
                        if len(items) != 1 or str(items[0].primPath) != target:
                            raise ValueError(f"Cannot safely replace this composed reference: {prim.GetPath()}")
                        if guard:
                            self._replace_guard(prim, items[0])
                        else:
                            self._relocate_truck(prim, items[0], source)
                        break
            if not self.records:
                self.close()
        except Exception:
            self.close()
            raise

    def _replace_guard(self, prim, reference):
        root = Path(self.stage.GetRootLayer().realPath).parent
        candidates = (
            root / "CommonAssets" / "Collected_Grill_small" / "Grill_small.usd",
            root / "SubUSDs" / "Grill_small.usd",
        )
        asset = next((path for path in candidates if path.is_file()), None)
        if asset is None:
            raise ValueError(f"Approved replacement asset is missing: {', '.join(map(str, candidates))}")
        source = Usd.Stage.Open(str(asset))
        if source is None or not source.GetDefaultPrim():
            raise ValueError(f"Approved replacement needs a valid default prim: {asset}")
        bounds = UsdGeom.BBoxCache(
            Usd.TimeCode.Default(), [UsdGeom.Tokens.default_, UsdGeom.Tokens.render]
        ).ComputeWorldBound(source.GetDefaultPrim()).ComputeAlignedRange()
        if bounds.IsEmpty():
            raise ValueError(f"Approved replacement has no loaded geometry: {asset}")
        child_path = prim.GetPath().AppendChild("ReplacementGeometry")
        if self.stage.GetPrimAtPath(child_path):
            raise ValueError(f"Replacement geometry path is already in use: {child_path}")
        prim.SetMetadata("references", Sdf.ReferenceListOp.CreateExplicit([]))
        prim.SetInstanceable(False)
        if prim.IsInstance() or prim.GetMetadata("references").GetAppliedItems():
            raise ValueError(f"A stronger USD opinion prevents guard replacement: {prim.GetPath()}")
        # Nest the asset to preserve its scale=100 instead of overwriting it
        # with the guard's authored scale and centimeter conversion.
        child = self.stage.DefinePrim(child_path, "Xform")
        child.GetReferences().AddReference(str(asset), source.GetDefaultPrim().GetPath(), reference.layerOffset)
        actual = UsdGeom.BBoxCache(
            Usd.TimeCode.Default(), [UsdGeom.Tokens.default_, UsdGeom.Tokens.render]
        ).ComputeWorldBound(child).ComputeAlignedRange()
        if actual.IsEmpty():
            raise ValueError(f"Approved guard replacement did not compose: {child_path}")
        self.records.append({
            "kind": "approved_guard_replacement", "prim": str(prim.GetPath()),
            "old_target": str(reference.primPath), "asset": str(asset),
            "geometry_prim": str(child_path),
        })
        prim.SetCustomDataByKey("warehouseForklift:guardReplacement", self.records[-1])

    def _relocate_truck(self, prim, reference, source):
        target = Sdf.Path("/World/Inbound_outboundarea_final/InBound_Area/truck")
        layer = Sdf.Layer.FindOrOpen(source)
        if layer is None or not layer.GetPrimAtPath(target):
            raise ValueError("The verified relocated truck source is missing; refusing to omit truck geometry")
        prim.SetMetadata("references", Sdf.ReferenceListOp.CreateExplicit([
            Sdf.Reference(source, target, reference.layerOffset, reference.customData),
        ]))
        if prim.GetPrimIndex().localErrors:
            raise ValueError(f"Relocated truck reference did not compose: {prim.GetPath()}")
        self.records.append({
            "kind": "relocated_truck_reference", "prim": str(prim.GetPath()),
            "old_target": str(reference.primPath), "new_target": str(target), "asset": source,
        })

    def close(self):
        if self.layer is not None:
            paths = self.stage.GetSessionLayer().subLayerPaths
            if self.layer.identifier in paths:
                paths.remove(self.layer.identifier)
            self.layer = None


def _verified_guard_replacement(prim, error):
    match = re.match(r"Unresolved reference prim path @([^@]+)@<([^>]+)>", str(error))
    if not match or Path(match[1]).name != "Stingray_Assembly.usd":
        return False
    record = prim.GetCustomDataByKey("warehouseForklift:guardReplacement")
    if not record or match[2] != record.get("old_target"):
        return False
    references = prim.GetMetadata("references")
    if references is None or not references.isExplicit or references.GetAppliedItems():
        return False
    child = prim.GetStage().GetPrimAtPath(record["geometry_prim"])
    if not child or not child.IsActive():
        raise ValueError(f"Approved replacement geometry was removed: {prim.GetPath()}")
    arcs = child.GetMetadata("references")
    items = arcs.GetAppliedItems() if arcs else []
    if len(items) != 1 or items[0].assetPath != record["asset"]:
        raise ValueError(f"Approved replacement reference was changed: {prim.GetPath()}")
    bounds = UsdGeom.BBoxCache(
        Usd.TimeCode.Default(), [UsdGeom.Tokens.default_, UsdGeom.Tokens.render]
    ).ComputeWorldBound(child).ComputeAlignedRange()
    if bounds.IsEmpty():
        raise ValueError(f"Approved replacement has no geometry: {prim.GetPath()}")
    # Pcp can retain the weak asset's diagnostic even though its reference
    # is explicitly shadowed. Only the verified live replacement satisfies it.
    return True


class MapPreparation:
    def __init__(self, stage, robot_path, floor_path, landmark_paths, resolution=0.05, floor_clearance=0.02):
        if UsdGeom.GetStageUpAxis(stage) != UsdGeom.Tokens.z:
            raise ValueError("Occupancy mapping requires a Z-up stage")
        self.units = UsdGeom.GetStageMetersPerUnit(stage)
        if not all(math.isfinite(v) and v > 0 for v in (resolution, floor_clearance, self.units)):
            raise ValueError("Resolution, floor clearance and stage units must be finite and positive")
        self.stage = stage
        self.robot = _transformable(stage, robot_path)
        self.floor = _transformable(stage, floor_path)
        if self.robot.GetPath().HasPrefix(self.floor.GetPath()) or self.floor.GetPath().HasPrefix(self.robot.GetPath()):
            raise ValueError("Floor and forklift must be separate prims")
        self.landmark_prims = {name: _transformable(stage, path) for name, path in landmark_paths.items()}
        self.resolution = resolution
        self.cell_size = resolution / self.units
        self.clearance = floor_clearance / self.units
        self.layer = None
        self.repairs = []
        self.warnings = []

    def prepare_geometry(self):
        self.layer = Sdf.Layer.CreateAnonymous("forklift-occupancy.usda")
        self.stage.GetSessionLayer().subLayerPaths.insert(0, self.layer.identifier)
        try:
            with Usd.EditContext(self.stage, self.layer):
                self._expand_instances()
                self._repair_geometry()
            return self
        except Exception:
            self.close()
            raise

    def __enter__(self):
        self.prepare_geometry()
        try:
            with Usd.EditContext(self.stage, self.layer):
                cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_, UsdGeom.Tokens.render])
                floor_bounds = cache.ComputeWorldBound(self.floor).ComputeAlignedRange()
                robot_bounds = cache.ComputeWorldBound(self.robot).ComputeAlignedRange()
                if floor_bounds.IsEmpty() or robot_bounds.IsEmpty():
                    raise ValueError("Floor and forklift must have loaded geometry")
                if (floor_bounds.GetMax()[2] - floor_bounds.GetMin()[2]) * self.units > 0.25:
                    raise ValueError("Select the flat floor surface, not the entire warehouse assembly")
                self.floor_z = float(floor_bounds.GetMax()[2])
                low = floor_bounds.GetMin()
                high = floor_bounds.GetMax()
                self.lower = (float(low[0]), float(low[1]), self.floor_z + self.clearance)
                self.upper = (float(high[0]), float(high[1]),
                              max(float(robot_bounds.GetMax()[2]), self.floor_z) + 0.1 / self.units)
                if self.upper[2] <= self.lower[2]:
                    raise ValueError("Forklift height must extend above the floor clearance")
                position = UsdGeom.XformCache().GetLocalToWorldTransform(self.robot).ExtractTranslation()
                self.seed = (float(position[0]), float(position[1]), (self.lower[2] + self.upper[2]) * 0.5)
                MapGrid(tuple(v * self.units for v in self.lower[:2]),
                        tuple(v * self.units for v in self.upper[:2]), self.resolution)
                self.landmarks = {}
                for name, prim in self.landmark_prims.items():
                    if name == "h2":
                        if prim.GetPath() == self.floor.GetPath():
                            point = floor_h2_waypoint(self.stage, self.floor)
                        else:
                            position = UsdGeom.XformCache().GetLocalToWorldTransform(prim).ExtractTranslation()
                            point = [float(v) * self.units for v in position[:2]]
                        self.landmarks[name] = {
                            "prim": str(prim.GetPath()), "waypoint_m": point,
                            "tolerance_m": max(0.5, self.resolution),
                        }
                        continue
                    bounds = cache.ComputeWorldBound(prim).ComputeAlignedRange()
                    if bounds.IsEmpty():
                        raise ValueError(f"Landmark has no loaded geometry: {prim.GetPath()}")
                    self.landmarks[name] = {
                        "prim": str(prim.GetPath()),
                        "bounds_min_m": [float(v) * self.units for v in bounds.GetMin()],
                        "bounds_max_m": [float(v) * self.units for v in bounds.GetMax()],
                    }
                    if name in ("z02", "z03"):
                        self.landmarks[name]["approach_bounds"] = self._approach_bounds(prim, cache)
                self.robot.SetActive(False)
                if self.robot.IsActive():
                    raise ValueError("A stronger session opinion prevents excluding the forklift from the map")
            return self
        except Exception:
            self.close()
            raise

    def _approach_bounds(self, root, cache):
        targets = []
        iterator = iter(Usd.PrimRange(root))
        for prim in iterator:
            refs = prim.GetMetadata("references")
            external = refs and any(item.assetPath for item in refs.GetAppliedItems())
            component = prim.GetCustomDataByKey("warehouseForklift:mapComponent") is True
            if not (prim.IsA(UsdGeom.Gprim) or prim.HasPayload() or external or component):
                continue
            if not UsdGeom.Imageable(prim) or UsdGeom.Imageable(prim).ComputeVisibility() == "invisible":
                iterator.PruneChildren()
                continue
            bounds = cache.ComputeWorldBound(prim).ComputeAlignedRange()
            if not bounds.IsEmpty():
                targets.append({
                    "prim": str(prim.GetPath()),
                    "bounds_min_m": [float(v) * self.units for v in bounds.GetMin()],
                    "bounds_max_m": [float(v) * self.units for v in bounds.GetMax()],
                })
                iterator.PruneChildren()
        if not targets:
            raise ValueError(f"No loaded conveyor components: {root.GetPath()}")
        return targets

    def validate_landmarks(self, grid):
        for name, station in self.landmarks.items():
            if name == "h2":
                continue
            for target in station.get("approach_bounds", [station]):
                lower, upper = target["bounds_min_m"], target["bounds_max_m"]
                if upper[2] < self.lower[2] * self.units or lower[2] > self.upper[2] * self.units:
                    continue
                x0, y0 = (math.floor((v - a) / grid.resolution) for v, a in zip(lower, grid.origin))
                x1, y1 = (math.floor((v - a) / grid.resolution) + 1 for v, a in zip(upper, grid.origin))
                region = grid.data[max(0, y0):min(grid.data.shape[0], y1),
                                   max(0, x0):min(grid.data.shape[1], x1)]
                if not region.size or not (region == 0).any():
                    raise ValueError(
                        f"{name.capitalize()} obstacle missing at its world coordinates: {target['prim']}. "
                        "Refusing an inaccurate map; inspect native occupancy and scene collision registration."
                    )

    def _repair_geometry(self):
        root = Path(self.stage.GetRootLayer().realPath).parent
        candidates = None
        pending = []
        for prim in list(self.stage.TraverseAll()):
            if not prim.IsActive() or prim.IsInstance():
                continue
            if not prim.IsLoaded():
                raise ValueError(f"Load all scene payloads before mapping: {prim.GetPath()}")
            for error in prim.GetPrimIndex().localErrors:
                if _verified_guard_replacement(prim, error) or self._verified_file_repair(prim, error):
                    continue
                message = str(error)
                match = re.search(r"Could not open asset @([^@]+)@", message)
                if not match:
                    raise ValueError(f"USD composition error prevents accurate mapping: {message}")
                missing = Path(match[1])
                if missing.name.lower().endswith(".material.usda"):
                    if missing.name not in self.warnings:
                        self.warnings.append(missing.name)
                    continue
                alias = _APPROVED_ASSET_ALIASES.get(missing.name.lower())
                if alias:
                    replacement = missing.with_name(alias)
                    matches = [replacement] if replacement.is_file() else []
                else:
                    if candidates is None:
                        candidates = list(root.rglob("*.usd")) + list(root.rglob("*.usda")) + list(root.rglob("*.usdc"))
                    matches = [path for path in candidates if path.name.lower() == missing.name.lower()]
                if len(matches) != 1:
                    raise ValueError(f"Unresolved geometry (expected one matching collected asset): {missing}")
                repaired = False
                for key, arc_type, list_type in (
                    ("payload", Sdf.Payload, Sdf.PayloadListOp),
                    ("references", Sdf.Reference, Sdf.ReferenceListOp),
                ):
                    arcs = prim.GetMetadata(key)
                    items = arcs.GetAppliedItems() if arcs else []
                    if len(items) == 1 and Path(items[0].assetPath).name.lower() == missing.name.lower():
                        item = items[0]
                        replacement = arc_type(str(matches[0]), item.primPath, item.layerOffset)
                        transform = UsdGeom.Xformable(prim)
                        has_placement = bool(transform) or bool(prim.GetAttribute("xformOpOrder"))
                        placement = transform.GetLocalTransformation() if has_placement else None
                        reset_stack = transform.GetResetXformStack() if has_placement else False
                        pending.append((prim, key, list_type.CreateExplicit([replacement]), {
                            "prim": str(prim.GetPath()), "asset": str(matches[0]),
                            "old_asset": str(missing), "arc": key,
                        }, placement, reset_stack))
                        repaired = True
                        break
                if not repaired:
                    raise ValueError(f"Cannot safely repair nested geometry reference: {message}")
        with Sdf.ChangeBlock():
            for prim, key, references, record, placement, reset_stack in pending:
                prim.SetMetadata(key, references)
        for prim, _, _, _, placement, reset_stack in pending:
            if placement is not None:
                transform = UsdGeom.Xformable(prim)
                transform.MakeMatrixXform().Set(placement)
                transform.SetResetXformStack(reset_stack)
        self.repairs.extend(record for _, _, _, record, _, _ in pending)
        for prim in self.stage.TraverseAll():
            if not prim.IsActive():
                continue
            for error in prim.GetPrimIndex().localErrors:
                if (".material.usda@" not in str(error)
                        and not _verified_guard_replacement(prim, error)
                        and not self._verified_file_repair(prim, error)):
                    raise ValueError(f"Unresolved geometry after repair: {error}")

    def _expand_instances(self):
        while True:
            instances = [prim for prim in self.stage.Traverse() if prim.IsInstance()]
            if not instances:
                return
            with Sdf.ChangeBlock():
                for prim in instances:
                    prim.SetInstanceable(False)
            for prim in instances:
                if prim.IsInstance():
                    raise ValueError(f"A stronger session opinion prevents mapping instance geometry: {prim.GetPath()}")

    def _verified_file_repair(self, prim, error):
        match = re.search(r"Could not open asset @([^@]+)@", str(error))
        if not match:
            return False
        for repair in self.repairs:
            if repair["prim"] != str(prim.GetPath()) or Path(match[1]) != Path(repair["old_asset"]):
                continue
            arcs = prim.GetMetadata(repair["arc"])
            items = arcs.GetAppliedItems() if arcs else []
            if len(items) != 1 or items[0].assetPath != repair["asset"]:
                raise ValueError(f"Repaired asset reference was changed: {prim.GetPath()}")
            bounds = UsdGeom.BBoxCache(
                Usd.TimeCode.Default(), [UsdGeom.Tokens.default_, UsdGeom.Tokens.render]
            ).ComputeWorldBound(prim).ComputeAlignedRange()
            if bounds.IsEmpty():
                raise ValueError(f"Repaired asset has no loaded geometry: {prim.GetPath()}")
            return True
        return False

    def prepare_colliders(self):
        for _ in self.collider_batches():
            pass

    def collider_batches(self):
        batch_size = 128
        while True:
            instances = [p for p in self.stage.Traverse() if p.IsInstance()]
            if not instances:
                break
            for offset in range(0, len(instances), batch_size):
                batch = instances[offset:offset + batch_size]
                with Usd.EditContext(self.stage, self.layer), Sdf.ChangeBlock():
                    for prim in batch:
                        prim.SetInstanceable(False)
                for prim in batch:
                    if prim.IsInstance():
                        raise ValueError(f"A stronger session opinion prevents mapping instance geometry: {prim.GetPath()}")
                yield f"Expanding scene instances: {min(offset + batch_size, len(instances))}/{len(instances)}", 0.15
        cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_, UsdGeom.Tokens.render])
        prims = [
            p for p in self.stage.Traverse()
            if p.IsA(UsdGeom.Gprim) or p.IsA(UsdPhysics.Joint) or p.HasAPI(UsdPhysics.RigidBodyAPI)
        ]
        count = 0
        for offset in range(0, len(prims), batch_size):
            batch = prims[offset:offset + batch_size]
            geometry = []
            for prim in batch:
                if not prim.IsA(UsdGeom.Gprim):
                    continue
                if not prim.IsA(UsdGeom.Mesh) and not prim.IsA(UsdGeom.Cube):
                    raise ValueError(f"Unsupported mapping geometry: {prim.GetPath()} ({prim.GetTypeName()})")
                bounds = cache.ComputeWorldBound(prim).ComputeAlignedRange()
                visible = UsdGeom.Imageable(prim).ComputeVisibility() != UsdGeom.Tokens.invisible
                relevant = (visible and not bounds.IsEmpty()
                            and bounds.GetMax()[2] >= self.lower[2] and bounds.GetMin()[2] <= self.upper[2])
                if (relevant and prim.IsA(UsdGeom.Mesh)
                        and UsdGeom.Mesh(prim).GetSubdivisionSchemeAttr().Get() != UsdGeom.Tokens.none):
                    raise ValueError(f"Mapping requires polygonal meshes, not subdivision surfaces: {prim.GetPath()}")
                geometry.append((prim, relevant))
            checks = []
            with Usd.EditContext(self.stage, self.layer), Sdf.ChangeBlock():
                for prim in batch:
                    if prim.IsA(UsdPhysics.Joint):
                        attr = UsdPhysics.Joint(prim).CreateJointEnabledAttr(False)
                        checks.append((attr, False, f"Cannot disable mapping joint: {prim.GetPath()}"))
                    if prim.HasAPI(UsdPhysics.RigidBodyAPI):
                        attr = UsdPhysics.RigidBodyAPI(prim).CreateRigidBodyEnabledAttr(False)
                        checks.append((attr, False, f"Cannot freeze rigid-body motion during mapping: {prim.GetPath()}"))
                for prim, relevant in geometry:
                    enabled = UsdPhysics.CollisionAPI.Apply(prim).CreateCollisionEnabledAttr(relevant)
                    checks.append((enabled, relevant, f"Cannot configure mapping collision geometry: {prim.GetPath()}"))
                    if relevant:
                        if prim.IsA(UsdGeom.Mesh):
                            approximation = UsdPhysics.MeshCollisionAPI.Apply(prim).CreateApproximationAttr(UsdPhysics.Tokens.none)
                            checks.append((approximation, UsdPhysics.Tokens.none,
                                           f"Cannot use original mesh geometry for mapping: {prim.GetPath()}"))
                        count += 1
            # Newly applied schemas must compose before their fallback-valued attributes are authored.
            with Usd.EditContext(self.stage, self.layer), Sdf.ChangeBlock():
                for attr, expected, message in checks:
                    if not attr.Set(expected):
                        raise ValueError(message)
            for attr, expected, message in checks:
                if attr.Get() != expected:
                    raise ValueError(message)
            done = min(offset + batch_size, len(prims))
            yield f"Preparing collision geometry: {done}/{len(prims)} prims ({count} obstacles)", 0.2 + 0.4 * done / len(prims)
        if not count:
            raise ValueError("No obstacle geometry intersects the forklift height band")
        with Usd.EditContext(self.stage, self.layer):
            if not any(p.IsA(UsdPhysics.Scene) for p in self.stage.Traverse()):
                path = Sdf.Path("/ForkliftOccupancyPhysics")
                if self.stage.GetPrimAtPath(path):
                    raise ValueError("Temporary physics scene path is already in use")
                UsdPhysics.Scene.Define(self.stage, path)
        self.collider_count = count

    def close(self):
        if self.layer is not None:
            paths = self.stage.GetSessionLayer().subLayerPaths
            if self.layer.identifier in paths:
                paths.remove(self.layer.identifier)
            self.layer = None

    def __exit__(self, *_):
        self.close()


def _native_generate(context, prepared):
    import omni.physx
    from isaacsim.asset.gen.omap.bindings import _omap

    generator = _omap.Generator(omni.physx.get_physx_interface(), context.get_stage_id())
    generator.update_settings(prepared.cell_size, 4, 5, 6)
    generator.set_transform(
        prepared.seed,
        tuple(a - s for a, s in zip(prepared.lower, prepared.seed)),
        tuple(b - s for b, s in zip(prepared.upper, prepared.seed)),
    )
    logging.getLogger(__name__).info(
        "Native map seed=%s bounds=%s..%s cell_size=%s",
        prepared.seed, prepared.lower, prepared.upper, prepared.cell_size,
    )
    generator.generate2d()
    return _grid_from_native_buffer(generator, prepared.units, prepared.resolution, prepared.seed)


def _clip_height(polygon, height, above):
    result = []
    previous = polygon[-1]
    previous_inside = previous[2] >= height if above else previous[2] <= height
    for point in polygon:
        inside = point[2] >= height if above else point[2] <= height
        if inside != previous_inside:
            fraction = (height - previous[2]) / (point[2] - previous[2])
            result.append([a + fraction * (b - a) for a, b in zip(previous, point)])
        if inside:
            result.append(point)
        previous, previous_inside = point, inside
    return result


def _clip_polygons(polygons, band):
    counts = np.full(len(polygons), polygons.shape[1], dtype=np.int64)
    for height, above in ((band[0], True), (band[1], False)):
        width = polygons.shape[1]
        if not width:
            break
        columns = np.arange(width)[None, :]
        valid = columns < counts[:, None]
        previous = polygons[np.arange(len(polygons))[:, None], (columns - 1) % np.maximum(counts[:, None], 1)]
        inside = (polygons[:, :, 2] >= height if above else polygons[:, :, 2] <= height) & valid
        previous_inside = previous[:, :, 2] >= height if above else previous[:, :, 2] <= height
        crossing = (inside != previous_inside) & valid
        fraction = np.divide(height - previous[:, :, 2], polygons[:, :, 2] - previous[:, :, 2],
                             out=np.zeros_like(polygons[:, :, 2]), where=crossing)
        intersection = previous + fraction[:, :, None] * (polygons - previous)
        vertices = np.stack((intersection, polygons), axis=2).reshape(len(polygons), width * 2, 3)
        keep = np.stack((crossing, inside), axis=2).reshape(len(polygons), width * 2)
        counts = keep.sum(axis=1)
        packed = np.zeros((len(polygons), int(counts.max(initial=0)), 3), dtype=np.float64)
        rows, source = np.nonzero(keep)
        packed[rows, np.cumsum(keep, axis=1)[rows, source] - 1] = vertices[rows, source]
        polygons = packed
    return polygons, counts


def _unique_pixel_rows(rows):
    # Fixed-width byte comparisons avoid NumPy's expensive structured-field integer sort.
    packed = np.ascontiguousarray(rows).view(np.dtype((np.void, rows.dtype.itemsize * rows.shape[1])))
    return np.unique(packed).view(rows.dtype).reshape(-1, rows.shape[1])


def _draw_polygons(draw, mapped, value):
    if not len(mapped):
        return
    collapsed = (mapped == mapped[:, :1]).all(axis=(1, 2))
    dots = _unique_pixel_rows(mapped[collapsed, 0])
    if len(dots):
        draw.point([tuple(point) for point in dots.tolist()], fill=value)
    polygons = mapped[~collapsed]
    if len(polygons):
        size = polygons.shape[1]
        unique = _unique_pixel_rows(polygons.reshape(len(polygons), -1))
        for polygon in unique.reshape(-1, size, 2).tolist():
            if size >= 3:
                draw.polygon([tuple(point) for point in polygon], fill=value)
            else:
                draw.line([tuple(point) for point in polygon], fill=value, width=1)


def _mesh_data(prim, geometry):
    mesh = UsdGeom.Mesh(prim)
    attributes = (mesh.GetPointsAttr(), mesh.GetFaceVertexCountsAttr(), mesh.GetFaceVertexIndicesAttr(),
                  mesh.GetHoleIndicesAttr(), mesh.GetSubdivisionSchemeAttr())
    key = tuple(tuple((s.layer.identifier, str(s.path)) for s in attr.GetPropertyStack()) for attr in attributes)
    if key in geometry:
        return geometry[key]
    raw = attributes[0].Get()
    if raw is None or not len(raw):
        if prim.GetChildren():
            return None
        raise ValueError(f"Mapping mesh has no readable points: {prim.GetPath()}")
    points = np.asarray(raw, dtype=np.float64)
    counts, indices = attributes[1].Get(), attributes[2].Get()
    valid, reason = UsdGeom.Mesh.ValidateTopology(indices or [], counts or [], len(points))
    if not valid or not counts:
        raise ValueError(f"Invalid mapping topology at {prim.GetPath()}: {reason}")
    if attributes[4].Get() != UsdGeom.Tokens.none:
        raise ValueError(f"Mapping requires polygonal meshes: {prim.GetPath()}")
    holes = set(attributes[3].Get() or [])
    if any(index < 0 or index >= len(counts) for index in holes):
        raise ValueError(f"Invalid mapping hole indices: {prim.GetPath()}")
    counts, indices = np.asarray(counts), np.asarray(indices)
    offsets = np.cumsum(np.concatenate(([0], counts)))
    active = np.ones(len(counts), dtype=bool)
    if holes:
        active[list(holes)] = False
    chunks = []
    for size in np.unique(counts):
        rows = np.flatnonzero((counts == size) & active)
        batch = max(1, 65536 // int(size))
        for offset in range(0, len(rows), batch):
            starts = offsets[rows[offset:offset + batch]]
            chunks.append(indices[starts[:, None] + np.arange(size)])
    geometry[key] = points, chunks
    return points, chunks


async def _rasterize_geometry(draw, prim, grid, units, value, next_update, band=None, transforms=None, geometry=None):
    if prim.IsA(UsdGeom.Cube):
        half = UsdGeom.Cube(prim).GetSizeAttr().Get() / 2
        points = np.array([(x, y, z) for z in (-half, half) for y in (-half, half) for x in (-half, half)])
        chunks = [np.array([(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1),
                            (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)])]
    elif prim.IsA(UsdGeom.Mesh):
        data = _mesh_data(prim, geometry if geometry is not None else {})
        if data is None:
            return 0
        points, chunks = data
    else:
        raise ValueError(f"Unsupported mapping geometry: {prim.GetPath()} ({prim.GetTypeName()})")
    if points.ndim != 2 or points.shape[1] != 3 or not np.isfinite(points).all():
        raise ValueError(f"Nonfinite mapping vertices: {prim.GetPath()}")
    matrix = np.asarray((transforms or UsdGeom.XformCache()).GetLocalToWorldTransform(prim))
    world = (points[:, 0:1] * matrix[0, :3] + points[:, 1:2] * matrix[1, :3]
             + points[:, 2:3] * matrix[2, :3] + matrix[3, :3])
    if not np.isfinite(world).all():
        raise ValueError(f"Nonfinite mapping transform: {prim.GetPath()}")
    pixels = np.floor((world[:, :2] * units - grid.origin) / grid.resolution)
    if not np.isfinite(pixels).all() or (np.abs(pixels) > 2_000_000_000).any():
        raise ValueError(f"Mapping coordinates are too large: {prim.GetPath()}")
    pixels = pixels.astype(np.int64)
    for chunk in chunks:
        if band is None:
            inside = np.ones(len(chunk), dtype=bool)
        else:
            heights = world[chunk, 2]
            low, high = heights.min(axis=1), heights.max(axis=1)
            relevant = (high >= band[0]) & (low <= band[1])
            chunk, low, high = chunk[relevant], low[relevant], high[relevant]
            inside = (low >= band[0]) & (high <= band[1])
        _draw_polygons(draw, pixels[chunk[inside]], value)
        partial = chunk[~inside]
        if len(partial):
            clipped, sizes = _clip_polygons(world[partial], band)
            projected = np.floor((clipped[:, :, :2] * units - grid.origin) / grid.resolution).astype(np.int64)
            if (np.abs(projected) > 2_000_000_000).any():
                raise ValueError(f"Mapping coordinates are too large: {prim.GetPath()}")
            for size in np.unique(sizes[sizes > 0]):
                _draw_polygons(draw, projected[sizes == size, :size], value)
        await next_update()
    return 1


async def _geometry_grid(prepared, next_update, report):
    grid = MapGrid(tuple(v * prepared.units for v in prepared.lower[:2]),
                   tuple(v * prepared.units for v in prepared.upper[:2]), prepared.resolution)
    image = Image.fromarray(grid.data)
    draw = ImageDraw.Draw(image)
    prims = [p for p in Usd.PrimRange(prepared.stage.GetPseudoRoot(), Usd.TraverseInstanceProxies())
             if p.IsA(UsdGeom.Gprim)]
    floor_path = prepared.floor.GetPath()
    transforms = UsdGeom.XformCache()
    geometry = {}
    for prim in prims:
        if prim.GetPath().HasPrefix(floor_path) and UsdGeom.Imageable(prim).ComputeVisibility() != "invisible":
            await _rasterize_geometry(draw, prim, grid, prepared.units, 255, next_update,
                                      transforms=transforms, geometry=geometry)
    cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"])
    count = 0
    for offset in range(0, len(prims), 64):
        for prim in prims[offset:offset + 64]:
            if prim.GetPath().HasPrefix(floor_path) or UsdGeom.Imageable(prim).ComputeVisibility() == "invisible":
                continue
            bounds = cache.ComputeWorldBound(prim).ComputeAlignedRange()
            if (bounds.IsEmpty() or bounds.GetMax()[2] < prepared.lower[2]
                    or bounds.GetMin()[2] > prepared.upper[2]
                    or any(bounds.GetMax()[axis] < prepared.lower[axis]
                           or bounds.GetMin()[axis] > prepared.upper[axis] for axis in (0, 1))):
                continue
            count += await _rasterize_geometry(
                draw, prim, grid, prepared.units, 0, next_update, (prepared.lower[2], prepared.upper[2]),
                transforms=transforms, geometry=geometry,
            )
        report(f"Projecting original scene geometry: {min(offset + 64, len(prims))}/{len(prims)}",
               0.15 + 0.7 * min(offset + 64, len(prims)) / max(1, len(prims)))
        await next_update()
    grid.data = np.asarray(image).copy()
    # Closed surfaces spanning the height band enclose solid/unknown interiors, not free floor.
    free = grid.data == 255
    sx, sy = (math.floor((v * prepared.units - a) / grid.resolution)
              for v, a in zip(prepared.seed[:2], grid.origin))
    visited = await _connected_free_mask(free, (sx, sy), next_update, report)
    grid.data[free & ~visited] = 205
    grid.validate(tuple(v * prepared.units for v in prepared.seed[:2]))
    prepared.geometry_count = count
    return grid


async def _connected_free_mask(free, seed, next_update, report):
    sx, sy = seed
    if not (0 <= sy < free.shape[0] and 0 <= sx < free.shape[1]) or not free[sy, sx]:
        raise ValueError("Forklift starting position is not free in the projected geometry")

    def run_bounds(row, x):
        before = np.flatnonzero(~row[:x])
        after = np.flatnonzero(~row[x:])
        left = int(before[-1]) + 1 if before.size else 0
        right = x + int(after[0]) if after.size else row.size
        return left, right

    visited = np.zeros_like(free)
    initial_left, initial_right = run_bounds(free[sy], sx)
    visited[sy, initial_left:initial_right] = True
    queue = deque([(initial_left, initial_right, sy)])
    spans = 0
    while queue:
        left, right, y = queue.popleft()
        for adjacent_y in (y - 1, y + 1):
            if not 0 <= adjacent_y < free.shape[0]:
                continue
            row = free[adjacent_y] & ~visited[adjacent_y]
            available = row[left:right]
            starts = np.flatnonzero(available & np.concatenate(([True], ~available[:-1])))
            for column in starts:
                x = left + int(column)
                run_left, run_right = run_bounds(row, x)
                row[run_left:run_right] = False
                visited[adjacent_y, run_left:run_right] = True
                queue.append((run_left, run_right, adjacent_y))
        spans += 1
        if spans % 64 == 0:
            report("Classifying connected floor space", 0.9)
            await next_update()
    return visited


def _validate_coincident_target(stage, original, duplicate):
    a, b = stage.GetPrimAtPath(original), stage.GetPrimAtPath(duplicate)
    if (not a or not b or original == duplicate or original.HasPrefix(duplicate) or
            duplicate.HasPrefix(original)):
        raise ValueError(f"Invalid coincident semantic target: {duplicate}")
    def geometry(root):
        return {p.GetPath().MakeRelativePath(root.GetPath()): p
                for p in Usd.PrimRange(root, Usd.TraverseInstanceProxies()) if p.IsA(UsdGeom.Gprim)}
    first, second = geometry(a), geometry(b)
    if not first or first.keys() != second.keys():
        raise ValueError(f"Coincident target geometry differs: {duplicate}")
    transforms = UsdGeom.XformCache()
    attributes = ("points", "faceVertexCounts", "faceVertexIndices", "holeIndices",
                  "subdivisionScheme", "size")
    for path, prim in first.items():
        other = second[path]
        if (prim.GetTypeName() != other.GetTypeName() or
                UsdGeom.Imageable(prim).ComputeVisibility() != UsdGeom.Imageable(other).ComputeVisibility() or
                not np.array_equal(np.asarray(transforms.GetLocalToWorldTransform(prim)),
                                   np.asarray(transforms.GetLocalToWorldTransform(other)))):
            raise ValueError(f"Coincident target geometry differs: {duplicate}/{path}")
        for name in attributes:
            left, right = prim.GetAttribute(name), other.GetAttribute(name)
            if bool(left) != bool(right) or (left and left.Get() != right.Get()):
                raise ValueError(f"Coincident target geometry differs: {duplicate}/{path}")


async def _semantic_regions(prepared, coarse, requests, next_update, report):
    if not isinstance(requests, dict) or not requests:
        raise ValueError("Semantic mapping requires selected geometry targets")
    selected = []
    seen = set()
    for zone, requested in requests.items():
        station = prepared.landmarks.get(zone, {})
        components = {item["prim"]: item for item in station.get("approach_bounds", [])}
        if not components and all(key in station for key in ("prim", "bounds_min_m", "bounds_max_m")):
            components = {station["prim"]: station}
        if not components:
            raise ValueError(f"No mapped geometry components for semantic zone: {zone}")
        if requested is None:
            requested = {path: [] for path in components}
        if not isinstance(requested, dict) or not requested:
            raise ValueError(f"Invalid semantic target selection for {zone}")
        for path, selection in requested.items():
            if isinstance(selection, list):
                protected, coincident = selection, []
            elif isinstance(selection, dict) and set(selection) == {"protected", "coincident"}:
                protected, coincident = selection["protected"], selection["coincident"]
            else:
                raise ValueError(f"Invalid semantic target selection: {path}")
            if (path not in components or path in seen or not isinstance(protected, list) or
                    not isinstance(coincident, list)):
                raise ValueError(f"Invalid or duplicate semantic target: {path}")
            parent = Sdf.Path(path)
            automatic = path + "/Pallet_Base_001/Pallet_Base_001"
            if prepared.stage.GetPrimAtPath(automatic) and automatic not in protected:
                protected = [*protected, automatic]
            for child in protected:
                if (not isinstance(child, str) or not Sdf.Path.IsValidPathString(child)[0] or
                        not Sdf.Path(child).HasPrefix(parent) or Sdf.Path(child) == parent or
                        not prepared.stage.GetPrimAtPath(child)):
                    raise ValueError(f"Invalid protected geometry for semantic target {path}: {child}")
            aliases = []
            protected_paths = [Sdf.Path(child) for child in protected]
            for alias in coincident:
                if (not isinstance(alias, str) or not Sdf.Path.IsValidPathString(alias)[0] or
                        alias in seen or alias == path or alias in aliases):
                    raise ValueError(f"Invalid coincident semantic target: {alias}")
                alias_path = Sdf.Path(alias)
                if not alias_path.IsAbsolutePath() or not alias_path.IsPrimPath():
                    raise ValueError(f"Invalid coincident semantic target: {alias}")
                _validate_coincident_target(prepared.stage, parent, alias_path)
                for child in protected_paths[:len(protected)]:
                    corresponding = alias_path.AppendPath(child.MakeRelativePath(parent))
                    if not prepared.stage.GetPrimAtPath(corresponding):
                        raise ValueError(f"Coincident target is missing protected geometry: {corresponding}")
                    protected_paths.append(corresponding)
                aliases.append(alias)
            seen.update([path, *aliases])
            selected.append((zone, components[path], protected_paths, [Sdf.Path(alias) for alias in aliases]))

    cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"])
    floor = prepared.floor.GetPath()
    geometries = []
    for index, prim in enumerate(Usd.PrimRange(prepared.stage.GetPseudoRoot(), Usd.TraverseInstanceProxies())):
        if index % 128 == 0:
            await next_update()
        if (not prim.IsA(UsdGeom.Gprim) or prim.GetPath().HasPrefix(floor) or
                UsdGeom.Imageable(prim).ComputeVisibility() == "invisible"):
            continue
        bounds = cache.ComputeWorldBound(prim).ComputeAlignedRange()
        if (not bounds.IsEmpty() and bounds.GetMax()[2] >= prepared.lower[2] and
                bounds.GetMin()[2] <= prepared.upper[2]):
            geometries.append((prim, bounds))
    transforms, geometry = UsdGeom.XformCache(), {}
    regions, total_cells = [], 0
    resolution = min(SEMANTIC_RESOLUTION, coarse.resolution)
    map_size = coarse.data.shape[::-1]
    for index, (zone, component, protected, aliases) in enumerate(selected):
        lower = component["bounds_min_m"]
        upper = component["bounds_max_m"]
        start = [max(0, math.floor((lower[i] - SEMANTIC_MARGIN - coarse.origin[i]) / resolution))
                 for i in range(2)]
        end = [min(math.floor(map_size[i] * coarse.resolution / resolution),
                   math.ceil((upper[i] + SEMANTIC_MARGIN - coarse.origin[i]) / resolution))
               for i in range(2)]
        size = [end[i] - start[i] for i in range(2)]
        if any(value <= 0 for value in size):
            raise ValueError(f"Semantic target is outside the occupancy map: {component['prim']}")
        total_cells += size[0] * size[1]
        if total_cells > 100_000_000:
            raise ValueError("Semantic map regions exceed the memory limit")
        origin = [coarse.origin[i] + start[i] * resolution for i in range(2)]
        region = MapGrid(origin, [origin[i] + (size[i] - 0.5) * resolution for i in range(2)], resolution)
        coordinates = [origin[i] + np.arange(size[i]) * resolution for i in range(2)]
        first = [np.floor((coordinates[i] - coarse.origin[i]) / coarse.resolution + 1e-8).astype(int)
                 for i in range(2)]
        last = [np.floor((coordinates[i] + resolution - coarse.origin[i]) / coarse.resolution - 1e-8).astype(int)
                for i in range(2)]
        first = [np.clip(first[i], 0, map_size[i] - 1) for i in range(2)]
        last = [np.clip(last[i], 0, map_size[i] - 1) for i in range(2)]
        unknown = np.zeros(region.data.shape, dtype=bool)
        for ys in (first[1], last[1]):
            for xs in (first[0], last[0]):
                unknown |= coarse.data[np.ix_(ys, xs)] == 205
        target_image = Image.new("L", tuple(size), 0)
        other_image = Image.fromarray(unknown.astype(np.uint8) * 255)
        target_draw, other_draw = ImageDraw.Draw(target_image), ImageDraw.Draw(other_image)
        parent = Sdf.Path(component["prim"])
        maximum = [origin[i] + size[i] * resolution for i in range(2)]
        for offset, (prim, bounds) in enumerate(geometries):
            if any(bounds.GetMax()[i] * prepared.units < origin[i] or
                   bounds.GetMin()[i] * prepared.units > maximum[i] for i in range(2)):
                continue
            prim_path = prim.GetPath()
            is_target = any(prim_path.HasPrefix(path) for path in (parent, *aliases)) and not any(
                prim_path.HasPrefix(child) for child in protected)
            await _rasterize_geometry(
                target_draw if is_target else other_draw, prim, region, prepared.units, 255, next_update,
                (prepared.lower[2], prepared.upper[2]), transforms=transforms, geometry=geometry)
            if offset % 64 == 0:
                await next_update()
        target = np.asarray(target_image).copy()
        if not target.any():
            raise ValueError(f"Semantic target has no geometry in the mapping band: {component['prim']}")
        regions.append({
            "zone": zone, "prim": component["prim"],
            "protected_descendants": [str(path) for path in protected],
            "coincident_targets": [str(path) for path in aliases],
            "origin_m": origin, "resolution_m": resolution, "size_cells": size,
            "target": target, "other": np.asarray(other_image).copy(),
        })
        report(f"Mapping detailed docking geometry: {index + 1}/{len(selected)}",
               0.9 + 0.04 * (index + 1) / len(selected))
        await next_update()
    return regions


def _grid_from_native_buffer(generator, units, resolution, seed):
    dimensions = generator.get_dimensions()
    width, height = int(dimensions[0]), int(dimensions[1])
    lower = tuple(float(v) * units for v in generator.get_min_bound()[:2])
    grid = MapGrid(lower, tuple(a + n * resolution for a, n in zip(lower, (width, height))), resolution)
    buffer = np.asarray(generator.get_buffer(), dtype=np.float32)
    if buffer.size != width * height or not np.isin(buffer, [4, 5, 6]).all():
        raise ValueError("Native occupancy buffer does not match the configured grid dimensions or cell states")
    values, counts = np.unique(buffer, return_counts=True)
    states = dict(zip(values.tolist(), counts.tolist()))
    logging.getLogger(__name__).info(
        "Native 2D buffer states=%s dimensions=%s seed=%s", states, tuple(dimensions), tuple(seed),
    )
    if not states.get(4) or not states.get(5):
        logging.getLogger(__name__).warning(
            "Native 2D buffer is missing occupied or free cells: states=%s dimensions=%s seed=%s. "
            "Checking native world positions instead; dense extraction may require additional memory.",
            states, tuple(dimensions), tuple(seed),
        )
        return _grid_from_generator(generator, units, resolution, seed)
    # Native columns run -X; ROS grid columns run +X. Avoid millions of free-position Python tuples.
    buffer = buffer.reshape(height, width)[:, ::-1]
    grid.data = np.full((height, width), 205, dtype=np.uint8)
    grid.data[buffer == 5] = 255
    grid.data[buffer == 4] = 0
    grid.validate(tuple(v * units for v in seed[:2]))
    return grid


def _grid_from_generator(generator, units, resolution, seed):
    lower = tuple(float(v) * units for v in generator.get_min_bound()[:2])
    upper = tuple(float(v) * units for v in generator.get_max_bound()[:2])
    grid = MapGrid(lower, upper, resolution)
    for method, value in ((generator.get_free_positions, 255), (generator.get_occupied_positions, 0)):
        positions = method()
        logging.getLogger(__name__).info(
            "Native %s returned %s world positions", "free" if value == 255 else "occupied", len(positions),
        )
        for offset in range(0, len(positions), 65536):
            chunk = np.asarray(positions[offset:offset + 65536], dtype=np.float64) * units
            grid.mark(chunk, value)
    grid.validate(tuple(v * units for v in seed[:2]))
    return grid


async def generate_map(context, timeline, next_update, output, robot_path, floor_path, landmarks,
                       resolution=0.05, scene_repairs=(), progress=None, semantic_targets=None):
    if not timeline.is_stopped():
        raise ValueError("Stop the Isaac timeline before generating a map")
    stage = context.get_stage()
    if stage is None:
        raise ValueError("Open the collected warehouse USD first")
    if context.get_stage_loading_status()[2] > 0:
        raise ValueError("Wait for the stage assets to finish loading")
    def report(message, value):
        logging.getLogger(__name__).info(message)
        if progress is not None:
            progress(message, value)

    report("Validating scene geometry and map bounds", 0)
    with MapPreparation(stage, robot_path, floor_path, landmarks, resolution) as prepared:
        last_update = time.perf_counter()
        async def checked_update():
            nonlocal last_update
            if time.perf_counter() - last_update >= 0.04:
                await next_update()
                last_update = time.perf_counter()
            if context.get_stage() != stage:
                raise ValueError("Stage changed during occupancy generation")
            if not timeline.is_stopped():
                raise ValueError("Timeline started during occupancy generation; stop physics before mapping")

        try:
            grid = await _geometry_grid(prepared, checked_update, report)
            prepared.validate_landmarks(grid)
            if semantic_targets is not None:
                grid.semantic_regions = await _semantic_regions(
                    prepared, grid, semantic_targets, checked_update, report)
        finally:
            timeline.stop()
        metadata = {
            "scene": stage.GetRootLayer().realPath or stage.GetRootLayer().identifier,
            "stage_meters_per_unit": prepared.units,
            "height_band_m": [prepared.lower[2] * prepared.units, prepared.upper[2] * prepared.units],
            "forklift_start_m": [v * prepared.units for v in prepared.seed[:2]],
            "forklift_prim": robot_path, "floor_prim": floor_path,
            "landmarks": prepared.landmarks, "temporary_geometry_repairs": prepared.repairs,
            "live_scene_reference_repairs": list(scene_repairs),
            "missing_materials": prepared.warnings, "geometry_count": prepared.geometry_count,
            "method": "Original USD polygon XY projection clipped to forklift-height band; forklift excluded",
            "limitations": "Static geometry only; uninflated raster grid. Conveyor approaches are not docking poses.",
            "geometry_signature": geometry_signature(stage, robot_path),
        }
        if prepared.warnings:
            logging.getLogger(__name__).warning("Missing scene materials (geometry retained): %s", prepared.warnings)
    await next_update()
    report("Saving occupancy image and metadata", 0.95)
    return grid.save(output, metadata)
