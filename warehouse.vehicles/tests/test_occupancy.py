import asyncio
import importlib.util
import itertools
import json
import pathlib
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np
from pxr import Gf, Sdf, Usd, UsdGeom, UsdPhysics


path = pathlib.Path(__file__).parents[1] / "forklift_nav2" / "commissioned" / "occupancy.py"
spec = importlib.util.spec_from_file_location("forklift_occupancy", path)
occupancy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(occupancy)


def cube(stage, path, position, scale):
    shape = UsdGeom.Cube.Define(stage, path)
    shape.CreateSizeAttr(1)
    shape.AddTranslateOp().Set(Gf.Vec3d(*position))
    shape.AddScaleOp().Set(Gf.Vec3d(*scale))
    return shape.GetPrim()


class Timeline:
    def is_stopped(self):
        return True

    def play(self):
        self.played = True

    def stop(self):
        self.stopped = True


class Context:
    def __init__(self, stage):
        self.stage = stage

    def get_stage(self):
        return self.stage

    def get_stage_loading_status(self):
        return (0, 0, 0)

    def get_stage_id(self):
        return 1


async def tick():
    pass


class OccupancyTests(unittest.TestCase):
    def setUp(self):
        self.stage = Usd.Stage.CreateInMemory()
        UsdGeom.SetStageUpAxis(self.stage, UsdGeom.Tokens.z)
        UsdGeom.SetStageMetersPerUnit(self.stage, 1)
        cube(self.stage, "/World/Floor", (0, 0, -0.05), (10, 10, 0.1))
        cube(self.stage, "/World/Robot", (0, 0, 1), (1, 2, 2))
        cube(self.stage, "/World/Obstacle", (2, 2, 1), (1, 1, 2))
        cube(self.stage, "/World/Charger", (0, -2, 0.5), (1, 0.2, 1))
        cube(self.stage, "/World/Z02", (3, 0, 1), (1, 1, 2))
        cube(self.stage, "/World/Z03", (-3, 0, 1), (1, 1, 2))

    def prepare(self, **kwargs):
        return occupancy.MapPreparation(
            self.stage, "/World/Robot", "/World/Floor",
            {"charger": "/World/Charger", "z02": "/World/Z02", "z03": "/World/Z03"},
            **kwargs,
        )

    def test_connected_free_mask_finds_reachable_runs_once_and_preserves_islands(self):
        free = np.zeros((80, 10), dtype=bool)
        free[1:79, 1:9] = True
        free[3, 4] = False
        free[0, 0] = True
        report = Mock()

        visited = asyncio.run(occupancy._connected_free_mask(free, (1, 1), tick, report))

        expected = free.copy()
        expected[0, 0] = False
        np.testing.assert_array_equal(visited, expected)
        self.assertTrue(report.called)

    def test_flattened_conveyor_preserves_its_commissioned_component_boundary(self):
        self.stage.RemovePrim("/World/Z02")
        root = UsdGeom.Xform.Define(self.stage, "/World/Z02").GetPrim()
        component = UsdGeom.Xform.Define(self.stage, "/World/Z02/Conveyor").GetPrim()
        component.SetCustomDataByKey("warehouseForklift:mapComponent", True)
        cube(self.stage, "/World/Z02/Conveyor/Geometry/Deck", (3, 0, 1), (1, 1, 2))
        cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"])
        targets = self.prepare()._approach_bounds(root, cache)
        self.assertEqual([target["prim"] for target in targets], [str(component.GetPath())])

    def test_h2_uses_verified_floor_uvs_not_the_floor_bounding_rectangle(self):
        from pxr import UsdShade

        self.stage.RemovePrim("/World/Floor")
        floor = UsdGeom.Xform.Define(self.stage, "/World/Floor")
        floor.AddTranslateOp().Set(Gf.Vec3d(-23.3321561876, -163.1394058239, -0.7381518598))
        floor.AddRotateZOp().Set(-90)
        floor.AddScaleOp().Set(Gf.Vec3d(228.9194518181, 154.3402608257, 1))
        mesh = UsdGeom.Mesh.Define(self.stage, "/World/Floor/Plane")
        mesh.CreatePointsAttr([(-0.5, -0.5, 0), (0.5, -0.5, 0), (-0.5, 0.5, 0), (0.5, 0.5, 0)])
        mesh.CreateFaceVertexCountsAttr([4])
        mesh.CreateFaceVertexIndicesAttr([0, 1, 3, 2])
        mesh.CreateSubdivisionSchemeAttr("none")
        uv = UsdGeom.PrimvarsAPI(mesh).CreatePrimvar("st", Sdf.ValueTypeNames.TexCoord2fArray, "faceVarying")
        uv.Set([(0, 0), (1, 0), (1, 1), (0, 1)])
        material = UsdShade.Material.Define(self.stage, "/World/Floor/Looks/Material")
        shader = UsdShade.Shader.Define(self.stage, "/World/Floor/Looks/Material/Shader")
        shader.CreateInput("diffuse_texture", Sdf.ValueTypeNames.Asset).Set(Sdf.AssetPath("Ref2.png"))
        material.CreateSurfaceOutput("mdl").ConnectToSource(shader.ConnectableAPI(), "out")
        UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(material)
        with patch.object(occupancy.Image, "open") as image:
            image.return_value.__enter__.return_value.size = (612, 372)
            point = occupancy.floor_h2_waypoint(self.stage, floor.GetPrim())
        self.assertAlmostEqual(point[0], -6.52898263, places=5)
        self.assertAlmostEqual(point[1], -100.11174630, places=5)
        floor.GetPrim().SetCustomDataByKey("warehouseForklift:h2Blueprint", {
            "version": 1, "width": 612, "height": 372, "marker_x": 137.5, "marker_y": 145.5,
        })
        with patch.object(occupancy.Image, "open", side_effect=AssertionError("External blueprint accessed")):
            self.assertEqual(occupancy.floor_h2_waypoint(self.stage, floor.GetPrim()), point)
        floor.GetPrim().SetCustomDataByKey("warehouseForklift:h2Blueprint:width", 600)
        with self.assertRaisesRegex(ValueError, "blueprint"):
            occupancy.floor_h2_waypoint(self.stage, floor.GetPrim())
        floor.GetPrim().SetCustomDataByKey("warehouseForklift:h2Blueprint:width", 612)
        uv.Set([(1, 0), (0, 0), (0, 1), (1, 1)])
        with self.assertRaisesRegex(ValueError, "UV"):
            occupancy.floor_h2_waypoint(self.stage, floor.GetPrim())

    def test_existing_map_reuses_geometry_but_rejects_obstacle_changes(self):
        from pxr import UsdLux
        landmarks = {"charger": "/World/Charger", "z02": "/World/Z02", "z03": "/World/Z03"}
        with tempfile.TemporaryDirectory() as directory:
            output = pathlib.Path(directory) / "map-test"
            asyncio.run(occupancy.generate_map(
                Context(self.stage), Timeline(), tick, output, "/World/Robot", "/World/Floor", landmarks,
                resolution=0.1,
            ))
            UsdGeom.Camera.Define(self.stage, "/Camera").AddTranslateOp().Set(Gf.Vec3d(20))
            UsdLux.DomeLight.Define(self.stage, "/Light").CreateIntensityAttr().Set(1000)
            grid, metadata, found = occupancy.find_existing_map(
                self.stage, [pathlib.Path(directory)], "/World/Robot", "/World/Floor", landmarks,
            )
            self.assertEqual(found, output)
            self.assertEqual(grid.value_at((2, 2)), 0)
            self.assertIn("geometry_signature", metadata)
            self.stage.GetPrimAtPath("/World/Obstacle").GetAttribute("xformOp:translate").Set(Gf.Vec3d(1, 2, 1))
            with self.assertRaisesRegex(ValueError, "Generate an occupancy map"):
                occupancy.find_existing_map(
                    self.stage, [pathlib.Path(directory)], "/World/Robot", "/World/Floor", landmarks,
                )

    def test_legacy_direct_map_records_baseline_without_changing_export(self):
        landmarks = {"charger": "/World/Charger", "z02": "/World/Z02", "z03": "/World/Z03"}
        with tempfile.TemporaryDirectory() as directory:
            output = pathlib.Path(directory) / "map-test"
            asyncio.run(occupancy.generate_map(
                Context(self.stage), Timeline(), tick, output, "/World/Robot", "/World/Floor", landmarks,
                resolution=0.1,
            ))
            metadata_path = output / "scene.json"
            metadata = json.loads(metadata_path.read_text())
            metadata.pop("geometry_signature")
            metadata_path.write_text(json.dumps(metadata))
            original = (output / "map.png").read_bytes()
            with self.assertLogs(occupancy.__name__, level="WARNING"):
                occupancy.find_existing_map(
                    self.stage, [pathlib.Path(directory)], "/World/Robot", "/World/Floor", landmarks,
                )
            self.assertTrue((output / "geometry.sha256").is_file())
            self.assertEqual((output / "map.png").read_bytes(), original)
            self.stage.GetPrimAtPath("/World/Obstacle").GetAttribute("size").Set(2)
            with self.assertRaises(ValueError):
                occupancy.find_existing_map(
                    self.stage, [pathlib.Path(directory)], "/World/Robot", "/World/Floor", landmarks,
                )

    def test_existing_map_rejects_a_forklift_taller_than_its_mapping_band(self):
        landmarks = {"charger": "/World/Charger", "z02": "/World/Z02", "z03": "/World/Z03"}
        with tempfile.TemporaryDirectory() as directory:
            output = pathlib.Path(directory) / "map-test"
            asyncio.run(occupancy.generate_map(
                Context(self.stage), Timeline(), tick, output, "/World/Robot", "/World/Floor", landmarks,
                resolution=0.1,
            ))
            self.stage.GetPrimAtPath("/World/Robot").GetAttribute("size").Set(2)
            with self.assertRaisesRegex(ValueError, "Generate an occupancy map"):
                occupancy.find_existing_map(
                    self.stage, [pathlib.Path(directory)], "/World/Robot", "/World/Floor", landmarks,
                )

    def test_batched_height_clipping_matches_original_polygons(self):
        random = np.random.default_rng(42)
        for size in (3, 4, 6):
            faces = random.uniform(-2, 2, (64, size, 3))
            clipped, counts = occupancy._clip_polygons(faces, (-0.5, 0.75))
            for face, result, count in zip(faces, clipped, counts):
                expected = occupancy._clip_height(face.tolist(), -0.5, True)
                if expected:
                    expected = occupancy._clip_height(expected, 0.75, False)
                self.assertEqual(int(count), len(expected))
                if expected:
                    np.testing.assert_allclose(result[:count], expected, atol=1e-12)

    def test_signature_detects_same_bounds_mesh_edits_but_ignores_robot(self):
        mesh = UsdGeom.Mesh.Define(self.stage, "/World/Mesh")
        mesh.CreatePointsAttr([(0, 0, 0), (1, 0, 0), (1, 1, 1), (0, 1, 0), (0.5, 0.5, 0.5)])
        mesh.CreateFaceVertexCountsAttr([3, 3])
        mesh.CreateFaceVertexIndicesAttr([0, 1, 4, 2, 3, 4])
        signature = occupancy.geometry_signature(self.stage, "/World/Robot")
        self.stage.GetPrimAtPath("/World/Robot").GetAttribute("xformOp:translate").Set(Gf.Vec3d(3))
        self.assertEqual(occupancy.geometry_signature(self.stage, "/World/Robot"), signature)
        points = list(mesh.GetPointsAttr().Get())
        points[-1] = Gf.Vec3f(0.6, 0.5, 0.5)
        mesh.GetPointsAttr().Set(points)
        self.assertNotEqual(occupancy.geometry_signature(self.stage, "/World/Robot"), signature)

    def test_changed_legacy_map_cannot_fall_back_to_an_unbaselined_older_map(self):
        landmarks = {"charger": "/World/Charger", "z02": "/World/Z02", "z03": "/World/Z03"}
        with tempfile.TemporaryDirectory() as directory:
            for name in ("map-1", "map-2"):
                output = pathlib.Path(directory) / name
                asyncio.run(occupancy.generate_map(
                    Context(self.stage), Timeline(), tick, output, "/World/Robot", "/World/Floor", landmarks,
                    resolution=0.1,
                ))
                metadata = json.loads((output / "scene.json").read_text())
                metadata.pop("geometry_signature")
                (output / "scene.json").write_text(json.dumps(metadata))
            occupancy.find_existing_map(
                self.stage, [pathlib.Path(directory)], "/World/Robot", "/World/Floor", landmarks,
            )
            self.stage.GetPrimAtPath("/World/Obstacle").GetAttribute("size").Set(2)
            with self.assertRaises(ValueError):
                occupancy.find_existing_map(
                    self.stage, [pathlib.Path(directory)], "/World/Robot", "/World/Floor", landmarks,
                )

    def test_small_geometry_batches_do_not_wait_one_frame_per_mesh(self):
        for number in range(100):
            cube(self.stage, f"/World/Extra{number}", (2, 2, 1), (1, 1, 1))
        updates = Mock()
        async def next_update():
            updates()
        with tempfile.TemporaryDirectory() as directory, patch.object(occupancy.time, "perf_counter", return_value=0):
            asyncio.run(occupancy.generate_map(
                Context(self.stage), Timeline(), next_update, pathlib.Path(directory) / "map",
                "/World/Robot", "/World/Floor",
                {"charger": "/World/Charger", "z02": "/World/Z02", "z03": "/World/Z03"},
            ))
        self.assertEqual(updates.call_count, 1)

    def test_pixel_row_deduplication_preserves_negative_and_large_coordinates(self):
        rows = np.array([[0, -1, 2000000000, 5], [0, -1, 2000000000, 5],
                         [-2000000000, 2, 0, 1], [1, 0, 2, 3]], dtype=np.int64)
        actual = occupancy._unique_pixel_rows(rows)
        self.assertEqual({tuple(row) for row in actual},
                         {(0, -1, 2000000000, 5), (-2000000000, 2, 0, 1), (1, 0, 2, 3)})
        self.assertEqual(actual.shape, (3, 4))

    def test_shared_mesh_cache_respects_per_reference_geometry_overrides(self):
        source = UsdGeom.Mesh.Define(self.stage, "/Source")
        source.CreatePointsAttr([(0, 0, 0), (1, 0, 0), (0, 1, 0)])
        source.CreateFaceVertexCountsAttr([3])
        source.CreateFaceVertexIndicesAttr([0, 1, 2])
        source.CreateSubdivisionSchemeAttr("none")
        first = self.stage.DefinePrim("/First")
        first.GetReferences().AddInternalReference(source.GetPath())
        second = self.stage.DefinePrim("/Second")
        second.GetReferences().AddInternalReference(source.GetPath())
        UsdGeom.Mesh(second).GetPointsAttr().Set([(0, 0, 0), (2, 0, 0), (0, 2, 0)])
        geometry = {}
        original, _ = occupancy._mesh_data(first, geometry)
        override, _ = occupancy._mesh_data(second, geometry)
        np.testing.assert_array_equal(original[:, :2], [(0, 0), (1, 0), (0, 1)])
        np.testing.assert_array_equal(override[:, :2], [(0, 0), (2, 0), (0, 2)])

    def test_charger_validation_rejects_an_all_free_charger_footprint(self):
        grid = occupancy.MapGrid((-5, -5), (5, 5), 0.1)
        grid.data[:] = 255
        grid.data[90, 90] = 0
        with self.prepare() as prepared:
            prepared.prepare_colliders()
            with self.assertRaisesRegex(ValueError, "Charger"):
                prepared.validate_landmarks(grid)
            grid.mark([(0, -2, 0.5)], 0)
            grid.mark([(3, 0, 1), (-3, 0, 1)], 0)
            prepared.validate_landmarks(grid)

    def test_separate_conveyor_components_keep_separate_approach_bounds(self):
        self.stage.RemovePrim("/World/Z02")
        UsdGeom.Xform.Define(self.stage, "/World/Z02")
        cube(self.stage, "/World/Z02/Belt1", (3, -3, 0.3), (1, 1, 0.5))
        cube(self.stage, "/World/Z02/Belt2", (3, 3, 0.3), (1, 1, 0.5))
        with self.prepare() as prepared:
            bounds = prepared.landmarks["z02"]["approach_bounds"]
            self.assertEqual(len(bounds), 2)
            self.assertTrue(all(b["bounds_max_m"][1] - b["bounds_min_m"][1] == 1 for b in bounds))

    def test_mesh_projection_preserves_concave_free_space_and_instances(self):
        self.stage.RemovePrim("/World/Obstacle")
        root = UsdGeom.Xform.Define(self.stage, "/World/Shape")
        mesh = UsdGeom.Mesh.Define(self.stage, "/World/Shape/L")
        mesh.CreatePointsAttr([(1, 1, 0.3), (3, 1, 0.3), (3, 2, 0.3),
                              (2, 2, 0.3), (2, 3, 0.3), (1, 3, 0.3)])
        mesh.CreateFaceVertexCountsAttr([6])
        mesh.CreateFaceVertexIndicesAttr([0, 1, 2, 3, 4, 5])
        mesh.CreateSubdivisionSchemeAttr("none")
        copy = UsdGeom.Xform.Define(self.stage, "/World/Copy")
        copy.GetPrim().GetReferences().AddInternalReference(root.GetPath())
        copy.AddTranslateOp().Set(Gf.Vec3d(-4, 0, 0))
        copy.GetPrim().SetInstanceable(True)
        cube(self.stage, "/World/Overhead", (0, 2.5, 3), (1, 1, 0.1))
        with self.prepare(resolution=0.1) as prepared:
            grid = asyncio.run(occupancy._geometry_grid(prepared, tick, Mock()))
        for x in (1.5, -2.5):
            self.assertEqual(grid.value_at((x, 2.5)), 0)
            self.assertEqual(grid.value_at((x + 1, 2.5)), 255)
        self.assertEqual(grid.value_at((0, 2.5)), 255)

    def test_height_clipping_blocks_enclosed_volume_and_retains_floor_unknowns(self):
        self.stage.RemovePrim("/World/Obstacle")
        cube(self.stage, "/World/Tall", (2, 2, 1.5), (1, 1, 3))
        with self.prepare(resolution=0.1) as prepared:
            grid = asyncio.run(occupancy._geometry_grid(prepared, tick, Mock()))
        self.assertNotEqual(grid.value_at((2, 2)), 255)
        self.assertEqual(grid.value_at((1.5, 2)), 0)
        self.assertEqual(grid.value_at((1, 2)), 255)

    def test_file_repair_preserves_placement_over_payload_root_transform(self):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            asset = Usd.Stage.CreateNew(str(root / "rail.usda"))
            rail = UsdGeom.Xform.Define(asset, "/Root")
            rail.AddScaleOp().Set(Gf.Vec3f(100))
            cube(asset, "/Root/Shape", (0, 0, 50), (10, 10, 100))
            asset.SetDefaultPrim(rail.GetPrim())
            asset.GetRootLayer().Save()
            scene = Usd.Stage.CreateNew(str(root / "scene.usda"))
            prim = UsdGeom.Xformable(scene.DefinePrim("/Rail"))
            prim.AddTranslateOp().Set(Gf.Vec3d(3, 4, 0))
            prim.AddScaleOp().Set(Gf.Vec3f(0.01))
            prim.GetPrim().GetPayloads().AddPayload(str(root / "missing" / "rail.usda"))
            scene.GetRootLayer().Save()
            outer = Usd.Stage.CreateNew(str(root / "assembly.usda"))
            outer.DefinePrim("/Rail").GetReferences().AddReference(str(root / "scene.usda"), "/Rail")
            scene = outer
            prim = UsdGeom.Xform(scene.GetPrimAtPath("/Rail"))
            before = prim.GetLocalTransformation()
            prepared = object.__new__(occupancy.MapPreparation)
            prepared.stage, prepared.repairs, prepared.warnings = scene, [], []
            prepared.layer = Sdf.Layer.CreateAnonymous()
            scene.GetSessionLayer().subLayerPaths.insert(0, prepared.layer.identifier)
            with Usd.EditContext(scene, prepared.layer):
                prepared._repair_geometry()
            self.assertTrue(Gf.IsClose(prim.GetLocalTransformation(), before, 1e-8))
            bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default"]).ComputeWorldBound(prim.GetPrim()).ComputeAlignedRange()
            self.assertAlmostEqual(bounds.GetMax()[2], 1)

    def test_scene_bounds_height_and_exclusion_are_restored(self):
        before = self.stage.GetRootLayer().ExportToString()
        with self.prepare(resolution=0.1) as prepared:
            self.assertAlmostEqual(prepared.floor_z, 0)
            self.assertAlmostEqual(prepared.upper[2], 2.1)
            self.assertAlmostEqual(prepared.lower[2], 0.02)
            self.assertEqual(prepared.seed[:2], (0, 0))
            self.assertFalse(self.stage.GetPrimAtPath("/World/Robot").IsActive())
            self.assertIn("z03", prepared.landmarks)
        self.assertTrue(self.stage.GetPrimAtPath("/World/Robot").IsActive())
        self.assertEqual(list(self.stage.GetSessionLayer().subLayerPaths), [])
        self.assertEqual(self.stage.GetRootLayer().ExportToString(), before)

    def test_stage_units_are_converted_to_meters(self):
        UsdGeom.SetStageMetersPerUnit(self.stage, 0.01)
        with self.prepare(resolution=0.01) as prepared:
            self.assertAlmostEqual(prepared.cell_size, 1.0)
            self.assertAlmostEqual(prepared.floor_z, 0)
            self.assertAlmostEqual(prepared.lower[2], 2.0)
            self.assertAlmostEqual(prepared.upper[2], 12.0)

    def test_rejects_invalid_inputs_without_scene_edits(self):
        for value in (0, -1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                self.prepare(resolution=value)
        with self.assertRaises(ValueError):
            self.prepare(floor_clearance=-1)
        UsdGeom.SetStageUpAxis(self.stage, UsdGeom.Tokens.y)
        with self.assertRaises(ValueError):
            self.prepare()
        self.assertEqual(list(self.stage.GetSessionLayer().subLayerPaths), [])

    def test_missing_geometry_fails_closed_and_rolls_back(self):
        self.stage.OverridePrim("/World/Missing").GetReferences().AddReference("missing_rack.usd")
        with self.assertRaisesRegex(ValueError, "Unresolved geometry"):
            with self.prepare():
                pass
        self.assertEqual(list(self.stage.GetSessionLayer().subLayerPaths), [])

    def test_broken_internal_guard_reference_blocks_export(self):
        self.stage.OverridePrim("/World/Guard").GetReferences().AddInternalReference("/World/MissingGuard")
        with self.assertRaisesRegex(ValueError, "Unresolved reference prim path"):
            with self.prepare():
                pass
        self.assertEqual(list(self.stage.GetSessionLayer().subLayerPaths), [])

    def test_approved_guard_replacement_keeps_source_scale_and_parent_pose(self):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            asset_dir = root / "SubUSDs"
            asset_dir.mkdir(parents=True)
            asset = Usd.Stage.CreateNew(str(asset_dir / "Grill_small.usd"))
            source = UsdGeom.Xform.Define(asset, "/root")
            source.AddScaleOp().Set(Gf.Vec3d(100))
            cube(asset, "/root/Mesh", (0, 0, 0.85), (0.7, 0.15, 1.7))
            asset.SetDefaultPrim(source.GetPrim())
            asset.GetRootLayer().Save()
            stingray = Usd.Stage.CreateNew(str(root / "Stingray_Assembly.usd"))
            guard = UsdGeom.Xform.Define(stingray, "/World/Long_Grill/Guard")
            guard.AddTranslateOp().Set(Gf.Vec3d(2, 3, 0))
            guard.AddScaleOp().Set(Gf.Vec3d(0.01))
            guard.GetPrim().GetReferences().AddInternalReference("/World/Fence/WireMachineGuard_A02_01")
            stingray.DefinePrim("/World/OtherRail").GetPayloads().AddPayload("./wrong/Grill_small.usd")
            stingray.SetDefaultPrim(stingray.GetPrimAtPath("/World"))
            stingray.GetRootLayer().Save()
            self.stage.GetRootLayer().Export(str(root / "Final_Assembly.usd"))
            stage = Usd.Stage.Open(str(root / "Final_Assembly.usd"))
            stage.DefinePrim("/World/Stingray").GetReferences().AddReference(str(root / "Stingray_Assembly.usd"))
            prim = stage.GetPrimAtPath("/World/Stingray/Long_Grill/Guard")
            before = UsdGeom.XformCache().GetLocalToWorldTransform(prim)
            repairs = occupancy.SceneReferenceRepairs(stage)
            try:
                actual = UsdGeom.XformCache().GetLocalToWorldTransform(prim)
                self.assertTrue(Gf.IsClose(actual, before, 1e-6))
                self.assertTrue(stage.GetPrimAtPath(str(prim.GetPath()) + "/ReplacementGeometry/Mesh"))
                bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_]).ComputeWorldBound(prim).ComputeAlignedRange()
                self.assertAlmostEqual(bounds.GetMax()[2], 1.7, places=5)
                self.assertEqual(len(repairs.records), 1)
                with occupancy.MapPreparation(
                    stage, "/World/Robot", "/World/Floor",
                    {"charger": "/World/Charger", "z02": "/World/Z02", "z03": "/World/Z03"},
                ):
                    pass
                self.assertTrue(stage.GetPrimAtPath(str(prim.GetPath()) + "/ReplacementGeometry/Mesh"))
                with Usd.EditContext(stage, repairs.layer):
                    stage.RemovePrim(str(prim.GetPath()) + "/ReplacementGeometry")
                with self.assertRaisesRegex(ValueError, "replacement geometry was removed"):
                    with occupancy.MapPreparation(
                        stage, "/World/Robot", "/World/Floor",
                        {"charger": "/World/Charger", "z02": "/World/Z02", "z03": "/World/Z03"},
                    ):
                        pass
            finally:
                repairs.close()
            self.assertTrue(prim.GetPrimIndex().localErrors)
            self.assertEqual(list(stage.GetSessionLayer().subLayerPaths), [])

    def test_approved_tote_box_alias_is_repaired_only_in_the_session_layer(self):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            subusd = root / "SubUSDs"
            subusd.mkdir()
            asset = Usd.Stage.CreateNew(str(subusd / "AutoStore_Totebox.usd"))
            world = UsdGeom.Xform.Define(asset, "/World")
            cube(asset, "/World/Box", (0, 0, 0), (0.3, 0.4, 0.2))
            asset.SetDefaultPrim(world.GetPrim())
            asset.GetRootLayer().Save()
            grill = Usd.Stage.CreateNew(str(subusd / "Grill.usd"))
            grill_world = UsdGeom.Xform.Define(grill, "/World")
            cube(grill, "/World/Guard", (0, 0, 0.85), (0.7, 0.15, 1.7))
            grill.SetDefaultPrim(grill_world.GetPrim())
            grill.GetRootLayer().Save()

            source = Usd.Stage.CreateNew(str(root / "Final_Assembly.usd"))
            UsdGeom.SetStageUpAxis(source, UsdGeom.Tokens.z)
            UsdGeom.Xform.Define(source, "/World/Floor")
            UsdGeom.Xform.Define(source, "/World/Robot")
            box = UsdGeom.Xform.Define(source, "/World/ToteBox")
            box.GetPrim().GetPayloads().AddPayload("./SubUSDs/AutoStore_Totebox_1.usd")
            guard = UsdGeom.Xform.Define(source, "/World/GuardRail")
            guard.GetPrim().GetPayloads().AddPayload("./SubUSDs/Grill_1.usd")
            copy = source.DefinePrim("/World/ToteBoxCopy", "Xform")
            copy.GetReferences().AddInternalReference("/World/ToteBox")
            copy.SetInstanceable(True)
            source.SetDefaultPrim(source.GetPrimAtPath("/World"))
            source.GetRootLayer().Save()
            stage = Usd.Stage.Open(str(root / "Final_Assembly.usd"))
            tote = stage.GetPrimAtPath("/World/ToteBox")

            repairs = occupancy.MapPreparation(
                stage, "/World/Robot", "/World/Floor", {},
            )
            try:
                repairs.prepare_geometry()
                self.assertFalse(tote.GetPrimIndex().localErrors)
                self.assertTrue(stage.GetPrimAtPath("/World/ToteBox/Box").IsA(UsdGeom.Cube))
                self.assertTrue(stage.GetPrimAtPath("/World/GuardRail/Guard").IsA(UsdGeom.Cube))
                self.assertTrue(stage.GetPrimAtPath("/World/ToteBoxCopy/Box").IsA(UsdGeom.Cube))
                self.assertFalse(stage.GetRootLayer().dirty)
                tote_repair = next(item for item in repairs.repairs if item["old_asset"].endswith("AutoStore_Totebox_1.usd"))
                grill_repair = next(item for item in repairs.repairs if item["old_asset"].endswith("Grill_1.usd"))
                self.assertEqual(tote_repair["asset"], str(subusd / "AutoStore_Totebox.usd"))
                self.assertEqual(grill_repair["asset"], str(subusd / "Grill.usd"))
            finally:
                repairs.close()
            self.assertTrue(tote.GetPrimIndex().localErrors)
            self.assertEqual(list(stage.GetSessionLayer().subLayerPaths), [])

    def test_failed_approved_replacement_rolls_back_instead_of_omitting_guard(self):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            self.stage.GetRootLayer().Export(str(root / "Stingray_Assembly.usd"))
            stage = Usd.Stage.Open(str(root / "Stingray_Assembly.usd"))
            stage.DefinePrim("/World/Guard").GetReferences().AddInternalReference("/World/Fence/WireMachineGuard_A02_01")
            with self.assertRaisesRegex(ValueError, "Grill_small"):
                occupancy.SceneReferenceRepairs(stage)
            self.assertEqual(list(stage.GetSessionLayer().subLayerPaths), [])

    def test_verified_truck_path_relocation_keeps_loaded_geometry(self):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            self.stage.GetRootLayer().Export(str(root / "Final_Assembly.usd"))
            stage = Usd.Stage.Open(str(root / "Final_Assembly.usd"))
            source = UsdGeom.Xform.Define(stage, "/World/Inbound_outboundarea_final/InBound_Area/truck")
            cube(stage, str(source.GetPath()) + "/Body", (2, 2, 1), (1, 1, 2))
            broken = stage.DefinePrim("/World/TruckCopy", "Xform")
            broken.GetReferences().AddInternalReference("/World/Inbound_outboundarea_final/Truck/truck")
            repairs = occupancy.SceneReferenceRepairs(stage)
            try:
                self.assertTrue(stage.GetPrimAtPath("/World/TruckCopy/Body").IsA(UsdGeom.Cube))
                self.assertEqual(len(repairs.records), 1)
                self.assertFalse(broken.GetPrimIndex().localErrors)
            finally:
                repairs.close()

    def test_unique_collected_geometry_repair_is_temporary(self):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            asset = Usd.Stage.CreateNew(str(root / "rack.usda"))
            asset.SetDefaultPrim(cube(asset, "/Rack", (2, 2, 1), (1, 1, 2)))
            asset.GetRootLayer().Save()
            layer = self.stage.GetRootLayer()
            layer.Export(str(root / "scene.usda"))
            stage = Usd.Stage.Open(str(root / "scene.usda"))
            missing = stage.OverridePrim("/World/Rack")
            missing.GetReferences().AddReference("./wrong/rack.usda")
            with occupancy.MapPreparation(
                stage, "/World/Robot", "/World/Floor",
                {"charger": "/World/Charger", "z02": "/World/Z02", "z03": "/World/Z03"},
            ) as prepared:
                self.assertTrue(stage.GetPrimAtPath("/World/Rack").IsA(UsdGeom.Cube))
                self.assertEqual(len(prepared.repairs), 1)
            self.assertFalse(stage.GetPrimAtPath("/World/Rack").IsA(UsdGeom.Cube))

    def test_world_positions_export_with_correct_ros_orientation(self):
        grid = occupancy.MapGrid((-2, -1), (2, 2), 1.0)
        grid.mark([(-1.5, -0.5, 0), (0.5, 1.5, 0)], 255)
        grid.mark([(1.5, -0.5, 0)], 0)
        self.assertEqual(grid.value_at((-1.5, -0.5)), 255)
        self.assertEqual(grid.value_at((-0.5, -0.5)), 205)
        self.assertEqual(grid.value_at((1.5, -0.5)), 0)
        with tempfile.TemporaryDirectory() as directory:
            output = grid.save(pathlib.Path(directory) / "export", {"scene": "test"})
            from PIL import Image
            with Image.open(output / "map.png") as image:
                self.assertEqual(image.size, (4, 3))
                self.assertEqual(image.getpixel((3, 2)), 0)
                self.assertEqual(image.getpixel((2, 0)), 255)
            self.assertIn("origin: [-2.0, -1.0, 0.0]", (output / "map.yaml").read_text())
            self.assertTrue((output / "scene.json").exists())
            loaded, metadata = occupancy.MapGrid.load(output)
            self.assertEqual(loaded.origin, grid.origin)
            self.assertEqual(metadata["scene"], "test")
            self.assertTrue((loaded.data == grid.data).all())

    def test_semantic_layers_support_a_bounded_charger_without_conveyor_components(self):
        cube(self.stage, "/World/ChargerOverlap", (0.25, -2, 0.5), (0.2, 0.2, 1))
        landmarks = {"charger": "/World/Charger", "z02": "/World/Z02", "z03": "/World/Z03"}
        with tempfile.TemporaryDirectory() as directory:
            output = pathlib.Path(directory) / "map"
            asyncio.run(occupancy.generate_map(
                Context(self.stage), Timeline(), tick, output, "/World/Robot", "/World/Floor",
                landmarks, resolution=0.1, semantic_targets={"charger": {"/World/Charger": []}}))
            grid, target, other = occupancy.load_obstacle_masks(output, "/World/Charger")
            y = int((-2 - grid.origin[1]) / grid.resolution)
            x = int((0.25 - grid.origin[0]) / grid.resolution)
            self.assertTrue(target[y, x])
            self.assertTrue(other[y, x])
            x = int((-0.25 - grid.origin[0]) / grid.resolution)
            self.assertTrue(target[y, x])
            self.assertFalse(other[y, x])

    def test_semantic_layers_preserve_overlapping_obstacles_and_nested_pallet(self):
        cube(self.stage, "/World/Overlap", (2.6, 0, 1), (1, 1, 2))
        UsdGeom.Xform.Define(self.stage, "/World/Z02/Pallet_Base_001")
        cube(self.stage, "/World/Z02/Pallet_Base_001/Pallet_Base_001",
             (0.3, 0, 0), (0.2, 0.2, 0.5))
        landmarks = {"charger": "/World/Charger", "z02": "/World/Z02", "z03": "/World/Z03"}
        original_geometry_grid = occupancy._geometry_grid
        async def geometry_with_unknown(*args):
            grid = await original_geometry_grid(*args)
            grid.data[int((3.5 - grid.origin[1]) / grid.resolution),
                      int((0.5 - grid.origin[0]) / grid.resolution)] = 205
            return grid
        with tempfile.TemporaryDirectory() as directory:
            output = pathlib.Path(directory) / "map"
            with patch.object(occupancy, "_geometry_grid", side_effect=geometry_with_unknown):
                asyncio.run(occupancy.generate_map(
                    Context(self.stage), Timeline(), tick, output, "/World/Robot", "/World/Floor",
                    landmarks, resolution=0.1, semantic_targets={"z02": None}))
            grid, target, other = occupancy.load_obstacle_masks(output, "/World/Z02")
            def at(mask, x, y):
                return mask[int((y - grid.origin[1]) / grid.resolution),
                            int((x - grid.origin[0]) / grid.resolution)]
            self.assertTrue(at(target, 2.8, 0))
            self.assertTrue(at(other, 2.8, 0))
            self.assertTrue(at(other, 2.2, 0))
            self.assertTrue(at(target, 3.3, 0))
            self.assertTrue(at(other, 3.3, 0))
            self.assertAlmostEqual(grid.resolution, 0.01)
            self.assertTrue(at(other, 0.55, 3.55))

    def test_semantic_layers_group_verified_coincident_geometry_without_hiding_other_obstacles(self):
        cube(self.stage, "/World/Duplicate", (3, 0, 1), (1, 1, 2))
        cube(self.stage, "/World/Overlap", (2.6, 0, 1), (0.2, 0.2, 2))
        landmarks = {"charger": "/World/Charger", "z02": "/World/Z02", "z03": "/World/Z03"}
        selection = {"z02": {"/World/Z02": {"protected": [], "coincident": ["/World/Duplicate"]}}}
        with tempfile.TemporaryDirectory() as directory:
            output = pathlib.Path(directory) / "map"
            asyncio.run(occupancy.generate_map(
                Context(self.stage), Timeline(), tick, output, "/World/Robot", "/World/Floor",
                landmarks, resolution=0.1, semantic_targets=selection))
            grid, target, other = occupancy.load_obstacle_masks(output, "/World/Z02")
            def at(mask, x, y):
                return mask[int((y - grid.origin[1]) / grid.resolution),
                            int((x - grid.origin[0]) / grid.resolution)]
            self.assertTrue(at(target, 3.3, 0))
            self.assertFalse(at(other, 3.3, 0))
            self.assertTrue(at(other, 2.6, 0))
            self.assertTrue(at(target, 2.6, 0))

    def test_semantic_layers_reject_noncoincident_geometry(self):
        duplicate = cube(self.stage, "/World/Duplicate", (3.01, 0, 1), (1, 1, 2))
        landmarks = {"charger": "/World/Charger", "z02": "/World/Z02", "z03": "/World/Z03"}
        selection = {"z02": {"/World/Z02": {"protected": [], "coincident": [str(duplicate.GetPath())]}}}
        for change in ("transform", "geometry", "extra_child"):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as directory:
                if change == "geometry":
                    duplicate.GetAttribute("xformOp:translate").Set(Gf.Vec3d(3, 0, 1))
                    duplicate.GetAttribute("size").Set(2)
                elif change == "extra_child":
                    duplicate.GetAttribute("size").Set(1)
                    cube(self.stage, "/World/Duplicate/Extra", (0, 0, 0), (0.1, 0.1, 0.1))
                output = pathlib.Path(directory) / "map"
                with self.assertRaisesRegex(ValueError, "[Cc]oincident"):
                    asyncio.run(occupancy.generate_map(
                        Context(self.stage), Timeline(), tick, output, "/World/Robot", "/World/Floor",
                        landmarks, resolution=0.1, semantic_targets=selection))
                self.assertFalse(output.exists())

    def test_coincident_target_keeps_both_pallets_as_other_obstacles(self):
        cube(self.stage, "/World/Duplicate", (3, 0, 1), (1, 1, 2))
        for root in ("/World/Z02", "/World/Duplicate"):
            UsdGeom.Xform.Define(self.stage, root + "/Pallet_Base_001")
            cube(self.stage, root + "/Pallet_Base_001/Pallet_Base_001", (0, 0, 0), (0.2, 0.2, 0.2))
        landmarks = {"charger": "/World/Charger", "z02": "/World/Z02", "z03": "/World/Z03"}
        selection = {"z02": {"/World/Z02": {"protected": [], "coincident": ["/World/Duplicate"]}}}
        with tempfile.TemporaryDirectory() as directory:
            output = pathlib.Path(directory) / "map"
            asyncio.run(occupancy.generate_map(
                Context(self.stage), Timeline(), tick, output, "/World/Robot", "/World/Floor",
                landmarks, resolution=0.1, semantic_targets=selection))
            grid, _, other = occupancy.load_obstacle_masks(output, "/World/Z02")
            x, y = (int((value - origin) / grid.resolution) for value, origin in zip((3, 0), grid.origin))
            self.assertTrue(other[y, x])
            metadata = json.loads((output / "scene.json").read_text())
            protected = metadata["semantic_obstacles"]["regions"][0]["protected_descendants"]
            self.assertIn("/World/Z02/Pallet_Base_001/Pallet_Base_001", protected)
            self.assertIn("/World/Duplicate/Pallet_Base_001/Pallet_Base_001", protected)

    def test_semantic_layers_fail_closed_for_legacy_missing_and_corrupt_files(self):
        landmarks = {"charger": "/World/Charger", "z02": "/World/Z02", "z03": "/World/Z03"}
        with tempfile.TemporaryDirectory() as directory:
            output = pathlib.Path(directory) / "map"
            asyncio.run(occupancy.generate_map(
                Context(self.stage), Timeline(), tick, output, "/World/Robot", "/World/Floor",
                landmarks, resolution=0.1, semantic_targets={"z02": None}))
            with self.assertRaisesRegex(ValueError, "target"):
                occupancy.load_obstacle_masks(output, "/World/NotATarget")
            metadata = json.loads((output / "scene.json").read_text())
            layers = metadata.pop("semantic_obstacles")
            (output / "scene.json").write_text(json.dumps(metadata))
            with self.assertRaisesRegex(ValueError, "semantic"):
                occupancy.load_obstacle_masks(output, "/World/Z02")
            metadata["semantic_obstacles"] = layers
            (output / "scene.json").write_text(json.dumps(metadata))
            target_file = output / layers["regions"][0]["target"]["file"]
            original = target_file.read_bytes()
            target_file.write_bytes(b"corrupt")
            with self.assertRaisesRegex(ValueError, "checksum"):
                occupancy.load_obstacle_masks(output, "/World/Z02")
            target_file.write_bytes(original)

            layers["regions"][0]["origin_m"][0] += 1
            (output / "scene.json").write_text(json.dumps(metadata))
            with self.assertRaisesRegex(ValueError, "metadata checksum"):
                occupancy.load_obstacle_masks(output, "/World/Z02")
            layers["regions"][0]["origin_m"][0] -= 1
            (output / "scene.json").write_text(json.dumps(metadata))
            (output / layers["regions"][0]["other"]["file"]).unlink()
            with self.assertRaisesRegex(ValueError, "semantic"):
                occupancy.load_obstacle_masks(output, "/World/Z02")

    def test_invalid_semantic_targets_fail_without_export(self):
        landmarks = {"charger": "/World/Charger", "z02": "/World/Z02", "z03": "/World/Z03"}
        cases = ({"z02": {"/World/Unknown": []}},
                 {"z02": {"/World/Z02": ["/World/Z02/Missing"]}})
        for targets in cases:
            with self.subTest(targets=targets), tempfile.TemporaryDirectory() as directory:
                output = pathlib.Path(directory) / "map"
                with self.assertRaisesRegex(ValueError, "semantic target|protected geometry"):
                    asyncio.run(occupancy.generate_map(
                        Context(self.stage), Timeline(), tick, output, "/World/Robot", "/World/Floor",
                        landmarks, resolution=0.1, semantic_targets=targets))
                self.assertFalse(output.exists())
                self.assertTrue(self.stage.GetPrimAtPath("/World/Robot").IsActive())

    def test_loading_rejects_mismatched_or_corrupt_occupancy_image(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as directory:
            grid = occupancy.MapGrid((0, 0), (2, 2), 1)
            output = grid.save(pathlib.Path(directory) / "export", {})
            Image.new("L", (3, 2), 255).save(output / "map.png")
            with self.assertRaisesRegex(ValueError, "metadata"):
                occupancy.MapGrid.load(output)
            Image.new("L", (2, 2), 123).save(output / "map.png")
            with self.assertRaisesRegex(ValueError, "unsupported"):
                occupancy.MapGrid.load(output)

    def test_invalid_native_points_and_empty_map_are_rejected(self):
        grid = occupancy.MapGrid((0, 0), (2, 2), 1)
        for point in ((float("nan"), 0, 0), (20, 20, 0)):
            with self.assertRaises(ValueError):
                grid.mark([point], 0)
        with self.assertRaisesRegex(ValueError, "free"):
            grid.validate((0.5, 0.5))
        grid.mark([(0.5, 0.5, 0)], 255)
        with self.assertRaisesRegex(ValueError, "occupied"):
            grid.validate((0.5, 0.5))
        grid.mark([(1.5, 1.5, 0)], 0)
        grid.validate((0.5, 0.5))
        with self.assertRaisesRegex(ValueError, "starting"):
            grid.validate((1.5, 1.5))

    def test_async_generation_restores_timeline_after_failure(self):
        timeline = Timeline()
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(occupancy, "_geometry_grid", side_effect=RuntimeError("projection failed")):
                with self.assertRaisesRegex(RuntimeError, "projection failed"):
                    asyncio.run(occupancy.generate_map(
                        Context(self.stage), timeline, tick, pathlib.Path(directory),
                        "/World/Robot", "/World/Floor",
                        {"charger": "/World/Charger", "z02": "/World/Z02", "z03": "/World/Z03"},
                    ))
        self.assertTrue(timeline.stopped)
        self.assertEqual(list(self.stage.GetSessionLayer().subLayerPaths), [])

    def test_cancellation_restores_scene_before_any_export(self):
        async def cancelled_tick():
            raise asyncio.CancelledError()

        timeline = Timeline()
        with tempfile.TemporaryDirectory() as directory:
            output = pathlib.Path(directory) / "map"
            with self.assertRaises(asyncio.CancelledError):
                asyncio.run(occupancy.generate_map(
                    Context(self.stage), timeline, cancelled_tick, output,
                    "/World/Robot", "/World/Floor",
                    {"charger": "/World/Charger", "z02": "/World/Z02", "z03": "/World/Z03"},
                ))
            self.assertFalse(output.exists())
        self.assertTrue(timeline.stopped)
        self.assertTrue(self.stage.GetPrimAtPath("/World/Robot").IsActive())
        self.assertEqual(list(self.stage.GetSessionLayer().subLayerPaths), [])

    def test_cancellation_during_geometry_batches_restores_scene(self):
        for number in range(300):
            cube(self.stage, f"/World/Extra{number}", (2, 2, 1), (1, 1, 1))
        before = self.stage.GetRootLayer().ExportToString()
        partial_counts = []

        async def cancel_during_preparation():
            count = raster.call_count
            if count:
                self.assertLess(count, 300, "Geometry projection must yield before processing the whole scene")
                partial_counts.append(count)
                raise asyncio.CancelledError()

        with tempfile.TemporaryDirectory() as directory:
            output = pathlib.Path(directory) / "map"
            with patch.object(occupancy.time, "perf_counter", side_effect=itertools.count(0, 0.05)), patch.object(
                    occupancy, "_rasterize_geometry", wraps=occupancy._rasterize_geometry) as raster:
                with self.assertRaises(asyncio.CancelledError):
                    asyncio.run(occupancy.generate_map(
                        Context(self.stage), Timeline(), cancel_during_preparation, output,
                        "/World/Robot", "/World/Floor",
                        {"charger": "/World/Charger", "z02": "/World/Z02", "z03": "/World/Z03"},
                    ))
            self.assertFalse(output.exists())
