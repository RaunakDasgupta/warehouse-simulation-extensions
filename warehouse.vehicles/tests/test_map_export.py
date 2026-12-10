import asyncio
import contextlib
import importlib.util
import io
import math
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch
from pxr import Usd, UsdGeom


root = Path(__file__).parents[1] / "forklift_nav2"
sys.path.insert(0, str(root))
try:
    spec = importlib.util.spec_from_file_location("map_export_test", root / "map_export.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
finally:
    sys.path.remove(str(root))


class MapExportTests(unittest.TestCase):
    def test_scene_profile_detects_forklift_and_charger_in_collected_assembly(self):
        stage = Usd.Stage.CreateInMemory()
        for path in ("/World/Forklift", "/World/Refrence_plane", "/World/Forklift_charger"):
            UsdGeom.Xform.Define(stage, path)

        robot, floor, landmarks, targets = module.map_config_for_stage(stage)

        self.assertEqual(robot, "/World/Forklift")
        self.assertEqual(floor, "/World/Refrence_plane")
        self.assertEqual(landmarks["charger"], "/World/Forklift_charger")
        self.assertIn("/World/Forklift_charger", targets["charger"])

    def test_scene_profile_selects_vehicle_inside_fleet_group(self):
        stage = Usd.Stage.CreateInMemory()
        for path in (
            "/World/Forklift", "/World/Forklift/Forklift_B01_PR_V_NVD_01",
            "/World/Refrence_plane", "/World/Forklift_charger",
        ):
            UsdGeom.Xform.Define(stage, path)

        robot, _, _, _ = module.map_config_for_stage(stage)

        self.assertEqual(robot, "/World/Forklift/Forklift_B01_PR_V_NVD_01")

    def test_scene_profile_keeps_commissioned_paths_when_available(self):
        stage = Usd.Stage.CreateInMemory()
        robot_path = "/World/Forklift_B01_PR_V_NVD_01"
        floor_path = "/World/Refrence_plane"
        charger_path = "/World/sm_Forklift_charger_a01_01"
        for path in (robot_path, floor_path, charger_path):
            UsdGeom.Xform.Define(stage, path)

        robot, floor, landmarks, targets = module.map_config_for_stage(stage)

        self.assertEqual(robot, robot_path)
        self.assertEqual(floor, floor_path)
        self.assertEqual(landmarks["charger"], charger_path)
        self.assertIn(charger_path, targets["charger"])

    def test_source_fingerprint_detects_unsaved_edits_without_serializing_a_large_usd(self):
        with tempfile.TemporaryDirectory() as temporary:
            stage = Usd.Stage.CreateNew(str(Path(temporary) / "Final_Assembly.usd"))
            cube = UsdGeom.Cube.Define(stage, "/Cube")
            stage.GetRootLayer().Save()
            original = module.source_fingerprint(stage)
            self.assertFalse(original[1])
            cube.CreateSizeAttr(2)
            self.assertNotEqual(module.source_fingerprint(stage), original)

    def test_invalid_resolution_is_rejected_before_opening_the_scene(self):
        for resolution in (0, -1, math.nan, math.inf):
            with self.subTest(resolution=resolution), patch.object(module.Usd.Stage, "Open") as opened:
                with self.assertRaises(ValueError):
                    asyncio.run(module.export_scene(Path("warehouse.usd"), resolution))
                opened.assert_not_called()

    def test_generation_uses_local_output_and_validates_every_semantic_region(self):
        stage = Mock()
        stage.GetRootLayer.return_value.ExportToString.return_value = "unchanged root layer"
        occupancy = module.occupancy
        directory = occupancy.MAP_DIRECTORY / "map-test"
        metadata = {
            "resolution_m": 0.05, "origin_m": [0, 0], "size_cells": [2, 2],
            "occupied_cells": 1, "free_cells": 3, "unknown_cells": 0,
            "semantic_obstacles": {"regions": [{"prim": "conveyor"}, {"prim": "charger"}]},
        }
        generator = AsyncMock(return_value=directory)
        references = Mock(records=[{"reference": "verified"}])
        validation = Mock()
        with patch.object(module.Usd.Stage, "Open", return_value=stage), \
                patch.object(occupancy, "SceneReferenceRepairs", return_value=references), \
                patch.object(occupancy, "generate_map", generator), \
                patch.object(occupancy, "MapPreparation", return_value=validation), \
                patch.object(occupancy, "find_existing_map", return_value=(Mock(), metadata, directory)), \
                patch.object(occupancy, "load_obstacle_masks") as masks, \
                patch.object(module, "map_config_for_stage", return_value=(
                    "/World/Robot", "/World/Floor", {}, {"charger": {"charger": []}},
                )), \
                patch.object(Path, "read_text", return_value=(
                    "image: map.png\nmode: trinary\nresolution: 0.05\norigin: [0, 0, 0]\n"
                    "negate: 0\noccupied_thresh: 0.65\nfree_thresh: 0.196\n")), \
                contextlib.redirect_stdout(io.StringIO()):
            result = asyncio.run(module.export_scene(Path("warehouse.usd"), 0.05))
        self.assertEqual(result, directory)
        self.assertEqual(generator.call_args.args[3].parent, occupancy.MAP_DIRECTORY)
        self.assertEqual(generator.call_args.kwargs["scene_repairs"], references.records)
        self.assertEqual(generator.call_args.kwargs["semantic_targets"], {"charger": {"charger": []}})
        self.assertEqual([call.args[1] for call in masks.call_args_list], ["conveyor", "charger"])
        validation.prepare_geometry.assert_called_once()
        validation.close.assert_called_once()
        references.close.assert_called_once()
        stage.GetRootLayer.return_value.Save.assert_not_called()

    def test_map_validation_closes_geometry_and_reference_repairs_on_failure(self):
        stage = Mock()
        stage.GetRootLayer.return_value.ExportToString.return_value = "unchanged root layer"
        references = Mock(records=[])
        validation = Mock()
        with patch.object(module.Usd.Stage, "Open", return_value=stage), \
                patch.object(module, "map_config_for_stage", return_value=(
                    "/World/Robot", "/World/Floor", {}, {},
                )), \
                patch.object(module.occupancy, "SceneReferenceRepairs", return_value=references), \
                patch.object(module.occupancy, "MapPreparation", return_value=validation), \
                patch.object(module.occupancy, "generate_map", AsyncMock(return_value=Path("map-test"))), \
                patch.object(
                    module.occupancy, "find_existing_map",
                    side_effect=ValueError("saved landmark bounds changed"),
                ):
            with self.assertRaisesRegex(ValueError, "saved landmark bounds changed"):
                asyncio.run(module.export_scene(Path("warehouse.usd"), 0.05))
        validation.prepare_geometry.assert_called_once()
        validation.close.assert_called_once()
        references.close.assert_called_once()

    def test_failed_generation_closes_temporary_repairs_and_reports_failure(self):
        with patch.object(module.Usd.Stage, "Open", return_value=Mock()), \
                patch.object(module.occupancy, "SceneReferenceRepairs") as references, \
                patch.object(module.occupancy, "generate_map", AsyncMock(side_effect=ValueError("blocked scene"))):
            with self.assertRaisesRegex(ValueError, "blocked scene"):
                asyncio.run(module.export_scene(Path("warehouse.usd"), 0.05))
        references.return_value.close.assert_called_once()

    def test_unreadable_scene_fails_without_creating_a_map(self):
        with patch.object(module.Usd.Stage, "Open", return_value=None):
            with self.assertRaisesRegex(ValueError, "Cannot open"):
                asyncio.run(module.export_scene(Path("warehouse.usd"), 0.05))

    def test_main_returns_nonzero_and_logs_export_errors(self):
        with patch.object(sys, "argv", ["map_export.py", "--scene", "warehouse.usd"]), \
                patch.object(module, "export_scene", AsyncMock(side_effect=ValueError("invalid geometry"))), \
                patch.object(module.logging, "exception") as error:
            self.assertEqual(module.main(), 1)
        error.assert_called_once()

    def test_main_reports_the_persisted_map_on_success(self):
        with patch.object(sys, "argv", ["map_export.py", "--scene", "warehouse.usd"]), \
                patch.object(module, "export_scene", AsyncMock(return_value=Path("map-test"))), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(module.main(), 0)
        self.assertIn("MAP_COMPLETE", output.getvalue())

    def test_default_input_is_the_bundled_standalone_final_assembly(self):
        with patch.object(sys, "argv", ["map_export.py"]), \
                patch.object(module, "export_scene", AsyncMock(return_value=Path("map-test"))) as export, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(module.main(), 0)
        self.assertEqual(export.call_args.args[0], root.parent / "scenes" / "Final_Assembly.usd")
