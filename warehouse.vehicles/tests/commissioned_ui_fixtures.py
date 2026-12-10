import asyncio
import importlib.util
import os
import pathlib
import sys
import types
import unittest
from unittest.mock import AsyncMock, Mock, patch

import numpy as np
from pxr import Gf, Sdf, Usd, UsdGeom, UsdPhysics, UsdShade, UsdLux


class Widget:
    def __init__(self, *args, **kwargs):
        self.frame = self
        self.text = args[0] if args else ""
        self.enabled = kwargs.get("enabled", True)
        self.visible = kwargs.get("visible", True)
        self.click = kwargs.get("clicked_fn")
        self.style = kwargs.get("style", {})
        self.model = Mock()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def destroy(self):
        pass


class ExtensionTests(unittest.TestCase):
    def setUp(self):
        environment = patch.dict("os.environ", {"WAREHOUSE_FORKLIFT_ALLOW_KINEMATIC": "1"})
        environment.start()
        self.addCleanup(environment.stop)
        root = pathlib.Path(__file__).parents[1] / "forklift_nav2" / "commissioned"
        package = types.ModuleType("forklift_ui_test")
        package.__path__ = [str(root.parent)]
        omni = types.ModuleType("omni")
        omni.ext = types.SimpleNamespace(IExt=object)
        omni.kit = types.SimpleNamespace(app=Mock())
        omni.kit.app.get_app.return_value.next_update_async = AsyncMock()
        omni.timeline = Mock()
        omni.timeline.get_timeline_interface.return_value.is_playing.return_value = False
        omni.usd = Mock()
        self.buttons = []

        def button(*args, **kwargs):
            widget = Widget(*args, **kwargs)
            self.buttons.append(widget)
            return widget

        omni.ui = types.SimpleNamespace(
            Button=button, **{name: Widget for name in (
                "Window", "Frame", "VStack", "HStack", "Label", "ScrollingFrame", "ProgressBar",
            )},
        )
        self.carb = Mock()
        self.original_render_settings = {
            "/rtx/rendermode": "RaytracedLighting",
            "/rtx/materialDb/syncLoads": True,
            "/rtx/hydra/materialSyncLoads": True,
        }
        self.render_settings = dict(self.original_render_settings)
        settings = self.carb.settings.get_settings.return_value
        settings.get.side_effect = self.render_settings.get
        settings.set.side_effect = self.render_settings.__setitem__
        settings.destroy_item.side_effect = self.render_settings.pop
        modules = {
            "forklift_ui_test": package, "carb": self.carb, "omni": omni,
            "omni.ext": omni.ext, "omni.kit": omni.kit, "omni.kit.app": omni.kit.app,
            "omni.timeline": omni.timeline, "omni.usd": omni.usd, "omni.ui": omni.ui,
        }
        self.modules = patch.dict(sys.modules, modules)
        self.modules.start()
        self.addCleanup(self.modules.stop)
        spec = importlib.util.spec_from_file_location(
            "forklift_ui_test.commissioned.extension", root / "extension.py")
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)
        preparation = patch.object(self.module, "MapPreparation")
        preparation.start().return_value.prepare_geometry.return_value.repairs = []
        self.addCleanup(preparation.stop)
        self.extension = self.module.ForkliftExtension()
        self.extension.on_startup("warehouse.forklift")
        self.addCleanup(self.extension.on_shutdown)
        self.stage = Usd.Stage.CreateInMemory()
        UsdGeom.SetStageMetersPerUnit(self.stage, 1)
        UsdGeom.SetStageUpAxis(self.stage, UsdGeom.Tokens.z)
        robot = UsdGeom.Xform.Define(self.stage, self.extension._forklift)
        robot.AddTranslateOp().Set(Gf.Vec3d(5.5, 5.5, 0))
        body = UsdGeom.Cube.Define(self.stage, self.extension._forklift + "/Body")
        body.CreateSizeAttr(1)
        for path in (
            "/World/Refrence_plane",
            "/World/ASRS_scene/conveyers",
            "/World/Sortingconveyor_subassembly/Sorting_Assembly/Conveyors_Pallets",
        ):
            UsdGeom.Xform.Define(self.stage, path)
        UsdGeom.Scope.Define(self.stage, "/World/sm_Forklift_charger_a01_01")
        self.extension._context.get_stage.return_value = self.stage
        self.extension._context.get_stage_loading_status.return_value = (0, 0, 0)
        self.grid = self.module.MapGrid((0, 0), (30, 30), 1)
        self.grid.data[:] = 255
        self.metadata = {"landmarks": {
            "charger": {"bounds_min_m": [5, 5, 0], "bounds_max_m": [6, 6, 2]},
            "h2": {"waypoint_m": [8.5, 8.5], "tolerance_m": 0.4},
            "z02": {"bounds_min_m": [20, 5, 0], "bounds_max_m": [21, 6, 2]},
            "z03": {"bounds_min_m": [20, 20, 0], "bounds_max_m": [21, 21, 2]},
        }}

    def test_lightweight_viewport_settings_are_applied_and_restored_on_shutdown(self):
        self.assertEqual(self.render_settings["/rtx/rendermode"], "MinimalRendering")
        self.assertEqual(self.render_settings["/rtx/minimal/mode"], 3)
        self.assertFalse(self.render_settings["/rtx/materialDb/syncLoads"])
        self.assertFalse(self.render_settings["/rtx/hydra/materialSyncLoads"])
        self.extension.on_shutdown()
        self.assertEqual(self.render_settings, self.original_render_settings)

    def test_shutdown_preserves_renderer_settings_changed_by_the_user(self):
        self.render_settings["/rtx/rendermode"] = "PathTracing"
        self.extension.on_shutdown()
        self.assertEqual(self.render_settings["/rtx/rendermode"], "PathTracing")
        self.assertTrue(self.render_settings["/rtx/materialDb/syncLoads"])

    def test_renderer_settings_are_restored_even_if_controller_cleanup_fails(self):
        with patch.object(self.extension, "_close_motion", side_effect=RuntimeError("controller cleanup failed")):
            with self.assertRaisesRegex(RuntimeError, "controller cleanup failed"):
                self.extension.on_shutdown()
        self.assertEqual(self.render_settings, self.original_render_settings)

    def test_motion_error_requires_replanning_instead_of_stale_resume(self):
        self.ready_map()
        motion = Mock(physical=True, stage=self.stage, needs_replan=False)
        motion.sequence.progress = 0.2
        motion.advance.side_effect = ValueError("Wheel drive is stalled")
        self.extension._motion = motion
        self.extension._running = True
        self.extension._timeline.is_playing.return_value = True
        with patch.object(self.extension, "_physical", return_value=True):
            self.extension._update(types.SimpleNamespace(payload={"dt": 0.1}))
        self.assertFalse(self.extension._running)
        self.assertTrue(motion.needs_replan)
        self.assertIn("stalled", self.extension._status.text)

    def ready_map(self):
        with patch.object(self.module, "generate_map", AsyncMock(return_value=pathlib.Path("C:\\maps\\validated"))):
            with patch.object(self.module.MapGrid, "load", return_value=(self.grid, self.metadata)):
                asyncio.run(self.extension._generate_map_async())

    def test_ui_has_reset_and_start_requires_a_map(self):
        self.assertEqual([b.text for b in self.buttons], ["Generate map", "Start", "Stop", "Reset"])
        self.assertFalse(self.extension._start_button.enabled)
        async def missing_map():
            with patch.object(self.module, "MapPreparation"), patch.object(
                    self.module, "find_existing_map", side_effect=ValueError("Generate an occupancy map")):
                self.extension._start()
                await self.extension._map_task
        asyncio.run(missing_map())
        self.assertIn("Generate an occupancy map", self.extension._status.text)
        self.ready_map()
        self.assertTrue(self.extension._start_button.enabled)
        self.assertFalse(self.extension._running)

    def test_messages_show_error_prominently_and_clear_it_on_recovery(self):
        self.extension._show_error(ValueError("Drive stalled.\nPress Reset, then Start."))
        self.assertEqual(self.extension._status_heading.text, "ACTION REQUIRED")
        self.assertIn("Press Reset, then Start.", self.extension._status.text)
        error_style = self.extension._status_heading.style
        self.extension._display("Movement resumed", 0.25)
        self.assertEqual(self.extension._status_heading.text, "STATUS")
        self.assertNotEqual(self.extension._status_heading.style, error_style)
        self.extension._progress_bar.model.set_value.assert_called_with(0.25)
        self.assertEqual(self.extension._progress.text, "Progress: 25%")

    def test_saved_map_path_is_separate_from_the_action_message(self):
        async def restore():
            with patch.object(self.module, "find_existing_map",
                              return_value=(self.grid, self.metadata, pathlib.Path("C:\\maps\\saved"))):
                await self.extension._restore_map_async()
        asyncio.run(restore())
        self.assertEqual(self.extension._status.text, "Saved map ready. Press Start to begin movement.")
        self.assertIn("C:\\maps\\saved", self.extension._map_location.text)

    def test_start_reuses_saved_map_without_generating(self):
        async def start():
            with patch.object(self.module, "MapPreparation"), patch.object(self.module, "find_existing_map",
                              return_value=(self.grid, self.metadata, pathlib.Path("C:\\maps\\saved"))):
                with patch.object(self.module, "generate_map", AsyncMock()) as generator:
                    self.extension._start()
                    await self.extension._map_task
                    await self.extension._plan_task
                    generator.assert_not_awaited()
        asyncio.run(start())
        self.assertIs(self.extension._grid, self.grid)
        self.assertTrue(self.extension._running)

    def test_camera_and_light_parent_transforms_do_not_invalidate_map(self):
        parent = UsdGeom.Xform.Define(self.stage, "/ViewRig")
        parent.AddTranslateOp().Set(Gf.Vec3d(0))
        UsdGeom.Camera.Define(self.stage, "/ViewRig/Camera")
        light = UsdLux.DomeLight.Define(self.stage, "/Lighting/Dome")
        self.ready_map()
        parent.GetOrderedXformOps()[0].Set(Gf.Vec3d(10, 20, 30))
        light.CreateIntensityAttr().Set(1500)
        light.AddRotateYOp().Set(60)
        self.assertIs(self.extension._grid, self.grid)
        self.assertTrue(self.extension._start_button.enabled)
        UsdGeom.Cube.Define(self.stage, "/ViewRig/Obstacle")
        self.assertIsNone(self.extension._grid)

    def test_saved_map_load_rejects_a_concurrent_scene_edit(self):
        def find(*args):
            UsdGeom.Cube.Define(self.stage, "/ConcurrentObstacle")
            return self.grid, self.metadata, pathlib.Path("C:\\maps\\saved")
        async def restore():
            with patch.object(self.module, "MapPreparation"), patch.object(self.module, "find_existing_map", find):
                await self.extension._restore_map_async(start=True)
        asyncio.run(restore())
        self.assertIsNone(self.extension._grid)
        self.assertFalse(self.extension._running)
        self.assertIn("Scene changed", self.extension._status.text)
        self.assertIsNone(self.extension._plan_task)

    def test_saved_map_loading_cancellation_is_visible(self):
        async def restore():
            with patch.object(self.module, "MapPreparation"), patch.object(
                    self.module, "find_existing_map", side_effect=asyncio.CancelledError):
                await self.extension._restore_map_async()
        asyncio.run(restore())
        self.assertIn("loading stopped", self.extension._status.text)
        self.assertFalse(self.extension._running)

    def test_stage_update_discovers_map_without_starting_movement(self):
        async def restore():
            with patch.object(self.module, "find_existing_map", return_value=(
                    self.grid, self.metadata, pathlib.Path("C:\\maps\\saved"))):
                self.extension._update(types.SimpleNamespace(payload={"dt": 0}))
                await self.extension._map_task
                self.extension._update(types.SimpleNamespace(payload={"dt": 0}))
        asyncio.run(restore())
        self.assertIs(self.extension._grid, self.grid)
        self.assertFalse(self.extension._running)
        self.assertTrue(self.extension._start_button.enabled)
        self.assertIsNone(self.extension._plan_task)

    def test_start_revalidates_saved_map_after_a_previous_lockout(self):
        self.ready_map()
        self.extension._map_invalidated = True
        self.extension._discard_map()
        async def restore():
            with patch.object(self.module, "find_existing_map", return_value=(
                    self.grid, self.metadata, pathlib.Path("C:\\maps\\saved"))) as finder:
                self.extension._start()
                await self.extension._map_task
                await self.extension._plan_task
                finder.assert_called_once()
        asyncio.run(restore())
        self.assertIs(self.extension._grid, self.grid)
        self.assertTrue(self.extension._running)

    def test_start_cannot_move_when_saved_geometry_validation_fails(self):
        self.ready_map()
        UsdGeom.Cube.Define(self.stage, "/ChangedObstacle")
        async def restore():
            with patch.object(self.module, "find_existing_map", side_effect=ValueError(
                    "Generate an occupancy map: static obstacle geometry changed")):
                self.extension._start()
                await self.extension._map_task
        asyncio.run(restore())
        self.assertIsNone(self.extension._grid)
        self.assertFalse(self.extension._running)
        self.assertIsNone(self.extension._plan_task)
        self.assertIn("static obstacle geometry changed", self.extension._status.text)

    def viewport_lighting_notice(self):
        notice = Mock()
        light = Sdf.Path("/OmniKit_Viewport_LightRig")
        box = Sdf.Path("/World/Decanting_Station/Flat_Cardboardboxes")
        notice.GetResyncedPaths.return_value = [light, box]
        notice.GetChangedInfoOnlyPaths.return_value = []
        notice.GetChangedFields.side_effect = lambda path: (
            ["hide_in_stage_window", "no_delete", "references"] if path == light else [])
        return notice

    def test_viewport_lighting_resync_keeps_map_when_geometry_is_unchanged(self):
        self.ready_map()
        async def check():
            self.extension._scene_changed(self.viewport_lighting_notice(), self.stage)
            self.assertFalse(self.extension._start_button.enabled)
            await self.extension._map_task
        asyncio.run(check())
        self.assertIs(self.extension._grid, self.grid)
        self.assertFalse(self.extension._map_invalidated)
        self.assertTrue(self.extension._start_button.enabled)

    def test_viewport_lighting_resync_does_not_hide_a_real_obstacle_edit(self):
        self.ready_map()
        self.extension._map_notice.Revoke()
        UsdGeom.Cube.Define(self.stage, "/MovedObstacle")
        async def check():
            self.extension._scene_changed(self.viewport_lighting_notice(), self.stage)
            await self.extension._map_task
        asyncio.run(check())
        self.assertIsNone(self.extension._grid)
        self.assertIn("generate a new occupancy map", self.extension._status.text)
        self.assertFalse(self.extension._running)

    def test_viewport_resync_releases_physics_handles_without_using_them(self):
        self.stage.GetPrimAtPath(self.extension._forklift).SetCustomDataByKey("warehouse:physicsRig", 1)
        self.ready_map()
        motion = Mock(stage=self.stage, physical=True, sequence=types.SimpleNamespace(progress=0.2))
        motion.close.side_effect = RuntimeError("USD resync invalidated physics handles")
        self.extension._motion = motion
        self.extension._running = True
        self.extension._timeline.is_playing.return_value = True
        async def check():
            self.extension._scene_changed(self.viewport_lighting_notice(), self.stage)
            self.assertFalse(self.extension._running)
            self.assertIsNone(self.extension._motion)
            await self.extension._map_task
        asyncio.run(check())
        motion.close.assert_not_called()
        self.extension._timeline.pause.assert_called_once()
        self.assertIs(self.extension._grid, self.grid)

    def test_stopping_a_scene_check_requires_saved_map_revalidation(self):
        self.ready_map()
        async def check():
            loop = asyncio.get_running_loop()
            pending = loop.create_future()
            with patch.object(loop, "run_in_executor", return_value=pending):
                self.extension._scene_changed(self.viewport_lighting_notice(), self.stage)
                task = self.extension._map_task
                await asyncio.sleep(0)
                self.extension._stop()
                await task
        asyncio.run(check())
        self.assertIsNone(self.extension._grid)
        self.assertFalse(self.extension._running)
        self.assertIn("Start revalidates", self.extension._status.text)
        self.assertTrue(self.extension._start_button.enabled)

    def test_scene_check_retries_when_another_resync_arrives(self):
        self.ready_map()
        async def check():
            loop = asyncio.get_running_loop()
            first, second = loop.create_future(), loop.create_future()
            with patch.object(loop, "run_in_executor", side_effect=[first, second]) as execute:
                self.extension._scene_changed(self.viewport_lighting_notice(), self.stage)
                task = self.extension._map_task
                await asyncio.sleep(0)
                self.extension._scene_changed(self.viewport_lighting_notice(), self.stage)
                first.set_result(self.extension._map_signature)
                await asyncio.sleep(0)
                self.assertEqual(execute.call_count, 2)
                second.set_result("different-static-geometry")
                await task
        asyncio.run(check())
        self.assertIsNone(self.extension._grid)
        self.assertFalse(self.extension._running)

    def test_instanced_obstacle_parent_is_not_a_camera_only_group(self):
        source = UsdGeom.Xform.Define(self.stage, "/SourceObstacle")
        UsdGeom.Cube.Define(self.stage, "/SourceObstacle/Body")
        instance = UsdGeom.Xform.Define(self.stage, "/ObstacleInstance")
        instance.GetPrim().GetReferences().AddInternalReference(source.GetPath())
        instance.GetPrim().SetInstanceable(True)
        transform = instance.AddTranslateOp()
        self.ready_map()
        transform.Set(Gf.Vec3d(20))
        self.assertIsNone(self.extension._grid)
        self.assertTrue(self.extension._start_button.enabled)

    def test_reset_restores_default_pose_and_reuses_unchanged_map(self):
        self.ready_map()
        original = self.module._world(self.stage.GetPrimAtPath(self.extension._forklift))
        asyncio.run(self.extension._plan_async())
        self.extension._update(types.SimpleNamespace(payload={"dt": 20.0}))
        self.assertFalse(Gf.IsClose(original, self.module._world(self.stage.GetPrimAtPath(self.extension._forklift)), 1e-6))
        self.extension._reset()
        self.assertTrue(Gf.IsClose(original, self.module._world(self.stage.GetPrimAtPath(self.extension._forklift)), 1e-6))
        self.assertFalse(self.extension._running)
        self.assertIsNone(self.extension._motion)
        self.assertIs(self.extension._grid, self.grid)
        self.assertTrue(self.extension._start_button.enabled)
        self.assertIn("reset", self.extension._status.text.lower())

    def test_export_error_is_visible_and_allows_saved_map_recheck(self):
        with patch.object(self.module, "generate_map", AsyncMock(side_effect=ValueError("missing guard geometry"))):
            asyncio.run(self.extension._generate_map_async())
        self.assertIn("missing guard geometry", self.extension._status.text)
        self.assertTrue(self.extension._start_button.enabled)
        self.carb.log_error.assert_called()

    def test_map_exports_stay_local_even_with_output_override(self):
        for override in (None, "C:\\custom\\maps"):
            with self.subTest(override=override):
                environment = dict(os.environ, WAREHOUSE_FORKLIFT_ALLOW_KINEMATIC="1")
                environment.pop("WAREHOUSE_MAP_OUTPUT", None)
                if override is not None:
                    environment["WAREHOUSE_MAP_OUTPUT"] = override
                generator = AsyncMock(return_value=pathlib.Path("C:\\maps\\validated"))
                with patch.dict("os.environ", environment, clear=True):
                    with patch.object(self.module, "generate_map", generator):
                        with patch.object(self.module.MapGrid, "load", return_value=(self.grid, self.metadata)):
                            asyncio.run(self.extension._generate_map_async())
                output = generator.call_args.args[3]
                self.assertEqual(output.parent, self.module.MAP_DIRECTORY)
                self.assertTrue(output.name.startswith("map-"))
                self.extension._discard_map()

    def test_uncommissioned_scene_cannot_silently_use_kinematic_movement(self):
        self.ready_map()
        with patch.dict("os.environ", {"WAREHOUSE_FORKLIFT_ALLOW_KINEMATIC": "0"}):
            self.extension._start()
        self.assertIn("physics rig is missing", self.extension._status.text)
        self.assertFalse(self.extension._running)
        self.assertIsNone(self.extension._motion)

    def test_reset_without_a_scene_reports_an_error(self):
        self.extension._context.get_stage.return_value = None
        self.extension._reset()
        self.assertIn("Open the warehouse scene", self.extension._status.text)
        self.carb.log_error.assert_called()

    def test_live_reference_repairs_are_exported_and_survive_mapping(self):
        repairs = Mock(stage=self.stage, records=[{"kind": "approved_guard_replacement"}])
        generator = AsyncMock(return_value=pathlib.Path("C:\\maps\\validated"))
        with patch.object(self.module, "SceneReferenceRepairs", return_value=repairs):
            with patch.object(self.module, "generate_map", generator):
                with patch.object(self.module.MapGrid, "load", return_value=(self.grid, self.metadata)):
                    asyncio.run(self.extension._generate_map_async())
        self.assertEqual(generator.call_args.kwargs["scene_repairs"], repairs.records)
        self.assertIsNone(generator.call_args.kwargs["semantic_targets"])
        repairs.close.assert_not_called()
        self.extension._context.get_stage.return_value = Usd.Stage.CreateInMemory()
        self.extension._update(types.SimpleNamespace(payload={"dt": 0}))
        repairs.close.assert_called_once()

    def test_start_plans_and_moves_stop_holds_pose_and_start_resumes(self):
        self.ready_map()
        asyncio.run(self.extension._plan_async())
        self.assertTrue(self.extension._running)
        self.extension._update(types.SimpleNamespace(payload={"dt": 4.0}))
        before = self.module._world(self.stage.GetPrimAtPath(self.extension._forklift))
        self.extension._stop()
        self.extension._update(types.SimpleNamespace(payload={"dt": 50.0}))
        self.assertTrue(Gf.IsClose(before, self.module._world(self.stage.GetPrimAtPath(self.extension._forklift)), 1e-6))
        self.extension._start()
        self.assertTrue(self.extension._running)
        self.extension._update(types.SimpleNamespace(payload={"dt": 100.0}))
        self.assertIn("Complete", self.extension._status.text)
        self.assertFalse(self.extension._start_button.enabled)
        self.assertTrue(self.extension._generate_button.enabled)

    def test_external_obstacle_edit_invalidates_map_and_stops_motion(self):
        self.ready_map()
        asyncio.run(self.extension._plan_async())
        UsdGeom.Cube.Define(self.stage, "/NewObstacle")
        self.assertIsNone(self.extension._grid)
        self.assertFalse(self.extension._running)
        self.assertTrue(self.extension._start_button.enabled)
        self.assertIn("Scene changed", self.extension._status.text)

    def test_renderer_metadata_updates_do_not_invalidate_geometry_map(self):
        UsdGeom.Xform.Define(self.stage, "/Render")
        self.ready_map()
        UsdGeom.Xform.Define(self.stage, "/Render/ViewportTexture")
        self.assertIs(self.extension._grid, self.grid)
        self.assertTrue(self.extension._start_button.enabled)

    def test_physics_transform_normalization_keeps_map_but_rescaling_invalidates_it(self):
        self.stage.GetPrimAtPath(self.extension._forklift).SetCustomDataByKey("warehouse:physicsRig", 1)
        link = UsdGeom.Xform.Define(self.stage, self.extension._forklift + "/Chassis")
        UsdPhysics.RigidBodyAPI.Apply(link.GetPrim())
        scale = link.AddScaleOp()
        scale.Set(Gf.Vec3f(1))
        self.ready_map()
        notice = Mock()
        notice.GetResyncedPaths.return_value = [scale.GetAttr().GetPath()]
        notice.GetChangedInfoOnlyPaths.return_value = [link.GetPath()]
        notice.GetChangedFields.side_effect = lambda path: [] if path == link.GetPath() else ["default", "typeName"]
        self.extension._scene_changed(notice, self.stage)
        self.assertIs(self.extension._grid, self.grid)
        scale.Set(Gf.Vec3f(2))
        self.assertIsNone(self.extension._grid)
        self.assertTrue(self.extension._start_button.enabled)

    def test_first_run_scene_and_camera_initialization_preserve_static_map(self):
        self.stage.GetPrimAtPath(self.extension._forklift).SetCustomDataByKey("warehouse:physicsRig", 1)
        self.ready_map()
        scene = UsdPhysics.Scene.Define(self.stage, "/PhysicsScene")
        scene.CreateGravityDirectionAttr(Gf.Vec3f(0, 0, -1))
        camera = UsdGeom.Camera.Define(self.stage, "/OmniverseKit_Persp")
        camera.AddTranslateOp().Set(Gf.Vec3d(10, 10, 10))
        self.assertIs(self.extension._grid, self.grid)
        self.assertTrue(self.extension._start_button.enabled)
        self.carb.log_error.assert_not_called()
        UsdGeom.Cube.Define(self.stage, "/ActualObstacle")
        self.assertIsNone(self.extension._grid)

    def test_material_initialization_does_not_change_occupancy(self):
        body = self.stage.GetPrimAtPath(self.extension._forklift + "/Body")
        binding = UsdShade.MaterialBindingAPI.Apply(body)
        self.ready_map()
        material = UsdShade.Material.Define(self.stage, "/Looks/Vehicle")
        shader = UsdShade.Shader.Define(self.stage, "/Looks/Vehicle/Shader")
        shader.CreateIdAttr("UsdPreviewSurface")
        binding.Bind(material)
        self.assertIs(self.extension._grid, self.grid)
        UsdGeom.Cube(body).GetSizeAttr().Set(2)
        self.assertIsNone(self.extension._grid)

    def test_mixed_render_and_physics_state_notices_preserve_map(self):
        self.stage.GetPrimAtPath(self.extension._forklift).SetCustomDataByKey("warehouse:physicsRig", 1)
        link = UsdGeom.Xform.Define(self.stage, self.extension._forklift + "/Chassis")
        UsdPhysics.RigidBodyAPI.Apply(link.GetPrim())
        link.AddTranslateOp().Set(Gf.Vec3d(0))
        self.ready_map()
        notice = Mock()
        notice.GetResyncedPaths.return_value = [Sdf.Path("/Render/ViewportTexture")]
        notice.GetChangedInfoOnlyPaths.return_value = [link.GetPath().AppendProperty("xformOp:translate")]
        self.extension._scene_changed(notice, self.stage)
        self.assertIs(self.extension._grid, self.grid)

    def test_obstacle_resync_pauses_without_using_invalidated_physics_handles(self):
        self.stage.GetPrimAtPath(self.extension._forklift).SetCustomDataByKey("warehouse:physicsRig", 1)
        self.ready_map()
        motion = Mock(stage=self.stage, physical=True, sequence=types.SimpleNamespace(progress=0.2))
        motion.close.side_effect = RuntimeError("Physics tensor handles invalidated by USD resync")
        self.extension._motion = motion
        self.extension._timeline.is_playing.return_value = True
        self.extension._running = True
        UsdGeom.Cube.Define(self.stage, "/ResyncedObstacle")
        motion.close.assert_not_called()
        self.extension._timeline.pause.assert_called_once()
        self.assertIsNone(self.extension._motion)
        self.assertIn("Scene changed", self.extension._status.text)

    def test_pending_geometry_payload_changes_are_not_ignored_as_empty_scopes(self):
        scope = UsdGeom.Scope.Define(self.stage, "/PendingObstacle")
        self.ready_map()
        notice = Mock()
        notice.GetResyncedPaths.return_value = [scope.GetPath()]
        notice.GetChangedInfoOnlyPaths.return_value = []
        notice.GetChangedFields.return_value = ["payload"]
        self.extension._scene_changed(notice, self.stage)
        self.assertIsNone(self.extension._grid)

    def test_scene_switch_and_timeline_playback_stop_motion(self):
        self.ready_map()
        asyncio.run(self.extension._plan_async())
        self.extension._timeline.is_playing.return_value = True
        self.extension._update(types.SimpleNamespace(payload={"dt": 2}))
        self.assertFalse(self.extension._running)
        self.assertIn("Timeline started", self.extension._status.text)
        self.extension._context.get_stage.return_value = Usd.Stage.CreateInMemory()
        self.extension._update(types.SimpleNamespace(payload={"dt": 2}))
        self.assertIsNone(self.extension._grid)
        self.assertIsNone(self.extension._motion)

    def test_no_route_reports_error_without_moving_robot(self):
        self.grid.data[:, 12] = 205
        self.ready_map()
        before = self.module._world(self.stage.GetPrimAtPath(self.extension._forklift))
        asyncio.run(self.extension._plan_async())
        self.assertIn("No safe route", self.extension._status.text)
        self.assertIsNone(self.extension._motion)
        self.assertTrue(Gf.IsClose(before, self.module._world(self.stage.GetPrimAtPath(self.extension._forklift)), 1e-6))

    def test_duplicate_operations_rejected_and_stop_cancels_generation(self):
        self.extension._map_task = Mock()
        self.extension._map_task.done.return_value = False
        self.extension._generate_map()
        self.assertIn("Stop the current operation", self.extension._status.text)
        self.extension._stop()
        self.extension._map_task.cancel.assert_called_once()

    def test_export_cancellation_is_logged(self):
        with patch.object(self.module, "generate_map", AsyncMock(side_effect=asyncio.CancelledError())):
            with self.assertRaises(asyncio.CancelledError):
                asyncio.run(self.extension._generate_map_async())
        self.carb.log_warn.assert_called()
        self.assertTrue(self.extension._start_button.enabled)

    def test_physical_reset_retains_controller_and_resuming_rearms_ros_control(self):
        self.stage.GetPrimAtPath(self.extension._forklift).SetCustomDataByKey("warehouse:physicsRig", 1)
        self.ready_map()
        self.extension._timeline.is_stopped.return_value = False
        motion = Mock(stage=self.stage, physical=True, needs_replan=False, sequence=types.SimpleNamespace(progress=1))
        motion.reset.side_effect = lambda: setattr(motion.sequence, "progress", 0)
        self.extension._motion = motion
        self.extension._ros = Mock()
        self.extension._reset()
        motion.reset.assert_called_once()
        self.assertIs(self.extension._motion, motion)
        self.assertTrue(self.extension._start_button.enabled)
        self.extension._start()
        self.extension._timeline.play.assert_called_once()
        self.extension._ros.gate.arm.assert_called_with(True)

    def test_stopped_physical_reset_really_restores_usd_without_starting_physics(self):
        self.stage.GetPrimAtPath(self.extension._forklift).SetCustomDataByKey("warehouse:physicsRig", 1)
        self.extension._timeline.is_stopped.return_value = True
        with patch.object(self.module.PhysicalMotion, "reset_stopped") as reset:
            self.extension._reset()
        reset.assert_called_once_with(self.stage, self.extension._forklift)
        self.extension._timeline.play.assert_not_called()
        self.assertIn("Forklift reset", self.extension._status.text)

    def test_stopped_physical_reset_failure_never_reports_success(self):
        self.stage.GetPrimAtPath(self.extension._forklift).SetCustomDataByKey("warehouse:physicsRig", 1)
        self.extension._timeline.is_stopped.return_value = True
        with patch.object(self.module.PhysicalMotion, "reset_stopped", side_effect=ValueError("Invalid default pose")):
            self.extension._reset()
        self.assertIn("Invalid default pose", self.extension._status.text)
        self.assertNotIn("Forklift reset", self.extension._status.text)

    def test_reset_after_completion_allows_a_new_trip(self):
        self.ready_map()
        asyncio.run(self.extension._plan_async())
        self.extension._update(types.SimpleNamespace(payload={"dt": 1000}))
        self.assertFalse(self.extension._start_button.enabled)
        self.extension._reset()
        self.assertTrue(self.extension._start_button.enabled)
        async def restart():
            self.extension._start()
            await self.extension._plan_task

        asyncio.run(restart())
        self.assertTrue(self.extension._running)

    def test_physical_start_uses_steering_planner_and_timeline_then_stops_on_completion(self):
        self.stage.GetPrimAtPath(self.extension._forklift).SetCustomDataByKey("warehouse:physicsRig", 1)
        UsdGeom.Xform.Define(self.stage, self.extension._forklift + "/Chassis")
        UsdGeom.Cube.Define(self.stage, self.extension._forklift + "/Chassis/Shape").CreateSizeAttr(1)
        self.ready_map()
        motion = Mock(
            stage=self.stage, physical=True, sequence=types.SimpleNamespace(progress=0),
        )
        motion.advance.return_value = ("Wheel-driven travel to Z02", 0.5, False)
        with patch.object(self.module, "PhysicalMotion", return_value=motion) as constructor:
            asyncio.run(self.extension._plan_async())
        self.assertTrue(self.extension._running, self.extension._status.text)
        motion.bind.assert_called_once()
        self.assertIsInstance(constructor.call_args.args[3], self.module.SteeringPlanner)
        self.assertEqual(constructor.call_args.args[4], 1.5)
        self.extension._timeline.is_playing.return_value = True
        self.extension._update(types.SimpleNamespace(payload={"dt": 0.1}))
        motion.advance.assert_called_once_with(0.1)
        motion.advance.return_value = ("Complete", 1, True)
        self.extension._update(types.SimpleNamespace(payload={"dt": 0.1}))
        self.assertFalse(self.extension._running)
        self.extension._timeline.pause.assert_called_once()


if __name__ == "__main__":
    unittest.main()
