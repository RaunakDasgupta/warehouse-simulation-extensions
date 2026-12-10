import importlib.util
from pathlib import Path
import unittest

from pxr import Usd, UsdGeom, UsdPhysics


spec = importlib.util.spec_from_file_location(
    "robot_selection", Path(__file__).parents[1] / "forklift_nav2" / "robot.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class RobotSelectionTests(unittest.TestCase):
    def test_discovers_outermost_forklift_without_changing_scene(self):
        stage = Usd.Stage.CreateInMemory()
        UsdGeom.Xform.Define(stage, "/Warehouse/Forklift")
        UsdGeom.Cube.Define(stage, "/Warehouse/Forklift/ForkliftWheel")
        before = stage.GetRootLayer().ExportToString()
        self.assertEqual(module.resolve_forklift(stage), "/Warehouse/Forklift")
        self.assertEqual(stage.GetRootLayer().ExportToString(), before)

    def test_explicit_path_is_authoritative_even_without_forklift_name(self):
        stage = Usd.Stage.CreateInMemory()
        UsdGeom.Xform.Define(stage, "/Robot")
        self.assertEqual(module.resolve_forklift(stage, "/Robot"), "/Robot")
        for path in ("/Missing", "Robot", "/Robot.attr", "/"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                module.resolve_forklift(stage, path)

    def test_missing_ambiguous_or_inactive_robot_is_not_guessed(self):
        stage = Usd.Stage.CreateInMemory()
        with self.assertRaisesRegex(ValueError, "forklift"):
            module.resolve_forklift(stage)
        first = UsdGeom.Xform.Define(stage, "/ForkliftA").GetPrim()
        UsdGeom.Xform.Define(stage, "/ForkliftB")
        with self.assertRaisesRegex(ValueError, "WAREHOUSE_FORKLIFT_PRIM"):
            module.resolve_forklift(stage)
        first.SetActive(False)
        with self.assertRaises(ValueError):
            module.resolve_forklift(stage, "/ForkliftA")
        self.assertEqual(module.resolve_forklift(stage), "/ForkliftB")

    def test_unloaded_payload_cannot_be_selected(self):
        source = Usd.Stage.CreateInMemory()
        UsdGeom.Xform.Define(source, "/Asset")
        stage = Usd.Stage.CreateInMemory()
        prim = stage.DefinePrim("/Forklift", "Xform")
        prim.GetPayloads().AddPayload(source.GetRootLayer().identifier, "/Asset")
        stage.Unload("/Forklift")
        with self.assertRaises(ValueError):
            module.resolve_forklift(stage, "/Forklift")

    def test_namespace_rejects_malformed_ros_names(self):
        self.assertEqual(module.ros_namespace("fleet/truck_2"), "/fleet/truck_2")
        self.assertEqual(module.ros_namespace("/"), "")
        for value in ("", "//truck", "/truck/", "/2truck", "/truck-name"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                module.ros_namespace(value)

    def test_articulated_robot_is_not_confused_with_forklift_charger_geometry(self):
        stage = Usd.Stage.CreateInMemory()
        UsdGeom.Xform.Define(stage, "/Warehouse/Forklift")
        chassis = UsdGeom.Xform.Define(stage, "/Warehouse/Forklift/Chassis").GetPrim()
        UsdPhysics.ArticulationRootAPI.Apply(chassis)
        UsdGeom.Cube.Define(stage, "/Warehouse/sm_Forklift_charger")
        self.assertEqual(module.resolve_forklift(stage), "/Warehouse/Forklift")

    def test_group_named_forklifts_does_not_hide_multiple_robots(self):
        stage = Usd.Stage.CreateInMemory()
        UsdGeom.Xform.Define(stage, "/Forklifts")
        for name in ("ForkliftA", "ForkliftB"):
            UsdGeom.Xform.Define(stage, f"/Forklifts/{name}")
            chassis = UsdGeom.Xform.Define(stage, f"/Forklifts/{name}/Chassis").GetPrim()
            UsdPhysics.ArticulationRootAPI.Apply(chassis)
        with self.assertRaisesRegex(ValueError, "WAREHOUSE_FORKLIFT_PRIM"):
            module.resolve_forklift(stage)
