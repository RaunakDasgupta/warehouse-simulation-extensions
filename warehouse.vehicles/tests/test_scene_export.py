import importlib.util
import contextlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from pxr import Sdf, Usd, UsdGeom


root = Path(__file__).parents[1] / "forklift_nav2"
sys.path.insert(0, str(root))
try:
    spec = importlib.util.spec_from_file_location("scene_export_test", root / "scene_export.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
finally:
    sys.path.remove(str(root))


class SceneExportTests(unittest.TestCase):
    def test_prepare_embeds_verified_h2_metadata_only_in_a_temporary_layer(self):
        stage = Usd.Stage.CreateInMemory()
        floor = UsdGeom.Xform.Define(stage, module.FLOOR_PRIM).GetPrim()
        for path in module.LANDMARKS.values():
            UsdGeom.Xform.Define(stage, path)
        component = UsdGeom.Xform.Define(stage, module.LANDMARKS["z02"] + "/Conveyor").GetPrim()
        repairs = Mock()
        geometry = Mock(layer=Sdf.Layer.CreateAnonymous())
        geometry._approach_bounds.side_effect = [
            [{"prim": str(component.GetPath())}], [],
        ]
        stage.GetSessionLayer().subLayerPaths.append(geometry.layer.identifier)
        with patch.object(module.occupancy, "SceneReferenceRepairs", return_value=repairs), \
                patch.object(module.occupancy, "MapPreparation") as prepare, \
                patch.object(module.occupancy, "floor_h2_waypoint") as waypoint:
            prepare.return_value.prepare_geometry.return_value = geometry
            with module._prepare_mapping_scene(stage):
                self.assertEqual(floor.GetCustomDataByKey("warehouseForklift:h2Blueprint"),
                                 module.occupancy.H2_BLUEPRINT)
                self.assertNotIn("warehouseForklift",
                                 dict(stage.GetRootLayer().GetPrimAtPath(module.FLOOR_PRIM).customData))
                self.assertTrue(component.GetCustomDataByKey("warehouseForklift:mapComponent"))
            waypoint.assert_called_once_with(stage, floor)
        geometry.close.assert_called_once()
        repairs.close.assert_called_once()

    def test_invalid_source_geometry_does_not_leak_reference_repairs(self):
        repairs = Mock()
        with patch.object(module.occupancy, "SceneReferenceRepairs", return_value=repairs), \
                patch.object(module.occupancy, "MapPreparation", side_effect=ValueError("missing geometry")):
            with self.assertRaisesRegex(ValueError, "missing geometry"):
                with module._prepare_mapping_scene(Mock()):
                    self.fail("Invalid geometry must not be exported")
        repairs.close.assert_called_once()

    def test_flattened_geometry_survives_without_its_referenced_layer(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            asset = Usd.Stage.CreateNew(str(folder / "asset.usda"))
            cube = UsdGeom.Cube.Define(asset, "/Cube")
            cube.CreateSizeAttr(2)
            asset.SetDefaultPrim(cube.GetPrim())
            asset.GetRootLayer().Save()
            scene = Usd.Stage.CreateNew(str(folder / "source.usda"))
            UsdGeom.Xform.Define(scene, "/World").GetPrim().GetReferences().AddReference("asset.usda")
            scene.GetRootLayer().Save()
            original = (folder / "source.usda").read_bytes()
            with patch.object(module, "_prepare_mapping_scene") as prepared:
                prepared.return_value.__enter__.return_value = None
                output = module.export_scene(folder / "source.usda", folder / "standalone" / "Final_Assembly.usd")
            self.assertEqual((folder / "source.usda").read_bytes(), original)
            (folder / "asset.usda").rename(folder / "asset-unavailable.usda")
            standalone = Usd.Stage.Open(str(output))
            self.assertEqual(UsdGeom.Cube(standalone.GetPrimAtPath("/World")).GetSizeAttr().Get(), 2)
            self.assertFalse(standalone.GetRootLayer().subLayerPaths)
            self.assertFalse(standalone.GetRootLayer().GetExternalReferences())
            self.assertEqual({layer.realPath for layer in standalone.GetUsedLayers() if layer.realPath},
                             {standalone.GetRootLayer().realPath})

    def test_export_never_overwrites_a_source_or_existing_destination(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "Final_Assembly.usd"
            source.write_bytes(b"preserve")
            for destination in (source, source.parent / "existing.usd"):
                destination.write_bytes(b"preserve")
                with self.subTest(destination=destination), self.assertRaises((ValueError, FileExistsError)):
                    module.export_scene(source, destination)
                self.assertEqual(destination.read_bytes(), b"preserve")

    def test_unopenable_scene_is_an_explicit_failure(self):
        with tempfile.TemporaryDirectory() as temporary, patch.object(module.Usd.Stage, "Open", return_value=None):
            with self.assertRaisesRegex(ValueError, "Cannot open"):
                module.export_scene(Path(temporary) / "source.usd", Path(temporary) / "out.usd")

    def test_geometry_mismatch_does_not_publish_a_destination(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            scene = Usd.Stage.CreateNew(str(folder / "source.usda"))
            UsdGeom.Cube.Define(scene, "/World")
            scene.GetRootLayer().Save()
            output = folder / "standalone.usd"
            with patch.object(module, "_prepare_mapping_scene"), \
                    patch.object(module.occupancy, "geometry_signature", side_effect=["before", "after"]):
                with self.assertRaisesRegex(ValueError, "changed the mapped geometry"):
                    module.export_scene(folder / "source.usda", output)
            self.assertFalse(output.exists())
            self.assertEqual(list(folder.glob(".standalone-*")), [])

    def test_composition_dependencies_are_distinguished_from_texture_assets(self):
        layer = Sdf.Layer.CreateAnonymous()
        layer.subLayerPaths.append("warehouse.usda")
        prim = Sdf.CreatePrimInLayer(layer, "/World")
        prim.referenceList.Add(Sdf.Reference("rig.usda"))
        prim.payloadList.Add(Sdf.Payload("geometry.usdc"))
        attr = Sdf.AttributeSpec(prim, "texture", Sdf.ValueTypeNames.Asset)
        attr.default = Sdf.AssetPath("rendering.png")
        self.assertEqual(module.external_layers(layer), {"warehouse.usda", "rig.usda", "geometry.usdc"})

    def test_cli_reports_success_and_failure_explicitly(self):
        with patch.object(sys, "argv", ["scene_export.py", "--scene", "source.usd"]), \
                patch.object(module, "export_scene", return_value=Path("standalone.usd")), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(module.main(), 0)
        self.assertIn("STANDALONE_SCENE_COMPLETE", output.getvalue())
        with patch.object(sys, "argv", ["scene_export.py", "--scene", "source.usd"]), \
                patch.object(module, "export_scene", side_effect=ValueError("missing geometry")), \
                patch.object(module.logging, "exception") as error:
            self.assertEqual(module.main(), 1)
        error.assert_called_once()
