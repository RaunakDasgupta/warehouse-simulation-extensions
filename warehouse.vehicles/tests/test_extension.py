import asyncio
import importlib.util
from pathlib import Path
import queue
import sys
import types
import unittest
from unittest.mock import AsyncMock, Mock, patch
import numpy as np
from pxr import Gf, Sdf, Usd, UsdGeom, UsdPhysics


root = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location(
    "original_ui_fixtures", root / "tests" / "commissioned_ui_fixtures.py")
fixtures = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixtures)


class ExtensionTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ExtensionTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        package = types.ModuleType("nav2_ui")
        package.__path__ = [str(root / "forklift_nav2")]
        self.graph_type, self.process_type = Mock(), Mock()
        self.fabric = Mock()
        modules = patch.dict(sys.modules, {
            "nav2_ui": package,
            "nav2_ui.graph": types.SimpleNamespace(ActionGraph=self.graph_type),
            "nav2_ui.process": types.SimpleNamespace(RosProcess=self.process_type),
            "nav2_ui.shared": types.SimpleNamespace(load=lambda name: self.fixture.module),
            "omni.physxfabric": types.SimpleNamespace(get_physx_fabric_interface=lambda: self.fabric),
        })
        modules.start()
        self.addCleanup(modules.stop)
        widget = patch.object(fixtures.Widget, "clear", create=True)
        widget.start()
        self.addCleanup(widget.stop)
        spec = importlib.util.spec_from_file_location("nav2_ui.extension", root / "forklift_nav2" / "extension.py")
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)
        live_ids = patch("nav2_ui.fleet_panel._live_ids", return_value=frozenset())
        live_ids.start()
        self.addCleanup(live_ids.stop)
        self.ext = self.module.ForkliftNav2Extension()
        self.ext.on_startup("warehouse.vehicles")
        self.addCleanup(self.ext.on_shutdown)
        self.ext._context.get_stage.return_value = self.fixture.stage
        self.fixture.stage.GetPrimAtPath(self.ext._forklift).SetCustomDataByKey("warehouse:physicsRig", 1)
        self.ext._map_stage = self.fixture.stage
        self.ext._discovery_stage = self.fixture.stage
        self.ext._grid, self.ext._map_metadata = self.fixture.grid, self.fixture.metadata
        self.ext._graph = Mock()
        self.ext._motion = Mock(stage=self.fixture.stage)
        self.ext._motion.sequence.progress = 0
        self.ext._client = Mock(events=queue.Queue(), **{"process.poll.return_value": None})
        self.ext._timeline.is_playing.return_value = False
        self.ext._timeline.get_current_time.return_value = 5.0
        self.ext._goals = [[1, 2, 0], [3, 4, 0], [5, 6, 0]]
        self.ext._goal_names = ["Charging Station", "Z02", "Z03"]
        self.ext._map_location.text = r"Map: C:\maps\saved"

    def event(self, kind, **values):
        self.ext._client.events.put(dict(event=kind, mission=self.ext._mission, **values))
        self.ext._update(Mock())

    def fleet_stage(self):
        stage = Usd.Stage.CreateInMemory()
        stage.DefinePrim("/World/Fleet/Missions")
        for name, role in (("AGV_01", "pallet"), ("AGV_02", "pallet"), ("AMR_01", "carton"),
                           ("AMR_02", "carton"), ("AMR_03", "trolley")):
            record = stage.DefinePrim("/World/Fleet/Vehicles/" + name, "Xform")
            record.CreateAttribute("warehouse:role", Sdf.ValueTypeNames.Token).Set(role)
            record.CreateAttribute("warehouse:rosNamespace", Sdf.ValueTypeNames.String).Set("/" + name.lower())
            record.CreateAttribute("warehouse:dispatchReady", Sdf.ValueTypeNames.Bool).Set(name != "AMR_02")
            robot = record if role == "pallet" else stage.DefinePrim(record.GetPath().AppendChild("Robot"))
            record.CreateRelationship("warehouse:robot").SetTargets([robot.GetPath()])
            if name != "AMR_03":
                chassis = stage.DefinePrim(robot.GetPath().AppendChild("Chassis" if role == "pallet" else "chassis_link"))
                UsdPhysics.RigidBodyAPI.Apply(chassis)
        self.ext._context.get_stage.return_value = stage
        self.ext._timeline.is_stopped.return_value = True
        self.ext._update(None)
        return stage

    def test_roster_selection_approval_and_scene_replacement(self):
        with patch.object(self.module.ui, "Label", wraps=fixtures.Widget) as labels:
            stage = self.fleet_stage()
        text = "\n".join(call.args[0] for call in labels.call_args_list)
        self.assertIn("Warehouse Fleet Management", text)
        self.assertIn("AMR_03  |  trolley  |  /amr_03", text)
        self.assertIn("No rigid chassis", text)
        panel = self.ext._fleet_panel
        self.assertTrue(panel.frame.visible)
        self.assertFalse(self.ext._legacy_panel.visible)
        select = [b for b in self.fixture.buttons if b.text == "Select robot"]
        approve = [b for b in self.fixture.buttons if b.text == "Approve robot"]
        self.assertEqual(len(select), 5)
        self.assertEqual([b.enabled for b in approve], [True, True, True, False, False])
        select[2].click()
        selection = self.ext._context.get_selection.return_value.set_selected_prim_paths
        selection.assert_called_once_with(["/World/Fleet/Vehicles/AMR_01/Robot"], True)
        approve[0].click()
        handle = Mock()
        def install(stage, ids):
            stage.DefinePrim("/World/Fleet/Vehicles/AGV_01/Control", "OmniGraph")
            return handle
        with patch("nav2_ui.fleet_panel._commission", side_effect=install) as commission:
            next(b for b in reversed(self.fixture.buttons) if b.text == "Commission approved").click()
            commission.assert_called_once_with(stage, ("AGV_01",))
            self.assertEqual(panel.owned, ("AGV_01",))
            other = self.fleet_stage()
            handle.close.assert_called_once_with()
            select[2].click()
            approve[0].click()
            self.assertFalse(panel.approved)
            self.assertEqual(selection.call_count, 1)
            other.RemovePrim("/World/Fleet/Missions")
            with patch.object(self.fixture.module.ForkliftExtension, "_update"):
                self.ext._update(None)
            self.assertTrue(self.ext._legacy_panel.visible)
            self.assertFalse(panel.frame.visible)
            self.assertTrue(self.ext._start_button.enabled)
        self.ext._timeline.play.assert_not_called()
        self.process_type.assert_not_called()

    def test_commission_rechecks_readiness_and_stopped_timeline_at_click(self):
        stage = self.fleet_stage()
        panel = self.ext._fleet_panel
        ready = stage.GetPrimAtPath("/World/Fleet/Vehicles/AMR_01").GetAttribute("warehouse:dispatchReady")
        with patch("nav2_ui.fleet_panel._commission") as commission:
            panel._approve(stage, "AMR_01")
            ready.Set(False)
            panel._apply(stage)
            self.assertFalse(panel.approved)
            ready.Set(True)
            panel._approve(stage, "AMR_01")
            self.ext._timeline.is_stopped.return_value = False
            panel._apply(stage)
            self.ext._update(None)
            self.assertFalse(panel.approved)
            commission.assert_not_called()
        self.ext._timeline.play.assert_not_called()

    def test_commission_failure_retry_and_release_owned_handle(self):
        stage = self.fleet_stage()
        panel = self.ext._fleet_panel
        path = "/World/Fleet/Vehicles/AGV_02/Control"
        handle = Mock()
        handle.close.side_effect = lambda: stage.RemovePrim(path)
        def install(stage, ids):
            stage.DefinePrim(path, "OmniGraph")
            return handle
        with patch("nav2_ui.fleet_panel._commission", side_effect=ValueError("asset changed")):
            panel._approve(stage, "AGV_02")
            panel._apply(stage)
        self.assertIn("asset changed", panel.message)
        self.assertFalse(panel.approved)
        self.assertIsNone(panel.handle)
        with patch("nav2_ui.fleet_panel._commission", side_effect=install):
            for revoke in (False, True):
                panel._approve(stage, "AGV_02")
                panel._apply(stage)
                self.assertEqual(panel.owned, ("AGV_02",))
                if revoke:
                    stage.GetPrimAtPath("/World/Fleet/Vehicles/AGV_02").GetAttribute("warehouse:dispatchReady").Set(False)
                    self.ext._update(None)
                else:
                    panel._release(stage)
                self.assertFalse(stage.GetPrimAtPath(path))
                self.assertIsNone(panel.handle)
        self.assertEqual(handle.close.call_count, 2)

    def test_shutdown_stops_before_removing_owned_controls(self):
        stage = self.fleet_stage()
        panel = self.ext._fleet_panel
        handle = Mock()
        def install(stage, ids):
            stage.DefinePrim("/World/Fleet/Vehicles/AGV_01/Control", "OmniGraph")
            return handle
        with patch("nav2_ui.fleet_panel._commission", side_effect=install):
            panel._approve(stage, "AGV_01")
            panel._apply(stage)
        timeline = self.ext._timeline
        timeline.is_stopped.return_value = False
        timeline.commit.side_effect = lambda: setattr(timeline.is_stopped, "return_value", True)
        handle.close.side_effect = lambda: self.assertTrue(timeline.is_stopped())
        self.ext.on_shutdown()
        timeline.stop.assert_called_once()
        handle.close.assert_called_once()
        self.assertIsNone(panel.handle)

    def test_fleet_stage_blocks_legacy_discovery_missions_and_reset(self):
        self.fixture.stage.DefinePrim("/World/Fleet/Missions", "Scope")
        before = self.fixture.stage.GetRootLayer().ExportToString()
        with patch.object(self.fixture.module.ForkliftExtension, "_update") as legacy, \
                patch.object(self.fixture.module.ForkliftExtension, "_reset") as reset:
            self.ext._update(Mock())
            self.ext._start(1)
            self.ext._enable_fms()
            self.ext._generate_map()
            self.ext._reset()
        legacy.assert_not_called()
        reset.assert_not_called()
        self.graph_type.assert_not_called()
        self.process_type.assert_not_called()
        self.ext._timeline.play.assert_not_called()
        self.assertFalse(self.ext._fms_button.enabled)
        self.assertFalse(self.ext._start_button.enabled)
        self.assertEqual(before, self.fixture.stage.GetRootLayer().ExportToString())

    def test_other_robot_uses_existing_ros_controller_without_rig_or_map_edits(self):
        prim = self.fixture.stage.GetPrimAtPath(self.ext._forklift)
        prim.ClearCustomDataByKey("warehouse:physicsRig")
        before = self.fixture.stage.GetRootLayer().ExportToString()
        with patch.dict("os.environ", {"ROS_DISTRO": "jazzy", "RMW_IMPLEMENTATION": "rmw_zenoh_cpp"}), \
                patch.object(self.ext, "_close_motion"), patch.object(self.ext, "_close_processes"), \
                patch.object(self.ext, "_restore_map_async") as restore:
            self.ext._start()
        self.assertTrue(self.ext._external_control)
        self.assertTrue(self.ext._running)
        restore.assert_not_called()
        self.graph_type.assert_not_called()
        self.assertEqual(self.fixture.stage.GetRootLayer().ExportToString(), before)
        self.process_type.return_value.send.assert_called_once_with(
            "configure", require_docking=False, require_odometry=True, mission=self.ext._mission)
        self.assertFalse(self.ext._fms_armed)
        self.ext._client_ready = True
        self.ext._start_when_ready()
        self.assertTrue(self.ext._fms_armed)
        self.assertIn("existing", self.ext._status.text)
        self.ext._timeline.is_playing.return_value = True
        self.ext._client.process.poll.return_value = None
        self.ext._stop()
        self.ext._timeline.pause.assert_called()
        self.ext._client.send.assert_called_with("cancel_all", mission=self.ext._mission)

    def test_external_mode_rejects_scene_specific_commands_and_reset(self):
        self.ext._external_control = True
        before = self.fixture.stage.GetRootLayer().ExportToString()
        self.ext._reset()
        self.assertIn("asset", self.ext._status.text)
        self.assertEqual(self.fixture.stage.GetRootLayer().ExportToString(), before)
        with patch.dict("os.environ", {"FORKLIFT_NAV2_CONTROL": "external",
                                     "ROS_DISTRO": "jazzy", "RMW_IMPLEMENTATION": "rmw_zenoh_cpp"}):
            self.ext._start(1)
        self.assertIn("scene-specific", self.ext._status.text)
        self.assertFalse(self.ext._running)

    def test_uncommissioned_scene_never_receives_warehouse_repairs(self):
        self.fixture.stage.GetPrimAtPath(self.ext._forklift).ClearCustomDataByKey("warehouse:physicsRig")
        with patch.object(self.fixture.module, "SceneReferenceRepairs") as repairs, \
                self.assertRaisesRegex(ValueError, "external"):
            self.ext._prepare_scene(self.fixture.stage)
        repairs.assert_not_called()

    def test_external_start_failure_is_reported_without_starting_simulation(self):
        with patch.dict("os.environ", {"FORKLIFT_NAV2_CONTROL": "external",
                                     "ROS_DISTRO": "jazzy", "RMW_IMPLEMENTATION": "rmw_zenoh_cpp"}), \
                patch.object(self.ext, "_close_motion"), \
                patch.object(self.ext, "_close_processes"):
            self.process_type.side_effect = OSError("ROS launch failed")
            self.ext._enable_fms()
        self.assertFalse(self.ext._running)
        self.assertIn("ROS launch failed", self.ext._status.text)
        self.ext._timeline.play.assert_not_called()

    def test_external_odometry_loss_pauses_and_cancels_without_touching_joints(self):
        self.ext._external_control = True
        self.ext._motion = self.ext._graph = None
        self.ext._running = self.ext._fms_mode = self.ext._fms_armed = True
        self.ext._timeline.is_playing.return_value = True
        before = self.fixture.stage.GetRootLayer().ExportToString()
        self.event("unavailable", message="required odometry is stale/invalid")
        self.assertFalse(self.ext._running)
        self.ext._timeline.pause.assert_called_once()
        self.ext._client.send.assert_called_with("cancel_all", mission=self.ext._mission)
        self.assertEqual(self.fixture.stage.GetRootLayer().ExportToString(), before)
        self.assertIn("odometry", self.ext._status.text)

    def test_controller_selection_rejects_invalid_modes_and_commissioned_namespace_changes(self):
        for values in ({"FORKLIFT_NAV2_CONTROL": "invalid"},
                       {"FORKLIFT_NAV2_CONTROL": "commissioned", "FORKLIFT_NAV2_NAMESPACE": "/other"}):
            with self.subTest(values=values), patch.dict("os.environ", values), self.assertRaises(ValueError):
                self.ext._select_robot()

    def test_busy_map_request_does_not_change_controller_selection(self):
        self.ext._running = True
        with patch.object(self.ext, "_select_robot") as select:
            self.ext._generate_map()
        select.assert_not_called()
        self.assertIn("Stop navigation", self.ext._status.text)

    def test_generation_and_discovery_use_only_the_local_maps_folder(self):
        expected = root / "maps"
        with patch.dict("os.environ", {"WAREHOUSE_MAP_OUTPUT": r"C:\external-maps"}):
            self.assertEqual(self.ext._map_directories(), [expected])
            generator = AsyncMock(return_value=expected / "map-validated")
            with patch.object(self.fixture.module, "generate_map", generator), \
                    patch.object(self.ext, "_validate_motion_mode"), \
                    patch.object(self.fixture.module.MapGrid, "load",
                                 return_value=(self.fixture.grid, self.fixture.metadata)):
                asyncio.run(self.ext._generate_map_async())
            self.assertEqual(generator.call_args.args[3].parent, expected)
            self.assertEqual(generator.call_args.kwargs["semantic_targets"],
                             self.ext._semantic_map_targets())

    def test_nav2_update_never_advances_original_local_controller(self):
        self.ext._running = True
        self.ext._timeline.is_playing.return_value = True
        self.ext._update(Mock())
        self.ext._motion.advance.assert_not_called()

    def test_visual_updates_publish_physics_without_running_the_local_controller(self):
        self.ext._running = True
        self.ext._timeline.is_playing.return_value = True
        self.ext._update(Mock())
        self.fabric.update.assert_called_once_with(5.0, 0.0)
        self.ext._timeline.get_current_time.return_value = 5.125
        self.ext._update(Mock())
        self.fabric.update.assert_called_with(5.125, 0.125)
        self.ext._timeline.get_current_time.return_value = 1.0
        self.ext._update(Mock())
        self.fabric.update.assert_called_with(1.0, 0.0)
        self.ext._motion.advance.assert_not_called()
        self.ext._motion.reset.assert_not_called()

    def test_visual_update_failure_stops_motion_and_reports_the_error(self):
        self.ext._running = True
        self.ext._timeline.is_playing.return_value = True
        self.fabric.update.side_effect = RuntimeError("Physics transform readback failed")
        self.ext._update(Mock())
        self.assertFalse(self.ext._running)
        self.ext._graph.gate.arm.assert_called_with(False)
        self.assertIn("Physics transform readback failed", self.ext._status.text)

    def test_fabric_output_flags_are_scoped_and_preserve_subsequent_user_changes(self):
        enabled, transforms = "/physics/fabricEnabled", "/physics/fabricUpdateTransformations"
        self.assertTrue(self.fixture.render_settings[enabled])
        self.assertTrue(self.fixture.render_settings[transforms])
        self.fixture.render_settings[enabled] = False
        self.ext.on_shutdown()
        self.assertFalse(self.fixture.render_settings[enabled])
        self.assertNotIn(transforms, self.fixture.render_settings)

    def test_idle_extension_does_not_publish_physics_transform_updates(self):
        self.ext._running = False
        self.ext._update(Mock())
        self.fabric.update.assert_not_called()

    def test_continuous_ros_feedback_cannot_starve_simulation_updates(self):
        self.ext._running = True
        self.ext._timeline.is_playing.return_value = True
        events = Mock()
        events.get_nowait.return_value = {"event": "feedback", "mission": 0,
                                          "index": 0, "total": 3, "distance": 5}
        self.ext._client.events = events
        self.ext._update(Mock())
        self.assertEqual(events.get_nowait.call_count, 100)

    def test_start_mission_and_manual_goal_use_ros_action_protocol(self):
        self.ext._send_goals()
        self.ext._client.send.assert_called_with("navigate", goals=self.ext._goals, mission=0)
        self.ext._graph.gate.arm.assert_called_with(True)
        self.ext._requested_goal = 2
        self.ext._goals = [[5, 6, 0]]
        self.ext._goal_names = ["Z03"]
        self.ext._send_goals()
        self.ext._client.send.assert_called_with("navigate", goals=[[5, 6, 0]], mission=0)

    def test_destination_buttons_have_requested_labels(self):
        self.assertEqual([button.text for button in self.ext._manual_buttons],
                         ["Charging Station", "Z02", "Z03"])
        self.assertEqual(self.ext._fms_button.text, "Run AGV Mission")

    def test_nav2_requests_semantic_maps_for_z02_and_configured_z03(self):
        component, pallet = self.module.PICKUP_TARGETS["z03"]
        self.assertEqual(self.ext._semantic_map_targets(),
                         {"z02": None, "z03": {component: [pallet]},
                          "charger": {self.module.CHARGER_PRIM: []}})
        UsdGeom.Xform.Define(self.fixture.stage, self.module.Z03_COINCIDENT_CONVEYOR)
        self.assertEqual(self.ext._semantic_map_targets(),
                         {"z02": None, "z03": {component: {
                             "protected": [pallet],
                             "coincident": [self.module.Z03_COINCIDENT_CONVEYOR],
                         }}, "charger": {self.module.CHARGER_PRIM: []}})

    def test_mission_has_no_mandatory_h2_stops(self):
        planner = Mock()
        planner.grid.cell.return_value = (0, 0)
        planner.grid.resolution = 0.1
        planner.arrival_free = np.ones((1, 1), dtype=bool)
        planner.route.side_effect = [
            [(2, 3, 0, 1)], [(3, 4, 0, 1)], [(5, 6, 0, 1)],
            [(7, 8, 0, 1)], [(1, 2, 0, 1)]]
        stations = {name: {"name": name} for name in ("charger", "h2", "z02", "z03")}
        cancel = Mock()
        cancel.is_set.return_value = False
        legs = self.module._plan_destinations(planner, (0, 0, 0), stations, cancel, None)
        self.assertEqual([name for name, _ in legs],
                         ["z02", "reverse", "z03", "reverse", "charger"])
        self.assertEqual(planner.route.call_args_list, [
            unittest.mock.call((0, 0, 0), stations["z02"], cancel, None, face_target=True),
            unittest.mock.call((0.0, 3.0, 0), stations["z03"], cancel, None, face_target=True),
            unittest.mock.call((1.0, 4.0, 0), stations["charger"], cancel, None),
        ])

    def test_manual_destination_is_planned_directly_from_current_pose(self):
        planner = Mock()
        planner.route.return_value = [(5, 6, 0, 1)]
        stations = {name: {"name": name} for name in ("charger", "z02", "z03")}
        cancel = Mock()
        for index, name in enumerate(("charger", "z02", "z03")):
            with self.subTest(name=name):
                planner.reset_mock()
                legs = self.module._plan_destinations(planner, (9, 8, 0), stations, cancel, index)
                self.assertEqual(legs, [(name, [(5, 6, 0, 1)])])
                if name == "charger":
                    planner.route.assert_called_once_with((9, 8, 0), stations[name], cancel, None)
                else:
                    planner.route.assert_called_once_with((9, 8, 0), stations[name], cancel, None, face_target=True)

    def test_manual_precision_destination_stages_then_docks_without_departing(self):
        planner = Mock()
        planner.route.return_value = [(1, 2, 0, 1)]
        docks = {"z02": {"pose": (5, 6, 0), "staging": (3, 6, 0), "guard": Mock()}}
        legs = self.module._plan_destinations(
            planner, (0, 0, 0), {"z02": {}}, None, 1, docks=docks)
        self.assertEqual(legs, [("z02", [(3, 6, 0, 1)]), ("z02_dock", [(5, 6, 0, 1)])])

    def test_reselecting_docked_destination_does_not_reverse_and_redock(self):
        planner = Mock()
        docks = {"z02": {"pose": (5, 6, 0), "staging": (3, 6, 0), "guard": Mock()}}
        legs = self.module._plan_destinations(
            planner, (5, 6, 0), {"z02": {}}, None, 1, True, docks)
        self.assertEqual(legs, [("z02_dock", [(5, 6, 0, 1)])])
        planner.route.assert_not_called()
        docks["z02"]["guard"].check.assert_called_once_with((5, 6, 0))

    def test_departing_a_selected_charger_bay_drives_forward_not_backwards(self):
        guard = Mock()
        second = {"pose": (5, 4, 0), "staging": (7, 4, 0), "guard": guard}
        docks = {
            "charger": {"pose": (5, 0, 0), "staging": (7, 0, 0), "guard": guard,
                        "bays": [{"pose": (5, 0, 0), "staging": (7, 0, 0), "guard": guard}, second]},
            "z02": {"pose": (10, 4, 0), "staging": (8, 4, 0), "guard": Mock()},
        }
        planner = Mock()
        legs = self.module._plan_destinations(
            planner, (5, 4, 0), {"charger": {}, "z02": {}}, None, 1, True, docks)
        self.assertEqual(legs[0], ("charger_depart", [(7, 4, 0, 1)]))
        self.assertEqual([name for name, _ in legs], ["charger_depart", "z02", "z02_dock"])
        guard.corridor.assert_called_once_with((5, 4, 0), reverse=True)
        planner.route.assert_not_called()
        legs = self.module._plan_destinations(
            planner, (5, 4, 0), {"charger": {}}, None, 0, True, docks)
        self.assertEqual(legs, [("charger_dock", [(5, 4, 0, 1)])])

    def test_manual_precision_return_from_z03_reverses_before_transit(self):
        planner = Mock()
        planner.grid.cell.return_value = (0, 0)
        planner.grid.resolution = 0.1
        planner.arrival_free = np.ones((1, 1), dtype=bool)
        planner.route.side_effect = [[(4, 5, 0, 1)], [(1, 2, 0, 1)]]
        docks = {"z03": {"pose": (10, 8, 0), "staging": (8, 8, 0), "guard": Mock()}}
        legs = self.module._plan_destinations(
            planner, (10, 8, 0), {"z03": {}, "h2": {}, "charger": {}}, None, 0, True, docks)
        self.assertEqual([name for name, _ in legs], ["z03_undock", "clearance", "charger"])
        self.assertEqual(planner.route.call_args_list[0].args[0], (7.0, 8.0, 0))
        docks["z03"]["guard"].corridor.assert_called_once_with((10, 8, 0))

    def test_precision_departure_rejects_blocked_clearance_reverse(self):
        planner = Mock()
        planner.grid.cell.side_effect = lambda point: (int(7.4 < point[0] < 7.6), 0)
        planner.grid.resolution = 0.1
        planner.arrival_free = np.array([[True, False]])
        docks = {"z03": {"pose": (10, 8, 0), "staging": (8, 8, 0), "guard": Mock()}}
        with self.assertRaisesRegex(ValueError, "reverse.*clear"):
            self.module._plan_destinations(
                planner, (10, 8, 0), {"z03": {}, "h2": {}, "charger": {}}, None, 0, True, docks)
        planner.route.assert_not_called()

    def test_manual_departure_reverses_before_its_one_destination(self):
        planner = Mock()
        planner.grid.cell.return_value = (0, 0)
        planner.grid.resolution = 0.1
        planner.arrival_free = np.ones((1, 1), dtype=bool)
        planner.route.return_value = [(5, 6, 0, 1)]
        cancel = Mock()
        cancel.is_set.return_value = False
        legs = self.module._plan_destinations(planner, (9, 8, 0), {"z03": {}}, cancel, 2, retreat=True)
        self.assertEqual([name for name, _ in legs], ["reverse", "z03"])
        planner.route.assert_called_once_with((7.0, 8.0, 0), {}, cancel, None, face_target=True)

    def test_manual_charging_from_z03_does_not_force_h2_after_reverse(self):
        planner = Mock()
        planner.grid.cell.return_value = (0, 0)
        planner.grid.resolution = 0.1
        planner.grid.goal_distance.return_value = 0
        planner.arrival_free = np.ones((1, 1), dtype=bool)
        planner.route.side_effect = [[(2, 3, 0, 1)], [(5, 6, 0, 1)]]
        stations = {name: {"name": name} for name in ("charger", "h2", "z03")}
        legs = self.module._plan_destinations(planner, (9, 8, 0), stations, None, 0, retreat=True)
        self.assertEqual([name for name, _ in legs], ["reverse", "charger"])
        self.assertEqual(planner.route.call_args_list, [
            unittest.mock.call((7.0, 8.0, 0), stations["charger"], None, None),
        ])

    def test_manual_conveyor_goal_uses_transit_if_direct_search_fails(self):
        planner = Mock()
        planner.route.side_effect = [ValueError("Steering search limit"), [(2, 3, 0, 1)], [(5, 6, 0, 1)]]
        stations = {"h2": {"name": "h2"}, "z02": {"name": "z02"}}
        legs = self.module._plan_destinations(planner, (0, 0, 0), stations, None, 1)
        self.assertEqual([name for name, _ in legs], ["h2", "z02"])
        self.assertEqual(planner.route.call_args_list[1:],
                         [unittest.mock.call((0, 0, 0), stations["h2"], None, stations["z02"]),
                          unittest.mock.call((2, 3, 0), stations["z02"], None, None, face_target=True)])

    def test_manual_conveyor_goal_near_charger_does_not_force_h2(self):
        planner = Mock()
        planner.grid.goal_distance.return_value = 1.2
        planner.route.side_effect = [[(2, 3, 0, 1)], [(5, 6, 0, 1)]]
        stations = {"h2": {}, "z02": {}, "charger": {}}
        legs = self.module._plan_destinations(planner, (0, 0, 0), stations, None, 1)
        self.assertEqual([name for name, _ in legs], ["z02"])
        self.assertEqual(planner.route.call_args_list[0],
                         unittest.mock.call((0, 0, 0), stations["z02"], None, None, face_target=True))

    def test_retreat_rejects_blocked_cells_before_sending_goals(self):
        planner = Mock()
        planner.grid.cell.return_value = (0, 0)
        planner.grid.resolution = 0.1
        planner.arrival_free = np.zeros((1, 1), dtype=bool)
        with self.assertRaisesRegex(ValueError, "reverse.*clear"):
            self.module._plan_destinations(planner, (9, 8, 0), {"z03": {}}, None, 2, retreat=True)
        planner.route.assert_not_called()

    def test_retreat_checks_intermediate_cells_not_only_endpoints(self):
        planner = Mock()
        planner.grid.cell.side_effect = lambda point: (int(8.9 < point[0] < 9.0), 0)
        planner.grid.resolution = 0.1
        planner.arrival_free = np.array([[True, False]])
        with self.assertRaisesRegex(ValueError, "reverse.*clear"):
            self.module._plan_destinations(planner, (9, 8, 0), {"z03": {}}, None, 2, retreat=True)
        planner.route.assert_not_called()

    def test_missing_charging_station_fails_before_planning(self):
        planner = Mock()
        with self.assertRaisesRegex(ValueError, "missing station: charger"):
            self.module._plan_destinations(planner, (0, 0, 0), {"h2": {}, "z02": {}, "z03": {}}, None, None)
        planner.route.assert_not_called()

    def test_planning_error_identifies_the_unreachable_destination(self):
        planner = Mock()
        planner.route.side_effect = ValueError("No footprint-clear approach")
        with self.assertRaisesRegex(ValueError, "Z02.*No footprint-clear approach"):
            self.module._plan_destinations(planner, (0, 0, 0), {"z02": {}}, None, 1)

    def test_enable_fms_arms_external_nav2_without_submitting_internal_goals(self):
        self.ext._client_ready = True
        self.ext._fms_mode = True
        self.ext._arm_fms_control()
        self.ext._graph.gate.arm.assert_called_once_with(True)
        self.ext._client.send.assert_not_called()
        self.assertIn("/forklift_agv/navigate_to_pose", self.ext._status.text)

    def test_stop_in_fms_mode_cancels_external_goals_and_waits_for_confirmation(self):
        self.ext._fms_mode = self.ext._fms_armed = self.ext._running = True
        self.ext._stop()
        self.ext._graph.gate.arm.assert_called_with(False)
        self.ext._client.send.assert_called_with("cancel_all", mission=0)
        self.assertTrue(self.ext._pending_cancel)
        self.event("cancelled")
        self.assertFalse(self.ext._pending_cancel)
        self.assertFalse(self.ext._fms_mode)

    def test_shutdown_waits_for_the_matching_nav2_cancel_confirmation(self):
        self.ext._pending_cancel = True
        self.ext._client.events.put({"event": "cancelled", "mission": self.ext._mission})
        self.ext._wait_for_cancellation(timeout=0.1)
        self.assertFalse(self.ext._pending_cancel)

    def test_stop_brakes_and_waits_for_confirmed_cancellation(self):
        self.ext._goal_active = True
        self.ext._running = True
        self.ext._stop()
        self.ext._graph.gate.arm.assert_called_with(False)
        self.ext._motion.close.assert_called_once()
        self.ext._client.send.assert_called_with("cancel")
        self.assertTrue(self.ext._pending_cancel)
        self.assertFalse(self.ext._start_button.enabled)
        self.event("cancelled")
        self.assertFalse(self.ext._pending_cancel)

    def test_idle_extension_does_not_pause_an_unowned_simulation(self):
        self.ext._motion = None
        self.ext._timeline.is_playing.return_value = True
        self.ext._stop()
        self.ext._timeline.pause.assert_not_called()

    def test_late_ready_and_old_mission_completion_cannot_restart_or_finish(self):
        self.event("ready")
        self.ext._client.send.assert_not_called()
        self.ext._running = True
        self.ext._timeline.is_playing.return_value = True
        self.ext._client_ready = False
        self.ext._client.events.put({"event": "ready", "mission": -1})
        self.ext._client.events.put({"event": "complete", "mission": -1})
        self.ext._update(Mock())
        self.assertTrue(self.ext._running)
        self.assertFalse(self.ext._client_ready)
        self.ext._client.send.assert_not_called()

    def test_success_and_feedback_are_visible_and_stop_wheels(self):
        self.ext._running = True
        self.ext._timeline.is_playing.return_value = True
        self.event("moving", index=0, total=3)
        self.assertIn("Charging Station", self.ext._status.text)
        self.event("feedback", index=1, total=3, distance=2.4)
        self.assertIn("2.40 m", self.ext._status.text)
        self.event("complete")
        self.assertFalse(self.ext._running)
        self.assertIn("Complete", self.ext._status.text)
        self.ext._graph.gate.arm.assert_called_with(False)
        self.assertTrue(self.ext._start_button.enabled)

    def test_manual_destination_status_uses_the_selected_station_name(self):
        self.ext._running = True
        self.ext._requested_goal = 2
        self.ext._goal_names = ["Z03"]
        self.ext._timeline.is_playing.return_value = True
        self.event("moving", index=0, total=1)
        self.assertIn("Z03", self.ext._status.text)

    def test_docking_status_matches_the_verified_clearance_band(self):
        self.ext._running = True
        self.ext._timeline.is_playing.return_value = True
        self.ext._goals = [{"dock": [1, 2, 0]}]
        self.event("docked", index=0, total=1)
        self.assertIn("9-14 cm", self.ext._status.text)
        self.event("complete")
        self.assertIn("9-14 cm", self.ext._status.text)

    def test_paused_planning_uses_physics_pose_including_after_reload(self):
        self.ext._timeline.is_stopped.return_value = False
        for existing in (True, False):
            with self.subTest(existing_motion=existing):
                motion = Mock(stage=self.fixture.stage)
                motion.pose.return_value = (2, 3, 1.5)
                self.ext._motion = motion if existing else None
                with patch.object(self.fixture.module, "PhysicalMotion", return_value=motion), \
                        patch.object(self.fixture.module, "_world") as authored:
                    self.assertEqual(self.ext._planning_pose(self.fixture.stage), (2, 3, 1.5))
                authored.assert_not_called()
                self.assertIs(self.ext._motion, motion)
                self.assertEqual(motion.bind.call_count, 0 if existing else 1)
                motion.pose.side_effect = RuntimeError("Physics pose unavailable")
                with self.assertRaisesRegex(RuntimeError, "Physics pose unavailable"):
                    self.ext._planning_pose(self.fixture.stage)

    def test_stopped_planning_uses_authored_pose_not_an_expired_physics_view(self):
        self.ext._timeline.is_stopped.return_value = True
        with patch.object(self.fixture.module, "_world", return_value=Gf.Matrix4d(1)):
            self.assertEqual(self.ext._planning_pose(self.fixture.stage), (0, 0, 0))
        self.ext._motion.pose.assert_not_called()

    def test_reverse_feedback_is_identified_as_reversing(self):
        self.ext._running = True
        self.ext._goal_names = ["Reverse", "Z03"]
        self.ext._timeline.is_playing.return_value = True
        self.event("feedback", index=0, total=2, distance=1.5)
        self.assertIn("reversing", self.ext._status.text.lower())

    def test_outdated_feedback_is_not_displayed_as_current_distance(self):
        self.ext._running = True
        self.ext._timeline.is_playing.return_value = True
        with patch.object(self.module.time, "monotonic", return_value=100):
            self.event("moving", index=0, total=3)
            self.event("feedback", index=0, total=3, distance=46.7)
            self.assertIn("46.70 m", self.ext._status.text)
        with patch.object(self.module.time, "monotonic", return_value=111):
            self.ext._update(Mock())
        self.assertIn("waiting for", self.ext._status.text.lower())
        self.assertNotIn("46.70", self.ext._status.text)
        with patch.object(self.module.time, "monotonic", return_value=112):
            self.event("feedback", index=0, total=3, distance=1.2)
        self.assertIn("1.20 m", self.ext._status.text)
        self.assertIn("Charging Station", self.ext._status.text)

    def test_navigator_unavailable_disarms_and_reports_error(self):
        self.ext._running = self.ext._goal_active = self.ext._client_ready = True
        self.ext._timeline.is_playing.return_value = True
        self.event("unavailable", message="Nav2 navigator is inactive")
        self.assertFalse(self.ext._running)
        self.assertFalse(self.ext._client_ready)
        self.ext._graph.gate.arm.assert_called_with(False)
        self.assertIn("inactive", self.ext._status.text)

    def test_navigator_unavailable_while_idle_does_not_pause_simulation(self):
        self.ext._running = False
        self.ext._timeline.is_playing.return_value = True
        self.event("unavailable", message="Nav2 navigator is inactive")
        self.ext._timeline.pause.assert_not_called()
        self.assertIn("inactive", self.ext._status.text)

    def test_graph_error_stops_and_surfaces_failure(self):
        self.ext._running = True
        self.ext._timeline.is_playing.return_value = True
        self.ext.graph_error(ValueError("command timeout"))
        self.ext._update(Mock())
        self.assertFalse(self.ext._running)
        self.assertIn("command timeout", self.ext._status.text)

    def test_cancellation_confirmation_does_not_hide_navigation_failure(self):
        self.ext._running = self.ext._goal_active = True
        self.ext._timeline.is_playing.return_value = True
        self.event("error", message="Collision ahead")
        self.event("cancelled")
        self.assertIn("Collision ahead", self.ext._status.text)
        self.assertFalse(self.ext._pending_cancel)

    def test_client_exit_does_not_hide_the_original_startup_error(self):
        self.ext._running = True
        self.ext._timeline.is_playing.return_value = True
        self.event("error", message="Nav2 is not active after 180 seconds")
        self.event("exit", code=1)
        self.assertIn("not active after 180 seconds", self.ext._status.text)
        self.assertIsNone(self.ext._client)

    def test_owned_stack_does_not_send_goal_before_conflict_preflight(self):
        self.ext._running = True
        self.ext._client_ready = False
        self.ext._nav_preflight_passed = False
        self.ext._nav_process = Mock(events=queue.Queue())
        self.ext._timeline.is_playing.return_value = True
        self.event("preflight_ok")
        self.event("ready")
        self.ext._client.send.assert_not_called()
        self.ext._nav_process.events.put({"event": "preflight_ok"})
        self.ext._update(Mock())
        self.ext._client.send.assert_called_once()

    def test_failed_startup_closes_owned_stack_and_preserves_cause(self):
        self.ext._running = True
        self.ext._timeline.is_playing.return_value = True
        nav = Mock(events=queue.Queue())
        self.ext._nav_process = nav
        self.event("startup_failed", message="Nav2 is not active")
        nav.close.assert_called_once()
        self.assertIsNone(self.ext._nav_process)
        self.assertIsNone(self.ext._client)
        self.assertIn("Nav2 is not active", self.ext._status.text)

    def test_reset_waits_for_active_mission_then_uses_shared_visible_reset(self):
        self.ext._pending_cancel = True
        self.ext._reset()
        self.assertIn("Wait", self.ext._status.text)
        self.ext._pending_cancel = False
        self.ext._running = True
        self.ext._goal_active = True
        self.ext._reset()
        self.assertIn("press Reset again", self.ext._status.text)
        self.ext._pending_cancel = False
        self.ext._goal_active = False
        with patch.object(self.fixture.module.ForkliftExtension, "_reset") as reset:
            self.ext._reset()
        reset.assert_called_once()

    def test_exclusive_controller_and_ros_environment_are_required(self):
        with patch.object(self.ext, "_physical", return_value=False):
            with self.assertRaisesRegex(ValueError, "articulation"):
                self.ext._validate_motion_mode()
        manager = self.module.omni.kit.app.get_app().get_extension_manager()
        with patch.object(self.ext, "_physical", return_value=True):
            manager.is_extension_enabled.return_value = True
            with self.assertRaisesRegex(ValueError, "Disable"):
                self.ext._validate_motion_mode()
            manager.is_extension_enabled.return_value = False
            with patch.dict("os.environ", {"ROS_DISTRO": "no"}):
                with self.assertRaisesRegex(ValueError, "pixi"):
                    self.ext._validate_motion_mode()
            with patch.dict("os.environ", {"ROS_DISTRO": "jazzy", "RMW_IMPLEMENTATION": "rmw_zenoh_cpp"}):
                self.ext._validate_motion_mode()

    def test_start_restores_map_and_validates_operations(self):
        with patch.object(self.ext, "_validate_motion_mode"):
            self.ext._start(7)
            self.assertIn("three", self.ext._status.text)
            self.ext._running = True
            self.ext._start()
            self.assertIn("Stop", self.ext._status.text)
            self.ext._running = False
            self.ext._timeline.is_playing.return_value = True
            self.ext._start()
            self.assertIn("Pause", self.ext._status.text)
            self.ext._timeline.is_playing.return_value = False
            async def run():
                with patch.object(self.ext, "_plan_async", new=AsyncMock()) as plan:
                    self.ext._start(1)
                    await self.ext._plan_task
                    plan.assert_awaited_once()
                self.ext._plan_task = None
                self.ext._grid = None
                with patch.object(self.ext, "_restore_map_async", new=AsyncMock()) as restore:
                    self.ext._start()
                    await self.ext._map_task
                    restore.assert_awaited_once_with(start=True)
                self.ext._map_task = None
            asyncio.run(run())

    def test_enable_fms_uses_the_same_map_restore_and_setup_path(self):
        with patch.object(self.ext, "_validate_motion_mode"), \
                patch.object(self.ext, "_plan_async", new=AsyncMock()) as plan:
            async def run():
                self.ext._enable_fms()
                await self.ext._plan_task
                plan.assert_awaited_once()
            asyncio.run(run())
        self.assertTrue(self.ext._fms_mode)

    def test_process_exit_and_map_loading_cleanup_owned_processes(self):
        client = self.ext._client
        self.event("exit", code=9)
        self.assertIsNone(self.ext._client)
        client.close.assert_called_once()
        self.assertIn("exited", self.ext._status.text)
        async def run():
            self.ext._timeline.is_stopped.return_value = True
            with patch.object(self.ext, "_generate_map_async", new=AsyncMock()):
                self.ext._generate_map()
                await self.ext._map_task
                self.ext._map_task = None
        asyncio.run(run())

    def test_async_setup_binds_physics_and_starts_nav2_without_local_execution(self):
        self.ext._timeline.is_stopped.return_value = False
        self.ext._motion.pose.return_value = (0, 0, 0)
        self.ext._client = None
        self.ext._graph = None
        self.ext._client_ready = False
        self.ext._version = 1
        self.ext._cancel.clear()
        planner = Mock()
        planner.grid.cell.return_value = (0, 0)
        planner.grid.goal_distance.return_value = 10
        planner.grid.resolution = 0.1
        planner.arrival_free = np.ones((1, 1), dtype=bool)
        planner.route.side_effect = [[(1, 2, 0)], [(2, 3, 0)], [(3, 4, 0)],
                                     [(5, 6, 0)], [(7, 8, 0)]]
        process = Mock(events=queue.Queue(), **{"process.poll.return_value": None})
        self.process_type.return_value = process
        motion = Mock(stage=self.fixture.stage)
        motion.sequence.progress = 0
        docks = {
            "z02": {"pose": (2, 5, 0), "staging": (0, 5, 0), "guard": Mock()},
            "z03": {"pose": (10, 8, 0), "staging": (8, 8, 0), "guard": Mock()},
            "charger": {"pose": (-3, 0, np.pi), "staging": (-5, 0, np.pi), "guard": Mock(),
                        "bays": [{"pose": (-3, 0, np.pi), "staging": (-5, 0, np.pi)}]},
        }
        with patch.object(self.ext, "_validate_motion_mode"), \
                patch.object(self.fixture.module, "forklift_radius", return_value=1.79), \
                patch.object(self.fixture.module, "_world",
                             return_value=Gf.Matrix4d(1).SetTranslate(Gf.Vec3d(10, 10, 0))), \
                patch.object(self.module, "_pickup_landmarks", return_value=self.ext._map_metadata["landmarks"]), \
                patch.object(self.module, "_prepare_docks", return_value=docks), \
                patch.object(self.fixture.module, "SteeringPlanner", return_value=planner), \
                patch.object(self.fixture.module, "PhysicalMotion", return_value=motion), \
                patch.object(self.module, "_plan_destinations", wraps=self.module._plan_destinations) as destinations:
            asyncio.run(self.ext._plan_async())
        self.assertTrue(self.ext._running)
        self.assertEqual(destinations.call_args.args[1], (0, 0, 0))
        planner.route.assert_not_called()
        motion.bind.assert_called_once()
        motion.advance.assert_not_called()
        via = self.module._transit_pose(self.ext._map_metadata["landmarks"])
        self.assertEqual(self.ext._goals, [{"transit": [[0.0, 5.0, 0.0]], "via": via},
                                          {"dock": [2, 5, 0]}, {"undock": 2.0},
                                          {"backup": 1.0},
                                          {"transit": [[8.0, 8.0, 0.0]], "via": via}, {"dock": [10, 8, 0]},
                                          {"undock": 2.0}, {"backup": 1.0},
                                          {"transit": [[-5, 0, np.pi]], "via": via},
                                          {"rear_dock": [-3, 0, np.pi]}])
        self.assertEqual(self.ext._goal_names,
                         ["Z02", "Z02 docking", "Reverse", "Reverse", "Z03", "Z03 docking",
                          "Reverse", "Reverse", "Charging Station", "Charger reverse docking"])
        self.assertEqual(self.process_type.call_count, 2)
        self.ext._nav_process = Mock(events=queue.Queue())
        self.ext._timeline.is_playing.return_value = True
        self.ext._nav_process.events.put({"event": "preflight_ok"})
        self.event("ready")
        self.assertTrue(self.ext._goal_active)
        self.assertEqual(process.send.call_count, 2)
        process.send.assert_any_call("configure", require_docking=True, mission=0)

    def test_precision_guard_is_installed_before_authorizing_ros_action(self):
        guard = Mock()
        self.ext._goal_guards = [guard, None]
        self.ext._goal_active = self.ext._running = True
        self.ext._timeline.is_playing.return_value = True
        self.event("command_request", index=0, total=2)
        guard.check.assert_called_once_with(self.ext._motion.pose.return_value)
        self.assertIs(self.ext._graph.dock_guard, guard)
        self.ext._client.send.assert_called_with("command_ready", mission=0, index=0)
        self.event("command_request", index=1, total=2)
        self.assertIsNone(self.ext._graph.dock_guard)

    def test_blocked_precision_start_never_authorizes_motion(self):
        guard = Mock()
        guard.check.side_effect = ValueError("other obstacle")
        self.ext._goal_guards = [guard]
        self.ext._goal_active = self.ext._running = True
        self.ext._timeline.is_playing.return_value = True
        self.event("command_request", index=0, total=1)
        self.assertFalse(self.ext._running)
        self.assertFalse(any(call.args[0] == "command_ready"
                             for call in self.ext._client.send.call_args_list))

    def test_rear_approach_path_is_checked_before_authorizing_wheel_commands(self):
        guard = Mock()
        guard.check.side_effect = [None, None, ValueError("Charger corridor obstructed")]
        self.ext._goal_guards = [guard]
        self.ext._goals = [{"rear_dock": [1, 0, 0]}]
        self.ext._goal_active = self.ext._running = True
        self.ext._timeline.is_playing.return_value = True
        self.event("command_request", index=0, total=1, path=[[0, 0, 0], [1, 0, 0]])
        self.assertFalse(self.ext._running)
        self.assertFalse(any(call.args[0] == "command_ready"
                             for call in self.ext._client.send.call_args_list))

    def test_charger_complete_reports_parking_not_electrical_charging(self):
        self.ext._goals = [{"rear_dock": [1, 0, 0]}]
        self.ext._running = self.ext._goal_active = True
        self.ext._timeline.is_playing.return_value = True
        self.event("complete")
        self.assertIn("10-15 cm", self.ext._status.text)
        self.assertIn("Charging not confirmed", self.ext._status.text)

    def test_selected_charger_status_identifies_the_actual_available_bay(self):
        self.ext._running = True
        self.ext._timeline.is_playing.return_value = True
        self.ext._docks = {"charger": {"bays": [{"bay": 2}, {"bay": 4}]}}
        self.event("route_selected", index=0, total=2, candidate=1, route="midpoint",
                   via=False, distance=10.0, seconds=8.0)
        self.assertIn("charger bay 4", self.ext._status.text)
        self.assertIn("midpoint-assisted", self.ext._status.text)

    def test_charger_bays_follow_markers_and_exclude_blocked_corridors(self):
        stage = Usd.Stage.CreateInMemory()
        UsdGeom.SetStageMetersPerUnit(stage, 1)
        root = UsdGeom.Xform.Define(stage, self.module.CHARGER_PRIM)
        root.AddRotateZOp().Set(180)
        body = UsdGeom.Cube.Define(stage, self.module.CHARGER_PRIM + "/Body")
        body.CreateSizeAttr(1)
        for number in range(1, 5):
            marker = UsdGeom.Mesh.Define(stage,
                f"{self.module.CHARGER_PRIM}/Geometry/glass_{number:02d}_obj_00/glass_{number:02d}_mesh_00")
            marker.CreatePointsAttr([(-0.2, number - 0.2, 0), (0.2, number + 0.2, 0)])
        cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"])
        bounds = cache.ComputeWorldBound(root.GetPrim()).ComputeAlignedRange()
        component = {"prim": self.module.CHARGER_PRIM,
                     "bounds_min_m": list(bounds.GetMin()), "bounds_max_m": list(bounds.GetMax())}
        occupancy, guard = Mock(), Mock()
        occupancy.load_obstacle_masks.return_value = (
            types.SimpleNamespace(origin=(-10, -10), resolution=0.01), Mock(), Mock())
        guard.corridor.side_effect = [ValueError("Other geometry"), None, None, None]
        with patch.object(self.module, "load", return_value=occupancy), \
                patch.object(self.module, "DockGuard", return_value=guard):
            dock = self.module._charger_docks(stage, "map", component, cache, 1)
            self.assertEqual([bay["bay"] for bay in dock["bays"]], [2, 3, 4])
            self.assertAlmostEqual(dock["pose"][1], -2)
            self.assertAlmostEqual(dock["pose"][0] - self.module.ENVELOPE[0] +
                                   self.module.REAR_DOCK_GAP, bounds.GetMin()[0])
            guard.corridor.side_effect = ValueError("Other geometry")
            with self.assertRaisesRegex(ValueError, "No clearance-verified charger bay"):
                self.module._charger_docks(stage, "map", component, cache, 1)
            component["bounds_min_m"][0] += 0.1
            with self.assertRaisesRegex(ValueError, "moved"):
                self.module._charger_docks(stage, "map", component, cache, 1)

    def test_preparing_docks_validates_live_collider_and_conveyor_geometry(self):
        stage = Usd.Stage.CreateInMemory()
        UsdGeom.SetStageMetersPerUnit(stage, 1)
        UsdGeom.Xform.Define(stage, "/Forklift/Chassis")
        shape = UsdGeom.Cube.Define(stage, "/Forklift/Chassis/Collider")
        shape.CreateSizeAttr(0.5)
        UsdPhysics.CollisionAPI.Apply(shape.GetPrim())
        conveyor = UsdGeom.Cube.Define(stage, "/Conveyor")
        conveyor.CreateSizeAttr(1)
        conveyor.AddScaleOp().Set(Gf.Vec3f(1.5, 3, 0.6))
        conveyor.AddTranslateOp().Set(Gf.Vec3d(0, 8.5 / 3, 0))
        bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"]).ComputeWorldBound(
            conveyor.GetPrim()).ComputeAlignedRange()
        component = {"prim": "/Conveyor", "bounds_min_m": list(bounds.GetMin()),
                     "bounds_max_m": list(bounds.GetMax())}
        metadata = {"forklift_prim": "/Forklift", "landmarks": {"z02": {"approach_bounds": [component]}}}
        target = np.zeros((1000, 1000), dtype=bool)
        target[600:, :] = True
        other = np.zeros_like(target)
        occupancy = Mock()
        occupancy.load_obstacle_masks.return_value = (
            types.SimpleNamespace(origin=(-5, -5), resolution=0.02), target, other)
        with patch.object(self.module, "load", return_value=occupancy), \
                patch.object(self.module, "DOCK_TARGETS", {"z02": ("/Conveyor", np.pi / 2)}):
            docks = self.module._prepare_docks(stage, "unused", metadata)
            self.assertIn("z02", docks)
            self.assertAlmostEqual(docks["z02"]["pose"][1], bounds.GetMin()[1] - 1.415)
            shape.GetSizeAttr().Set(5)
            with self.assertRaisesRegex(ValueError, "exceeds"):
                self.module._prepare_docks(stage, "unused", metadata)
            shape.GetSizeAttr().Set(0.5)
            component["bounds_min_m"][0] += 0.5
            with self.assertRaisesRegex(ValueError, "moved"):
                self.module._prepare_docks(stage, "unused", metadata)

    def test_fms_setup_skips_local_waypoint_planning_and_arms_the_twist_gate(self):
        self.ext._client = None
        self.ext._graph = None
        self.ext._client_ready = False
        self.ext._version = 1
        self.ext._cancel.clear()
        self.ext._fms_mode = True
        planner = Mock()
        process = Mock(events=queue.Queue(), **{"process.poll.return_value": None})
        self.process_type.return_value = process
        motion = Mock(stage=self.fixture.stage)
        motion.sequence.progress = 0
        with patch.object(self.ext, "_validate_motion_mode"), \
                patch.object(self.fixture.module, "forklift_radius", return_value=1.79), \
                patch.object(self.fixture.module, "_world", return_value=Gf.Matrix4d(1)), \
                patch.object(self.fixture.module, "SteeringPlanner", return_value=planner), \
                patch.object(self.fixture.module, "PhysicalMotion", return_value=motion):
            asyncio.run(self.ext._plan_async())
        planner.route.assert_not_called()
        self.assertTrue(self.ext._running)
        self.assertFalse(self.ext._fms_armed)
        self.ext._timeline.is_playing.return_value = True
        self.ext._nav_process.events.put({"event": "preflight_ok"})
        self.ext._update(Mock())
        self.assertTrue(self.ext._fms_armed)
        self.assertEqual(self.ext._goals, [])
        self.assertIn("waiting for the Nav2 action server", self.ext._status.text)
        process.send.assert_called_once_with("configure", require_docking=False, mission=0)

    def test_external_fms_stack_does_not_require_owned_stack_preflight(self):
        self.ext._client = self.ext._graph = None
        self.ext._fms_mode = True
        self.ext._cancel.clear()
        planner = Mock()
        motion = Mock(stage=self.fixture.stage)
        motion.sequence.progress = 0
        with patch.dict("os.environ", {"FORKLIFT_NAV2_AUTOSTART": "0"}), \
                patch.object(self.ext, "_validate_motion_mode"), \
                patch.object(self.fixture.module, "forklift_radius", return_value=1.79), \
                patch.object(self.fixture.module, "_world", return_value=Gf.Matrix4d(1)), \
                patch.object(self.fixture.module, "SteeringPlanner", return_value=planner), \
                patch.object(self.fixture.module, "PhysicalMotion", return_value=motion):
            asyncio.run(self.ext._plan_async())
        self.assertTrue(self.ext._fms_armed)
        self.assertIsNone(self.ext._nav_process)

    def pickup_fixture(self):
        stage = Usd.Stage.CreateInMemory()
        UsdGeom.SetStageMetersPerUnit(stage, 1.0)
        grid = types.SimpleNamespace(
            data=np.full((100, 100), 255, dtype=np.uint8), origin=(0.0, 0.0), resolution=0.1)
        landmarks = {}
        expected_bounds = {}
        for name, (component_path, target_path) in {
            "z02": (
                "/World/ASRS_scene/conveyers/Conveyor_Pellet_New_05",
                "/World/ASRS_scene/conveyers/Conveyor_Pellet_New_05/Pallet_Base_001/Pallet_Base_001",
            ),
            **self.module.PICKUP_TARGETS,
        }.items():
            center = (5.0, 5.0, 0.5) if name == "z02" else (8.0, 8.0, 0.5)
            UsdGeom.Xform.Define(stage, component_path)
            UsdGeom.Xform.Define(stage, target_path.rsplit("/", 1)[0])
            cube = UsdGeom.Cube.Define(stage, target_path)
            cube.CreateSizeAttr(0.4)
            UsdGeom.Xformable(cube).AddTranslateOp().Set(Gf.Vec3d(*center))
            lower = [value - 0.2 for value in center]
            upper = [value + 0.2 for value in center]
            expected_bounds[name] = (lower, upper)
            x0, y0 = (int(value / grid.resolution) for value in lower[:2])
            x1, y1 = (int(value / grid.resolution) for value in upper[:2])
            grid.data[y0:y1, x0:x1] = 0
            landmarks[name] = {
                "prim": component_path.rsplit("/", 1)[0],
                "approach_bounds": [
                    {"prim": "/World/other_conveyor", "bounds_min_m": lower, "bounds_max_m": upper},
                    {"prim": component_path, "bounds_min_m": lower, "bounds_max_m": upper},
                ],
            }
        return stage, grid, landmarks, expected_bounds

    def test_mission_allows_any_z02_conveyor_but_requires_exact_z03_prim(self):
        stage, grid, landmarks, expected_bounds = self.pickup_fixture()
        stage.RemovePrim("/World/ASRS_scene/conveyers/Conveyor_Pellet_New_05/Pallet_Base_001/Pallet_Base_001")
        selected = self.module._pickup_landmarks(stage, grid, landmarks)
        self.assertEqual(selected["z02"]["approach_bounds"], landmarks["z02"]["approach_bounds"])
        target = selected["z03"]["approach_bounds"]
        self.assertEqual(len(target), 1)
        self.assertEqual(target[0]["prim"], self.module.PICKUP_TARGETS["z03"][1])
        np.testing.assert_allclose(target[0]["bounds_min_m"], expected_bounds["z03"][0])
        np.testing.assert_allclose(target[0]["bounds_max_m"], expected_bounds["z03"][1])

        grid.data[:] = 255
        with self.assertRaisesRegex(ValueError, "missing from occupied map cells"):
            self.module._pickup_landmarks(stage, grid, landmarks)

    def test_pickup_target_must_exist_and_match_saved_component_bounds(self):
        stage, grid, landmarks, _ = self.pickup_fixture()
        stage.RemovePrim(self.module.PICKUP_TARGETS["z03"][1])
        with self.assertRaisesRegex(ValueError, "does not exist"):
            self.module._pickup_landmarks(stage, grid, landmarks)

        stage, grid, landmarks, _ = self.pickup_fixture()
        component = landmarks["z03"]["approach_bounds"][1]
        component["bounds_min_m"] = [8.0, 8.0, 0.5]
        with self.assertRaisesRegex(ValueError, "outside its saved conveyor bounds"):
            self.module._pickup_landmarks(stage, grid, landmarks)
